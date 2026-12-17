# `lambwright show`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `lambwright show ENVIRONMENT` opens a read-only Textual screen of that Environment's Functions, their Versions, and one Version's configuration, image, and pinned Secrets.

**Architecture:** `InspectionService` takes one snapshot before the screen opens: for each Function, the alias, the version list, and the function tags. Failures fill that Function's row and the snapshot continues. The Textual app only draws the snapshot. Choosing a Version calls `GetFunction` once and keeps the result until quit. Revealing Secrets reads those pins once for the Version on screen. Parsing of `lambwright:live` uses `parse_live_move` from `lambwright/services/live_move.py`, which the alias-revision plan creates. Do not create that module here. Implement that plan's Task 3 first, or stop and say the parser is missing.

**Tech Stack:** Python 3.11+, Textual, botocraft >= 0.38.1 (`LambdaFunctionManager.get` returns `LambdaGetFunctionResponse`). click, rich, pytest.

**Spec:** the decisions below are the contract. ADR 0011 is the Live-move half. Do not add architecture, role, a diff against `lambwright.yml`, logs, metrics, alarms, Triggers, or a Release or Promote action.

## Global Constraints

- Use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. Add Textual with `uv add textual`. Bump botocraft with `uv add "botocraft>=0.38.1"`. PyPI also has `0.4.0`, `0.8.0`, and `0.9.0`. Those are older under PEP 440 (`0.38.1` > `0.9.0`), and `0.9.0` has no `botocraft.services.lambda_`. Do not rewrite the pin as `>=0.4` or `>=0.9`. The `0.38.1` wheel's `LambdaFunctionManager.get` calls `client.get_function` and returns `LambdaGetFunctionResponse | None`.
- Only `lambwright/services/gateway.py` touches botocraft or boto3. Do not log `Code.Location` (it is a presigned URL).
- Models in `lambwright/models/inspection.py`. Snapshot and reveal logic in `lambwright/services/inspection.py`. The Textual app and the click command live in `lambwright/cli/show.py` and do no AWS work and no parsing.
- Methods stay at or under 60 lines. Napoleon docstrings. `#:` on model fields.
- One Environment per invocation. Functions in config order. `--function` limits the list the way `status` does.
- No polling. Quit exits 0 even when some rows are errors. Not a TTY: exit 2, before the screen, and the message names `status`. Bad config exits 2, as other commands do.
- Secret values stay off the row. The reveal toggle is off when the screen opens and whenever the Function or Version changes. Revealed plaintext is the pinned version, not the latest parameter. The app does not pass those revealed values through `_Redactor` in `lambwright/cli/options.py`. Every other string the screen renders goes through that redactor.
- Do not bump the package version. Changelog entry under the open `0.2.0` heading. Do not push.
- After every task: ruff and mypy on the touched files. After the last task: `make napoleon-gate` and `graphify update .`.

## What the screen shows

- Left: Function name. A missing Function replaces the Version list with the error, and the detail pane repeats it. A missing Alias leaves the Version list in place, selects the newest Version, and shows the error on the row and in the detail pane.
- Middle: Versions, newest first. Each row is the number, the published time, a `live` badge on the Version the alias points at, and, when routing is set, the extra Version's weight (`40%`). No image on the row.
- Right, for the open Version: `Code.ResolvedImageUri`, and `Code.ImageUri` only when it differs; description, command, memory, timeout, ephemeral storage, VPC subnets and security groups, environment. A Secret row always shows the key and the pin `ssm:<path>:<n>`, toggle off or on. Toggle on adds the pinned plaintext beside that pin. A failed pin keeps the pin and adds that key's error. Every other environment value is `***`.
- Published time is the Version's `LastModified`, rendered in UTC as `YYYY-MM-DDTHH:MM:SSZ` unless the operator toggles local. Local is the machine zone. The label is `UTC` or the zone key (`America/Los_Angeles`), falling back to `tzname`. The toggle survives moving between Functions and Versions.
- A Live move (time and caller) is shown only when `lambwright:live` names the Version on screen and that Version is the one the alias points at. During a split the primary still shows its old Live move; the Version taking the extra weight has none until a later Live move. A missing `lambwright:actor` shows the time and no caller. An unparseable record is hidden. `AccessDenied` on `ListTags` is a hidden record, not a failed Function.

