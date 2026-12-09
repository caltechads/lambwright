Configuration: Command Line Tool
================================

This guide covers all configuration options for the
``lambwright`` command line tool, including
configuration files, environment variables, and command-line options.

``lambwright`` is a __FILL_ME_IN__.  The default
configuration should work for most use cases, but you can customise behavior
through various configuration methods.

The Project File: lambwright.ymlThe Project File: lambwright.yml
--------------------------------

The settings described below under "Configuration Methods" configure the
command line tool. The project itself, meaning its Functions, Environments and
Secrets, is described by ``lambwright.yml``. The ``--config`` option of each
command names it (default ``lambwright.yml``). ``lambwright schema`` prints its
JSON Schema. See :doc:`/overview/ownership` for what Terraform owns and what
lambwright owns.

Project, Function and Environment Names
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

The project name must be at most 20 characters: lowercase letters and digits in
hyphen-separated words (``my-app``).  The reason for this is that we will name
each function in AWS like so: ``<project>-<function>-<environment>``.  Function
names can be no longer than 64 characters, so the project name is capped to
leave a Function name at least 36 characters with a 6-character Environment
name.  We cap the project name at 20 characters because that is hard to change,
while the function name is easy to change and environment name are easy to
change.

The project, Function and Environment names together with separation by hyphens
can be no longer than 64 characters, and only use letters, digits, hyphens and
underscores; that is the AWS Lambda function name format.

If when combined, the resulting name is longer than 64 characters, or contains
characters that are not letters, digits, hyphens or underscores, Lambwright
stops with exit 2 before any AWS call, and ``lambwright validate`` reports every
Function that breaks the rule. When a name rule fails, ``validate`` reports the
name problems first; its other config checks run once the names are fixed.

Using Terraform statefile values
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

If you've built your infrastructure with Terraform, you can use values from the
Terraform statefile in your ``lambwright.yml`` file. This is useful to keep your
``lambwright`` produced configuration in AWS in sync with your Terraform code.

To do this, we add a ``terraform:`` block to the ``lambwright.yml`` file.  The
``terraform:`` block names one Terraform statefile and declares which of its
outputs the ``lambwright.yml`` file may reference.  This is so that if you
have an enormous set of outputs in your Terraform statefile, you can declare
only the ones you want to use in your ``lambwright.yml`` file.  This helps to
prevent you from using the wrong outputs in your ``lambwright.yml`` file.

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
  workspace statefile
- ``profile`` and ``region`` apply only to reading the state. With neither, the
  default credential chain is used.
- Use a value as ``${terraform.NAME}``. Only names declared under ``lookups:``
  resolve; an undeclared name is an error that lists the declared ones.
  ``${lookup.X}`` is not a namespace.
- The state is read once, and only when a ``${terraform.NAME}`` is used. A
  configuration with no such placeholder needs no S3 access.
- A sensitive output is printed as ``***`` in every message.
- A list, map or null output used inside text is an error. Strings, numbers and
  booleans are used as text.

Lambwright reads the state and never writes it.

Replacements
^^^^^^^^^^^^

The ``lambwright.yml`` file can use replacements for values that can only be
determined at runtime, not at the time the file is written.  These replacements
are called "placeholders" and are denoted by ``${source.NAME}``.  The
placeholders are replaced with the values when the file is read.  There are
three sources of placeholders:

- ``${env.X}`` (values from the Env files named by ``env_files``)
- ``${terraform.NAME}`` (values from the Terraform statefile)
- ``${lambwright.X}`` (values from the ``lambwright.yml`` file itself)

Environment files
    Environment values are loaded from the files named by ``env_files``.
    These files are UTF-8 ``KEY=value`` lines with no quoting (quotes become
    part of the value), and they are read only when a value is needed: for
    ``${env.X}`` in ``image`` or a Function's settings, and by ``secrets
    create``, ``update`` and ``diff`` for Secret values (see :doc:`/overview/secrets`).

