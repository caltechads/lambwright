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
        subnets: private_subnet_ids
        security_groups: lambda_security_group_ids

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
        vpc:                                   # optional: omit it for no VPC
          subnets: ${terraform.subnets}
          security_groups: ${terraform.security_groups}
        per_environment_overrides:
          prod:
            memory: 512
            environment:                       # merged into the map above
              LOG_LEVEL: WARNING               # replaces LOG_LEVEL; ENVIRONMENT stays

Top-level keys
--------------

.. autopydantic_model:: lambwright.models.config.Config
   :noindex:

See `Names`_ for the rules on ``project``, `Images`_ for ``image``, `Using Terraform
statefile values`_ for ``terraform`` and :doc:`/overview/secrets` for ``secrets``.

Environments
------------

Each key under ``environments:`` is an Environment name, and equals the Terraform
workspace of the same name. An Environment takes:

.. autopydantic_model:: lambwright.models.environments.EnvironmentSpec
   :noindex:

Functions
---------

Each key under ``functions:`` is a Function name, and the Function's AWS Lambda name
is ``<project>-<function>-<environment>`` (see `Names`_). A Function takes:

.. autopydantic_model:: lambwright.models.functions.FunctionConfig
   :noindex:

``per_environment_overrides`` takes the settings below, keyed by Environment name
(this was ``environments:`` in earlier drafts):

.. code-block:: yaml

    functions:
      hello:
        memory: 256
        environment:
          LOG_LEVEL: INFO
          FEATURE_X: "on"
        per_environment_overrides:
          prod:
            memory: 512
            environment:
              LOG_LEVEL: WARNING     # replaces the base value
              FEATURE_X: ~           # removes FEATURE_X for prod

.. autopydantic_model:: lambwright.models.functions.FunctionOverride
   :noindex:

An override **merges** the ``environment`` map into the Function's, key by key: the
override's variables are added to the base ones and replace a base variable of the
same name. A base variable the override does not mention stays. Write ``KEY: ~`` (a
literal null) in the override to remove a variable for that Environment. Every other
setting (``memory``, ``timeout``, ``handler`` and so on) is replaced by the override,
and a setting the override leaves out or sets to null keeps the base value. In the
example above, ``prod`` gets ``memory: 512`` and ``LOG_LEVEL: WARNING``, and no
``FEATURE_X``.

.. versionchanged:: 0.2.0
   An override's ``environment`` used to replace the whole map. It now merges, so a
   base variable that an override used to drop stays unless the override removes it
   with ``KEY: ~``.

Secrets, in the project and in a Function, are written as a ``secrets:`` mapping
(see :doc:`/overview/secrets`):

.. autopydantic_model:: lambwright.models.secrets.SecretsBlock
   :noindex:

.. _vpc-binding:

Running a Function in a VPC
---------------------------

A Function that must reach a private network, such as a database or an internal API,
runs in a VPC. Give it a ``vpc:`` block with two lists, and declare the outputs that
hold them under ``lookups:`` so they can be used as ``${terraform.NAME}``:

.. code-block:: yaml

    terraform:
      statefile: 's3://my-state-bucket/env:/${lambwright.environment}/myapp/app'
      lookups:
        subnets: private_subnet_ids
        security_groups: lambda_security_group_ids

    functions:
      hello:
        handler: myapp.functions.hello.handler
        vpc:
          subnets: ${terraform.subnets}
          security_groups: ${terraform.security_groups}

The block takes exactly these two keys, and both are required; any other key is an
error.

.. autopydantic_model:: lambwright.models.vpc.VpcSettings
   :noindex:

