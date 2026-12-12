# Gradual Promote reads Alias alarms and Demotes: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A gradual Promote (`promote --steps`, `release --steps`) reads the Alias-scoped CloudWatch alarms before and between Steps and Demotes `live` to the Version it had before the Promote if one fires.

**Architecture:** CloudWatch is reached through a new `CloudWatchGateway` protocol (botocraft 0.37.5 `MetricAlarm.objects.list_for_metric`). A stateless `AliasAlarmGuard` discovers alarms and builds the Preflight problems. A per-run `GradualPromote` execution object owns the recorded prior Version, the Step loop, the Alias-changed check and the Demote. `ReleaseService.promote` stays a thin entry point that validates, takes the instant path, or hands off.

**Tech Stack:** Python 3.11+ (`requires-python`), botocraft >= 0.37.5, click, pytest, ruff, mypy.

**Spec:** `doc/source/adr/0010-gradual-promote-reads-alias-alarms-and-demotes.rst` (ADR 0010, accepted). Read it first; the message texts and the exit codes in it are the contract. `docs/spec/v1.md` is updated by Task 6.

## Global Constraints

- Use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. Add packages with `uv add`.
- Only `lambwright/services/gateway.py` touches botocraft/boto3/botocore. No raw boto3.
- Data classes: frozen dataclass in the gateway module, as `AliasState` is. Settings: none needed.
- Business logic in `lambwright/services/`; CLI in `lambwright/cli/` has no business logic.
- Methods and functions are 60 lines or fewer. One responsibility per class. Constructor injection.
- Docstring contract (Napoleon): class docstring with `Args:` for constructor arguments; `#:` comments on class and instance attributes and module globals; only applicable `Raises:`/`Returns:` sections.
- IAM: the only new action is `cloudwatch:DescribeAlarmsForMetric`, `Resource: "*"`.
- Namespace `AWS/Lambda`; metrics `Errors`, `Throttles`, `Duration`; dimensions exactly `FunctionName=<fn>` and `Resource=<fn>:live`.
- The word is **Demote**, never "rollback", in code, messages and docs.
- No `--skip-alarms`. Do not bump the version or run bump-my-version. The changelog entry goes under the already-open heading.
- Instant Promote (no `--steps`, or `--steps 100`), `release --no-promote` and `demote` make zero CloudWatch calls.
- Default `--interval` becomes 300 on `promote` and `release`.
- Commit subjects use `FEAT:`, `FIX:`, `CHORE:`, `DOCS:`, `TEST:`. Do not push or merge.
- At the end of every task run `.venv/bin/ruff check` and `ruff format --check` on the touched files and `.venv/bin/mypy` on `lambwright`, and fix what they report before the commit. `GradualPromote.__init__` and `_context` take more than five parameters: add `# noqa: PLR0913, PLR0917`, as the existing code does. A deliberate `except Exception` that converts a failed Demote carries `# noqa: BLE001`.
- Code must run on the lowest supported Python, 3.11: no `int.is_integer()` (3.12+). Modules start with `from __future__ import annotations`.
- After the last task: `make napoleon-gate`, `graphify update .`.

## Review Focus

Failure modes the ADR implies that no happy-path task would catch. Each has a test in the task named.

1. `--steps 50,100` (exactly one partial Step): one alarm read between Steps and none after the final move. Task 3.
2. An alarm with `period=None` or `evaluation_periods=None` (the API can omit them) must not crash the interval rule; it counts as a zero-length window. Task 2.
3. `Alias` weights read back as floats (`0.07`, `0.1`) must compare equal to what was written, or every Step would look like a foreign change. Task 3.
4. `--interval 300.0` / `--interval 0.5` print as `300` / `0.5` in the Preflight text. Task 2.
5. Ctrl-C during the interval sleep Demotes and then re-raises `KeyboardInterrupt`, not a lambwright error. Task 3.

---

### Task 1: botocraft floor, exceptions, CloudWatch gateway

**Files:**
- Modify: `pyproject.toml:27` (`botocraft>=0.37.5`), `uv.lock`
- Modify: `lambwright/exc.py`
- Modify: `lambwright/services/gateway.py` (add after `BotocraftEcrGateway`)
- Modify: `tests/fakes.py`
- Create: `tests/test_cloudwatch_gateway.py`

**Interfaces:**
- Produces, in `lambwright/exc.py`:
  - `class AlarmReadError(LambwrightError)`: `__init__(self, code: str, message: str)`; attributes `code`, `message`; `str(exc) == f"{code}: {message}"`.
  - `class PromoteStoppedError(ReleaseError)`: `__init__(self, text: str, *, function: str, cause: str, pct: int, new: str, prior: str, demote_failed: bool)`; `str(exc) == text`; the keyword arguments are stored as attributes of the same names.
