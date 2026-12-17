# lambwright

Lambwright releases, promotes and demotes AWS Lambda container Functions, and owns their configuration and Secrets. Terraform makes each Function exist; lambwright owns what it is and does.

## Language

**Function**:
A Lambda function that runs an **Image**; its handler is chosen by the image command. Found by its name `<project>-<function>-<environment>`, which AWS Lambda limits to 64 characters of letters, digits, hyphens and underscores. The project name is further capped at 20 lowercase characters (it is hard to change later).
_Avoid_: Lambda (as a noun for one function), service

**Image**:
One immutable container image in ECR, tagged with the project version from `pyproject.toml`. It holds every Function of the project.
_Avoid_: Build, artifact

**Shell**:
The placeholder Function and its `live` **Alias** that Terraform creates so that they exist for **Triggers** to target. Terraform ignores everything about it afterwards.
_Avoid_: Stub, skeleton

**Version**:
An immutable Lambda snapshot of a Function: one Image (the tag as Lambda resolved it when the Version was published) plus its complete configuration (command, memory, timeout, ephemeral storage, environment, VPC binding).
_Avoid_: Revision, build, deployment

**Alias**:
A named, movable pointer to one **Version**, or to two with a traffic split. Lambwright moves only `live`.
_Avoid_: Endpoint, stage

**Live**:
The Alias that **Triggers** and callers use. Nothing targets `$LATEST` or a bare Version.

**Live move**:
The last time **Live** was left pointing at exactly one **Version**, and the caller who did it. A partial **Step** is not a Live move. A **Release** that stops before the Alias moves does not make one. The next Live move replaces the record (ADR 0011).
_Avoid_: Deploy, last release

