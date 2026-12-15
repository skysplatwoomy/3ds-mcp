"""Python SDK for a paired 3ds-mcp resident service."""

from .client import Console
from .config import from_config
from .protocol import Error, discover
from .vision import Observation

__all__ = ["Console", "Error", "Observation", "discover", "from_config"]
