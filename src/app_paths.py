"""Resource and writable-directory helpers shared across SoftHMI modules."""

from __future__ import annotations

import sys
from pathlib import Path


def _dev_root() -> Path:
    """Return the repository root in dev mode (handling ``src/app_paths.py``)."""
    here = Path(__file__).resolve().parent
    return here.parent if here.name == "src" else here


def bundled_resource_path(relative_path: str) -> Path:
    """Resolve the built-in asset path inside _MEIPASS (or repo root in dev)."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        return Path(getattr(sys, "_MEIPASS", exe_dir)) / relative_path
    return _dev_root() / relative_path


def resource_path(relative_path: str) -> Path:
    """Resolve runtime assets, allowing side-by-side overrides next to SoftHMI.exe."""
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        override = exe_dir / relative_path
        if override.exists():
            return override
        return Path(getattr(sys, "_MEIPASS", exe_dir)) / relative_path
    return _dev_root() / relative_path


def writable_app_dir() -> Path:
    """Return writable base directory (beside SoftHMI.exe when frozen, or repo root)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return _dev_root()
