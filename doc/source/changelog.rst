CHANGELOG
=========

0.2.0 (YYYY-MM-DD)
------------------

Enhancements
^^^^^^^^^^^^

- The Lambda function name of a Function is ``<project>-<function>-<environment>``, for
  example ``myapp-hello-test``.
- Reject a Function whose Lambda function name is longer than 64 characters or has
  characters AWS Lambda does not accept (only letters, digits, hyphens and underscores),
  or whose project, function or environment name is empty; ``validate`` reports every one.
- Reject a ``project`` longer than 20 characters or not lowercase letters and digits in
  hyphen-separated words; the error for an over-long function name shows the arithmetic.
- Remove the top-level ``package`` setting. Each Function now sets a required ``handler``
  (the full dotted path, such as ``myapp.functions.hello.handler``), so one Image can hold
  several packages. A config that has ``package`` is rejected, and one that omits a
  Function's ``handler`` is rejected naming ``functions.<name>.handler``.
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
  ``terraform.profile``) when the file uses ``${terraform.*}``, and a selected Function's
  Env files when ``image`` or that Function's settings use ``${env.*}``, because they
  resolve the whole configuration to compute Function names. An expired state-bucket
  session, or in that case a machine without the git-ignored Env file, therefore makes
  ``demote`` fail (exit 2) during an incident rollback.
- Add ``env_files:`` (a string or a list) on an Environment and on a Function. The
  Environment's files come first and the Function's follow, so the Function wins. Paths
  resolve against the directory of ``lambwright.yml``. Env files now come from the
  configuration; the commands take no ``--env-file`` option. A file is read only when a
  value is needed: for ``${env.X}`` in ``image`` or a Function's settings, and by
  ``secrets create``, ``update`` and ``diff`` for Secret values. ``release``, ``promote``,
  ``demote``, ``plan``, ``status``, ``validate``, ``secrets show``, ``secrets delete`` and
  ``secrets sync`` need no Env file when ``${env.X}`` appears only in Secrets. An Env file
  is UTF-8 ``KEY=value`` lines; quotes are kept as part of the value.
- Add ``secrets:`` at project level and per Function, with ``default_kms_key_arn`` and a
  per-Secret ``kms_key_arn``. Each value must be one ``${env.NAME}`` reference. Secrets
  are SecureStrings at ``/<project>/<environment>/<KEY>`` or
  ``/<project>/<environment>/<function>/<KEY>``, and each is injected into the Function's
  environment as ``NAME: ssm:<path>``.
- ``release`` pins every ``ssm:<path>`` value to ``ssm:<path>:<n>`` before any mutating
  Lambda call; a missing parameter refuses the Release.
- Add ``lambwright secrets create|update|show|diff|delete ENVIRONMENT`` with ``--config``
  and ``--function``, and ``lambwright secrets sync ENVIRONMENT --function NAME --output
  PATH``, which writes the live Version's pinned Secrets to a 0600 file. ``sync`` refuses
  an output whose file or ``.bak`` is a listed Env file.
- ``plan`` treats an unpinned ``ssm:<path>`` as equal to a live ``ssm:<path>:<n>``,
  because Release pins it.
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
