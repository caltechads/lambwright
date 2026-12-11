# Optional VPC Binding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Function can declare an optional `vpc:` block (subnets and security groups) in `lambwright.yml`; Release binds, rebinds or unbinds it, and Plan shows the change.

**Architecture:** A new `lambwright/models/vpc.py` holds the bare models (`VpcSettings` in the Function, `VpcOverride` in an override, `VpcSpec` in the resolved `FunctionSpec`). The existing resolver fills, merges and validates the block like any other setting, with two additions: null keys of an override's `vpc` are dropped before the merge, and errors in `vpc` keep their field path. A stateless `VpcBindingClassifier` in `lambwright/services/vpc_binding.py` is the one comparison of the file with the live binding; `ReleaseService` uses it to decide whether to send `VpcConfig` (always when the file has a block, empty lists when it has none and live is bound), and `PlanService` uses it to list the field changes. `BotocraftGateway` only builds the payload, reads the live binding and waits longer after a binding update.

**Tech Stack:** Python 3.11+, pydantic v2 (`Templated` from `lambwright.models.placeholders`), botocraft 0.37.4, botocore's `Stubber`, pytest.

**Spec:** `doc/source/adr/0009-optional-vpc-binding-owned-by-lambwright.rst` (accepted). Read also `doc/source/adr/0002-terraform-owns-function-existence-only.rst` (ownership) and `doc/source/adr/0008-typed-placeholders-and-online-validation.rst` (`Templated`, the resolver).

## Where the ADR leaves a choice

- The shared comparison is `VpcBindingClassifier` (`field_changes`, and `classify` built on it) in `lambwright.services.vpc_binding`. The ADR's first draft put it on `VpcSpec`; a bare model may not import `LiveConfiguration`, so the ADR was reworded to match.
- The ADR says a failed binding's error "also names the Function and `vpc`" without saying where. The plan puts that wrapping in `BotocraftGateway`, the only place that sees botocore errors, and raises `ReleaseError`.

## Global Constraints

- Tools: `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. Packages are added with `uv add`. After edits: ruff and mypy on touched files, then `make napoleon-gate` (judge by symbol; the baseline holds absolute paths), then `graphify update .`. The suite and mypy must be green at every commit.
- Layout (AGENTS.md): every pydantic model and `@dataclass` that is a bare data model lives in `lambwright/models/`, in a file named for what it models; logic in cohesive `lambwright/services/` classes (methods at most 60 lines); CLI display only in `lambwright/cli/`; only `services/gateway.py` touches boto or botocraft; settings only in `lambwright/settings.py::Settings`. Docstring contract and Napoleon `#:` comments apply. `tests/test_model_docs.py` needs a `description` on every model field.
- AWS work uses botocraft only. If botocraft lacks something, stop and ask; the ADR found nothing missing in 0.37.4.
- `botocraft>=0.37.4` (0.37.2 breaks on a VPC update; 0.37.3 breaks on a qualified `get`).
- The `vpc:` block has exactly two required keys: `subnets` (1 to 16 items) and `security_groups` (1 to 5 items). Each is `Templated[list[str]]`; an item is a non-empty string, and no ID repeats. Any other key is an error (`extra="forbid"`). The format of an ID and whether it exists are not checked. `Ipv6AllowedForDualStack` is not exposed.
- A Function with no `vpc:` block has no binding. A Function is bound in every Environment or in none: an override `vpc` on a Function with no block is refused at load.
- Payloads: bound is `VpcConfig={"SubnetIds": [...], "SecurityGroupIds": [...]}`; unbound is the same with two empty lists; a Function that was never bound never receives `VpcConfig`.
- Release prints `binding vpc`, `rebinding vpc` or `unbinding vpc` as `<function_name>: <word> vpc` when the binding changes, and nothing for an unchanged resend.
- No resolved value in any error: messages name field paths, placeholders and key names. Subnet and security group IDs are not secrets but go through the same masking as every other value.
- No version string or release date changes; the changelog heading stays `0.2.0 (YYYY-MM-DD)`.
- Do not stage the user's unrelated uncommitted edits (`lambwright/cli/cli.py`, `lambwright/cli/utils.py`, the `CPY001` line of `pyproject.toml`). Stage by explicit path, and use `git add -p` for `pyproject.toml`.

