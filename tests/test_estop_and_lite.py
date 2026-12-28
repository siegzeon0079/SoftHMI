"""Tests for hardwired E-Stop status display and sequence abort."""

from __future__ import annotations

import os
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from designer_launcher import find_designer_executable
from main import SoftHMIController
from plc_worker import TelemetrySnapshot
from sequence_runner import SequenceRunner, SequenceStep


def _wait_until(
    app: QApplication,
    predicate,
    timeout_s: float,
    description: str,
) -> None:
    """Process Qt events until predicate() is truthy or raise AssertionError."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app.processEvents()
    assert predicate(), f"Timed out after {timeout_s:.1f}s waiting for: {description}"


def test_estop_halts_motion_and_displays_banner(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        _wait_until(
            app,
            lambda: ctrl._conn_state == "sim" and ctrl._last_snapshot is not None,
            timeout_s=5.0,
            description="sim connection and initial telemetry snapshot",
        )

        # Enable servo and start jogging
        ctrl.btn_servo_on.setChecked(True)
        ctrl._on_servo_clicked()
        _wait_until(
            app,
            lambda: ctrl.lbl_sts_servo.text() == "ENABLED",
            timeout_s=4.0,
            description="servo enabled telemetry",
        )
        ctrl._on_jog_fwd_pressed()
        _wait_until(
            app,
            lambda: abs(float(ctrl.lcd_actual_vel.value())) >= 10.0,
            timeout_s=4.0,
            description="jog velocity >= 10.0",
        )

        # Trip simulated hardwired E-Stop
        ctrl.btn_sim_toggle_estop.click()
        _wait_until(
            app,
            lambda: (
                "E-STOP" in ctrl.lbl_fault_banner.text()
                and ctrl.lbl_fault_banner.property("fault") == "true"
                and ctrl.hw_topology._estop_active is True
            ),
            timeout_s=5.0,
            description="E-Stop active banner and topology update",
        )

        assert ctrl.lbl_fault_banner.property("fault") == "true"
        assert "E-STOP" in ctrl.lbl_fault_banner.text()
        assert ctrl.hw_topology._estop_active is True
        assert ctrl.lbl_sts_servo.text() == "DISABLED"
        assert ctrl._alarm_mgr.unacked_count() >= 1
        assert any(
            ctrl.tbl_alarm_log.item(r, 2).text() == "ESTOP"
            for r in range(ctrl.tbl_alarm_log.rowCount())
        )

        # Release E-Stop
        ctrl.btn_sim_toggle_estop.click()
        _wait_until(
            app,
            lambda: (
                ctrl.hw_topology._estop_active is False
                and ctrl.lbl_fault_banner.property("fault") == "false"
            ),
            timeout_s=5.0,
            description="E-Stop released and fault banner cleared",
        )
        assert ctrl.lbl_fault_banner.property("fault") == "false"
    finally:
        ctrl.shutdown()


def test_estop_aborts_sequence() -> None:
    runner = SequenceRunner()
    runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
    snap = TelemetrySnapshot(
        timestamp=0.1,
        actual_pos=0.0,
        actual_vel=0.0,
        actual_torque=0.0,
        servo_on=True,
        homed=True,
        busy=False,
        axis_error=False,
        drive_fault=False,
        error_id=0,
        fault_message="",
        poll_ms=5.0,
        estop_active=True,
    )
    runner.tick(snap, now=0.1)
    assert runner.state == "FAULTED"
    assert "E-Stop" in runner.status_message


def test_main_window_ui_qt_designer_compatible() -> None:
    ui_path = ROOT_DIR / "main_window.ui"
    tree = ET.parse(ui_path)
    root = tree.getroot()
    assert root.tag == "ui"
    assert root.attrib.get("version") == "4.0"
    assert root.findall(".//customwidgets") == [], "main_window.ui should use standard Qt widgets only"
    designer_exe = find_designer_executable()
    if sys.platform == "win32":
        assert designer_exe is not None and designer_exe.exists(), "pyside6-designer executable missing"
    elif designer_exe is not None:
        assert designer_exe.exists()
