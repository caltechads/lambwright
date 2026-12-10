The Project File: lambwright.yml
================================

``lambwright.yml`` describes the project itself: its Functions, Environments and
Secrets. The ``--config`` option of each command names it (default
``lambwright.yml``). ``lambwright schema`` prints its JSON Schema. See
:doc:`/overview/ownership` for what Terraform owns and what lambwright owns, and
:doc:`/overview/configuration` for the settings of the ``lambwright`` command line
tool itself.

A complete example
------------------

Every section below is described in turn. This file uses all of them, so keep it
open as a reference for how the pieces fit together.

.. code-block:: yaml

    project: myapp
    image: ${terraform.ecr_repo_url}:${lambwright.version}

    terraform:
      statefile: 's3://my-state-bucket/env:/${lambwright.environment}/myapp/app'
      profile: sso-ads-prod
      region: us-west-2
      lookups:
        ecr_repo_url: ecr_repository_url
        kms_key_arn: kms_key_arn

    environments:
      test:
        profile: sso-ads-test
        region: us-west-2
        env_files: [.env.test]
      prod:
        profile: sso-ads-prod
        region: us-west-2
        env_files: [.env.prod]

    secrets:                                   # project scope: shared by every Function
      default_kms_key_arn: ${terraform.kms_key_arn}
      DB_PASSWORD: ${env.DB_PASSWORD}

    functions:
      hello:
        description: Say hello
        handler: myapp.functions.hello.handler
        memory: 256
        timeout: 30
        ephemeral_storage: 512
        environment:
          ENVIRONMENT: ${lambwright.environment}
          LOG_LEVEL: INFO
        env_files: [".env.hello.${lambwright.environment}"]
        secrets:                               # Function scope
          API_KEY: ${env.API_KEY}
        per_environment_overrides:
          prod:
            memory: 512
            environment:
              LOG_LEVEL: WARNING

Top-level keys
--------------

``project``
    The project name. See `Names`_ for its rules. Required.

``image``
    The container Image every Function runs, with a tag. See `Images`_. Replacements
    such as ``${lambwright.version}`` work in it. Required.

``terraform``
    Optional. Names a Terraform statefile whose outputs the file may use. See
    `Using Terraform statefile values`_.

``environments``
    The Environments the project is released to, keyed by Environment name. Required.
    See `Environments`_.

``secrets``
    Optional. The Secrets shared by every Function. See :doc:`/overview/secrets`.

``functions``
    The Functions, keyed by Function name. Required. See `Functions`_.

Environments
------------

Each key under ``environments:`` is an Environment name, and equals the Terraform
workspace of the same name. An Environment takes:

``profile``
    The AWS profile for this Environment. Required.

``region``
    The AWS region. Default ``us-west-2``.

``env_files``
    Env files applied to every Function in this Environment, later files overriding
    earlier ones. A single string is the same as a one-item list. See
    :doc:`/overview/secrets`.

Functions
---------

Each key under ``functions:`` is a Function name, and the Function's AWS Lambda name
is ``<project>-<function>-<environment>`` (see `Names`_). A Function takes:

``description``
    Default: the Function name.

``handler``
    The Lambda handler, as the full dotted path (``myapp.functions.hello.handler``).
    Required: each Function names its own, so one Image can hold several packages.

``memory``
    In MB, 128 to 10240. Default 256.

``timeout``
    In seconds, 1 to 900. Default 30.

``ephemeral_storage``
    In MB, 512 to 10240. Default 512.

``environment``
    Environment variables of the Function: a mapping of strings. A name that is also
    the name of a Secret that applies to the Function is an error.

``env_files``
    Env files added after the Environment's, for this Function alone.

``secrets``
    Secrets for this Function alone. See :doc:`/overview/secrets`.

``per_environment_overrides``
    Settings that differ for one Environment, keyed by Environment name (this was
    ``environments:`` in earlier drafts):

    .. code-block:: yaml

        functions:
          hello:
            memory: 256
            per_environment_overrides:
              prod:
                memory: 512

    It takes only Function settings such as ``memory``, ``timeout`` and
    ``environment``. It does not accept ``env_files`` or ``secrets``.

Names
-----

The project name must be at most 20 characters: lowercase letters and digits in
hyphen-separated words (``my-app``). The reason for this is that we will name each
function in AWS like so: ``<project>-<function>-<environment>``. Function names can
be no longer than 64 characters, so the project name is capped to leave a Function
name at least 36 characters with a 6-character Environment name. We cap the project
name at 20 characters because that is hard to change, while the Function and
Environment names are easy to change.

The project, Function and Environment names together, with their separating hyphens,
can be no longer than 64 characters, and may use only letters, digits, hyphens and
underscores; that is the AWS Lambda function name format.

If the resulting name is longer than 64 characters, or contains other characters,
Lambwright stops with exit 2 before any AWS call, and ``lambwright validate`` reports
every Function that breaks the rule. When a name rule fails, ``validate`` reports the
name problems first; its other config checks run once the names are fixed.

