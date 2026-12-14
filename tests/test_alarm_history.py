"""Tests for persistent alarm history, CSV/JSON export, and ack-required workflow."""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from alarm_manager import AlarmHistoryManager
from main import SoftHMIController


def test_alarm_history_persistence_and_export(tmp_path: Path) -> None:
    store_path = tmp_path / "alarm_history.json"
    mgr = AlarmHistoryManager(file_path=store_path, max_rows=50, persist=True)
    r_info = mgr.add("INFO", "HMI", "Booted")
    r_fault = mgr.add("FAULT", "AXIS", "Overtravel 0x5430")
    r_alarm = mgr.add("ALARM", "WDOG", "Watchdog tripped")

    assert not r_info.requires_ack and r_info.acknowledged
    assert r_fault.requires_ack and not r_fault.acknowledged
    assert r_alarm.requires_ack and not r_alarm.acknowledged
    assert mgr.unacked_count() == 2

    # Reload from disk into a fresh manager
    mgr2 = AlarmHistoryManager(file_path=store_path, max_rows=50, persist=True)
    mgr2.load()
    assert len(mgr2.records) == 3
    assert mgr2.unacked_count() == 2
    assert mgr2.records[0].id == r_alarm.id  # newest-first

    # Ack one, clear with keep_unacked=True
    assert mgr2.acknowledge(r_fault.id) is True
    assert mgr2.unacked_count() == 1
    removed = mgr2.clear(keep_unacked=True)
    assert removed == 2
    assert len(mgr2.records) == 1 and mgr2.records[0].id == r_alarm.id

    # Ack all, then export CSV & JSON
    assert mgr2.acknowledge_all() == 1
    assert mgr2.unacked_count() == 0

    csv_path = mgr2.export_csv(tmp_path / "alarms.csv")
    json_path = mgr2.export_json(tmp_path / "alarms.json")
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert len(rows) == 2 and rows[1][2] == "ALARM" and rows[1][6] == "True"
    exported = json.loads(json_path.read_text(encoding="utf-8"))
    assert exported["count"] == 1 and exported["unacked_count"] == 0


def test_ack_required_blocks_reset_until_acknowledged(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    cfg_path = tmp_path / "cfg.json"
    alarm_path = tmp_path / "alarms.json"

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=cfg_path,
        alarm_history_path=alarm_path,
    )
    try:
        ctrl.chk_require_ack.setChecked(True)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and ctrl._conn_state != "sim":
            app.processEvents()
            time.sleep(0.02)
        assert ctrl._conn_state == "sim"

        ctrl.btn_sim_fault_drive.click()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and ctrl.lbl_fault_banner.property("fault") != "true":
            app.processEvents()
            time.sleep(0.02)
        assert ctrl._alarm_mgr.unacked_count() >= 1
        assert "Unacked:" in ctrl.lbl_unacked_count.text()

        # Attempt MC_Reset while unacknowledged -> must be blocked
        ctrl.btn_reset.click()
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)
        assert ctrl.lbl_fault_banner.property("fault") == "true", "Reset should be blocked until ack"

        # Acknowledge all, then MC_Reset clears the fault
        ctrl.btn_ack_all.click()
        assert ctrl._alarm_mgr.unacked_count() == 0
        assert ctrl.lbl_unacked_count.text() == "All Acked"
        ctrl.btn_reset.click()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and ctrl.lbl_fault_banner.property("fault") != "false":
            app.processEvents()
            time.sleep(0.02)
        assert ctrl.lbl_fault_banner.property("fault") == "false"

        csv_out = ctrl.export_alarm_history(tmp_path / "exported.csv")
        assert csv_out.exists()
    finally:
        ctrl.shutdown()

    # Verify persistence across SoftHMIController restart
    ctrl2 = SoftHMIController(
        save_on_exit=False,
        config_path=cfg_path,
        alarm_history_path=alarm_path,
    )
    try:
        assert ctrl2.tbl_alarm_log.rowCount() >= 2
        assert any("0x1600" in ctrl2.tbl_alarm_log.item(r, 3).text() for r in range(ctrl2.tbl_alarm_log.rowCount()))
    finally:
        ctrl2.shutdown()
