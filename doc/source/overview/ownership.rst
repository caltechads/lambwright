Who owns what, and why
======================

.. important::

   Read this page before using lambwright. It is the most confusing part of the model, and
   the reason is deliberate. Paths below are those of a project generated from
   cookiecutter-lambda-python-generic.

The short version
-----------------

* **Terraform makes a Function exist.** It creates a placeholder Function (the *Shell*), its
  ``live`` Alias, role, log group and alarms, and then ignores the Function.
* **Lambwright owns everything about what the Function is and does:** the Image, handler,
  memory, timeout, environment variables, secrets, Versions, and where ``live`` points.

If you want to change memory, timeout or an environment variable, edit ``lambwright.yml``
and Release. **Do not edit Terraform.** Terraform will not apply the change and does
not know about it.

.. warning::

   Lambwright owns moving ``live``. Point it at a Version from the console, the AWS CLI,
   or boto3 only in an emergency.

   Lambwright does not undo that move. The Live-move tags still name the last lambwright
   move, and ``show`` hides them once that Version is no longer ``live``, so the screen
   shows no Live move. The alarms still watch the Alias. The next Promote or Demote
   overwrites the Alias and both tags. Terraform leaves the Alias where the emergency
   move put it.

Why not let Terraform do all of it?
-----------------------------------

A Lambda *Version* is an immutable snapshot of code **and** configuration. The Alias
serves a Version, not ``$LATEST``. If Terraform owned memory and timeout, editing them
would change ``$LATEST`` only, and the live Alias would keep serving the old values until
someone also published a Version. Terraform would report success while production
behaved the same. Two tools each owning part of a Version cannot keep it consistent.

So one tool owns the whole Version: lambwright. Each Release publishes a Version with the
complete configuration, which also makes a Demote restore the old configuration, secrets
included, along with the old code.

Why does Terraform create the Function at all?
----------------------------------------------

Because **Triggers need it to exist.** Terraform declares Triggers (EventBridge rules, SQS
mappings, Function URLs) next to the queues and buckets they use. A Trigger targets the
``live`` Alias ARN, and Lambda will not accept a permission or event source mapping for a
Function that does not exist yet. If lambwright created the Function, the first
``terraform apply`` of a Trigger would fail until lambwright had run, and the order of
operations would become Terraform, lambwright, then Terraform again.

Having Terraform create a placeholder first keeps the order simple: Terraform, then the
pipeline builds an Image, then lambwright Releases it.

Why not put secrets in Terraform?
---------------------------------

Anything Terraform manages ends up in its state file, secret values included.
Lambwright writes secrets to SSM Parameter Store directly (``lambwright secrets``), so
they never appear in Terraform code or state. Terraform only grants the role permission to
read them.

Ownership table
---------------

.. list-table::
   :header-rows: 1

   * - Thing
     - Owner
     - Where to change it
   * - Function exists, name, role, log group, alarms, ``live`` Alias
     - Terraform
     - ``terraform/app``
   * - Triggers (schedules, queues, URLs)
     - Terraform
     - ``terraform/app`` (target the ``live`` Alias ARN)
   * - ECR repository, build pipeline
     - Terraform
     - ``terraform/common``
   * - Image, handler, memory, timeout, ephemeral storage
     - lambwright
     - ``lambwright.yml``, then Release
   * - Environment variables
     - lambwright
     - ``lambwright.yml``, then Release
   * - VPC binding (subnets, security groups)
     - lambwright
     - ``lambwright.yml``, then Release
   * - Secrets
     - lambwright
     - ``make secrets``
   * - Versions, where ``live`` points
     - lambwright
     - ``make release``, ``make promote``, ``make demote``
   * - The alarms on the ``live`` Alias that a gradual Promote reads
     - Terraform
     - ``terraform/app``; lambwright only reads them

.. note::

   Lambwright binds a Function to a VPC, but it does not build the network. Terraform
   owns the subnets, the security groups, the role's network permissions and the routes
   out of the subnets (to SSM, KMS and any other AWS service the Function calls).
   Lambwright checks none of it: it passes the IDs in ``lambwright.yml`` to Lambda and
   does not look at whether they exist or whether the Function can use them. If a
   bound Function cannot start or cannot reach a service, look at the Terraform side
   first. See :doc:`/overview/project_file` for the ``vpc:`` block.

The Live-move record
--------------------

A Live move is two tags on the Function. ``lambwright:live`` is the Version ARN, a space,
and the UTC time ``YYYY-MM-DDTHH:MM:SSZ``. ``lambwright:actor`` is the caller ARN. Lambwright
writes them after the Alias update that leaves ``live`` on one Version. A failed tag does
not undo the Alias. When the caller cannot be read, ``lambwright:actor`` is removed first
and ``lambwright:live`` is written only if that removal succeeds.

``demote``, ``promote`` and ``release`` need ``lambda:TagResource`` and
``lambda:UntagResource`` on the Function, and ``sts:GetCallerIdentity`` with ``Resource``
``*``.

The module's ``ignore_changes`` must already list ``tags["lambwright:live"]`` and
``tags["lambwright:actor"]`` before the first Live move. A key missing from that list lets
the next apply delete the record.

Common questions
----------------

*I changed ``memory_size`` in Terraform and nothing happened.*
   Correct. Terraform ignores it by design. Change ``memory`` in ``lambwright.yml`` and Release.

*Terraform wants to change the Function's image or environment.*
   It should not; those are in ``ignore_changes``. If it does, the module is out of date.

*I added a Function to ``lambwright.yml`` but Release says it does not exist.*
   Add its name to ``local.functions`` in ``terraform/app/main.tf`` and apply, so the
   Shell exists. ``lambwright validate`` and ``tests/test_registry.py`` flag the mismatch.

*A gradual Promote was refused because of the alarms. Can lambwright create them?*
   No. The alarms are Terraform's, like the rest of the Shell, and lambwright never creates
   or edits one. A gradual Promote looks for alarms on ``AWS/Lambda`` ``Errors``,
   ``Throttles`` or ``Duration`` with exactly the dimensions ``FunctionName`` and
   ``Resource=<function>:live``, and nothing in ``lambwright.yml`` names them. If it finds
   none, fix the alarms in Terraform. See :doc:`/overview/alias_alarms` for what they must
   look like.

*I bound the Function to a VPC in the Console and Release removed it.*
   The file is the whole truth about a Function's configuration, and that includes its
   VPC binding. A Function with no ``vpc:`` block is unbound by its next Release, whoever
   bound it. If you change the binding by hand, write the same ``vpc:`` block in
   ``lambwright.yml`` as well. ``lambwright plan`` shows the difference before you
   Release, so run it first.

*Why are the names in two places?*
   Terraform cannot read lambwright's file reliably (it has ``${...}`` replacements and
   Terraform-output lookups), and Terraform plans should not change when an environment
   variable does. The name list is the only duplication, and it is checked.