## Keys

- Up and down move the selection inside the focused list.
- Tab moves focus between the Function list, the Version list, and the detail pane.
- `z` toggles UTC and local.
- `s` toggles Secret reveal for every Secret on the open Version.
- `q` quits, exit 0.

## Review Focus

1. After the botocraft bump, `get()` is `get_function` and returns the whole body. Existing readers use `.Configuration`. Task 1.
2. A Function that fails its snapshot read still leaves a row, and the progress step advances. Task 2.
3. Alias missing, Function present: Versions load, newest is selected, the error is on the row and in the detail. Function missing: no Versions. Task 2.
4. `GetFunction` runs on first selection of a Version and not again if that Version is reselected. Task 2.
5. Reveal asks SSM for the pinned version only. One pin's `ParameterNotFound` or version-not-found fills that key's error and leaves the other keys revealed and the toggle on. Task 3.
6. The Live move is hidden when the ARN's version is not the alias's primary. Task 2.
7. Not a TTY exits 2 without constructing the app. Task 4.

---

### Task 1: Botocraft 0.38.1 and the existing `get()` readers

**Files:**
- Modify: `pyproject.toml`, `uv.lock`
- Modify: `lambwright/services/gateway.py` (`_fn`, `function_exists`, `get_environment`)
- Test: `tests/test_gateway_get_function.py` (create)

`LambdaFunctionManager.get` in 0.38.1 calls `get_function` and returns `LambdaGetFunctionResponse | None` with `Configuration` (`LambdaFunction`), `Code` (`ImageUri`, `ResolvedImageUri`, `Location`), `Tags`, and `TagsError`. `get_function_configuration` is the old `get`. Do not put the tag-hydrate decorator on `get`.

- [ ] **Step 1: Bump.** Run `uv add "botocraft>=0.38.1"`. Then print the whole method, not a prefix: `.venv/bin/python -c "from botocraft.services.lambda_ import LambdaFunctionManager; import inspect; print(inspect.getsource(LambdaFunctionManager.get))"`. Expected: the body calls `client.get_function` and the return annotation is `LambdaGetFunctionResponse | None`. The first 400 characters are the docstring about the 10-minute download link, so a `[:400]` slice does not contain `get_function` even on the right wheel. The tag decorator stays on `get_function_configuration`, not on `get`.

- [ ] **Step 2: Write failing tests** with a stub manager.
  - `test_get_live_configuration_reads_configuration_not_the_body`: `get` returns an object whose `Configuration` has the memory and whose top level has no `MemorySize`. `get_live_configuration` returns that memory.
  - `test_get_environment_uses_configuration_of_the_qualified_get`: `get(name, Qualifier="3")` is what was called, and the variables come from `Configuration.Environment`.
  - `test_function_exists_is_false_when_get_returns_none`: `get` returning `None` means missing, and so does `ResourceNotFoundException`. A response whose `Configuration` is set means present. After Step 1, follow the printed `get` source: do not invent a body whose `Configuration` is `None` unless that source returns one.

- [ ] **Step 3: Run** the new file. Expected: FAIL on the current attribute reads (`MemorySize` on the body).

- [ ] **Step 4: Implement.** `_fn` returns `response.Configuration` and still raises `LookupError` when `get` returns `None`. `function_exists` is true only when `get` returns a response and that response's `Configuration` is not `None`; keep today's `ResourceNotFoundException` handling. `get_environment` reads `Configuration`. Leave `get_function_configuration` unused. Do not log `Code.Location`.

