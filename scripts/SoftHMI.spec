# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone SoftHMI.exe."""

import os
from pathlib import Path

import PySide6
from PySide6.QtCore import QFileSystemWatcher

lite_build = os.environ.get("SOFTHMI_LITE", "").strip().lower() in ("1", "true", "yes")
onedir_build = os.environ.get("SOFTHMI_ONEDIR", "").strip().lower() in ("1", "true", "yes")
pyside6_dir = Path(PySide6.__file__).resolve().parent
designer_binaries = []
if not lite_build:
    for bin_name in (
        "designer.exe",
        "Qt6Designer.dll",
        "Qt6DesignerComponents.dll",
        "Qt6PrintSupport.dll",
        "Qt6Network.dll",
    ):
        candidate = pyside6_dir / bin_name
        if candidate.exists():
            designer_binaries.append((str(candidate), "PySide6"))

hidden_imports = [
    "PySide6.QtUiTools",
    "PySide6.QtXml",
    "PySide6.QtSvg",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtNetwork",
    "shiboken6",
    "pyqtgraph",
    "hmi_widgets",
    "error_codes",
    "config_manager",
    "unit_scaler",
    "designer_launcher",
    "hmi_designer",
    "smc2_reader",
    "smc2_dialog",
    "drive_params_dialog",
    "alarm_manager",
    "user_roles",
    "app_logging",
    "app_paths",
    "aphyt_patch",
    "axis_dialog",
    "axis_manager",
    "drive_snapshots",
    "lab_report",
    "tag_profiles",
    "motion_simulator",
    "sdo_mailbox",
    "plc_transport",
    "native_cip",
    "fins_diag",
    "fins_diag_dialog",
    "plc_worker",
    "tag_watch_dialog",
    "ui_admin",
    "ui_axis",
    "multi_axis_dialog",
    "stage_visualizer",
    "stage_visualizer_dialog",
    "ui_constants",
    "ui_customization",
    "ui_diagnostics",
    "ui_motion",
    "ui_sequence",
    "ui_smc2_drives",
    "ui_telemetry",
    "ui_units",
    "sequence_runner",
    "tag_audit_dialog",
    "g5_catalog",
    "drive_scanner",
    "drive_scanner_dialog",
    "g5_decoders",
    "drive_diag_dialog",
    "g5_tuning",
    "tuning_dialog",
    "maintenance_tracker",
    "maintenance_dialog",
    "commissioning_wizard",
    "commissioning_dialog",
    "motion_profile",
    "profile_dialog",
    "lab_exercises",
    "lab_exercises_dialog",
    "i18n",
]

excluded_modules = [
    "aphyt",
    "usb",
    "libusb_package",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtQuick",
    "PySide6.QtQml",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "tkinter",
    "matplotlib",
    "scipy",
]

repo_root = Path(SPECPATH).resolve().parent  # noqa: F821

a = Analysis(
    [str(repo_root / "main.py")],
    pathex=[str(repo_root / "src"), str(repo_root)],
    binaries=designer_binaries,
    datas=[
        (str(repo_root / "main_window.ui"), "."),
        (str(repo_root / "styles.qss"), "."),
        (str(repo_root / "assets"), "assets"),
    ],
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excluded_modules,
    noarchive=False,
)

pyz = PYZ(a.pure)

if onedir_build:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name="SoftHMI-Lite" if lite_build else "SoftHMI",
        icon=str(repo_root / "assets" / "softhmi.ico"),
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name="SoftHMI-Lite" if lite_build else "SoftHMI",
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name="SoftHMI-Lite" if lite_build else "SoftHMI",
        icon=str(repo_root / "assets" / "softhmi.ico"),
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
    )