Terraform statefile
    The Terraform statefile is read once, and only when a ``${terraform.NAME}``
    is used.  The ``NAME`` in this case is the left hand side of the ``lookups:``
    mapping in the ``terraform:`` block.

Lambwright.yml file itself
    The ``lambwright.yml`` file itself can use placeholders for values that are not known
    at the time the file is written.  These placeholders are denoted by ``${lambwright.X}``.

    These placeholders are:

    - ``${lambwright.project}``: the project name
    - ``${lambwright.environment}`` or ``${environment}``: the current environment name, passed as an argument to the command
      ``${lambwright.version}`` or ``${version}``: the version from ``pyproject.toml``
    - ``${lambwright.function}``: the name of the current function

    Notes:
    - ``${lambwright.function}`` is only inside a Function's section; it is an error elsewhere.
    - An unknown ``${lambwright.x}`` is an error that lists the known names.

Per-Environment Overrides
^^^^^^^^^^^^^^^^^^^^^^^^^

A Function's settings that differ for one Environment go under
``per_environment_overrides:`` (this was ``environments:`` in earlier drafts):

.. code-block:: yaml

    functions:
      hello:
        memory: 256
        per_environment_overrides:
          prod:
            memory: 512

``per_environment_overrides`` takes only Function settings such as ``memory``,
``timeout`` and ``environment``. It does not accept ``env_files`` or ``secrets``.

Images
^^^^^^

``image`` must be
``<12-digit account>.dkr.ecr.<region>.amazonaws.com[.cn]/<repository>:<tag>``.
Releases use tags, not digests (ADR 0007). Loading the file rejects an image with no tag
or with the tag ``latest``. The Preflight tag check in ``plan`` and ``release`` rejects a
digest, an untagged reference, a non-ECR host, or a tag not found in ECR; ``validate``
does not check the ECR format.

.. important::

   **Use immutable tags in the ECR repository.** A Release names an Image by its tag, so
   the Image only stays the one you reviewed while the tag cannot be moved. Set
   ``image_tag_mutability = "IMMUTABLE"`` on the repository (Terraform
   ``aws_ecr_repository``). If the tag can be moved, someone can push a different Image
   under a tag you already released, and the next Release of that tag runs code nobody
   reviewed. Lambwright does not check this and does not warn about a mutable
   repository, so if the repository is your own, setting this is up to you. Immutable tags
   are also the better security practice: AWS Security Hub reports an ECR repository with
   mutable tags as a finding.

Configuration Methods
---------------------

The ``lambwright`` command line tool supports multiple configuration methods,
loaded in order of priority:

1. **Command-line options** (highest priority)
2. **Environment variables** in the shell environment
3. **Configuration files**: a cascade of TOML files, most specific wins.
4. **Default values** (lowest priority)

Configuration Files
-------------------

File Locations
^^^^^^^^^^^^^^

Configuration files are searched in this order:

1. **Global configuration**: ``/etc/lambwright.toml`` (Unix/Linux) or ``C:/ProgramData/lambwright.toml`` (Windows)
2. **User configuration**: ``~/.cookiecutter.project_python_name}}/config.toml``
3. **Local configuration**: ``./lambwright.toml`` (current directory)
4. **Environment variables**: via the ``LAMBWRIGHT_CONFIG_FILE`` environment variable
5. **Explicit configuration**: Path specified with ``--config-file`` option

File Format
^^^^^^^^^^^

Configuration files use TOML format:

.. code-block:: toml

    # Output settings
    default_output_format = "table"
    enable_colors = true
    quiet_mode = false

    # Logging settings
    log_level = "INFO"
    log_file = "/var/log/tfmate.log"

Configuration Options
^^^^^^^^^^^^^^^^^^^^^

**Application Settings**
    - **app_name**: Application name (default: ``lambwright``)
    - **app_version**: Application version (default: ``0.1.0``)