- [ ] **Step 5: Run** `.venv/bin/pytest tests/test_gateway_get_function.py tests/test_release_service.py -q`. Expected: PASS. The release tests use `FakeGateway`, so they guard against a signature break only. Commit `FEAT: read Lambda get() from Configuration`.

---

### Task 2: Snapshot

**Files:**
- Create: `lambwright/models/inspection.py`
- Create: `lambwright/services/inspection.py`
- Modify: `lambwright/services/gateway.py` (`list_version_facts`, `get_version_view`). `list_tags` is added by the alias-revision plan; call it, do not give it a second contract.
- Test: `tests/test_inspection.py`

**Interfaces:**
- `VersionFact`: `number: str`, `published: datetime` (aware UTC, from `LastModified`).
- `VersionView`: `resolved_image_uri: str`, `image_uri: str` (the raw `ImageUri`, which may equal the resolved one), `description: str`, `command: tuple[str, ...]`, `memory: int`, `timeout: int`, `ephemeral_storage: int`, `subnets: tuple[str, ...]`, `security_groups: tuple[str, ...]`, `environment: dict[str, str]`, `error: str | None`. No `Location` field and no log of it. The app prints `image_uri` only when it differs from `resolved_image_uri`.
- `FunctionSnapshot`: `name: str`, `function_name: str`, `versions: tuple[VersionFact, ...]` newest first, `live_version: str | None`, `routing: dict[str, float]`, `live_move: LiveMove | None`, `error: str | None`.
- `list_version_facts` uses the existing versions listing and keeps `LastModified`. `list_versions` stays number-only for Demote. Parse `LastModified` `2026-12-15T23:01:00.000+0000` as an aware UTC datetime.
- `get_version_view` calls `get(FunctionName, Qualifier=number)` once per call and reads `.Configuration` and `.Code`. The service caches by `(function_name, number)`. Reselecting that pair returns the cache and does not call the gateway. The cache lives until the process exits.
- `list_tags` (from the other plan) returns `{}` on `AccessDeniedException` and raises other `ClientError`s. Pass it the function ARN. The gateway cuts a qualified ARN to 7 parts before `ListTags`. A raised tag error becomes that Function's `error` and does not drop `versions`. `{}` is an absent Live move, not an error. If the Function does not exist, do not call `list_tags`.
- `InspectionService.snapshot(specs, progress) -> tuple[FunctionSnapshot, ...]`. `progress(function_name)` is called once per Function, after the attempt, including when the attempt fails, so a bar of `len(specs)` advances once per Function. Order is `specs` order.
- Call `function_exists` before `get_alias`. `GetAlias` raises `ResourceNotFoundException` both when the Function is missing and when only the Alias is missing, and `_alias` turns both into the same `LookupError`. A false `function_exists` sets `error`, `versions=()`, and skips `get_alias`, `list_tags`, and `get_version_view`. A true one lists versions, then reads the alias. `LookupError` from that read is a missing Alias: keep the versions, `live_version=None`, `routing={}`.
- `live_move` is set only when `parse_live_move` succeeds and the version ARN's qualifier equals `live_version`. During a split that is the alias primary, so the extra Version has `live_move is None` on its own row even though the snapshot carries the primary's record. The app shows the snapshot's `live_move` only on the row whose number equals `live_version`. An unparseable value leaves `live_move is None` and does not set `error`.
- Selection helper `initial_version(snapshot) -> str | None`: `live_version` when set, otherwise the newest number, otherwise `None`. The screen selects the first Function in `specs` order.

