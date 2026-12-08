ADR 0003: Secrets are written by lambwright and pinned per Version
==================================================================

``lambwright secrets`` writes SSM SecureStrings from an env file, encrypted with a KMS key
named in the config (amended by :doc:`0005-secret-scope-kms-key-and-layered-env-files`:
not found by alias, and Secrets can be scoped to one Function). The YAML declares
``ssm:<path>``; a Release resolves the parameter's current version and stores
``ssm:<path>:<n>`` on the new Version. No Secret reaches Terraform code or state.

**Considered:** Terraform creates parameters (values in state); unpinned pointers (a Demote
restores old code but not old secrets).

**Consequence:** a Demote restores the old Secret values with the old code; rotating a
Secret needs a Release. Values are hidden in all output.