## Review Focus

- A literal `vpc:` with a list that is empty, over its limit (17 subnets, 6 groups), has an empty-string item or repeats an ID fails at load naming `functions.<name>.vpc.<key>`. Task 2.
- An override `vpc: {}`, or one whose key fills to null from `${terraform.X}`, changes nothing; the same null in the Function's own block is an error that names the placeholder. Task 3.
- The same IDs in another order are no change in Plan, and an identical binding is silent in Release but is still sent. Tasks 5 and 6.
- A Function that was never bound, with no `vpc:` block, never has `VpcConfig` in any request. Tasks 4 and 5.
- A failure of the binding update (at the call or in the wait) stops Release before `publish_version` and names the Function and `vpc`. Tasks 4 and 5.
- An error in the base `vpc` block is reported under `functions.<name>.vpc`, not under the override, even when the override also sets `vpc` keys. Task 3.

---

### Task 1: Branch, commit the accepted ADR, raise the botocraft floor

**Files:**
- Modify: `pyproject.toml`, `uv.lock`

**Interfaces:**
- Produces: a branch `feature/vpc-binding` with the accepted ADR committed and botocraft 0.37.4 as the floor.

- [ ] **Step 1: Branch.** `git switch -c feature/vpc-binding` from `master`. ADR 0009 already says "Status: accepted."
- [ ] **Step 2: Raise the floor.** `uv add "botocraft>=0.37.4"`. Check `git diff pyproject.toml uv.lock`: only the botocraft line (and its lock entries) may change.
- [ ] **Step 3: Run `.venv/bin/pytest -q`.** Expected: PASS, same count as before.
- [ ] **Step 4: Commit the feature's docs and the floor.** `git add CONTEXT.md doc/source/index.rst doc/source/adr/0009-optional-vpc-binding-owned-by-lambwright.rst docs/superpowers/plans/2026-12-11-optional-vpc-binding.md uv.lock`, then `git add -p pyproject.toml` (stage only the botocraft hunk), then `git commit -m "DOCS: accept ADR 0009 (optional VPC binding); require botocraft 0.37.4"`.

### Task 2: The VPC models and their place in `FunctionConfig`, `FunctionOverride`, `FunctionSpec`

**Files:**
- Create: `lambwright/models/vpc.py`, `tests/test_vpc_models.py`
- Modify: `lambwright/models/functions.py`, `doc/source/api/models.rst` (`lambwright/models/__init__.py` is empty and `config.py` re-exports only the older models, so neither changes)
- Test: `tests/test_vpc_models.py`, `tests/test_cli_schema.py` (extend)

**Interfaces:**
- Produces in `lambwright.models.vpc`:
  - `VpcSettings(subnets: Templated[list[str]], security_groups: Templated[list[str]])`, both required, `extra="forbid"`, `hide_input_in_errors=True`.
  - `VpcOverride`: the same two fields, each `... | None = None`.
  - `VpcSpec(subnets: list[str], security_groups: list[str])`: the resolved block.
  - `VpcBindingChange` (frozen dataclass): `kind: Literal["", "binding", "rebinding", "unbinding"]`, `send: bool`.
- Produces on `functions.py`: `FunctionConfig.vpc: VpcSettings | None = None`; `FunctionOverride.vpc: VpcOverride | None = None`; `FunctionSpec.vpc: VpcSpec | None = None`; a `model_validator(mode="after")` on `FunctionConfig` that refuses an override `vpc` when `self.vpc is None`.

