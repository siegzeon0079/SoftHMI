"""Tests for Phase 9.3 & 9.4: Classroom Lab Exercises & .smc2 Pre-Transfer Safety Audit."""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from i18n import set_language
from lab_exercises import LabSessionTracker, export_lab_submission
from lab_exercises_dialog import LabExercisesDialog
from main import SoftHMIController
from plc_worker import TelemetrySnapshot
from smc2_dialog import Smc2ImportDialog
from smc2_reader import read_smc2
from tools.smc2_tool import Project, audit_project, op_fix_section0, verify_archive


def _snap(**kw: object) -> TelemetrySnapshot:
    defaults = {
        "timestamp": 1.0,
        "actual_pos": 0.0,
        "actual_vel": 0.0,
        "actual_torque": 0.0,
        "servo_on": False,
        "homed": False,
        "busy": False,
        "axis_error": False,
        "drive_fault": False,
        "error_id": 0,
        "fault_message": "",
        "poll_ms": 5.0,
    }
    defaults.update(kw)
    return TelemetrySnapshot(**defaults)  # type: ignore[arg-type]


def test_lab_session_tracker_all_5_labs_and_export(tmp_path: Path) -> None:
    tracker = LabSessionTracker()

    # Lab 1: Power & Home
    tracker.process_telemetry(_snap(servo_on=True, homed=True))
    assert tracker.score_pct("lab1_power_home") == 100.0

    # Lab 2: Low-Speed Move (<= 600 RPM -> 30,000 pls/s = 180 RPM @ 10,000 pls/rev)
    tracker.process_telemetry(_snap(servo_on=True, actual_vel=30_000.0, move_done=True))
    assert tracker.score_pct("lab2_controlled_move") == 100.0

    # Lab 3: Fault & Recovery
    tracker.process_telemetry(_snap(axis_error=True, error_id=0x5430))
    assert tracker.score_pct("lab3_fault_recovery") == 50.0
    tracker.process_telemetry(_snap(axis_error=False, error_id=0))
    assert tracker.score_pct("lab3_fault_recovery") == 100.0

    # Lab 4: Sequence
    tracker.record_event("sequence_started")
    tracker.record_event("sequence_completed")
    assert tracker.score_pct("lab4_sequence") == 100.0

    # Lab 5: Tuning + Following Error
    tracker.record_event("tuning_backup")
    tracker.process_telemetry(_snap(servo_on=True, follow_err=25.0))
    tracker.record_event("tuning_applied")
    assert tracker.score_pct("lab5_tuning") == 100.0

    md_path = export_lab_submission(tracker, "Ana", tmp_path / "lab1.md", lang="es")
    html_path = export_lab_submission(tracker, "Ana", tmp_path / "lab1.html", lang="en")
    assert "Entrega de Práctica SoftHMI" in md_path.read_text(encoding="utf-8")
    assert "SoftHMI Lab Exercise Submission" in html_path.read_text(encoding="utf-8")


