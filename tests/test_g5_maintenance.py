"""Tests for Phase 8.9: Motor-Drive Pairing, Abs Encoder Setup (4102h) & Maintenance Tracker."""

from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from config_manager import ConfigManager
from drive_scanner import DriveScanResult
from drive_scanner_dialog import DriveScannerDialog
from g5_catalog import G5_MAGIC_ABS_ENC_SETUP, G5_VENDOR_ID, decode_unit_version
from lab_report import LabReportData, render_lab_report_html, render_lab_report_markdown
from maintenance_dialog import MaintenanceDialog
from maintenance_tracker import (
    DriveMaintenanceRecord,
    evaluate_maintenance_health,
    is_absolute_motor,
    summarize_maintenance_records,
)
from plc_worker import MotionSimulator
from smc2_dialog import DriveParamsDialog, Smc2ImportDialog
from smc2_reader import ControllerInfo, ServoDriveInfo, Smc2Summary


def test_motor_drive_pairing_warnings_in_dialogs() -> None:
    QApplication.instance() or QApplication(sys.argv)
    drv = ServoDriveInfo(
        model="R88D-KN02H-ECT",
        firmware="2.10",
        node_address=1,
        device_name="E001",
        parameters=[],
    )
    summary = Smc2Summary(
        path=Path("dummy.smc2"),
        controller=ControllerInfo("NJ301-1100", "1.10", "192.168.250.1", "255.255.255.0", "Lab"),
        drives=[drv],
        axes=[],
        global_var_count=0,
        published_global_names=set(),
        local_var_names=set(),
        recommended_profile="Test Ladder (Section0)",
        profile_matches={},
    )
    smc_dlg = Smc2ImportDialog(summary, on_apply=lambda *_: None)
    assert "Pairing OK" in smc_dlg.lbl_pairing_status.text()
    smc_dlg.cbo_motor_model.setCurrentText("R88M-K75030H")
    assert "Pairing Warning" in smc_dlg.lbl_pairing_status.text()
    smc_dlg.close()

    params_dlg = DriveParamsDialog(drive_info=drv, motor_model="R88M-K20030H-BS2")
    assert "Pairing OK" in params_dlg.lbl_pairing_status.text()
    params_dlg.set_motor_model("R88M-K10030H")
    assert "Pairing Warning" in params_dlg.lbl_pairing_status.text()
    params_dlg.close()

    scan_dlg = DriveScannerDialog()
    res = DriveScanResult(
        node_adr=1,
        present=True,
        vendor_id=G5_VENDOR_ID,
        product_code=0x00000006,
        revision=0x00020001,
        serial_number=0x20260001,
        device_name="R88D-KN02H-ECT",
        sw_version="V2.10",
        esm_state="OP",
        version_info=decode_unit_version(0x00020001, 0x20260001, "V2.10"),
    )
    scan_dlg.on_scan_finished([res])
    assert "Pairing OK" in scan_dlg.lbl_pairing_warning.text()
    scan_dlg.cbo_expected_motor.setCurrentText("R88M-K40030H")
    assert "Pairing Warning" in scan_dlg.lbl_pairing_warning.text()
    scan_dlg.close()


def test_abs_encoder_4102_servo_on_interlock_and_fault_27_7() -> None:
    sim = MotionSimulator()
    sim.write(sim.t["cmd_start_pg"], True)
    sim.write(sim.t["cmd_servo_on"], True)
    sim.step(0.05)

    ok_on, _, msg_on = sim.write_sdo(0x4102, 0, G5_MAGIC_ABS_ENC_SETUP)
    assert not ok_on
    assert "Servo OFF" in msg_on

    sim.write(sim.t["cmd_servo_on"], False)
    sim.write(sim.t["cmd_start_pg"], False)
    sim.step(0.05)

    ok_off, _, msg_off = sim.write_sdo(0x4102, 0, G5_MAGIC_ABS_ENC_SETUP)
    assert ok_off
    assert "27.7" in msg_off
    assert sim.tags[sim.t["sts_error_id"]] == 0x2707