- Produces, in `lambwright/services/gateway.py`:
  - `@dataclass(frozen=True) class AliasAlarm`: `name: str`, `state: str` (`OK`, `ALARM` or `INSUFFICIENT_DATA`), `period: int | None`, `evaluation_periods: int | None`; property `window -> int` = `(period or 0) * (evaluation_periods or 0)`.
  - `class CloudWatchGateway(Protocol)`: `alias_alarms(self, function_name: str) -> list[AliasAlarm]`.
  - `class BotocraftCloudWatchGateway(profile: str, region: str)`: implements `alias_alarms`. The constructor stores only `profile` and `region` and sets `self._alarms = None`. The first `alias_alarms` call builds `boto3.Session(profile_name=..., region_name=...)` and `MetricAlarm.objects.using(session)`. This matters: `boto3.Session(profile_name=...)` raises `ProfileNotFound` at construction when the profile is missing, and the CLI builds this gateway for every `release` and `promote`, including in tests that have no AWS profile.
  - Mapping from botocraft's optional fields: `name=str(a.AlarmName or "")`, `state=a.StateValue or "INSUFFICIENT_DATA"`, `period=a.Period`, `evaluation_periods=a.EvaluationPeriods`.
- Produces, in `tests/fakes.py`:
  - `alarm(name="x-errors", state="OK", period=60, periods=1) -> AliasAlarm` (`period=None` and `periods=None` are allowed).
  - `FakeCloudWatchGateway(*readings)`: each reading is a `list[AliasAlarm]` or an `Exception` to raise; reads are served in order and the last one repeats; with no readings it returns `[]`. Attribute `calls: list[str]` records each `function_name` before it returns or raises.

- [ ] **Step 1: Raise the floor**

