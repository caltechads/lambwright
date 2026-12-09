ADR 0005: Secret scope, explicit KMS key, and layered Env files
================================================================

Status: accepted in the design session; implemented in 0.2.0 (unreleased). It amends ADR 0003
(the KMS key is named in the config, not found by alias) and settles the spec's
open item on the Env file's naming and location. Placeholders are defined in
:doc:`0006-declared-terraform-lookups-and-lambwright-replacements`.

Decision
--------

**Scope.** A Secret is declared at one of two scopes:

- project scope, ``secrets:`` at the top of ``lambwright.yml``, stored at
  ``/<project>/<environment>/<KEY>`` and available to every Function;
- Function scope, ``functions.<name>.secrets:``, stored at
  ``/<project>/<environment>/<function>/<KEY>``.

Two Functions can therefore hold different values under the same key. If a Function
has a project Secret and a Function Secret with the same key, the Function Secret wins
for that Function.

**Injection.** Every Secret that applies to a Function (its own and the project's) is
injected into that Function's environment automatically. The variable is named by the
last part of the Secret's path, which is its key, and holds ``ssm:<path>``. A Release
pins it to ``ssm:<path>:<n>`` as in ADR 0003. A Secret is therefore named once, under
``secrets:``, and never again under ``environment:``. It is an error for a Function's
``environment:`` to declare a variable with the name of a Secret that applies to it. An
explicit ``ssm:<path>`` under ``environment:`` still works for a parameter that lambwright
does not write.

**KMS key.** Every Secret is a SecureString. The key is named in the config, normally as
a Terraform value (ADR 0006)::

    secrets:
      default_kms_key_arn: ${terraform.kms_key_arn}   # required
      DB_PASSWORD: ${env.DB_PASSWORD}
      LEGACY_TOKEN: {value: ${env.LEGACY_TOKEN}, kms_key_arn: ${terraform.other_key_arn}}

``default_kms_key_arn`` may be set under ``functions.<name>.secrets`` to override the
project default for that Function, and ``kms_key_arn`` on one Secret overrides both. The
most specific one wins. Secret names match ``[A-Z][A-Z0-9_]*``, so ``default_kms_key_arn``
and ``kms_key_arn`` cannot collide with one. Lambwright passes ``KeyId`` on every write,
create and update, so a key change takes effect on the next write and never depends on
what an overwrite does when ``KeyId`` is omitted.

**Validation.** Every ``secrets:`` section is validated when the config loads, by
``validate``, ``plan``, ``release`` and the ``secrets`` commands, and lambwright stops
with a configuration error (exit code 2) when:

- a ``secrets:`` section defines no Secrets;
- a Secret has no key: ``default_kms_key_arn`` is missing at project scope, and a
  Function-scope section has neither its own default nor the project's;
- a Secret value is not a single ``${env.NAME}`` reference;
- a Secret name is not ``[A-Z][A-Z0-9_]*``;
- a Function's ``environment:`` collides with an injected Secret.

``lambwright secrets`` stops with a configuration error when the config defines no
Secrets anywhere. A config with no ``secrets:`` section at all is valid for every other
command.

**Env files.** Each Environment names its Env files explicitly::

    environments:
      test:
        profile: sso-ads-test
        region: us-west-2
        env_files: [../common/.env.test, .env.test]

A Function may add ``env_files:``. Its files follow the Environment's. For a Function
the files are merged in list order and a later file overrides an earlier one, so the
project-specific file goes last. A string is shorthand for a one-item list.

- Relative paths resolve against the directory holding ``lambwright.yml``.
- A listed file that does not exist is an error.
- ``${env.X}`` with no value in any file is an error that names the key.
- ``${lambwright.project}``, ``${lambwright.environment}`` and ``${lambwright.function}``
  (and the bare ``${environment}``) are replaced inside an ``env_files`` path.
  ``${env.*}`` and ``${terraform.*}`` are not, because the paths are needed before either
  is available.
- ``env_files`` is required for an Environment that uses ``${env.*}`` or ``secrets:``.

**Loading order.** ``env_files`` and ``default_kms_key_arn`` for the chosen Environment
are read from the raw YAML before any replacement, because ``${env.*}`` needs the files.
``${env.*}`` inside a ``secrets:`` entry is not replaced when the config loads. It is
resolved only when ``secrets create`` or ``secrets update`` writes the value, so the
value is not held in the loaded config that ``plan`` and ``validate`` print from.

**Commands.** ``secrets create``, ``update``, ``show``, ``diff`` and ``delete`` take
``--function``. With no flag they act on every Function and the project scope, and
output labels each Secret by scope. ``diff`` and ``plan`` may name the file that
supplied a key and never print a value. ``secrets sync`` rebuilds an Env file from the
parameter versions pinned on the live Version. With layered files it has no single file
to write, so it writes the one file named by ``--output`` and never overwrites a listed
Env file.

Considered
----------

- **deployfish's string form** (``NAME:secure:<arn>=${env.NAME}``): familiar, but it
  cannot be checked by ``lambwright schema`` and cannot carry a scope.
- **One namespace for the whole project:** simpler, but two Functions cannot hold
  different values under the same key.
- **Finding the key by alias** ``alias/<project>-<environment>`` (ADR 0003): implicit,
  and it breaks when the Terraform key is named differently or shared across projects.
- **Naming a Secret again under ``environment:``:** the name can disagree with the path,
  and the same name is typed twice.
- **An implicit default Env file** such as ``.env.<environment>``: it hides which files
  a Release read.

Consequences
------------

- A Function's role needs ``ssm:GetParameter`` on its own prefix and the project
  prefix, and ``kms:Decrypt`` on each key it uses. That is Terraform in the cookiecutter
  project. Separate prefixes make a narrow policy per Function possible.
- ADR 0003's guarantees hold per Function: a Demote restores that Function's old Secret
  values with its old code, and rotating a Secret needs a Release.
- A Function's environment variables are the union of its ``environment:`` and the
  injected Secrets, so a reader of ``environment:`` alone does not see every variable.
  ``plan`` lists the injected ones.
- Botocraft already supports this: ``ParameterManager.create`` and ``update`` take
  ``KeyId``, and ``Parameter.Type`` accepts ``SecureString``. No botocraft change is
  needed. ``GetParameter`` does not return the key, so ``show`` and ``diff`` compare
  values and not the key that encrypted them.
- Not yet verified against AWS: what ``put_parameter`` with ``Overwrite`` and no
  ``KeyId`` does to an existing SecureString's key. The decision above avoids relying
  on it.
