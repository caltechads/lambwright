# Typed Placeholders and Online Validate Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Function setting can be written as a `${...}` placeholder whose value is a list, map or number and is validated against the field's real type; `validate` always reads the Terraform state and says plainly when it cannot.

**Architecture:** One pydantic hierarchy under `lambwright/models/`, split from `config.py`. A field is `Templated[T]` (a `T`, or a string holding `${...}`). `FunctionSettingsResolver` fills placeholders in a Function's settings and in its override, merges them, validates the result through the same models with `context={"resolved": True}`, and builds the strict `FunctionSpec`; a `ResolveErrorReport` rewrites errors one line per field, naming the placeholder and never a value. Lookups can return a raw typed output. The state gateway raises a typed error that `TerraformLookups` turns into one diagnostic message. `validate` is made online (Tasks 4-6) before the typed fields land (Task 7), so the branch stays green at every commit.

**Tech Stack:** Python 3.11+, pydantic v2 (`Templated` is a `TypeVar` generic alias, not PEP 695), click, botocore, pytest, Sphinx with `autodoc_pydantic` (new docs dependency, Task 11).

**Spec:** `doc/source/adr/0008-typed-placeholders-and-online-validation.rst` (decisions); `doc/source/adr/0006-declared-terraform-lookups-and-lambwright-replacements.rst` (amended); `docs/spec/v1.md` (Replacements, "Open requirement").

## Global Constraints

- Tools: `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`, `.venv/bin/mypy`. After edits: ruff and mypy on touched files, then `make napoleon-gate` (judge by symbol; the baseline holds absolute paths). Existing E501 in `cli/cli.py:137`, `services/gateway.py:1`, `settings.py:132` are not yours. The suite and mypy must be green at every commit.
- Layout (CLAUDE.md): **every pydantic model lives in `lambwright/models/`**, in files named for what they model; logic in cohesive `lambwright/services/` classes (methods <= 60 lines); CLI display only in `lambwright/cli/`; only `services/gateway.py` touches boto/botocraft. Docstring contract and Napoleon `#:` comments apply.
- No resolved value (literal, Env or Terraform) in any error, log, `validate`/`plan`/`status` output or schema. Errors name field paths, placeholders and output names. A sensitive Terraform value (scalar, or a string or number of 4+ characters in a list or map) is `***` everywhere.
- Only a whole-value `${terraform.X}` yields a list, map or null; every other placeholder yields text. Scalars inside a list or map become text. A null inside a list or map is an error naming the output and the key. Substitution is one pass: a substituted value is never expanded again; there is no escape syntax.
- Placeholders are never replaced in mapping keys. `project`, `environments.*`, `env_files` and the structure of `secrets:` are literal (`env_files` and `statefile` take `${lambwright.*}` only); a `${terraform.*}` there, or `${env.*}` in `statefile`/`env_files`, is refused at load with a message that says why. `image` takes `${env.*}` (Environment files only), scalar `${terraform.*}` and `${lambwright.*}` except `function`.
- No version string or release date changes; changelog heading stays `0.2.0 (YYYY-MM-DD)`. The one new dependency is `autodoc_pydantic` (`uv add --group=docs`), Task 11 only.
- Already done before this plan (uncommitted with the docs): the top-level `package` setting is removed and each Function's `handler` is required (`Config` rejects `package`; `resolve` uses the Function's `handler` as the command). Test fixtures use `tests/fakes.py::configured(raw)` to add a default handler. Do not reintroduce a derived handler.
- Branch: `git switch -c feature/typed-placeholders` from `master`. First commit the uncommitted docs (`doc/source/overview/project_file.rst`, `configuration.rst`, `index.rst`, `secrets.rst`, `docs/spec/v1.md`, ADR 0008, this plan); leave `doc/quality/` untracked.

## Review Focus

