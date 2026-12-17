.. _alias-alarms:

Alias alarms and gradual Promotes
=================================

A gradual Promote sends traffic to a new Version in Steps (``--steps 10,50,100``). After
each partial Step, lambwright reads the CloudWatch alarms on the ``live`` Alias. If one is
in ``ALARM``, it stops and Demotes ``live`` to the Version it pointed at before the Promote
began. This page is the contract between lambwright and the Terraform that creates those
alarms. It also lists what the check cannot do, so that nobody relies on it for more than
it gives. The reasoning is in :doc:`/adr/0010-gradual-promote-reads-alias-alarms-and-demotes`.

Only a gradual Promote reads alarms. A Promote with no ``--steps``, ``--steps 100``,
``release --no-promote`` and ``demote`` make no CloudWatch call.

Who owns what
-------------

Terraform creates, changes and deletes the alarms. Lambwright only reads them and never
writes one. Nothing in ``lambwright.yml`` names an alarm. See :doc:`/overview/ownership`.

The contract for Terraform authors
----------------------------------

Lambwright does not know the names you give your alarms. It finds them by what they watch,
so an alarm counts only when it matches all of the following.

- The namespace is ``AWS/Lambda``.
- The metric is ``Errors`` or ``Throttles``, or ``Duration`` when you set a threshold for it.
  Lambwright asks CloudWatch about each of the three metrics.
- The dimensions are exactly ``FunctionName=<function>`` and ``Resource=<function>:live``,
  where ``<function>`` is the Lambda function name (``<project>-<function>-<environment>``).
  No other dimension may be present. CloudWatch matches the dimension set exactly, so an
  alarm with a different set is not found.
- The alarm sets ``treat_missing_data = notBreaching``, so an Alias that receives no traffic
  reads as OK.
- The alarm is a metric alarm. Composite alarms, and metric-math alarms that do not name one
  of the metrics and dimensions above directly, are never found, so they never stop a
  Promote.

``Period`` and ``EvaluationPeriods`` are your choice. They decide how fast the alarm can
react, and they set a lower bound for ``--interval`` (next section).

If you change the dimensions in Terraform, every gradual Promote is refused with "no alarms
found".

The Step interval must cover the alarm window
---------------------------------------------

An alarm cannot report on traffic that is newer than its ``Period`` times
``EvaluationPeriods``. If ``--interval`` is shorter than that product for any alarm found,
the check could not see a Step's traffic, so lambwright refuses the Promote before anything
moves. It is a refusal and not a warning because lambwright usually runs in CodeBuild, where
nobody reads the warnings, and a check that cannot see the traffic must not pass for a
safety net.

The default ``--interval`` is 300 seconds (it was 60). The refusal message names the
smallest ``--interval`` that clears every alarm, so use that number or a larger one.

Worked example
^^^^^^^^^^^^^^

An ``Errors`` alarm has ``Period = 60`` and ``EvaluationPeriods = 3``. Its window is
60 s x 3 = 180 s.

- ``--interval 60`` is refused. The message says to use ``--interval 180`` or longer.
- ``--interval 180`` passes the check. It is the least that is allowed, not a safe value.
- ``--interval 300`` (the default) passes, and leaves a margin of two minutes.

Please keep a margin. Lambda publishes metrics a minute or two behind, and an alarm
evaluates on its own schedule, so an interval equal to the window can still read data from
before the Step. Lambwright compares the interval with the whole window and does not
consider ``DatapointsToAlarm``, so an M-of-N alarm may fire sooner than that.

What a gradual Promote does
---------------------------

Before any traffic moves, lambwright refuses the Promote (exit 2, naming the Function) if:

1. it finds no alarm. One alarm is enough; an ``Errors`` alarm is not required.
2. an alarm is already in ``ALARM``.
3. ``--interval`` is shorter than an alarm's window.
4. CloudWatch cannot be read.

When more than one applies, all are reported together. ``release --steps`` runs these
checks before it pins Secrets or writes anything, so a refused Release leaves no new Version
behind. ``promote`` runs them again at its own start, because a Release takes minutes and
things change in that time.

After each partial Step lambwright waits ``--interval``, checks that ``live`` is still as it
left it, and reads the alarms again. All ``OK`` or ``INSUFFICIENT_DATA`` means it goes on.
It stops and Demotes if an alarm is in ``ALARM``, if CloudWatch cannot be read, or if the
alarms have disappeared. Traffic is already split in those cases, and lambwright cannot tell
whether the Version is healthy, so it does not guess. A lost ``RevisionId`` exits 4 and does
not Demote. It is not retried against a new revision. Any other failure after the first
split (a Lambda error, an interrupt) also Demotes, and then the original error is raised
unchanged.

If someone else moved ``live`` during the wait, lambwright stops without Demoting, because
restoring the prior Version would undo that person's change. The error says what ``live``
is now.

After the last partial Step, ``live`` moves to 100% and the Promote ends. No alarm is read
after that move. That move records a Live move when the confirming read still shows the one
Version and no routing. The confirming read can skip the tags. A failed tag does not undo
the Alias.

IAM
---

A role that runs a gradual Promote needs one more action. It supports no resource-level
permissions, so ``Resource`` is ``*``.

.. code-block:: json

   {
     "Effect": "Allow",
     "Action": "cloudwatch:DescribeAlarmsForMetric",
     "Resource": "*"
   }

Reading and moving the Alias (``lambda:GetAlias``, ``lambda:UpdateAlias``) are already
required by ``promote`` and ``demote``. A role that runs only instant Promotes needs none of
this. Lambwright requires ``botocraft>=0.37.5``, the first release with the call.

Messages
--------

