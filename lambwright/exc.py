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


class AlarmReadError(LambwrightError):
    """
    Raised by the CloudWatch gateway when Alias alarms cannot be read.

    Args:
        code: The AWS error code, or the botocore error class name.
        message: The AWS error message, or the botocore error text.

    """

    def __init__(self, code: str, message: str) -> None:
        """
        Keep the code and the message.

        Args:
            code: The AWS error code, or the botocore error class name.
            message: The AWS error message, or the botocore error text.

        """
        super().__init__(f"{code}: {message}")
        #: The AWS error code, or the botocore error class name.
        self.code = code
        #: The AWS error message, or the botocore error text.
        self.message = message


class PromoteStoppedError(ReleaseError):
    """
    Raised when a gradual Promote stopped before reaching 100%.

    Args:
        text: The full message to show the user.
        function: The Function that was being Promoted.
        cause: Why the Promote stopped.
        pct: The traffic percentage the new Version had reached.
        new: The Version being Promoted.
        prior: The Version it replaced.
        demote_failed: Whether the automatic Demote also failed.

    """

    def __init__(  # noqa: PLR0913
        self,
        text: str,
        *,
        function: str,
        cause: str,
        pct: int,
        new: str,
        prior: str,
        demote_failed: bool,
    ) -> None:
        """
        Keep the message and the facts of the stop.

        Args:
            text: The full message to show the user.

        Keyword Args:
            function: The Function that was being Promoted.
            cause: Why the Promote stopped.
            pct: The traffic percentage the new Version had reached.
            new: The Version being Promoted.
            prior: The Version it replaced.
            demote_failed: Whether the automatic Demote also failed.

        """
        super().__init__(text)
        #: The Function that was being Promoted.
        self.function = function
        #: Why the Promote stopped.
        self.cause = cause
        #: The traffic percentage the new Version had reached.
        self.pct = pct
        #: The Version being Promoted.
        self.new = new
        #: The Version it replaced.
        self.prior = prior
        #: Whether the automatic Demote also failed.
        self.demote_failed = demote_failed
