Frequently Asked Questions
==========================

This section answers common questions about tfmate and provides solutions to frequently encountered issues.

General Questions
-----------------

What is lambwright?
^^^^^^^^^^^^^^^^^^^

lambwright is a Python command-line tool designed for __FILL_ME_IN__. It provides capabilities for:

- Feature 1
- Feature 2

Installation Issues
-------------------

How do I install lambwright?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

See the :doc:`installation` guide for detailed installation instructions. The recommended methods are:

- Using ``uv tool``: ``uv tool install lambwright``
- Using ``pipx``: ``pipx install lambwright``
- Using ``pip``: ``pip install lambwright``
- From source: Clone the repository and run ``uv sync``

I get a "command not found" error after installation
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

This usually means the installation directory is not in your PATH. Try:

1. Restart your terminal session
2. Check if the installation directory is in your PATH
3. For ``pipx`` installations, ensure ``pipx`` is in your PATH
4. For ``uv tool`` installations, ensure ``uv`` is properly configured

Usage Questions
---------------

How do I use feature 1?
^^^^^^^^^^^^^^^^^^^^^^^

.. code-block:: bash

    # List all features
    lambwright group1 feature1

    # Filter services by pattern
    lambwright group1 feature1 --arg "foo" --arg "bar"

How do I run a Function in a VPC?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Add a ``vpc:`` block with ``subnets`` and ``security_groups`` to the Function in
``lambwright.yml``, and Release. See :ref:`vpc-binding` for the block, its limits, how an
Environment can override it and what Release and ``plan`` report. Terraform still owns
the subnets, the groups, the role's network permissions and the routes, and lambwright
does not check that any of them exist.

Why is the first Release of a bound Function slow?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The first time a Function is bound to a VPC, Lambda creates its network interfaces,
which took about three minutes when we measured it. Release therefore waits longer for
an update that carries a binding. It allows up to 900 one-second polls by default;
set ``LAMBWRIGHT_VPC_WAIT_ATTEMPTS`` to change that ceiling. Later updates, including
resending the same binding and unbinding, take a few seconds.

Why was my gradual Promote refused?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A gradual Promote (``--steps 10,50,100``) reads the CloudWatch alarms on the ``live`` Alias,
and it will not start unless they can protect the Promote. When it is refused, ``live`` has
not moved. The command exits 2 and the message names the Function and every problem that
applies. With ``release``, the refusal can come after the new Version was published (the
message then says so); the Version exists, and a later ``promote`` can finish the job once
the cause is fixed. There are four causes.

*No alarms found.* Lambwright looks for alarms on ``AWS/Lambda`` ``Errors``, ``Throttles``
or ``Duration`` with exactly the dimensions ``FunctionName=<function>`` and
``Resource=<function>:live``. Add at least one such alarm in Terraform. Composite alarms and
metric-math alarms that do not name the metric directly are not found.

*An alarm is already in ALARM.* A gradual Promote does not start on a red Alias. Find out why
the alarm is firing. If you are shipping a fix and need to go now, release without
``--steps``, which is an instant Promote that reads no alarms.

*The interval is too short.* ``--interval`` must be at least the alarm's ``Period`` times
``EvaluationPeriods``, or the alarm cannot report on a Step's traffic in time. The message
gives the smallest value that works, for example ``use --interval 180 or longer``. Use that
or more; a margin of a minute or two is wise. The default is 300 seconds.

*CloudWatch cannot be read.* The message gives the AWS error. The role that runs lambwright
needs ``cloudwatch:DescribeAlarmsForMetric`` with ``Resource: "*"``. See
:doc:`/overview/alias_alarms`.

There is no ``--skip-alarms``. The way to skip the check is to leave out ``--steps``.

What happens when an alarm fires during a gradual Promote?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

After each partial Step lambwright waits ``--interval`` and reads the alarms. If one is in
``ALARM``, it Demotes ``live`` to the Version ``live`` had before the Promote began, reads
the Alias back to confirm, and exits 1 with a message that names the alarms and the
Version restored. It does the same if CloudWatch cannot be read, if the alarms have gone, or
if anything else fails after traffic was split. Nothing else needs to be done to restore
service.

If the Demote itself fails, the message says that ``live`` may still send part of its
traffic to the new Version, and ends with the ``lambwright demote`` command to run. Run it.
If someone else changed ``live`` during the Promote, lambwright stops with exit 4 and
changes nothing, so as not to overwrite their change.

A check that finds no alarm firing does not prove the new Version is healthy. See the known
limits in :doc:`/overview/alias_alarms`.

Output and Formatting Issues
----------------------------

How do I change the output format?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Use the ``--output`` option:

.. code-block:: bash

    # JSON output
    lambwright --output json group1 feature1

    # Table output (default)
    lambwright --output table group1 feature1

    # Text output
    lambwright --output text group1 feature1

The output format applies to all commands in the session.

How do I enable verbose output?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Use the ``--verbose`` option:

.. code-block:: bash

    # Enable verbose output
    lambwright --verbose group1 feature1

    # Verbose output with specific command
    lambwright --verbose group1 feature1

Verbose output shows additional details about:

- Details 1
- Details 2

How do I suppress output except errors?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Use the ``--quiet`` option:

.. code-block:: bash

    # Suppress all output except errors
    lambwright --quiet group1 feature1

This is useful in scripts where you only want to see error messages.

Configuration Issues
--------------------

How do I use a custom configuration file?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Use the ``--config-file`` option:

.. code-block:: bash

    # Use custom configuration file
    lambwright --config-file /path/to/config.toml group1 feature1

The configuration file should be in TOML format. See the :doc:`configuration` guide for details.

What configuration options are available?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

tfmate supports configuration for:

- Configuration thing 1
- Configuration thing 2

See the :doc:`configuration` guide for a complete list of options.

Troubleshooting
---------------

Problem 1
^^^^^^^^^

This can happen due to:

1. **Network latency**: Feature 1 depends on network speed
3. **Cold Feature 1 requests**: First access to Feature 1 objects may be slower

Solutions:

.. code-block:: bash

    # Use verbose mode to see timing information
    lambwright --verbose group1 feature1

Performance and Limitations
---------------------------

What are the performance characteristics?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

- **Feature 1**: Feature 1 depends on network speed
- **Feature 2**: Feature 2 depends on # sloths in Africa

Are there any limitations?
^^^^^^^^^^^^^^^^^^^^^^^^^^

- Limitation 1
- Limitation 2

Can I use lambwright in CI/CD pipelines?
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Yes, lambwright is designed to work in CI/CD environments:

.. code-block:: yaml

    # Example configuration for various CI/CD providers


Getting Help
------------

Where can I get more help?
^^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Documentation**: Check the other sections of this documentation
2. **Command help**: Use ``lambwright --help`` or ``lambwright <command> --help``
3. **Verbose mode**: Use ``--verbose`` for detailed error information
4. **GitHub issues**: Report bugs or request features on the project repository

How do I report a bug?
^^^^^^^^^^^^^^^^^^^^^^

When reporting a bug, please include:

1. **Command used**: The exact command that failed
2. **Error message**: The complete error output
3. **Environment**: OS, Python version, tfmate version
6. **Verbose output**: Use ``--verbose`` and include the output

Example bug report:

.. code-block:: text

    Command: lambwright group1 feature1 --arg "foo" --arg "bar"
    Error: Feature 1 error
    OS: macOS 14.0
    Python: 3.11.9
    lambwright: 0.1.0

    Verbose output:
    [Include verbose output here]