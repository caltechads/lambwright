from __future__ import annotations

from typing import Literal


class LambwrightError(Exception):
    """Base exception for all lambwright errors."""


class ConfigurationError(LambwrightError):
    """Raised when settings or configuration fails."""


class PreflightError(ConfigurationError):
    """Raised when Preflight reports an error before a Release.  Exit code 2."""


class FileError(LambwrightError):
    """Raised when file I/O operations fail."""


class ReleaseError(LambwrightError):
    """Raised when a Release, Promote or Demote fails.  Exit code 1."""


class ReleaseTimeout(LambwrightError):
    """Raised when a wait ran out while Lambda was still working.  Exit code 3."""


class ConflictError(LambwrightError):
    """Raised when ``--expect-live`` does not match the live Version.  Exit code 4."""


class SecretWriteError(LambwrightError):
    """Raised when writing a Secret fails part-way.  Exit code 1."""


class StateAccessError(LambwrightError):
    """
    Raised by the state gateway when S3 cannot be read, with the kind of failure.

    Args:
        kind: Which failure it was.
        detail: A short, credential-free description (an AWS error code, or the
            scrubbed AWS error text for ``other``).

    """

    def __init__(
        self,
        kind: Literal[
            "no_profile",
            "no_credentials",
            "expired",
            "sso_expired",
            "no_bucket",
            "no_key_or_denied",
            "other",
        ],
        detail: str,
    ) -> None:
        """
        Keep the kind and the detail.

        Args:
            kind: Which failure it was.
            detail: A short, credential-free description.

        """
        super().__init__(f"{kind}: {detail}")
        #: Which failure it was.
        self.kind = kind
        #: A short, credential-free description.
        self.detail = detail


class StateReadError(ConfigurationError):
    """Raised when the Terraform state cannot be read, or lacks a needed output."""
