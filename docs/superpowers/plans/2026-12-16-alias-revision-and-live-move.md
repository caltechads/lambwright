# Alias RevisionId and Live move: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every alias write sends the `RevisionId` it is still acting on, and a Live move records the Version, the UTC time, and the caller on the Function.

**Architecture:** `AliasState` carries the revision and the alias ARN from `GetAlias`. `set_alias` sends that revision and returns the revision `UpdateAlias` gives back. `ReleaseService` and `GradualPromote` choose which revision to send; they do not read a fresh one before a later Step or an automatic Demote. A `LiveMoveRecorder` runs only after an update that leaves `live` on one Version with empty routing. The caller takes the UTC time on the line after that `UpdateAlias` returns. The recorder then reads the alias once more and, only if that read still matches, writes `lambwright:live` and `lambwright:actor`. That confirming read is not stored as a revision.

**Tech Stack:** Python 3.11+ , botocraft (`LambdaAlias.RevisionId`, `CallerIdentity`, the Lambda client's `tag_resource` / `untag_resource` / `list_tags`). Do not bump botocraft in this plan. If `pyproject.toml` already requires `botocraft>=0.38.1` because the show plan landed first, leave that pin. Do not downgrade it, and do not migrate `get()` in this plan.

**Spec:** `doc/source/adr/0012-alias-writes-send-the-revision-id-they-read.rst` and `doc/source/adr/0011-live-move-recorded-on-the-function.rst`. Read both first. ADR 0010's Demote target (while `live` is split, return to the Version the alias already points at) stays as implemented.

## Global Constraints

- Use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. No new package.
- Only `lambwright/services/gateway.py` touches botocraft, boto3, or botocore.
- Do not assign `LambdaFunction.Tags`. That push sends the whole tag map. Call `tag_resource` / `untag_resource` with only the keys named below. `TagResource` merges; `UntagResource` deletes one key.
- Tag and list on the unqualified function ARN (drop a `:version` or `:alias` suffix). Botocraft's `LambdaTagHelper._taggable_arn` is the rule; duplicate that cut in the gateway rather than importing the private helper.
- Methods stay at or under 60 lines. Napoleon docstrings. `#:` on new dataclass fields.
- The word is **Demote** or **Live move**, never "rollback".
- A `PreconditionFailedException` becomes `ConflictError` (exit 4). Do not Demote after it, and do not retry the Demote against a new revision.
- The open tag window is accepted: a move between the confirming `GetAlias` and `TagResource` can leave the tags naming this command's Version. `show` hides that record because the ARN no longer matches `live`. Do not add a lock, a lease, or a second write to close the window.
- This plan creates `lambwright/services/live_move.py`, including `parse_live_move`. The show plan imports that function and does not create the file.
- `revision=""` means "do not send `RevisionId`". It exists so Task 1 does not change Promote or Demote. Task 2's production calls never pass it. Botocraft's `update` forwards every non-`None` field, so an empty string must be left unset, not sent.
- Do not bump the version. Changelog entry goes under the open `0.2.0` heading. Commit subjects use `FEAT:`, `FIX:`, `DOCS:`, `TEST:`. Do not push.
- After every task: `.venv/bin/ruff check` and `ruff format --check` on the touched files, and `.venv/bin/mypy` on `lambwright`. After the last task: `make napoleon-gate` and `graphify update .`.

## Review Focus

1. A Release's alias write uses the revision from the `GetAlias` before `update_code`, not a later read. `--expect-live` is that same read. Task 2.
2. A later Step and the automatic Demote send the revision returned by this command's last `UpdateAlias`. A `GetAlias` during the wait must not replace it. Task 2.
3. `PreconditionFailedException` on a later Step raises `ConflictError` and does not Demote. The same error on the automatic Demote propagates as `ConflictError`, not `PromoteStoppedError`. Task 2.
4. Tags are written only when the confirming read still shows the one Version just set and empty routing. A mismatch leaves the tags alone. Task 3.
5. If `GetCallerIdentity` fails, `lambwright:actor` is removed first. `lambwright:live` is written only when that removal succeeds. Task 3.
6. A partial Step writes no tags. `release --no-promote` writes no tags. Task 3.
7. A Demote while routing is set still returns to the primary and clears routing, and that success is a Live move. Task 3.

---

### Task 1: Send `RevisionId` on every alias update

**Files:**
- Modify: `lambwright/services/gateway.py` (`AliasState`, `alias_model`, `set_alias`, `_alias`)
- Modify: `tests/fakes.py` (`FakeGateway`)
- Test: `tests/test_gateway_alias.py` (create)

**Interfaces:**
- `AliasState` gains `revision: str = ""` and `arn: str = ""` (the `AliasArn`). `AliasState("2")` and `AliasState("2", {"3": 0.4})` keep working.
- `get_alias` copies `RevisionId` and `AliasArn` onto those fields. A missing `RevisionId` stays `""`.
- The `LambdaGateway` protocol and `BotocraftGateway.set_alias` gain `*, revision: str = ""` and return `str`. Do not change `release_service.py` or `gradual_promote.py` in this task.
- `alias_model` sets `RevisionId` only when `revision` is non-empty. Botocraft's `LambdaAliasManager.update` already forwards that field (`lambda_.py` around the `update_alias` call).
- `set_alias` still calls `_alias` first so a missing alias raises `LookupError`. The `RevisionId` on the update is the caller's argument, not the revision `_alias` just read. Return the response's `RevisionId`.
- `PreconditionFailedException` (`ClientError` code) raises `ConflictError` whose text is `{function_name}: live was changed, so it was not updated`. Any other `ClientError` propagates.
- `FakeGateway.set_alias` gains `revision: str = ""`. Leave `calls` as `("alias", version, routing)`. Start `gw.revisions` at `[]` and `reject_revision` at `None`. A call with `revision=""` appends nothing, stores `AliasState(version, routing or {})`, and returns `""`. Task 2 stores that return and sends it on the next write, so a generated revision here would stamp later aliases and break `assert gw.alias == AliasState("2")`. `AliasState` equality includes `revision` and `arn`; do not drop those fields to make the old asserts pass. A call with a non-empty revision appends that revision, then stores `revision=f"r{len(gw.revisions)}"` and `arn=gw.alias.arn`, and returns that new revision. Reject only when `reject_revision` is not `None` and equals the revision passed in: raise `ConflictError` with the conflict text and write nothing. A default of `""` would reject every empty write.
- `FakeGateway.get_alias` returns `self.alias`. New tests set `self.alias = AliasState("2", revision="r0", arn="arn:aws:lambda:us-west-2:123:function:f:live")`. Do not change the default `AliasState("2")` existing tests rely on.

- [ ] **Step 1: Write failing tests** in `tests/test_gateway_alias.py`. Build the gateway the way `tests/test_secret_sync.py`'s `lambda_gw` fixture does (`BotocraftGateway.__new__`, then `LambdaAlias.objects.using(session)`), and drive it with `botocore.stub.Stubber`.

```python
ALIAS = {
    "AliasArn": "arn:aws:lambda:us-west-2:123:function:f:live",
    "Name": "live",
    "FunctionVersion": "2",
    "RevisionId": "r-read",
}


def test_get_alias_keeps_revision_and_arn(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response(
            "get_alias", ALIAS, {"FunctionName": "f", "Name": "live"}
        )
        state = lambda_gw.get_alias("f", "live")
    assert state.version == "2"
    assert state.revision == "r-read"
    assert state.arn == ALIAS["AliasArn"]


def test_set_alias_sends_the_callers_revision_and_returns_the_new_one(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response(
            "get_alias", ALIAS, {"FunctionName": "f", "Name": "live"}
        )
        stub.add_response(
            "update_alias",
            {**ALIAS, "FunctionVersion": "3", "RevisionId": "r-next"},
            {
                "FunctionName": "f",
                "Name": "live",
                "FunctionVersion": "3",
                "RoutingConfig": {"AdditionalVersionWeights": {}},
                "RevisionId": "r0",
            },
        )
        assert lambda_gw.set_alias("f", "live", "3", revision="r0") == "r-next"


def test_empty_revision_is_not_sent(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response(
            "get_alias", ALIAS, {"FunctionName": "f", "Name": "live"}
        )
        stub.add_response(
            "update_alias",
            {**ALIAS, "FunctionVersion": "3", "RevisionId": "r-next"},
            {
                "FunctionName": "f",
                "Name": "live",
                "FunctionVersion": "3",
                "RoutingConfig": {"AdditionalVersionWeights": {}},
            },
        )
        lambda_gw.set_alias("f", "live", "3")


def test_precondition_failure_is_a_conflict(lambda_gw):
    with Stubber(lambda_gw._aliases.client) as stub:
        stub.add_response(
            "get_alias", ALIAS, {"FunctionName": "f", "Name": "live"}
        )
        stub.add_client_error("update_alias", "PreconditionFailedException")
        with pytest.raises(ConflictError, match="live was changed"):
            lambda_gw.set_alias("f", "live", "3", revision="r0")


def test_fake_records_a_revision_and_a_rejected_one_writes_nothing():
    gw = FakeGateway()
    gw.alias = AliasState("2", revision="r0", arn=ALIAS["AliasArn"])
    assert gw.set_alias("f", "live", "3", revision="r0") == "r1"
    assert gw.revisions == ["r0"]
    assert gw.calls == [("alias", "3", None)]
    gw.reject_revision = "r1"
    with pytest.raises(ConflictError):
        gw.set_alias("f", "live", "4", revision="r1")
    assert gw.alias.version == "3"
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_gateway_alias.py -v`. Expected: FAIL (`revision` unexpected, or `ConflictError` not raised).

- [ ] **Step 3: Implement** the gateway and fake changes above. Map only `PreconditionFailedException`.

- [ ] **Step 4: Run** the same pytest. Expected: PASS. Then ruff and mypy on the touched files.

- [ ] **Step 5: Commit** `FEAT: send RevisionId on alias updates`.

---

### Task 2: Keep the revision this command is acting on

**Files:**
- Modify: `lambwright/services/release_service.py` (`release`, `promote`, `demote`)
- Modify: `lambwright/services/gradual_promote.py` (`GradualPromote`, `_split`, `_demote`)
- Modify: `tests/fakes.py` (`get_alias` increments `get_count`)
- Modify: `tests/test_gradual_promote.py` (`Run.fail_write` and the two local `set_alias` wrappers in the read-back tests)
- Modify: `tests/test_cli_exit_codes.py` (`DemoteFailsGw.set_alias`)
- Test: `tests/test_release_service.py`, `tests/test_gradual_promote.py`

**Interfaces:**
- `promote(..., *, alias: AliasState | None = None)`. When `alias` is passed, that object is the deciding read: its `version` is `prior` and its `revision` is what the first alias write sends. Do not call `get_alias` again. The CLI does not pass `alias`; `promote` reads once and uses that.
- `release` reads the alias once into an `AliasState` named `previous` before `update_code`. It passes that object into `promote`. `--expect-live` compares `previous.version`. `ReleaseResult` still receives the version string: `ReleaseResult(name, version, previous.version, promoted=promote)`.
- `GradualPromote.__init__` gains `revision: str = ""` after the existing parameters, so `tests/test_gradual_promote.py`'s `Run` keeps constructing. Add the same optional argument to `Run` and pass it through; the default stays `""`. Keep the existing `# noqa: PLR0913` only. Do not add `PLR0917` unless `ruff` reports that code. `_split` and the final `set_alias` pass the stored revision. After each successful `set_alias`, store the returned revision. `_observe`, `_assert_unchanged`, and the read-back `get_alias` inside `_demote` may read the alias to compare version and weights. None of those reads may replace the stored revision.
- The first `_split` is already outside the `try` that Demotes. A `ConflictError` from that first write propagates and does not Demote. A `ConflictError` from a later Step is the same: `run` already re-raises `ConflictError` before the Demote path.
- `_demote` sends the stored revision. `ConflictError` extends `Exception`, so it must be re-raised before the broad handler:

```python
try:
    self._revision = self._gateway.set_alias(
        self._fn, LIVE, self._prior, revision=self._revision
    )
    found = self._gateway.get_alias(self._fn, LIVE)
except ConflictError:
    raise
except Exception as exc:  # noqa: BLE001
    ...
```

- `demote` reads the alias once, chooses the target as it does now (later version refused; routing set means the target is the primary), and sends that read's revision.
- Every local `set_alias` wrapper takes `*args, **kwargs`, forwards them, and returns the real method's return value. `calls` stays a 3-tuple, so `demotes()` keeps comparing `("alias", "2", None)`.
- `FakeGateway.get_alias` increments `get_count`. A test can replace `alias.revision` on the second get. A correct Release never sends that second revision.

- [ ] **Step 1: Write the failing tests**
  - `test_release_promote_sends_the_revision_from_before_the_image_update`: first `get_alias` has revision `r-before`. Wrap `get_alias` so a later call would report `r-during`. After `release`, `gw.revisions == ["r-before"]`.
  - `test_release_expect_live_still_writes_nothing`: existing test stays green; add an assertion that `gw.revisions == []`.
  - `test_later_step_sends_the_revision_the_previous_write_returned`: gradual promote steps `[10, 100]`. Fake returns `r1` then `r2`. `gw.revisions == ["r0", "r1"]` where `r0` is the deciding read. The `get_alias` inside `_assert_unchanged` changes `alias.revision` to `r-stolen` and must not appear in `gw.revisions`.
  - `test_precondition_failure_on_the_first_step_does_not_demote`: the first `set_alias` raises `ConflictError`. No later write runs. `PromoteStoppedError` is not raised.
  - `test_precondition_failure_on_the_next_step_does_not_demote`: second `set_alias` raises `ConflictError`. The alias stays on the first split (`version` still the prior, routing still the first weight). `PromoteStoppedError` is not raised. `ConflictError` is.
  - `test_precondition_failure_on_automatic_demote_is_a_conflict`: alarm fires, Demote's `set_alias` raises `ConflictError`. The exception that escapes is `ConflictError`, not `PromoteStoppedError`.
  - `test_demote_sends_the_revision_it_read`: `gw.revisions == [alias.revision]` and the call is the primary when routing is set.

- [ ] **Step 2: Run** the new tests. Expected: FAIL.

- [ ] **Step 3: Implement.** Thread `alias` and `revision` as specified. `revision` on `GradualPromote` defaults to `""`. Leave the existing `# noqa: PLR0913` as it is unless `ruff` asks for a change.

- [ ] **Step 4: Run** `.venv/bin/pytest tests/test_release_service.py tests/test_gradual_promote.py tests/test_gateway_alias.py -q`. Expected: PASS, including the old Demote and gradual tests.

- [ ] **Step 5: Commit** `FEAT: keep the alias revision a command is acting on`.

---

### Task 3: Record a Live move on the Function

**Files:**
- Create: `lambwright/services/live_move.py`
- Modify: `lambwright/services/gateway.py` (tag, untag, caller, list tags)
- Modify: `lambwright/services/release_service.py` (call the recorder after a qualifying update)
- Modify: `lambwright/services/gradual_promote.py` (recorder after the 100% write and after a successful automatic Demote; not after a partial Step)
- Test: `tests/test_live_move.py`
- Test: extend `tests/fakes.py` with tag and caller fakes

**Interfaces:**
- `LiveMove` frozen dataclass: `version_arn: str`, `at: datetime` (aware UTC), `actor: str | None`. `#:` on each field.
- `format_live_value(version_arn, at) -> str` is `{version_arn} {YYYY-MM-DDTHH:MM:SSZ}`. `parse_live_move(tags: dict[str, str]) -> LiveMove | None`. Keys are exactly `lambwright:live` and `lambwright:actor`. Missing `lambwright:live`, a value that is not `arn + space + Z timestamp`, or a naive timestamp returns `None`. Missing actor with a valid live value returns `actor=None`.
- If `live_move.py` already exists, add the recorder beside `parse_live_move`. Do not change the parser's contract.
- `LiveMoveRecorder.record(function_name, alias_arn, version, *, at: datetime) -> None`. The caller passes `at`, taken with the injected clock on the line after the successful `set_alias` returns and before this method runs. `record` does not read the clock. An empty `alias_arn` is said and returns without a tag call.
- Version ARN: split the alias ARN on `:`. When it has more than 7 parts and part 6 (index 5) is `function`, keep the first 7 parts. That is the unqualified function ARN, the same cut as botocraft's `LambdaTagHelper._taggable_arn`. Do not import that private helper. Append `:{version}` for the value. Example: `arn:aws:lambda:us-west-2:123456789012:function:billing-ingest-test:live` and version `14` become `arn:aws:lambda:us-west-2:123456789012:function:billing-ingest-test:14`. Tag and untag that unqualified ARN.
- Order inside `record`: `get_alias`. Do not write that alias's revision anywhere the next `set_alias` would read. If `version` differs or `routing` is non-empty, `say` `{function_name}: live move not recorded; live changed` and return. Otherwise read the caller, then write tags using the `at` the caller passed.
- Caller present: one `tag_resource` with both keys. Caller absent (`None`, or the call raised): `untag_resource` key `lambwright:actor`, and only if that returns, `tag_resource` with `lambwright:live` alone. If the untag raises, `say` the error and do not write `lambwright:live`.
- A tag or untag `ClientError` is said and not raised. The alias update is already done.
- `LambdaGateway` gains `tag_keys(function_arn, tags: dict[str, str])`, `untag_keys(function_arn, keys: list[str])`, `list_tags(function_arn) -> dict[str, str]` (`{}` on `AccessDeniedException` only; other `ClientError`s raise), and `caller_arn() -> str | None` (`None` when `CallerIdentity.objects.using(session).get()` fails or `Arn` is empty). `tag_keys` and `untag_keys` call the Lambda client's `tag_resource` and `untag_resource` with only the keys they were given. They cut a qualified ARN down to 7 parts before the call. Do not assign `LambdaFunction.Tags`.
- Call the recorder only after a successful `set_alias` that passed `routing=None`, and only then: instant Promote, the Step that reaches 100%, manual Demote, automatic Demote, and a Release that promotes. The automatic Demote still does its read-back; the recorder's `get_alias` is a further read, and neither read replaces the stored revision. Not after a partial Step. Not after `release --no-promote`. Not when `set_alias` raised. Not when `promote` finds `live` already on the target Version and returns without writing the alias.
- `ReleaseService` builds one recorder and one clock (`datetime.now(timezone.utc)` by default; tests inject the clock). Pass both into `GradualPromote`. Capture `at` at each qualifying call site and pass it in. Pass `alias_arn` from the deciding `GetAlias` into `GradualPromote` and then into `record`. Do not read it back off the alias after `set_alias`: the empty-revision fake stores `AliasState(version, routing or {})`, which clears `arn`, and `record` skips tags when `alias_arn` is empty. `GradualPromote`'s `recorder` defaults to `None` and `clock` to `datetime.now(timezone.utc)`, so existing `Run()` calls stay valid and write no tags. `Run` gains optional `recorder` and `revision` arguments and passes them through. Production always passes a recorder. The tag tests that drive a gradual Promote pass a recorder into `Run` or go through `ReleaseService`.

- [ ] **Step 1: Write failing tests** in `tests/test_live_move.py`.
  - `test_format_and_parse_round_trip` on the example ARN and `2026-12-15T23:01:00Z`.
  - `test_parse_rejects_a_bad_value` (`None` for `nope`, for a missing key, and for a timestamp without `Z`).
  - `test_record_sets_both_keys_when_the_confirm_read_matches`.
  - `test_record_skips_tags_when_the_confirm_read_has_routing`.
  - `test_record_removes_actor_before_writing_live_when_the_caller_is_missing`: untag happens, then a tag call whose keys are exactly `["lambwright:live"]`.
  - `test_record_does_not_write_live_when_removing_the_actor_fails`.
  - `test_record_uses_the_time_the_caller_passed`: the tag value contains `2026-12-15T23:01:00Z` even if the confirm read is arranged to happen "later".
  - `test_partial_step_writes_no_tags` and `test_final_step_writes_tags` on a gradual promote `[10, 100]`. The final tag's version ARN ends in the new Version. The confirm `get_alias` inside the recorder changes `alias.revision` and that stolen revision is not used for any alias write.
  - `test_release_without_promote_writes_no_tags`.
  - `test_release_that_promotes_writes_both_tags`.
  - `test_promote_already_live_writes_no_tags`.
  - `test_instant_promote_writes_both_tags`.
  - `test_demote_of_a_split_records_the_primary`: routing `{"3": 0.4}`, primary `2`, tags name version `2`, and the timestamp is the Demote's `at`, not an older one.

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_live_move.py -v`. Expected: FAIL (module missing).

- [ ] **Step 3: Implement** the service, the gateway methods, and the call sites. A tag failure must not raise out of `record`.

- [ ] **Step 4: Run** `tests/test_live_move.py`, `tests/test_release_service.py`, and `tests/test_gradual_promote.py`. Expected: PASS.

- [ ] **Step 5: Commit** `FEAT: record a Live move on the Function`.

---

### Task 4: Document the permission and the record

**Files:**
- Modify: `docs/spec/v1.md` (Promote, Demote, and the exit-4 conflict text)
- Modify: `doc/source/overview/alias_alarms.rst` IAM section, or a short subsection of `doc/source/overview/ownership.rst` if the alarms page is the wrong home. The actions are `lambda:TagResource`, `lambda:UntagResource`, and `sts:GetCallerIdentity`, on the Function for the Lambda actions and `*` for STS. `demote`, `promote`, and `release` need all three. State that the terraform module's `ignore_changes` must already list `tags["lambwright:live"]` and `tags["lambwright:actor"]` before the first Live move.
- Modify: `doc/source/changelog.rst` under `0.2.0` / Enhancements.

- [ ] **Step 1: Write the spec sentences.** In `docs/spec/v1.md`, next to the sentence that a failure after the first split Demotes, say that a lost `RevisionId` exits 4 and does not Demote. A Live move is the two tags. A failed tag does not undo the alias. The confirming read can skip the tags.

- [ ] **Step 2: Write the IAM and changelog entries** in the voice of the surrounding pages.

- [ ] **Step 3: Run** `make napoleon-gate` and `graphify update .`.

- [ ] **Step 4: Commit** `DOCS: describe RevisionId and the Live move record`.
