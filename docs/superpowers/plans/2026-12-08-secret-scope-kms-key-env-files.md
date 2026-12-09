# Secret Scope, KMS Key and Layered Env Files Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `lambwright secrets` writes SecureStrings to Parameter Store with an explicit KMS key, at project or Function scope, from layered Env files, and a Release pins each Function's Secrets, as ADR 0005 specifies.

**Architecture:** New pydantic models for `env_files` and `secrets:`; one class to layer Env files; one to turn declarations into per-Function `SecretSpec`s; a `ParameterGateway` (botocraft `ParameterManager`) kept behind the same Protocol pattern as `LambdaGateway`; a `SecretService` for create/update/diff/show/delete; a `SecretPinner` used by the Release; a new `secrets` CLI group. `${env.*}` inside `secrets:` is resolved only at write time.

**Tech Stack:** Python 3.11+, pydantic v2, click, botocraft >= 0.37.2 (`ParameterManager.create/update` take `KeyId`), pytest, botocore `Stubber`.

**Spec:** `doc/source/adr/0005-secret-scope-kms-key-and-layered-env-files.rst`, `doc/source/adr/0003-...rst`, `docs/spec/v1.md` (Config, Secrets, Release flow).

## Global Constraints

- Tools: `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. Quality gate after edits: ruff and mypy on touched files, `make napoleon-gate`; fix everything or report it as pre-existing.
- Layout (AGENTS.md): models in `lambwright/models/`, logic in `lambwright/services/` as cohesive classes (methods <= 60 lines), CLI display only in `lambwright/cli/`, settings only in `lambwright/settings.py`. Docstring contract and Napoleon `#:` comments apply.
- Only `services/gateway.py` calls botocraft. No botocraft change is needed; if one seems needed, stop and ask.
- No secret value in any log line, exception message, table, JSON or `--verbose` output. Errors name keys, paths and files only.
- Changelog heading is `0.2.0` (D6). Do not change `pyproject.toml`, `.bumpversion.cfg` or any other version string, and do not invent a release date.
- Placeholders: use the `${lambwright.project|environment|function|version}` replacements from the backlog plan (bare `${environment}` and `${version}` remain aliases). Anywhere this plan says "`${environment}`", it means that mechanism.
- Tests are offline. Add no dependency without approval (D7: no moto; use `Stubber`).
- Branch before implementing: `git switch -c feature/secret-scope-env-files`. The checkpoint commit `4c62c84` already holds the scaffold, spec and ADRs 0001-0005.

## Owner decisions needed

