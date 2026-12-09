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
- Add ``lambwright validate ENVIRONMENT`` with ``--config``, ``--env-file``,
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
  ``terraform.profile``) and need any ``${env.X}`` values from ``--env-file`` when the file
  uses ``${terraform.*}`` or ``${env.*}``, because they resolve the whole configuration
  to compute Function names. An expired state-bucket session therefore makes ``demote``
  fail during an incident rollback.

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
