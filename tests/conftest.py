"""Load the HA-independent modules of the integration without importing Home Assistant."""

from __future__ import annotations

import sys
import types
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent.parent / "custom_components" / "roomflow_vacuum"


def _stub_package(name: str, path: Path) -> None:
    """Register a package whose __init__ is never executed (it imports Home Assistant)."""
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules[name] = module


_stub_package("custom_components", PACKAGE_DIR.parent)
_stub_package("custom_components.roomflow_vacuum", PACKAGE_DIR)