- **D1. Decided: the spec backlog comes first.** `${terraform.X}` did not exist when this plan was written (`config_loader._replace` raised "not supported yet"; `Config` had no `statefiles`). The owner chose to build it, and the rest of the backlog, before this work: see `docs/superpowers/plans/2026-12-08-spec-backlog-lookups-validate-plan-status.md`. **This plan starts after that plan's Tasks 1-4 are merged** (`${lambwright.*}` replacements, the `terraform:` model, `TerraformLookups`, and `${terraform.X}` in `resolve`). Where this plan says `lookups: Mapping[str, str]`, use the `Lookups` Protocol added in Task 3 Step 0 (see below; the shipped code types it as the concrete `TerraformLookups`), and add the Secrets Preflight check to the `PreflightCheck` Protocol from that plan's Task 7 if it has landed. The two plans both change `resolve()`, `cli/release.py::_context` and `cli/plan.py::_build_specs`, so merge them in that order and rebase this plan's Task 3 and Task 7 onto the result. **[AMENDED after the final review of the backlog branch; each amendment below is marked `[AMENDED]` and was checked against the shipped code.]**
- **D2. `--env-file`.** `release`, `promote` and `demote` take one `--env-file`. ADR 0005 puts Env files in the config. Recommended: remove the flag (0.1.0, no users) so there is one source of truth. Alternative: keep it as a last, highest-precedence layer. **[AMENDED]** The backlog branch spread `--env-file` further than "three commands": it is now an option on `release`, `promote`, `demote` and `status` (via `_common` in `cli/release.py`), on `plan` (also `_common`) and on `validate` (its own `@click.option` in `cli/validate.py`). It is parsed by `_parse_env_file` in `cli/release.py` and passed to `resolve()` through `_build_specs` (`cli/plan.py`) and to `ValidateService.check`. It is documented in the 0.2.0 changelog (the `validate` entry, and the entry on `promote`/`demote`/`status`), `doc/source/overview/usage.rst` (the shared options paragraph and the `promote`/`demote`/`status` note) and `doc/source/overview/configuration.rst` (the `${env.X}` paragraphs). Removing it (D2) touches all of those: see Task 7 and Task 9.
- **D3. Secret values.** Recommended: a `secrets:` value must be exactly one `${env.NAME}` reference; a literal value is a config error. This keeps a secret out of `lambwright.yml` and out of pydantic error messages, which echo input.
- **D4. `create` vs `update`.** Recommended: `create` writes parameters that do not exist and fails if one does; `update` overwrites changed values and fails if one is missing; both skip an unchanged value.
- **D5. `secrets sync`.** It needs one new Lambda read (the live Version's environment). Recommended: keep it as the last task, so it can be cut and shipped later without affecting the rest.
- **D6. Decided: changelog heading `0.2.0`** (owner, 2026-12-08), shared with the backlog plan. No other version string changes and no release date is invented.
- **D8. Decided (owner, 2026-12-08):** the key is named `default_kms_key_arn` and is required in a `secrets:` section; every Secret is injected into the Function's environment under the last part of its path, so it is named once; lambwright stops when `default_kms_key_arn` or the Secrets are missing; `${terraform.X}` replaces `${lookup.X}`; the statefile URL uses `${lambwright.environment}`; a Function's per-Environment settings are `per_environment_overrides:` (not `environments:`).
- **D9. Names I chose, please confirm.** (a) The Function-level override is also called `default_kms_key_arn`, and a single Secret's override is `kms_key_arn`. (b) A config with no `secrets:` section anywhere is valid for every command except `lambwright secrets`, which stops with "no secrets defined". (c) `per_environment_overrides` was chosen over `overrides`, and it does not take `env_files` or `secrets`.
- **D7. moto.** Recommended: do not add it. `Stubber` proves `KeyId` is sent. This also closes the open question about overwrite without `KeyId`, because lambwright never relies on it.

## Review Focus

- A secret value must not appear anywhere: a missing `${env.X}` error names the key only; a pydantic error for a bad entry does not echo the value; `diff` prints `new`/`changed`/`same` only.
- Same key at project and Function scope: the Function's wins for that Function; two Functions with different `env_files` write different values at different paths.
- `env_files` paths resolve against the directory of `lambwright.yml`, not the working directory; a missing file is an error naming the path; `${lambwright.*}` and the bare `${environment}` are replaced in a path, and `${env.*}` and `${terraform.*}` are not.
- Every write passes `KeyId`, including an update of an existing parameter; no key at any level fails `validate`/`plan` before any AWS call.
- A Release refuses before any Lambda call when a pinned parameter does not exist; an `ssm:<path>:<n>` value is not re-pinned; a Function's own `ssm:` references from `environment:` are pinned too.
- A project Secret is written once per run, not once per Function; a failure part-way stops the run and reports what was written.

---

### Task 1: Config models

**Files:**
- Modify: `lambwright/models/config.py`
- Test: `tests/test_config_models.py` (create)

**Interfaces:**
- Produces: `SecretEntry(value: str, kms_key_arn: str | None = None)`; `SecretsBlock(default_kms_key_arn: str | None = None, entries: dict[str, SecretEntry])` built from a mapping where `default_kms_key_arn` is lifted out and a bare string becomes `SecretEntry(value=...)`; a block with no entries is a validation error; `EnvironmentSpec.env_files: list[str]`; `FunctionConfig.env_files: list[str]`; `FunctionConfig.secrets: SecretsBlock`; `Config.secrets: SecretsBlock`. A string `env_files` is accepted as a one-item list.
- Produces: `SecretSpec` (frozen): `name: str` (the last part of `path`, also the injected environment variable name), `scope: Literal["project", "function"]`, `path: str`, `kms_key_arn: str`, `env_key: str`; `FunctionSpec.secrets: list[SecretSpec] = []`.
- `FunctionConfig.per_environment_overrides` already exists (renamed in the backlog plan, Task 2); do not touch it here except to confirm `secrets` and `env_files` are not accepted inside it.

- [ ] **Step 1: Write failing tests:** `test_env_files_string_becomes_list`; `test_secrets_block_lifts_default_kms_key_arn_and_accepts_bare_string`; `test_secrets_block_without_entries_is_rejected`; `test_per_environment_overrides_reject_secrets_and_env_files`; `test_secret_name_must_be_upper_snake` (`db_password` rejected, `default_kms_key_arn` and `kms_key_arn` never treated as names); `test_secret_value_must_be_single_env_reference` (D3: `${env.X}` ok, `literal` and `a${env.X}b` rejected); `test_rejected_literal_value_is_not_in_the_error_message` (assert the literal is absent from `str(exc)`); `test_function_secrets_and_env_files_parse`; `test_unknown_key_in_secret_entry_rejected`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_config_models.py -q`; expect failures.
- [ ] **Step 3:** Implement the models above. The value check is a `field_validator` raising a message that never includes the input. `SecretsBlock` uses `model_validator(mode="before")`. `extra="forbid"` stays on every model.
- [ ] **Step 4:** Run the tests and `.venv/bin/mypy lambwright/models/config.py`; expect pass.
- [ ] **Step 5:** Commit `FEATURE: config models for env_files and secrets`.

### Task 2: Env file layers

**Files:**
- Create: `lambwright/services/env_files.py`
- Test: `tests/test_env_files.py` (create)

**Interfaces:**
- Produces: `EnvValues` (frozen dataclass): `values: dict[str, str]`, `origin: dict[str, str]` (key to file path, never the value).
- Produces: `EnvFileLayers(base_dir: Path)` with `load(self, paths: Sequence[str], replacements: Mapping[str, str]) -> EnvValues`, where `replacements` comes from `ReplacementValues.values(function)` in the backlog plan.

- [ ] **Step 1: Write failing tests** with `tmp_path`: `test_later_file_overrides_earlier_and_origin_names_it`; `test_relative_paths_resolve_against_base_dir_not_cwd` (use `monkeypatch.chdir` elsewhere); `test_lambwright_placeholders_in_path_are_replaced` (project, environment, function, and the bare `${environment}`); `test_env_or_lookup_placeholder_in_path_is_an_error`; `test_missing_file_raises_naming_the_path`; `test_empty_list_gives_empty_values`; `test_parse_matches_existing_rules` (comments, blank lines, first `=` splits, whitespace trimmed, same as `release._parse_env_file`).
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement `EnvFileLayers`; reuse the existing line-parsing rules; raise `ConfigurationError` for a missing file or a bad placeholder. Error text names paths, never values.
- [ ] **Step 4:** Run the tests and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: layered Env files`.

### Task 3: Resolve secrets per Function

**Files:**
- Create: `lambwright/services/secret_declarations.py`
- Modify: `lambwright/services/config_loader.py` (`resolve`)
- Test: `tests/test_secret_declarations.py` (create); `tests/test_config_resolve.py` (create)

**Interfaces:**
- Consumes: Task 1 models, Task 2 `EnvValues`.
- Produces: `SecretDeclarations(config: Config, environment: str, lookups: LookupReader)` **[AMENDED]** (the object `Lookups.load()` returns, see Step 0; not `Mapping[str, str]`) with `for_function(self, name: str) -> list[SecretSpec]`. Paths: project `/<project>/<environment>/<KEY>`; Function `/<project>/<environment>/<function>/<KEY>` (`<function>` is the key in `functions:`). Key precedence: the Secret's `kms_key_arn`, then `functions.<f>.secrets.default_kms_key_arn`, then `secrets.default_kms_key_arn`. The key has `${terraform.X}` and `${lambwright.*}` replaced. It raises `ConfigurationError` (exit 2) naming the section when: a project `secrets:` section has no `default_kms_key_arn`; a Function-scope section has neither its own default nor the project's; a Secret has no entries; or a Function's `environment:` declares a variable named like a Secret that applies to it.
- Produces: `resolve(config, environment, version, env: EnvValues | None = None, lookups: Lookups | None = None, *, only=None)** **[AMENDED]** (`Lookups` is the Protocol from Step 0; today `resolve` takes `env_file: dict[str, str] | None` and `lookups: TerraformLookups | None`)** -> list[FunctionSpec]`: each `FunctionSpec.environment` gains `NAME: ssm:<path>` for each Secret that applies to that Function, where `NAME` is the last part of the path (own Secret wins over a project Secret of the same name), so nothing is named twice; `secrets` is filled; `${env.*}` is filled from `env.values`; `${terraform.*}` from `lookups` (through `_LazyState`, which reads the statefile on the first use); `secrets:` and `env_files:` are never walked by `_walk`.

- [ ] **Step 0 [AMENDED]: Define the `Lookups` Protocols (removes both `type: ignore[arg-type]`).** Today `resolve()` and `_LazyState` are typed with the concrete `TerraformLookups | None`, but `cli/plan.py::_build_specs` passes a `RecordingLookups` (hence `recording,  # type: ignore[arg-type]` at about line 131) and `ValidateService._resolve` passes a `RecordingLookups` or the `_SkippedLookups` stand-in typed as `object` (hence `lookups,  # type: ignore[arg-type]` at about line 246). The real contract is two methods, so add two `Protocol`s to `lambwright/services/lookups.py`: `LookupReader` (`get(self, name: str) -> str`, `redact(self, text: str) -> str`; satisfied by `LookupValues` and by `_SkippedLookups`) and `Lookups` (`load(self, replacements: Mapping[str, str]) -> LookupReader`; satisfied by `TerraformLookups` and `RecordingLookups`). Use `Lookups | None` in `resolve`, `_LazyState` (and its `_values: LookupReader | None`), `_build_specs` and `ValidateService` (`_resolve`'s `lookups` local, and the constructor's `lookups` and `_recording`). Make `_SkippedLookups.load` return a `LookupReader`. Delete both `type: ignore[arg-type]` comments, then run `.venv/bin/mypy lambwright`; expect it clean without them. No behavior change; the existing suite is the test, plus one test that `RecordingLookups` and `TerraformLookups` both satisfy the Protocol (an assignment checked by mypy, or `isinstance` with `@runtime_checkable`). Commit `FIX: Lookups Protocol replaces the type ignores`.
- [ ] **Step 1: Write failing tests:** `test_project_secret_path`; `test_function_secret_path_has_function_segment`; `test_function_secret_wins_over_project_secret_of_same_name`; `test_key_precedence_secret_then_function_then_project`; `test_terraform_placeholder_in_key_is_replaced`; `test_missing_project_default_kms_key_arn_stops`; `test_function_section_without_any_default_stops`; `test_function_section_inherits_project_default`; `test_secrets_section_with_no_secrets_stops`; `test_environment_variable_named_like_a_secret_stops`; `test_resolve_injects_each_secret_under_its_last_path_part` (assert `DB_PASSWORD` is `ssm:/myapp/test/DB_PASSWORD` and the Function never names it under `environment:`); `test_config_without_any_secrets_section_is_valid`; `test_resolve_does_not_expose_env_value_in_spec` (assert `FunctionSpec` has no value, only `env_key`); `test_resolve_missing_lookup_raises`; `test_two_functions_get_distinct_paths_for_same_key`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement `SecretDeclarations`; extend `resolve` (keep `_walk` for everything else; keep the existing image-tag rule). **[AMENDED]** There is no `resolve` call in `cli/release.py` any more. The two production call sites are `cli/plan.py::_build_specs` (shared by `release`, `promote`, `demote`, `plan` and `status`; `release.py::_context` calls it) and `ValidateService._resolve` in `services/validate_service.py` (used by `validate`). Both must pass `EnvValues`, so both change in Task 7, not here; Task 3 only changes `resolve`'s signature (keep a transitional `env_file` keyword if the suite needs it until Task 7).
- [ ] **Step 4:** Run the tests and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: resolve Secrets per Function with KMS key`.

### Task 4: Parameter gateway

**Files:**
- Modify: `lambwright/services/gateway.py`
- Test: `tests/test_parameter_gateway.py` (create); `tests/fakes.py` (create, holds `FakeParameterGateway`)

**Interfaces:**
- Produces: `StoredParameter` (frozen dataclass): `value: str`, `version: int`. `ParameterGateway` Protocol: `get(self, name: str) -> StoredParameter | None`; `put(self, name: str, value: str, kms_key_arn: str) -> int` (returns the new version); `delete(self, name: str) -> None`. `BotocraftParameterGateway(profile: str, region: str)` implementing it with `Parameter.objects.using(session)`. `BotocraftParameterGateway.parameter_model(name: str, value: str) -> Parameter` builds `Parameter(Name=name, Value=value, Type="SecureString")` and sets nothing else (same minimal-model rule as `configuration_model`).
- Produces: `FakeParameterGateway` (in-memory, records every `put` call as `(name, kms_key_arn)` and never exposes values in its repr).

- [ ] **Step 1: Write failing tests:** `test_parameter_model_is_secure_string_only` (no `Tags`, no extra fields); `test_put_creates_with_key_id_when_missing` and `test_put_updates_with_key_id_when_present` using a real botocore client under `Stubber` with `expected_params` containing `KeyId`, `Type="SecureString"`, and `Overwrite=False`/`True` respectively; `test_get_returns_none_when_missing` (stub `ParameterNotFound`); `test_get_returns_value_and_version`; `test_delete_calls_delete_parameter`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement; `put` calls `get` first to choose create or update, passes `KeyId=kms_key_arn` on both. The Stubber tests must check the botocore-validated `put_parameter` params.
- [ ] **Step 4:** Run the tests and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: ParameterGateway over botocraft`.

### Task 5: SecretService

**Files:**
- Create: `lambwright/services/secret_service.py`
- Test: `tests/test_secret_service.py` (create)

**Interfaces:**
- Consumes: `ParameterGateway`, `SecretSpec`, `EnvValues`.
- Produces: `SecretChange` (frozen dataclass): `scope: str`, `function: str | None`, `name: str`, `path: str`, `status: Literal["new", "changed", "same"]`. `SecretService(gateway: ParameterGateway, progress: Callable[[str], None] = ...)` with `diff(self, secrets: Sequence[SecretSpec], env: EnvValues) -> list[SecretChange]`; `create(self, secrets, env) -> list[SecretChange]`; `update(self, secrets, env) -> list[SecretChange]`; `delete(self, secrets) -> list[str]` (paths); a missing `${env.X}` raises `ConfigurationError` naming the key, before any write.
- Behavior per D4: `create` fails if any target exists (nothing written); `update` fails if any is missing (nothing written); both skip `same`. Project-scope paths appear once.

- [ ] **Step 1: Write failing tests** with `FakeParameterGateway`: `test_diff_reports_new_changed_same_without_values`; `test_create_writes_new_and_refuses_existing_before_any_write`; `test_update_writes_only_changed_and_refuses_missing_before_any_write`; `test_every_write_passes_the_resolved_kms_key_arn`; `test_project_secret_written_once_for_many_functions`; `test_missing_env_key_raises_before_any_write_naming_key`; `test_no_value_in_progress_output` (capture `progress` calls and assert the secret text is absent); `test_delete_returns_paths`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement. Validate everything first (env keys present, existence rules), then write. Compare values only inside the service.
- [ ] **Step 4:** Run the tests and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: SecretService`.

### Task 6: Pin Secrets at Release

**Files:**
- Create: `lambwright/services/secret_pinner.py`
- Modify: `lambwright/services/release_service.py` (`ReleaseService.__init__`, `release`)
- Test: `tests/test_secret_pinner.py` (create); `tests/test_release_service.py` (add cases)

**Interfaces:**
- Produces: `SecretPinner(gateway: ParameterGateway)` with `pin(self, spec: FunctionSpec) -> FunctionSpec`: every `environment` value matching `ssm:<path>` (no `:<n>`) becomes `ssm:<path>:<current version>`; a value already `ssm:<path>:<n>` is unchanged; a missing parameter raises `ReleaseError` naming the path.
- `ReleaseService.__init__(..., pinner: SecretPinner | None = None)`; `release()` pins before the first Lambda call, so a missing parameter fails before `update_code`.

- [ ] **Step 1: Write failing tests:** `test_pins_ssm_references_to_current_version`; `test_already_pinned_value_is_unchanged`; `test_non_ssm_values_are_unchanged`; `test_missing_parameter_raises_naming_path`; in `test_release_service.py`: `test_release_pins_before_any_lambda_call` (fake gateway records order; pinning failure leaves zero Lambda calls) and `test_release_sends_pinned_environment`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement and wire the optional collaborator (default `None` keeps current behavior).
- [ ] **Step 4:** Run the whole suite and mypy; expect pass.
- [ ] **Step 5:** Commit `FEATURE: pin Secret versions at Release`.

### Task 7: CLI wiring and the `secrets` group

**Files:**
- Create: `lambwright/cli/options.py`, `lambwright/cli/secrets.py`
- **[AMENDED]** `options.py` takes everything the command modules currently import from `cli/release.py` or share across modules, not only `_common`, `_apply` and `_run`: `_Redactor`, `_verbose`, `_build_specs` (now in `cli/plan.py`), `_parse_env_file`, `_project_version`, `_steps` if shared, and the exit codes `EXIT_FAILURE`, `EXIT_CONFIG`, `EXIT_TIMEOUT`, `EXIT_CONFLICT`. Today `cli/plan.py` and `cli/validate.py` import these from `cli/release.py`, and `release.py::_context` imports `_build_specs` from `cli/plan.py` inside the function (`# noqa: PLC0415`) to avoid a circular import. Moving `_build_specs` into `options.py` removes that cycle, so the function-local import and its `noqa` go, and the three command modules import only from `options.py`. (This resolves the final review's structural finding.)
- Modify: `lambwright/cli/release.py`, `lambwright/cli/plan.py`, `lambwright/cli/validate.py` (imports and `--env-file`), `lambwright/cli/__init__.py` (it imports the command modules; add `secrets` there, `lambwright/main.py` only imports `cli`), `lambwright/services/validate_service.py` (`check`/`_resolve` take `EnvValues`)
- Test: `tests/test_cli_secrets.py` (create); update `tests/test_cli_commands.py` if it references `--env-file`

**Interfaces:**
- Consumes: Tasks 1-6.
- Produces: `lambwright secrets <create|update|show|diff|delete> ENVIRONMENT [--config PATH] [--function NAME ...]`. `show` lists names, paths, scope, and the stored version, never values. `diff` prints status per Secret. Exit codes as `release`: 2 for config errors (including missing `default_kms_key_arn`, missing env file or key), 1 for failure. `release`, `promote`, `demote` build `EnvValues` from the Environment's `env_files` (plus the Function's, per Function) and construct `SecretPinner`. Per D2 the `--env-file` option is removed. **[AMENDED]** Remove it from every place the branch added it: `_common` in `cli/options.py` (affects `release`, `promote`, `demote`, `plan`, `status`), the `--env-file` option and `env_file` parameter of `validate` in `cli/validate.py`, the `env_file` parameters of `_build_specs`, `_context` and `ValidateService.check`/`_resolve`, and `_parse_env_file` once `EnvFileLayers` replaces it (Task 2 reuses its parsing rules, so keep its tests, retargeted). All five resolve call paths build `EnvValues` from `env_files` instead. The changelog and docs edits are in Task 9.

