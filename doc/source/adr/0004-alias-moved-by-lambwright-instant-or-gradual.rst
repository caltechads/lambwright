ADR 0004: Lambwright moves the live Alias, instantly or by Steps
================================================================

Terraform creates the ``live`` Alias and ignores its target. Lambwright Promotes and
Demotes, supporting instant cutover and gradual weighted shifting (two Versions per Alias,
so a sequence of Steps) with alias-scoped alarm checks between Steps and a Demote on alarm.

**Considered:** a Terraform variable drives the target (no gradual shifting, slow
rollback); CodeDeploy (alarm-driven shifts, more infrastructure); AWS SAM (CloudFormation
owns the Function).

**Note (ADR 0010):** :doc:`0010-gradual-promote-reads-alias-alarms-and-demotes` defines the
alarm check and the Demote. The choice between an instant and a gradual Promote is unchanged.

**Note (ADR 0012):** :doc:`0012-alias-writes-send-the-revision-id-they-read` makes every
alias write conditional on the ``RevisionId`` that command is still acting on.

**Consequence:** the Alias target drifts from Terraform by design; lambwright is the source
of truth for what is live. It runs in CodeBuild (cookiecutter ADR 0003), so every command is
non-interactive with distinct exit codes.
