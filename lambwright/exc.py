from __future__ import annotations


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
