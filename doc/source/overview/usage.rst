Using the Command Line Interface
================================

The ``lambwright`` command releases container-based AWS Lambda Functions
described in ``lambwright.yml``. ``.zip`` archives and Lambda layers are not
supported. This page covers the commands that read that file, move ``live``,
or print the tool's own settings.

Getting Help
------------

Basic Help
^^^^^^^^^^

.. code-block:: bash

    # Show main help
    lambwright --help

    # Show help for specific command groups
    lambwright validate --help
    lambwright schema --help
    lambwright plan --help
    lambwright status --help
    lambwright show --help
    lambwright release --help
    lambwright promote --help
    lambwright demote --help
    lambwright secrets --help
    lambwright settings --help
    lambwright version --help

Command Structure
-----------------

Most commands take an Environment name:

.. code-block:: bash

    lambwright [global-options] <command> <environment> [options]

``secrets`` is a group:

.. code-block:: bash

    lambwright [global-options] secrets <subcommand> <environment> [options]

``schema``, ``settings`` and ``version`` take no Environment. ``validate``
takes an Environment and does not take ``--function``.

Global Options
--------------

These options belong to the ``lambwright`` command, before the subcommand.

.. code-block:: bash

    lambwright --verbose plan test
    lambwright --quiet status test
    lambwright --config-file ~/.lambwright.toml settings
    lambwright --output json status test
    lambwright --output table settings
    lambwright --output text settings

``--verbose`` / ``-v`` turns on verbose output. On an unexpected error the
command then prints a traceback. ``--quiet`` / ``-q`` suppresses output other
than errors.

``--config-file`` selects the tool's TOML settings. It is separate from the
project file. Project commands take ``--config`` for ``lambwright.yml``, and
that option defaults to ``lambwright.yml``.

``--output`` accepts ``json``, ``table`` or ``text``, and defaults to
``table``. ``status`` prints a JSON list when the value is ``json``, and its
one-line view otherwise. ``settings`` uses all three. The other commands
print their own text.

Project Commands
----------------

These commands read ``lambwright.yml``. ``validate``, ``plan``, ``status``,
``show``, ``release``, ``promote`` and ``demote`` take an Environment and share
the option ``--config`` (default ``lambwright.yml``). ``${env.X}`` values come
from the ``env_files`` the configuration names (see :doc:`/overview/secrets`);
there is no ``--env-file`` option. ``schema`` takes neither. ``plan``,
``status``, ``show``, ``release``, ``promote`` and ``demote`` also take
``--function`` (repeatable) to limit the Functions. Exit codes: 0 ok, 1
failure, 2 bad configuration or a failed check (including a Preflight failure
in ``release``), 3 timeout, 4 conflict.

.. note::

   ``promote``, ``demote``, ``status`` and ``show`` resolve the whole
   configuration only to compute the Function names. When the file uses
   ``${terraform.*}`` they read the Terraform state (with the credentials of
   ``terraform.profile``). They read the Env files only when ``image`` or a
   selected Function's settings use ``${env.X}``; a Secret's ``${env.X}`` is
   never read by them. For an incident rollback this means an expired
   state-bucket session, or, in that case, a machine without the git-ignored
   Env file, makes ``demote`` fail (exit 2) until it is fixed.

validate
^^^^^^^^

.. code-block:: bash

    lambwright validate test
    lambwright validate test --shells

Resolves every placeholder for the Environment and prints each problem as
``error`` or ``warning``, or ``ok``. It exits 2 if there is any error.

- When the Environment uses ``${terraform.X}``, the statefile is always read and
  every value is checked, so AWS access is needed. There is no offline mode: the
  ``--terraform`` option and the ``<terraform.X>`` stand-in are gone. A file with no
  ``${terraform.X}`` needs no S3 access, and ``schema`` needs none.
- If the state cannot be read, ``validate`` prints that error and nothing else; any
  other problem found in the same run is dropped, so the state message is not lost
  among them. The error names the statefile and the Environment it was built for, the
  profile and region used and the setting they came from, a reason in plain words
  (a profile that is not configured, missing or expired credentials, a missing
  bucket, access denied, a file that is not a Terraform state, or an output that is
  not in the state) and one thing to check. It never prints a credential or any part
  of the object. For a missing output it lists the names of the outputs the state has,
  closest first, and no value. S3 answers a missing key with "access denied" when the
  caller lacks ``s3:ListBucket``, so those two share one message that names both
  causes.
- A value that fails validation is printed as one line per field, naming the field
  and the placeholder that filled it, never the value (see
  :doc:`/overview/project_file`).
- ``--shells`` checks that each Function's Shell and ``live`` Alias exist in AWS, and
  warns about Functions in AWS that the file does not list.

schema
^^^^^^

.. code-block:: bash

    lambwright schema > lambwright.schema.json

Prints the JSON Schema for ``lambwright.yml``.

plan
^^^^