- [ ] **Step 1: Write failing tests** with `CliRunner` and a patched gateway: `test_diff_output_has_no_values` (secret text absent from stdout and stderr); `test_create_exit_2_when_default_kms_key_arn_missing`; `test_secrets_command_exits_2_when_no_secrets_are_defined_anywhere`; `test_release_works_when_config_has_no_secrets_section`; `test_create_exit_2_when_env_file_missing_names_path`; `test_function_option_limits_scope`; `test_release_uses_function_env_files_layer` (two Functions, different values, assert via the fake gateway paths); `test_env_file_option_is_gone` (D2; assert it for `release`, `promote`, `demote`, `plan`, `status` and `validate`); `test_env_file_secret_sentinel_never_leaves_the_process` (the combined mask, above).
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement. Each Function's env layering is `environment.env_files` then `function.env_files`. Keep business logic out of the CLI. **[AMENDED] Masking.** Today `_Redactor` (in `options.py` after this task) masks only sensitive Lookup values, through `RecordingLookups.redact`, `ValidateService.redact` and `redactor.mask`. A Secret value read from an Env file is a second kind of sensitive text, and error text can echo it (for example a pydantic error or an AWS error). Build one combined mask: `EnvValues` exposes `redact(text)` (replaces every secret value, also in its `repr()`- and JSON-escaped forms, as `TerraformLookups.redact` does), and `_Redactor.mask` becomes the composition `lambda t: env.redact(lookups.redact(t))`, installed at the same sites that set `redactor.mask` today (`_build_specs` returns it; `validate` sets it from `ValidateService`). Pass that mask to `ReleaseService(redact=...)` and `PlanService(..., redactor.mask)`, and apply it at every print site: `_run`'s `print_error` and verbose traceback, `plan`'s `_print`, the `status` table and JSON, `validate`'s problems, and the new `secrets` commands. Extend `tests/test_redaction_sentinel.py` with a second sentinel placed in an Env file and run it through every command in `COMMANDS`, including the `secrets` commands.
- [ ] **Step 4:** Run the whole suite, ruff, mypy, `make napoleon-gate`.
- [ ] **Step 5:** Commit `FEATURE: lambwright secrets commands`.

