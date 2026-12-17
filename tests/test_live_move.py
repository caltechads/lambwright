"""A Live move is recorded on the Function after live rests on one Version."""

from __future__ import annotations

from datetime import datetime, timezone

from botocore.exceptions import ClientError

from lambwright.services.gateway import AliasState
from lambwright.services.live_move import (
    LiveMove,
    LiveMoveRecorder,
    format_live_value,
    parse_live_move,
)
from lambwright.services.release_service import ReleaseService
from tests.fakes import FakeGateway, alarm
from tests.test_gradual_promote import INTERVAL, Run
from tests.test_release_service import SPEC

FUNCTION = "arn:aws:lambda:us-west-2:123456789012:function:billing-ingest-test"
ALIAS = f"{FUNCTION}:live"
VERSION_14 = f"{FUNCTION}:14"
WHEN = datetime(2026, 12, 15, 23, 1, tzinfo=timezone.utc)
STAMP = "2026-12-15T23:01:00Z"
ACTOR = "arn:aws:sts::123456789012:assumed-role/deploy/session"
FN = "billing-ingest-test"


def test_format_and_parse_round_trip():
    text = format_live_value(VERSION_14, WHEN)
    assert text == f"{VERSION_14} {STAMP}"
    assert parse_live_move(
        {"lambwright:live": text, "lambwright:actor": ACTOR}
    ) == LiveMove(VERSION_14, WHEN, ACTOR)
    assert parse_live_move({"lambwright:live": text}) == LiveMove(
        VERSION_14, WHEN, None
    )


def test_parse_rejects_a_bad_value():
    assert parse_live_move({"lambwright:live": "nope"}) is None
    assert parse_live_move({}) is None
    assert (
        parse_live_move({"lambwright:live": f"{VERSION_14} 2026-12-15T23:01:00"})
        is None
    )


def _gateway(
    version: str = "14", routing: dict[str, float] | None = None
) -> FakeGateway:
    gw = FakeGateway()
    gw.alias = AliasState(version, routing or {}, arn=ALIAS)
    gw.caller = ACTOR
    return gw


def _recorder(gw: FakeGateway, said: list[str]) -> LiveMoveRecorder:
    return LiveMoveRecorder(gw, said.append)


def test_record_sets_both_keys_when_the_confirm_read_matches():
    gw = _gateway()
    said: list[str] = []
    _recorder(gw, said).record(FN, ALIAS, "14", at=WHEN)
    assert gw.tag_calls == [
        (
            "tag",
            FUNCTION,
            {
                "lambwright:live": f"{VERSION_14} {STAMP}",
                "lambwright:actor": ACTOR,
            },
        )
    ]
    assert said == []


def test_record_skips_tags_when_the_confirm_read_has_routing():
    gw = _gateway(routing={"15": 0.2})
    said: list[str] = []
    _recorder(gw, said).record(FN, ALIAS, "14", at=WHEN)
    assert gw.tag_calls == []
    assert gw.caller_calls == 0
    assert said == [f"{FN}: live move not recorded; live changed"]


def test_record_removes_actor_before_writing_live_when_the_caller_is_missing():
    for setup in (
        lambda gw: setattr(gw, "caller", None),
        lambda gw: setattr(gw, "caller_error", RuntimeError("sts down")),
    ):
        gw = _gateway()
        setup(gw)
        said: list[str] = []
        _recorder(gw, said).record(FN, ALIAS, "14", at=WHEN)
        assert [call[0] for call in gw.tag_calls] == ["untag", "tag"]
        assert gw.tag_calls[0] == ("untag", FUNCTION, ["lambwright:actor"])
        assert list(gw.tag_calls[1][2]) == ["lambwright:live"]


def test_record_does_not_write_live_when_removing_the_actor_fails():
    gw = _gateway()
    gw.caller = None
    gw.untag_error = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "no"}},
        "UntagResource",
    )
    said: list[str] = []
    _recorder(gw, said).record(FN, ALIAS, "14", at=WHEN)
    assert [call[0] for call in gw.tag_calls] == ["untag"]
    assert "lambwright:live" not in gw.tags
    assert said
    assert "AccessDeniedException" in said[0]


