ADR 0006: Terraform values are declared, and lambwright provides its own replacements
======================================================================================

Status: accepted in the design session and implemented; amended by
:doc:`0008-typed-placeholders-and-online-validation`. It replaces the draft
``statefiles:`` list in ``docs/spec/v1.md`` and is referred to by
:doc:`0005-secret-scope-kms-key-and-layered-env-files`.

Decision
--------

**Terraform values.** One ``terraform:`` block names the statefile and spells out which of
its outputs the config may use. A value is used as ``${terraform.NAME}``, so the config
shows where it came from::

    terraform:
      statefile: 's3://caltech-imss-ads-terraform-state/env:/${lambwright.environment}/myapp/app'
      profile: sso-ads-prod
      region: us-west-2
      lookups:                       # name used in ${terraform.NAME}: output name in the state
        ecr_repo_url: ecr_repository_url
        kms_key_arn: kms_key_arn
        subnets: subnets

- The statefile URL is explicit. It uses ``${lambwright.environment}`` for the Environment
  name; there is no separate ``{environment}`` form. Lambwright does not derive a Terraform
  workspace path.
- ``profile`` and ``region`` are for reading the state bucket, which may be in another
  account than the Environment. With neither, the default credential chain is used.
- Only declared names resolve. An undeclared ``${terraform.X}`` is an error that lists the
  declared names. Reading the available outputs from the file means nobody needs
  ``terraform output`` to learn them.
- The state is read once, and only when a ``${terraform.X}`` is used, so a config with no
  Terraform values needs no S3 access and no credentials.
- An output declared but missing from the state is an error only when it is used. A list or
  map output can be declared; using it inside longer text is an error that names the output,
  and as the whole value of a setting that takes one it is accepted (ADR 0008 replaces the
  earlier rule that a list, map or null was an error wherever it was used). Strings,
  numbers and booleans are used as text.
- A sensitive output is shown as ``***`` in every output and error, including inside a
  longer string.
- ``${lookup.X}`` is not a namespace. Using it is an error that names ``${terraform.X}``.

**Lambwright replacements.** Besides ``${env.X}`` and ``${terraform.X}``, the config can use
``${lambwright.project}``, ``${lambwright.environment}``, ``${lambwright.function}`` and
``${lambwright.version}``, so the project, Environment and Function names are never typed
twice.

- ``${lambwright.function}`` is valid only inside a Function's section. Elsewhere it is an
  error, and an unknown ``${lambwright.x}`` lists the known names.
- The bare ``${environment}`` and ``${version}`` remain as aliases.
- Replacements work in the values of Function settings and their overrides, ``image``, the
  ``terraform.statefile`` URL, ``env_files`` paths and a Secret's KMS key; not in a mapping
  key, ``project`` or an Environment's ``profile`` or ``region`` (corrected by ADR 0008).
- ``${env.*}`` and ``${terraform.*}`` are not replaced inside ``env_files`` paths, because
  the paths are needed before either is available (ADR 0005).

Considered
----------

- **``${lookup.X}``:** says less about the source than ``${terraform.X}``, which makes it
  clear at the point of use that the value came from the statefile.
- **Undeclared names** (``${terraform.<output>}`` reads any output in the state): less to
  type, but the available names are invisible in the file and a typo is found only at run
  time.
- **A list of statefiles** (the earlier draft): more general, but deployfish gets by with
  one and it forces a rule for the same output name in two files.
- **Deriving the workspace path** (``env:/<environment>/<key>``): hides where the state
  lives and breaks for any stack that does not follow the convention.
- **A ``{environment}`` form in the URL** (as in deployfish): a second spelling of the same
  thing, and it cannot be used anywhere else in the file.
- **Bare placeholders only:** they cannot say "the project" without a reserved word, and
  the project name is the likeliest thing to be mistyped.

Consequences
------------

- A project reads one Terraform statefile. A second one needs a decision.
- The config names every Terraform output it uses. Adding one means adding a line to
  ``lookups:``.
- Reading the state needs S3 access through ``profile`` and ``region`` (or the default
  chain). In CodeBuild that is the build role.
- Lambwright reads the state and never writes or applies it, as before (see ``CONTEXT.md``,
  Statefile).
