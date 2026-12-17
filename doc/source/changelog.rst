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
- Add ``lambwright validate ENVIRONMENT`` with ``--config`` and
  ``--shells``. It exits 0, or 2 if there are errors.
- Placeholders can stand in for typed values. A Function setting accepts a literal, which
  is validated when the file loads (``memory: 99999`` fails at once), or a string that
  holds ``${...}``, which is validated after it is filled, through the same models. A
  ``${terraform.X}`` that is the whole value of a setting may be a list, a map or null
  where the field's type accepts it. Every other placeholder (``${env.X}``,
  ``${lambwright.X}``, a scalar output, a placeholder inside longer text) gives text that
  is converted to the field's type. A list or map inside longer text is an error, a null
  output means "not set", and a flow list or map that contains ``${`` must be quoted in
  YAML.
- ``lambwright validate`` reads the Terraform state whenever the Environment uses
  ``${terraform.X}``, so every value is checked and AWS access is needed. The
  ``--terraform`` option and the ``<terraform.X>`` stand-in are removed (there is no
  offline mode). If the state cannot be read, ``validate`` prints only that error, which
  names the statefile, the profile and region, the reason and one thing to check.
- **Behaviour change:** a ``per_environment_overrides`` entry now merges its ``environment``
  into the Function's, key by key, instead of replacing the whole map. A base variable
  that an override used to drop now stays; write ``KEY: ~`` in the override to remove it.
- Refuse at load time a placeholder where a literal is needed before the state can be
  read: ``project``, any mapping key, ``environments.*``, the ``terraform:`` block and
  ``env_files`` paths (which take ``${lambwright.*}`` only). The message names the field
  and says why.
- Validation errors are now one line per field, naming the field path and the
  placeholder that filled it, and never the value, whether resolved or literal.
- Describe every model field and generate the project-file reference from the models
  (``autodoc_pydantic``).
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
  ``demote``, ``plan``, ``status``, ``show``, ``validate``, ``secrets show``,
  ``secrets delete`` and ``secrets sync`` need no Env file when ``${env.X}``
  appears only in Secrets. An Env file is UTF-8 ``KEY=value`` lines; quotes are
  kept as part of the value.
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
- Add an optional ``vpc:`` block on a Function, with ``subnets`` (1 to 16) and
  ``security_groups`` (1 to 5), each a list or a ``${terraform.X}`` that is a list.
  ``per_environment_overrides.<env>.vpc`` may replace either list for one Environment, but
  a Function is bound in every Environment or in none, so an override on a Function with
  no block is refused at load. Lambwright does not check that the IDs exist.
- ``release`` binds, rebinds or unbinds a Function's VPC to match the file, and prints
  ``<function_name>: binding vpc``, ``rebinding vpc`` or ``unbinding vpc`` when the binding
  changes. It waits longer for an update that carries a binding, because the first bind
  takes about three minutes. If Lambda refuses or fails the binding, Release stops before
  it publishes a Version, and the error names the Function and ``vpc``.
- ``plan`` lists ``vpc.subnets`` and ``vpc.security_groups`` as changes when the file and
  the live binding differ. The order of IDs does not matter.
- **Behaviour change:** a Function with no ``vpc:`` block is unbound by its next Release,
  including one that someone bound by hand. ``plan`` shows it first, and ``release``
  announces it with ``unbinding vpc``.
- Add the setting ``LAMBWRIGHT_VPC_WAIT_ATTEMPTS`` (default 900, one second each), the most
  polls Release makes while a binding change is applied.
- Require ``botocraft>=0.37.5``. Earlier versions fail on an update that carries a VPC
  binding (0.37.2) or on a ``get`` of a published Version (0.37.3), and 0.37.5 adds
  ``MetricAlarm.objects.list_for_metric``, which the alarm check uses.
- A gradual Promote (``--steps`` with a partial Step, such as ``10,50,100``) now reads the
  CloudWatch alarms on the ``live`` Alias and Demotes ``live`` if one fires (ADR 0010).
  Alarms are found by what they watch (``AWS/Lambda`` ``Errors``, ``Throttles`` or
  ``Duration`` with the dimensions ``FunctionName`` and ``Resource=<function>:live``), not
  by name. Before any traffic moves, the Promote is refused (exit 2) if no alarm is found,
  one is already in ``ALARM``, ``--interval`` is shorter than an alarm's ``Period`` times
  ``EvaluationPeriods``, or CloudWatch cannot be read. After each partial Step it checks
  that nobody else moved ``live`` and reads the alarms; an alarm, an unreadable or missing
  alarm set, or any other failure after the first split Demotes ``live`` to the Version it
  had before the Promote and exits 1. See
  :doc:`/overview/alias_alarms`.
- A gradual Promote needs the IAM action ``cloudwatch:DescribeAlarmsForMetric`` with
  ``Resource: "*"``. Instant Promotes, ``release --no-promote`` and ``demote`` make no
  CloudWatch call and need nothing new.
- ``release`` validates ``--steps`` before it pins Secrets or writes anything, so a
  malformed ``--steps`` no longer fails after a Version was published.
- ``--steps 100`` is an instant Promote.
- **Behaviour change:** the default ``--interval`` of ``promote`` and ``release`` is now
  300 seconds (was 60). A 60-second alarm period with three evaluation periods needs 180,
  so 60 was refused by almost every real alarm. ``10,50,100`` now waits ten minutes where
  it waited two. Pass ``--interval`` to choose another value. ``--interval`` must be a
  finite number of seconds, zero or more; the CLI rejects a negative value, and a gradual
  Promote refuses a negative or non-finite one before it moves any traffic.
- Every alias write sends the ``RevisionId`` from the deciding read, or the revision
  returned by this command's previous successful alias update. A lost ``RevisionId`` exits
  4 and does not Demote. It is not retried against a new revision.
- A Live move is two tags on the Function, written when an alias update leaves ``live`` on
  one Version: an instant Promote, the 100% Step, a Demote, and a Release that promotes.
  ``lambwright:live`` is the Version ARN, a space, and the UTC time
  ``YYYY-MM-DDTHH:MM:SSZ``. ``lambwright:actor`` is the caller ARN. A partial Step and
  ``release --no-promote`` write no tags. The confirming read can skip the tags. A failed
  tag does not undo the Alias. If the caller cannot be read, ``lambwright:actor`` is
  removed first and ``lambwright:live`` is written only when that removal succeeds.
  ``demote``, ``promote`` and ``release`` need ``lambda:TagResource`` and
  ``lambda:UntagResource`` on the Function and ``sts:GetCallerIdentity`` on ``*``. The
  Terraform module's ``ignore_changes`` must already list ``tags["lambwright:live"]`` and
  ``tags["lambwright:actor"]`` before the first Live move. See
  :doc:`/overview/ownership`.
- Add ``lambwright show ENVIRONMENT``, a read-only screen of one Environment.
  It takes one snapshot, then opens three panes: Functions, Versions (newest
  first, with the published time, a ``live`` badge on the Alias primary, and a
  weight such as ``40%`` on the extra Version during a split) and the open
  Version's image, configuration and environment. ``Code.ImageUri`` is shown
  only when it differs from ``Code.ResolvedImageUri``. A Secret row shows the
  key and the pin ``ssm:<path>:<n>``; other environment values are ``***``.
  ``s`` reveals every Secret on the open Version (plaintext, or the pin and
  that key's error) and turns off when the Function or Version changes. ``z``
  toggles published time and Live-move time between UTC
  (``YYYY-MM-DDTHH:MM:SSZ``) and the machine's local zone; the label is ``UTC``
  or the zone key. A Live move is shown only on the Version the Alias points
  at, and only when the tag names that Version. During a split the extra
  Version has none. A missing caller shows the time and no caller. An
  unreadable record is hidden, and ``AccessDenied`` on ``ListTags`` is a hidden
  record, not a failed Function. Up and down move the focused list, Tab moves
  among the panes, and ``q`` quits with exit 0, including when a row has an
  error. Without a terminal on ``stdin`` or ``stdout`` it exits 2 before the
  snapshot and prints ``show needs a terminal; use lambwright status``. It
  takes the same ``--config`` and ``--function`` as ``status``, and needs
  ``lambda:GetFunction`` and ``lambda:ListTags`` on the Function; reveal also
  needs ``ssm:GetParameters`` and ``kms:Decrypt``. It does not show logs,
  metrics, alarms or Triggers, does not diff against ``lambwright.yml``, and
  does not Release or Promote. ``status`` stays the one-line view.

Upgrade notes
^^^^^^^^^^^^^

- Rename a Function's ``environments:`` to ``per_environment_overrides:``.
- ``image`` must be ``<12-digit account>.dkr.ecr.<region>.amazonaws.com[.cn]/<repository>:<tag>``.
  ``plan`` and ``release`` reject digests, untagged references and non-ECR images in the
  Preflight tag check (ADR 0007); loading the file rejects a missing or ``latest`` tag.
- The ECR tag check needs the IAM permission ``ecr:BatchGetImage`` and looks in the
  session's own registry, so an image in another account's registry may be reported
  missing.
- If you bound a Function to a VPC by hand, add the matching ``vpc:`` block to
  ``lambwright.yml`` before the next Release, or Release will unbind it. Run ``plan`` to
  see which Functions would change.
- Before the first gradual Promote, make sure each Function has a Terraform alarm on
  ``AWS/Lambda`` ``Errors`` (or ``Throttles``) with exactly the dimensions
  ``FunctionName=<function>`` and ``Resource=<function>:live`` and
  ``treat_missing_data = notBreaching``, and add ``cloudwatch:DescribeAlarmsForMetric``
  (``Resource: "*"``) to the role that runs the Promote. Otherwise the Promote is refused.
  If you pass ``--interval`` yourself, check it against the alarm's ``Period`` times
  ``EvaluationPeriods``.
- Before the first Live move, list ``tags["lambwright:live"]`` and
  ``tags["lambwright:actor"]`` in the Terraform module's ``ignore_changes``, and add
  ``lambda:TagResource`` and ``lambda:UntagResource`` on the Function plus
  ``sts:GetCallerIdentity`` (``Resource: "*"``) to the role that runs ``demote``,
  ``promote`` and ``release``.

0.1.0 (YYYY-MM-DD)
------------------

Enhancements
^^^^^^^^^^^^

- Initial release.
