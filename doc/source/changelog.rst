CHANGELOG
=========

0.2.0 (YYYY-MM-DD)
------------------

Enhancements
^^^^^^^^^^^^

- Document that the ECR repository should use immutable image tags, because a Release
  names an Image by its tag. Lambwright does not check tag mutability.
- Add a ``terraform:`` block to ``lambwright.yml`` that names one statefile
  (``s3://bucket/key``) and declares which outputs the file may use under ``lookups:``.
  Use them as ``${terraform.NAME}``. The state is read only when a placeholder uses it,
  and sensitive outputs are shown as ``***``.
- Add the replacements ``${lambwright.project}``, ``${lambwright.environment}``,
  ``${lambwright.function}`` (inside a Function only) and ``${lambwright.version}``, with
  the bare ``${environment}`` and ``${version}`` as aliases.
- Add ``lambwright validate ENVIRONMENT`` with ``--config``,
  ``--terraform`` and ``--shells``. It exits 0, or 2 if there are errors.
- Add ``lambwright schema``, which prints the JSON Schema for ``lambwright.yml``.
- Add ``lambwright plan ENVIRONMENT``, a read-only preview of a Release. Environment
  changes are listed by key with values shown as ``***``. The live image cannot be
  compared yet, and plan says so.
- Add ``lambwright status ENVIRONMENT``, which shows each Function's live Version, Alias
  routing and published Versions; ``--output json`` prints JSON.
- ``release`` now runs Preflight before each Function's first write: the Shell exists, the image tag exists
  in ECR and no update is in progress. A Preflight failure exits 2, like ``plan``; other
  Release failures still exit 1. For a project with several Functions, Preflight
  runs for each Function inside the release loop.
- ``promote``, ``demote`` and ``status`` read the Terraform state (credentials from
  ``terraform.profile``) and load the Env files the configuration lists, when the file
  uses ``${terraform.*}`` or ``${env.*}``, because they resolve the whole configuration
  to compute Function names. An expired state-bucket session, or a machine without the
  git-ignored Env file, therefore makes ``demote`` fail (exit 2) during an incident
  rollback.
- Add ``env_files:`` (a string or a list) on an Environment and on a Function. The
  Environment's files come first and the Function's follow, so the Function wins. Paths
  resolve against the directory of ``lambwright.yml``. Env files now come from the
  configuration; the commands take no ``--env-file`` option. Every command that loads the
  file reads them, so they must exist where the command runs.
- Add ``secrets:`` at project level and per Function, with ``default_kms_key_arn`` and a
  per-Secret ``kms_key_arn``. Each value must be one ``${env.NAME}`` reference. Secrets
  are SecureStrings at ``/<project>/<environment>/<KEY>`` or
  ``/<project>/<environment>/<function>/<KEY>``, and each is injected into the Function's
  environment as ``NAME: ssm:<path>``.
- ``release`` pins every ``ssm:<path>`` value to ``ssm:<path>:<n>`` before any mutating
  Lambda call; a missing parameter refuses the Release.
- Add ``lambwright secrets create|update|show|diff|delete ENVIRONMENT`` with ``--config``
  and ``--function``, and ``lambwright secrets sync ENVIRONMENT --function NAME --output
  PATH``, which writes the live Version's pinned Secrets to a 0600 file.
- Mask the values of the ``${env.X}`` keys the configuration references as ``***`` in all
  output, including errors and ``--verbose`` tracebacks.
- A project Secret takes its value from the Environment's ``env_files`` only, and an
  Environment-level ``env_files`` path that uses ``${lambwright.function}`` fails for
  project Secrets and for ``${env.X}`` in ``image``.

Upgrade notes
^^^^^^^^^^^^^

- Rename a Function's ``environments:`` to ``per_environment_overrides:``.
- ``image`` must be ``<12-digit account>.dkr.ecr.<region>.amazonaws.com[.cn]/<repository>:<tag>``.
  ``plan`` and ``release`` reject digests, untagged references and non-ECR images in the
  Preflight tag check (ADR 0007); loading the file rejects a missing or ``latest`` tag.
- The ECR tag check needs the IAM permission ``ecr:BatchGetImage`` and looks in the
  session's own registry, so an image in another account's registry may be reported
  missing.

0.1.0 (YYYY-MM-DD)
------------------

Enhancements
^^^^^^^^^^^^

- Initial release.
