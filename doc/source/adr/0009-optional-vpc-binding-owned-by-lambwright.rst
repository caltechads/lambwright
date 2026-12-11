ADR 0009: A Function's VPC binding is optional and owned by lambwright
=======================================================================

Status: accepted. It builds on :doc:`0002-terraform-owns-function-existence-only` (lambwright
owns configuration) and :doc:`0008-typed-placeholders-and-online-validation` (a list setting
is a ``Templated[list[str]]`` filled from ``${terraform.X}``), and it depends on
``terraform-caltech-commons`` ADR 0035 (see Consequences).

Context
-------

A Function that must reach a private network (a database, an internal API) has to run in a
VPC: in some subnets, with some security groups. Lambwright cannot do that today. Lambda
holds the binding as ``VpcConfig`` on ``$LATEST`` and on each published Version, so it is
part of what a Release publishes and a Demote restores. Under ADR 0002 that makes it
lambwright's to own, not Terraform's.

Botocraft already supports it. ``LambdaFunction.VpcConfig`` is a ``LambdaFunctionVpcConfig``
(``SubnetIds``, ``SecurityGroupIds``, ``Ipv6AllowedForDualStack``), and
``LambdaFunctionManager.update`` passes it to ``update_function_configuration``. Lambda
treats that call as a partial update, and botocraft drops ``None`` fields, so an unset
``VpcConfig`` leaves the existing binding as it is. Empty ``SubnetIds`` and
``SecurityGroupIds`` survive botocraft's ``exclude_none`` (checked), and are the documented
way to remove a binding (confirmed against AWS; see Consequences). A response
that carries ``VpcId`` parses, because botocraft allows extra fields. No botocraft change
is needed.

Decision
--------

**An optional ``vpc:`` block on a Function.** Two required lists:

.. code-block:: yaml

   functions:
     hello:
       handler: myapp.functions.hello.handler
       vpc:
         subnets: ${terraform.subnets}
         security_groups: ${terraform.security_groups}