**Output Settings**
    - **default_output_format**: Default output format - ``table``, ``json``, or ``text`` (default: ``table``)
    - **enable_colors**: Enable colored output (default: ``true``)
    - **quiet_mode**: Enable quiet mode (default: ``false``)

**Logging Settings**
    - **log_level**: Logging level - ``DEBUG``, ``INFO``, ``WARNING``, ``ERROR`` (default: ``INFO``)
    - **log_file**: Log file path (default: ``None``)

Environment Variables
---------------------

You can set configuration using environment variables. Environment variables
follow the pattern ``LAMBWRIGHT_<SETTING_NAME>``:

.. code-block:: bash

    # Set output format
    export LAMBWRIGHT_DEFAULT_OUTPUT_FORMAT="json"

    # Set log level
    export LAMBWRIGHT_LOG_LEVEL="DEBUG"

Environment Variable Mapping
^^^^^^^^^^^^^^^^^^^^^^^^^^^^

- ``LAMBWRIGHT_DEFAULT_OUTPUT_FORMAT`` → ``default_output_format``
- ``LAMBWRIGHT_ENABLE_COLORS`` → ``enable_colors``
- ``LAMBWRIGHT_QUIET_MODE`` → ``quiet_mode``
- ``LAMBWRIGHT_LOG_LEVEL`` → ``log_level``
- ``LAMBWRIGHT_LOG_FILE`` → ``log_file``

Command-Line Options
--------------------

Global Options
^^^^^^^^^^^^^^

All commands support these global options:

.. code-block:: bash

    # Enable verbose output
    lambwright --verbose command

    # Suppress all output except errors
    lambwright --quiet command

    # Specify custom configuration file
    lambwright --config-file /path/to/config.toml command

    # Choose output format
    lambwright --output json command
    lambwright --output table command
    lambwright --output text command

Option Reference
^^^^^^^^^^^^^^^^

**--verbose, -v**
    Enable verbose output with detailed logging.

    Example:
    .. code-block:: bash

        lambwright --verbose group command

**--quiet, -q**
    Suppress all output except errors.

    Example:
    .. code-block:: bash

        lambwright --quiet group command

**--config-file**
    Specify a custom configuration file path.

    Example:
    .. code-block:: bash

        lambwright --config-file ./custom-config.toml group command

**--output**
    Choose output format: ``json``, ``table``, or ``text``.

    Default: ``table``

    Example:
    .. code-block:: bash

        lambwright --output json group command

Configuration Examples
----------------------

Basic Setup
^^^^^^^^^^^

For basic usage with defaults:

.. code-block:: toml

    # ~/.lambwright.toml
    # No configuration file needed - defaults work for most cases

Development Environment
^^^^^^^^^^^^^^^^^^^^^^^

For development and testing:

.. code-block:: toml

    # ~/.lambwright.toml
    default_output_format = "json"
    enable_colors = true
    log_level = "DEBUG"

Production Environment
^^^^^^^^^^^^^^^^^^^^^^

For production systems:

.. code-block:: toml

    # /etc/lambwright.toml
    default_output_format = "table"
    enable_colors = false
    log_level = "WARNING"
    log_file = "/var/log/lambwright.log"

AWS-Specific Configuration
^^^^^^^^^^^^^^^^^^^^^^^^^^

For AWS-focused workflows:

.. code-block:: toml

    # ~/.config/tfmate/config.toml
    aws_default_region = "us-west-2"
    aws_default_profile = "production"
    terraform_timeout = 45
    terraform_max_retries = 3

Scripting Configuration
^^^^^^^^^^^^^^^^^^^^^^^

For automation and scripting:

.. code-block:: toml

    # ~/.lambwright.toml
    default_output_format = "json"
    enable_colors = false
    quiet_mode = true
    log_level = "ERROR"

Security Considerations
-----------------------

Configuration File Security
^^^^^^^^^^^^^^^^^^^^^^^^^^^

Protect your configuration files:

