"""Embedded Qt Designer launcher and editable UI file helper for SoftHMI."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def find_designer_executable() -> Path | None:
    """Locate bundled Qt Designer (frozen) or PySide6 designer executable (dev)."""
    exe_name = "designer.exe" if sys.platform == "win32" else "designer"
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        candidate = meipass / "PySide6" / exe_name
        if candidate.exists():
            return candidate
        alt = Path(sys.executable).resolve().parent / "PySide6" / exe_name
        return alt if alt.exists() else None

    try:
        import PySide6

        candidate = Path(PySide6.__file__).resolve().parent / exe_name
        if candidate.exists():
            return candidate
    except Exception:
        pass
    return None


def ensure_editable_ui_files(
    writable_dir: Path,
    bundled_ui: Path,
    bundled_qss: Path,
) -> Path:
    """Ensure editable ``main_window.ui`` and ``styles.qss`` exist in ``writable_dir``."""
    writable_dir.mkdir(parents=True, exist_ok=True)
    target_ui = writable_dir / "main_window.ui"
    target_qss = writable_dir / "styles.qss"

    if not target_ui.exists() and bundled_ui.exists():
        shutil.copy2(bundled_ui, target_ui)
    if not target_qss.exists() and bundled_qss.exists():
        shutil.copy2(bundled_qss, target_qss)
    return target_ui


def launch_designer(ui_path: Path) -> subprocess.Popen[bytes]:
    """Launch Qt Designer with ``ui_path`` using bundled Qt6 DLLs and plugins."""
    designer_exe = find_designer_executable()
    if designer_exe is None:
        raise FileNotFoundError(
            "Qt Designer (designer.exe) was not found in this SoftHMI build or Python environment."
        )

    qt_dir = designer_exe.parent
    env = os.environ.copy()
    env["PATH"] = f"{qt_dir}{os.pathsep}{env.get('PATH', '')}"
    plugins_dir = qt_dir / "plugins"
    if plugins_dir.exists():
        env["QT_PLUGIN_PATH"] = str(plugins_dir)

    return subprocess.Popen([str(designer_exe), str(ui_path)], env=env)