def test_lab_dialog_and_tab3_spanish_1024x720_clearance(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    tracker = LabSessionTracker()
    dlg = LabExercisesDialog(tracker)
    assert dlg.tbl_objectives.rowCount() == 3
    dlg.cbo_lab.setCurrentIndex(1)
    assert tracker.active_lab_id == "lab2_controlled_move"
    dlg.close()

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        ctrl.apply_language("es", persist=False)
        app.processEvents()
        assert ctrl.btn_commissioning_wizard.text() == "Asistente Banco"
        assert ctrl.btn_lab_exercises.text() == "Prácticas Lab"
        assert ctrl.btn_drive_history.x() + ctrl.btn_drive_history.width() <= ctrl.window.width()
    finally:
        set_language("en")
        ctrl.shutdown()


def test_smc2_pretransfer_audit_on_synthetic_and_real_archives(tmp_path: Path) -> None:
    QApplication.instance() or QApplication(sys.argv)

    # Synthetic unsafe .smc2 (missing globals + 100000000.0 literal)
    bad_smc2 = tmp_path / "unsafe.smc2"
    g_xml = '<Root><VariableGroup Name="VAR_GLOBAL"><Variable DataTypeName="BOOL" Name="mc_en" NetworkPublication="NoPublication" Group="VAR_GLOBAL" /></VariableGroup></Root>'
    p_xml = '<Root><Text>LREAL#100000000.0 Hm_D MC_MoveRelative</Text></Root>'
    with zipfile.ZipFile(bad_smc2, "w") as zf:
        zf.writestr("globals.xml", g_xml)
        zf.writestr("pou.xml", p_xml)

    rows = audit_project(bad_smc2)
    by_chk = {r["check"]: r for r in rows}
    published_row = next(row for row in rows if row["check"].startswith("SoftHMI Published Globals"))
    assert published_row["status"] == "FAIL"
    assert by_chk["Section0 Ladder Safety Scan"]["status"] == "WARN"

    real_synced_env = os.environ.get("SOFTHMI_REAL_SYNCED_SMC2", "").strip()
    if real_synced_env and Path(real_synced_env).is_file():
        real_synced = Path(real_synced_env)
        real_audit_rows = audit_project(real_synced)
        real_rows = {r["check"]: r for r in real_audit_rows}
        assert real_rows["Archive & XML Integrity"]["status"] == "PASS"
        real_published_row = next(
            row for row in real_audit_rows if row["check"].startswith("SoftHMI Published Globals")
        )
        assert real_published_row["status"] == "PASS"
        assert real_rows["Motor-Drive Pairing"]["status"] == "PASS"

        summary = read_smc2(real_synced)
        dlg = Smc2ImportDialog(summary, on_apply=lambda *_: None)
        dlg.btn_pretransfer_audit.click()
        assert "Pre-Transfer Safety Audit" in dlg.txt_summary.toPlainText()
        dlg.close()


def test_smc2_audit_slwd_and_rung_level_ladder_checks(tmp_path: Path) -> None:
    """Sysmac v1.60 [SLWD entries pass XML integrity and Rung-level ladder checks catch Coil/Hm_D/pin issues."""
    smc2_path = tmp_path / "slwd_ladder.smc2"
    g_xml = (
        '<Root><VariableGroup Name="VAR_GLOBAL">'
        '<Variable DataTypeName="BOOL" Name="mc_en" NetworkPublication="NoPublication" Group="VAR_GLOBAL" />'
        "</VariableGroup></Root>"
    )
    ladder_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance">'
        "<Elements>"
        '<DiagramElement i:type="Rung"><Elements>'
        '<DiagramElement i:type="Coil"><Variable>HMI_Cmd_MoveRel</Variable></DiagramElement>'
        "</Elements></DiagramElement>"
        '<DiagramElement i:type="Rung"><Elements>'
        '<DiagramElement i:type="Contact"><Variable>Hm_D</Variable></DiagramElement>'
        '<DiagramElement i:type="FunctionBlockElement"><Definition>MC_MoveRelative</Definition></DiagramElement>'
        '<DiagramElement i:type="VariableElement"><Variable>mv_Actv</Variable>'
        '<ConnectionPoints><ConnectionPoint><Edges><ConnectionPointEdge>'
        "<Source><Name>Busy</Name></Source>"
        "</ConnectionPointEdge></Edges></ConnectionPoint></ConnectionPoints>"
        "</DiagramElement>"
        "</Elements></DiagramElement>"
        "</Elements>"
        "</LadderDiagram>"
    )
    with zipfile.ZipFile(smc2_path, "w") as zf:
        zf.writestr("globals.xml", g_xml)
        zf.writestr("shortcut.xml", "[SLWD version=1.0]\r\n_EN=It\r\n+\r\n")
        zf.writestr("Section0.xml", ladder_xml)

    rows = {r["check"]: r for r in audit_project(smc2_path)}
    assert rows["Archive & XML Integrity"]["status"] == "PASS"
    safety = rows["Section0 Ladder Safety Scan"]
    assert safety["status"] == "WARN"
    assert "Rung 0: PLC coil overwrites HMI command tag 'HMI_Cmd_MoveRel'" in safety["detail"]
    assert "Rung 1: Hm_D directly triggers MC_MoveRelative" in safety["detail"]
    assert "Rung 1: MC_MoveRelative Busy/Active pins swapped" in safety["detail"]