- Sensitive list or map: leaves never appear in an error, a `plan`/`validate` line or a `--json` output, in text, `repr` or JSON-escaped form; short numbers are not masked. Tasks 4 and 9.
- An Env value containing `${x}`: kept as written in a text field; in a typed field it fails as the wrong type, naming the placeholder. Task 9.
- Null: Terraform null for `memory` gives 256; in an override it means no override; null in a Secret's `kms_key_arn` is an error; null leaf in a Terraform map is an error; literal `memory: ~` fails but `description: ~` and an override's `memory: ~` are accepted; literal `KEY: ~` in an override's `environment` removes the variable. Tasks 7-9.
- Whole-value detection: `"${terraform.a}"` yes; `" ${terraform.a}"`, `"${terraform.a}\n"`, `"x${terraform.a}"` no; a list-, map- or null-valued element inside a list is an error. Tasks 2 and 8.
- Overrides: maps merge, a Secret never overwrites a variable (including one from a Terraform map), a failing placeholder in an override is reported under `per_environment_overrides.<env>`. Tasks 9 and 10.
- State read: missing profile, no or expired credentials, expired SSO, missing bucket, key missing or denied (one message), not a state file, output not in state; each is the only line `validate` prints, and the state is read once. Tasks 5 and 6.

---

### Task 1: Split `models/config.py` by what it models

**Files:**
- Create: `lambwright/models/environments.py`, `secrets.py`, `functions.py`, `terraform.py`, `validators.py` (`_string_to_list`)
- Modify: `lambwright/models/config.py` (keeps `Config`, re-exports every name it exported), `pyproject.toml` (ruff), `doc/source/api/models.rst`
- Test: `tests/test_model_layout.py`

**Interfaces:**
- Produces: `EnvironmentSpec` in `environments`; `SecretEntry`, `SecretsBlock`, `SecretSpec`, `_no_secrets` in `secrets`; `FunctionOverride`, `FunctionConfig`, `FunctionSpec` in `functions`; `TerraformConfig` in `terraform`. Every old `from lambwright.models.config import X` keeps working.

- [ ] **Step 1: Write `test_old_names_are_the_same_objects`** (each class in its new module `is` the one in `models.config`) and `test_no_basemodel_outside_models` (grep `lambwright/**/*.py` outside `models/`; dataclasses are out of scope). Run: the first fails with ImportError.
- [ ] **Step 2: Move the classes, no behaviour change.** Add `[tool.ruff.lint.flake8-type-checking] runtime-evaluated-base-classes = ["pydantic.BaseModel"]` so ruff does not move model imports under `TYPE_CHECKING`. Add the new modules to `doc/source/api/models.rst`.
- [ ] **Step 3: Run `.venv/bin/pytest -q`, `.venv/bin/mypy lambwright`, ruff on `lambwright/models`:** same results as before plus the new tests.
- [ ] **Step 4: Commit** `REFACTOR: split models/config.py by what each model describes`.

### Task 2: `Templated[T]` and the placeholder helpers

**Files:**
- Create: `lambwright/models/placeholders.py`
- Test: `tests/test_placeholders.py`

**Interfaces:**
- Produces: `PLACEHOLDER: re.Pattern[str]` (`\$\{([A-Za-z_][A-Za-z0-9_.]*)\}`, the pattern in `config_loader`; `lookups.py` keeps its own, different URL pattern); `PlaceholderText` (a `str` containing a `PLACEHOLDER` match; rejected when `info.context` has `resolved=True`); `Templated = Union[T, PlaceholderText]`, used as `Templated[int]`; `whole_terraform_ref(text: str) -> str | None` (the `NAME` when `text` is exactly `${terraform.NAME}`).

- [ ] **Step 1: Write tests** with a throwaway model `memory: Templated[Annotated[int, Field(ge=128, le=10240)]] = 256`: accepts `256`, `"512"`, `"256.0"`, `"1_024"`, `"${env.M}"`; rejects `99999`, `"abc"`; with `context={"resolved": True}` rejects `"${env.M}"` and accepts `"512"`; `Templated[str]` accepts `"a ${x} b"` even resolved. `whole_terraform_ref` returns `"sgs"` for `"${terraform.sgs}"`, `None` for `" ${terraform.sgs}"`, `"${terraform.sgs}\n"`, `"a${terraform.sgs}"`, `"${env.X}"`. `model_json_schema()` has `minimum`/`maximum` inside the integer branch of `anyOf`.
- [ ] **Step 2: Run; expect ImportError.**
- [ ] **Step 3: Implement.** Bounds go inside the branch, never on the union.
- [ ] **Step 4: Run; expect pass.** mypy and ruff on the file.
- [ ] **Step 5: Commit** `FEAT: Templated[T] field type and whole-value placeholder helper`.

