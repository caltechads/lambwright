# Spec Backlog: Replacements, Terraform Lookups, validate, schema, plan, status Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Bring the code up to the parts of `docs/spec/v1.md` that are specified but missing, starting with `${lambwright.*}` replacements and `${terraform.X}` from a Terraform statefile declared in a deployfish-style `terraform:` block, which the secrets plan needs. Everything here ships under changelog heading 0.2.0.

**Architecture:** A `ReplacementValues` class for `${lambwright.project|environment|function|version}`; a `TerraformConfig` model whose `lookups:` map spells out which Terraform outputs are available; a `StateGateway` (botocraft S3) behind the existing Protocol pattern; a lazy `TerraformLookups` that reads state only when a `${terraform.X}` is used and redacts sensitive outputs; then `schema`, `validate`, a `Preflight` class with `plan`, and `status`, each a thin CLI command over a service class.

**Tech Stack:** Python 3.11+, pydantic v2, click, botocraft >= 0.37.2 (S3 `S3Object.contents()`, ECR, Lambda), pytest, botocore `Stubber`.

**Spec:** `docs/spec/v1.md` (Config, Commands, Release flow, Open), `CONTEXT.md` (Statefile, Lookup, Plan, Preflight), ADRs 0001-0007 (0005 secrets, 0006 Terraform values and replacements, 0007 tags). The secrets work that follows this plan: `docs/superpowers/plans/2026-12-08-secret-scope-kms-key-env-files.md`.

## Config shape (decided by the owner, 2026-12-08)

```yaml
terraform:
  statefile: 's3://caltech-imss-ads-terraform-state/env:/${lambwright.environment}/myapp/app'
  profile: sso-ads-prod
  region: us-west-2
  lookups:                      # name used in ${terraform.NAME}: output name in the state
    ecr_repo_url: ecr_repository_url
    kms_key_arn: kms_key_arn
    subnets: subnets            # a list output may be declared; using it as text is an error
image: ${terraform.ecr_repo_url}:${lambwright.version}
functions:
  hello:
    environment:
      FUNCTION: ${lambwright.function}
      WHERE: ${lambwright.project}-${lambwright.environment}
    per_environment_overrides:  # was `environments:`; renamed in Task 2
      prod:
        memory: 512
```

The available Terraform outputs are spelled out in the file, so nobody has to run `terraform output` to learn them, and `${terraform.NAME}` shows where each value came from. The statefile URL is explicit and uses `${lambwright.environment}`; there is no `{environment}` form and no workspace derivation. This replaces the `statefiles:` list in the draft spec (Task 10 updates it, and ADR 0006 records the decision).

## What the code has and lacks (read 2026-12-08)

| Spec item | State |
|---|---|
| `release`, `promote`, `demote`, `settings`, `version` | Present |
| `${environment}`, `${version}`, `${env.X}` | Present, bare names only |
| `${lambwright.*}` replacements | **Missing** (new) |
| `terraform:` block and `${terraform.X}` | **Missing.** `_replace` raises "not supported yet"; `Config` has no `terraform` |
| `validate`, `schema`, `plan`, `status` | **Missing** |
| Preflight (Shell exists, Image tag in ECR, no Release in progress) | **Missing** |
| `secrets` | Missing (the other plan) |
| Gradual Promote checks Alias alarms and Demotes on alarm | **Implemented** by [ADR 0010](../../../doc/source/adr/0010-gradual-promote-reads-alias-alarms-and-demotes.rst) and [its plan](2026-12-11-gradual-promote-alias-alarms.md) (alarm Preflight, check between Steps, Demote to the prior Version). It was missing when this plan was written |
| One idempotency token per run | Missing |

**Not in this plan** (still backlog; say if you want any pulled in): the idempotency token and wait-timeout policy; finding `${version}` when not run from the project root; multi-Function ordering and partial failure; cross-account execution; ECR in a mixed test/prod account.

## Global Constraints

