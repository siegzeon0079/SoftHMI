"""Tests for G5 Operating Mode (6060), Homing Method (6098), and Dynamic Torque Limits (60E0/60E1)."""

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

from g5_catalog import (
    decode_unit_version,
    validate_homing_method,
    validate_mode_for_version,
)
from main import SoftHMIController
from plc_worker import MotionSimulator


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_mode_and_homing_validation() -> None:
    v1 = decode_unit_version(0x00010000).capabilities
    v20 = decode_unit_version(0x00020000).capabilities
    v21 = decode_unit_version(0x00020001, serial_u32=123).capabilities

    assert validate_mode_for_version(8, v1)[0] is True
    assert validate_mode_for_version(9, v1)[0] is False
    assert validate_mode_for_version(9, v20)[0] is True
    assert validate_mode_for_version(1, v20)[0] is False
    assert validate_mode_for_version(1, v21)[0] is True
    assert validate_mode_for_version(99, v21)[0] is False

    for m in (8, 12, 19, 20, 33, 34, 35):
        assert validate_homing_method(m)[0] is True
    assert validate_homing_method(7)[0] is False


def test_simulator_mode_gating_homing_fault_and_torque_clamping() -> None:
    sim = MotionSimulator()
    # Ver 2.0 blocks PP (1)
    sim.set_unit_version(0x00020000, 0)
    ok_pp, _, msg_pp = sim.write_sdo(0x6060, 0, 1)
    assert ok_pp is False and "2.1" in msg_pp

    # Ver 2.1 allows CSV (9) when Servo OFF, blocks when Servo ON
    sim.set_unit_version(0x00020001, 0x1111)
    assert sim.write_sdo(0x6060, 0, 9)[0] is True
    assert sim.read_sdo(0x6061, 0) == (True, 9, "")

    sim.tags[sim.t["sts_servo_on"]] = True
    assert sim.write_sdo(0x6060, 0, 8)[0] is False
    sim.tags[sim.t["sts_servo_on"]] = False

    # Invalid homing method triggers Error 91.1 (0xF191)
    ok_hm, _, _ = sim.write_sdo(0x6098, 0, 4)
    assert ok_hm is False
    assert sim.tags[sim.t["sts_error_id"]] == 0xF191
    assert sim.tags[sim.t["sts_drive_fault"]] is True

    # Reset fault and test torque clamping at 5.0% (60E0 = 50)
    sim.write_sdo(0x4107, 0, 0x74737274)
    sim.write_sdo(0x60E0, 0, 50)
    sim.write_sdo(0x60E1, 0, 50)
    sim.tags[sim.t["cmd_start_pg"]] = True
    sim.tags[sim.t["cmd_servo_on"]] = True
    sim.tags[sim.t["param_target_vel"]] = 200000.0
    sim.tags[sim.t["param_accel"]] = 100000.0
    sim.tags[sim.t["cmd_jog_fwd"]] = True
    for _ in range(5):
        sim.step(0.1)
    assert abs(float(sim.tags[sim.t["act_torque"]])) <= 5.01
    assert sim._torque_limited is True
    _, sw1, _ = sim.read_sdo(0x4000, 0)
    assert int(sw1) & 0x0008  # TLIMT bit


def test_drive_params_mode_torque_tab_and_tlimt_pill(tmp_path: Path) -> None:
    app = _get_app()
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and ctrl._conn_state != "sim":
            app.processEvents()
            time.sleep(0.03)
        assert ctrl._conn_state == "sim"

        ctrl.set_user_role("engineer", persist=False)
        ctrl.btn_drive_params.click()
        app.processEvents()
        dlg = ctrl._drive_params_dialog
        assert dlg is not None
        assert dlg.tab_drive.count() == 2

        # Switch to Mode, Torque & Limits tab and apply 5% torque limit
        dlg.tab_drive.setCurrentIndex(1)
        dlg.spin_trq_lim_fwd.setValue(5.0)
        dlg.spin_trq_lim_rev.setValue(5.0)
        dlg.btn_apply_torque_limits.click()
        assert ctrl.worker is not None and ctrl.worker._simulator is not None
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and ctrl.worker._simulator.active_sim.read_sdo(0x60E0, 0) != (True, 50, ""):
            app.processEvents()
            time.sleep(0.01)

        assert ctrl.worker._simulator.active_sim.read_sdo(0x60E0, 0) == (True, 50, "")

        # Jog forward to trigger TLIMT pill on Tab 1
        ctrl.worker.enqueue_write("cmd_start_pg", True)
        ctrl.worker.enqueue_write("cmd_servo_on", True)
        ctrl.worker.enqueue_write("param_target_vel", 200000.0)
        ctrl.worker.enqueue_write("param_accel", 100000.0)
        ctrl.worker.enqueue_write("cmd_jog_fwd", True)
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and "TLIMT" not in ctrl.lbl_sts_cia_mode.text():
            app.processEvents()
            time.sleep(0.05)
        assert "TLIMT" in ctrl.lbl_sts_cia_mode.text()

        dlg.close()
    finally:
        ctrl.shutdown()