### Task 8: `secrets sync` (cuttable, D5)

**Files:**
- Modify: `lambwright/services/gateway.py` (add `LambdaGateway.get_environment(function_name: str, alias: str) -> dict[str, str]`), `lambwright/services/secret_service.py`, `lambwright/cli/secrets.py`
- Test: `tests/test_secret_sync.py` (create)

**Interfaces:**
- Produces: `SecretService.sync(self, environment_values: Mapping[str, str], output: Path) -> list[str]`: for each `ssm:<path>:<n>` value reads that exact parameter version, writes `NAME=value` lines to `output` with mode 0600, renames an existing `output` to `<output>.bak` first, and returns the names written. `lambwright secrets sync ENVIRONMENT --function NAME --output PATH` (`--output` required; never overwrites a listed Env file).

- [ ] **Step 1: Write failing tests:** `test_sync_writes_pinned_versions_not_current` (parameter has versions 1 and 2, live pins 1); `test_sync_output_mode_is_0600`; `test_sync_backs_up_existing_output`; `test_sync_refuses_to_write_a_listed_env_file`; `test_sync_output_not_echoed`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement. The gateway reads `Name=f"{path}:{n}"`.
- [ ] **Step 4:** Run the whole suite and gates.
- [ ] **Step 5:** Commit `FEATURE: secrets sync`.