- Tools: `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. After edits: ruff and mypy on touched files and `make napoleon-gate`; fix everything or report it as pre-existing.
- Layout (AGENTS.md): models in `lambwright/models/`, logic in `lambwright/services/` as cohesive classes (methods <= 60 lines), CLI display only in `lambwright/cli/`, settings only in `lambwright/settings.py`. Docstring contract and Napoleon `#:` comments apply.
- AWS goes through botocraft, and only `services/gateway.py` calls it. If botocraft lacks something, stop and ask whether to extend botocraft or use boto3.
- A sensitive Lookup value never appears in output or in an exception message; it shows as `***`.
- Tests are offline: fakes behind the gateway Protocols plus botocore `Stubber`. No new dependency without approval.
- Releases use image **tags**, not digests (owner decision). Task 7 only checks the tag exists.
- Changelog heading is `0.2.0` (owner decision). Do not change `pyproject.toml`, `.bumpversion.cfg` or any other version string, and do not invent a release date.
- Branch before implementing: `git switch -c feature/spec-backlog`. Checkpoint commit `4c62c84` holds the scaffold, spec and ADRs.

## Decisions taken and decisions still open

Taken: one `terraform:` block with explicit `statefile`, `profile`, `region` and a `lookups:` map (replaces B1, B2, B3); values used as `${terraform.NAME}`; the statefile URL uses `${lambwright.environment}`; no ECR digest (B5); changelog 0.2.0 (B6); `${lambwright.project}`, `${lambwright.function}`, `${lambwright.environment}` replacements; a Function's per-Environment settings are `per_environment_overrides:`.

Still open, with a recommended default I will use unless told otherwise:

- **B4. Non-string outputs.** Strings, numbers and booleans are used as text; a list or map used in `${terraform.X}` is an error naming the output. A declared list output that nothing references is fine (your example declares `subnets`).
- **R1. Bare placeholders.** Keep `${environment}` and `${version}` as aliases of `${lambwright.environment}` and `${lambwright.version}`, so the spec's examples keep working. Alternative: drop the bare forms (0.1.0 is unreleased).
- **R2. Decided (owner):** `${lambwright.*}` works anywhere in the file, including the `terraform.statefile` URL and `env_files` paths; the brace form `{environment}` does not exist. `${lambwright.function}` is valid only inside a Function's section; using it elsewhere is an error. `${lookup.X}` is not a namespace; using it is an error that names `${terraform.X}`.
- **R3. Tag mutability.** Tags are human-readable but mutable unless the ECR repository has tag immutability on (a Terraform setting). Preflight will not check it. Say if you want a warning when the repository is mutable.
- **B7. Task order.** Tasks 1-4 are needed by the secrets plan. Tasks 5-9 are independent of each other and can be cut or reordered.

## Review Focus

- A config with no `${terraform.*}` makes no S3 call, so `validate` and tests run offline and without credentials.
- A sensitive output shows as `***` in `plan`, `validate`, errors and `--verbose`, even inside a longer string.
- Only declared lookups resolve; an undeclared `${terraform.X}` error lists the declared names; a declared output missing from the state errors only when referenced.
- `${lambwright.function}` outside a Function errors; an unknown `${lambwright.x}` lists the known names; bare `${environment}` still works (R1).
- The statefile URL: `${lambwright.*}` is replaced and a literal `{environment}` is not; a non-`s3://` URL, a URL with no key, and an unknown placeholder are errors.
- `plan` and `validate` write nothing and make no mutating AWS call.
- Preflight failures stop a Release before `update_code`; an in-progress update is detected from `LastUpdateStatus`.
- A Function in the file with no Shell fails `validate`; a live `<project>-<environment>-*` Function not in the file is a warning only.

---

### Task 1: `${lambwright.*}` replacements

**Files:** Modify `lambwright/services/config_loader.py` (`_replace`, `_walk`, `resolve`); Create `lambwright/services/replacements.py`; Test `tests/test_replacements.py` (create).

**Interfaces:**
- Produces: `ReplacementValues(project: str, environment: str, version: str)` (frozen dataclass) with `values(self, function: str | None = None) -> dict[str, str]` returning `lambwright.project`, `lambwright.environment`, `lambwright.version`, the bare aliases `environment` and `version` (R1), and `lambwright.function` only when `function` is given.
- `_replace` raises `ConfigurationError` for an unknown `lambwright.<name>` listing the known names, and for `lambwright.function` when no function is in scope.