Using Terraform statefile values
--------------------------------

If you've built your infrastructure with Terraform, you can use values from the
Terraform statefile in your ``lambwright.yml`` file. This is useful to keep your
``lambwright`` produced configuration in AWS in sync with your Terraform code.

To do this, we add a ``terraform:`` block to the ``lambwright.yml`` file. The
``terraform:`` block names one Terraform statefile and declares which of its
outputs the ``lambwright.yml`` file may reference. This is so that if you have an
enormous set of outputs in your Terraform statefile, you can declare only the ones
you want to use in your ``lambwright.yml`` file. This helps to prevent you from using
the wrong outputs.

.. code-block:: yaml

    terraform:
      statefile: 's3://my-state-bucket/env:/${lambwright.environment}/myapp/app'
      profile: sso-ads-prod       # optional: credentials for the state bucket
      region: us-west-2           # optional
      lookups:                    # name used in ${terraform.NAME}: output name in the state
        ecr_repo_url: ecr_repository_url
        kms_key_arn: kms_key_arn

    image: ${terraform.ecr_repo_url}:${lambwright.version}

- ``statefile`` is an ``s3://bucket/key`` URL. Lambwright does not derive the
  path; write it out. Replacements such as ``${lambwright.environment}`` work in
  it -- this is important for identifying the correct path to the terraform
  workspace statefile.
- ``profile`` and ``region`` apply only to reading the state. With neither, the
  default credential chain is used.
- Use a value as ``${terraform.NAME}``. Only names declared under ``lookups:``
  resolve; an undeclared name is an error that lists the declared ones.
  ``${lookup.X}`` is not a namespace.
- The state is read once, and only when a ``${terraform.NAME}`` is used. A
  configuration with no such placeholder needs no S3 access.
- A sensitive output is printed as ``***`` in every message.
- A string, number or boolean output is used as text. A list, map or null output is
  an error for now, because no Function setting takes one yet.

.. note::

   **Planned.** Settings that take lists, such as VPC subnet and security group IDs,
   will accept a list output when the placeholder is the whole value of the setting:
   any output that fits the setting's type will be accepted, as deployfish does.
   Inside a longer text a list or map will stay an error.

Lambwright reads the state and never writes it.

Replacements
------------

The ``lambwright.yml`` file can use replacements for values that can only be
determined at runtime, not at the time the file is written. These replacements are
called "placeholders" and are denoted by ``${source.NAME}``. The placeholders are
replaced with the values when the file is read. There are three sources of
placeholders:

- ``${env.X}`` (values from the Env files named by ``env_files``)
- ``${terraform.NAME}`` (values from the Terraform statefile)
- ``${lambwright.X}`` (values from the ``lambwright.yml`` file itself)

Environment files
    Environment values are loaded from the files named by ``env_files``. These files
    are UTF-8 ``KEY=value`` lines with no quoting (quotes become part of the value),
    and they are read only when a value is needed: for ``${env.X}`` in ``image`` or a
    Function's settings, and by ``secrets create``, ``update`` and ``diff`` for Secret
    values (see :doc:`/overview/secrets`).

Terraform statefile
    The Terraform statefile is read once, and only when a ``${terraform.NAME}`` is
    used. The ``NAME`` in this case is the left hand side of the ``lookups:`` mapping
    in the ``terraform:`` block.

The ``lambwright.yml`` file itself
    The file can use placeholders for values that are not known at the time it is
    written. These placeholders are:

    - ``${lambwright.project}``: the project name
    - ``${lambwright.environment}`` or ``${environment}``: the current environment
      name, passed as an argument to the command
    - ``${lambwright.version}`` or ``${version}``: the version from
      ``pyproject.toml``
    - ``${lambwright.function}``: the name of the current function

    Notes:

    - ``${lambwright.function}`` is only valid inside a Function's section; it is an
      error elsewhere.
    - An unknown ``${lambwright.x}`` is an error that lists the known names.

Images
------

``image`` must be
``<12-digit account>.dkr.ecr.<region>.amazonaws.com[.cn]/<repository>:<tag>``.
Releases use tags, not digests (ADR 0007). Loading the file rejects an image with no
tag or with the tag ``latest``. The Preflight tag check in ``plan`` and ``release``
rejects a digest, an untagged reference, a non-ECR host, or a tag not found in ECR;
``validate`` does not check the ECR format.

.. important::

   **Use immutable tags in the ECR repository.** A Release names an Image by its tag,
   so the Image only stays the one you reviewed while the tag cannot be moved. Set
   ``image_tag_mutability = "IMMUTABLE"`` on the repository (Terraform
   ``aws_ecr_repository``). If the tag can be moved, someone can push a different Image
   under a tag you already released, and the next Release of that tag runs code nobody
   reviewed. Lambwright does not check this and does not warn about a mutable
   repository, so if the repository is your own, setting this is up to you. Immutable
   tags are also the better security practice: AWS Security Hub reports an ECR
   repository with mutable tags as a finding.