### Task 9: Docs and changelog

**Files:** `docs/spec/v1.md`, `doc/source/overview/` (a page on Secrets and Env files), `doc/source/changelog.rst`, `CONTEXT.md`, `README.md` if it shows `--env-file`. **[AMENDED]** If D2 removes `--env-file`, also edit: `docs/spec/v1.md` (the `validate` row in the Commands table and the Open item on `promote`/`demote`/`status` needing `${env.X}` values), `doc/source/overview/usage.rst` (the shared-options paragraph and the note on `promote`, `demote` and `status`), `doc/source/overview/configuration.rst` (the `${env.X}` paragraphs that say the values come only from `--env-file`), and the 0.2.0 changelog entries that name `--env-file` (the `validate` entry and the `promote`/`demote`/`status` entry). Because 0.2.0 is unreleased, rewrite those entries rather than adding a removal note for them.

- [ ] **Step 1:** Update `docs/spec/v1.md`: remove "not supported yet" remarks that no longer hold, add the D1 interim (literal key or `${env.X}`) if D1 stays as recommended.
- [ ] **Step 2:** Add an overview page with the YAML example from ADR 0005 and the Env file layering rules; link it from `index.rst`.
- [ ] **Step 3:** Changelog entries under the heading `0.2.0` (D6), in the file's existing style; note the removed `--env-file` flag if D2 stays as recommended. Leave the date and every version string alone.
- [ ] **Step 4:** Commit `DOCS: secrets scope, KMS key and Env files`.