- [ ] **Step 1: Write failing tests:** `test_project_environment_version_replaced`; `test_function_replaced_only_inside_a_function`; `test_function_at_top_level_errors`; `test_unknown_lambwright_name_lists_known_names`; `test_bare_environment_and_version_still_work`; `test_replacements_apply_to_image_and_function_environment`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_replacements.py -q`; expect failures.
- [ ] **Step 3:** Implement; `resolve` builds the values per Function from `config.project` and the Environment.
- [ ] **Step 4:** Run the tests and `.venv/bin/mypy lambwright/services`; expect pass.
- [ ] **Step 5:** Commit `FEATURE: lambwright.* replacements`.

### Task 2: `terraform:` model and `per_environment_overrides`

**Files:** Modify `lambwright/models/config.py`, `lambwright/services/config_loader.py` (the one use of `fn.environments`), `tests/` and any doc that shows the old name; Test `tests/test_config_models.py` (create).

**Interfaces:**
- Produces: `TerraformConfig(statefile: str, profile: str | None = None, region: str | None = None, lookups: dict[str, str] = {})` with a validator requiring `s3://<bucket>/<key>` (both non-empty) and lookup names matching `[A-Za-z_][A-Za-z0-9_]*`; `Config.terraform: TerraformConfig | None = None`.
- Renames `FunctionConfig.environments` to `FunctionConfig.per_environment_overrides: dict[str, FunctionOverride]` (owner decision, 2026-12-08: it removes the confusion with the top-level `environments:` and the Function's `environment:`). The old name is not kept; `extra="forbid"` rejects it. `FunctionOverride` does not take `env_files` or `secrets`.

- [ ] **Step 1: Write failing tests:** `test_terraform_block_parses_the_example`; `test_statefile_must_be_s3_url_with_key`; `test_lookup_name_must_not_contain_dots`; `test_unknown_key_in_terraform_block_rejected`; `test_config_without_terraform_still_valid`; `test_per_environment_overrides_apply_for_that_environment_only`; `test_old_environments_key_under_a_function_is_rejected`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement; keep `extra="forbid"`; update `resolve` to read `fn.per_environment_overrides`.
- [ ] **Step 4:** Run the whole suite and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: terraform block; rename Function environments to per_environment_overrides`.

### Task 3: StateGateway and TerraformLookups

**Files:** Modify `lambwright/services/gateway.py`; Create `lambwright/services/lookups.py`; Test `tests/test_lookups.py`, `tests/test_state_gateway.py`, `tests/fakes.py` (create or extend with `FakeStateGateway`).

**Interfaces:**
- Produces: `StateGateway` Protocol: `read(self, bucket: str, key: str, profile: str | None, region: str | None) -> bytes`; `BotocraftStateGateway` implementing it with botocraft `S3Object` (`contents().Body.read()`), session from `profile` and `region` (default credential chain when `None`).
- Produces: `statefile_location(statefile: str, replacements: Mapping[str, str]) -> tuple[str, str]` returning `(bucket, key)` with `${lambwright.*}` replaced (R2); an unknown placeholder, or a literal `{environment}` left in the URL, is a `ConfigurationError`.
- Produces: `LookupValues(declared: Mapping[str, str], outputs: Mapping[str, Output])` with `get(self, name: str) -> str` (undeclared name lists declared names; declared output absent from the state errors naming the output; list or map errors per B4) and `redact(self, text: str) -> str` replacing any sensitive output value with `***`. `Output` is a frozen dataclass `(value: object, sensitive: bool)`.
- Produces: `TerraformLookups(config: TerraformConfig, gateway: StateGateway)` with `load(self, replacements: Mapping[str, str]) -> LookupValues` (one S3 read; only declared outputs kept).

- [ ] **Step 1: Write failing tests** with `FakeStateGateway` serving Terraform state JSON (`{"outputs": {"name": {"value": ..., "sensitive": bool}}}`): `test_location_replaces_lambwright_environment_in_url`; `test_location_rejects_brace_environment_form`; `test_location_rejects_non_s3_and_unknown_placeholder`; `test_get_returns_declared_output`; `test_undeclared_lookup_lists_declared_names`; `test_declared_output_missing_from_state_errors_only_when_got`; `test_list_output_declared_but_unreferenced_is_fine`; `test_list_output_referenced_errors_naming_output`; `test_number_and_bool_become_text`; `test_sensitive_output_redacted_inside_longer_text`; `test_load_makes_one_gateway_call`; gateway test with `Stubber` on a real client: `get_object` receives the derived `Bucket` and `Key`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement. Errors are `ConfigurationError`; never include a sensitive value.
- [ ] **Step 4:** Run the tests and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: Terraform Lookups`.

### Task 4: `${terraform.X}` in the resolver and the Release commands

**Files:** Modify `lambwright/services/config_loader.py` (`_replace`, `resolve`), `lambwright/cli/release.py` (`_context`); Test `tests/test_config_resolve.py` (create).

**Interfaces:**
- Consumes: Tasks 1 and 3.
- Produces: `resolve(config, environment, version, env_file=None, lookups: TerraformLookups | None = None, *, only=None)`; `${terraform.X}` is filled lazily from `LookupValues.get`, so state is read only when a placeholder is present; a `${terraform.X}` with no `terraform:` block raises `ConfigurationError("no terraform block declared")`.

- [ ] **Step 1: Write failing tests:** `test_image_uses_lookup`; `test_lookup_in_function_environment`; `test_no_lookup_placeholder_means_no_state_read`; `test_lookup_without_terraform_block_errors`; `test_lookup_namespace_is_rejected_naming_terraform`; `test_sensitive_lookup_not_in_error_text`; `test_existing_env_and_version_placeholders_unchanged`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement a lazy mapping passed to `_replace`; remove the "not supported yet" text. In `_context`, build `BotocraftStateGateway` and `TerraformLookups` from `config.terraform`.
- [ ] **Step 4:** Run the whole suite and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: resolve ${terraform.X} from the Terraform statefile`.

### Task 5: `schema`

**Files:** Create `lambwright/cli/validate.py` (holds `schema` and `validate`, Task 6); Modify `lambwright/cli/__init__.py` (import it); Test `tests/test_cli_schema.py`.

**Interfaces:** `lambwright schema` prints `Config.model_json_schema()` as JSON to stdout, exit 0.

- [ ] **Step 1: Write failing tests:** `test_schema_prints_valid_json_with_project_and_functions`; `test_schema_includes_terraform_block`.
- [ ] **Step 2-4:** Run to fail, implement, run to pass.
- [ ] **Step 5:** Commit `FEATURE: lambwright schema`.

### Task 6: `validate`

**Files:** Create `lambwright/services/validate_service.py`; Modify `lambwright/cli/validate.py`, `lambwright/services/gateway.py` (`LambdaGateway.function_exists(function_name: str) -> bool`, `LambdaGateway.list_function_names(prefix: str) -> list[str]`); Test `tests/test_validate_service.py`, `tests/test_cli_validate.py`.

**Interfaces:**
- Produces: `Problem` (frozen dataclass): `level: Literal["error", "warning"]`, `message: str`. `ValidateService(lookups: TerraformLookups | None = None, gateway: LambdaGateway | None = None)` with `check(self, config: Config, environment: str, version: str, env_file: Mapping[str, str] | None = None, *, terraform: bool = False, shells: bool = False) -> list[Problem]`.
- Checks: the file loads; the Environment exists; every placeholder resolves (Lookups read only with `terraform=True`; otherwise `${terraform.*}` is skipped and reported as "not checked"); with `shells=True`, each Function's Shell and `live` Alias exist (error) and a live `<project>-<environment>-*` Function not in the file is a warning.
- CLI: `lambwright validate ENVIRONMENT [--config] [--env-file] [--terraform] [--shells]`; exit 0 when no errors, 2 when any error; warnings are printed.

- [ ] **Step 1: Write failing tests:** `test_unknown_environment_is_an_error`; `test_unresolved_env_placeholder_is_an_error`; `test_lookup_skipped_without_terraform_flag`; `test_lookup_checked_with_flag`; `test_missing_shell_is_an_error`; `test_unlisted_live_function_is_a_warning_only`; `test_validate_makes_no_mutating_call`; CLI: `test_exit_2_on_error_and_0_on_warning_only`; `test_sensitive_value_not_printed`.
- [ ] **Step 2-4:** Run to fail, implement, run to pass.
- [ ] **Step 5:** Commit `FEATURE: lambwright validate`.

### Task 7: Preflight

**Files:** Create `lambwright/services/preflight.py`; Modify `lambwright/services/gateway.py` (`EcrGateway` Protocol and `BotocraftEcrGateway`, plus `LambdaGateway.update_status(function_name: str) -> str`), `lambwright/services/release_service.py`; Test `tests/test_preflight.py`, `tests/test_release_service.py`.

**Interfaces:**
- Produces: `EcrGateway.tag_exists(self, image: str) -> bool` for `repository:tag`. `PreflightCheck` Protocol: `check(self, spec: FunctionSpec) -> list[Problem]` (so the secrets plan adds a Secrets check). `Preflight(checks: Sequence[PreflightCheck])` with `run(self, spec: FunctionSpec) -> list[Problem]`. Built-in checks: `ShellExists`, `ImageTagExists`, `NoReleaseInProgress` (error when `LastUpdateStatus == "InProgress"`).
- `ReleaseService.__init__(..., preflight: Preflight | None = None)`; `release()` runs it before `update_code` and raises `ReleaseError` listing every error. `update_code` keeps receiving the tag reference.

- [ ] **Step 1: Write failing tests:** `test_missing_shell_blocks_release_before_any_lambda_write`; `test_missing_image_tag_blocks_release`; `test_in_progress_update_blocks_release`; `test_all_errors_listed_together`; `test_preflight_none_keeps_current_behavior`; `test_release_still_sends_the_tag_reference`; ECR gateway test with `Stubber` on `describe_images` (found and `ImageNotFoundException`).
- [ ] **Step 2-4:** Run to fail, implement, run to pass.
- [ ] **Step 5:** Commit `FEATURE: Preflight for Release`.

### Task 8: `plan`

**Files:** Create `lambwright/services/plan_service.py`, `lambwright/cli/plan.py`; Modify `lambwright/cli/__init__.py`, `lambwright/services/gateway.py` (`LambdaGateway.get_live_configuration(function_name: str) -> LiveConfiguration`); Test `tests/test_plan_service.py`, `tests/test_cli_plan.py`.

**Interfaces:**
- Produces: `LiveConfiguration` (frozen dataclass): `version: str`, `image_uri: str | None`, `command: list[str]`, `memory: int`, `timeout: int`, `ephemeral_storage: int`, `environment: dict[str, str]`. `PlanChange` (frozen dataclass): `function: str`, `field: str`, `old: str`, `new: str`. `PlanService(gateway: LambdaGateway, preflight: Preflight)` with `plan(self, specs: Sequence[FunctionSpec]) -> PlanResult` (changes plus Preflight problems). `lambwright plan ENVIRONMENT [--config] [--env-file] [--function]`; exit 0 when no Preflight errors, 2 otherwise; prints changes, writes nothing to AWS, redacts sensitive Lookup values.

- [ ] **Step 1: Write failing tests:** `test_plan_reports_only_changed_fields`; `test_plan_with_no_changes_says_so`; `test_plan_includes_preflight_problems`; `test_plan_makes_no_write_call`; `test_plan_redacts_sensitive_lookup_value`.
- [ ] **Step 2-4:** Run to fail, implement, run to pass.
- [ ] **Step 5:** Commit `FEATURE: lambwright plan`.

### Task 9: `status`

**Files:** Create `lambwright/services/status_service.py`; Modify `lambwright/cli/plan.py`; Test `tests/test_status_service.py`.

**Interfaces:** `StatusService(gateway: LambdaGateway)` with `status(self, specs: Sequence[FunctionSpec]) -> list[FunctionStatus]`; `FunctionStatus` (frozen dataclass): `function: str`, `live_version: str`, `routing: dict[str, float]`, `image_uri: str | None`, `versions: list[str]`. `lambwright status ENVIRONMENT [--config] [--function]` prints a table (JSON with the global `--output json`). Alarm state is not included (it belongs to the alarm-driven Promote item).

- [ ] **Step 1: Write failing tests:** `test_status_reports_live_version_and_routing`; `test_status_lists_published_versions_ascending`; `test_status_missing_alias_raises_release_error`.
- [ ] **Step 2-4:** Run to fail, implement, run to pass.
- [ ] **Step 5:** Commit `FEATURE: lambwright status`.

### Task 10: Docs and changelog

**Files:** `docs/spec/v1.md`, `doc/source/adr/0005-...rst` (placeholder wording), `doc/source/overview/configuration.rst` (still template text; add a `lambwright.yml` section), `doc/source/overview/usage.rst`, `doc/source/changelog.rst`, `CONTEXT.md`.

- [ ] **Step 1:** Update the spec: replace the draft `statefiles:` list with the `terraform:` block, add the `${lambwright.*}` replacements, change the Release flow from "Image digest" to "Image tag", and remove the Open items this plan settles.
- [ ] **Step 2:** Document `terraform:`, `${terraform.X}`, `${lambwright.*}`, `validate`, `schema`, `plan`, `status` in the overview pages.
- [ ] **Step 3:** Add changelog entries under the heading `0.2.0`, in the file's existing style. Leave the date and every version string alone.
- [ ] **Step 4:** Commit `DOCS: Terraform lookups, lambwright replacements and read-only commands`.

### Task 11: Verification (gauntlet, Tier 2; Tier 3 for the redaction path)

- [ ] Failure model for the redaction path: a sensitive output leaking through `plan` output, `validate` output, an exception, or `--verbose`. Check: a test with a sentinel value that greps stdout, stderr and exception text for it across every command.
- [ ] Fresh run after the last edit: `.venv/bin/pytest -q`; ruff and mypy on touched files; `make napoleon-gate` (pre-existing failures reported separately).
- [ ] Manual mutants, each must fail a test, then restore: make `${terraform.X}` read state eagerly; stop redacting inside a longer string; resolve `${lambwright.function}` at top level instead of erroring; run Preflight after `update_code` instead of before.
- [ ] Real execution: the Stubber and CLI tests are the realistic invocation. No real AWS call is made; say so.
- [ ] Final report in the gauntlet format.

---

## Plan Review (self-review against the spec, the owner's answers and the code as read)

1. **Spec coverage.** `terraform:` and `${terraform.X}`: Tasks 2-4. `${lambwright.*}`: Task 1. `validate`, `schema`, `plan`, `status`: Tasks 6, 5, 8, 9. Preflight: Task 7. Sensitive Lookups shown as `***`: Tasks 3, 6, 8, 11. Items not covered are listed under "Not in this plan".
2. **Changes from the owner's answers.** The `statefiles:` list and its workspace key derivation became one explicit `terraform:` block (Tasks 2-3, no `state_key`); the digest work in Preflight and Release was removed (Task 7 only checks the tag); the heading is `0.2.0` with no other version change (Task 10).
3. **Findings that matter.** (a) The state bucket and Environment may be in different accounts, hence `profile` and `region` in the block. (b) Release currently skips Preflight, so Task 7 changes Release behavior, though not what it sends to Lambda. (c) `validate` must work offline when a config has no lookups. (d) Tags are mutable unless ECR immutability is on (R3).
4. **Dependency on the secrets plan.** It needs Tasks 1-4 (replacements, terraform model, lookups, resolver wiring) and, for its Secrets check, the `PreflightCheck` Protocol from Task 7. Tasks 5, 6, 8 and 9 can be built before or after it. Both plans change `resolve()` and `cli/release.py::_context`, so merge in this order.
5. **Type consistency.** `Problem`, `TerraformConfig`, `LookupValues`, `TerraformLookups`, `ReplacementValues`, `PreflightCheck` and `LiveConfiguration` use the same names wherever they appear.
6. **Proportion.** Eleven tasks; Tasks 5 and 9 are small; Task 7 touches Release behavior and carries the most risk.
7. **Unverified at plan time.** `S3ObjectManager.get`'s exact signature in botocraft (the implementer confirms it before Task 3); that botocraft's ECR model supports a tag existence check with `describe_images` (Task 7 stubs it and confirms); the `LastUpdateStatus` field on the model Lambda `get` returns; that `${lambwright.function}` is wanted in the secrets plan's `env_files` paths (R2 allows it).