- [ ] **Step 1: Write failing tests.**
  - `test_versions_are_newest_first_with_published_time`.
  - `test_failed_function_keeps_its_row_and_advances_progress` (two Functions, the first `get_alias` raises, `progress` sees both names, the second Function is intact).
  - `test_missing_alias_still_lists_versions`.
  - `test_missing_function_has_no_versions`.
  - `test_version_view_is_cached`: two reads of the same pair, one gateway call.
  - `test_live_move_hidden_unless_it_names_the_primary`: tags name version 2, alias primary is 3, `live_move is None`. Tags name version 3, `live_move.at` and `actor` are set. Tags with no actor parse with `actor is None`. Garbage value parses as `None` and does not set `error`. Alias primary `2` with routing `{"3": 0.4}` and tags naming version `2` keeps `live_move` on the snapshot. The extra-version row is an app assertion, in Task 4.
  - `test_list_tags_access_denied_is_an_empty_record`: `list_tags` raises nothing and the snapshot has `live_move is None` and `error is None`.
  - `test_list_tags_other_error_keeps_the_versions`: a `ThrottlingException` sets `error` and leaves `versions` filled.

- [ ] **Step 2: Run** the tests. Expected: FAIL.

- [ ] **Step 3: Implement** the models, gateway reads, and service. Parse `LastModified` as an aware datetime; AWS sends `2026-12-15T23:01:00.000+0000`.

- [ ] **Step 4: Run** the tests. Expected: PASS. Commit `FEAT: snapshot Functions for show`.

---

### Task 3: Reveal the pinned Secret values

**Files:**
- Modify: `lambwright/services/inspection.py`
- Modify: `lambwright/services/gateway.py` only if the parameter gateway cannot already read one version. It can: `ParameterGateway.get_version`. Add a method that returns the value or a short error string, and does not use `ConfigurationError`'s `cannot read parameter` text.
- Test: `tests/test_inspection.py`

**Interfaces:**
- `reveal(snapshot, function_name, version) -> dict[str, str]`. Keys are the environment names whose values match `SSM_REFERENCE` in `lambwright/services/secret_pinner.py` (`ssm:/path` or `ssm:/path:n`). The value is the decrypted parameter, or one of the error strings below.
- Do not call `ParameterGateway._read`, `get`, `get_version`, or `get_many` for this. `_read` collapses a missing path and a missing version to `None` and raises `ConfigurationError` with `cannot read parameter`. `get_many` returns only `Parameters` and drops `InvalidParameters`, so a 200 that names the missing version looks like an empty read. Add `ParameterGateway.reveal_value(name, version: int | None) -> str`. It calls the SSM client's `get_parameters` itself, with `WithDecryption=True`, and reads `Parameters` and `InvalidParameters` on that body. It stays in `gateway.py` and never raises `ConfigurationError`:
  - `ClientError` code `ParameterNotFound`, or a 200 whose `InvalidParameters` contains the selector and `version` is `None`: `Parameter does not exist.`
  - a 200 whose `InvalidParameters` contains `name:version`: `Parameter version {n} does not exist.`
  - any other `ClientError`: that error's `Error.Message`, unchanged.
- An unpinned `ssm:/path` calls `reveal_value(name, None)`. A pin calls `reveal_value(name, n)`.
- A failure of one key does not stop the others. The returned dict always has one entry per Secret key.
- The service does not mask. The app always draws the pin on a Secret row. `***` is only for environment values that are not Secrets. Revealed plaintext is not passed through the mask. A failed pin keeps the pin and shows that key's error.

- [ ] **Step 1: Write failing tests** for a pin that returns the plaintext of version 3, a missing version, a missing path, an `AccessDenied` message kept verbatim, and a second key that still resolves when the first fails.

- [ ] **Step 2: Run** them. Expected: FAIL.

- [ ] **Step 3: Implement** and run them. Expected: PASS. Commit `FEAT: reveal pinned secret values for one Version`.

---

### Task 4: The screen and the command

**Files:**
- Create: `lambwright/cli/show.py`
- Modify: `lambwright/cli/__init__.py` (import `show` after `plan`)
- Test: `tests/test_show_app.py`, `tests/test_show_command.py`