``subnets`` takes 1 to 16 IDs and ``security_groups`` takes 1 to 5 (Lambda's limits).
Each ID is a non-empty string, and no ID may repeat within a list. A literal list is
checked when the file loads; a list filled from a placeholder is checked right after the
placeholder is filled, against the same rules. A ``${terraform.X}`` output used here
must be the whole value and a list (see `Typed placeholders`_). A null output is an
error that names the placeholder, because both lists are required.

.. important::

   Lambwright checks the number of IDs and nothing else about them. It does not check
   that an ID has the right format, that the subnet or the group exists, or that the
   Function's role may use them. Lambda refuses a binding it cannot apply, and Release
   stops there (see the notes on failure below), but lambwright itself does not look.

**The file is the whole truth about the binding.** A Function with no ``vpc:`` block is
not in a VPC. Removing the block unbinds the Function on its next Release, and so does
a binding made by hand in AWS: Release removes it. If you bind a Function by hand, write
the same ``vpc:`` block in the file, or the next Release undoes it. ``lambwright plan``
shows the difference first (see below).

**A Function is bound in every Environment, or in none.** Test and prod stay alike on
purpose. An Environment can change *which* subnets and groups a Function uses, but not
whether it uses any. Because each Environment reads its own Terraform statefile, a
``${terraform.X}`` already gives each Environment its own IDs, so you rarely need an
override. If you hardcode IDs that differ between Environments, override them:

.. code-block:: yaml

    functions:
      hello:
        handler: myapp.functions.hello.handler
        vpc:
          subnets: [subnet-0a1b2c3d, subnet-4e5f6a7b]
          security_groups: [sg-0a1b2c3d]
        per_environment_overrides:
          prod:
            vpc:
              subnets: [subnet-8c9d0e1f, subnet-2a3b4c5d]   # replaces the list above
                                                            # security_groups: unchanged

.. autopydantic_model:: lambwright.models.vpc.VpcOverride
   :noindex:

An override ``vpc`` takes the same two keys, both optional, and is merged into the
Function's block key by key. A list in the override **replaces** the whole list. A key
the override leaves out, or sets to null (written, or from a ``${terraform.X}`` that is
null), keeps the Function's value, so ``vpc: {}`` in an override changes nothing. An
override ``vpc`` on a Function that has no ``vpc:`` block is refused when the file
loads, with a message that says why. The merged block is checked as a whole, so the
limits above apply to what an Environment ends up with.

**What a Release does.** Each Release reads the Function's live binding and compares it
with the file. It prints ``<function_name>: binding vpc``, ``<function_name>: rebinding
vpc`` or ``<function_name>: unbinding vpc`` when the binding changes: from none to
some, from one set of IDs to another, or from some to none. The same IDs in a different
order are no change. A Function that has a ``vpc:`` block gets its binding sent on every
Release, even an unchanged one, and says nothing about it. A Function that was never
bound, and has no block, never has a binding sent.

A Version is published only after Lambda has applied the binding. If Lambda refuses the
binding, or fails to apply it, Release stops before it publishes: no new Version
exists and ``live`` does not move. The error names the Function and ``vpc``.
``$LATEST`` already holds the new Image and may hold the binding that failed. Fix the
cause and run the Release again; it reads the live state afresh and sends the binding
again. ``lambwright plan`` compares ``$LATEST``, not ``live``, so a clean ``plan`` after
a failed Release does not mean the Release can be skipped. The first bind of a Function
is slow, because Lambda creates network interfaces for it (see :doc:`/overview/faq`).

**What ``plan`` shows.** ``lambwright plan`` lists the binding as ``vpc.subnets`` and
``vpc.security_groups`` changes, with sorted lists, when they differ from the live
ones. A Function that was bound by hand, and has no ``vpc:`` block, shows both lists
going to empty, which is the unbinding the next Release performs.

.. note::

   ``Ipv6AllowedForDualStack`` is not exposed. Release sends only the two lists, so a
   value you set by hand on the Function falls back to Lambda's default on the next
   Release of a bound Function, because Release sends the binding every time.

   A published Version keeps the binding it was released with. A Demote moves ``live``
   back to an earlier Version with that Version's old binding, and does not re-apply
   it to ``$LATEST``. The next Release decides again from the file.

What the network needs is not lambwright's to provide: see :doc:`/overview/ownership`.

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

The ``terraform:`` block takes:

.. autopydantic_model:: lambwright.models.terraform.TerraformConfig
   :noindex:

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
  accepted only as the **whole value** of a setting that can hold it; see `Typed
  placeholders`_.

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

Where a placeholder is replaced
    Only in the values of a Function's settings and of its overrides, in ``image``,
    in ``terraform.statefile`` and ``env_files`` paths (``${lambwright.*}`` only), and
    in a Secret's KMS key. Never in a mapping key, and never in ``project`` or an
    Environment's ``profile`` or ``region``. Replacement is a single pass: a substituted value is never
    expanded again, so an ``${env.X}`` value such as ``Hello ${name}`` is kept as
    written, and there is no escape syntax.

Typed placeholders
------------------

A Function setting is validated when the file loads. A literal is checked at once, so
``memory: 99999`` fails as soon as the file is read. A value that holds a placeholder
cannot be checked until the placeholder has a value, so it is checked after the
placeholders are filled, against the same rules. A placeholder can stand in for a
typed value (a number or a map) in every Function setting and in
``per_environment_overrides``: ``description``, ``handler``, ``memory``, ``timeout``,
``ephemeral_storage``, the ``environment`` map as a whole and each of its values, and
the ``subnets`` and ``security_groups`` lists of ``vpc`` (see `Running a Function in a
VPC`_).

What a placeholder produces:

- A ``${terraform.X}`` that is the **whole value** (the entire YAML value is exactly
  that one placeholder) may be a list, a map or null where the field's type accepts it,
  for example ``environment: ${terraform.env_map}``.
- Every other placeholder produces text: a string, number or boolean Terraform output,
  every ``${env.X}``, every ``${lambwright.X}``, and any placeholder with other text
  around it. Text is then converted to the field's type (``"256"`` becomes ``256``).
  The conversion is generous: ``"256.0"`` is accepted for an integer.
- A list or map output used inside longer text is an error that names the output.
- An element of a list must be a single value. A list or map placeholder inside a
  list is an error and is never spliced in.
- A string, number or boolean inside a Terraform list or map becomes text in the same
  way, so ``{"PORT": 5432}`` is a valid ``environment`` map. A null inside a list or
  map from Terraform is an error that names the output and the key or position.
- A **null** output means "not set", the same as leaving the key out, for a Function
  setting. A setting with a default uses it; a required one (``handler``) is an error
  that names the placeholder and the output; in an override it means no override. A
  Terraform null that fills one variable of an ``environment`` map is an error, in the
  base and in an override; only a literal ``KEY: ~`` in an override removes a
  variable. A null in a Secret's ``kms_key_arn`` or ``default_kms_key_arn`` is always
  an error.
- The value must be exactly one placeholder: a block scalar (``|``) ends in a newline,
  so it is text. In YAML, a flow list or map that contains ``${`` must be quoted
  (``["${terraform.a}", sg-1]``), because the unquoted form is not valid YAML.

``${env.*}`` and ``${lambwright.*}`` are always text, so a list or a map can come only
from Terraform.

The order is fixed: fill the placeholders of the base and of the override, merge the
two, add the injected Secrets, then check for a name clash. A Secret never silently
overwrites a variable, including one that came from a Terraform map.

Load-time refusals
^^^^^^^^^^^^^^^^^^

Some values are needed before the Terraform state can be read, so they must be literal
(or use ``${lambwright.*}`` only). The file is refused when it loads, with a message
that names the field and says why, when a placeholder appears in:

- ``project``, and every mapping key (a Function name, an ``environment`` variable
  name, a Secret key, a ``lookups`` name and so on);
- ``environments.*``: ``profile`` and ``region`` take no ``${terraform.*}``, and
  ``env_files`` paths take ``${lambwright.*}`` only;
- the ``terraform:`` block: ``statefile`` takes ``${lambwright.*}`` only; ``profile``
  and ``region`` take no ``${terraform.*}``; and a Function's ``env_files`` paths take
  ``${lambwright.*}`` only.

A Secret's ``kms_key_arn`` and ``default_kms_key_arn`` still take ``${terraform.X}``,
as text.

Validation errors
^^^^^^^^^^^^^^^^^

A value that fails validation is reported as one line per field. It names the field
path, what was wrong and the placeholder that filled it, for example
``functions.hello.memory: expected an integer, got text, from ${env.MEMORY}``. When the
placeholder is in an override, the path says so
(``functions.hello.per_environment_overrides.prod.memory``). No value is printed,
whether resolved or literal, because an ``${env.X}`` value may be a secret.

Images
------

``image`` must be
``<12-digit account>.dkr.ecr.<region>.amazonaws.com[.cn]/<repository>:<tag>``.
The image takes text placeholders only: ``${env.*}`` from the Environment's Env files,
a string, number or boolean ``${terraform.*}`` output, and every ``${lambwright.*}``
except ``${lambwright.function}``, since the image is shared by every Function. A
list, map or null output is an error.

Releases use tags, not digests, because tags are human-readable, while digests
are not. Loading the file rejects an image with no tag or with the tag
``latest``. The Preflight tag check in ``plan`` and ``release`` rejects a
digest, an untagged reference, a non-ECR host, or a tag not found in ECR;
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
