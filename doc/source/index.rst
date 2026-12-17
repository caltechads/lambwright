==========
lambwright
==========

.. toctree::
   :maxdepth: 2
   :caption: Getting Started
   :hidden:

   overview/installation
   overview/quickstart

.. toctree::
   :maxdepth: 2
   :caption: User Guide
   :hidden:

   overview/ownership
   overview/usage
   overview/alias_alarms
   overview/secrets
   overview/project_file
   overview/configuration
   overview/faq

.. toctree::
   :maxdepth: 2
   :caption: Architecture
   :hidden:

   adr/*

.. toctree::
   :maxdepth: 2
   :caption: Development
   :hidden:

   runbook/contributing
   runbook/coding_standards

.. toctree::
   :maxdepth: 2
   :caption: Reference
   :hidden:

   changelog

Current version is |release|.

``lambwright`` releases AWS Lambda container Functions from ``lambwright.yml``,
so you can read the change before ``live`` moves.

.. important::
   ``.zip`` archives and Lambda layers are not supported.

``plan`` shows what a Release would change and writes nothing. ``release``
publishes a Version from the image tag in ``pyproject.toml`` and moves the
``live`` Alias onto it. ``promote`` and ``demote`` move ``live`` without
publishing a new Version. ``promote --steps`` shifts traffic in slices and
moves it back when an Alias alarm fires.

Secrets are SecureStrings in AWS SSM Parameter Store. A Release stores
``ssm:<path>:<version>`` on the new Version. ``lambwright secrets`` writes the
parameters from your env files. Plan text and the ``secrets`` commands do not
print values.

``${terraform.X}`` reads a named output from one Terraform statefile.
Lambwright reads that state and never writes or applies it. ``${env.X}`` comes
from the env files named on the Environment and on the Function.
``lambwright schema`` prints the JSON Schema for the file, and ``validate``
checks it for one Environment.

What lambwright owns
--------------------

.. important::

   Whatever lambwright manages, lambwright owns, in the same way that Terraform owns
   what it manages. The project file is the one place to change it.

If you change a Function in the AWS Console, with the AWS CLI, or with any other tool,
and the setting is one that lambwright manages, that change lives only until the next
Release. The Release will publish the Version that ``lambwright.yml`` describes, and your
change will be gone. It is not a bug, and lambwright cannot tell a deliberate change from
an accidental one.

Please make the same change in ``lambwright.yml`` yourself, then Release. The Plan
(``lambwright plan``) shows how the live Function differs from the file, so run it before
you Release if you suspect someone has changed something by hand.

If you need a quick fix in an emergency, make it, and then put it in the file straight
afterwards. A change that exists only in AWS is a change the next person cannot see.

See :doc:`/overview/ownership` for what lambwright owns and what Terraform owns.

Getting Started
---------------

1. Install ``lambwright`` (:doc:`/overview/installation`).
2. Read :doc:`/overview/ownership` before the first Release. Terraform creates each Function and its ``live`` Alias. Lambwright owns the image, the handler, memory, timeout, ephemeral storage, the environment and Secrets.
3. Describe the project in ``lambwright.yml`` (:doc:`/overview/project_file`) and follow :doc:`/overview/quickstart`.
4. Command details are in :doc:`/overview/usage`. The tool's own settings are in :doc:`/overview/configuration`.
5. Questions that come up in use are in :doc:`/overview/faq`.

For work on lambwright itself, see :doc:`/runbook/contributing` and :doc:`/runbook/coding_standards`.

Requirements
------------

- Python 3.11 or later
- AWS profile(s) that can reach the account(s) holding the Functions and the terraform statefiles
- Each Function and its ``live`` Alias already created by your infrastructure code

Common Uses
------------

Run ``plan`` on a pull request and ``release`` when it merges.

``release --no-promote`` publishes a Version and leaves ``live`` where it is.
Check the Version, then ``promote`` it. ``--expect-live N`` refuses to move
``live`` when it is not Version ``N``.

``--steps 10,50,100`` shifts traffic. An Alias alarm demotes the release if it
fires. Read :doc:`/overview/alias_alarms` before you rely on that.

``demote`` moves ``live`` back to an earlier Version. It still reads
``lambwright.yml``, including Terraform state when the file uses
``${terraform.*}``.

``secrets sync`` rebuilds a local env file from the parameters the live Version
was released with.
