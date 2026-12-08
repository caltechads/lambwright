ADR 0001: Lambwright copies and adapts strataforge's shape
==========================================================

Lambwright starts from strataforge's structure (``models/``, ``services/``, ``cli/``,
config loader, interpolation, Statefile lookups, secrets, plan and release flow) with the
AgentCore gateway layer replaced by Lambda through botocraft. Strataforge is still a work
in progress, so it is a guide to shape, not a source of completed behavior; where it is
unfinished lambwright specifies its own.

**Considered:** extract a shared core now (blocks lambwright on refactoring strataforge);
depend on strataforge as a library (ties the config schema to its AgentCore models).

**Consequence:** fixes to generic logic are ported by hand until a shared core is
extracted, after both tools are stable.