- [ ] **Step 1: Write the failing tests in `tests/test_vpc_models.py`.** Build `FunctionConfig` with `handler="a.b.c"` and a `vpc` dict. Assertions:
  - a valid block round-trips: `FunctionConfig(handler=..., vpc={"subnets": ["subnet-1"], "security_groups": ["sg-1"]}).vpc.subnets == ["subnet-1"]`;
  - a placeholder string is accepted for each key: `{"subnets": "${terraform.subnets}", "security_groups": ["sg-1"]}`;
  - `vpc=None` and no `vpc` are both "no block";
  - each of these raises `ValidationError` whose `errors()` locations start `("vpc", ...)`: missing `security_groups`; `subnets=[]`; 17 subnets; 6 security groups; an `""` item; a repeated ID; an unknown key `ipv6`;
  - with `context={"resolved": True}`, `{"subnets": "${terraform.subnets}", ...}` fails (placeholder text no longer accepted);
  - `FunctionConfig(handler=..., per_environment_overrides={"prod": {"vpc": {"subnets": ["subnet-2"]}}})` raises `ValidationError` whose text names `per_environment_overrides.prod.vpc` and says a Function is bound in every Environment or none, and does not contain `subnet-2`; with a `vpc` block present the same override is accepted, and so is `{"vpc": {}}` (accepted, no-op);
  - `VpcBindingChange("binding", True)` is frozen (assignment raises).
  In `tests/test_cli_schema.py` add `test_schema_describes_vpc_block`: `schema["$defs"]["FunctionConfig"]["properties"]["vpc"]` exists, and `schema["$defs"]["VpcSettings"]["required"] == ["subnets", "security_groups"]`, and the `subnets` `anyOf` has an `array` branch with `maxItems == 16`.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_vpc_models.py tests/test_cli_schema.py -q`.** Expected: FAIL (ImportError on `lambwright.models.vpc`).
- [ ] **Step 3: Implement `lambwright/models/vpc.py`.** Each list is `Templated[Annotated[list[Annotated[str, Field(min_length=1)]], Field(min_length=1, max_length=N), AfterValidator(_unique)]]` with `N` 16 for `subnets` and 5 for `security_groups` (bounds inside the literal branch, never on the union). `_unique(items: list[str]) -> list[str]` raises `ValueError("must not repeat an ID")`, a message that never contains an item. Every field has a `description`. `VpcBindingChange` is a `@dataclass(frozen=True)` with `#:` comments.
- [ ] **Step 4: Wire it into `functions.py`.** Add the three `vpc` fields (with `description`) and the validator `_vpc_override_needs_block` on `FunctionConfig`; its message is `per_environment_overrides.<env>.vpc: this Function has no vpc: block; a Function is bound in every Environment or in none`. Keep `FunctionOverride`'s `model_config`. Add `lambwright.models.vpc` to `doc/source/api/models.rst`.
- [ ] **Step 5: Run `.venv/bin/pytest tests/test_vpc_models.py tests/test_cli_schema.py tests/test_model_layout.py tests/test_model_docs.py -q` (the last two guard the model layout and the field descriptions).** Expected: PASS.
- [ ] **Step 6: Run `.venv/bin/pytest -q`, `.venv/bin/mypy lambwright`, `.venv/bin/ruff check lambwright/models tests`.** Expected: PASS and no new findings.
- [ ] **Step 7: Commit** `FEAT: vpc: block models for a Function, an override and a resolved spec`.

### Task 3: Resolve `vpc` per Environment, keep error paths, build `FunctionSpec.vpc`

**Files:**
- Modify: `lambwright/services/function_settings.py`, `lambwright/services/resolve_errors.py`, `lambwright/services/config_loader.py`
- Test: `tests/test_vpc_resolve.py` (new), `tests/test_resolve_errors.py` (extend if it fits better)

**Interfaces:**
- Consumes: Task 2 models; `FunctionSettingsResolver.resolve(name, values) -> dict[str, Any]` (now includes `"vpc": dict | None`), `ResolveErrorReport`.
- Produces: `resolve(...)` returns `FunctionSpec` whose `vpc` is `VpcSpec(subnets=..., security_groups=...)` or `None`; `FunctionSettingsResolver` drops null keys of a filled override's `vpc` before `merge_settings`; `ResolveErrorReport._path` reports a `vpc.<key>` error under the override only when the override supplied that key.