### Task 3: Refuse placeholders where a literal is needed

**Files:**
- Modify: `lambwright/models/config.py` (`Config` validator), `lambwright/models/environments.py`, `lambwright/models/terraform.py`
- Test: `tests/test_config_models.py` (extend)

**Interfaces:**
- Consumes: `PLACEHOLDER` (Task 2).
- Produces: loading fails with `ConfigurationError`/`ValueError` naming the field and the reason ("this value is needed before the Terraform state can be read") for: `${terraform.*}` in `project`, `environments.*.profile|region|env_files`, `env_files` (any scope), `terraform.statefile|profile|region`, a `secrets:` name; `${env.*}` or `${terraform.*}` in `env_files` or `statefile`; any `${...}` in a mapping key. Existing allowed uses are unchanged (`${lambwright.environment}` in `statefile`/`env_files`; `${terraform.X}` in a Secret's `kms_key_arn`).

- [ ] **Step 1: Write tests** for each refusal above, the message naming the field path and containing no value after the placeholder, and for each unchanged allowed use.
- [ ] **Step 2: Run; expect the refusals to fail.**
- [ ] **Step 3: Implement** as field/model validators using `PLACEHOLDER` (one `model_validator(mode="after")` on `Config` for the cross-section checks).
- [ ] **Step 4: Run the whole suite; expect pass.**
- [ ] **Step 5: Commit** `FEAT: refuse placeholders where a literal is needed before the state is read`.

### Task 4: Typed lookups and masking of list and map leaves

**Files:**
- Modify: `lambwright/services/lookups.py` (`LookupReader`, `LookupValues`, `TerraformLookups.load`), `lambwright/services/validate_service.py` (`RecordingLookups`, `_SkippedLookups`), `lambwright/services/config_loader.py` (`_LazyState`)
- Test: `tests/test_lookups.py`, `tests/test_redaction_sentinel.py` (extend)

**Interfaces:**
- Produces: `LookupReader.get_typed(name: str) -> object` (the decoded JSON value; same errors as `get`); `LookupValues.available: frozenset[str] = frozenset()` (names, never values, of every output in the state; `load` keeps the declared outputs' values only but records all names); an output missing from the state lists `available` names closest first (`difflib.get_close_matches`, at most 5) in the error; `LookupValues.redact` masks every string, and every number whose text is 4+ characters, inside a sensitive list or map, in text, `repr` and JSON-escaped forms (keys and booleans are not masked); `_LazyState.get_typed` and `_SkippedLookups.get_typed` (returns the `<terraform.X>` stand-in text) mirror `get`. `RecordingLookups` is a `Lookups`, not a `LookupReader`: it only wraps `load`.

- [ ] **Step 1: Write tests.** `get_typed` returns a list and `None`; the not-in-state error lists names closest first and no value; sensitive `{"DB": "p@ss", "PORT": 5432, "N": 7}` masks `p@ss` and `5432` in text, `repr` and JSON forms, keeps key `DB` and the digit `7`; sensitive `[5432]`; `test_plan_service.py`'s existing `LookupValues(...)` call still builds without `available`.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement** with a small recursive leaf collector reusing the escaped-forms set.
- [ ] **Step 4: Run `tests/test_lookups.py tests/test_redaction_sentinel.py tests/test_validate_service.py tests/test_plan_service.py -q`; mypy.**
- [ ] **Step 5: Commit** `FEAT: typed Lookup values; mask leaves of sensitive lists and maps`.

### Task 5: A clear message when the state cannot be read

**Files:**
- Modify: `lambwright/exc.py` (`StateAccessError`, `StateReadError(ConfigurationError)`), `lambwright/services/gateway.py` (`BotocraftStateGateway.read`), `lambwright/services/lookups.py` (`TerraformLookups`, `LookupValues`)
- Test: `tests/test_state_gateway.py`, `tests/test_lookups.py` (extend)

**Interfaces:**
- Produces: `StateAccessError(kind: Literal["no_profile", "no_credentials", "expired", "sso_expired", "no_bucket", "no_key_or_denied", "other"], detail: str)` in `exc.py` (raised by the gateway, `Session` creation moved inside the guard); `StateReadError` whose message has the lines `cannot read the Terraform state (needed for ${terraform.NAME})`, `statefile:` (template, expanded URL and the `${lambwright.environment}` value), `credentials:` (profile and region, whether they come from `terraform.profile`/`terraform.region` or the default chain, and that this is not the Environment's profile), `reason:`, `check:` (one concrete step, e.g. `aws sso login --profile <p>`). `TerraformLookups.load` raises it for a `StateAccessError` and for "not a state file"; `LookupValues` carries the same pre-rendered header (`where: str`, default `""`) so an output missing from the state raises `StateReadError` in the same shape. `other` keeps the AWS error text. Never prints a credential or any of the object.

- [ ] **Step 1: Write tests** (no `Stubber`: it cannot raise credential errors). Monkeypatch `S3Object.contents` and `boto3.Session`, and point `AWS_CONFIG_FILE` at a tmp file for `ProfileNotFound`. Each kind gives a message with the statefile, profile and its source, reason and check; `no_key_or_denied` names both causes; `ExpiredToken` and `UnauthorizedSSOTokenError` map to their kinds; an exception whose text contains a fake `AKIA...` key never reaches the message; invalid JSON gives `not a Terraform state file with outputs`; the object body is never printed.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement** the code-to-kind table in the gateway and the formatting in `TerraformLookups`.
- [ ] **Step 4: Run `tests/test_state_gateway.py tests/test_lookups.py -q`; mypy.**
- [ ] **Step 5: Commit** `FEAT: diagnose an unreadable Terraform state in one message`.

### Task 6: `validate` always reads the state

**Files:**
- Modify: `lambwright/services/config_loader.py` (`uses_terraform`), `lambwright/services/validate_service.py` (delete `_SkippedLookups`; `RecordingLookups.load` caches the reader), `lambwright/cli/validate.py` (remove `--terraform`)
- Test: `tests/test_validate_service.py`, `tests/test_cli_validate.py`, `tests/test_lookups.py`, `tests/test_redaction_sentinel.py`, `tests/test_cli_exit_codes.py` (update)

**Interfaces:**
- Produces: `uses_terraform(config: Config, environment: str) -> bool` (any `${terraform.` in the image, the Function settings with the override for `environment`, or a Secret's KMS keys); `ValidateService.check(config, environment, version, env=None, *, shells=False) -> list[Problem]`. When `uses_terraform` is true and the Environment exists, `check` reads the state first, before the name checks, once; a `StateReadError` (from the read, or later from an output missing from the state) makes `check` return exactly one `Problem("error", <message>)` and nothing else. No `terraform:` block with `${terraform.` placeholders keeps today's "no terraform block declared" error as an ordinary problem. No S3 call when `uses_terraform` is false.
- Tests that change: `tests/test_lookups.py` (imports `_SkippedLookups` at lines 15 and 160), `test_validate_service.py` (`terraform=True` in `test_lookup_checked_with_flag`, `test_no_terraform_placeholder_makes_no_s3_call`, `test_sensitive_value_not_in_problems`; delete `test_lookup_skipped_without_terraform_flag`), `test_cli_validate.py:39,46,48` (the "not checked" case now monkeypatches `BotocraftStateGateway` with `FakeStateGateway`; no test may call real AWS), `test_redaction_sentinel.py:90,92,369` (`--terraform` removed).

- [ ] **Step 1: Write tests.** Unreadable state with an also-invalid name prints only the state problem; a missing output prints only that problem; one S3 read; a placeholder only in another Environment's override makes no call; `validate --terraform` is a click usage error; `schema` runs with no gateway patched and exits 0.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement.** Remove `--terraform` from the CLI help.
- [ ] **Step 4: Run the whole suite and mypy; expect pass.**
- [ ] **Step 5: Commit** `FEAT: validate reads the Terraform state and reports only an unreadable state`.

### Task 7: Function settings accept placeholders

**Files:**
- Modify: `lambwright/models/functions.py`
- Test: `tests/test_config_models.py`, `tests/test_cli_schema.py`, `tests/test_redaction_sentinel.py` (the `"load-config-rejects-placeholder"` case at lines 81 and 309-317)

**Interfaces:**
- Consumes: `Templated`, `PlaceholderText` (Task 2).
- Produces: a shared base `FunctionSettings(BaseModel)` holding `description`, `handler`, `memory`, `timeout`, `ephemeral_storage` as `Templated[...]` (bounds inside the branch; in `FunctionConfig` `handler` is required and non-empty, `Templated[Annotated[str, Field(min_length=1)]]`, already so before this plan); `FunctionConfig(FunctionSettings)` with `environment: Templated[dict[str, str]]`, `FunctionOverride(FunctionSettings)` with every field optional and `environment: Templated[dict[str, str | None]] | None`; `FunctionConfig` no longer inherits `FunctionOverride` (mypy: dict is invariant). `FunctionOverride` has `hide_input_in_errors=True`. A literal `null` is accepted only in `description` and any override field; elsewhere, including a missing or null `handler`, it fails.

- [ ] **Step 1: Write tests.** `memory: "${terraform.mem}"` loads; `memory: 99999` and base `memory: ~` fail at load; `description: ~` and an override `memory: ~` load; an override `environment: {A: ~}` loads; a `FunctionOverride` validated directly with `{"memory": "SECRET-LITERAL"}` does not echo it; `model_json_schema()` shows `memory` as integer-with-bounds or string. Update the sentinel case to the new behaviour: it now loads and fails at resolve with a message containing neither the token nor `SECRET`; keep its never-leaks assertion.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement.** `resolve` still builds `FunctionSpec` from `merged` dicts (`model_dump` gives strings for placeholders), which `FunctionSpec` coerces: no behaviour change until Task 9. mypy: no `cast`s needed because consumers use dicts.
- [ ] **Step 4: Run the whole suite and mypy; expect pass.**
- [ ] **Step 5: Commit** `FEAT: Function settings accept placeholders in typed fields`.

### Task 8: The placeholder resolver

**Files:**
- Create: `lambwright/services/placeholders.py` (receives `_replace` from `config_loader`; `config_loader`, `env_files.py` and `secret_declarations.py` import it from there, which removes the circular import)
- Modify: `lambwright/services/config_loader.py`
- Test: `tests/test_placeholder_resolver.py`

**Interfaces:**
- Consumes: `PLACEHOLDER`, `whole_terraform_ref` (Task 2); `LookupReader.get_typed` (Task 4).
- Produces: `replace_text(text, values, state) -> str` (the old `_replace`); `class PlaceholderResolver(state: LookupReader | None)` with `fill(self, node: Any, path: str, values: Mapping[str, str]) -> Any` and `provenance: dict[str, str]` (field path to the first placeholder that filled it). `values` is per call (it differs per Function and for the image). Rules: a whole-value `${terraform.X}` that is a list, map or `None` stays typed, with scalar leaves converted to text and a `None` leaf raising `ConfigurationError` naming the output and key; any other placeholder gives text; a list or map inside longer text raises naming the output and path; a list-, map- or null-valued element of a list raises `"an element of a list must be a single value; use ${terraform.X} as the whole list"`; keys are never touched; sensitive output text is masked with `state.redact`.

- [ ] **Step 1: Write tests** for each rule above, plus: `"${env.X}"` with `a,b` stays text; substituted `"${y}"` is not expanded again; `${lambwright.environment}` is text; provenance records path and placeholder.
- [ ] **Step 2: Run; expect ImportError.**
- [ ] **Step 3: Implement.** Move `_replace` unchanged; `_walk` is deleted in Task 9 when `resolve` stops using it.
- [ ] **Step 4: Run; expect pass; run the whole suite.**
- [ ] **Step 5: Commit** `FEAT: PlaceholderResolver fills typed and text placeholders with provenance`.

### Task 9: Resolve through the same models, merge, then check clashes

**Files:**
- Create: `lambwright/services/function_settings.py`
- Modify: `lambwright/services/config_loader.py` (`resolve`; delete `_walk`), `lambwright/services/secret_declarations.py` (`for_function`, `_check_clash`)
- Test: `tests/test_config_resolve.py`, `tests/test_secret_declarations.py`, `tests/test_redaction_sentinel.py` (extend)

**Interfaces:**
- Consumes: `PlaceholderResolver` (Task 8), the Task 7 models.
- Produces: `class FunctionSettingsResolver(config: Config, environment: str, resolver: PlaceholderResolver)` with `resolve(self, name: str, values: Mapping[str, str]) -> dict[str, Any]`: fills the Function's settings and its override for `environment` separately (a Terraform null in the base drops that key so the default applies; in the override it means no override), merges (maps key by key; a literal `None` in an override's `environment` removes that key; scalars and lists replace), validates with `FunctionConfig.model_validate(merged, context={"resolved": True})`, and returns `model_dump()` of the validated model (so `FunctionSpec` construction sees plain values). `SecretDeclarations.for_function(name: str, environment: Mapping[str, str]) -> list[SecretSpec]` checks the clash on the resolved, merged map and raises if a Secret would overwrite a variable. `resolve()` order per Function: settings, merge, validate, Secrets, clash, `FunctionSpec`. The Env files stay lazy: the `"${env."` check on the Function's settings (and the Environment-only values for `image`) is kept, with `test_resolve_asks_the_env_source_per_function` still green. `image` is filled with `${env.*}` (Environment files), scalar `${terraform.*}` and `${lambwright.*}` except `function`; a list output or `${lambwright.function}` raises.

- [ ] **Step 1: Write tests.** `memory: ${terraform.mem}` (output `512`) gives 512; Terraform null gives 256; an override `memory: ${terraform.mem}` null leaves the base; `memory: ${env.M}` with `M=abc` raises; `environment: ${terraform.envmap}` merges with an override `{LOG_LEVEL: WARNING}`; an override `{A: ~}` removes `A`; a list in an override replaces; a Terraform map `{"PORT": 5432}` is valid for `environment`; a Terraform map with a null value raises naming the key; an Env value `"Hello ${name}"` is kept in `description` and fails in `memory`; a Secret named like a Terraform map key raises; `set("${terraform.ENV}")` no longer yields a false clash; a null in a Secret's `kms_key_arn` raises; `image` rules above; a sensitive map used as `environment:` is `***` in `plan` output (sentinel case). The existing override test is updated to the merge behaviour.
- [ ] **Step 2: Run; expect failures.**
- [ ] **Step 3: Implement.** `resolve` builds one `PlaceholderResolver` and one `FunctionSettingsResolver`; the single caller of `for_function` is updated.
- [ ] **Step 4: Run the whole suite and mypy; expect pass** (fix expectations that encoded replace-on-override).
- [ ] **Step 5: Commit** `FEAT: resolve Function settings through the models; overrides merge maps`.

### Task 10: One error line per field, naming the placeholder

**Files:**
- Create: `lambwright/services/resolve_errors.py`
- Modify: `lambwright/services/function_settings.py`, `lambwright/services/config_loader.py` (`load_config`), `lambwright/services/validate_service.py` and `lambwright/cli/options.py` (drop their `validation_locations` branches)
- Test: `tests/test_resolve_errors.py`, `tests/test_validate_service.py::test_validation_error_does_not_echo_values`

**Interfaces:**
- Produces: `class ResolveErrorReport(function: str | None, provenance: Mapping[str, str], override: Mapping[str, object] | None, environment: str | None)` with `describe(self, exc: ValidationError) -> str`: one line per field, `functions.<fn>.<field>: <reason>, from ${...}` (the `from` part only when `provenance` has it). A field the override supplied reports `functions.<fn>.per_environment_overrides.<env>.<field>` (decided from the `override` mapping, so literals are covered). Union tags (pydantic puts them right after the field name for every `Templated` field) are dropped from `loc`; the reason comes from the typed branch (`expected an integer`, `expected a list of strings`, `at least 128`, `at most 10240`, `required, but ${terraform.x} is null`). Never prints `input` or any `ctx` that echoes it. `FunctionSettingsResolver.resolve` and `load_config` both raise `ConfigurationError` with this text.

- [ ] **Step 1: Write tests.** `${env.MEMORY}="abc"` gives exactly `functions.hello.memory: expected an integer, got text, from ${env.MEMORY}`; the same in an override reports `functions.hello.per_environment_overrides.prod.memory`; a literal override `memory: 99999` reports the override path and `at most 10240` and not `99999`; two bad fields give two lines; composite `${env.A}${env.B}` names the first placeholder; a throwaway model with a required field and a dropped Terraform null reports `required, but ${terraform.x} is null`; a sensitive list failing `list[str]` never prints its leaves; `load_config` of `memory: 99999` gives one line, not raw pydantic text.
- [ ] **Step 2: Run; expect ImportError.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the whole suite and mypy; expect pass.**
- [ ] **Step 5: Commit** `FEAT: validation errors name the field and the placeholder, never the value`.

### Task 11: Describe every model field and generate the reference

**Files:**
- Modify: every field in `lambwright/models/*.py` (`Field(description=...)`), `pyproject.toml` and `uv.lock` (`uv add --group=docs autodoc_pydantic`), `doc/source/conf.py`, `doc/source/overview/project_file.rst`
- Test: `tests/test_model_docs.py`

**Interfaces:**
- Produces: `test_every_model_field_has_a_description` walking `lambwright/models/*.py` `BaseModel` subclasses and asserting `field.description` for each `model_fields` entry; `autopydantic_model` listings for `Config`, `EnvironmentSpec`, `FunctionConfig`, `FunctionOverride`, `SecretsBlock`, `TerraformConfig` in `project_file.rst`, replacing the hand-written per-key lists (example and prose stay).

- [ ] **Step 1: Write the test; run it; expect it to list the missing fields.**
- [ ] **Step 2: Add descriptions** (one user-facing sentence each; keep `#:` summaries). Run until green; `lambwright schema` now carries them.
- [ ] **Step 3: Add `autodoc_pydantic`; build** with `.venv/bin/python -m sphinx -b html -q doc/source <scratch dir>`; no new warnings from the touched pages.
- [ ] **Step 4: Commit** `DOCS: describe every model field and generate the project-file reference`.

### Task 12: Prose, ADR statuses, changelog, spec

**Files:**
- Modify: `doc/source/overview/project_file.rst`, `usage.rst` (lines 81-88 and the `validate` section), `doc/source/changelog.rst`, `doc/source/adr/0006-...rst`, `0008-...rst`, `docs/spec/v1.md` (line 68 and the commands table at line 100), `CONTEXT.md`

- [ ] **Step 1: Update `project_file.rst`:** replace the Terraform "list, map or null is an error for now" bullet and the "Planned" note with the ADR 0008 rules; fix the example (the `prod` override adds `LOG_LEVEL` only; document the merge and `KEY: ~` removal); say flow lists containing `${` must be quoted.
- [ ] **Step 2: Update `usage.rst` and `spec/v1.md`:** `validate` reads the state; `--terraform` removed; replace the "Open requirement" note with the rule.
- [ ] **Step 3: Changelog (`0.2.0`):** typed placeholders; `validate` reads the state and `--terraform` is removed; override `environment` now merges (behaviour change); load-time refusals.
- [ ] **Step 4: ADR 0006:** status gains "amended by ADR 0008"; correct the bullets "Replacements work anywhere in the file" and the list/map-output rule. ADR 0008 status becomes "accepted; implemented in 0.2.0 (unreleased)". `CONTEXT.md` gets the term for a typed placeholder.
- [ ] **Step 5: Final gate.** `.venv/bin/pytest -q`, `.venv/bin/mypy lambwright`, `.venv/bin/ruff check lambwright tests` (new findings only), `make napoleon-gate`, the Sphinx build; commit `DOCS: document typed placeholders, online validate and the override merge`.