Each list is a ``Templated[list[str]]`` (ADR 0008): a literal is validated when the file
loads, a placeholder after it is filled, through the same model. A list needs at least one
item; ``subnets`` takes at most 16 and ``security_groups`` at most 5 (Lambda's limits); an
item is a non-empty string and the same ID may not repeat. Any other key is an error
(``extra="forbid"``). The format of an ID and whether it exists are not checked.
``Ipv6AllowedForDualStack`` is not exposed.

**The file is the whole truth about the binding.** A Function with no ``vpc:`` block has no
VPC binding. Deleting the block unbinds the Function on its next Release. A binding made by
hand in AWS is removed the same way. ``index.rst`` already tells users to mirror a hand
change in the file, and ``ownership.rst`` will say so too, with this change.

**A bound Function always sends its ``VpcConfig``; an unbound one sends empty lists only
when live is bound.** ``ReleaseService`` reads the live configuration with
``get_live_configuration`` immediately before ``update_configuration``, after the Image
update has settled, and decides ``send_vpc``: true when the file has a ``vpc:`` block, and
for a Function without one true only when live is bound. A live ``VpcConfig`` that is
missing, or has empty lists, is unbound. The gateway takes it as
``update_configuration(spec, *, send_vpc)``. If ``send_vpc`` is true, the model sent to AWS
carries ``VpcConfig`` (empty lists when the file has no ``vpc:``); if not, ``VpcConfig``
stays ``None`` and is not sent. Resending an identical binding took 2 to 6 seconds in the
probe (see Consequences), and it makes a re-run safe after a Release whose binding failed
and left ``$LATEST`` showing the requested value. A Function that was never bound never
receives an empty ``VpcConfig``. The decision lives in the service, so a fake gateway
exercises it; the gateway only builds the payload.

Plan and Release share one comparison, made by a stateless ``VpcBindingClassifier`` in
``lambwright.services`` (subnets and security groups as sets, so order does not matter;
it lives in a service because it reads ``LiveConfiguration``, which a model may not
import), and one reading of "bound" (a non-empty live subnet list). Release classifies a
Function from the file and the live read: ``binding`` when the file has a ``vpc:`` block
and live is unbound, ``rebinding`` when both are bound and the sets differ, and
``unbinding`` when the file has no block and live is
bound. Release prints that word for the Function. An identical resend is silent, because
nothing changed.

``wait_updated`` takes ``vpc_change: bool = False``, and ``ReleaseService`` passes
``send_vpc``. When it is true the gateway calls the waiter with a larger ``max_attempts``,
taken from a ``Settings`` field (default 900 attempts of 1 second). The wait that follows
``update_code`` keeps the default. A Version is published only after Lambda has applied the
new binding.

**A Function is bound in every Environment or in none.** An Environment may override the
subnet and security group IDs but not whether the Function is bound, so test and prod stay
alike. ``per_environment_overrides.<env>.vpc`` has the same two keys, both optional, and is
merged into the Function's block key by key (a list replaces a list). A validator on
``FunctionConfig`` refuses an override ``vpc`` when the Function has no ``vpc:`` block, and
the message says why. Because ``${terraform.X}`` already gives each Environment its own
values (each has its own Statefile), an override is needed only for hardcoded IDs that differ
between Environments. A ``null`` for a ``vpc`` key in an override, written or from a
``${terraform.X}``, means no override of that list, as it does for any override
setting. ``merge_settings`` deletes a nested key whose override value is ``None``, which is right for ``environment`` and
wrong here, so ``None`` keys of ``vpc`` are dropped from the filled override before the
merge. An override ``vpc: {}`` therefore changes nothing. A ``null`` for a ``vpc`` key in
the Function's own block is an error that names the placeholder, since both lists are
required. The merged ``vpc`` is validated as the full block, after the placeholders are
filled; the parity validator runs at load, on the file as written.

**Plan shows the change.** ``LiveConfiguration`` gains ``subnets`` and ``security_groups``
(empty when unbound), filled from the same read. ``PlanService`` reports ``vpc.subnets`` and
``vpc.security_groups`` as ordinary changes, compared as sorted lists, so a hand-bound
Function that the next Release would unbind is visible in ``plan`` first. The IDs are not
secrets, but go through the same masking as every other value.

**Shapes.** ``VpcSettings`` is the Function's block (two required ``Templated`` lists),
``VpcOverride`` the same with both optional, ``VpcSpec`` the resolved block on
``FunctionSpec`` (``vpc: VpcSpec | None``, ``None`` when unbound). The payload for a
binding is ``VpcConfig={"SubnetIds": [...], "SecurityGroupIds": [...]}``, and for an
unbinding the same with two empty lists (both checked with botocraft's models).
``LiveConfiguration`` gains ``subnets`` and ``security_groups``, defaulting to empty so
existing constructions still work. Errors in ``vpc`` keep their path, including for the
base block, and the "from ``${terraform.X}``" hint.

**Failures.** Lambda reports a bad VPC update in two ways. It may refuse the call at once
(the probe saw this for a missing subnet and a malformed security group; a role without the
network permissions may be refused at once or only afterwards), or accept it and fail it
afterwards (not reproduced in the probe). A late failure shows as a failed
``LastUpdateStatus`` with a reason code such as ``InvalidSubnet`` or
``InsufficientRolePermissions`` and surfaces as a waiter error from ``wait_updated``. In both
cases Release stops before ``publish_version``, so no new Version exists and ``live`` does
not move, but ``$LATEST`` already holds the new Image (``update_code`` ran first) and may
hold the failed binding. When the call or the wait fails after ``VpcConfig`` was sent, the
error also names the Function and ``vpc``. A re-run decides again from the file and a fresh
live read, and resends a binding.

One gap is accepted. A binding is resent on every Release, but an unbinding is sent only
when live reads as bound. If an unbinding fails late and ``$LATEST`` then reads as unbound
while Lambda still holds the old binding, the next Release sends nothing for a Function
with no ``vpc:`` block, and ``plan`` shows no change. No such late failure was seen in the
probe, and the facts are not known, so this ADR does not design around it. If it is ever
seen, the fix is to send empty lists whenever the Function has no ``vpc:`` block and its
last update did not succeed.

Considered
----------

- **A project-wide default ``vpc:``.** Less repetition, but it adds a Function-defaults layer
  to the merge and a second place for an opt-out. The file has no such layer today. It can
  be added later without breaking a ``vpc:`` block.
- **Absent means "not managed".** Release would send nothing and leave AWS as it is. That
  makes unbinding a separate act, and a Plan cannot tell "unbound on purpose" from
  "someone else's business". Rejected: the file is the truth, as for every other setting.
- **Send ``VpcConfig`` only when it differs from live, in every case.** It saves one
  identical call for a bound Function, but after a Release whose binding failed late,
  ``$LATEST`` may show the requested binding and the next Release would not resend it.
- **Always send ``VpcConfig``, with empty lists for an unbound Function.** One rule and no
  live read, but every Release of every non-VPC Function would carry an empty ``VpcConfig``
  and so a needless write to every such Function. A Function never bound would also read
  back with empty lists instead of ``None``, so what live shows would change for all of
  them.
- **A per-Environment opt-out** (``vpc: {enabled: false}`` or a null sentinel). Unneeded:
  the team's rule is that test and prod match, and a null that removes would clash with the
  rule that a ``null`` in an override means no override.
- **Checking subnets, security groups and the role through botocraft's EC2 and IAM models
  in Preflight.** Lambda already rejects each of them before a Version is published. A
  Preflight check would need EC2 and IAM read access in every Environment and would not
  cover everything. It belongs to a separate plan that checks every AWS resource a file
  names (the Image in ECR, KMS keys, VPC IDs), so this decision does not make one-off
  checks.
- **``subnet_ids`` and ``security_group_ids``** (deployfish's names, and the AWS API's
  ``SubnetIds``): longer, with no gain. ``CONTEXT.md`` already says ``subnets`` and
  ``security_groups``, and ADR 0006's example Lookup is named ``subnets``.

Consequences
------------

- A Function that someone bound by hand, and that has no ``vpc:`` block, is unbound by its
  next Release. This is intended and is announced in the changelog. ``plan`` shows it first.
- A bound Function needs more than lambwright provides, all of it Terraform's or the
  network's, and all of it owned by ``terraform-caltech-commons`` ADR 0035: an execution
  role with the ENI permissions (the module always attaches
  ``AWSLambdaVPCAccessExecutionRole``, since it cannot know which Functions are bound),
  ``vpc_config`` in the Shell's ``ignore_changes`` (it is there; the module has no
  ``subnet-ids`` or ``security-group-ids`` and creates the Shell outside any VPC), and a
  route from the subnets to SSM, KMS and any other AWS API the Function calls (NAT or
  endpoints). The caller that sets the binding needs ``ec2:DescribeSecurityGroups``,
  ``DescribeSubnets``, ``DescribeVpcs`` and ``GetSecurityGroupsForVpc`` (the CodeBuild role,
  ADR 0033). Lambwright checks none of it. ADR 0035 also warns that a Function bound by
  lambwright keeps its ENIs, so Terraform cannot destroy the subnets and security groups it
  uses until the Function is gone; that stays Terraform's to document.
- A Function's binding can be set for the first time only by lambwright, so a project
  that is bound has two facts to keep in step: the ``vpc:`` block and the Terraform that
  creates the subnets and groups. ``${terraform.X}`` lookups keep them in step.
- A published Version keeps the binding it was released with. A Demote returns ``live`` to a
  Version with its old binding, and does not re-apply it to ``$LATEST``.
- The JSON Schema from ``lambwright schema`` shows ``vpc`` and its two lists with no extra
  work.
- Confirmed against AWS (``us-west-2``, a throwaway zip Function; container Functions were
  not probed; botocraft 0.37.3, and 0.37.4 for a qualified ``get`` of a published Version,
  which returned its configuration): a Function never bound reads ``VpcConfig`` as
  ``None``; empty lists sent to it are accepted, after which it reads as empty lists; a binding is applied by
  ``update_function_configuration`` and reads back; an update that omits ``VpcConfig`` leaves
  the binding in place; empty lists remove a binding; a published Version carries the
  binding it was published with; a subnet that does not exist, and a malformed security
  group ID, are refused at the call (``InvalidParameterValueException``) and leave
  ``$LATEST`` unchanged.
  Not exercised: a failure Lambda reports only afterwards (``InsufficientRolePermissions``,
  ``SubnetOutOfIPAddresses``), which the Failures section describes from botocraft's model.
- **Botocraft 0.37.4 or later is required.** 0.37.2 typed
  ``LambdaFunction.LastUpdateStatusReasonCode`` as a ``Literal`` of botocore's 37 values, so
  the reason code ``Creating`` that AWS returns while a VPC update is applied made
  ``update`` raise after Lambda had accepted the call. 0.37.3 types it as ``str``. 0.37.4
  also lists tags on the unqualified ARN when ``get`` is given a ``Qualifier``; 0.37.3 raised
  ``InvalidParameterValueException`` from ``ListTags`` there, and lambwright's
  ``get_environment`` (used by ``secrets diff``) makes that call. The ``botocraft`` floor in
  ``pyproject.toml`` moves to ``0.37.4``.
- **A first bind is slow, and the wait must allow for it.** Binding a Function for the
  first time took about 182 seconds to reach ``LastUpdateStatus=Successful`` in the probe
  (ENI creation), in two runs. Re-sending an identical binding, an unrelated update on a
  bound Function and an unbind each took 2 to 6 seconds. ``wait_updated`` uses botocore's
  ``FunctionUpdatedV2`` waiter, whose default allows about 300 seconds, so a slow bind
  could time out. ``wait_updated(name, *, vpc_change=True)`` therefore passes a larger
  ``max_attempts`` (``Settings``, default 900) when the update carried ``VpcConfig``.
- ``Ipv6AllowedForDualStack`` is not exposed. Sending a binding sends only the two lists,
  so a value set by hand on a Function falls back to Lambda's default on the next Release
  of a bound Function, because the binding is sent every time. It follows from the file being the whole truth.
- Not decided here: checking that the IDs exist and match, and refusing or warning before
  an unbinding. An unbinding is shown by ``plan`` and named in Release's output, and that
  is all.