- [ ] **Step 1: Write the failing tests in `tests/test_vpc_resolve.py`.** Use `tests/fakes.py::configured` and the `resolve(config, "test", "1.0.0", ...)` entry point as in `tests/test_config_resolve.py`, with a statefile fake (`FakeStateGateway`) and a `terraform:` block that declares `subnets` and `security_groups` lookups. Cases:
  - literal block gives `spec.vpc == VpcSpec(subnets=[...], security_groups=[...])`; no block gives `spec.vpc is None`;
  - `${terraform.subnets}` and `${terraform.security_groups}` (lists in the state) fill the lists;
  - an override with `vpc: {subnets: [subnet-9]}` replaces only `subnets`, keeping the base `security_groups`;
  - an override `vpc: {}` and an override whose key is `${terraform.nothing}` (null output) both leave the base block unchanged;
  - a base `vpc.subnets: ${terraform.nothing}` (null) raises `ConfigurationError` whose text contains `functions.hello.vpc.subnets` and `${terraform.nothing}`;
  - a literal `subnets: []` in a block is refused at `Config` load (Task 2), but a `${terraform.subnets}` that is `[]` raises `ConfigurationError` naming `functions.hello.vpc.subnets: at least 1 items, from ${terraform.subnets}` (the wording `ResolveErrorReport` already gives a `too_short` error);
  - with an override that supplies `security_groups` only, a base `subnets` error is reported at `functions.hello.vpc.subnets`, and an override `subnets` error at `functions.hello.per_environment_overrides.test.vpc.subnets`;
  - no error text contains a subnet ID.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_vpc_resolve.py -q`.** Expected: FAIL.
- [ ] **Step 3: Drop null override keys.** In `FunctionSettingsResolver.resolve`, after filling the override and before `merge_settings`, call a module function `_without_null_vpc_keys(filled: dict[str, Any]) -> dict[str, Any]` that returns `filled` with `vpc` reduced to its non-`None` keys. Pass this stripped override to both `merge_settings` and `ResolveErrorReport`. `merge_settings` itself is unchanged. (A literal `~` in an override is already gone: `_written` dumps the override with `exclude_none=True`; only a `${terraform.X}` that fills to null needs this.)
- [ ] **Step 4: Attribute errors.** In `ResolveErrorReport._path`, when `loc[0] == "vpc"` and `len(loc) > 1`, use the override prefix only if `loc[1]` is a key of `self._override.get("vpc", {})`; otherwise the base prefix. Other paths are unchanged.
- [ ] **Step 5: Build the spec.** In `config_loader.resolve`, pass `vpc=VpcSpec(**merged["vpc"]) if merged["vpc"] else None` to `FunctionSpec`.
- [ ] **Step 6: Run `.venv/bin/pytest -q`, `.venv/bin/mypy lambwright`, ruff on the three files.** Expected: PASS.
- [ ] **Step 7: Commit** `FEAT: resolve a Function's vpc block per Environment`.

### Task 4: The gateway reads, sends and waits for a binding

**Files:**
- Modify: `lambwright/services/gateway.py` (`LiveConfiguration`, `LambdaGateway`, `BotocraftGateway`), `lambwright/settings.py`
- Test: `tests/test_gateway_payloads.py` (extend), `tests/test_configuration.py` (extend)

**Interfaces:**
- Consumes: `FunctionSpec.vpc: VpcSpec | None`.
- Produces:
  - `LiveConfiguration.subnets: list[str]` and `.security_groups: list[str]`, both `field(default_factory=list)`, after `environment` (existing constructions keep working).
  - `LambdaGateway.update_configuration(self, spec: FunctionSpec, *, send_vpc: bool) -> None` and `BotocraftGateway.configuration_model(self, spec, *, send_vpc: bool)`.
  - `LambdaGateway.wait_updated(self, function_name: str, *, vpc_change: bool = False) -> None`.
  - `Settings.vpc_wait_attempts: int = Field(default=900, ge=1, description=...)` (env `LAMBWRIGHT_VPC_WAIT_ATTEMPTS`).
  - `BotocraftGateway.__init__(self, profile, region, vpc_wait_attempts: int | None = None)`; `None` means `Settings().vpc_wait_attempts` at wait time.
  - On failure after `VpcConfig` was sent, `BotocraftGateway` raises `ReleaseError` whose message starts `<function_name>: vpc update failed: ` followed by the AWS error code and message (call refused) or the function's `LastUpdateStatusReasonCode` and `LastUpdateStatusReason` (waiter failed).

