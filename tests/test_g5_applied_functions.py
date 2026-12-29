"""Tests for Software Position Limits (607D/3801), Backlash (3704-3706), and Touch Probe (60B8-60BD)."""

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

from main import SoftHMIController
from plc_worker import PlcWorker


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_limits_mismatch_and_backlash_write(tmp_path: Path) -> None:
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

        dlg.tab_drive.setCurrentIndex(1)
        assert "Matches" in dlg.lbl_limit_mismatch.text()

        dlg.spin_sw_lim_max.setValue(1_000_000)
        app.processEvents()
        assert "Mismatch" in dlg.lbl_limit_mismatch.text()

        dlg.cbo_backlash_sel.setCurrentIndex(1)
        dlg.spin_backlash_amt.setValue(42)
        dlg.spin_backlash_tc.setValue(150)
        dlg.btn_apply_limits_backlash.click()

        assert ctrl.worker is not None and ctrl.worker._simulator is not None
        sim = ctrl.worker._simulator.active_sim
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not (
            sim.read_sdo(0x607D, 2) == (True, 1_000_000, "")
            and sim.read_sdo(0x3704, 0) == (True, 1, "")
            and sim.read_sdo(0x3705, 0) == (True, 42, "")
            and sim.read_sdo(0x3706, 0) == (True, 150, "")
        ):
            app.processEvents()
            time.sleep(0.01)

        assert sim.read_sdo(0x607D, 2) == (True, 1_000_000, "")
        assert sim.read_sdo(0x3704, 0) == (True, 1, "")
        assert sim.read_sdo(0x3705, 0) == (True, 42, "")
        assert sim.read_sdo(0x3706, 0) == (True, 150, "")

        dlg.close()
    finally:
        ctrl.shutdown()


def test_touch_probe_latch_sim_and_dialog(tmp_path: Path) -> None:
    app = _get_app()
    worker = PlcWorker("192.168.250.1", sim_mode=True)
    probe_events: list[dict] = []
    worker.touch_probe_updated.connect(probe_events.append)

    worker.start()
    try:
        assert worker._simulator is not None
        worker._simulator.active_sim.tags[worker._simulator.active_sim.t["act_pos"]] = 12345.0
        worker.trigger_sim_touch_probe(probe=1, edge="pos")
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not probe_events:
            app.processEvents()
            time.sleep(0.03)
        assert len(probe_events) == 1
        assert probe_events[0]["tp1_pos"] == 12345
        assert probe_events[0]["status"] & 0x0002
    finally:
        worker.stop_worker()
        worker.wait(2000)

    # Headless DriveDiagDialog Touch Probe button check
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg2.json",
        alarm_history_path=tmp_path / "alarms2.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and ctrl._conn_state != "sim":
            app.processEvents()
            time.sleep(0.03)

        ctrl.set_user_role("engineer", persist=False)
        ctrl.btn_drive_history.click()
        app.processEvents()
        dlg = ctrl._drive_diag_dialog
        assert dlg is not None
        assert ctrl.worker is not None and ctrl.worker._simulator is not None
        ctrl.worker._simulator.active_sim.tags[ctrl.worker._simulator.active_sim.t["act_pos"]] = 7777.0

        dlg.btn_arm_tp1.click()
        dlg.btn_sim_latch.click()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and "7,777" not in dlg.lbl_tp_values.text():
            app.processEvents()
            time.sleep(0.03)
        assert "7,777" in dlg.lbl_tp_values.text()
        dlg.close()
    finally:
        ctrl.shutdown()
