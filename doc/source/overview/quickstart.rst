Quickstart Guide
================

A first Release:

- Write your code in a container image
- Publish the image to AWS Elastic Container Registry (ECR)
- Write ``lambwright.yml``
- Check it with ``lambwright validate test``
- Look at the plan with ``lambwright plan test``
- Then publish a Version with ``lambwright release test``.
- Move ``live`` to the new Version with ``lambwright promote test``.

Prerequisites
-------------

- Python 3.11 or later. Install ``lambwright`` with the :doc:`/overview/installation` instructions.
- An AWS profile that can reach the account holding the Functions.
- Each Function and its ``live`` Alias already exist. Lambwright does not create them. See :doc:`/overview/ownership`.
- ``pyproject.toml`` in the project root. ``project.version`` is the image tag a Release sends.

The Project File
----------------

``lambwright.yml`` sits next to the code. This one Function, in ``test``, is enough to start. The image is one container in ECR, shared by every Function. ``handler`` selects which command that Function runs.

.. code-block:: yaml

    project: myapp
    image: ${terraform.ecr_repo_url}:${lambwright.version}

    terraform:
      statefile: 's3://example-terraform-state/env:/${lambwright.environment}/myapp/app'
      profile: example-prod
      region: us-west-2
      lookups:
        # Name the state outputs this file uses.
        ecr_repo_url: ecr_repository_url
        kms_key_arn: kms_key_arn

    environments:
      test:
        profile: example-test
        region: us-west-2
        env_files: [.env.test]

    secrets:
      default_kms_key_arn: ${terraform.kms_key_arn}
      DB_PASSWORD: ${env.DB_PASSWORD}

    functions:
      hello:
        description: Say hello
        memory: 256
        timeout: 30
        handler: myapp.functions.hello.handler
        secrets:
          API_KEY: ${env.API_KEY}
        environment:
          FUNCTION: ${lambwright.function}

Put the ``${env.X}`` values in ``.env.test`` and keep that file out of git.
Each line is ``KEY=value`` with no quoting. The :doc:`/overview/project_file`
page has the rest of the file: more Environments, a VPC binding, and
per-environment overrides. :doc:`/overview/secrets` covers how Secrets are
stored.

``--config`` on each command names this file. The default is ``lambwright.yml``.

Tool Settings
-------------

You do not need a settings file to release. Output, color and logging live in
TOML, separate from ``lambwright.yml``:

- ``/etc/lambwright.toml``
- ``~/.lambwright.toml``
- ``./.lambwright.toml`` in the current directory
- the path in ``--config-file`` or ``LAMBWRIGHT_CONFIG_FILE``

See :doc:`/overview/configuration`.

Check, Plan, Release
--------------------

Run these from the directory that holds ``lambwright.yml`` and
``pyproject.toml``. ``test`` is the Environment name from the file.

.. code-block:: bash

    lambwright validate test
    lambwright secrets create test
    lambwright plan test
    lambwright release test

``validate`` resolves every placeholder for that Environment and prints each
problem as ``error`` or ``warning``, or ``ok``. It exits 2 on any error. When
the file uses ``${terraform.X}``, it reads the statefile, so AWS access is
required.

``secrets create`` writes Parameter Store parameters that do not exist yet, and
refuses if an existing value differs. Skip it when the file declares no
Secrets. Values are not printed.

``plan`` lists changes per Function for memory, timeout, ephemeral storage and
command. An environment variable is listed by key as ``added``, ``removed`` or
``changed``, and its value is ``***``. It runs Preflight: the Shell exists, the
image tag exists in ECR, and no update is in progress. It writes nothing, and
exits 2 if a check fails. The live image cannot be compared. ``plan`` prints
``image: not compared`` and the image a Release would send.

``release`` publishes a Version, waits until it is active, and moves ``live``
onto it. With several Functions it runs in file order and stops at the first
failure. ``--function hello`` (repeatable) limits the run. ``--no-promote``
publishes the Version and leaves ``live`` alone.

Afterward, ``lambwright status test`` prints the live Version, any traffic
split, the image and the published Versions. ``lambwright show test`` opens a
read-only screen when you have a terminal.

Help
----

.. code-block:: bash

    lambwright --help
    lambwright validate --help
    lambwright plan --help
    lambwright release --help
    lambwright promote --help
    lambwright demote --help
    lambwright secrets --help
    lambwright status --help
    lambwright show --help
    lambwright settings --help

After a Release
---------------

``lambwright demote test`` moves ``live`` back to the previous Version.
``--version 6`` names an earlier one. A later Version is refused. ``demote``
reads ``lambwright.yml``. When the file uses ``${terraform.*}``, an expired
session for the state bucket stops the rollback until that session works
again.

To shift traffic instead of moving it all at once:

.. code-block:: bash

    lambwright promote test --function hello --version 7 --steps 10,50,100

``release`` accepts ``--steps`` too. Read :doc:`/overview/alias_alarms` before
you rely on a gradual Promote. The alarms belong to Terraform. Lambwright only
reads them.

Next Steps
----------

:doc:`/overview/usage` is the command reference, including exit codes.
:doc:`/overview/project_file` is the file. :doc:`/overview/faq` collects the
questions that come up in use.

Report problems at https://github.com/cmalek/lambwright/issues.
