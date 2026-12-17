<h1 align="center">
    <picture>
        <source media="(prefers-color-scheme: light)" srcset=".github/lambwright.png">
        <source media="(prefers-color-scheme: dark)" srcset=".github/lambwright-inverse.png">
        <img width="520" src=".github/lambwright.png" alt="lambwright">
    </picture>
</h1>
<p align="center">
    <a href="https://github.com/cmalek/lambwright/actions/workflows/tests.yml">
        <img src="https://github.com/cmalek/lambwright/actions/workflows/tests.yml/badge.svg" alt="CI">
    </a>
    <!-- ponytail: static badge until the first PyPI release, then use img.shields.io/pypi/v/lambwright -->
    <a href="https://pypi.org/project/lambwright/">
        <img src="https://img.shields.io/badge/pypi-unreleased-lightgrey" alt="PyPI">
    </a>
</p>

__Release AWS Lambda container Functions from a file you can read before `live` moves.__

Lambwright helps you manage your __container-based__ workloads in AWS Lambda with
ease and confidence (`.zip` and layer based deployments are not supported).

Releasing an new version of an AWS Lambda Function should not mean clicking
through the console, publishing from `$LATEST`, or keeping memory and
environment variables in the same Terraform that created the function.
`lambwright` gives every Function a short, reviewable file and two commands:
__`plan`__ to see what will change, and __`release`__ to publish a Version and
move the `live` Alias onto it.

If that Version misbehaves, __`demote`__ points `live` at an earlier one. To
watch the change first, __`promote --steps`__ shifts traffic in slices and moves
it back when an Alias alarm fires.

__Documentation__: <https://lambwright.readthedocs.io>

## Why lambwright

- __Your IaC and releases stop fighting.__ Have your IaC (`terraform`,
  CloudFormation, CDK) create each Function's Shell (the Function and its `live`
  Alias) and the role, log groups, alarms, ECR and Triggers. Lambwright owns the
  image, the handler, memory, timeout, ephemeral storage, the environment and
  Secrets. Just be sure you have your IaC ignore the things lambwright controls
  after creating the Function shell.
- __No surprises.__ `plan` shows memory, timeout, ephemeral storage, the command
  and every environment variable added, changed or removed, then runs preflight
  checks. Values are shown as `***`. It writes nothing.
- __Your project's repo is the source of truth.__ One `lambwright.yml` lives
  next to the code, with a JSON Schema for editor completion and a `validate`
  command for CI. The next Release publishes that file, so a console edit to a
  setting it manages is overwritten.
- __Secrets stay secret.__ Each Secret is a SecureString in Parameter Store. A
  Release stores `ssm:<path>:<version>` on the new Version, never the value.
  `lambwright secrets` writes the parameters from your env files, and plan text
  and every `secrets` command keep values hidden.

## Core Features

### Direct integration with Terraform state files

- Create your infrastruction via `terraform`, output the values that lambwright
  needs, and use them directly in your `lambwright.yml` file via the
  `${terraform.X}` lookups.  No more trying to manually ensure you keep your AWS
  ARNs, ids, etc. up to date for your AWS Lambda deploys.

### Plan before you ship

- Changes per Function for memory, timeout, ephemeral storage and command
- Environment variables reported by key as added, removed or changed, with
  values shown as `***`
- Preflight checks: the Shell exists, the image tag exists in ECR, and no
  update is already in progress
- Writes nothing, and exits 2 if a check fails
- The live image cannot be compared yet. `plan` says so, and prints the image
  the Release would send

### Release a Version

- Publishes a Version from the image tag, waits until it is active, then moves
  `live` onto it
- The image tag is the project version in `pyproject.toml`
- `--no-promote` publishes a Version and leaves `live` alone
- `--expect-live N` refuses to promote if `live` is not that Version
- `--function` (repeatable) limits the run. Otherwise every Function, in file
  order, and the run stops at the first failure
- Bounded waits, and exit codes a pipeline can branch on: 0 success, 1
  failure, 2 a bad config or a failed check, 3 timeout, 4 conflict

### Move `live`, or move it back

- `promote --version N` moves `live` at once. `demote` returns it to the
  previous Version, or to one you name with `--version`
- `--steps 10,50,100` shifts traffic in slices. `--interval` is the wait after
  each partial step (default 300 seconds). `--steps 100` is an instant move
- Before any traffic moves, and after each partial step, lambwright reads the
  Alias alarms Terraform created. If one fires, it demotes to the Version
  `live` had when the promote began
- `status` prints the live Version, any traffic split, the image and the
  published Versions. `--output json` prints a JSON list
- `demote` still has to read `lambwright.yml`. If the file uses
  `${terraform.*}`, an expired state-bucket session stops the rollback until
  that session works again

### Secrets in Parameter Store

- `secrets create` writes parameters that do not exist yet, and refuses if an
  existing value differs. `secrets update` writes values that changed, and
  refuses if a parameter is missing
