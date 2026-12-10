"""Model for the ``terraform:`` block of ``lambwright.yml``."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TerraformConfig(BaseModel):
    """Read-only access to one Terraform statefile, for ``${terraform.NAME}``."""

    model_config = ConfigDict(extra="forbid")

    #: ``s3://<bucket>/<key>``; ``${lambwright.*}`` is replaced.
    statefile: str
    #: AWS profile used to read the statefile.
    profile: str | None = None
    #: AWS region of the statefile bucket.
    region: str | None = None
    #: ``NAME`` used in ``${terraform.NAME}`` mapped to the output name in the state.
    lookups: dict[str, str] = Field(default_factory=dict)

    @field_validator("statefile")
    @classmethod
    def _statefile_is_s3_url(cls, value: str) -> str:
        """
        Require ``s3://<bucket>/<key>`` with a non-empty bucket and key.

        Args:
            value: The configured statefile URL.

        Returns:
            The unchanged URL.

        Raises:
            ValueError: If the URL is not ``s3://<bucket>/<key>``.

        """
        bucket, _, key = value.removeprefix("s3://").partition("/")
        if not value.startswith("s3://") or not bucket or not key:
            # Never echo ``value``: no value from the file is printed.
            msg = "statefile must be s3://<bucket>/<key> with a bucket and a key"
            raise ValueError(msg)
        return value

    @field_validator("lookups")
    @classmethod
    def _lookup_names_are_identifiers(cls, value: dict[str, str]) -> dict[str, str]:
        """
        Require each lookup name to match ``[A-Za-z_][A-Za-z0-9_]*``.

        Args:
            value: The configured lookups.

        Returns:
            The unchanged lookups.

        Raises:
            ValueError: If a lookup name is not a plain identifier.

        """
        for name in value:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                msg = f"lookup name {name!r} must match [A-Za-z_][A-Za-z0-9_]*"
                raise ValueError(msg)
        return value
