"""Pin a Function's ``ssm:`` references to the Parameter's current version."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from lambwright.exc import ReleaseError

if TYPE_CHECKING:
    from lambwright.models.config import FunctionSpec
    from lambwright.services.gateway import ParameterGateway

#: An ``ssm:<path>`` reference, optionally already pinned as ``:<version>``.
SSM_REFERENCE = re.compile(r"^ssm:(?P<path>/[^:]+)(?::(?P<ver>\d+))?$")


class SecretPinner:
    """
    Rewrite ``ssm:<path>`` environment values to ``ssm:<path>:<version>``.

    Args:
        gateway: SSM Parameter Store reads.

    """

    def __init__(self, gateway: ParameterGateway) -> None:
        """
        Store the gateway.

        Args:
            gateway: SSM Parameter Store reads.

        """
        #: SSM Parameter Store reads.
        self._gw = gateway

    def pin(self, spec: FunctionSpec) -> FunctionSpec:
        """
        Return a copy of ``spec`` with every unpinned ``ssm:`` reference pinned.

        Args:
            spec: The Function; not modified.

        Returns:
            A new spec. Pinned, non-``ssm:`` and malformed values are unchanged.

        Raises:
            ReleaseError: If a referenced Parameter does not exist (path only).

        """
        versions: dict[str, int] = {}
        environment: dict[str, str] = {}
        for key, value in spec.environment.items():
            match = SSM_REFERENCE.match(value)
            if match is None or match["ver"] is not None:
                environment[key] = value
                continue
            path = match["path"]
            if path not in versions:
                stored = self._gw.get(path)
                if stored is None:
                    msg = (
                        f"{spec.function_name}: Secret parameter {path} does not exist"
                    )
                    raise ReleaseError(msg)
                versions[path] = stored.version
            environment[key] = f"{value}:{versions[path]}"
        return spec.model_copy(update={"environment": environment})