.. code-block:: bash

    lambwright plan test

Shows what ``release`` would change and writes nothing. It runs Preflight (the Shell
exists, the image tag exists in ECR, no update is in progress) and exits 2 if
Preflight finds an error.

Changes are listed per Function for memory, timeout, ephemeral storage and command.
An environment variable is listed by key as ``added``, ``removed`` or ``changed``,
and its values are shown as ``***``. Sensitive Terraform values are masked in all
output.

The live image cannot be compared, because botocraft cannot read it. ``plan``
prints ``image: not compared`` with the image a Release would send.

status
^^^^^^

.. code-block:: bash

    lambwright status test
    lambwright --output json status test

For each Function, prints the live Version, the Alias routing, the image (``-`` when
it cannot be read) and the published Versions. With ``--output json`` it prints a
JSON list. This stays the one-line view.

show
^^^^

.. code-block:: bash

    lambwright show test
    lambwright show test --function hello

Opens a read-only screen for one Environment. It takes one snapshot, then three
panes: Functions, Versions and the open Version. The screen opens on the
``live`` Version of the first Function, or the newest Version when that Alias
is missing. Versions are newest first, with the published time, a ``live``
badge on the Alias primary, and a weight such as ``40%`` on the extra Version
while Live is split. The open Version shows its image, configuration and
environment. ``Code.ImageUri`` is shown only when it differs from
``Code.ResolvedImageUri``.

A Secret row always shows the key and the pin ``ssm:<path>:<n>``. Every other
environment value is ``***``. ``s`` reveals every Secret on the open Version:
plaintext is shown, and a failed pin keeps the pin and shows that key's error.
Changing Function or Version turns reveal off.

``z`` toggles the published time and the Live-move time between UTC
(``YYYY-MM-DDTHH:MM:SSZ``) and the same clock in the machine's local zone. The
label is ``UTC`` or the zone key, and the choice stays as you move between
Functions and Versions.

A Live move (the time, and the caller when one was recorded) is shown only on
the Version the ``live`` Alias points at, and only when the tag names that
Version. During a split the extra Version has no Live move. A missing caller
shows the time and no caller. An unreadable record is hidden. ``AccessDenied``
on ``lambda:ListTags`` is a hidden record, not a failed Function.

Up and down move the focused list. Tab moves among the three panes. ``q`` quits
with exit 0, including when a row has an error.

When ``stdin`` or ``stdout`` is not a terminal, ``show`` exits 2 before the
snapshot. The message is ``show needs a terminal; use lambwright status``.

``show`` takes the same ``--config`` and ``--function`` as ``status``. It needs
``lambda:GetFunction`` and ``lambda:ListTags`` on the Function. Reveal also
needs ``ssm:GetParameters`` and ``kms:Decrypt``, the reads
:doc:`/overview/secrets` already gives ``release``.

It does not show logs, metrics, alarms or Triggers, does not diff against
``lambwright.yml``, and does not Release or Promote.

release
^^^^^^^

.. code-block:: bash

    lambwright release test
    lambwright release test --function hello
    lambwright release test --no-promote
    lambwright release test --function hello --expect-live 6

Before each Function's first write, ``release`` runs Preflight for that Function: the Shell
exists, the image tag exists in ECR, and no update is in progress. The ECR check needs
the IAM permission ``ecr:BatchGetImage``, and looks in the session's own registry, so
an image in another account's registry may be reported missing. With ``--steps`` (a
gradual Promote), Preflight also runs the Alias alarm checks described under ``promote``
below. A Preflight failure lists every failing check and exits 2, like ``plan``; any other
Release failure exits 1.

With several Functions, Preflight runs for each one inside the release loop, so a
failure for one Function can come after an earlier Function has been released.
``--no-promote`` publishes the Version and leaves ``live`` alone.
``--expect-live N`` refuses to promote when ``live`` is not Version ``N``.

promote
^^^^^^^

.. code-block:: bash

    lambwright promote test --function hello --version 7
    lambwright promote test --function hello --version 7 --steps 10,50,100
    lambwright promote test --function hello --version 7 --steps 10,50,100 --interval 600
    lambwright release test --steps 10,50,100 --interval 600

Moves ``live`` to a Version. With no ``--steps`` it moves at once. ``--steps`` takes
increasing percentages that end in 100, and ``release`` accepts it too. ``--steps 100``
has no partial Step, so it is an instant Promote. ``release`` checks the Steps before it
writes anything, so a malformed ``--steps`` no longer fails after a Version was published.

A gradual Promote (more than one percentage) reads the CloudWatch alarms on the ``live``
Alias. Before any traffic moves it refuses to start, with exit 2, if there is no alarm, if
one is already in ``ALARM``, if ``--interval`` is shorter than an alarm's window, or if
CloudWatch cannot be read. After each partial Step it waits ``--interval`` seconds, checks
that nobody else moved ``live`` and reads the alarms again. If one has fired, lambwright
Demotes ``live`` to the Version it had when the Promote began and exits 1. The default
``--interval`` is 300 seconds. It was 60, which almost every real alarm refuses.
``--interval`` must be a finite number of seconds, zero or more; a gradual Promote refuses
anything else before it moves any traffic.