**VPC binding**:
The subnets and security groups a **Function** runs in, declared by a Function's optional `vpc:` block and part of each **Version**. A Function with no `vpc:` block has no VPC binding and runs outside a VPC, so deleting the block unbinds the Function on the next **Release**. The file is the whole truth: a binding made by hand in AWS is removed by the next Release unless the file declares it. A Function is bound in every **Environment** or in none, so test and prod stay alike; an Environment may override the subnet and security group IDs but not whether the Function is bound. Values are normally typed placeholders (`${terraform.subnets}`), which differ per Environment because each has its own **Statefile**; hardcoded IDs that differ per Environment are overridden by the user.
_Avoid_: Network config, VPC config (that is the AWS API's name for it)

**Environment**:
A deployment target such as `test` or `prod`; also the Terraform workspace and part of the Function name. Environments may be separate AWS accounts or share one.
_Avoid_: Stage, tier, workspace (except the Terraform one)

**Release**:
Creating a **Version** of a Function from an **Image** tag and its complete configuration, waiting for it to be ready, then optionally moving **Live** to it. A Release may stop before the Alias moves.
_Avoid_: Deploy, ship, publish

**Promote**:
Moving **Live** to an existing **Version**, earlier or later, instantly or by **Steps**. It creates no Version.
_Avoid_: Rollback, revert, undo

**Demote**:
A **Promote** aimed only at an earlier **Version**; a later Version is refused. While **Live** is split it returns to the Version **Live** already points at, named or not, and a gradual **Promote** does that automatically when an **Alias alarm** fires or something fails after the first **Step**; otherwise, with no Version named, it aims at the one just before **Live**.
_Avoid_: Rollback, revert, undo

**Step**:
One traffic split in a gradual **Promote** (for example 90/10). Lambda allows two Versions per Alias, so a gradual Promote is a sequence of Steps; after each partial Step a gradual Promote reads the **Alias alarms** and Demotes if one fires. The move to 100% is not followed by a check.
_Avoid_: Stage, phase, canary (as a noun)

**Alias alarm**:
A CloudWatch metric alarm on the `AWS/Lambda` metric `Errors`, `Throttles` or `Duration` with exactly the dimensions `FunctionName=<function>` and `Resource=<function>:live`. Terraform creates and owns it; lambwright only reads it, to decide whether a gradual **Promote** may start and continue. It covers the whole `live` Alias, not one **Version**. Lambwright finds it by what it watches, never by name (ADR 0010).
_Avoid_: Canary alarm, health check

**Secret**:
A sensitive SecureString in Parameter Store, never in Terraform code or state or in a Function's configuration. It is encrypted with a KMS key named in the config (`default_kms_key_arn`, or a more specific override) and lives at one **Scope**. Each Secret is injected into the Function's environment under the last part of its path, so it is named once. The Env files hold the value, and `lambwright secrets` is the only command that writes it. A Release stores `ssm:<path>:<n>` (the parameter's current version) on the new Version, so every Version keeps the exact Secret values it was released with. Rotating a Secret needs a Release.
_Avoid_: Credential, password, config value

**Scope**:
Where a **Secret** is declared: the project (`/<project>/<environment>/<KEY>`, shared by every Function) or one Function (`/<project>/<environment>/<function>/<KEY>`). Two Functions can hold different values under the same key. A Function's own Secret wins over a project Secret with the same key.
_Avoid_: Namespace, level

**Env file**:
A local, git-ignored file of `KEY=value` lines that supplies values referenced as `${env.X}` and the values `lambwright secrets` writes. The config names the files explicitly per Environment and per Function; they are merged in list order, and a later file overrides an earlier one, so a shared file can come first and a project file last. Each line is UTF-8 `KEY=value` with no quoting: quotes become part of the value. A command reads the files only when it needs their values: for `${env.X}` in the Image or a Function's settings, or for Secret values in `secrets create`, `update` and `diff`.

**Statefile**:
The Terraform state, read-only, that records the values Terraform produced for a workspace. Lambwright reads it and never writes or applies it.

**Lookup**:
A named value taken from a **Statefile** output, such as the ECR repository URL, declared under `terraform.lookups` and referred to elsewhere in the config as `${terraform.NAME}`. Only declared lookups resolve; a sensitive output is shown as `***`. A project has one statefile, named explicitly (ADR 0006).
_Avoid_: Output (when meaning the config name)

**Typed placeholder**:
A `${...}` in a Function setting that can stand in for a typed value, not only for text. A `${terraform.X}` that is the whole value of a setting may be a list, a map or null where the field's type accepts it (`security_groups: ${terraform.security_groups}`); every other placeholder (`${env.X}`, `${lambwright.X}`, a scalar output, a placeholder inside longer text) gives text that is converted to the field's type. A literal is validated when the file loads; a placeholder is validated after it is filled, through the same models, and an error names the field and the placeholder, never the value. A null output means "not set" (ADR 0008).
_Avoid_: Template, variable

**Trigger**:
A source (schedule, queue, URL) that invokes a Function through **Live**. Declared in Terraform, never by lambwright.

**Plan**:
A read-only preview of a Release: the command, memory, timeout, ephemeral storage and environment changes against the live configuration (environment values are shown as `***`), plus Preflight. An unpinned `ssm:<path>` counts as equal to a live `ssm:<path>:<n>`, since the Release pins it; the Plan does not read the current version, so a Secret rotated since the last Release is not shown as a change. It cannot compare the live Image yet, so it says so. It writes nothing.

**Preflight**:
The checks a Plan and a Release run first: the Shell exists, the Image tag exists in ECR, no update is in progress. Pinning Secrets is not a Preflight check: it is a separate Release step that pins each `ssm:<path>` to its current version before any mutating Lambda call, and a missing parameter refuses the Release (exit 1). A gradual **Promote** adds the alarm checks, which run before any traffic moves: there is at least one **Alias alarm**, none is already in `ALARM`, `--interval` is at least each alarm's `Period` times `EvaluationPeriods`, and CloudWatch can be read (exit 2).

## Relationships

- An **Image** backs many **Functions**; each Function has many **Versions**; **Live** points at one or two Versions.
- A **Release** creates exactly one new **Version** per Function and may **Promote** to it.
- A **Live move** names the one **Version** **Live** points at and the caller who pointed it there. The next Live move replaces it.
- A **Demote** is a **Promote** aimed at an earlier **Version**, or at the Version **Live** already points at when **Live** is split. A later Version is a Promote.
- Terraform owns the **Shell** and **Triggers**; lambwright owns everything else about a Function.
