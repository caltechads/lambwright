# The import order is deliberate: the command group in ``.cli`` must exist before the
# other modules register their commands on it, and the order sets the help order.
# ruff: noqa: I001
from __future__ import annotations

from .cli import *  # noqa: F403

# Import the other cli modules here, after the cli module

from . import release as _release  # noqa: F401
from . import validate as _validate  # noqa: F401
from . import plan as _plan  # noqa: F401
from . import show as _show  # noqa: F401
from . import secrets as _secrets  # noqa: F401
