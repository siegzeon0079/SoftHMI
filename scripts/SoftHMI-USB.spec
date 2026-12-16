# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for building standalone SoftHMI-USB.exe."""

from pathlib import Path

hidden_imports = [
    "shiboken6",
    "app_logging",
    "app_paths",
    "i18n",
    "tag_profiles",
    "smc2_reader",
    "g5_catalog",
    "drive_snapshots",
    "error_codes",
    "g5_decoders",
    "fins_diag",
    "fins_diag_dialog",
    "usb_discovery",
    "usb_transport",
    "g5_usb_direct",
    "plc_usb_direct",
    "usb_direct_dialog",
]

excluded_modules = [
    "pyqtgraph",
    "numpy",
    "aphyt",
    "native_cip",
    "plc_transport",
    "plc_worker",
    "motion_simulator",
    "hmi_designer",
    "designer_launcher",
    "hmi_widgets",
    "PySide6.QtUiTools",
    "PySide6.QtXml",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtPrintSupport",
    "PySide6.QtNetwork",
    "PySide6.QtDesigner",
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
    [str(repo_root / "usb_bench_main.py")],
    pathex=[str(repo_root / "src_usb"), str(repo_root / "src"), str(repo_root)],
    binaries=[],
    datas=[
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

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="SoftHMI-USB",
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
