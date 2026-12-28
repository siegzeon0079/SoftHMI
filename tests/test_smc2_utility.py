"""Offscreen PySide6 tests for the standalone SMC2 Utility GUI (S11a)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

import smc2_utility_main
import smc2_utility_window as smc2_utility_module
from smc2_utility_window import Smc2UtilityWindow
from tools.smc2.contract import format_contract_report
from tools.smc2.diff import format_semantic_diff
from tools.smc2.hardware import HardwareSummary, RackUnitInfo, ServoDriveInfo
from tools.smc2.ld_builders import NdjsonLadderBuilder
from tools.smc2.models import Project, Smc2Error
from tools.smc2.sim3d import inspect_sim3d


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
        assert win.tabs.tabText(1) == "Hardware y Topología de Rack"
        assert win.tabs.tabText(2) == "Visor POU"
        assert win.tabs.tabText(3) == "Sim 3D (Solo Lectura)"
        assert win.tabs.tabText(4) == "Contrato de Tags"
        assert win.tabs.tabText(5) == "Comparación Semántica"
        assert win.btn_open.text() == "Abrir .smc2..."

        win.retranslate("en")
        qapp.processEvents()
        assert "SMC2 Utility" in win.windowTitle()
        assert win.tabs.tabText(0) == "Overview"
        assert win.tabs.tabText(1) == "Hardware && Rack Topology"
        assert win.tabs.tabText(2) == "POU Viewer"
        assert win.tabs.tabText(3) == "3D Sim (Read-Only)"
        assert win.tabs.tabText(4) == "Tag Contract"
        assert win.tabs.tabText(5) == "Semantic Diff"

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


def test_hardware_topology_tables(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "topology.smc2")
    hardware = HardwareSummary(
        project_name="topology",
        controller="NJ301-1100",
        version="1.63",
        var_formats=[],
        ladder_formats=[],
        tasks=[],
        drives=[
            ServoDriveInfo(
                name="Servo 1",
                subtype="Servo",
                entity_id="servo-1",
                drive_type="NexECAT",
                family="Accurax G5",
                model="R88D-KN08H-ECT",
                firmware="1.2",
                motor_model="R88M-K75030H-S2",
                node_address="1",
                ip_address="192.0.2.10",
                param_count=42,
            )
        ],
        axes=[],
        rack_units=[
            RackUnitInfo(unit_type="Unit", model="NX701", rack_index=0, slot_index=2),
            RackUnitInfo(unit_type="CPU", model="NJ301-1100", rack_index=0, slot_index=0),
        ],
    )
    monkeypatch.setattr(smc2_utility_module, "inspect_hardware", lambda _project: hardware)
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win.topology_rack_table.rowCount() == 2
        assert win.topology_rack_table.item(0, 0).text() == "0"
        assert win.topology_rack_table.item(0, 1).text() == "0"
        assert win.topology_rack_table.item(0, 2).text() == "CPU"
        assert win.topology_rack_table.item(0, 3).text() == "NJ301-1100"
        assert win.topology_drives_table.rowCount() == 1
        assert win.topology_drives_table.item(0, 0).text() == "1"
        assert win.topology_drives_table.item(0, 1).text() == "Servo 1"
        assert "Accurax G5" in win.topology_drives_table.item(0, 3).text()
        assert "42" in win.topology_drives_table.item(0, 6).text()
    finally:
        win.close()


def test_hardware_topology_empty(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "topology-empty.smc2")
    hardware = HardwareSummary(
        project_name="topology-empty",
        controller="",
        version="",
        var_formats=[],
        ladder_formats=[],
        tasks=[],
        drives=[],
        axes=[],
        rack_units=[],
    )
    monkeypatch.setattr(smc2_utility_module, "inspect_hardware", lambda _project: hardware)
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win.topology_rack_table.rowCount() == 0
        assert win.topology_drives_table.rowCount() == 0
        assert "Rack Units: 0" in win.topology_controller_label.text()
        assert "Drives: 0" in win.topology_controller_label.text()
    finally:
        win.close()


def test_hardware_topology_export_buttons(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    empty_window = Smc2UtilityWindow()
    try:
        assert empty_window.btn_topology_export_json.isEnabled() is False
        assert empty_window.btn_topology_export_markdown.isEnabled() is False
    finally:
        empty_window.close()

    archive = _build_full_synthetic_smc2(tmp_path / "topology-export.smc2")
    hardware = HardwareSummary(
        project_name="topology-export",
        controller="NJ301-1100",
        version="1.63",
        var_formats=[],
        ladder_formats=[],
        tasks=[],
        drives=[],
        axes=[],
        rack_units=[],
    )
    monkeypatch.setattr(smc2_utility_module, "inspect_hardware", lambda _project: hardware)
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win.btn_topology_export_json.isEnabled()
        assert win.btn_topology_export_markdown.isEnabled()

        json_path = tmp_path / "topology.json"
        md_path = tmp_path / "topology.md"
        save_paths = iter((str(json_path), str(md_path)))
        monkeypatch.setattr(
            QFileDialog,
            "getSaveFileName",
            lambda *_args, **_kwargs: (next(save_paths), ""),
        )
        win._export_topology_json()
        win._export_topology_markdown()
        assert json.loads(json_path.read_text(encoding="utf-8"))["schema_version"] == "1.0"
        assert "# Hardware & Rack Topology" in md_path.read_text(encoding="utf-8")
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


def _build_variant_smc2(target: Path) -> Path:
    """Create a synthetic variant ``.smc2`` with a changed global, added axis, and changed ST."""
    oem_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<OemData>"
        '  <Entity type="Device" id="dev-1" name="NJ301">'
        '    <Entity type="AxesRootEntity" id="axes-root" name="Axes">'
        '      <Entity type="AxisSettingEntity" id="axis-0" name="MC_Axis000" />'
        '      <Entity type="AxisSettingEntity" id="axis-1" name="MC_Axis001" />'
        "    </Entity>"
        '    <Entity type="Variables" subtype="Global" id="vars-global" name="GlobalVars" />'
        '    <Entity type="Program" subtype="StructuredText" id="prog-st" name="MainST">'
        '      <Entity type="PouBody" subtype="StructuredText" id="body-st" name="Body" />'
        "    </Entity>"
        "  </Entity>"
        "</OemData>"
    )
    dev_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<data><ModelName>NJ301</ModelName><ModelDetail>1100</ModelDetail>"
        "<MajorVersion>1</MajorVersion><MinorVersion>30</MinorVersion><Revision>0</Revision></data>"
    )
    axis0_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><NexAxisGeneralSetting>'
        "<NexAxisAxisNumber><CurrentValue>0</CurrentValue></NexAxisAxisNumber>"
        "<NexAxisAxisType><CurrentValue>NexAxisServoType</CurrentValue></NexAxisAxisType>"
        "<NexAxisUnit><CurrentValue>EnumElement2</CurrentValue></NexAxisUnit>"
        "</NexAxisGeneralSetting></data>"
    )
    axis1_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><NexAxisGeneralSetting>'
        "<NexAxisAxisNumber><CurrentValue>1</CurrentValue></NexAxisAxisNumber>"
        "<NexAxisAxisType><CurrentValue>NexAxisServoType</CurrentValue></NexAxisAxisType>"
        "<NexAxisUnit><CurrentValue>EnumElement2</CurrentValue></NexAxisUnit>"
        "</NexAxisGeneralSetting></data>"
    )
    vars_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><VariableGroup Name="VAR_GLOBAL">'
        '<Variable DataTypeName="BOOL" Name="HMI_Btn_Start" '
        'NetworkPublication="NoPublication" IsControllerVariable="false" Group="VAR_GLOBAL" '
        'Comment="Start command updated" />'
        '<Variable DataTypeName="BOOL" Name="HMI_Sts_Run" '
        'NetworkPublication="PublicationOnly" IsControllerVariable="false" Group="VAR_GLOBAL" '
        'Comment="Run status" />'
        "</VariableGroup></data>"
    )
    st_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<StructuredTextModel><Text>HMI_Sts_Run := NOT HMI_Btn_Start;\n</Text></StructuredTextModel>"
    )
    with zipfile.ZipFile(target, "w") as zf:
        zf.writestr("project.oem", oem_xml)
        zf.writestr("dev-1.xml", dev_xml)
        zf.writestr("axis-0.xml", axis0_xml)
        zf.writestr("axis-1.xml", axis1_xml)
        zf.writestr("vars-global.xml", vars_xml)
        zf.writestr("body-st.xml", st_xml)
    return target


def test_skip_cad_payloads_bypasses_and_blocks_save(tmp_path: Path) -> None:
    eid = "11111111-2222-3333-4444-555555555555"
    huge_path = tmp_path / "huge_cad.smc2"
    oem_xml = (
        '<?xml version="1.0" encoding="utf-8"?><OemData>'
        '  <Entity type="Device" id="dev-1" name="NJ301">'
        f'    <Entity type="PhrEquipmentObject" id="{eid}" name="BigModel" />'
        "  </Entity>"
        "</OemData>"
    )
    big_chunk = b"v 0 0 0\n" * (13 * 1024 * 1024)  # 104 MB uncompressed, highly compressible
    with zipfile.ZipFile(huge_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("project.oem", oem_xml)
        zf.writestr(f"CAD/{eid}/Huge.obj", big_chunk)

    with pytest.raises(Smc2Error, match="100 MB"):
        Project(huge_path)

    proj = Project(huge_path, skip_cad_payloads=True)
    sim3d = inspect_sim3d(proj)
    assert sim3d["has_sim3d"] is True
    assert sim3d["cad_entry_count"] == 1
    assert sim3d["cad_uncompressed_bytes"] == len(big_chunk)

    with pytest.raises(Smc2Error, match="read-only"):
        proj.save(tmp_path / "out.smc2", force=True)


def test_contract_tab_audit_filter_and_profile_switch(qapp: QApplication, tmp_path: Path) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "contract.smc2")
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        assert win._contract_report is not None
        assert win.contract_table.rowCount() == win._contract_report["total"]
        assert "Contract Check" in format_contract_report(win._contract_report)

        # Status filter to "missing" should return a subset > 0
        idx_missing = win.contract_status_filter.findData("missing")
        assert idx_missing >= 0
        win.contract_status_filter.setCurrentIndex(idx_missing)
        qapp.processEvents()
        assert win.contract_table.rowCount() == len(win._contract_report["missing"])

        # Switch profile if multiple profiles exist
        if win.contract_profile_combo.count() > 1:
            alt_idx = (win.contract_profile_combo.currentIndex() + 1) % win.contract_profile_combo.count()
            win.contract_profile_combo.setCurrentIndex(alt_idx)
            qapp.processEvents()
            assert win._contract_report["profile"] == win.contract_profile_combo.currentData()
    finally:
        win.close()


def test_semantic_diff_tab_variants_identical_and_corrupt(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    arch_a = _build_full_synthetic_smc2(tmp_path / "a.smc2")
    arch_b = _build_variant_smc2(tmp_path / "b.smc2")
    win = Smc2UtilityWindow(initial_path=arch_a)
    try:
        # Compare distinct archives
        diff = win.run_semantic_diff(arch_b)
        qapp.processEvents()
        assert diff is not None
        assert diff["has_changes"] is True
        assert win.diff_table.rowCount() >= 3
        report_txt = format_semantic_diff(diff)
        assert "HMI_Btn_Start" in report_txt
        assert "MC_Axis001" in report_txt
        assert "MainST" in report_txt
        assert "MC_Axis001" in win.diff_details_edit.toPlainText()

        # Identical archive yields clean state
        same = win.run_semantic_diff(arch_a)
        qapp.processEvents()
        assert same is not None
        assert same["has_changes"] is False
        assert win.diff_table.rowCount() == 0
        assert "No semantic differences" in win.diff_summary_label.text()

        # Corrupt Archive B triggers clean QMessageBox.critical
        bad_b = tmp_path / "bad_b.smc2"
        bad_b.write_bytes(b"corrupt")
        calls: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "critical",
            lambda _parent, _title, text: calls.append(str(text)),
        )
        assert win.run_semantic_diff(bad_b) is None
        assert len(calls) == 1
    finally:
        win.close()


def test_ladder_svg_deferred_initial_fit_width(qapp: QApplication, tmp_path: Path) -> None:
    archive = _build_full_synthetic_smc2(tmp_path / "svg_zoom.smc2")
    win = Smc2UtilityWindow(initial_path=archive)
    try:
        win.resize(1200, 800)
        win.show()
        qapp.processEvents()
        # Ensure Tab 1 (Overview) is active when selecting the Ladder POU
        assert win.tabs.currentIndex() == 0
        win.pou_list.setCurrentRow(1)
        qapp.processEvents()
        assert win.pou_stack.currentIndex() == 2
        assert win.ladder_view._pending_initial_fit is True

        # Switching to Tab 2 (POU Viewer) triggers deferred fit_width()
        win.tabs.setCurrentIndex(2)
        qapp.processEvents()
        qapp.processEvents()
        assert win.ladder_view._pending_initial_fit is False
        scale = win.ladder_view.transform().m11()
        assert 0.5 <= scale <= 1.5
        assert win.ladder_view.horizontalScrollBar().value() == 0
        assert win.ladder_view.verticalScrollBar().value() == 0
    finally:
        win.close()
