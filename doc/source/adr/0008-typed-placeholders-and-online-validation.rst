ADR 0008: Placeholders can stand in for typed values, and validate reads the state
==================================================================================

Status: proposed in the design session; not yet implemented. It amends
:doc:`0006-declared-terraform-lookups-and-lambwright-replacements` (a list, map or null
Terraform output was an error wherever it was used) and changes what ``validate`` reads.

Context
-------

The file is parsed into pydantic models before any placeholder is filled in, so a field
typed ``int`` cannot hold ``${terraform.mem}`` and a field typed ``list[str]`` could not
hold ``${terraform.subnets}``. Placeholders therefore work only in string fields, and a
list or map output is refused everywhere. The settings that will need lists (VPC subnet
and security group IDs) are the ones Terraform produces as lists, and deployfish accepts
``security_group_ids: ${terraform.sgs}``. Separately, ``validate`` runs offline by default
and answers every ``${terraform.X}`` with the text ``<terraform.X>``, so it cannot check a
value that comes from Terraform.

Decision
--------

**One model hierarchy, and a field type that accepts a placeholder.** Each Function
setting is declared as ``Templated[T]``: a value of type ``T``, or a string that contains
``${...}``. A literal is fully validated when the file loads, so ``memory: 99999`` fails
at once. A placeholder is not checked until it has a value. The bounds belong inside the
type, ``Templated[Annotated[int, Field(ge=128, le=10240)]]``, because a bound on the union
itself cannot be applied to the placeholder alternative.

**Resolve, then validate again through the same models.** ``resolve`` fills the
placeholders in each Function, merges any override, and validates the result against the
same models with the context ``resolved=True``. In that mode the placeholder alternative
is rejected, so a typed field (``memory``, a list) that received text which still contains
``${...}`` fails as the wrong type. A text field accepts any string: substitution is a
single pass and a substituted value is never expanded again, so an Env value such as
``Hello ${name}`` is kept as written. There is no escape syntax, and none is needed
while a value is never expanded twice. ``FunctionSpec`` stays the strict result that the
rest of lambwright consumes.

**What a placeholder produces.**

- Only a whole-value ``${terraform.X}`` can produce a list, map or null. The whole value
  means the entire YAML value is exactly one placeholder, as in
  ``security_group_ids: ${terraform.sgs}``.
- Every other placeholder produces text: a string, number or boolean Terraform output,
  every ``${env.X}``, every ``${lambwright.X}``, and any placeholder that has other text
  around it. Pydantic then converts text to the field's type in lax mode (``"256"`` to
  ``256``, ``"true"`` to ``True``). Lax mode is generous: ``"256.0"`` and ``"1_024"`` are
  accepted for an integer, and ``"yes"``, ``"on"`` and ``"1"`` for a boolean. A list or map output used inside longer text is an
  error that names the output.
- An element of a list must produce a scalar. A list-valued placeholder inside a list is
  an error and is never spliced.
- A ``null`` output means "not set", the same as leaving the key out, for a Function
  setting. A setting that has a default uses it; a required setting is an error that names
  the placeholder and the output; in a ``per_environment_overrides`` entry it means no
  override. A literal ``null`` is accepted exactly where it is today, in ``description`` and
  in any field of an override, and means "not set" or "no override"; ``handler`` is required
  on every Function (there is no project-wide ``package`` to derive a default from), so a
  null or missing one is an error; in a base ``memory``, ``timeout``, ``ephemeral_storage`` or ``environment`` it stays an error. A
  ``null`` in a Secret's ``kms_key_arn`` or
  ``default_kms_key_arn`` is always an error, so that a switched-off module can never
  change the key a Secret is encrypted with. A ``null`` inside a list or map that came
  from Terraform is an error that names the output and the key or position, wherever the
  value is used; only a literal ``KEY: ~`` in an override's ``environment`` removes a
  variable.
- A string, number or boolean inside a Terraform list or map becomes text the same way, so a
  map ``{"PORT": 5432}`` is valid for ``environment`` and a list of numbers is converted by
  the field's own type.

