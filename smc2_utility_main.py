"""Standalone read-only SoftHMI SMC2 Utility desktop application.

Hosts ``Smc2UtilityWindow`` with EN/ES live switching and dark QSS styling,
without importing ``pyqtgraph``, ``numpy``, or EtherNet/IP CIP modules.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import zipfile
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent
for _dir in (_ROOT_DIR, _ROOT_DIR / "src"):
    if _dir.is_dir() and str(_dir) not in sys.path:
        sys.path.insert(0, str(_dir))

from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app_logging import install_exception_hooks, log_session_banner, setup_logging  # noqa: E402
from app_paths import resource_path  # noqa: E402
from smc2_utility_window import Smc2UtilityWindow  # noqa: E402

FORBIDDEN_STANDALONE_MODULES = (
    "pyqtgraph",
    "numpy",
    "aphyt",
    "native_cip",
    "plc_transport",
    "plc_worker",
)


def load_dark_stylesheet(app: QApplication) -> None:
    """Apply SoftHMI's dark QSS theme if ``styles.qss`` is available."""
    qss_path = resource_path("styles.qss")
    if qss_path.exists():
        app.setStyleSheet(qss_path.read_text(encoding="utf-8"))


def _build_synthetic_smoke_smc2(target: Path) -> None:
    """Create a minimal 100% synthetic ``.smc2`` archive for ``--smoke-test``."""
    from tools.smc2.ld_builders import NdjsonLadderBuilder

    oem_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<OemData>'
        '  <Entity type="Device" id="dev-1" name="NJ301">'
        '    <Entity type="AxesRootEntity" id="axes-root" name="Axes">'
        '      <Entity type="AxisSettingEntity" id="axis-0" name="MC_Axis000" />'
        "    </Entity>"
        '    <Entity type="Variables" subtype="Global" id="vars-global" name="GlobalVars" />'
        '    <Entity type="NexTask" id="task-1" name="PrimaryTask">'
        '      <Entity type="NexAssociatedProgram" id="assoc-1" name="MainST" />'
        '      <Entity type="NexAssociatedProgram" id="assoc-2" name="MainLD" />'
        "    </Entity>"
        '    <Entity type="Program" subtype="StructuredText" id="prog-st" name="MainST">'
        '      <Entity type="PouBody" subtype="StructuredText" id="body-st" name="Body" />'
        "    </Entity>"
        '    <Entity type="Program" subtype="Ladder" id="prog-ld" name="MainLD">'
        '      <Entity type="PouBody" subtype="Ladder" id="body-ld" name="Section0" />'
        "    </Entity>"
        "  </Entity>"
        "</OemData>"
    )
    dev_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<data><ModelName>NJ301</ModelName><ModelDetail>1100</ModelDetail>"
        "<MajorVersion>1</MajorVersion><MinorVersion>30</MinorVersion><Revision>0</Revision></data>"
    )
    axis_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><NexAxisGeneralSetting>'
        "<NexAxisAxisNumber><CurrentValue>0</CurrentValue></NexAxisAxisNumber>"
        "<NexAxisAxisType><CurrentValue>NexAxisServoType</CurrentValue></NexAxisAxisType>"
        "<NexAxisUnit><CurrentValue>EnumElement2</CurrentValue></NexAxisUnit>"
        "<NexAxisUnitsNumerator><CurrentValue>20000</CurrentValue></NexAxisUnitsNumerator>"
        "</NexAxisGeneralSetting></data>"
    )
    vars_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><VariableGroup Name="VAR_GLOBAL">'
        '<Variable DataTypeName="BOOL" Name="HMI_Btn_Start" '
        'NetworkPublication="PublicationOnly" IsControllerVariable="false" Group="VAR_GLOBAL" />'
        "</VariableGroup></data>"
    )
    st_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<StructuredTextModel><Text>HMI_Sts_Run := HMI_Btn_Start;\n</Text></StructuredTextModel>"
    )
    builder = NdjsonLadderBuilder()
    builder.add_series_rung(
        "Smoke rung",
        [("HMI_Btn_Start", False, False)],
        "HMI_Sts_Run",
    )
    ld_ndjson = builder.to_ndjson()

    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("project.oem", oem_xml)
        zf.writestr("dev-1.xml", dev_xml)
        zf.writestr("axis-0.xml", axis_xml)
        zf.writestr("vars-global.xml", vars_xml)
        zf.writestr("body-st.xml", st_xml)
        zf.writestr("body-ld.xml", ld_ndjson)


def _run_smoke_test(app: QApplication) -> int:
    """Verify ``Smc2UtilityWindow`` end-to-end on a synthetic ``.smc2`` archive."""
    tmp_file = tempfile.NamedTemporaryFile(suffix=".smc2", delete=False)
    tmp_path = Path(tmp_file.name)
    tmp_file.close()
    win: Smc2UtilityWindow | None = None
    try:
        _build_synthetic_smoke_smc2(tmp_path)
        win = Smc2UtilityWindow(initial_path=tmp_path)

        assert win.project is not None, "Smoke test failed to load synthetic .smc2"
        assert win.axes_table.rowCount() >= 1, "Smoke test expected >= 1 axis row"
        assert win.globals_table.rowCount() >= 1, "Smoke test expected >= 1 global var row"
        assert win.pou_list.count() >= 2, "Smoke test expected >= 2 POUs (ST + LD)"

        # Verify ST POU rendering
        win.pou_list.setCurrentRow(0)
        app.processEvents()
        assert "HMI_Sts_Run" in win.st_editor.toPlainText(), "Smoke test expected ST source"

        # Verify LD SVG rendering
        win.pou_list.setCurrentRow(1)
        app.processEvents()
        assert "<svg" in win.current_svg_text.lower(), "Smoke test expected SVG output"

        # Verify 3D Sim tab clean empty state
        assert not win.sim3d_table.isVisible(), "Smoke test expected empty 3D Sim table"

        loaded_forbidden = [
            mod for mod in FORBIDDEN_STANDALONE_MODULES if mod in sys.modules
        ]
        assert not loaded_forbidden, (
            f"Forbidden modules imported in SMC2 Utility: {loaded_forbidden}"
        )
        return 0
    finally:
        if win is not None:
            win.close()
        tmp_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SoftHMI SMC2 Offline Utility")
    parser.add_argument("archive", nargs="?", help="Optional path to a .smc2 archive")
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Run offline synthetic smoke check and exit",
    )
    parsed = parser.parse_args(argv)

    if not parsed.smoke_test:
        log_path = setup_logging()
        install_exception_hooks()
        log_session_banner(log_path, frozen=getattr(sys, "frozen", False))

    app = QApplication.instance() or QApplication(sys.argv)
    assert isinstance(app, QApplication)
    app.setStyle("Fusion")
    app.setApplicationName("SoftHMI-SMC2-Utility")
    load_dark_stylesheet(app)

    if parsed.smoke_test:
        return _run_smoke_test(app)

    try:
        win = Smc2UtilityWindow(initial_path=parsed.archive)
        icon_path = resource_path("assets/softhmi.ico")
        if icon_path.exists():
            win.setWindowIcon(QIcon(str(icon_path)))
    except Exception as exc:
        QMessageBox.critical(None, "SoftHMI SMC2 Utility Startup Error", str(exc))
        raise

    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