The alarms belong to Terraform, and lambwright only reads them. What an alarm must look
like, how long ``--interval`` must be, the IAM action the role needs
(``cloudwatch:DescribeAlarmsForMetric``) and the limits of the check are in
:doc:`/overview/alias_alarms`. Please read that page before you rely on a gradual Promote.

demote
^^^^^^

.. code-block:: bash

    lambwright demote test
    lambwright demote test --function hello --version 6

Moves ``live`` to the previous Version, or to an earlier Version named with
``--version``. A later Version is refused. While ``live`` is split, Demote
returns to the Version ``live`` already points at, whether or not you name it.
It publishes no Version.

secrets
^^^^^^^

.. code-block:: bash

    lambwright secrets create test
    lambwright secrets update test --function hello
    lambwright secrets show test
    lambwright secrets diff test
    lambwright secrets delete test
    lambwright secrets sync test --function hello --output .env.hello.recovered

Writes and inspects the Secrets in ``lambwright.yml``. ``create``, ``update``, ``show``,
``diff`` and ``delete`` take an Environment, ``--config`` and ``--function`` (repeatable;
it selects Functions, and the project Secrets they use are always included, so
``delete --function`` also deletes those shared parameters).
``sync`` takes ``--function`` and ``--output`` and writes a local ``NAME=value`` file
(mode 0600) from the live Version's pinned parameters; it does not need the Env files.
``create``, ``update`` and ``diff`` read the Env files that supply the selected Secrets.
Values are never printed. Exit 2 is a configuration error, a refused ``create`` or
``update`` or a read AWS refuses; exit 1 is a write that fails after writing started.
See :doc:`/overview/secrets`.

Tool Commands
-------------

``settings`` prints the tool's own settings. ``--output json`` prints them as
JSON, ``--output table`` prints a table, and ``--output text`` prints
``name: value`` with a blank line between settings.

The fields are ``app_name``, ``app_version``, ``code_bucket``,
``vpc_wait_attempts``, ``default_output_format``, ``enable_colors``,
``quiet_mode``, ``log_level`` and ``log_file``. ``app_name`` and
``app_version`` cannot be overridden from a file or from the environment.
``code_bucket`` defaults to ``ads-prod-code-drop``. ``vpc_wait_attempts`` is
how many one-second polls a Release makes while a VPC binding updates, and
defaults to 900. See :doc:`/overview/configuration`.

``version`` prints the installed versions of lambwright, click, rich and
pydantic.

``check-updates`` and ``update`` look in ``code_bucket`` under the prefix
``regis_inspector``, with the AWS profile ``sso-ads-prod``. ``update``
downloads the newest zip there and installs it with ``uv tool install``.
Install and upgrade lambwright with :doc:`/overview/installation`.

Examples
--------

Publish a Version and leave ``live`` where it is, then move one Function:

.. code-block:: bash

    lambwright release test --no-promote
    lambwright status test
    lambwright promote test --function hello --version 7

Release one Function only when ``live`` is the Version you expect:

.. code-block:: bash

    lambwright release prod --function hello --expect-live 6

Shift traffic, with a longer wait than the default 300 seconds:

.. code-block:: bash

    lambwright release prod --function hello --steps 10,50,100 --interval 600

``status`` as JSON:

.. code-block:: bash

    lambwright --output json status test

Rebuild an env file from the parameters the live Version was released with.
The file is mode 0600. An existing file is kept as ``<output>.bak``.

.. code-block:: bash

    lambwright secrets sync test --function hello --output .env.hello.recovered

Exit Codes
----------

Exit codes for the project commands are 0 (ok), 1 (failure), 2 (bad
configuration or a failed check), 3 (timeout) and 4 (conflict). ``secrets
create`` and ``secrets update`` use 2 when they refuse, and 1 when a write
fails after it has started.

``validate`` exits 2 on any error. If the Terraform state cannot be read, that
is the only message it prints. ``show`` exits 2 when stdin or stdout is not a
terminal, and the message is ``show needs a terminal; use lambwright status``.

A gradual Promote exits 2 before any traffic moves when an Alias alarm check
refuses it. ``live`` has not moved. The causes are in
:doc:`/overview/alias_alarms` and :doc:`/overview/faq`.

``demote`` exits 2 when it cannot read the Terraform state the file names, and
when ``image`` or a selected Function's settings use ``${env.X}`` and that env
file is missing. ``--verbose`` prints a traceback for an unexpected error.

Configuration
-------------

The tool's TOML settings are in :doc:`/overview/configuration`. The project
file is in :doc:`/overview/project_file`.
