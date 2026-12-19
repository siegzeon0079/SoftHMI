"""Tests for Phase 9.1 & 9.2: Bench Commissioning Wizard and Motion Profile Calculator."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from commissioning_dialog import CommissioningWizardDialog
from commissioning_wizard import (
    CommissioningState,
    build_no_cn1_sdo_writes,
    build_safe_lab_torque_writes,
    completion_stats,
    evaluate_telemetry_progress,
    export_commissioning_report,
)
from main import SoftHMIController
from motion_profile import compute_motion_profile
from plc_worker import TelemetrySnapshot
from position_calibration_dialog import PositionCalibrationDialog
from profile_dialog import MotionProfileDialog


def test_commissioning_wizard_sdo_builders_and_auto_progress(tmp_path: Path) -> None:
    no_cn1 = {it["index"]: it["value"] for it in build_no_cn1_sdo_writes()}
    assert no_cn1 == {0x3504: 1, 0x3400: 0}

    trq = {it["index"]: it["value"] for it in build_safe_lab_torque_writes(30.0)}
    assert trq == {0x60E0: 300, 0x60E1: 300}

    state = CommissioningState(cn1_cable_installed=False)
    done0, total0, _ = completion_stats(state)
    assert done0 == 0 and total0 == 9

    snap = TelemetrySnapshot(
        timestamp=1.0,
        actual_pos=1000.0,
        actual_vel=5000.0,  # 30 RPM @ 10,000 pls/rev
        actual_torque=12.0,
        servo_on=True,
        homed=True,
        busy=False,
        axis_error=False,
        drive_fault=False,
        error_id=0,
        fault_message="",
        poll_ms=5.0,
        move_done=True,
    )
    newly = evaluate_telemetry_progress(state, snap, pulses_per_rev=10_000.0)
    assert set(newly) == {"servo_on", "low_speed_jog", "home_axis", "rel_move"}
    done1, total1, pct1 = completion_stats(state)
    assert done1 == 4 and total1 == 9 and pct1 > 40.0

    md_path = export_commissioning_report(state, tmp_path / "signoff.md", operator="Operator A")
    txt = md_path.read_text(encoding="utf-8")
    assert "Operator A" in txt
    assert "R88D-KN02H-ECT" in txt
    assert "No (3504=1, 3400=0 mode)" in txt


def test_position_calibration_dialog_requires_live_safe_state_and_reads_only() -> None:
    QApplication.instance() or QApplication(sys.argv)
    requests: list[tuple[int, list[dict]]] = []
    dialog = PositionCalibrationDialog(
        axis_id="MC_Axis000",
        node_adr=2,
        current_pulses_per_rev=10_000.0,
        on_read_sdo=lambda node, items: requests.append((node, items)),
    )
    try:
        snap = TelemetrySnapshot(
            timestamp=time.monotonic(),
            actual_pos=100.0,
            actual_vel=0.0,
            actual_torque=0.0,
            servo_on=False,
            homed=False,
            busy=False,
            axis_error=False,
            drive_fault=False,
            error_id=0,
            fault_message="",
            poll_ms=5.0,
        )
        dialog.update_telemetry(snap)
        dialog.set_connection(online=True, simulation=True)
        dialog.chk_servo_disabled.setChecked(True)
        dialog.chk_brake_released.setChecked(True)
        dialog.chk_load_secured.setChecked(True)
        assert not dialog.btn_capture.isEnabled()

        dialog.set_connection(online=True, simulation=False)
        dialog.btn_capture.click()
        assert len(requests) == 1
        node, items = requests[0]
        assert node == 2
        assert items[0]["index"] == 0x6064
        assert items[0]["subindex"] == 0
        assert dialog._stage_index == 0

        dialog.on_sdo_read_completed(
            {"key": items[0]["key"], "ok": True, "value": 500}
        )
        assert dialog._stage_index == 1
        assert "Baseline captured" in dialog.lbl_feedback.text()

        for axis_position, drive_position in ((5_100.0, 131_500), (100.0, 500)):
            dialog.update_telemetry(
                TelemetrySnapshot(
                    timestamp=time.monotonic(),
                    actual_pos=axis_position,
                    actual_vel=0.0,
                    actual_torque=0.0,
                    servo_on=False,
                    homed=False,
                    busy=False,
                    axis_error=False,
                    drive_fault=False,
                    error_id=0,
                    fault_message="",
                    poll_ms=5.0,
                )
            )
            dialog.btn_capture.click()
            _, items = requests[-1]
            dialog.on_sdo_read_completed(
                {"key": items[0]["key"], "ok": True, "value": drive_position}
            )
        assert dialog._stage_index == 3
        assert "Measured drive command units per motor revolution: 262,000.000" in dialog.txt_result.toPlainText()
        assert "10,000.000000 current Sysmac axis units per motor revolution" in dialog.txt_result.toPlainText()
    finally:
        dialog.close()


def test_motion_profile_trapezoidal_triangular_scurve_and_warnings() -> None:
    # Trapezoidal
    trap = compute_motion_profile(500_000.0, 500_000.0, 1_000_000.0, 1_000_000.0, jerk_pls_s3=0.0)
    assert trap.profile_shape == "Trapezoidal"
    assert trap.t_cruise > 0.0
    assert abs(trap.positions[-1] - 500_000.0) < 1e-3
    assert abs(trap.v_peak_rpm - 3000.0) < 1e-3
    assert not trap.exceeds_3000_rpm

    # Triangular (short distance)
    tri = compute_motion_profile(10_000.0, 500_000.0, 100_000.0, 100_000.0, jerk_pls_s3=0.0)
    assert tri.profile_shape == "Triangular"
    assert tri.t_cruise == 0.0
    assert abs(tri.positions[-1] - 10_000.0) < 1e-3

    # S-Curve + > 3,000 RPM warning
    scurve = compute_motion_profile(1_500_000.0, 600_000.0, 500_000.0, 500_000.0, jerk_pls_s3=2_000_000.0)
    assert scurve.profile_shape == "S-Curve"
    assert scurve.exceeds_3000_rpm is True
    assert abs(scurve.positions[-1] - 1_500_000.0) < 1e-3


def test_commissioning_and_profile_dialogs_and_1024x720_clearance(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    writes: list[tuple[int, list[dict]]] = []
    wiz = CommissioningWizardDialog(on_write_live=lambda n, items: writes.append((n, items)))
    wiz.set_permissions(False, True)
    assert not wiz.btn_apply_no_cn1.isEnabled()
    assert not wiz.btn_apply_safe_torque.isEnabled()

    wiz.set_permissions(True, True)
    assert wiz.btn_apply_no_cn1.isEnabled()
    wiz.btn_apply_no_cn1.click()
    wiz.btn_apply_safe_torque.click()
    wiz.btn_position_calibration.click()
    assert wiz._calibration_dialog is not None
    assert not wiz._calibration_dialog.btn_capture.isEnabled()
    wiz._calibration_dialog.close()
    assert len(writes) == 2
    wiz.close()

    applied: list[tuple[float, float, float, float, float]] = []
    prof = MotionProfileDialog(on_apply_tab1=lambda d, v, a, dec, j: applied.append((d, v, a, dec, j)))
    prof.spin_distance.setValue(25_000.0)
    prof.btn_apply_tab1.click()
    assert len(applied) == 1 and applied[0][0] == 25_000.0
    prof.close()

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        app.processEvents()
        assert ctrl.btn_profile_preview.width() > 40
        assert ctrl.btn_commissioning_wizard.width() > 30
        assert ctrl.btn_lab_exercises.width() > 30
        assert ctrl.btn_drive_history.x() + ctrl.btn_drive_history.width() <= ctrl.window.width()
    finally:
        ctrl.shutdown()