def test_maintenance_health_thresholds_and_incremental_vs_abs() -> None:
    assert not is_absolute_motor("R88M-K20030H-BS2")
    assert is_absolute_motor("R88M-K20030T-BS2")

    ref_today = date(2026, 12, 14)
    inc_rec = DriveMaintenanceRecord(
        drive_key="Node 1",
        drive_model="R88D-KN02H-ECT",
        motor_model="R88M-K20030H-BS2",
        install_date="2020-01-01",
        battery_install_date="2020-01-01",
        operating_hours=32_000.0,
        servo_on_cycles=21_000,
        ambient_temp_c=55.0,
        is_absolute_encoder=False,
    )
    inc_items = {it.component: it for it in evaluate_maintenance_health(inc_rec, today=ref_today)}
    assert inc_items["Electrolytic Capacitors"].status == "OVERDUE"
    assert inc_items["Cooling Fan"].status == "OVERDUE"
    assert inc_items["Inrush Current Relay"].status == "OVERDUE"
    assert inc_items["Abs Encoder Battery (R88A-BAT01G)"].status == "N/A"
    assert inc_items["Periodic Inspection"].status == "OVERDUE"

    abs_rec = DriveMaintenanceRecord(
        drive_key="Node 2",
        drive_model="R88D-KN02H-ECT",
        motor_model="R88M-K20030T-BS2",
        install_date="2026-01-01",
        battery_install_date="2022-01-01",
        operating_hours=11_000.0,
        servo_on_cycles=17_000,
        ambient_temp_c=40.0,
        is_absolute_encoder=True,
    )
    abs_items = {it.component: it for it in evaluate_maintenance_health(abs_rec, today=ref_today)}
    assert abs_items["Cooling Fan"].status == "DUE SOON"
    assert abs_items["Inrush Current Relay"].status == "DUE SOON"
    assert abs_items["Abs Encoder Battery (R88A-BAT01G)"].status == "OVERDUE"


def test_config_persistence_and_lab_report_maintenance_summary(tmp_path: Path) -> None:
    cfg_path = tmp_path / "cfg.json"
    mgr = ConfigManager(cfg_path)
    cfg = mgr.load()
    rec = DriveMaintenanceRecord(
        drive_key="Node 1",
        drive_model="R88D-KN02H-ECT",
        motor_model="R88M-K20030H-BS2",
        operating_hours=125.5,
        servo_on_cycles=42,
    )
    cfg["maintenance_records"] = {"Node 1": rec.to_dict()}
    mgr.save(cfg)

    reloaded = mgr.load()
    assert reloaded["maintenance_records"]["Node 1"]["operating_hours"] == 125.5
    assert reloaded["maintenance_records"]["Node 1"]["servo_on_cycles"] == 42

    summary = summarize_maintenance_records(reloaded["maintenance_records"])
    report_data = LabReportData(
        generated_at="2026-12-14 12:00:00",
        station_title="SoftHMI Maint Test",
        plc_ip="192.168.250.1",
        mode="Simulation Mode",
        tag_profile="Test Ladder (Section0)",
        maintenance_summary=summary,
    )
    md = render_lab_report_markdown(report_data)
    html_out = render_lab_report_html(report_data)
    assert "## Preventive Maintenance Summary" in md
    assert "Electrolytic Capacitors" in md
    assert "<h2>Preventive Maintenance Summary</h2>" in html_out
    assert "R88M-K20030H-BS2" in html_out


def test_maintenance_dialog_servo_on_interlock_and_role_gating() -> None:
    QApplication.instance() or QApplication(sys.argv)
    writes: list[tuple[int, list[dict]]] = []
    dlg = MaintenanceDialog(on_write_live=lambda n, items: writes.append((n, items)))
    dlg.chk_confirm_servo_off.setChecked(True)

    # Blocked for non-Engineer
    dlg.set_permissions(False, True, servo_on=False)
    assert not dlg.btn_abs_enc_reset.isEnabled()
    assert not dlg.btn_clear_battery_warn.isEnabled()

    # Blocked when Servo ON even for Engineer
    dlg.set_permissions(True, True, servo_on=True)
    assert not dlg.btn_abs_enc_reset.isEnabled()
    assert "BLOCKED" in dlg.lbl_abs_enc_status.text()

    # Allowed when Engineer + Online + Servo OFF + Confirmed
    dlg.set_permissions(True, True, servo_on=False)
    assert dlg.btn_abs_enc_reset.isEnabled()
    dlg.btn_abs_enc_reset.click()
    assert len(writes) == 1
    assert writes[0][1][0]["index"] == 0x4102
    assert writes[0][1][0]["value"] == G5_MAGIC_ABS_ENC_SETUP
    dlg.close()
