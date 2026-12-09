"""Check that a composed Lambda function name is one AWS Lambda accepts."""

from __future__ import annotations

import re

from lambwright.exc import ConfigurationError

# AWS Lambda ``CreateFunction`` ``FunctionName`` (a name, not an ARN): 1 to 64
# characters matching ``[a-zA-Z0-9-_]+``: letters, digits, hyphen, underscore.
# Nothing else is allowed, and a leading hyphen is legal.
# https://docs.aws.amazon.com/lambda/latest/api/API_CreateFunction.html
#: The longest function name AWS Lambda accepts.
MAX_FUNCTION_NAME_LENGTH = 64
#: One character AWS Lambda accepts in a function name.
_ALLOWED = re.compile(r"[a-zA-Z0-9_-]")
#: How the allowed set is described in messages.
_ALLOWED_TEXT = "letters, digits, hyphens and underscores"


def _illegal(text: str) -> list[str]:
    """
    List the distinct illegal characters of ``text``, in order of appearance.

    Args:
        text: One part of the name.

    Returns:
        Each illegal character once, ``repr``-quoted.

    """
    seen: dict[str, None] = {}
    for char in text:
        if not _ALLOWED.fullmatch(char):
            seen.setdefault(repr(char))
    return list(seen)


def check_function_name(project: str, function: str, environment: str) -> list[str]:
    """
    Find what AWS Lambda would reject in ``<project>-<function>-<environment>``.

    Args:
        project: The project name.
        function: The Function's key in ``functions:``.
        environment: The Environment name.

    Returns:
        One human-readable problem per fault; empty when the name is fine.

    """
    name = f"{project}-{function}-{environment}"
    where = f"function {function!r} ({name!r})"
    problems = []
    parts = {"project": project, "function": function, "environment": environment}
    for label, part in parts.items():
        if not part:
            problems.append(f"{where}: the {label} name is empty")
    if len(name) > MAX_FUNCTION_NAME_LENGTH:
        problems.append(
            f"{where}: {name!r} is {len(name)} characters; AWS Lambda allows at most "
            f"{MAX_FUNCTION_NAME_LENGTH}: shorten the project, function or "
            "environment name"
        )
    for label, part in parts.items():
        bad = _illegal(part)
        if bad:
            problems.append(
                f"{where}: the {label} name contains illegal character(s) "
                f"{', '.join(bad)}; AWS Lambda allows only {_ALLOWED_TEXT}"
            )
    return problems


def require_function_name(project: str, function: str, environment: str) -> None:
    """
    Raise if the composed function name is one AWS Lambda would reject.

    Args:
        project: The project name.
        function: The Function's key in ``functions:``.
        environment: The Environment name.

    Raises:
        ConfigurationError: With every problem, joined by ``; ``.

    """
    problems = check_function_name(project, function, environment)
    if problems:
        raise ConfigurationError("; ".join(problems))
