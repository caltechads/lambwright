"""A gradual Promote reads the Alias alarms between Steps and Demotes."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError

from lambwright.exc import AlarmReadError, ConflictError, PromoteStoppedError
from lambwright.services.alias_alarms import AliasAlarmGuard
from lambwright.services.gateway import AliasState
from lambwright.services.gradual_promote import GradualPromote
from tests.fakes import FakeCloudWatchGateway, FakeGateway, alarm

FN = "p-hello-test"
INTERVAL = 300.0


class Run:
    """One ``GradualPromote`` over fakes, with what it said and slept."""

    def __init__(
        self,
        *readings,
        steps: list[int] | None = None,
        sleep=None,
        say=None,
        on_sleep=None,
        revision: str = "",
        recorder=None,
        alias_arn: str = "",
        clock=None,
        gateway=None,
    ) -> None:
        self.gw = gateway if gateway is not None else FakeGateway()
        self.cw = FakeCloudWatchGateway(*readings)
        self.sleeps: list[float] = []
        self.said: list[str] = []
        self.on_sleep = on_sleep
        self.promote = GradualPromote(
            self.gw,
            AliasAlarmGuard(self.cw),
            function_name=FN,
            version="4",
            prior="2",
            steps=steps or [10, 100],
            interval=INTERVAL,
            say=say or self._say,
            sleep=sleep or self._sleep,
            revision=revision,
            recorder=recorder,
            alias_arn=alias_arn,
            clock=clock,
        )

    def _say(self, line: str) -> None:
        self.said.append(line)
        self.gw.calls.append(("say", line))

    def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if self.on_sleep:
            self.on_sleep(self.gw)

    def alias_writes(self) -> list[tuple]:
        return [c for c in self.gw.calls if c[0] == "alias"]

    def demotes(self) -> list[tuple]:
        return [c for c in self.alias_writes() if c == ("alias", "2", None)]

    def fail_write(self, when, exc: BaseException) -> None:
        """Make ``set_alias`` raise ``exc`` whenever ``when(version, routing)``."""
        real = self.gw.set_alias

        def set_alias(*args, **kwargs):
            version = args[2]
            routing = args[3] if len(args) > 3 else kwargs.get("routing")
            if when(version, routing):
                raise exc
            return real(*args, **kwargs)

        self.gw.set_alias = set_alias

    def fail_demote(self, exc: BaseException) -> None:
        self.fail_write(lambda v, r: v == "2" and r is None, exc)


def stopped(run: Run) -> PromoteStoppedError:
    with pytest.raises(PromoteStoppedError) as info:
        run.promote.run()
    return info.value


def test_all_ok_moves_through_every_step():
    run = Run([alarm()], steps=[10, 50, 100])
    run.promote.run()
    assert run.alias_writes() == [
        ("alias", "2", {"4": 0.1}),
        ("alias", "2", {"4": 0.5}),
        ("alias", "4", None),
    ]
    assert run.sleeps == [INTERVAL, INTERVAL]
    assert len(run.cw.calls) == 2
    assert f"{FN}: alarms OK at 10%" in run.said
    assert f"{FN}: alarms OK at 50%" in run.said
    assert run.said[-1] == f"{FN}: live -> 4"


def test_single_partial_step_reads_once():
    run = Run([alarm()], steps=[50, 100])
    run.promote.run()
    assert run.cw.calls == [FN]
    assert run.gw.alias == AliasState("4")


def test_mixed_ok_and_insufficient_data_continue():
    run = Run(
        [alarm("a-errors", "OK"), alarm("b-throttles", "INSUFFICIENT_DATA")],
        steps=[10, 50, 100],
    )
    run.promote.run()
    assert run.gw.alias == AliasState("4")


def test_alarm_at_step_one_demotes_to_prior():
    run = Run([alarm("x-errors", "ALARM")])
    exc = stopped(run)
    assert str(exc) == (
        f"{FN}: alarm fired at 10% of version 4: x-errors; demoted live to version 2"
    )
    assert run.gw.alias == AliasState("2")
    assert run.alias_writes()[-1] == ("alias", "2", None)
    assert (exc.function, exc.cause, exc.pct) == (
        FN,
        "alarm fired at 10% of version 4: x-errors",
        10,
    )
    assert (exc.new, exc.prior, exc.demote_failed) == ("4", "2", False)
    assert len(run.demotes()) == 1


def test_alarm_at_last_non_final_step():
    run = Run([alarm()], [alarm("x-errors", "ALARM")], steps=[10, 50, 100])
    exc = stopped(run)
    assert "alarm fired at 50% of version 4" in str(exc)
    assert ("alias", "4", None) not in run.alias_writes()
    assert run.gw.alias == AliasState("2")


def test_restore_uses_recorded_prior_not_highest_below_live():
    run = Run([alarm("x-errors", "ALARM")])
    run.gw.versions = ["1", "2", "3", "4"]
    run.gw.list_versions = lambda n: (_ for _ in ()).throw(
        AssertionError("list_versions must not be called")
    )
    stopped(run)
    assert ("alias", "2", None) in run.alias_writes()
    assert all(c[1] != "3" for c in run.alias_writes())


def test_multiple_alarms_listed_sorted():
    run = Run([alarm("z-errors", "ALARM"), alarm("a-throttles", "ALARM")])
    assert "a-throttles, z-errors" in str(stopped(run))


def test_alarms_vanishing_mid_promote_fail_closed():
    run = Run([alarm()], [], steps=[10, 50, 100])
    assert str(stopped(run)) == (
        f"{FN}: no alarms found for alias live at 50% of version 4; "
        "demoted live to version 2"
    )
    assert run.gw.alias == AliasState("2")


def test_unreadable_mid_promote_fails_closed():
    run = Run(AlarmReadError("AccessDenied", "no"))
    assert str(stopped(run)) == (
        f"{FN}: could not read the alarms at 10% of version 4 "
        "(AccessDenied: no); demoted live to version 2"
    )
    assert run.gw.alias == AliasState("2")


def test_changed_alias_stops_without_writing():
    run = Run([alarm()], on_sleep=lambda gw: setattr(gw, "alias", AliasState("3")))
    with pytest.raises(ConflictError) as info:
        run.promote.run()
    assert str(info.value) == (
        f"{FN}: live was changed during the Promote, so it was not demoted; "
        "expected version 2 sending 10% to version 4, "
        "found version 3 with no routing"
    )
    assert run.alias_writes() == [("alias", "2", {"4": 0.1})]
    assert run.cw.calls == []
    assert run.gw.alias == AliasState("3")


def test_changed_routing_is_detected():
    two = AliasState("2", {"4": 0.1, "5": 0.2})
    run = Run([alarm()], on_sleep=lambda gw: setattr(gw, "alias", two))
    with pytest.raises(
        ConflictError, match="sending 10% to version 4, found version 2"
    ):
        run.promote.run()
    assert len(run.alias_writes()) == 1
    assert run.cw.calls == []


def test_float_weights_compare_with_tolerance():
    near = AliasState("2", {"4": 0.07 + 1e-12})
    run = Run([alarm()], steps=[7, 100], on_sleep=lambda gw: setattr(gw, "alias", near))
    run.promote.run()
    assert run.gw.alias == AliasState("4")


@pytest.mark.parametrize(
    ("served", "found"),
    [
        (AliasState("2", {"4": 0.2}), "found version 2 sending 20% to version 4"),
        (AliasState("2", {"5": 0.1}), "found version 2 sending 10% to version 5"),
        (AliasState("2"), "found version 2 with no routing"),
        (AliasState("3", {"4": 0.1}), "found version 3 sending 10% to version 4"),
    ],
)
def test_wrong_weight_or_wrong_version_is_a_change(served, found):
    run = Run([alarm()], on_sleep=lambda gw: setattr(gw, "alias", served))
    with pytest.raises(ConflictError, match=found):
        run.promote.run()


def test_expected_weight_prints_without_float_noise():
    other = AliasState("3")
    run = Run(
        [alarm()], steps=[7, 100], on_sleep=lambda gw: setattr(gw, "alias", other)
    )
    with pytest.raises(ConflictError, match="sending 7% to version 4"):
        run.promote.run()


def test_first_split_failure_does_not_demote():
    run = Run([alarm()])
    run.fail_write(lambda v, r: True, RuntimeError("boom"))
    with pytest.raises(RuntimeError, match="boom"):
        run.promote.run()
    assert run.alias_writes() == []
    assert run.said == []


def test_failing_progress_after_final_move_does_not_demote():
    said: list[str] = []

    def say(line: str) -> None:
        if line == f"{FN}: live -> 4":
            msg = "progress broke"
            raise RuntimeError(msg)
        said.append(line)

    run = Run([alarm()], say=say)
    with pytest.raises(RuntimeError, match="progress broke"):
        run.promote.run()
    assert run.gw.alias.version == "4"
    assert run.demotes() == []


def test_non_aws_demote_error_renders_type_and_text():
    run = Run([alarm("x-errors", "ALARM")])
    run.fail_demote(RuntimeError("boom"))
    exc = stopped(run)
    assert exc.demote_failed is True
    assert str(exc) == (
        f"{FN}: alarm fired at 10% of version 4: x-errors, and demoting live "
        "to version 2 failed (RuntimeError: boom); live may still send 10% of "
        "traffic to version 4"
    )
    assert exc.cause == "alarm fired at 10% of version 4: x-errors"


def test_unexpected_error_cause_is_chained_when_demote_fails():
    run = Run([alarm()], steps=[10, 50, 100])
    original = RuntimeError("step broke")
    run.fail_write(lambda v, r: r == {"4": 0.5}, original)
    run.fail_demote(RuntimeError("boom"))
    exc = stopped(run)
    assert exc.__cause__ is original
    assert exc.cause == "step broke"
    assert "(RuntimeError: boom); live may still send 50% of traffic" in str(exc)
    assert exc.pct == 50


def test_failed_final_move_and_failed_demote_report_100_percent():
    run = Run([alarm()])
    run.fail_write(lambda v, r: v == "4", RuntimeError("final broke"))
    run.fail_demote(RuntimeError("boom"))
    exc = stopped(run)
    assert exc.pct == 100
    assert str(exc).endswith("live may still send 100% of traffic to version 4")


def test_lambda_error_on_next_step_demotes_and_reraises():
    run = Run([alarm()], steps=[10, 50, 100])
    original = RuntimeError("boom")
    run.fail_write(lambda v, r: r == {"4": 0.5}, original)
    with pytest.raises(RuntimeError) as info:
        run.promote.run()
    assert info.value is original
    assert run.gw.alias == AliasState("2")
    assert len(run.demotes()) == 1


def test_keyboard_interrupt_during_sleep_demotes_and_reraises():
    def sleep(seconds: float) -> None:
        raise KeyboardInterrupt

    run = Run([alarm()], sleep=sleep)
    with pytest.raises(KeyboardInterrupt):
        run.promote.run()
    assert run.gw.alias == AliasState("2")
    assert run.cw.calls == []


def test_second_interrupt_inside_demote_propagates_without_reentry():
    def sleep(seconds: float) -> None:
        raise KeyboardInterrupt

    run = Run([alarm()], sleep=sleep)
    second = KeyboardInterrupt()
    attempts: list[str] = []

    def demoting(version, routing):
        if version == "2" and routing is None:
            attempts.append(version)
        return version == "2" and routing is None

    run.fail_write(demoting, second)
    with pytest.raises(KeyboardInterrupt) as info:
        run.promote.run()
    assert info.value is second
    assert len(attempts) == 1


def test_interrupt_in_demote_after_alarm_is_not_retried():
    run = Run([alarm("x-errors", "ALARM")])
    interrupt = KeyboardInterrupt()
    attempts: list[str] = []

    def demoting(version, routing):
        if version == "2" and routing is None:
            attempts.append(version)
            return True
        return False

    run.fail_write(demoting, interrupt)
    with pytest.raises(KeyboardInterrupt) as info:
        run.promote.run()
    assert info.value is interrupt
    assert len(attempts) == 1
    assert run.said.count(f"{FN}: demoting live to version 2") == 1


def test_failure_of_final_move_demotes():
    run = Run([alarm()])
    run.fail_write(lambda v, r: v == "4", RuntimeError("final broke"))
    with pytest.raises(RuntimeError, match="final broke"):
        run.promote.run()
    assert run.gw.alias == AliasState("2")
    assert len(run.demotes()) == 1


def test_demote_read_back_mismatch_reports_failure():
    run = Run([alarm("x-errors", "ALARM")])
    real = run.gw.set_alias

    def set_alias(*args, **kwargs):
        result = real(*args, **kwargs)
        routing = args[3] if len(args) > 3 else kwargs.get("routing")
        if routing is None:
            run.gw.alias = AliasState("2", {"4": 0.1})
        return result

    run.gw.set_alias = set_alias
    exc = stopped(run)
    assert exc.demote_failed is True
    assert str(exc).endswith(
        "and demoting live to version 2 failed (live is still version 2 "
        "sending 10% to version 4); live may still send 10% of traffic to version 4"
    )


def test_demote_read_back_with_wrong_primary_version_reports_failure():
    run = Run([alarm("x-errors", "ALARM")])
    real = run.gw.set_alias

    def set_alias(*args, **kwargs):
        result = real(*args, **kwargs)
        routing = args[3] if len(args) > 3 else kwargs.get("routing")
        if routing is None:
            run.gw.alias = AliasState("3")
        return result

    run.gw.set_alias = set_alias
    exc = stopped(run)
    assert exc.demote_failed is True
    assert "failed (live is still version 3 with no routing);" in str(exc)


def test_demote_call_error_reports_failure():
    run = Run([alarm("x-errors", "ALARM")])
    run.fail_demote(
        ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "UpdateAlias")
    )
    exc = stopped(run)
    assert "(AccessDenied: no)" in str(exc)
    assert exc.demote_failed is True


def test_empty_message_error_uses_class_name_as_cause():
    run = Run([alarm()])
    run.fail_write(lambda v, r: v == "4", ValueError())
    run.fail_demote(RuntimeError("boom"))
    assert stopped(run).cause == "ValueError"


@pytest.mark.parametrize("path", ["alarm", "lambda-error"])
def test_progress_lines_on_stop(path):
    run = Run([alarm("x-errors", "ALARM")] if path == "alarm" else [alarm()])
    if path == "lambda-error":
        run.fail_write(lambda v, r: v == "4", RuntimeError("boom"))
    with pytest.raises((PromoteStoppedError, RuntimeError)):
        run.promote.run()
    said = ("say", f"{FN}: demoting live to version 2")
    assert run.gw.calls.index(said) < run.gw.calls.index(("alias", "2", None))


def _broken(only: str | None = None):
    """Return a ``say`` that raises, on every line or only on lines with ``only``."""

    def say(line: str) -> None:
        if only is None or only in line:
            msg = "sink broke"
            raise RuntimeError(msg)

    return say


def test_broken_progress_sink_still_demotes_and_reraises_original():
    run = Run([alarm()], say=_broken())
    with pytest.raises(RuntimeError, match="sink broke"):
        run.promote.run()
    assert run.gw.alias == AliasState("2")
    assert len(run.demotes()) == 1


def test_failing_demoting_line_still_demotes_on_alarm_stop():
    run = Run([alarm("x-errors", "ALARM")], say=_broken("demoting"))
    exc = stopped(run)
    assert str(exc) == (
        f"{FN}: alarm fired at 10% of version 4: x-errors; demoted live to version 2"
    )
    assert run.gw.alias == AliasState("2")
    assert len(run.demotes()) == 1


def _attempts(run: Run) -> list[tuple]:
    """Record each ``set_alias`` as ``(version, routing)`` and forward it."""
    seen: list[tuple] = []
    real = run.gw.set_alias

    def set_alias(*args, **kwargs):
        routing = args[3] if len(args) > 3 else kwargs.get("routing")
        seen.append((args[2], routing))
        return real(*args, **kwargs)

    run.gw.set_alias = set_alias
    return seen


def test_later_step_sends_the_revision_the_previous_write_returned():
    run = Run([alarm()], steps=[10, 100], revision="r0")
    real = run.gw.get_alias

    def get_alias(name, alias):
        state = real(name, alias)
        stolen = AliasState(
            state.version,
            dict(state.routing),
            revision="r-stolen",
            arn=state.arn,
        )
        run.gw.alias = stolen
        return stolen

    run.gw.get_alias = get_alias
    run.promote.run()
    assert run.gw.get_count == 1
    assert run.gw.revisions == ["r0", "r1"]


def test_precondition_failure_on_the_first_step_does_not_demote():
    run = Run([alarm()], revision="r0")
    run.gw.reject_revision = "r0"
    attempts = _attempts(run)
    with pytest.raises(ConflictError):
        run.promote.run()
    assert attempts == [("2", {"4": 0.1})]


def test_precondition_failure_on_the_next_step_does_not_demote():
    run = Run([alarm()], steps=[10, 100], revision="r0")
    run.gw.reject_revision = "r1"
    attempts = _attempts(run)
    with pytest.raises(ConflictError):
        run.promote.run()
    assert attempts == [("2", {"4": 0.1}), ("4", None)]
    assert run.gw.alias.version == "2"
    assert run.gw.alias.routing == {"4": 0.1}


def test_precondition_failure_on_automatic_demote_is_a_conflict():
    run = Run([alarm("x-errors", "ALARM")], revision="r0")
    run.gw.reject_revision = "r1"
    with pytest.raises(ConflictError):
        run.promote.run()
    assert run.gw.alias.version == "2"
    assert run.gw.alias.routing == {"4": 0.1}


def test_failing_demoting_line_still_demotes_on_lambda_error():
    run = Run([alarm()], say=_broken("demoting"))
    original = RuntimeError("step broke")
    run.fail_write(lambda v, r: v == "4", original)
    with pytest.raises(RuntimeError) as info:
        run.promote.run()
    assert info.value is original
    assert run.gw.alias == AliasState("2")
