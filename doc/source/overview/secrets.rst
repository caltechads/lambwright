Secrets and Env Files
=====================

A **Secret** is a SecureString in SSM Parameter Store that lambwright writes and a
Function reads. It never appears in Terraform code or state, or in a Function's
configuration. An **Env file** is a local, git-ignored ``KEY=value`` file that holds the
values. This page describes how both are declared in ``lambwright.yml`` and what the
commands do. See ADR 0003 (pinning) and ADR 0005 (scope, key, Env files).

Example
-------

.. code-block:: yaml

    project: myapp
    terraform:
      statefile: 's3://my-state-bucket/env:/${lambwright.environment}/myapp/app'
      lookups:
        kms_key_arn: kms_key_arn
        other_key_arn: other_key_arn
    environments:
      test:
        profile: sso-ads-test
        region: us-west-2
        env_files: [../common/.env.test, .env.test]   # later files override earlier ones
    secrets:                                          # project scope
      default_kms_key_arn: ${terraform.kms_key_arn}   # required
      DB_PASSWORD: ${env.DB_PASSWORD}
      LEGACY_TOKEN: {value: ${env.LEGACY_TOKEN}, kms_key_arn: ${terraform.other_key_arn}}
    functions:
      hello:
        env_files: [.env.hello.${lambwright.environment}]   # added after the Environment's
        secrets:                                      # Function scope
          API_KEY: ${env.API_KEY}                     # may also set default_kms_key_arn

Declaring Secrets
-----------------

- A ``secrets:`` section sits at the top of the file (project scope) or under a Function
  (Function scope). Each one needs ``default_kms_key_arn`` and at least one Secret. A
  Function's section may leave the default out and inherit the project's.
- A Secret's name matches ``[A-Z][A-Z0-9_]*``. Its value must be exactly one
  ``${env.NAME}`` reference; a literal value is a configuration error (exit 2).
- A per-Secret ``kms_key_arn`` overrides the section's ``default_kms_key_arn``, which
  overrides the project's. The most specific wins.
- The KMS key may use ``${terraform.X}`` and ``${lambwright.*}``, but not ``${env.*}``. A
  project-scope key cannot use ``${lambwright.function}``.
- ``per_environment_overrides`` does not accept ``env_files`` or ``secrets``.
- A Function's ``environment:`` may not use the name of a Secret that applies to it.

Paths and injection
-------------------

- Project scope: ``/<project>/<environment>/<KEY>``, shared by every Function.
- Function scope: ``/<project>/<environment>/<function>/<KEY>``.

Each Secret that applies to a Function is added to its environment as
``NAME: ssm:<path>``, where NAME is the last part of the path. A Function's own Secret
wins over a project Secret with the same key.

Pinning at Release
------------------

A Release replaces each ``ssm:<path>`` value with ``ssm:<path>:<n>``, the parameter's
current version, before any mutating Lambda call. A parameter that does not exist
refuses the Release. A value already written as ``ssm:<path>:<n>`` is not pinned again,
and a Function's own ``ssm:`` references under ``environment:`` are pinned too. Each
Version therefore keeps the Secret values it was released with, and rotating a Secret
needs a Release. How the running Function resolves a pinned reference is the cookiecutter
project's concern, not lambwright's.

Env file layering
-----------------

- The Environment's ``env_files`` come first, then the Function's. Later files override
  earlier ones, so the Function's files win. A string is shorthand for a one-item list.
- A relative path resolves against the directory of ``lambwright.yml``.
- ``${lambwright.*}`` and the bare ``${environment}`` and ``${version}`` are replaced
  inside a path. ``${env.*}`` and ``${terraform.*}`` are not.
- A listed file that does not exist is an error that names the path. A ``${env.X}`` with
  no value is an error that names the key.
- There is no ``--env-file`` option: the files come from the configuration.

Limits
^^^^^^

- A project Secret is one shared parameter, so its value comes from the Environment's
  ``env_files`` only. A Function Secret takes its value from that Function's layered values.
- An Environment-level ``env_files`` path that uses ``${lambwright.function}`` fails for
  project Secrets and for ``${env.X}`` in ``image``. ADR 0005 does not describe this.
- ``promote``, ``demote``, ``status`` and the other commands load the Env files too, so
  they must exist where the command runs. A rollback on a machine that lacks the
  git-ignored Env file exits 2.

Commands
--------

.. code-block:: bash

    lambwright secrets create test
    lambwright secrets update test --function hello
    lambwright secrets diff test
    lambwright secrets show test
    lambwright secrets delete test
    lambwright secrets sync test --function hello --output .env.hello.recovered

All take an Environment and ``--config`` (default ``lambwright.yml``). All but ``sync`` take
``--function`` (repeatable). ``--function`` selects Functions, and the project Secrets those
Functions use are always included; with none, they act on the project scope and every
Function.
Exit codes: 2 for a configuration error, 1 for a failure.

- ``create`` writes parameters that do not exist. It fails if one exists with a different
  value; an identical existing value is skipped.
- ``update`` overwrites changed values and fails if a parameter is missing.
- Both skip unchanged values, validate everything before the first write, and pass the
  explicit KMS key (``KeyId``) on every write.
- ``show`` lists each Secret's scope, path and stored version. ``diff`` prints ``new``,
  ``changed`` or ``same``. Neither prints a value.
- ``delete`` removes the parameters; a missing one is skipped.

  .. warning::

     ``secrets delete ENV --function NAME`` also deletes the shared project parameters
     that Function uses, and other Functions may still use them. Run ``secrets diff`` or
     ``show`` first to see the paths.

- ``sync`` needs ``--function`` and ``--output``. It reads the live Version's environment
  and each pinned parameter version, and writes ``NAME=value`` lines to ``--output`` with
  mode 0600. Only the SSM-backed variables are written. An existing file is kept as
  ``<output>.bak``. It never overwrites a listed Env file, and rejects a value that
  contains a newline.
- Only ``lambwright secrets`` stops with "no secrets defined" when the file has none.
  Every other command works without a ``secrets:`` section.

Redaction
---------

The value of every ``${env.X}`` key the configuration references is shown as ``***`` in
all output, including errors and ``--verbose`` tracebacks. A referenced value is masked
however short it is, so a secret of ``1`` masks every ``1`` in the output. A value in an
Env file for a key the configuration does not reference is not masked.

IAM permissions
---------------

Every read uses ``WithDecryption``, and every command reads before it acts (``create``,
``update`` and ``delete`` read the existing value first), so every ``lambwright secrets``
command, and the pinning in ``release``, needs ``ssm:GetParameters`` and ``kms:Decrypt``
on the key. In addition:

- ``create`` and ``update`` need ``ssm:PutParameter`` and, on the KMS key,
  ``kms:Encrypt`` and ``kms:GenerateDataKey``.
- ``delete`` needs ``ssm:DeleteParameter``.
- ``show``, ``diff`` and ``sync`` need nothing more.
