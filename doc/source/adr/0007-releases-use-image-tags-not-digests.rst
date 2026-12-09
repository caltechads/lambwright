ADR 0007: Releases use image tags, not digests
==============================================

Status: accepted in the design session and implemented. It changes the draft in
``docs/spec/v1.md``, which had the Release resolve the tag to an ECR digest.

Decision
--------

A Release sends the Image reference as ``<repository>:<tag>``, where the tag is the project
version from ``pyproject.toml``. The reference must be
``<12-digit account>.dkr.ecr.<region>.amazonaws.com[.cn]/<repository>:<tag>``; a digest, an
untagged reference or a non-ECR host is rejected by the Preflight tag check. Preflight checks that the tag exists in ECR. Lambwright
does not resolve a digest, and does not send ``<repository>@sha256:...``.

Considered
----------

- **Resolving the tag to a digest** and updating the Function with it: immune to a tag being
  moved between the check and the update. A digest cannot be read by a person, so ``plan``
  and ``status`` output and the Version descriptions would show hashes instead of the
  version a person released.

Consequences
------------

- Every Release, ``plan`` and ``status`` line shows the project version, which is what
  people look for.
- An Image stays the same only while its ECR tag does. That depends on tag immutability on
  the repository (the Terraform setting ``image_tag_mutability = "IMMUTABLE"``). The owner
  enforces immutable tags in their team's repositories, but other people who use
  Lambwright with their own ECR repositories may not, and not everybody understands why
  immutable tags matter. In a mutable repository a Release can resolve a tag to a
  different Image than the one ``plan`` reviewed. Decision: Lambwright does not check or
  warn about mutability. Instead the documentation explains the risk and recommends that
  every repository used with Lambwright has immutable tags, which is also the better
  security practice: AWS Security Hub reports an ECR repository with mutable tags as a
  finding.
- The tag check calls ECR ``BatchGetImage`` (IAM ``ecr:BatchGetImage``, not
  ``ecr:DescribeImages``) against the session's own registry. An Image in another account's
  registry may be reported missing; this is a known limitation (see the spec's Open items).
- Lambda still pins the image it resolved when it updates the Function. The resolved
  digest is reported on the Function's code (``ResolvedImageUri``) if it is ever needed;
  this has not been checked against AWS here.
