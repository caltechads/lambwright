Using the Command Line Interface
================================

The ``lambwright`` command-line interface provides
supporting functionality for working with __FILL_ME_IN__. This guide covers all
available commands and options.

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

Command Structure
-----------------

The CLI follows a hierarchical command structure:

.. code-block:: bash

    lambwright [global-options] <command-group> <subcommand> [options]

Global Options
--------------

Common options available for all commands:

.. code-block:: bash

    # Enable verbose output
    lambwright --verbose command

    # Suppress all output except errors
    lambwright --quiet command

    # Specify custom configuration file
    lambwright --config-file /path/to/config.yaml command

    # Choose output format (json, table, text)
    lambwright --output json command
    lambwright --output table command
    lambwright --output text command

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

Before each Function's first write, ``release`` runs Preflight for that Function: the Shell
exists, the image tag exists in ECR, and no update is in progress. The ECR check needs
the IAM permission ``ecr:BatchGetImage``, and looks in the session's own registry, so
an image in another account's registry may be reported missing. With ``--steps`` (a
gradual Promote), Preflight also runs the Alias alarm checks described under ``promote``
below. A Preflight failure lists every failing check and exits 2, like ``plan``; any other
Release failure exits 1.

With several Functions, Preflight runs for each one inside the release loop, so a
failure for one Function can come after an earlier Function has been released.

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

Group1 Commands
---------------

The ``group1`` command group provides tools for __FILL_ME_IN__.

Feature 1 Usage
^^^^^^^^^^^^^^^

Analyze __FILL_ME_IN__ to understand the setup:

.. code-block:: bash

    # Description of feature 1
    lambwright group1 feature1

    # Use arguments
    lambwright group1 feature1 --arg "foo" --arg "bar"

    # Use JSON output
    lambwright --output json group1 feature1

Example output:

.. code-block:: json

    {
      "arg1": "foo",
      "arg2": "bar",
    }


Group2 Commands
---------------

The ``group2`` command group provides tools for __FILL_ME_IN__.

Feature 2 Usage
^^^^^^^^^^^^^^^

List all available AWS services from botocore definitions:

.. code-block:: bash

    # Basic usage
    lambwright group2 feature2

    # Use arguments
    lambwright group2 feature2 --arg "foo" --arg "bar"

    # Use JSON output
    lambwright --output json group2 feature2

Example output:

.. code-block:: json

    [
      {
        "arg1": "foo",
        "arg2": "bar",
      },
      {
        "arg1": "foo",
        "arg2": "bar",
      }
    ]


Show Settings
^^^^^^^^^^^^^

    # Use JSON output
    lambwright --output json settings show

Example output:

.. code-block:: json

    {
      "app_name": "lambwright",
      "app_version": "1.2.3",
      "default_output_format": "table",
      "enable_colors": true,
      "quiet_mode": false,
      "log_level": "INFO",
      "log_file": null
    }

Output Formats
--------------

JSON Format
^^^^^^^^^^^

.. code-block:: bash

    # JSON output for scripting and automation
    lambwright --output json group1 feature1 > config.json

    # JSON output for settings
    lambwright --output json settings show > settings.json

Table Format (Default)
^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

    # Table output for better readability
    lambwright group1 feature1

    # Table output for AWS services
    lambwright group2 feature2

    # Table output for settings
    lambwright settings show

Text Format
^^^^^^^^^^^

.. code-block:: bash

    # Simple text output
    lambwright --output text group1 feature1

    # Text output for settings
    lambwright --output text settings show

Configuration
-------------

See :doc:`/overview/configuration` for details on how to configure
``lambwright`` for your specific environment.

Examples
--------

Basic Usage Examples
^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

    # Sample usage 1
    lambwright group1 feature1 --arg1 "foo" --arg2 "bar"

    # Sample usage 2
    lambwright group2 feature2 --arg1 "foo" --arg2 "bar"

    # Show current settings
    lambwright settings show

Advanced Usage Examples
^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

    # Advanced usage 1
    lambwright group1 feature1 --arg1 "foo" --arg2 "bar"

    # Advanced usage 2
    lambwright group2 feature2 --arg1 "foo" --arg2 "bar"

Scripting Examples
^^^^^^^^^^^^^^^^^^

.. code-block:: bash

    #!/bin/bash

    echo "Doing something..."

    # Analyze something
    echo "Analysis:"
    lambwright --output table group1 feature1

    echo "Analysis complete."

Error Handling
--------------

Common Error Scenarios
^^^^^^^^^^^^^^^^^^^^^^

**Error 1**

    .. code-block:: bash

        # Error: No __FILL_ME_IN__ found
        lambwright group1 feature1
        # Error: No __FILL_ME_IN__ found

        # Solution: Ensure you're in the right directory
        ls *.tf

Troubleshooting
---------------

Debugging Commands
^^^^^^^^^^^^^^^^^^

.. code-block:: bash

    # Enable verbose output for debugging
    lambwright --verbose group1 feature1

    # Do something to check if it's working
    bash command here

Common Issues
~~~~~~~~~~~~~

**__FILL_ME_IN__**
    - Ensure that ..
    - Verify file permissions

**Output Format Issues**
    - Use `--output json` for machine-readable output
    - Use `--output table` for human-readable output
    - Use `--output text` for simple text output


Best Practices
--------------

Output Format Selection
~~~~~~~~~~~~~~~~~~~~~~~

Choose appropriate output formats:

.. code-block:: bash

    # Use JSON for scripting and automation
    lambwright --output json group1 feature1 > config.json

    # Use table for human reading
    lambwright --output table group1 feature1

    # Use text for simple lists
    lambwright --output text group1 feature1 --names-only

Configuration Management
~~~~~~~~~~~~~~~~~~~~~~~~

Use configuration files when necessary:

.. code-block:: bash

    # Use custom configuration file
    lambwright --config-file ./lambwright.toml group1 feature1

    # Set environment variables
    export lambwright_CONFIG_FILE=./lambwright.toml
    lambwright group1 feature1