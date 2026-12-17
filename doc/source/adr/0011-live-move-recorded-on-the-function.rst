ADR 0011: A Live move is recorded on the Function, in two tags
==============================================================

Status: accepted. It depends on :doc:`0002-terraform-owns-function-existence-only`
(Terraform creates the Function and owns its tag map except the keys named here)
and on :doc:`0004-alias-moved-by-lambwright-instant-or-gradual` (lambwright is what
moves ``live``).

Decision
--------

A **Live move** is the last time ``live`` was left pointing at exactly one Version,
and the caller who did it. Lambwright records it on the Function, the unqualified
ARN. Lambda will not tag an Alias or a Version.

Two keys, and no others:

- ``lambwright:live`` is the qualified Version ARN, a single space, and the UTC time
  of the successful Alias update, ``YYYY-MM-DDTHH:MM:SSZ``. Example:
  ``arn:aws:lambda:us-west-2:123456789012:function:billing-ingest-test:14 2026-12-15T23:01:00Z``.
- ``lambwright:actor`` is the ``Arn`` from ``sts:GetCallerIdentity`` at that moment,
  unchanged.

A tag value holds 256 characters. A Version ARN, a timestamp, and an assumed-role
ARN do not fit in one value, so the caller is a second key. When the caller can be
read, one ``TagResource`` call sets both keys and leaves every other tag alone.
When the caller cannot be read, ``UntagResource`` removes ``lambwright:actor``
and, only if that succeeds, ``TagResource`` sets ``lambwright:live``. ``show``
then has the time and no caller. If the removal fails, ``lambwright:live`` is
left as it was, so the new Version is not paired with the previous caller. The
time is the command's clock, in UTC, taken when the Alias update returns, and
then sent in that tag call. macOS and Windows sync that clock to a time server,
and the Linux hosts that run lambwright are expected to as well, so the record
does not compare it with Lambda's clock. ``release``, ``promote`` and ``demote``
need ``lambda:TagResource`` and ``lambda:UntagResource`` on the Function.
``show`` needs ``lambda:ListTags``.

The record is written only when the Alias points at one Version and the routing
weights are empty: an instant Promote, the Step that reaches 100%, a Demote
(including the automatic Demote a gradual Promote performs), and a Release that
moves ``live``. A partial Step does not write. ``release --no-promote`` does not
write. The next Live move replaces both values. This is the last move, not a
history.

If the tag call fails, the failure is reported and the Alias move is not undone.

The tags are written only after one more ``GetAlias``. That write happens only
when the read still shows the one Version this command set and the routing
weights are empty. Removing ``lambwright:actor`` is part of the same write, and
it follows that read. If ``live`` has moved, the tags are left unchanged and the
miss is reported. That read does not choose a ``RevisionId`` for a later alias
write (:doc:`0012-alias-writes-send-the-revision-id-they-read`). A move that
lands between the read and ``TagResource`` can still leave the tags naming the
Version this command set. ``show`` then hides the record, because the ARN no
longer matches ``live``.

``show`` reads the tags in its startup snapshot. It shows the time and the caller
only when ``lambwright:live`` names the Version on screen and that Version is
``live``. When ``lambwright:actor`` is absent, it shows the time and no caller.
The time uses the same UTC/local display as the Version's published time. A
record that does not parse is ignored. A missing ``lambda:ListTags`` permission
is an absent record, not a failed command.

The published time is the Version's ``LastModified``. It is when the Release
created the Version. It is not this record.

Terraform
---------

The Function's ``ignore_changes`` lists the two keys exactly. A prefix does not
work. The module must ignore the keys before lambwright writes them, or the next
apply deletes the record.

.. code-block:: hcl

   ignore_changes = [
     tags["lambwright:live"],
     tags["lambwright:actor"],
   ]

**Considered:** one tag whose value holds the Version, the time, and the caller
(it does not fit); the Alias description (it is not a tag, and a person can edit
it); Parameter Store (Terraform would not delete it, and it is a second store for
one fact); CloudTrail (it may be off, it expires, and it is not a field on the
Function); recording every partial Step (that overwrites the previous Version's
time while that Version is still the primary); leaving both tags unchanged on an
automatic Demote (the record would still name whoever first shipped the restored
Version, and would say nothing about the Live move that pointed ``live`` back).

**Consequence:** until the first Live move after this ships, ``show`` has a
published time and no Live move. Lambwright owns moving ``live``. A move from the
console, the AWS CLI, or boto3 is an emergency, and :doc:`/overview/ownership`
says so. That move leaves the old record in place; ``show`` hides it because the
ARN no longer matches ``live``, so the screen shows no Live move. Lambwright does
not repair the Alias. The next Live move overwrites the Alias and both tags.
Terraform leaves the Alias where the emergency move put it. During a gradual
Promote the previous Version keeps its old time, and the Version taking traffic
has none until the move reaches 100%. An automatic Demote, and a manual Demote
while ``live`` is split, replaces both tags on the Version the Alias already
points at. The Version number does not change. The time and the caller become
that Demote, and the record no longer says who first left ``live`` on that
Version or when. A partial Step still writes nothing, so the caller who was
shifting traffic is absent either way. The caller ARN names the STS session,
which may be a role rather than a person.