### Task 10: Verification (gauntlet, Tier 3: secrets handling)

- [ ] Failure model, each with a check: secret value leaked in output (a test that greps stdout, stderr, exceptions and the fake gateway's repr for a sentinel value across every command); wrong key or scope on write (Stubber `expected_params` including `KeyId` and the path); partial write (D4 pre-validation tests); Release with an unpinned or missing parameter (order test); stale pin.
- [ ] Fresh run after the last edit: `.venv/bin/pytest -q`; ruff and mypy on touched files; `make napoleon-gate` (report pre-existing failures separately).
- [ ] Manual mutants, each must fail a test, then restore: drop `KeyId` from the update path; swap the Function-over-project precedence; resolve `${env.X}` inside `secrets:` at load; skip pinning when the value is already `ssm:`.
- [ ] Real execution: the Stubber/CLI tests are the realistic invocation. No real AWS call is made; say so.
- [ ] Final report in the gauntlet format.

---

## Plan Review (self-review against ADR 0005, ADR 0003 and the code as read)

1. **Spec coverage.** Scope and paths: Task 3. `default_kms_key_arn` levels and precedence, `${terraform.*}`, no fallback: Task 3. `KeyId` on every write: Tasks 4-5. Env files (explicit, list, order, relative, missing, `${environment}` only): Task 2. Load order and write-time `${env.*}` in `secrets:`: Tasks 1, 3, 5. Command `--function` and output labelling: Task 7. `sync --output`: Task 8. Release pinning and the environment variables: Tasks 3 and 6. Docs: Task 9.
2. **Findings from reading the code that change the plan.** (a) `${terraform.*}` and Statefiles are unimplemented, so ADR 0005's example cannot run end to end (D1). (b) Pinning at Release (ADR 0003) is unimplemented, so Task 6 builds it. (c) `--env-file` already exists on three commands (D2). (d) `Config` and its models use `extra="forbid"`, so the new keys must be added or YAML fails. (e) pydantic errors echo input values, so a literal secret in YAML would leak into an error message (D3, Task 1 test).
3. **Pre-existing inconsistency, not fixed here.** `resolve()` names Functions `<project>-<environment>-<name>`, while `CONTEXT.md` says `<project>-<function>-<environment>`. SSM paths use the config key and the environment, so this plan is unaffected; the owner should pick one.
4. **Type consistency.** `SecretSpec`, `EnvValues`, `StoredParameter`, `ParameterGateway.put(name, value, kms_key_arn) -> int` and `SecretChange` carry the same names and fields everywhere they appear.
5. **Proportion.** Ten tasks, about nine new modules and tests; Task 8 is cuttable and Task 1 to 7 stand without it.
6. **Unverified at plan time.** That `ParameterManager.update` on a missing parameter fails the way the Stubber tests assume (Task 4 checks by stubbing `put_parameter` directly); that Parameter reads by `Name="path:n"` return that version (Task 8 stubs `get_parameters`); the Lambda runtime's resolution of `ssm:<path>:<n>` values, which is the cookiecutter project's concern, not lambwright's.