- [ ] **Step 1: Write the failing tests.** In `tests/test_gateway_payloads.py` (the `gw` fixture is unchanged), give `SPEC` a `vpc=VpcSpec(subnets=["subnet-1", "subnet-2"], security_groups=["sg-1"])` variant `BOUND` and keep `SPEC` unbound:
  - `test_update_configuration_sends_only_owned_fields` now calls `gw.update_configuration(SPEC, send_vpc=False)`; the Stubber's expected params are unchanged (no `VpcConfig`);
  - `test_binding_sends_vpc_config`: `update_configuration(BOUND, send_vpc=True)` expects the same params plus `"VpcConfig": {"SubnetIds": ["subnet-1", "subnet-2"], "SecurityGroupIds": ["sg-1"]}` exactly;
  - `test_unbinding_sends_empty_lists`: `update_configuration(SPEC, send_vpc=True)` expects `"VpcConfig": {"SubnetIds": [], "SecurityGroupIds": []}`;
  - `test_live_configuration_reads_vpc`: a stubbed `get_function_configuration` response with `VpcConfig` `{"SubnetIds": ["subnet-1"], "SecurityGroupIds": ["sg-1"], "VpcId": "vpc-1"}` gives `subnets == ["subnet-1"]`, `security_groups == ["sg-1"]`; a response without `VpcConfig` gives two empty lists; a response with empty lists gives two empty lists;
  - `test_vpc_wait_uses_the_configured_ceiling`: replace `gw._fn` with a function returning a recording object, then `gw.wait_updated("f", vpc_change=True)` calls `wait_until_updated(max_attempts=900)` and `gw.wait_updated("f")` calls it with no `max_attempts`; `BotocraftGateway.__new__` plus `gw._vpc_wait_attempts = 5` makes it `5`;
  - `test_refused_binding_names_function_and_vpc`: `stub.add_client_error("update_function_configuration", "InvalidParameterValueException", "bad subnet")` makes `update_configuration(BOUND, send_vpc=True)` raise `ReleaseError` matching `p-h-test: vpc update failed: InvalidParameterValueException`; with `send_vpc=False` the same error is not wrapped (a `ClientError` propagates);
  - `test_failed_wait_reports_the_reason_code`: stub `get_function_configuration` (the waiter poll) returning `LastUpdateStatus: Failed`, then again (the re-read) with `LastUpdateStatusReasonCode: "InvalidSubnet"` and `LastUpdateStatusReason: "x"`; `wait_updated("p-h-test", vpc_change=True)` raises `ReleaseError` matching `p-h-test: vpc update failed: InvalidSubnet`. Use `Stubber` on `gw._fns.client`; because `_fn` does a `get`, add the extra stubbed response that `_fn` needs first (read `botocraft` 0.37.4's `get` to count the calls).
  In `tests/test_configuration.py`, `test_vpc_wait_attempts_default_and_env`: default is 900; `LAMBWRIGHT_VPC_WAIT_ATTEMPTS=5` gives 5; `0` is rejected.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_gateway_payloads.py tests/test_configuration.py -q`.** Expected: FAIL.
- [ ] **Step 3: Implement.**
  - `LiveConfiguration` and `get_live_configuration`: fill the two lists from `fn.VpcConfig` (`[]` when `VpcConfig` is `None` or its lists are `None`).
  - `configuration_model(spec, *, send_vpc)`: when `send_vpc`, set `VpcConfig=LambdaFunctionVpcConfig(SubnetIds=..., SecurityGroupIds=...)` from `spec.vpc` (both `[]` when `spec.vpc is None`); otherwise leave it `None`. Do not set `Ipv6AllowedForDualStack`.
  - `update_configuration(spec, *, send_vpc)`: call `self._fns.update(self.configuration_model(spec, send_vpc=send_vpc))`; when `send_vpc`, catch `botocore.exceptions.ClientError` and raise `ReleaseError(f"{spec.function_name}: vpc update failed: {code}: {message}") from err`.
  - `wait_updated(function_name, *, vpc_change=False)`: call `wait_until_updated(max_attempts=...)` when `vpc_change`, else `wait_until_updated()`; on `botocore.exceptions.WaiterError` when `vpc_change`, re-read the function and raise `ReleaseError(f"{function_name}: vpc update failed: {reason_code}: {reason}")`.
  - Update the `LambdaGateway` protocol signatures and docstrings; add the `Settings` field with a `#:` comment.
- [ ] **Step 4: Run `.venv/bin/pytest tests/test_gateway_payloads.py tests/test_configuration.py -q`.** Expected: PASS. (`tests/test_release_service.py` and `tests/test_cli_secrets.py` fail until Task 5; do not commit yet.)
- [ ] **Step 5: Do not commit.** The new signatures break `ReleaseService` and the test fakes until Task 5, so Tasks 4 and 5 are one commit (made at the end of Task 5), to keep the suite green at every commit.

### Task 5: Release decides and reports the binding

**Files:**
- Create: `lambwright/services/vpc_binding.py`, `tests/test_vpc_binding.py`
- Modify: `lambwright/services/release_service.py`, `tests/test_release_service.py` (`FakeGateway`, the `Recording` subclass near line 295), `tests/test_cli_secrets.py` (`RecordingLambda`, line 261)
- Test: `tests/test_vpc_binding.py`, `tests/test_release_service.py`

**Interfaces:**
- Consumes: `FunctionSpec.vpc`, `LiveConfiguration.subnets`/`.security_groups`, `VpcBindingChange`, the gateway signatures of Task 4.
- Produces in `lambwright.services.vpc_binding`:
  - `class VpcBindingClassifier` (no constructor arguments, stateless).
  - `VpcBindingClassifier.field_changes(self, vpc: VpcSpec | None, live: LiveConfiguration) -> list[tuple[str, list[str], list[str]]]`: one `(field, live_sorted, wanted_sorted)` per field of `subnets` and `security_groups` whose sorted lists differ; `wanted` is `[]` when `vpc is None`.
  - `VpcBindingClassifier.classify(self, vpc: VpcSpec | None, live: LiveConfiguration) -> VpcBindingChange`: bound means `live.subnets` is non-empty. With a block: `send=True`; `kind="binding"` when live is unbound, `"rebinding"` when bound and `field_changes` is non-empty, else `""`. Without a block: `send=True, kind="unbinding"` when live is bound, else `send=False, kind=""`.
  - `ReleaseService.__init__` gains `classifier: VpcBindingClassifier | None = None` (a default instance when `None`), documented under `Args:`.
  - `ReleaseService._configure(self, spec: FunctionSpec) -> None`: reads `self._gw.get_live_configuration(name)` (a `LookupError` becomes `ReleaseError`), classifies, says `f"{name}: {kind} vpc"` when `kind`, then `update configuration` as today, calls `self._gw.update_configuration(spec, send_vpc=change.send)` and `self._gw.wait_updated(name, vpc_change=change.send)`. `release()` calls it between the first `wait_updated(name)` and `publish_version`.

- [ ] **Step 1: Write the failing tests.** In `tests/test_vpc_binding.py` (build `LiveConfiguration` with the other fields fixed): `classify` gives `("binding", True)` for a block and unbound live; `("rebinding", True)` when a subnet differs; `("", True)` for the same IDs in a different order; `("unbinding", True)` for no block and bound live; `("", False)` for no block and unbound live; a live with subnets but no security groups counts as bound. `field_changes` returns only the differing field, with sorted lists, and `[]` for equal sets in any order.
  In `tests/test_release_service.py`, first update `FakeGateway`: `update_configuration(self, spec, *, send_vpc)` appends `("config", spec.memory, send_vpc)`; `wait_updated(self, n, *, vpc_change=False)` appends `("wait", vpc_change)`; a new `get_live_configuration(self, n)` returns `self.live` (a `LiveConfiguration` that tests can replace) and appends nothing to `calls`. Update the `Recording` subclass and `tests/test_cli_secrets.py::RecordingLambda` the same way. Then add, with a `BOUND = SPEC.model_copy(update={"vpc": VpcSpec(...)})`:
  - `test_release_sends_and_reports_the_binding` parametrized over the five classify cases: the `config` call has `send_vpc` as expected, the second `wait` has `vpc_change` equal to it, the first `wait` has `False`, and the progress lines include `p-hello-test: binding vpc` (or `rebinding`, `unbinding`) exactly when the kind is not empty, and none of them when it is `""`;
  - `test_unbound_function_never_receives_vpc_config`: `SPEC` against an unbound live sends `send_vpc=False`;
  - `test_release_stops_before_publish_when_binding_fails`: a gateway whose `update_configuration` raises `ReleaseError("p-hello-test: vpc update failed: x")` lets the error out of `release()` and `calls` has no `publish`;
  - `test_release_reads_live_after_the_image_update`: `calls` shows `code` and `wait` before the live read (record `("live",)` in this test's subclass) and `config` after it;
  - `test_pinned_release_keeps_the_binding`: with a `SecretPinner` and a `BOUND` spec that has an `ssm:` variable, the spec reaching `update_configuration` still has `vpc` (the pinner copies the spec with `model_copy`);
  - the existing `test_release_orders_steps_and_waits_between_updates` still passes with its `kinds` list unchanged.
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_vpc_binding.py tests/test_release_service.py tests/test_cli_secrets.py -q`.** Expected: FAIL.
- [ ] **Step 3: Implement `VpcBindingClassifier`** in `lambwright/services/vpc_binding.py` with class and method docstrings per the contract, then `_configure` and the constructor argument in `release_service.py`.
- [ ] **Step 4: Run the full suite, `.venv/bin/mypy lambwright`, ruff on touched files.** Expected: PASS.
- [ ] **Step 5: Commit Tasks 4 and 5 together** `FEAT: Release binds, rebinds or unbinds a Function's VPC`.

### Task 6: Plan shows the binding change

**Files:**
- Modify: `lambwright/services/plan_service.py`, `tests/test_plan_service.py`
- Test: `tests/test_plan_service.py`, `tests/test_cli_plan.py` (extend)

**Interfaces:**
- Consumes: `VpcBindingClassifier.field_changes`, `LiveConfiguration.subnets`/`.security_groups`.
- Produces: `PlanService.__init__` gains `classifier: VpcBindingClassifier | None = None`; `PlanService._vpc_diff(self, spec: FunctionSpec, live: LiveConfiguration) -> list[PlanChange]`, called from `plan()` after `_diff`. A change is `PlanChange(function_name, "vpc.subnets" | "vpc.security_groups", str(old), str(new), "")` with the sorted lists as `str(list)` and masking through `self._redact`.

- [ ] **Step 1: Write the failing tests** (in `tests/test_plan_service.py`, using its `LIVE` and `live(**changes)` helper): a spec with a block and an unbound live reports both fields (`old == "[]"`, `new == "['subnet-1', 'subnet-2']"`); the same IDs in another order report nothing; a changed security group reports only `vpc.security_groups`; no block and an unbound live reports nothing; no block and a bound live reports both fields with `new == "[]"` (the hand-bound Function that the next Release would unbind); with `redact=lambda text: text.replace("subnet-1", "***")` the ID is masked in `old` and `new`. Lists render with `str(list)`, as `command` does today. In `tests/test_cli_plan.py` add one test that `plan` prints a `vpc.subnets` line for a bound spec against an unbound live (follow that file's existing `BASE` and invocation pattern).
- [ ] **Step 2: Run `.venv/bin/pytest tests/test_plan_service.py tests/test_cli_plan.py -q`.** Expected: FAIL.
- [ ] **Step 3: Implement `_vpc_diff` and the constructor argument.** One loop over `classifier.field_changes(spec.vpc, live)`; no comparison logic in `plan_service.py`.
- [ ] **Step 4: Run the full suite, mypy, ruff on touched files.** Expected: PASS.
- [ ] **Step 5: Commit** `FEAT: plan shows a Function's VPC binding change`.

### Task 7: Documentation and changelog

**Files:**
- Modify: `doc/source/overview/project_file.rst`, `doc/source/overview/ownership.rst`, `doc/source/overview/faq.rst`, `doc/source/changelog.rst`
- Test: none (docs); build check below

**Interfaces:**
- Consumes: the behaviour of Tasks 2 to 6 only; no code.

- [ ] **Step 1: `project_file.rst`.** Add a "Running a Function in a VPC" section: the YAML example with `${terraform.subnets}` and `${terraform.security_groups}` (declared under `lookups:`), the limits (1 to 16, 1 to 5), that removing the block unbinds on the next Release, that a Function is bound in every Environment or in none, an `per_environment_overrides.<env>.vpc` example for hardcoded IDs, that `vpc: {}` and a null in an override mean no override, and that nothing about the IDs is checked. Say that `Ipv6AllowedForDualStack` is not exposed, so a value set by hand falls back to Lambda's default when Release changes the binding, and that a Demote returns `live` to a Version with its old binding without re-applying it to `$LATEST`. Add `vpc` to the list of settings an override may carry (near the line that lists `description`, `handler`, `memory`, `timeout`, `ephemeral_storage`).
- [ ] **Step 2: `ownership.rst`.** Add a table row: "VPC binding (subnets, security groups)" owned by lambwright, changed in `lambwright.yml` then Release. Add a note that Terraform owns the subnets, the groups, the role's network permissions and the routes, and that lambwright checks none of it. Add a common question: "I bound the Function in the Console and Release removed it", answering that the file is the whole truth and a hand change must be mirrored in `lambwright.yml`; `plan` shows it first.
- [ ] **Step 3: `faq.rst`.** Add "How do I run a Function in a VPC?" with a pointer to the new `project_file.rst` section, and "Why is the first Release of a bound Function slow?" (first bind takes about three minutes, the wait is extended, `LAMBWRIGHT_VPC_WAIT_ATTEMPTS` changes the ceiling).
- [ ] **Step 4: `changelog.rst`.** Under `0.2.0` Enhancements, add: the optional `vpc:` block, bind, rebind and unbind on Release, `plan` output, the unbinding of hand-bound Functions without a block (announced), the new `LAMBWRIGHT_VPC_WAIT_ATTEMPTS` setting, and the botocraft 0.37.4 floor.
- [ ] **Step 5: Build the docs.** Run `make docs` (or the `sphinx-build` command in the `Makefile`). Expected: no new warnings; the ADR's `:doc:` roles resolve.
- [ ] **Step 6: Commit** `DOCS: document the vpc: block, ownership and the changelog`.

### Task 8: Check it against real AWS

**Files:**
- None committed. Run from a throwaway script in `/tmp`.

**Interfaces:**
- Consumes: `BotocraftGateway` and `VpcBindingClassifier` as built above. Profile `sso-imss-ai-test`, region `us-west-2`, role `lambda-vpc-execution`, VPC `ai-workspace` (`vpc-096c354780208b96e`). The user has allowed creating, updating and removing a throwaway Function in this profile only; log in first with `aws sso login --profile sso-imss-ai-test` and run nothing else against it.

- [ ] **Step 1: Create a throwaway zip Function** named `lambwright-vpc-smoke-<random>` with botocraft, in no VPC, with the role above; pick two subnets and one security group from the VPC with botocraft's EC2 models.
- [ ] **Step 2: Drive the gateway as Release does.** For each of unbound to bound, same binding again, changed security group and bound to unbound: read `get_live_configuration`, `classify` it against a `VpcSpec`/`None`, call `update_configuration(spec, send_vpc=change.send)` then `wait_updated(name, vpc_change=change.send)`, and read the configuration back. Expected: the kinds are `binding`, `""` (with `send` true), `rebinding`, `unbinding`; the read-backs match; the first bind may take about three minutes.
- [ ] **Step 3: Check the failure message.** Call `update_configuration` with a subnet ID that does not exist. Expected: `ReleaseError` starting `<name>: vpc update failed: InvalidParameterValueException`, and `$LATEST` unchanged.
- [ ] **Step 4: Container Function (only if an Image is at hand).** The ADR did not probe a container Function. If a pushed Image in this account is available, repeat steps 2 and 3 on a container Function and record the result; if none is, say so in the final report. Do not build or push an Image for this.
- [ ] **Step 5: Delete the throwaway Function and confirm it is gone** with botocraft's `function_exists`. Expected: `False`.

### Task 9: The Gauntlet and the quality gates

**Files:**
- None (verification); fix anything it finds in the file that owns the problem.

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: `.venv/bin/pytest -q`.** Expected: PASS.
- [ ] **Step 2: `.venv/bin/ruff check lambwright tests` and `.venv/bin/ruff format --check` on touched files; `.venv/bin/mypy lambwright`.** Expected: no new findings. Existing E501 at `cli/cli.py:137`, `services/gateway.py:1`, `settings.py:132` are not yours.
- [ ] **Step 3: `make napoleon-gate`.** Expected: no new violations (judge by symbol); report any that are pre-existing.
- [ ] **Step 4: `graphify update .`.**
- [ ] **Step 5: Run the `gauntlet` skill** against the branch. The change touches an AWS write path, so its evidence report must include the real-AWS results of Task 8 and the Stubber payload tests.
- [ ] **Step 6: Commit any fixes** `FIX: <what the gates found>`, and hand the branch back for review.