**Interfaces:**
- `ShowApp(snapshot, inspection, mask)` is a Textual `App` with the three panes and the keys above. `mask` is the callable `_build_specs` installed on the command's `_Redactor` (`lambwright/cli/options.py`). A new `_Redactor()` is the identity and would let Env-file values through. The command resolves config with `_build_specs` the way `status` does, then passes `redactor.mask`. Revealed plaintext is not passed through `mask`. Every other rendered string is, including a pin's error text. It holds `utc: bool = True` and `revealed: bool = False`. Changing Function or Version sets `revealed = False` and drops the revealed dict.
- Opening a Version calls `inspection.version(function_name, number)` (the cache from Task 2) and shows a busy mark on the detail pane until it returns. `s` calls `reveal` and shows a busy mark. No second progress bar.
- Published time and Live-move time both use the UTC/local toggle.
- `show` click command: same `_common` options as `status` (`environment`, `--config`, `--function`). Resolve config the way `status` does. Not a terminal when `not sys.stdin.isatty() or not sys.stdout.isatty()`: print `show needs a terminal; use lambwright status` to stderr and `SystemExit(2)`. Check that before constructing the app or the snapshot. Otherwise build the service, run the snapshot under a rich progress bar (one step per Function, advanced from `progress`), then `ShowApp(...).run()`. `run()` returning normally is exit 0. A snapshot row with an error does not change that.

- [ ] **Step 1: Write app tests** with Textual's `pilot`.
  - `test_first_function_selects_its_live_version`.
  - `test_missing_alias_selects_the_newest_version`.
  - `test_secret_toggle_resets_when_the_version_changes`.
  - `test_timezone_toggle_survives_a_version_change` and the label switches between `UTC` and the zone key.
  - `test_split_shows_the_weight_on_the_extra_version_only`: routing `{"3": 0.4}` badges version 2 `live` and shows `40%` on version 3. The Live-move time is on version 2 and not on version 3.
  - `test_image_uri_is_hidden_when_it_matches_the_resolved_uri`.
  - `test_quit_exits_the_app`.

- [ ] **Step 2: Write command tests** with `CliRunner` and a fake service.
  - `test_not_a_tty_exits_2_and_names_status`: stdout `isatty` false with stdin true, and the reverse, both exit 2 with the message naming `status`. The app class is not constructed. `test_quit_exits_the_app` covers a normal exit of 0.
  - `test_bad_config_exits_2` (same path as `status`).
  - `test_snapshot_error_still_exits_0_on_quit` if the runner can drive `q`; otherwise drive `ShowApp.run` with a snapshot that contains an error row and assert the process exit is 0.

- [ ] **Step 3: Run** the tests. Expected: FAIL.

- [ ] **Step 4: Implement** the app and the command. Keep AWS calls out of the app.

- [ ] **Step 5: Run** the new tests plus `tests/test_inspection.py`. Expected: PASS. Commit `FEAT: add lambwright show`.

---

### Task 5: Docs

**Files:**
- Modify: `docs/spec/v1.md` command table (add `show`, and note `status` stays the one-liner).
- Modify: `doc/source/overview/usage.rst` with the command, the keys, the TTY rule, and the IAM. `lambda:GetFunction` and `lambda:ListTags` (`ListTags` denied is an empty Live move). Reveal also needs `ssm:GetParameters` and `kms:Decrypt`, the same reads `doc/source/overview/secrets.rst` already gives `release`. Do not edit the secrets-page bullet that says `show` and `diff` need nothing more: that `show` is `secrets show`, and it still never prints values.
- Modify: `doc/source/changelog.rst` under `0.2.0`.

- [ ] **Step 1: Write those entries.** State what is deliberately absent (logs, metrics, alarms, Triggers, diff, Release, Promote).

- [ ] **Step 2: Run** `make napoleon-gate` and `graphify update .`.

- [ ] **Step 3: Commit** `DOCS: describe lambwright show`.
