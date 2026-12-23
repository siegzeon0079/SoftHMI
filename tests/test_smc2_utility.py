"""Offscreen PySide6 tests for the standalone SMC2 Utility GUI (S11a)."""

from __future__ import annotations

import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

import smc2_utility_main
from smc2_utility_window import Smc2UtilityWindow
from tools.smc2.ld_builders import NdjsonLadderBuilder


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


def _build_full_synthetic_smc2(target: Path) -> Path:
    """Create a 100% synthetic ``.smc2`` archive with ST, LD, Axis, Global, and 3D sim."""
    eid = "11111111-2222-3333-4444-555555555555"
    oem_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<OemData>"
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
        f'    <Entity type="PhrEquipmentObject" id="{eid}" name="TestCylinder" comment="Unit test" />'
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
        'NetworkPublication="PublicationOnly" IsControllerVariable="false" Group="VAR_GLOBAL" '
        'Comment="Start command" />'
        '<Variable DataTypeName="BOOL" Name="HMI_Sts_Run" '
        'NetworkPublication="PublicationOnly" IsControllerVariable="false" Group="VAR_GLOBAL" '
        'Comment="Run status" />'
        "</VariableGroup></data>"
    )
    st_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<StructuredTextModel><Text>HMI_Sts_Run := HMI_Btn_Start;\n</Text></StructuredTextModel>"
    )
    builder = NdjsonLadderBuilder()
    builder.add_series_rung(
        "Start latch",
        [("HMI_Btn_Start", False, False)],
        "HMI_Sts_Run",
    )
    model_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<ModelData>"
        "  <DependingData><VariableList>"
        "    <Variable><VariableName>Push</VariableName><ValueType>BOOL</ValueType>"
        "    <IsRotate>false</IsRotate><ConvertCoefficient>1</ConvertCoefficient></Variable>"
        "  </VariableList></DependingData>"
        "  <MechanicalData>"
        "    <MechaType>AirCylinder_DoubleSolenoidType</MechaType>"
        "    <FileVersion>1.0</FileVersion>"
        "  </MechanicalData>"
        "</ModelData>"
    )

    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("project.oem", oem_xml)
        zf.writestr("dev-1.xml", dev_xml)
        zf.writestr("axis-0.xml", axis_xml)
        zf.writestr("vars-global.xml", vars_xml)
        zf.writestr("body-st.xml", st_xml)
        zf.writestr("body-ld.xml", builder.to_ndjson())
        zf.writestr(f"model/{eid}.xml", model_xml)
        zf.writestr(f"CAD/{eid}/Body.obj", b"v 0 0 0\n")
        zf.writestr(f"CAD/{eid}/Body.hulobj", b"\x08\x01")
    return target


def test_overview_and_filters(qapp: QApplication, tmp_path: Path) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "demo.smc2")
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win._meta_vals["project"].text() == "demo.smc2"
        assert "NJ301-1100" in win._meta_vals["controller"].text()
        assert win.axes_table.rowCount() == 1
        assert win.globals_table.rowCount() == 2

        win.globals_filter_edit.setText("Btn_Start")
        qapp.processEvents()
        assert win.globals_table.rowCount() == 1
        assert win.globals_table.item(0, 0).text() == "HMI_Btn_Start"

        win.axes_filter_edit.setText("nonexistent")
        qapp.processEvents()
        assert win.axes_table.rowCount() == 0
    finally:
        win.close()


def test_pou_st_and_ld_svg_rendering(qapp: QApplication, tmp_path: Path) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "pous.smc2")
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win.pou_list.count() == 2

        win.pou_list.setCurrentRow(0)
        qapp.processEvents()
        assert win.pou_stack.currentIndex() == 1
        assert "HMI_Sts_Run := HMI_Btn_Start;" in win.st_editor.toPlainText()

        win.pou_list.setCurrentRow(1)
        qapp.processEvents()
        assert win.pou_stack.currentIndex() == 2
        assert "<svg" in win.current_svg_text.lower()
        assert win.ladder_view._svg_item is not None
    finally:
        win.close()


def test_sim3d_tab_and_export_code(qapp: QApplication, tmp_path: Path) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "sim3d.smc2")
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win.sim3d_table.rowCount() == 1
        assert win.sim3d_table.item(0, 0).text() == "TestCylinder"
        assert "AirCylinder" in win.sim3d_table.item(0, 1).text()
        assert "Body" in win.sim3d_table.item(0, 2).text()
        assert win.sim3d_table.item(0, 4).text() == "has .hulobj"

        out_dir = tmp_path / "exported"
        assert win.export_code_bundle(out_dir) is True
        assert (out_dir / "index.md").is_file()
        assert any(p.suffix == ".st" for p in out_dir.iterdir())
        assert any(p.suffix == ".svg" for p in out_dir.iterdir())
    finally:
        win.close()


def test_live_retranslation_and_error_handling(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "i18n.smc2")
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        win.retranslate("es")
        qapp.processEvents()
        assert "Utilidad SMC2" in win.windowTitle()
        assert win.tabs.tabText(0) == "Resumen"
        assert win.btn_open.text() == "Abrir .smc2..."

        win.retranslate("en")
        qapp.processEvents()
        assert "SMC2 Utility" in win.windowTitle()
        assert win.tabs.tabText(0) == "Overview"

        bad_path = tmp_path / "corrupt.smc2"
        bad_path.write_bytes(b"not-a-zip")
        calls: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "critical",
            lambda _parent, _title, text: calls.append(str(text)),
        )
        assert win.load_archive(bad_path) is False
        assert win.load_archive(tmp_path / "missing.smc2") is False
        assert len(calls) == 2
    finally:
        win.close()


def test_standalone_smoke_and_forbidden_modules() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, str(repo_root / "smc2_utility_main.py"), "--smoke-test"],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}\nstdout: {proc.stdout}"
    assert "pyqtgraph" in smc2_utility_main.FORBIDDEN_STANDALONE_MODULES
    assert "native_cip" in smc2_utility_main.FORBIDDEN_STANDALONE_MODULES
