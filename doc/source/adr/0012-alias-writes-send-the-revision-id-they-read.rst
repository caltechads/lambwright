ADR 0012: Alias writes send the RevisionId they read
====================================================

Status: accepted. It depends on :doc:`0004-alias-moved-by-lambwright-instant-or-gradual`
(lambwright is what moves ``live``) and on :doc:`0010-gradual-promote-reads-alias-alarms-and-demotes`
(a gradual Promote Demotes when an alarm fires or a Step fails).

Decision
--------

Every ``UpdateAlias`` sends the ``RevisionId`` of the read or write this command is
still acting on.

An instant Promote, a manual Demote, and the first Step of a gradual Promote send
the ``RevisionId`` from the ``GetAlias`` that chose the current Version. Each later
Step, and the automatic Demote, sends the ``RevisionId`` returned by the last
``UpdateAlias`` this command applied. The command does not read a fresh
``RevisionId`` before those writes. A fresh read would adopt someone else's move
and then overwrite it.

A Release reads the Alias before it updates the code and keeps that Version and
its ``RevisionId``. The Promote at the end of that Release sends that
``RevisionId`` and does not read another. ``--expect-live`` is checked on that
same read. A move made while the image is publishing fails the alias write. The
published Version stays, and ``live`` is left where the other move put it.

Lambda returns ``PreconditionFailedException`` when the ``RevisionId`` is no longer
current, and leaves the Alias as it is. Lambwright raises ``ConflictError`` (exit
4) and does not Demote. An automatic Demote whose own write is rejected is the
same conflict: it does not retry against the new revision.

A command that dies holds nothing. The next Promote or Demote reads the Alias as
it is and writes. A gradual Promote left in the middle of its Steps is moved by
that next write.

There is no lease and no lock tag. Botocraft's alias update already sends
``RevisionId`` when the model carries one.

**Considered:** a DynamoDB lease refreshed each Step and stolen when it expires
(a new table, and the lease has to outlast the Step interval); a tag as a lock
(``TagResource`` is last-writer-wins, and a tag does not expire); refusing to
start while ``live`` has routing weights (a crashed Promote would stay refused).

**Consequence:** two commands can both be running during a Step wait. The write
that still holds the old ``RevisionId`` fails, and that command does not Demote.
The write that read the Alias after the other write succeeds, and the first
command stops when its next write is rejected. The Live-move tags are written
only when a following read still shows the Version this command set, as
:doc:`0011-live-move-recorded-on-the-function` describes. This rule does not
cover ``TagResource``.