.. code-block:: bash

    # Set proper permissions for user configuration
    chmod 600 ~/.lambwright.toml

    # For system-wide configuration
    chmod 640 /etc/lambwright.toml
    chown root:root /etc/lambwright.toml

Environment Variable Security
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

Secure environment variable usage:

.. code-block:: bash

    from lambwright.settings import Settings

    # Load and display configuration
    settings = Settings()
    print(f"Output format: {settings.default_output_format}")
    print(f"Timeout: {settings.terraform_timeout}")
    print(f"AWS region: {settings.aws_default_region}")

Common Issues
^^^^^^^^^^^^^

**Configuration Not Loaded**
    - Check file permissions
    - Verify file format (TOML syntax)
    - Ensure file is in correct location
    - Check for syntax errors in TOML file

**Configuration Not Valid**
    - Verify TOML syntax is correct
    - Check that setting names match expected values
    - Ensure boolean values are ``true``/``false``, not ``True``/``False``

**Environment Variables Not Recognized**
    - Check variable names (must start with ``LAMBWRIGHT_``)
    - Restart terminal session
    - Verify variable values

**Command-Line Options Override**
    - Command-line options take highest priority
    - Check for conflicting options
    - Use ``--help`` to see current options

Configuration Validation
------------------------

Validation Rules
^^^^^^^^^^^^^^^^

The library validates configuration:

- **default_output_format**: Must be one of ``table``, ``json``, or ``text``
- **log_level**: Must be one of ``DEBUG``, ``INFO``, ``WARNING``, or ``ERROR``
- **enable_colors**: Must be a boolean value
- **quiet_mode**: Must be a boolean value

Error Messages
^^^^^^^^^^^^^^

Common validation errors:

.. code-block:: bash

    # Invalid output format
    Error: Invalid default_output_format value

    # Invalid log level
    Error: log_level must be one of DEBUG, INFO, WARNING, ERROR

Best Practices
--------------

Configuration Management
^^^^^^^^^^^^^^^^^^^^^^^^^

1. **Use configuration files for defaults**

   - Set common settings in ``~/.lambwright.toml``
   - Use environment variables for overrides
   - Use command-line options for one-time changes

2. **Separate environments**

   - Use different config files for different environments
   - Use environment variables for sensitive data
   - Document configuration requirements

3. **Version control**

   - Don't commit sensitive configuration
   - Use templates for configuration files
   - Document configuration changes

4. **Security**

   - Protect configuration files with proper permissions
   - Use environment variables for credentials
   - Clear sensitive environment variables

5. **Testing**

   - Test timeout settings for your environment
   - Verify output formats work for your use case
   - Test logging configuration

Configuration Templates
-----------------------

Basic Template
^^^^^^^^^^^^^^

.. code-block:: toml

    # config.toml.template
    # Application settings
    [lambwright]
    # Output settings
    default_output_format = "table"
    enable_colors = true
    quiet_mode = false

    # Logging settings
    log_level = "INFO"
    log_file = null

Production Template
^^^^^^^^^^^^^^^^^^^

.. code-block:: toml

    # production.toml
    # Application settings
    [lambwright]

    # Output settings
    default_output_format = "table"
    enable_colors = false
    quiet_mode = false

    # Logging settings
    log_level = "WARNING"
    log_file = "/var/log/lambwright.log"

Development Template
^^^^^^^^^^^^^^^^^^^^

.. code-block:: toml

    # development.toml
    # Application settings
    [tfmate]
    # Output settings
    default_output_format = "json"
    enable_colors = true
    quiet_mode = false

    # Logging settings
    log_level = "DEBUG"
    log_file = null

Scripting Template
^^^^^^^^^^^^^^^^^^

.. code-block:: toml

    # scripting.toml
    # Application settings
    [lambwright]

    # Output settings
    default_output_format = "json"
    enable_colors = false
    quiet_mode = true

    # Logging settings
    log_level = "ERROR"
    log_file = "/dev/stdout"