These strings are a contract: tests pin them and the Terraform side quotes them. In the
templates, ``{fn}`` is the Lambda function name, ``{pct}`` the Step percentage just reached,
``{new}`` the Version being promoted, ``{prior}`` the Version restored, ``{names}`` the alarm
names (sorted, joined with a comma and a space), and ``{code}: {message}`` the AWS error.

A refused Promote (``PreflightError``, exit 2) is one line. It starts with the prefix the
Release Preflight already uses, then holds every problem that applies, joined with a
semicolon and a space:

.. code-block:: text

   {fn}: preflight failed: <problem>; <problem>

The problems:

.. code-block:: text

   no alarms found for alias live, so a gradual Promote has no safety net (looked for AWS/Lambda Errors, Throttles and Duration with FunctionName={fn} and Resource={fn}:live)
   alias live is already in ALARM ({names}), so a gradual Promote will not start
   --interval {interval}s is shorter than the window of alarm {name} ({period}s x {periods} = {window}s), so it cannot see a Step's traffic; use --interval {minimum} or longer
   cannot read the alarms for alias live ({code}: {message}); needs cloudwatch:DescribeAlarmsForMetric
   version {new} was published, but live did not move

The last problem appears only when the check runs inside ``promote`` after a ``release``
published the Version. ``{interval}`` and ``{minimum}`` are printed as whole seconds when
they are whole (``180``, not ``180.0``), and with their decimals otherwise. When more than
one alarm has a window longer than the interval, the third problem lists them as
``alarm {name} ({period}s x {periods} = {window}s)`` clauses separated by a comma and a
space, before ``, so it cannot see``, and ``{minimum}`` is the largest window.

A Promote stopped between Steps (``ReleaseError``, exit 1), after ``live`` was Demoted:

.. code-block:: text

   {fn}: alarm fired at {pct}% of version {new}: {names}; demoted live to version {prior}
   {fn}: could not read the alarms at {pct}% of version {new} ({code}: {message}); demoted live to version {prior}
   {fn}: no alarms found for alias live at {pct}% of version {new}; demoted live to version {prior}

If someone else moved ``live`` (``ConflictError``, exit 4; nothing was changed):

.. code-block:: text

   {fn}: live was changed during the Promote, so it was not demoted; expected version {prior} sending {pct}% to version {new}, found version {found} {routing}

where ``{routing}`` is ``with no routing`` or ``sending {w}% to version {v}``.

A lost ``RevisionId`` is ``ConflictError`` (exit 4). The rejected write leaves the Alias as
it is. The command does not Demote and does not retry against a new revision:

.. code-block:: text

   {fn}: live was changed, so it was not updated

If the Demote itself fails, the cause stays and the sentence changes. ``{cause}`` is the
reason the Promote stopped, for example ``alarm fired at 50% of version 7: x-errors``. When
lambwright reads ``live`` back and finds that the Demote did not take, ``{code}: {message}``
is replaced by ``live is still version {found}`` (and its routing):

.. code-block:: text

   {fn}: {cause}, and demoting live to version {prior} failed ({code}: {message}); live may still send {pct}% of traffic to version {new}

The command line then appends, for the Function's configuration key ``{key}`` and the
Environment ``{env}``:

.. code-block:: text

   ; run: lambwright demote {env} --function {key} --version {prior}

Progress lines on standard output, beside the existing ``{fn}: {pct}% -> {new}``:

.. code-block:: text

   {fn}: alarms OK at {pct}%
   {fn}: demoting live to version {prior}

Exit codes
^^^^^^^^^^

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

After an automatic Demote
-------------------------

The message says which alarm fired and that ``live`` went back to the prior Version. Nothing
more is needed to restore service. The new Version still exists and is not live.

1. Run ``lambwright status ENVIRONMENT`` and check that ``live`` shows the prior Version
   with no routing.
2. Find out why the alarm fired. The alarm covers the whole Alias, so at a small Step the
   new Version's errors are diluted by the old Version's. An alarm that fires at 10% is
   worth taking seriously.
3. Fix the code or the configuration and make a new Release. The Version that failed is not
   Promoted again by itself.

If the message says the Demote itself failed, ``live`` may still send part of its traffic to
the new Version. Run the command at the end of the message at once. It is the same
``lambwright demote`` you would run by hand, with the Version to restore.

If a Promote was killed (see the last limit below), the Alias may be split and nothing
Demoted it. Run ``lambwright demote`` or start a new ``promote``.

If a Promote is refused because the Alias is already in ``ALARM``, a gradual Promote will
not start, and that is often when a fix is being shipped. Release without ``--steps``, which
is an instant Promote and reads no alarms. ``demote`` is always instant. There is no
``--skip-alarms`` option.

Known limits
------------

These limits are accepted. Please read them before you rely on the check.

- ``INSUFFICIENT_DATA`` counts as OK, and ``notBreaching`` makes a quiet Alias read as OK, so
  a Version that is never invoked during a Step cannot fail it. The check proves the absence
  of alarms, not the health of the Version.
- The alarm is Alias-wide. At 10% the new Version's errors are diluted by the old Version's
  traffic, so the owner's threshold decides how bad a Step must be to fire.
- ``Period`` times ``EvaluationPeriods`` is the least the interval must be, not a safe value.
  Lambda publishes metrics a minute or two behind, and an alarm evaluates on its own
  schedule, so an interval equal to the window can still read stale data. Allow a margin
  of a minute or two. ``DatapointsToAlarm`` is not considered: an M-of-N alarm can fire sooner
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

Open questions
--------------

- Is a check after the final move to 100% worth one more ``--interval``? It is not adopted.
- Should ``plan`` accept ``--steps`` and ``--interval`` and report the alarm Preflight
  without moving anything? Not in this change.
