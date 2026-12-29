"""Unit and headless UI tests for G5 Sub-Error/Warning/AL/Sysmac decoding and 10F3 DriveDiagDialog."""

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

from error_codes import (
    decode_al_status,
    decode_g5_sub_error,
    decode_g5_warning,
    decode_sysmac_error_status,
)
from g5_decoders import decode_diag_history_entry
from main import SoftHMIController
from plc_worker import PlcWorker


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_g5_sub_error_warning_al_and_sysmac_decoders() -> None:
    e11 = decode_g5_sub_error(0xF011)
    assert e11 is not None and "11.0" in e11.name

    e27 = decode_g5_sub_error(0xF727)
    assert e27 is not None and "27.7" in e27.name

    e30 = decode_g5_sub_error(0xF030)
    assert e30 is not None and "30.0" in e30.name and "STO" in e30.name

    e83 = decode_g5_sub_error(0xF383)
    assert e83 is not None and "83.3" in e83.name

    assert decode_g5_sub_error(0) is None

    wa0 = decode_g5_warning(0xFFA0)
    assert wa0 is not None and "Overload" in wa0.name
    wb1 = decode_g5_warning(0xFFB1)
    assert wb1 is not None and "Command" in wb1.name
    assert decode_g5_warning(0x0000) is None

    al = decode_al_status(0x001A)
    assert al is not None and "Sync" in al.name

    sys_ok = decode_sysmac_error_status(0)
    assert sys_ok["active"] is False and sys_ok["summary"] == "Normal"
    sys_err = decode_sysmac_error_status(0x00010016)
    assert sys_err["active"] is True and "0x00010016" in sys_err["raw_hex"]

    entry_w = decode_diag_history_entry(1, 0xFFA0)
    assert entry_w.severity == "WARN" and "Overload" in entry_w.title
    entry_f = decode_diag_history_entry(2, 0xF030)
    assert entry_f.severity == "FAULT" and "30.0" in entry_f.title


def test_plc_worker_sim_diag_history_and_resets() -> None:
    app = _get_app()
    worker = PlcWorker("192.168.250.1", sim_mode=True)
    io_events: list[dict] = []
    hist_events: list[dict] = []
    write_events: list[dict] = []
    worker.drive_io_updated.connect(io_events.append)
    worker.diag_history_loaded.connect(hist_events.append)
    worker.sdo_write_result.connect(write_events.append)

    worker.start()
    try:
        worker.inject_sim_warning(0xFFA0)
        worker.inject_sim_fault(0x1600, drive_fault=True)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            sim = worker._simulator.active_sim if worker._simulator is not None else None
            if (
                sim is not None
                and sim._active_warning == 0xFFA0
                and int(sim.tags.get(sim.t["sts_error_id"], 0) or 0) == 0x1600
            ):
                break
            app.processEvents()
            time.sleep(0.01)

        worker.refresh_drive_io_status(1)
        worker.enqueue_diag_history_read(1)
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and (not io_events or not hist_events):
            app.processEvents()
            time.sleep(0.03)

        assert len(io_events) >= 1
        assert len(hist_events) >= 1
        entries = hist_events[-1]["entries"]
        assert len(entries) == 2
        assert entries[0].severity == "WARN"
        assert entries[1].severity == "FAULT"

        # Drive Error Reset (4107) clears fault and warning
        worker.enqueue_sdo_writes(1, [{"key": "Reset", "index": 0x4107, "subindex": 0, "value": 0x74737274, "verify": False}])
        # Clear Drive History (2100) empties 10F3 ring
        worker.enqueue_sdo_writes(1, [{"key": "Clear", "index": 0x2100, "subindex": 0, "value": 0x6C636861, "verify": False}])
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and len(write_events) < 2:
            app.processEvents()
            time.sleep(0.03)
        assert all(w["ok"] for w in write_events[:2])

        hist_events.clear()
        worker.enqueue_diag_history_read(1)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not hist_events:
            app.processEvents()
            time.sleep(0.03)
        assert hist_events[0]["entries"] == []
    finally:
        worker.stop_worker()
        worker.wait(2000)


def test_drive_diag_dialog_warning_banner_and_alarm_merge(tmp_path: Path) -> None:
    app = _get_app()
    ctrl = SoftHMIController(
        save_on_exit=True,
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
        assert ctrl.worker is not None

        # Inject G5 Warning A0 and verify amber banner updates
        ctrl.worker.inject_sim_warning(0xFFA0)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and "Overload" not in ctrl.lbl_g5_warn_banner.text():
            app.processEvents()
            time.sleep(0.03)
        assert "Overload" in ctrl.lbl_g5_warn_banner.text()

        # Open DriveDiagDialog via button
        ctrl.btn_drive_history.click()
        app.processEvents()
        dlg = ctrl._drive_diag_dialog
        assert dlg is not None

        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and dlg.tbl_diag_history.rowCount() == 0:
            app.processEvents()
            time.sleep(0.03)
        assert dlg.tbl_diag_history.rowCount() >= 1

        # Operator cannot reset/clear; Engineer can
        ctrl.set_user_role("operator", persist=False)
        app.processEvents()
        assert dlg.btn_error_reset.isEnabled() is False
        assert dlg.btn_clear_history.isEnabled() is False

        ctrl.set_user_role("engineer", persist=False)
        app.processEvents()
        assert dlg.btn_error_reset.isEnabled() is True
        assert dlg.btn_clear_history.isEnabled() is True

        # Merge into AlarmManager
        before = len(ctrl._alarm_mgr.records)
        dlg.btn_merge_alarms.click()
        app.processEvents()
        assert len(ctrl._alarm_mgr.records) > before
        assert any(r.source == "G5_10F3" for r in ctrl._alarm_mgr.records)

        dlg.close()
    finally:
        ctrl.shutdown()