Run: `uv add "botocraft>=0.37.5" --refresh`. Expected: `pyproject.toml` shows `botocraft>=0.37.5` and `uv.lock` resolves 0.37.5 (without `--refresh`, uv's cached index page hides 0.37.5). Run `.venv/bin/python -c "from botocraft.services.cloudwatch import MetricAlarmManager as M; print(M.list_for_metric)"`. Expected: prints the function.

- [ ] **Step 2: Write the failing gateway tests** in `tests/test_cloudwatch_gateway.py`. Build the gateway, then replace its manager with a stub (`gw._alarms = Stub`) exposing `list_for_metric(MetricName, Namespace, *, Dimensions)`.
  - `test_alias_alarms_asks_for_each_metric_with_exact_dimensions`: stub records calls; assert the three `MetricName` values are `Errors`, `Throttles`, `Duration` (in that order), `Namespace == "AWS/Lambda"`, and every call's dimensions are `[("FunctionName", "p-hello-test"), ("Resource", "p-hello-test:live")]` in that order.
  - `test_alias_alarms_merges_by_name_and_maps_fields`: stub returns the same alarm name for two metrics plus one other; result has two `AliasAlarm`, sorted by name, with `state`, `period`, `evaluation_periods` copied from `StateValue`, `Period`, `EvaluationPeriods`.
  - `test_alias_alarms_returns_empty_when_none`.
  - `test_botocore_error_becomes_alarm_read_error`: stub raises `botocore.exceptions.NoCredentialsError()`; assert `AlarmReadError` with `code == "NoCredentialsError"` and `message` equal to `str(exc)`.
  - `test_client_error_becomes_alarm_read_error`: stub raises `botocore.exceptions.ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}}, "DescribeAlarmsForMetric")`; assert `AlarmReadError` with `code == "AccessDenied"`, `message == "nope"`.
  - `test_construction_builds_no_session`: constructing `BotocraftCloudWatchGateway("no-such-profile", "us-west-2")` does not raise and leaves `gw._alarms is None`.
  - exceptions: `test_alarm_read_error_str`, `test_promote_stopped_error_is_release_error_with_fields`.

- [ ] **Step 3: Run to verify failure.** Run: `.venv/bin/pytest tests/test_cloudwatch_gateway.py -v`. Expected: FAIL (ImportError for `AliasAlarm`).

- [ ] **Step 4: Implement** the exceptions, `AliasAlarm`, `CloudWatchGateway` and `BotocraftCloudWatchGateway` as specified above. Botocraft's `Dimensions` argument is a list of `CloudWatchDimension` (from `botocraft.services.cloudwatch`). Catch `botocore.exceptions.ClientError` (code and message from `response["Error"]`) and `botocore.exceptions.BotoCoreError` (code `type(exc).__name__`, message `str(exc)`), because an expired SSO token or missing credentials raise the latter and must reach Preflight as exit 2. The docstring states the IAM action `cloudwatch:DescribeAlarmsForMetric`, that only metric alarms are found, and that the dimension match is exact. Add the fake and helper to `tests/fakes.py`.

- [ ] **Step 5: Run to verify it passes.** Run: `.venv/bin/pytest tests/test_cloudwatch_gateway.py -v`. Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml uv.lock lambwright/exc.py lambwright/services/gateway.py tests/fakes.py tests/test_cloudwatch_gateway.py
git commit -m "FEAT: CloudWatch gateway for Alias alarms (botocraft 0.37.5)"
```

---

### Task 2: `AliasAlarmGuard` and the Preflight problems

**Files:**
- Create: `lambwright/services/alias_alarms.py`
- Create: `tests/test_alias_alarms.py`

**Interfaces:**
- Consumes: `CloudWatchGateway`, `AliasAlarm`, `AlarmReadError` (Task 1); `FakeCloudWatchGateway`, `alarm` (Task 1).
- Produces:
  - `def format_number(value: float) -> str`: whole values print without a decimal point (`300.0` and `300` -> `"300"`), others keep theirs (`0.5` -> `"0.5"`). Use `float(value).is_integer()` then `str(int(value))`, because `int.is_integer` does not exist before Python 3.12. Task 3 reuses it for percentages.
  - `class AliasAlarmGuard(gateway: CloudWatchGateway)`:
    - `preflight(self, function_name: str, interval: float) -> list[str]`: the problem texts of ADR 0010 "Messages", in this order, or `[]`. If the read raises `AlarmReadError`, the only problem is the unreadable one.
    - `read(self, function_name: str) -> list[AliasAlarm]`: one discovery; lets `AlarmReadError` through.
    - `@staticmethod fired(alarms: list[AliasAlarm]) -> list[str]`: sorted names of alarms whose state is `ALARM`.

Problem texts are copied from ADR 0010 verbatim, with `{interval}` and `{minimum}` through `format_number`. Alarms whose window is longer than `interval` are listed sorted by name as `alarm {name} ({period}s x {periods} = {window}s)` clauses joined by `, `, after `the window of ` and before `, so it cannot see a Step's traffic; use --interval {minimum} or longer`; `{minimum}` is the largest window. One alarm gives `--interval 60s is shorter than the window of alarm x-errors (60s x 3 = 180s), so it cannot see a Step's traffic; use --interval 180 or longer`.

- [ ] **Step 1: Write the failing tests** in `tests/test_alias_alarms.py`, asserting exact strings:
  - `test_no_alarms_found`: gateway reading `[]` gives `["no alarms found for alias live, so a gradual Promote has no safety net (looked for AWS/Lambda Errors, Throttles and Duration with FunctionName=p-hello-test and Resource=p-hello-test:live)"]`.
  - `test_already_in_alarm_names_sorted`: two ALARM alarms `b-errors`, `a-errors` give `alias live is already in ALARM (a-errors, b-errors), so a gradual Promote will not start`.
  - `test_ok_and_insufficient_data_are_clean`: one alarm `OK` and one `INSUFFICIENT_DATA`, both of window 60, `interval=300`: `[]` problems.
  - `test_interval_shorter_than_window`: alarm `x-errors` period 60, periods 3, `interval=60` gives the third problem with `180s`, `--interval 180 or longer`.
  - `test_interval_equal_to_window_is_allowed`.
  - `test_two_short_alarms_list_both_and_use_largest_window`: alarms `b-errors` (300 x 1) and `a-errors` (60 x 3) with `interval=60` give exactly `--interval 60s is shorter than the window of alarm a-errors (60s x 3 = 180s), alarm b-errors (300s x 1 = 300s), so it cannot see a Step's traffic; use --interval 300 or longer`.
  - `test_interval_prints_whole_seconds` (`interval=300.0` against a window of 900 prints `--interval 300s is shorter ... use --interval 900 or longer`, never `300.0`) and `test_fractional_interval_keeps_decimals` (`0.5`).
  - `test_missing_period_counts_as_zero_window` (Review Focus 2): `period=None` never refuses.
  - `test_all_problems_reported_together`: an alarm already in ALARM with a long window gives both problems, in the ADR order (ALARM before interval).
  - `test_unreadable_is_the_only_problem`: gateway raises `AlarmReadError("AccessDenied", "no")` gives `["cannot read the alarms for alias live (AccessDenied: no); needs cloudwatch:DescribeAlarmsForMetric"]`.
  - `test_read_lets_alarm_read_error_through`; `test_fired_sorted`.

- [ ] **Step 2: Run to verify failure.** Run: `.venv/bin/pytest tests/test_alias_alarms.py -v`. Expected: FAIL (module missing).

- [ ] **Step 3: Implement** `lambwright/services/alias_alarms.py` as specified. Stateless; one private method per problem.

- [ ] **Step 4: Run to verify it passes.** Run: `.venv/bin/pytest tests/test_alias_alarms.py -v`. Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add lambwright/services/alias_alarms.py tests/test_alias_alarms.py
git commit -m "FEAT: AliasAlarmGuard builds the gradual-Promote Preflight problems"
```

---

### Task 3: `GradualPromote` execution object

**Files:**
- Create: `lambwright/services/gradual_promote.py`
- Create: `tests/test_gradual_promote.py`
- Modify: `tests/fakes.py` (receives `FakeGateway`), `tests/test_release_service.py` (imports it)

**Interfaces:**
- Consumes: `LambdaGateway` (`get_alias`, `set_alias`), `AliasAlarmGuard`, `PromoteStoppedError`, `AlarmReadError`, `ConflictError`, `AliasState`, `format_number` (Task 2).
- Produces: `class GradualPromote`:
  - `__init__(self, gateway: LambdaGateway, guard: AliasAlarmGuard, *, function_name: str, version: str, prior: str, steps: list[int], interval: float, say: Callable[[str], None], sleep: Callable[[float], None])`. `steps` is already validated and has more than one entry.
  - `run(self) -> None`.

**Behavior of `run()`** (ADR 0010; each numbered item is a method of at most 60 lines):
1. For each `pct` in `steps[:-1]`: `set_alias(fn, "live", prior, {version: pct / 100})`; say `{fn}: {pct}% -> {version}`; `sleep(interval)`; then the Alias-changed check; then the alarm read. The **first** `set_alias` is outside the `try` of item 7: if it raises, nothing is known to have moved, the original error propagates and no Demote is attempted.
2. The Alias-changed check reads `get_alias`; it differs when the primary Version is not `prior` or the routing keys are not exactly `{version}` or the weight is not `math.isclose(weight, pct / 100, abs_tol=1e-9)`. On a difference raise `ConflictError` with the ADR text `{fn}: live was changed during the Promote, so it was not demoted; expected version {prior} sending {pct}% to version {new}, found version {found} {routing}`; do not Demote. Example: `p-hello-test: live was changed during the Promote, so it was not demoted; expected version 2 sending 10% to version 4, found version 3 with no routing`.
3. The alarm read uses `guard.read`. `fired` non-empty: stop with cause `alarm fired at {pct}% of version {new}: {names}`. `AlarmReadError`: cause `could not read the alarms at {pct}% of version {new} ({code}: {message})`. Empty list: cause `no alarms found for alias live at {pct}% of version {new}`. All OK or INSUFFICIENT_DATA: say `{fn}: alarms OK at {pct}%` and continue.
4. Stop = Demote then raise `PromoteStoppedError`. Message on success: `{fn}: {cause}; demoted live to version {prior}`. The progress line `{fn}: demoting live to version {prior}` is said by `_demote` itself, so every Demote path says it.
5. Demote = `set_alias(fn, "live", prior)` then `get_alias`; success needs primary `prior` and empty routing. Otherwise, or if either call raises an `Exception`, the Demote failed: raise `PromoteStoppedError` with `demote_failed=True` and text `{fn}: {cause}, and demoting live to version {prior} failed ({detail}); live may still send {pct}% of traffic to version {new}`, chained `from` the original exception when there is one. A non-`Exception` `BaseException` raised inside the Demote (a second Ctrl-C) propagates as it is; the Demote is not re-entered. `{detail}` is `{Code}: {Message}` when the exception has `response["Error"]` (read with `getattr`, so the service never imports botocore), else `{TypeName}: {text}`; for a read-back mismatch it is `live is still version {found} {routing}`. For an unexpected exception the `{cause}` is `str(exc)`, or its class name when that is empty.
6. After the final `steps[-1]` move: `set_alias(fn, "live", version)`; say `{fn}: live -> {version}`; **no alarm read**.
7. One `try` wraps everything after the first split's write, up to and including the final `set_alias` (the final `say` is after it, so a failing progress callback never Demotes a finished Promote). Any `BaseException` in it, other than the `ConflictError` of item 2 and the `PromoteStoppedError` of item 4, Demotes (item 5, cause as above) and then re-raises the original exception unchanged.
`{routing}` is `with no routing`, or one `sending {w}% to version {v}` per entry sorted by version and joined with `, `; `{w}` is `format_number(round(weight * 100, 2))`, so `0.07` prints `7`.

All tests construct `GradualPromote` directly over `FakeGateway`, `FakeCloudWatchGateway` and a recording `sleep`. First move the existing `FakeGateway` class unchanged from `tests/test_release_service.py` into `tests/fakes.py` and import it back (it already records alias writes in `calls` and serves them from `get_alias`); tests inject faults by assigning to instance attributes, for example `gw.set_alias = raiser`. Live starts at version `"2"` (prior), new Version `"4"`, with a stray Version `"3"` that lambwright did not publish.

- [ ] **Step 1: Write the failing tests** in `tests/test_gradual_promote.py`:
  - `test_all_ok_moves_through_every_step`: steps `[10, 50, 100]`, readings all `[alarm()]`; `gw.calls` alias writes are `("alias","2",{"4":0.1})`, `("alias","2",{"4":0.5})`, `("alias","4",None)`; sleeps are `[interval, interval]`; CloudWatch `calls` length is 2 (no read after the final move); progress has `p-hello-test: alarms OK at 10%` and `... at 50%`.
  - `test_single_partial_step_reads_once` (Review Focus 1): steps `[50, 100]`, one CloudWatch read.
  - `test_mixed_ok_and_insufficient_data_continue`: readings `[alarm("a-errors","OK"), alarm("b-throttles","INSUFFICIENT_DATA")]` at every Step; the Promote completes.
  - `test_alarm_at_step_one_demotes_to_prior`: reading `[alarm("x-errors", "ALARM")]` at 10%; raises `PromoteStoppedError`; `str(exc) == "p-hello-test: alarm fired at 10% of version 4: x-errors; demoted live to version 2"`; final `gw.alias == AliasState("2")`; the last alias write is `("alias", "2", None)`; fields `pct == 10`, `new == "4"`, `prior == "2"`, `demote_failed is False`.
  - `test_alarm_at_last_non_final_step`: steps `[10, 50, 100]`, OK then ALARM; message says `50%`; no write to 100 ever.
  - `test_restore_uses_recorded_prior_not_highest_below_live`: set `gw.versions = ["1","2","3","4"]` and `gw.list_versions = lambda n: (_ for _ in ()).throw(AssertionError("list_versions must not be called"))`; the Demote goes to `"2"`, never `"3"` (assert on `("alias", "2", None)`).
  - `test_multiple_alarms_listed_sorted`.
  - `test_alarms_vanishing_mid_promote_fail_closed`: first read `[alarm()]`, second `[]`; message `... no alarms found for alias live at 50% of version 4; demoted live to version 2`.
  - `test_unreadable_mid_promote_fails_closed`: reading raises `AlarmReadError("AccessDenied","no")`; message `p-hello-test: could not read the alarms at 10% of version 4 (AccessDenied: no); demoted live to version 2`.
  - `test_changed_alias_stops_without_writing` (exit 4 contract): the fake's alias is set to `AliasState("3")` during the sleep; `ConflictError` with the ADR text; `gw.calls` shows no write after the split; CloudWatch not read.
  - `test_changed_routing_is_detected`.
  - `test_float_weights_compare_with_tolerance` (Review Focus 3): steps `[7, 100]`; the fake serves `AliasState("2", {"4": 0.07 + 1e-12})`; no `ConflictError`. And `test_wrong_weight_or_wrong_version_is_a_change`: weight `0.2` at 10%, and a routing key `"5"`, each raise `ConflictError`.
  - `test_first_split_failure_does_not_demote`: the first `set_alias` raises `RuntimeError("boom")`; it propagates; `gw.calls` has no write and `PromoteStoppedError` is never raised.
  - `test_failing_progress_after_final_move_does_not_demote`: `say` raises on the line `p-hello-test: live -> 4`; `gw.alias.version == "4"` afterwards.
  - `test_non_aws_demote_error_renders_type_and_text`: the Demote's `set_alias` raises `RuntimeError("boom")`; text contains `(RuntimeError: boom)`; `exc.__cause__` is the original stop cause when there was one.
  - `test_lambda_error_on_next_step_demotes_and_reraises`: `set_alias` raises `RuntimeError("boom")` on the second split; the same `RuntimeError` propagates; live ends at prior.
  - `test_keyboard_interrupt_during_sleep_demotes_and_reraises` (Review Focus 5): `sleep` raises `KeyboardInterrupt`; Demote done; `KeyboardInterrupt` propagates.
  - `test_failure_of_final_move_demotes`.
  - `test_demote_read_back_mismatch_reports_failure`: after the Demote write the fake still reports `AliasState("2", {"4": 0.1})`; `demote_failed is True`; text ends `and demoting live to version 2 failed (live is still version 2 sending 10% to version 4); live may still send 10% of traffic to version 4`.
  - `test_demote_call_error_reports_failure`: the Demote's `set_alias` raises `botocore.exceptions.ClientError({"Error": {"Code": "AccessDenied", "Message": "no"}}, "UpdateAlias")`; text contains `(AccessDenied: no)`.
  - `test_progress_lines_on_stop`: `p-hello-test: demoting live to version 2` is said before the Demote, also on the Lambda-error path.

- [ ] **Step 2: Run to verify failure.** Run: `.venv/bin/pytest tests/test_gradual_promote.py -v`. Expected: FAIL (module missing).

- [ ] **Step 3: Implement** `GradualPromote` per the behavior list. `run()` is the only public method; private methods `_split`, `_assert_unchanged`, `_check_alarms`, `_stop`, `_demote`, `_describe_alias`, `_aws_detail`. Raise `ConflictError` directly and let an `except (ConflictError, PromoteStoppedError): raise` clause come before the `except BaseException` clause. Because `_demote` is called from the handler, an exception inside it does not re-enter the `try`.

- [ ] **Step 4: Run to verify it passes.** Run: `.venv/bin/pytest tests/test_gradual_promote.py -v`. Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add lambwright/services/gradual_promote.py tests/test_gradual_promote.py tests/fakes.py tests/test_release_service.py
git commit -m "FEAT: GradualPromote reads alarms between Steps and Demotes to the prior Version"
```

---

### Task 4: Wire `ReleaseService` (Preflight, instant paths, handoff)

**Files:**
- Modify: `lambwright/services/release_service.py` (`__init__`; `release`, including its call `self.promote(name, version, steps=steps, interval=interval, published=True)` at the end; `_run_preflight`; `promote`)
- Modify: `tests/test_release_service.py` (update `test_gradual_promote_shifts_then_clears_routing`; add tests)

**Interfaces:**
- Consumes: `AliasAlarmGuard`, `GradualPromote`, `CloudWatchGateway`.
- Produces:
  - `ReleaseService.__init__` gains `cloudwatch: CloudWatchGateway | None = None` (after `classifier`; documented in `Args:`).
  - `promote(self, function_name: str, version: str, *, steps: list[int] | None = None, interval: float = 300, published: bool = False) -> None`; `release(..., interval: float = 300)`. `published` is for `release` to say the Version was just published.
  - Private: `_check_steps(steps)` (raises `ReleaseError("steps must increase and end at 100, e.g. 10,50,100")`), `_is_gradual(steps) -> bool` (`len(steps) > 1`), `_alarm_problems(name, steps, interval) -> list[str]` (empty when instant; raises `ReleaseError` when gradual and `cloudwatch is None`), `_run_preflight(spec, extra: Sequence[str] = ())` (the extra problems are appended after the check problems, in the one `preflight failed:` line; the early return is `if self._preflight is None and not extra: return`, so alarm problems are reported even when the service has no Preflight object, as in most of these tests). The service's `interval` defaults become 300 to match the CLI.

**Order inside `promote`:** `_check_steps` (only when `steps`), `get_alias`, the `current == version` early return, instant path (not gradual: one `set_alias` and the `live -> {version}` line, as today), alarm Preflight, `GradualPromote(...).run()`. A non-empty problem list raises `PreflightError(redact(f"{fn}: preflight failed: " + "; ".join(problems)))`, with `version {new} was published, but live did not move` appended as the last problem when `published`.

**Order inside `release`:** when `promote` is true: `_check_steps`, then `alarm_problems`, then `_run_preflight(spec, alarm_problems)` which merges them after the existing check problems into the one line, then pinning and everything else as today. With `promote=False` none of this runs.

- [ ] **Step 1: Write the failing tests** in `tests/test_release_service.py` (service built with `ReleaseService(gw, sleep=..., cloudwatch=FakeCloudWatchGateway(...))`):
  - `test_gradual_promote_shifts_then_clears_routing` (existing): now passes a fake with an OK alarm and `interval=300`; same assertions.
  - `test_instant_promote_makes_zero_cloudwatch_calls`: `promote("p", "3")` and `promote("p", "3", steps=[100])` with a gateway whose reading raises; `cloudwatch.calls == []`.
  - `test_release_no_promote_makes_zero_cloudwatch_calls` (`steps=[10,100]`, `promote=False`).
  - `test_demote_makes_zero_cloudwatch_calls`.
  - `test_promote_live_already_version_makes_no_cloudwatch_call`.
  - `test_invalid_steps_rejected_before_alarm_preflight`: `steps=[50, 10, 100]` raises `ReleaseError`; `cloudwatch.calls == []`; and on `release`, `gw.calls == []`.
  - `test_promote_no_alarms_is_preflight_error`: `PreflightError` starting `p-hello-test: preflight failed: no alarms found`; `gw.calls` holds no alias write.
  - `test_promote_alarm_already_firing_refused`, `test_promote_interval_too_short_refused` (assert the full line).
  - `test_promote_unreadable_alarms_refused`.
  - `test_gradual_without_cloudwatch_gateway_is_release_error` (before any alias write).
  - `test_release_steps_runs_alarm_preflight_before_any_write`: no alarms gives `PreflightError` and `gw.calls == []` (no `code`, no `publish`).
  - `test_release_steps_refuses_short_interval_before_any_write`: a window of 180 with `interval=60` gives `PreflightError` with the interval text and `gw.calls == []`.
  - `test_release_steps_merges_problems_into_one_line`: shell missing (extend the existing `pre_svc` helper with a `cloudwatch=` argument that it passes to `ReleaseService`) plus no alarms gives one `preflight failed:` line with both, check problems first.
  - `test_release_steps_checks_alarms_twice` (double Preflight): the fake's reading history is `[alarm()]` (release), `[alarm()]` (promote), `[alarm()]` (Step 10); with steps `[10, 100]` the fake's `calls` has three entries.
  - `test_post_publish_preflight_failure_says_version_published`: first read OK, second read `[alarm("x-errors","ALARM")]`; `PreflightError` text ends `...; version 3 was published, but live did not move`; `("publish","3")` is in `gw.calls`, no alias write.
  - `test_release_steps_alarm_stop_raises_promote_stopped`: a Step alarm stops the Release with `PromoteStoppedError` and `live` back at `"2"`.

- [ ] **Step 2: Run to verify failure.** Run: `.venv/bin/pytest tests/test_release_service.py -v`. Expected: FAIL (the new keyword and behaviors are missing).

- [ ] **Step 3: Implement** the changes. `promote` keeps its two-line docstring plus `Raises:` for `ReleaseError`, `PreflightError`, `PromoteStoppedError`, `ConflictError`. Update the `release` docstring's `Raises:`. The class docstring `Args:` gets `cloudwatch`.

- [ ] **Step 4: Run the whole service suite.** Run: `.venv/bin/pytest tests/test_release_service.py tests/test_gradual_promote.py tests/test_alias_alarms.py tests/test_preflight.py -v`. Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add lambwright/services/release_service.py tests/test_release_service.py
git commit -m "FEAT: gradual Promote runs the alarm Preflight and hands off to GradualPromote"
```

---

### Task 5: CLI (gateway, default interval, demote hint, exit codes)

**Files:**
- Modify: `lambwright/cli/release.py` (`_context`, `release`, `promote`)
- Modify: `tests/test_cli_exit_codes.py`, `tests/test_cli_commands.py`

**Interfaces:**
- Consumes: `BotocraftCloudWatchGateway`, `ReleaseService(cloudwatch=...)`, `PromoteStoppedError`.
- Produces: `_context(..., release=False, alarms=False)`; when `alarms` the `ReleaseService` gets `BotocraftCloudWatchGateway(env.profile, env.region)`. `release` and `promote` pass `alarms=True`; `demote` and `plan` never do. `--interval` is `type=float, default=300, show_default=True` on both commands, with help text `Seconds between Steps; must be at least the longest Period x EvaluationPeriods of the Alias alarms.` The `--steps` help text notes that a gradual Promote reads the Alias alarms and Demotes if one fires.
- In `release.go()` and `promote.go()`, a `PromoteStoppedError` with `demote_failed` is re-raised as `ReleaseError(f"{exc}; run: lambwright demote {environment} --function {spec.name} --version {exc.prior}") from exc`; any other `PromoteStoppedError` propagates unchanged.

- [ ] **Step 1: Write the failing tests.** Follow the `_patch(monkeypatch, gateway, ecr)` pattern in `tests/test_cli_exit_codes.py`, and also `monkeypatch.setattr(release_cli, "BotocraftCloudWatchGateway", lambda profile, region: fake)` with a `FakeCloudWatchGateway`. The existing `Gw`/`NoAliasGw` doubles cannot serve a gradual Promote, so add `class AliasGw(FakeGateway)` with `__init__(self, profile, region)` (it serves live `"2"` and Version `"3"`), and `class DemoteFailsGw(AliasGw)` whose `set_alias` raises `RuntimeError("boom")` when called with `routing=None` and Version `"2"`. The CLI passes no `sleep`, so these tests use `--interval 0` and alarms built with `period=None` (window 0); the interval refusal is covered in Task 4:
  - `test_alarm_stop_exits_1_with_message`: stderr contains `alarm fired at 10% of version`; exit code 1.
  - `test_no_alarms_exits_2`: exit code 2, `preflight failed: no alarms found`.
  - `test_unreadable_alarms_exit_2` (Preflight) and `test_changed_alias_exits_4`.
  - `test_demote_failure_appends_command`: stderr ends `; run: lambwright demote <env> --function <key> --version 2`.
  - `test_instant_promote_builds_no_cloudwatch_calls`: the patched fake records zero calls for `promote --version 3`, `release --no-promote` and `demote`.
  - `test_default_interval_is_300`: `{p.name: p.default for p in cmd.params}["interval"] == 300` for both `release` and `promote` (import them from `lambwright.cli.release`), and `inspect.signature(ReleaseService.promote).parameters["interval"].default == 300` (the CLI and service defaults agree).

- [ ] **Step 2: Run to verify failure.** Run: `.venv/bin/pytest tests/test_cli_exit_codes.py tests/test_cli_commands.py -v`. Expected: the new tests FAIL.

- [ ] **Step 3: Implement** as specified. The CLI holds no alarm logic.

- [ ] **Step 4: Run the whole suite**, because every CLI test that runs `release` or `promote` now builds the new gateway (it must not need an AWS profile). Run: `.venv/bin/pytest -q`. Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add lambwright/cli/release.py tests/test_cli_exit_codes.py tests/test_cli_commands.py
git commit -m "FEAT: CLI builds the CloudWatch gateway for gradual Promote; interval defaults to 300"
```

---

### Task 6: Documentation

**Files:**
- Modify: `docs/spec/v1.md`, `CONTEXT.md`, `doc/source/adr/0004-alias-moved-by-lambwright-instant-or-gradual.rst`, `doc/source/overview/usage.rst`, `ownership.rst`, `faq.rst`, `doc/source/changelog.rst`, `docs/superpowers/plans/2026-12-08-spec-backlog-lookups-validate-plan-status.md` (the "Missing" row near line 48)
- Create: `doc/source/overview/alias_alarms.rst`; add `overview/alias_alarms` to the toctree in `doc/source/index.rst` (after `overview/usage`)

Tone for user-facing text that sets expectations (the alarm contract, why a Promote was refused): kind but firm.

- [ ] **Step 1: `docs/spec/v1.md`.** Promote section: the algorithm (validate Steps, early return, alarm Preflight, split, wait, Alias-changed check, alarm read, Demote), discovery by metric and dimensions, the four Preflight checks, the interval rule, the Demote target, no check after the last move, no state file. Commands table: `--interval` default 300 on `release` and `promote`. Add an IAM section (`cloudwatch:DescribeAlarmsForMetric`, `Resource: "*"`, only for gradual Promotes), an exit-code table (rows of ADR 0010 "Exit codes"), the message strings verbatim, `botocraft>=0.37.5` in "AWS access", and the Open items (post-final check, `plan --steps`, `SIGTERM` handler).
- [ ] **Step 2: `CONTEXT.md`.** New term **Alias alarm**: a metric alarm on `AWS/Lambda` `Errors`, `Throttles` or `Duration` with exactly the dimensions `FunctionName=<function>` and `Resource=<function>:live`, owned by Terraform. Adjust **Step** (a gradual Promote checks the Alias alarms after each partial Step), **Demote** (also done automatically, to the recorded prior Version) and **Preflight** (a gradual Promote adds the alarm checks). "Rollback" stays on the avoid list.
- [ ] **Step 3: ADR 0004** gets a short note: ADR 0010 defines the alarm check and the Demote; the instant/gradual choice is unchanged.
- [ ] **Step 4: `alias_alarms.rst`** (new): the contract for Terraform authors (namespace, three metrics, exact dimensions, `notBreaching`), the interval rule with a worked example (60 s x 3 periods needs `--interval 180`, and why a margin is advised), the IAM statement, the messages, what to do after an automatic Demote, and the Known limits of ADR 0010 stated plainly.
- [ ] **Step 5: `usage.rst`, `ownership.rst`, `faq.rst`.** The gradual flow and the 300 default; that alarms belong to Terraform and lambwright only reads them; FAQ entries: "Why was my gradual Promote refused?" (each of the four causes with its fix) and "What happens when an alarm fires?".
- [ ] **Step 6: Changelog.** Under the open heading, no version bump: gradual Promote now reads Alias alarms and Demotes; new IAM action; botocraft floor 0.37.5; **default `--interval` is now 300 (was 60)**; `--steps` is validated before `release` writes anything; `--steps 100` is an instant Promote.
- [ ] **Step 7: Plan-status.** In the "Missing" row (line 48) mark the alias-alarm check implemented, and remove "alarm-driven gradual Promote and auto-Demote" from the "Not in this plan" line (51); link ADR 0010 and this plan.
- [ ] **Step 8: Build the docs.** Run: `make docs-html` (it opens a browser; if that is unwanted use the Sphinx command inside that target). Expected: no new warnings; the new page is in the toctree.
- [ ] **Step 9: Commit**

```bash
git add docs doc CONTEXT.md
git commit -m "DOCS: gradual Promote alarms (spec, glossary, overview, FAQ, changelog)"
```

---

### Task 7: Quality gate, graph, evidence

- [ ] **Step 1:** `.venv/bin/ruff check lambwright tests` and `.venv/bin/ruff format --check lambwright tests`. Expected: clean for touched files.
- [ ] **Step 2:** `.venv/bin/mypy lambwright`. Expected: no new errors.
- [ ] **Step 3:** `make napoleon-gate`. Expected: no new violations. Report any pre-existing or unrelated failure separately.
- [ ] **Step 4:** `.venv/bin/pytest -q`. Expected: all PASS.
- [ ] **Step 5:** `graphify update .`.
- [ ] **Step 6:** Run the gauntlet skill for the evidence report (it touches a public CLI surface and an Alias that moves production traffic).
- [ ] **Step 7:** Final report to the user, containing: CLI behavior and exit codes for each failure path, the exact IAM actions, the exact Preflight and Demote message text, and the interpretations made (`--steps 100` is instant; INSUFFICIENT_DATA is OK; the interval rule refuses; fail closed on unreadable or vanished alarms; Alias-changed stops with exit 4; Demote on any exception; post-publish Preflight is exit 2; default interval 300; no state file). State that a live read-only call has not been run against AWS and offer one against the `sso-imss-ai-test` account.
- [ ] **Step 8: Commit** any formatting fixes: `git commit -am "CHORE: ruff and napoleon clean-up for alarm-driven Promote"`.