def test_record_uses_the_time_the_caller_passed(monkeypatch):
    later = datetime(2030, 1, 1, tzinfo=timezone.utc)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):  # noqa: ARG003
            return later

    monkeypatch.setattr("lambwright.services.live_move.datetime", Later)
    gw = _gateway()
    real = gw.get_alias

    def get_alias(name, alias):
        state = real(name, alias)
        gw.alias = AliasState(
            state.version,
            dict(state.routing),
            revision="later",
            arn=state.arn,
        )
        return state

    gw.get_alias = get_alias
    said: list[str] = []
    _recorder(gw, said).record(FN, ALIAS, "14", at=WHEN)
    assert STAMP in gw.tags["lambwright:live"]
    assert "2030-01-01" not in gw.tags["lambwright:live"]


def _gradual(*, on_sleep=None, clock=None) -> Run:
    gw = FakeGateway()
    gw.alias = AliasState("2", revision="r0", arn=ALIAS)
    gw.caller = ACTOR
    return Run(
        [alarm()],
        steps=[10, 100],
        on_sleep=on_sleep,
        revision="r0",
        recorder=LiveMoveRecorder(gw, lambda line: None),
        alias_arn=ALIAS,
        clock=clock,
        gateway=gw,
    )


def test_partial_step_writes_no_tags():
    during_sleep: list[list] = []

    def on_sleep(gw: FakeGateway) -> None:
        during_sleep.append(list(gw.tag_calls))

    run = _gradual(on_sleep=on_sleep)
    run.promote.run()
    assert during_sleep == [[]]
    assert run.sleeps == [INTERVAL]


def test_final_step_writes_tags():
    run = _gradual()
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
    assert run.gw.revisions == ["r0", "r1"]
    assert "r-stolen" not in run.gw.revisions
    assert run.promote._revision == "r2"
    assert run.gw.get_count == 2
    value = run.gw.tags["lambwright:live"]
    version_arn, _, _stamp = value.partition(" ")
    assert version_arn == f"{FUNCTION}:4"
    assert run.gw.tags["lambwright:actor"] == ACTOR


def _release(gw: FakeGateway, *, clock=None) -> ReleaseService:
    return ReleaseService(gw, sleep=lambda _: None, clock=clock or (lambda: WHEN))


def test_release_without_promote_writes_no_tags():
    gw = FakeGateway()
    gw.alias = AliasState("2", arn=ALIAS)
    gw.caller = ACTOR
    _release(gw).release(SPEC, promote=False)
    assert gw.tag_calls == []


def test_release_that_promotes_writes_both_tags():
    gw = FakeGateway()
    gw.alias = AliasState("2", arn=ALIAS)
    gw.caller = ACTOR
    _release(gw).release(SPEC)
    assert gw.tag_calls == [
        (
            "tag",
            FUNCTION,
            {
                "lambwright:live": f"{FUNCTION}:3 {STAMP}",
                "lambwright:actor": ACTOR,
            },
        )
    ]


def test_promote_already_live_writes_no_tags():
    gw = FakeGateway()
    gw.alias = AliasState("3", arn=ALIAS)
    gw.caller = ACTOR
    _release(gw).promote("p-hello-test", "3")
    assert gw.calls == []
    assert gw.tag_calls == []


def test_instant_promote_writes_both_tags():
    gw = FakeGateway()
    gw.alias = AliasState("2", arn=ALIAS)
    gw.caller = ACTOR
    _release(gw).promote("p-hello-test", "4")
    assert gw.tag_calls == [
        (
            "tag",
            FUNCTION,
            {
                "lambwright:live": f"{FUNCTION}:4 {STAMP}",
                "lambwright:actor": ACTOR,
            },
        )
    ]


def test_demote_of_a_split_records_the_primary():
    gw = FakeGateway()
    gw.versions = ["1", "2", "3"]
    gw.alias = AliasState("2", {"3": 0.4}, arn=ALIAS)
    gw.caller = ACTOR
    gw.tags["lambwright:live"] = f"{FUNCTION}:2 2020-01-01T00:00:00Z"
    gw.tags["lambwright:actor"] = "arn:aws:iam::123456789012:user/old"
    assert _release(gw).demote("p-hello-test") == "2"
    assert gw.tags["lambwright:live"] == f"{FUNCTION}:2 {STAMP}"
    assert gw.tags["lambwright:actor"] == ACTOR
    assert "2020-01-01" not in gw.tags["lambwright:live"]