def test_smc2_fix_section0_and_no_variable_table_false_positive(tmp_path: Path) -> None:
    """fix-section0 repairs Rung 4 HM.Done coil and Rung 5 Busy/Active pins without false positives."""
    src_smc2 = tmp_path / "before_fix.smc2"
    out_smc2 = tmp_path / "after_fix.smc2"
    g_xml = (
        '<Root><VariableGroup Name="VAR_GLOBAL">'
        '<Variable DataTypeName="BOOL" Name="Hm_D" NetworkPublication="PublicationOnly" Group="VAR_GLOBAL" />'
        '<Variable DataTypeName="MC_MoveRelative" Name="mvr" NetworkPublication="NoPublication" Group="VAR_GLOBAL" />'
        "</VariableGroup></Root>"
    )
    ladder_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance">'
        "<Elements>"
        '<DiagramElement i:type="Rung"><Elements>'
        '<DiagramElement i:type="Coil"><Reset>false</Reset><Set>false</Set><Variable>HMI_Cmd_MoveRel</Variable></DiagramElement>'
        "</Elements></DiagramElement>"
        '<DiagramElement i:type="Rung"><Elements>'
        '<DiagramElement i:type="Contact"><Variable>HMI_Cmd_MoveRel</Variable></DiagramElement>'
        '<DiagramElement i:type="FunctionBlockElement"><Definition>MC_MoveRelative</Definition></DiagramElement>'
        '<DiagramElement i:type="VariableElement">'
        "<ConnectionPoints><ConnectionPoint><Edges><ConnectionPointEdge>"
        "<Source><Name>Busy</Name></Source>"
        "</ConnectionPointEdge></Edges></ConnectionPoint></ConnectionPoints>"
        "<Variable>mv_Actv</Variable>"
        "</DiagramElement>"
        '<DiagramElement i:type="VariableElement">'
        "<ConnectionPoints><ConnectionPoint><Edges><ConnectionPointEdge>"
        "<Source><Name>Active</Name></Source>"
        "</ConnectionPointEdge></Edges></ConnectionPoint></ConnectionPoints>"
        "<Variable>mv_Bsy</Variable>"
        "</DiagramElement>"
        "</Elements></DiagramElement>"
        "</Elements>"
        "</LadderDiagram>"
    )
    with zipfile.ZipFile(src_smc2, "w") as zf:
        zf.writestr("globals.xml", g_xml)
        zf.writestr("Section0.xml", ladder_xml)

    proj = Project(src_smc2)
    log = op_fix_section0(proj)
    assert any("Hm_D" in line for line in log)
    assert any("Busy -> mv_Bsy" in line for line in log)
    proj.save(out_smc2, force=True)

    assert verify_archive(out_smc2) == []
    with zipfile.ZipFile(out_smc2) as zf:
        fixed_xml = zf.read("Section0.xml").decode("utf-8-sig")
    assert '<DiagramElement i:type="Coil"><Reset>false</Reset><Set>false</Set><Variable>Hm_D</Variable>' in fixed_xml
    assert '<DiagramElement i:type="Contact"><Variable>HMI_Cmd_MoveRel</Variable>' in fixed_xml
    assert "<Name>Busy</Name></Source></ConnectionPointEdge></Edges></ConnectionPoint></ConnectionPoints><Variable>mv_Bsy</Variable>" in fixed_xml
    assert "<Name>Active</Name></Source></ConnectionPointEdge></Edges></ConnectionPoint></ConnectionPoints><Variable>mv_Actv</Variable>" in fixed_xml

    rows = {r["check"]: r for r in audit_project(out_smc2)}
    assert rows["Archive & XML Integrity"]["status"] == "PASS"
    assert rows["Section0 Ladder Safety Scan"]["status"] == "PASS"
    assert "Program Tag Wiring Coverage" in rows
    assert "profile tags wired in PLC program" in rows["Program Tag Wiring Coverage"]["detail"]