**Whole value, exactly.** The value, after YAML has parsed it, is one ``${terraform.X}``
and nothing else. A block scalar (``|``) ends in a newline, so it is text, not a whole
value. In YAML a flow list or map that contains ``${`` must be quoted
(``["${terraform.a}", sg-1]``), because the unquoted form is not valid YAML.

**Where a placeholder is replaced at all.** Only in the values of Function settings and
their overrides, ``image``, ``terraform.statefile`` and ``env_files`` paths (lambwright
replacements only), and a Secret's KMS key. Never in a mapping key, and never in
``project`` or ``environments``. This corrects ADR 0006's "anywhere in the
file", which was never true.

**Where a placeholder can stand in for a typed value.** In every Function setting and in
``per_environment_overrides``: ``description``, ``handler``, ``memory``, ``timeout``,
``ephemeral_storage``, the ``environment`` map as a whole and each of its values.
``image`` takes text placeholders only: ``${env.*}`` from the Environment's Env files,
scalar ``${terraform.*}``, and every ``${lambwright.*}`` except ``function``.
Placeholders that need Terraform are refused, at load and with a message that says
why, anywhere a value is needed before the state can be read: ``project``,
every mapping key, ``environments.*``, the ``terraform:`` block, ``env_files`` and the
structure of a ``secrets:`` section. A Secret's ``kms_key_arn`` and
``default_kms_key_arn`` still take ``${terraform.X}`` as text.

**Overrides merge maps.** A ``per_environment_overrides`` entry merges a map such as
``environment`` into the Function's, key by key, and replaces scalars and lists. This
changes the earlier behaviour, in which an override's ``environment`` replaced the whole
map; a base variable that an override used to drop now stays, so the change is announced
in the changelog. In an override's ``environment`` a key set to ``null`` removes that
variable for that Environment.

The order is fixed: fill the placeholders of the base and of the override, merge, add the
injected Secrets, then check for a clash. The clash check runs on the final map, so a
variable that came from a Terraform map is checked too, and a Secret never silently
overwrites a variable.

**validate reads the state.** ``validate`` always reads the Terraform state when the
Environment it checks uses any ``${terraform.X}``, so every value is checked. There is no
offline mode: ``--terraform`` and the stand-in that answered ``<terraform.X>`` are removed.
A config with no ``${terraform.X}`` still needs no S3 access, and ``schema`` needs none. If
the state cannot be read, ``validate`` fails with one error, and with only that error:
any other problem found in the same run is dropped, so the state message cannot be lost
among them. It is the error that gives the statefile and the ``${lambwright.environment}`` it was
built from, the profile and region used and the setting they came from, a reason in plain
words, and one thing to check. It never prints a credential or any of the object. The
failures it tells apart: a profile that is not configured, missing or expired credentials,
a missing bucket, access denied, a file that is not a Terraform state, and an output that
is not in the state (the error then lists the names of the outputs the state has, closest
first; no value is printed). S3 answers a missing key with "access denied" when the caller
lacks ``s3:ListBucket``, so the two share one message that names both causes. The session
is built inside the same guard as the read, so an unconfigured profile is reported the same
way.

**Errors name the placeholder, never the value.** When a value fails validation, lambwright
turns pydantic's errors into one message per field, not the two or three that a union
produces. It gives the field path, what was wrong, and the placeholder that filled it, for
example ``functions.hello.memory: expected an integer, got text, from ${env.MEMORY}``. When
the placeholder sits in an override, the path says so
(``functions.hello.per_environment_overrides.prod.memory``). No value is printed, resolved
or literal, because an ``${env.X}`` value may be a secret and a literal may be too; this is
what ``hide_input_in_errors`` already does for ``FunctionConfig``, and it now also covers
``FunctionOverride``. Every string, and every number of four or more characters, inside a
sensitive Terraform list or map is masked in every message, in the same forms as a sensitive scalar. The keys of a sensitive
map are not masked, since they are names, not values.

Considered
----------

- **A separate "raw" model and a "resolved" model** (the deployfish approach): clear, but
  every setting is declared twice and the two can drift apart. One hierarchy re-validated
  after substitution declares each field once.
- **Validating only after substitution:** simplest, but ``memory: 99999`` would not fail
  until ``resolve``, and an error in a literal would depend on whether Terraform could be
  read.
- **Passing every Terraform output through as its own type:** more exact, but a number
  output used for a ``str`` field (a description) would fail pydantic's strict-looking
  string check, and ``${env.X}`` needs text-to-type conversion anyway.
- **Splicing a list placeholder into a surrounding list:** more flexible, but it makes
  ``list[list[str]]`` ambiguous, and the same result is available by listing the
  scalar outputs.
- **Splitting ``${env.X}`` on commas to make a list:** a guess about the separator, so no.
- **An ``--offline`` mode for ``validate``:** it would let a run pass without checking the
  values that come from Terraform. Every command except ``schema`` needs AWS access, and
  ``validate`` is a pre-check before a release.
- **Replacing a map in an override:** simple, but an override must then repeat every
  variable, and a forgotten one disappears without a message.
- **Treating ``null`` as an error:** strict, but Terraform modules that are switched off
  emit ``null``, and "not set" is what a switched-off optional setting means.
- **Printing the resolved value in a failure,** masked when Terraform marked it sensitive:
  easier to debug, but an ``${env.X}`` value cannot be known to be sensitive.

Consequences
------------

- ``validate`` needs credentials for the state bucket whenever the file uses
  ``${terraform.X}``. A pre-commit hook or CI job without them gets the state error and
  nothing else.
- Adding a Function setting that takes a list (VPC subnets and security groups) needs
  only a field of type ``Templated[list[str]]``, plus the places that apply and show
  it (the gateway write and read, the plan diff, ``status``). Those belong to a later
  decision.
- A sensitive output that lands in a Function's ``environment:`` is readable in the Lambda
  console and in ``GetFunctionConfiguration``, as it is today. Secrets exist to avoid
  that; lambwright does not warn about it.
- The JSON Schema shows a typed field as the type or a string that holds a placeholder.
- A literal can no longer fail late: a bad value is rejected as the file loads.