- `secrets show` lists scope, path and stored version. `secrets diff` says
  which are new, changed or the same. Neither prints a value
- `secrets sync --function NAME --output PATH` rebuilds a `NAME=value` file
  (mode 0600) from the parameters the live Version was released with. An
  existing file is kept as `<output>.bak`
- `--function` selects Functions. Project Secrets those Functions use are
  included, so `delete --function` removes the shared parameters too
- Rotating a Secret takes another Release, because each Version keeps the
  parameter versions it was published with

### Configuration that fits your stack

- `${terraform.X}` reads a named output from one Terraform statefile.
  Lambwright never writes or applies that state
- `${env.X}` comes from the env files named on the Environment and on the
  Function. Later files override earlier ones. This keeps the values of
  your secrets out of your git repository.
- `${lambwright.project}`, `${lambwright.environment}`, `${lambwright.function}`
  and `${lambwright.version}` fill in names and the image tag
- Several Functions and Environments in one file. Per-environment overrides
  cover the settings that differ, such as memory and timeout
- An optional `vpc:` block is part of the Version. Omit it and the Function
  runs outside a VPC; the next Release removes a binding the file does not
  declare
- `lambwright schema` prints the JSON Schema for the file for integration
  with other codebases.

## Quick Start

### Requirements

- Python 3.11 or later
- An AWS profile with access to the account that holds the AWS Lambda Functions
- AWS Infrastructure already already created, so each Function and its `live` Alias exist

### Installation

```bash
# With uv
uv tool install lambwright

# With pipx
pipx install lambwright

# With pip
pip install lambwright
```

### Usage

Describe the project in `lambwright.yml`:

```yaml

project: myapp
# The image that contains all your lambda function code.  We use
# the `handler` override in the `functions:` section to select the
# particular handler per function.
image: ${terraform.ecr_repo_url}:${lambwright.version}

terraform:
  statefile: s3://example-terraform-state/env:/${lambwright.environment}/myapp/app
  profile: example-prod
  region: us-west-2
  lookups:
    # lookups allows you to select only a subset of the statefile outputs and
    # name them explicitly here, so a reader of this file can see which outputs
    # areused and not used by these functions.
    ecr_repo_url: ecr_repository_url
    kms_key_arn: kms_key_arn

environments:
  # List your function environments (test, qa, prod) here.  Note that
  # you may have the environments in the same AWS account, or in
  # different ones, based on `profile` and `region`
  test:
    profile: example-test
    region: us-west-2
    # The environment variables for this environment only
    env_files: [.env.test]

secrets:
  # This KMS key will be used to encrypt all secrets.  These secrets are
  # declared at the project level, and will be shared by all functions.
  default_kms_key_arn: ${terraform.kms_key_arn}
  DB_PASSWORD: ${env.DB_PASSWORD}

functions:
  hello:
    description: Say hello
    memory: 256
    timeout: 30
    handler: myapp.functions.hello.handler
    secrets:
      # This is a function specific secret.  It will be unioned with the
      # project level secrets
      API_KEY: ${env.API_KEY}
    environment:
      FUNCTION: ${lambwright.function}
```

Then check it, look before you leap, and release:

```bash
lambwright validate test
lambwright plan test
lambwright release test
```

## Commands

- __`validate`__ Check `lambwright.yml` for an Environment. `--shells` also
  checks each Shell and `live` Alias in AWS, and warns about live Functions
  the file does not list
- __`schema`__ Print the JSON Schema for the file
- __`plan`__ Show what a release would change, and run preflight. Writes nothing
- __`release`__ Publish a Version of each Function and move `live` onto it
- __`promote`__ Move `live` to a Version, at once or in `--steps`
- __`demote`__ Move `live` back to the previous Version, or to `--version`
- __`show`__ Show live AWS details about each function in `lambwright` manages,
  with all their Versions
- __`status`__ Show succintly where `live` points, the traffic split and the published
  Versions
- __`secrets`__ Create, update, show, compare, delete and sync the Parameter
  Store secrets the file declares
- __`settings`__ Display current configuration settings
- __`version`__ Display version info for the packages `lambwright` uses (for
  bug reports)

## Common Use Cases

- __Release from CI__ Run `plan` on every pull request and `release` on merge
- __Stage, then promote__ Use `release --no-promote` to publish a Version,
  check it, then `promote` to move `live`
- __Guard against races__ Use `--expect-live` so two pipelines cannot step on
  each other
- __Shift traffic__ Use `--steps 10,50,100` and let an Alias alarm demote the
  release if it fires
- __Undo a bad release__ Run `demote`. It reads the config, including Terraform
  state when the file uses `${terraform.*}`
- __Onboard a teammate__ Run `secrets sync` to rebuild an env file from the
  parameters the live Version was released with
- __Keep Terraform in charge of infrastructure__ Let it own the Shell, roles,
  alarms and Triggers while lambwright owns what ships
