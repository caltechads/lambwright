ADR 0002: Terraform owns a Function's existence only; lambwright owns its configuration
=======================================================================================

Terraform creates a placeholder Function (the Shell) and its ``live`` Alias, and ignores
everything about it afterwards: image, command, memory, timeout, ephemeral storage,
environment. Lambwright owns all configuration in ``lambwright.yml`` and publishes each
Version with the complete set.

**Considered:** Terraform sets memory and timeout (two places, and a Terraform-only change
affects ``$LATEST`` but not the Alias until a Version is published); lambwright creates the
Function (Triggers in Terraform fail on first apply until lambwright has run).

**Consequence:** this confuses people, so lambwright's docs explain it prominently
(``doc/source/overview/ownership.rst``). The Function names exist in Terraform and in
``lambwright.yml``, and ``validate`` and ``plan`` check they agree.
