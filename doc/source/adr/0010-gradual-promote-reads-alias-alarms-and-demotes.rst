ADR 0010: A gradual Promote reads the Alias alarms between Steps and Demotes on alarm
======================================================================================

Status: accepted. It implements what :doc:`0004-alias-moved-by-lambwright-instant-or-gradual`
and ``docs/spec/v1.md`` already promise ("alias-scoped alarm checks between Steps and a
Demote on alarm"), and it depends on :doc:`0002-terraform-owns-function-existence-only`
(Terraform creates the alarms; lambwright never creates or edits them).

Context
-------

A gradual Promote (``--steps``) shifts traffic to a new Version in Steps and sleeps between
them. Today that is all it does. A Step that sends errors to users is noticed by nobody until
the Promote finishes, or until a person runs ``demote``. The spec says the Promote should
read the Alias-scoped alarms after each Step and stop and Demote if one fires; the code
never did.

The alarms are made by a separate Terraform module. Lambwright can rely on these facts about
them, and on nothing else:

- Namespace ``AWS/Lambda``. Metrics ``Errors`` and ``Throttles`` always, and ``Duration``
  only when the owner set a threshold.
- Dimensions are exactly ``FunctionName=<function>`` and ``Resource=<function>:live``. An
  alarm covers the whole ``live`` Alias, not one Version, so while traffic is split it counts
  the old Version's invocations too.
- ``treat_missing_data = notBreaching``, so an Alias that receives no traffic reads as OK.
- ``Period`` and ``EvaluationPeriods`` are the owner's choice and can make the alarm slow.

Decision
--------

**Scope.** Only a gradual Promote changes. A Promote is *gradual* when ``--steps`` names at
least one partial Step, that is, more than one percentage (``10,50,100``). ``--steps 100``
has no partial Step, so it is an instant Promote. An instant Promote (no ``--steps``, or
``--steps 100``), ``release --no-promote`` and ``demote`` make no CloudWatch call and behave
as they do now. A gradual Promote happens in two commands, ``promote --steps`` and
``release --steps``, and both get the behavior below.

**The order of checks in ``promote``** is fixed, so each refusal means one thing: (1) the
Steps are validated (increasing, ending at 100), which already raises ``ReleaseError``;
(2) if ``live`` already points at the Version, ``promote`` says so and returns, with no
CloudWatch call; (3) only then is the alarm Preflight run; (4) only then does traffic move.
``release --steps`` validates the Steps first as well, before it pins Secrets or writes
anything, so a malformed ``--steps`` no longer fails after a Version was published.

**Alarms are found by what they watch, not by name.** Lambwright does not know the names
Terraform gives its alarms. It calls CloudWatch ``DescribeAlarmsForMetric`` three times, once
each for ``Errors``, ``Throttles`` and ``Duration``, in namespace ``AWS/Lambda`` with exactly
the two dimensions above, and merges the results by alarm name. CloudWatch matches the
dimension set exactly, and ``DescribeAlarmsForMetric`` returns metric alarms only. A
composite alarm, or a metric-math alarm that does not name one of those metrics and
dimensions directly, is never found. Nothing in a lambwright config names an alarm.

**Preflight, before any traffic moves.** For a gradual Promote the alarms are discovered
first and a Promote that cannot be protected is refused with ``PreflightError`` (exit 2, like
every Preflight failure), naming the Function. The checks, all reported together when more
than one applies:

1. *No alarm found* (none of the three calls returned one). A gradual Promote with no safety
   net is refused. Any one alarm is enough: lambwright does not insist on an ``Errors``
   alarm, so a Function whose only alarm is ``Duration`` is allowed (see Known limits).
2. *An alarm is already in ``ALARM``*. A Promote does not start on a red Alias.
3. *The Step interval is shorter than an alarm's window.* An alarm cannot report on traffic
   that is newer than its ``Period`` times ``EvaluationPeriods``. If ``--interval`` is less
   than that product for any found alarm, the check could not see a Step's traffic, so the
   Promote is refused, and the message names each such alarm and the smallest ``--interval``
   that clears them all (the largest window, in whole seconds). This is a refusal and not a
   warning because lambwright runs unattended in CodeBuild, where nobody reads stderr, and a
   check that cannot see the traffic must not pass for a safety net. The only way past it is a
   longer ``--interval``.
4. *CloudWatch cannot be read* (for example ``AccessDenied``). Nothing has moved yet, so
   this is a Preflight failure too.

``release --steps`` runs this before it pins Secrets or makes any Lambda write, so a Release
that would be refused does not leave a new Version behind. Its problems are merged into the
same ``preflight failed:`` line as the existing Release Preflight problems, so one run
reports everything. ``promote`` runs the alarm check again at its own start, because a
Release spends minutes publishing and the Alias may have changed since. The two reads are
three CloudWatch calls each, and nothing else needs them to agree.

If that second check fails inside a ``release``, the new Version already exists. The failure
is still a ``PreflightError`` (exit 2, nothing moved), and its message ends with the extra
problem ``version {new} was published, but live did not move``, so nobody reads it as "the
Release did nothing". The Version can be Promoted later with ``promote``.

**Between Steps.** After each Step's interval (every Step except the last move to 100%), the
alarms are discovered again with the same three calls and their states read:

- every alarm ``OK`` or ``INSUFFICIENT_DATA``: continue. ``INSUFFICIENT_DATA`` counts as OK.
  This is a known limit (below) and there is deliberately no minimum-invocation requirement.
- any alarm in ``ALARM``: stop and Demote (next paragraph).
- CloudWatch cannot be read (``AlarmReadError``), or the alarms found are now none (someone
  removed them while the Promote ran): **fail closed**. Traffic is already split and
  lambwright can no longer tell whether the Version is healthy, so it stops and Demotes, and
  says why.

Re-discovering each time, and not remembering the Preflight list, means a deleted alarm is
noticed and a newly added one is honored.

**Someone else moved ``live``: stop, and touch nothing.** Lambwright wrote each split itself,
so it knows what ``live`` should look like: the primary Version is the prior Version and the
routing is ``{new: pct/100}``. After each interval, before it reads the alarms, it reads
``live`` once and compares. If either differs, a person or another process changed the Alias
during the wait, and an automatic restore would overwrite their change. The Promote stops
with ``ConflictError`` (exit 4, the code ``--expect-live`` already uses), does not Demote,
and the message says what ``live`` is now. This costs one extra ``get_alias`` per Step.

**Any other failure after the first split also Demotes.** Once traffic is split, every
exit path must leave ``live`` on the prior Version: a Lambda API error on the next move, an
interrupt (``KeyboardInterrupt``), or an unexpected exception. The execution object catches
``BaseException`` after the first split, Demotes, and re-raises the original exception, so
the exit code and message of the original failure are unchanged. The one exception is the
Alias-changed stop above. A hard kill (``SIGKILL``), or a ``SIGTERM`` for which Python has no
handler, ends the process without running Python code and cannot be covered (see Known
limits).

**The Demote goes to the Version ``live`` had before this Promote began.** ``promote`` reads
the Alias at its start and keeps that Version. A Demote restores the Alias to it and clears
``routing_config``, with one ``update_alias`` call (the same call ``demote`` makes). While
``live`` is split, the ``demote`` command uses that same target: the Version the Alias
already points at, whether or not a Version was named. With no split and no Version named,
``demote`` still uses the highest Version below live. The automatic Demote does not call
that rule, because a Version that lambwright did not publish could sit between the prior
Version and the new one. If the Alias already carried routing when the Promote began (a
crashed earlier run), the recorded Version is the Alias's primary Version, and the Demote
clears the routing.

**The Demote is checked by reading ``live`` back.** The gateway clears routing by sending an
empty ``AdditionalVersionWeights``, and the code comment on ``set_alias`` records that this
has not been confirmed against AWS. A Demote that is not verified could leave a split Alias
and report success. After the ``update_alias`` the execution object reads ``live`` again and
treats a primary Version other than the prior one, or any remaining routing, as a failed
Demote (the failure message below). The read-back is one more ``get_alias``.

**It is a Demote, not a "rollback".** The glossary defines **Demote** as a Promote aimed at
an earlier Version or, while ``live`` is split, at the Version the Alias already points at.
"Rollback" stays on the glossary's avoid list, and messages say "demoted".

**What the failure says, and the exit code.** The Promote ends with ``ReleaseError`` (exit
1, release failure). A ``release`` of several Functions stops at that Function, as it does at
any failure; Functions already released stay released (the spec's Open list item on
multi-Function failure still applies). The message names the Function, the alarms that fired
or the reason the alarms could not be read, the Step percentage reached and the Version
restored. If the Demote itself fails, the error says so and says that ``live`` may still send
that percentage to the new Version. The exact text is under Messages.

**Who writes which part of the message.** The service raises a ``ReleaseError`` that carries
its facts as fields (the Function name, the cause, the Step percentage, the new and prior
Versions, and whether the Demote failed) beside the one-line text. The command to run by
hand needs the Environment name and the Function's configuration key, which only the CLI
knows, so the CLI appends it when the Demote failed. The service never writes the name of a
``lambwright`` command.

**No state to write.** Lambwright keeps no state file of its own: the ``live`` Alias in AWS
is the state. A Demote that moves the Alias has updated it, as a normal Demote does.

**Nothing is checked after the final move.** The last check is after the last partial Step,
before ``live`` moves to 100%. This matches the spec, and the check after the final move
would need one more wait of ``--interval`` before lambwright could say it succeeded. Whether
a post-move check is worth that wait is left open (see Open questions).

**No escape hatch.** There is no ``--skip-alarms`` option. The escape for every refusal above
is the one the CLI already has: leave out ``--steps`` and Promote instantly.

IAM
---

The new calls need one IAM action: ``cloudwatch:DescribeAlarmsForMetric``. It supports no
resource-level permissions, so the statement's ``Resource`` is ``*``. Nothing else is
needed: reading the Alias (``lambda:GetAlias``) and moving it (``lambda:UpdateAlias``) are
already required by Promote and Demote, and the botocraft call is a single API call that
makes no tag or follow-up request. The role that runs a gradual Promote, which in the
projects this tool targets is a CodeBuild role in another repository, gets the new action
from this list. A role that runs only instant Promotes needs none of it.

.. code-block:: json

   {
     "Effect": "Allow",
     "Action": "cloudwatch:DescribeAlarmsForMetric",
     "Resource": "*"
   }

Messages
--------

These strings are a contract: tests pin them and the Terraform side quotes them. In the
templates, ``{fn}`` is the Lambda function name, ``{pct}`` the Step percentage just reached,
``{new}`` the Version being promoted, ``{prior}`` the Version restored, ``{names}`` the alarm
names (sorted, joined with a comma and a space), and ``{code}: {message}`` the AWS error.

**Preflight** (``PreflightError``, exit 2). One line. It starts with the prefix the Release
Preflight already uses, then holds every problem that applies, joined with a semicolon and a
space:

.. code-block:: text

   {fn}: preflight failed: <problem>; <problem>

The problems, each a single line when printed:

.. code-block:: text

   no alarms found for alias live, so a gradual Promote has no safety net (looked for AWS/Lambda Errors, Throttles and Duration with FunctionName={fn} and Resource={fn}:live)
   alias live is already in ALARM ({names}), so a gradual Promote will not start
   --interval {interval}s is shorter than the window of alarm {name} ({period}s x {periods} = {window}s), so it cannot see a Step's traffic; use --interval {minimum} or longer
   cannot read the alarms for alias live ({code}: {message}); needs cloudwatch:DescribeAlarmsForMetric
   version {new} was published, but live did not move

The last problem appears only when the check runs inside ``promote`` after a ``release``
published the Version. ``{interval}`` and ``{minimum}`` are printed as whole seconds when
they are whole (``180``, not ``180.0``), and with their decimals otherwise.

When more than one alarm has a window longer than the interval, the third problem lists them
as ``alarm {name} ({period}s x {periods} = {window}s)`` clauses separated by a comma and a
space, before ``, so it cannot see``, and ``{minimum}`` is the largest window.

**Between Steps** (``ReleaseError``, exit 1), after ``live`` was Demoted:

.. code-block:: text

   {fn}: alarm fired at {pct}% of version {new}: {names}; demoted live to version {prior}
   {fn}: could not read the alarms at {pct}% of version {new} ({code}: {message}); demoted live to version {prior}
   {fn}: no alarms found for alias live at {pct}% of version {new}; demoted live to version {prior}

**If someone else moved ``live``** (``ConflictError``, exit 4; nothing was changed):

.. code-block:: text

   {fn}: live was changed during the Promote, so it was not demoted; expected version {prior} sending {pct}% to version {new}, found version {found} {routing}

where ``{routing}`` is ``with no routing`` or ``sending {w}% to version {v}``.

**If the Demote itself fails**, the cause stays and the sentence changes. The service builds
``{cause}`` as its own string (not by cutting a line above), for example ``alarm fired at 50%
of version 7: x-errors``, ``could not read the alarms at 50% of version 7 (AccessDenied: ...)``
or the text of the unexpected exception. When the read-back finds that the Demote did not
take, ``{code}: {message}`` is replaced by ``live is still version {found}`` (and its
routing):

.. code-block:: text

   {fn}: {cause}, and demoting live to version {prior} failed ({code}: {message}); live may still send {pct}% of traffic to version {new}

The CLI then appends, for the Function's configuration key ``{key}`` and the Environment
``{env}``:

.. code-block:: text

   ; run: lambwright demote {env} --function {key} --version {prior}

**Progress lines** (standard output, beside the existing ``{fn}: {pct}% -> {new}``):

.. code-block:: text

   {fn}: alarms OK at {pct}%
   {fn}: demoting live to version {prior}

Exit codes
----------

.. list-table::
   :header-rows: 1

   * - Situation
     - Exit
     - Error
   * - Gradual Promote completes
     - 0
     -
   * - Preflight refuses (no alarms, alarm already in ALARM, interval too short, alarms
       unreadable)
     - 2
     - ``PreflightError``
   * - An alarm fired, or alarms became unreadable or vanished mid-Promote, and ``live`` was
       Demoted
     - 1
     - ``ReleaseError``
   * - As above, and the Demote itself failed
     - 1
     - ``ReleaseError``
   * - Any other exception after the first split (Lambda error, interrupt): ``live`` is
       Demoted and the original exception is re-raised
     - that exception's own code
     - unchanged
   * - ``live`` was changed by someone else during the Promote (no Demote)
     - 4
     - ``ConflictError``
   * - ``--expect-live`` mismatch, a wait ran out
     - 4, 3
     - unchanged

Where it lives
--------------

CloudWatch is reached only through the gateway, as for Lambda, ECR and SSM. The existing
``services/gateway.py`` gets a ``CloudWatchGateway`` protocol and a
``BotocraftCloudWatchGateway``; the service never imports botocraft. The new gateway is
passed to ``ReleaseService`` next to the existing ``sleep`` and ``progress`` collaborators,
so a test supplies a fake gateway and a fake sleep and needs neither AWS nor waiting. The
CLI builds the real one for ``release`` and ``promote``, lazily, so an instant Promote
creates no CloudWatch client and makes no call.

Per-run state (the recorded prior Version, the Step reached) lives in one execution object
for a gradual Promote, as AGENTS.md asks; ``ReleaseService.promote`` stays a thin entry
point. Alarm discovery and evaluation are a stateless collaborator. No new setting is
needed. The model layer is untouched: the alarm facts (``AliasAlarm``: name, state, period,
evaluation periods) are plain frozen dataclasses in the gateway module, as ``AliasState`` is.
The gateway turns a botocore ``ClientError`` into ``AlarmReadError`` (a ``LambwrightError``
carrying the AWS code and message, modelled on ``StateAccessError``), so the service never
imports botocore. ``ReleaseService`` takes the CloudWatch gateway as an optional collaborator
for the instant paths: a gradual Promote with none configured is a programming error and
raises ``ReleaseError`` before anything moves. ``demote`` is never given one.

**botocraft was extended, and that is a prerequisite.** botocraft 0.37.4 wraps only
``DescribeAlarms``, which cannot filter by dimension. Per the repo rule that missing botocraft
functionality is added to botocraft and not worked around, botocraft 0.37.5 adds
``MetricAlarm.objects.list_for_metric(MetricName, Namespace, *, Dimensions=...)`` over
``describe_alarms_for_metric`` (one call, no tag lookup; it returns a queryset of
``MetricAlarm``, empty when nothing matches). Lambwright's ``botocraft`` floor in
``pyproject.toml`` moves to ``>=0.37.5``.

Considered
----------

- **Name the alarms in ``lambwright.yml``** (or look the names up with ``${terraform.X}``).
  Explicit, and one lookup call per alarm. Rejected: it makes lambwright's file a second
  place that must agree with Terraform's alarm names, a misspelled name must be detected
  rather than read as "no alarm", and the Terraform module already guarantees the metric and
  dimensions, which are the stable contract.
- **``DescribeAlarms`` and filter in the gateway.** Needs no botocraft change. Rejected: it
  pages through every alarm in the account on every check, and it needs a broader IAM action
  (``cloudwatch:DescribeAlarms``, which cannot be narrowed for composite alarms).
- **Raw boto3 for this one call.** Rejected: the repo rule is botocraft only.
- **Use ``demote()``'s default target.** Rejected: "highest Version below live" can be a
  Version lambwright never released.
- **Warn, not refuse, when the interval is shorter than the alarm window.** Rejected, above.
- **Continue when CloudWatch cannot be read, or stop and leave the Alias split.** Both leave a
  split Alias with no working safety net. Rejected for failing closed.
- **Require an ``Errors`` alarm specifically.** Rejected: it would encode the Terraform
  module's convention in lambwright. Any one alarm is the rule the owner asked for.
- **A ``--skip-alarms`` option.** Rejected: instant Promote already is the escape.
- **A check after the final move to 100%.** Not adopted (see above); recorded for review.
- **Overwrite a changed Alias with the prior Version.** Rejected: it would silently undo a
  person's deliberate change. Stopping with exit 4 costs nothing when nobody interfered.
- **Demote only for alarm and CloudWatch failures.** Rejected: a Lambda error or an interrupt
  would leave live split, and nobody would be watching in CodeBuild.
- **Keep the 60-second default ``--interval``.** Rejected for 300, see Consequences.
- **A new glossary term "Rollback".** Rejected in favor of Demote.

Consequences
------------

- **A red Alias cannot be shipped to gradually.** When the Alias is already in ``ALARM``, a
  gradual Promote is refused, and that is often exactly when a fix is being shipped. The fix
  is an instant ``release`` (no ``--steps``), which this change leaves alone. ``demote`` is
  always instant.
- **The default ``--interval`` rises from 60 to 300 seconds** (on ``promote`` and
  ``release``). At 60 seconds almost every real alarm is refused (a 60-second period with
  three evaluation periods needs 180). 300 clears that, at the price of a gradual Promote
  taking longer: ``10,50,100`` now waits ten minutes where it waited two. This is a visible
  change for anyone who relied on the old default, so the changelog states it, and the
  refusal message still names the number to use when 300 is not enough. It applies whether
  or not alarms exist, because the default has no way to know.
- **The Terraform module's alarms become part of lambwright's contract.** Metric names,
  namespace and the two dimensions are now behavior, documented where Terraform authors read
  it (``doc/source/overview/alias_alarms.rst``), with the IAM list and the message text.
  Changing the dimensions in Terraform makes every gradual Promote refuse with "no alarms
  found".
- **A deployment role needs one more action** for gradual Promotes only.
- **botocraft's floor moves.** Lambwright then needs the botocraft release that has
  ``list_for_metric``.

Known limits
------------

These are accepted and must be stated in the user documentation.

- ``INSUFFICIENT_DATA`` counts as OK, and ``notBreaching`` makes a quiet Alias read as OK, so
  a Version that is never invoked during a Step cannot fail it. The check proves the absence
  of alarms, not the health of the Version.
- The alarm is Alias-wide. At 10% the new Version's errors are diluted by the old Version's
  traffic, so the owner's threshold decides how bad a Step must be to fire.
- ``Period`` times ``EvaluationPeriods`` is the least the interval must be, not a safe value.
  Lambda publishes metrics a minute or two behind, and an alarm evaluates on its own
  schedule, so an interval equal to the window can still read stale data. The documentation
  advises a margin. ``DatapointsToAlarm`` is not considered: an M-of-N alarm can fire sooner
  than the window, and the check conservatively uses the whole window.
- An alarm's ``ALARM`` state at a check may come from the window of an earlier Step.
- A ``SIGKILL``, a ``SIGTERM`` with no Python handler (for example a CodeBuild timeout), or
  a lost machine ends the run with the Alias split and no Demote. The only recovery is
  ``lambwright demote`` or a new ``promote``. Whether to install a ``SIGTERM`` handler is
  not decided here.
- Between Steps the check compares ``live`` to what lambwright wrote, but not the other way
  round: a change made in the instant after the comparison and before the Demote is not seen.
- A ``release`` of several Functions that stops at one Function leaves the earlier Functions
  promoted. That is the existing behavior and is unchanged.
- A Function whose only alarm is on ``Duration`` passes the gate.
- Composite alarms and metric-math alarms that do not name the metric directly are never
  found, so they never stop a Promote.
- Whether ``DescribeAlarmsForMetric`` matches Terraform's alarms with exactly these two
  dimensions, and whether Lambda emits the ``Resource`` dimension for a weighted Alias, are
  taken from the Terraform owner and AWS's documentation. They have not been exercised end to
  end here, because that needs a real alarm in a real account. A read-only call can show
  that the permission and the response shape work.

Documentation
-------------

This change is documented with the same care as the code. It must be updated together:

- ``docs/spec/v1.md``: the Promote section (algorithm, discovery, Preflight, the interval
  rule, the Demote target), the commands table rows for ``release`` and ``promote``, an IAM
  section, an exit-code table, the messages, the botocraft floor in "AWS access", and the Open
  list.
- ``CONTEXT.md``: a new term **Alias alarm**, and the **Step**, **Demote** and **Preflight**
  entries.
- This ADR, and a short note on ADR 0004 pointing here.
- ``doc/source/overview/alias_alarms.rst`` (new): the contract for Terraform authors, the
  worked interval example, the IAM statement, the messages and the known limits, plus what
  to do after an automatic Demote.
- ``doc/source/overview/usage.rst``, ``ownership.rst`` and ``faq.rst``: the gradual Promote
  flow, that alarms are Terraform's, and why a Promote was refused.
- The ``--steps`` and ``--interval`` help text of ``promote`` and ``release``, and the new
  ``--interval`` default of 300.
- ``doc/source/changelog.rst`` (under the heading already open, with no version bump) and the
  "Missing" row in ``docs/superpowers/plans/2026-12-08-spec-backlog-lookups-validate-plan-status.md``.

Open questions
--------------

- Is a check after the final move to 100% worth one more ``--interval``? Not adopted here.
- Should ``plan`` accept ``--steps`` and ``--interval`` and report the alarm Preflight
  without moving anything? Not in this change.
