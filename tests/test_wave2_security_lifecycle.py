"""Wave 2 regression tests for role security, UI permissions, lifecycle, concurrency, and diagnostics."""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import shiboken6
from PySide6.QtWidgets import QApplication

import app_logging
from config_manager import ConfigManager, _merge_config_dict
from drive_scanner_dialog import DriveScannerDialog
from error_codes import decode_error_id, format_fault_banner
from hmi_designer import HmiDesignerDialog
from main import SoftHMIController
from maintenance_dialog import MaintenanceDialog
from plc_worker import PlcWorker, TelemetrySnapshot
from sequence_runner import SequenceRunner, SequenceStep
from smc2_dialog import DriveParamsDialog
from user_roles import (
    MIN_PIN_PBKDF2_ITERATIONS,
    ROLE_ENGINEER,
    ROLE_OPERATOR,
    hash_pin,
    is_pin_hashed,
    verify_pin,
    verify_role_switch,
)


def _snap(**kw: Any) -> TelemetrySnapshot:
    base: dict[str, Any] = {
        "timestamp": 1.0,
        "actual_pos": 0.0,
        "actual_vel": 0.0,
        "actual_torque": 0.0,
        "servo_on": True,
        "homed": True,
        "busy": False,
        "axis_error": False,
        "drive_fault": False,
        "error_id": 0,
        "fault_message": "",
        "poll_ms": 5.0,
        "mc_en": True,
        "startpg": True,
    }
    base.update(kw)
    return TelemetrySnapshot(**base)


def test_pin_hashing_migration_and_bundle_stripping(tmp_path: Path, monkeypatch: Any) -> None:
    """H7: PBKDF2 PIN hashing, legacy migration on load, bundle stripping, and HmiDesignerDialog preservation."""
    import config_manager as _cfg_mod
    import user_roles as _roles_mod

    # Verify default production iteration count (600,000) once, then use MIN_PIN_PBKDF2_ITERATIONS
    # for the remaining migration/bundle/dialog checks so tests stay fast without weakening production.
    h1 = hash_pin("1234")
    assert is_pin_hashed(h1)

    _orig_hash_pin = _roles_mod.hash_pin

    def _fast_hash_pin(pin: str, *, salt_hex: str | None = None, iterations: int = MIN_PIN_PBKDF2_ITERATIONS) -> str:
        return _orig_hash_pin(pin, salt_hex=salt_hex, iterations=iterations)

    monkeypatch.setattr(_roles_mod, "hash_pin", _fast_hash_pin)
    monkeypatch.setattr(_cfg_mod, "hash_pin", _fast_hash_pin)

    h2 = _fast_hash_pin("1234")
    assert is_pin_hashed(h2)
    assert h1 != h2  # unique random salt
    assert _fast_hash_pin(h1) == h1  # idempotent
    assert verify_pin("1234", h1) is True
    assert verify_pin("9999", h1) is False
    assert verify_role_switch(ROLE_OPERATOR, ROLE_ENGINEER, "0000", h1, _fast_hash_pin("0000"))[0] is True
    assert verify_role_switch(ROLE_OPERATOR, ROLE_ENGINEER, "1234", h1, _fast_hash_pin("0000"))[0] is False

    cfg_path = tmp_path / "legacy.json"
    cfg_path.write_text(
        json.dumps(
            {
                "operator_lock": {"enabled": True, "pin": "4321"},
                "user_roles": {
                    "active_role": "operator",
                    "instructor_pin": "4321",
                    "engineer_pin": "8765",
                },
            }
        ),
        encoding="utf-8",
    )
    mgr = ConfigManager(cfg_path)
    loaded = mgr.load()
    assert set(loaded["operator_lock"]) == {"enabled", "pin"}
    assert is_pin_hashed(loaded["operator_lock"]["pin"])
    assert verify_pin("4321", loaded["operator_lock"]["pin"])
    assert is_pin_hashed(loaded["user_roles"]["engineer_pin"])
    assert verify_pin("8765", loaded["user_roles"]["engineer_pin"])

    # Migrated on disk too
    disk_raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert is_pin_hashed(disk_raw["operator_lock"]["pin"])
    assert is_pin_hashed(disk_raw["user_roles"]["engineer_pin"])

    # export_bundle strips PINs by default; include_pins=True includes hashed PINs
    stripped_path = tmp_path / "stripped_bundle.json"
    mgr.export_bundle(stripped_path, loaded)
    stripped_raw = json.loads(stripped_path.read_text(encoding="utf-8"))
    assert "pin" not in stripped_raw["operator_lock"]
    assert "instructor_pin" not in stripped_raw["user_roles"]
    assert "engineer_pin" not in stripped_raw["user_roles"]

    # import_setup_bundle preserves station local PINs when importing stripped bundle
    QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=cfg_path,
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.import_setup_bundle(stripped_path)
        assert verify_pin("4321", ctrl._config["operator_lock"]["pin"])
        assert verify_pin("8765", ctrl._config["user_roles"]["engineer_pin"])

        # Importing a bundle WITH PINs still preserves local PINs unless overwrite_pins=True
        pin_bundle_path = tmp_path / "pin_bundle.json"
        other_cfg = json.loads(json.dumps(loaded))
        other_cfg["operator_lock"]["pin"] = _fast_hash_pin("1111")
        other_cfg["user_roles"]["instructor_pin"] = _fast_hash_pin("1111")
        other_cfg["user_roles"]["engineer_pin"] = _fast_hash_pin("2222")
        mgr.export_bundle(pin_bundle_path, other_cfg, include_pins=True)

        ctrl.import_setup_bundle(pin_bundle_path)
        assert verify_pin("4321", ctrl._config["operator_lock"]["pin"])
        assert verify_pin("8765", ctrl._config["user_roles"]["engineer_pin"])

        ctrl.import_setup_bundle(pin_bundle_path, overwrite_pins=True)
        assert verify_pin("1111", ctrl._config["operator_lock"]["pin"])
        assert verify_pin("2222", ctrl._config["user_roles"]["engineer_pin"])

        # Restore 4321/8765 for the designer dialog check below
        ctrl._config["operator_lock"]["pin"] = loaded["operator_lock"]["pin"]
        ctrl._config["user_roles"]["instructor_pin"] = loaded["user_roles"]["instructor_pin"]
        ctrl._config["user_roles"]["engineer_pin"] = loaded["user_roles"]["engineer_pin"]

        # HmiDesignerDialog leaves hashed PIN inputs blank and preserves existing hashes
        dlg = HmiDesignerDialog(
            ctrl._config["ui_customization"],
            ctrl._default_labels,
            lock_pin=ctrl._config["user_roles"]["instructor_pin"],
            engineer_pin=ctrl._config["user_roles"]["engineer_pin"],
        )
        assert dlg.txt_lock_pin.text() == ""
        assert dlg.txt_engineer_pin.text() == ""
        assert dlg.get_lock_pin() == ctrl._config["user_roles"]["instructor_pin"]
        assert dlg.get_engineer_pin() == ctrl._config["user_roles"]["engineer_pin"]
        dlg.close()
    finally:
        ctrl.shutdown()


def test_operator_permission_leaks_and_stale_states(tmp_path: Path) -> None:
    """H8, M6, M7: Operator stays locked out across UI syncs; offline/node states stay accurate."""
    QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        # Multi-axis with Node 3 on active axis and no .smc2 loaded
        ctrl._config["axes"][0]["ecat_node"] = 3
        ctrl.set_user_role(ROLE_OPERATOR, persist=False)

        ctrl._sync_sim_mode_ui(False)
        assert not ctrl.line_plc_ip.isEnabled()

        ctrl._switch_scaler("mm", 100.0)
        assert not ctrl.spin_pulses_per_unit.isEnabled()

        ctrl._load_active_axis_into_ui()
        assert not ctrl.spin_pulses_per_unit.isEnabled()

        assert not ctrl.btn_sim_toggle_estop.isEnabled()  # disconnected on startup

        ctrl._set_motion_controls_enabled(True)
        assert not ctrl.btn_seq_teach.isEnabled()
        assert ctrl.btn_sim_toggle_estop.isEnabled()  # sim mode online

        ctrl.chk_sim_mode.setChecked(False)
        ctrl._set_motion_controls_enabled(True)
        assert not ctrl.btn_sim_toggle_estop.isEnabled()  # live mode disables sim E-Stop

        ctrl._set_motion_controls_enabled(False)

        # Disconnected DriveParamsDialog disables btn_read_live and uses active axis node 3
        ctrl._on_drive_params_clicked()
        dp_dlg = ctrl._drive_params_dialog
        assert isinstance(dp_dlg, DriveParamsDialog)
        assert not dp_dlg.btn_read_live.isEnabled()
        assert dp_dlg._target_node_adr() == 3

        # DriveScannerDialog resets _scanning on disconnect
        scan_dlg = DriveScannerDialog()
        scan_dlg.set_permissions(True, True)
        scan_dlg._scanning = True
        scan_dlg.set_permissions(True, False)
        assert scan_dlg._scanning is False
        assert not scan_dlg.btn_cancel_scan.isEnabled()
        scan_dlg.close()
    finally:
        ctrl.shutdown()


def test_following_error_maintenance_sequence_and_fault_banner(tmp_path: Path) -> None:
    """H9, H10, M8, L3: Follow-err buffer sync, MaintenanceDialog clear, sticky Home, 0xFxxx decode."""
    QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_show_follow_err.setChecked(True)
        # Create >300 row CSV without follow_err_pls column
        csv_path = tmp_path / "replay.csv"
        lines = ["elapsed_s,actual_pos_pls,actual_vel_pls_s,actual_torque_pct"]
        for i in range(320):
            lines.append(f"{i * 0.1:.2f},{i * 10.0:.1f},{100.0:.1f},{5.0:.1f}")
        csv_path.write_text("\n".join(lines), encoding="utf-8")

        rows = ctrl.load_csv_replay(csv_path)
        assert rows == 320
        assert len(ctrl._follow_err_buf) == len(ctrl._time_buf) == 320

        # Unit switch rescales follow_err_buf without shape mismatch
        ctrl._switch_scaler("mm", 100.0)
        assert len(ctrl._follow_err_buf) == len(ctrl._time_buf) == 320

        # Axis switch clears follow_err_buf and peak
        ax1 = dict(ctrl._config["axes"][0])
        ax1["axis_id"] = "MC_Axis001"
        ax1["label"] = "Axis 1"
        ctrl._config["axes"].append(ax1)
        ctrl._peak_follow_err_pls = 123.0
        assert ctrl.select_axis("MC_Axis001", persist=False) is True
        assert len(ctrl._follow_err_buf) == 0
        assert ctrl._peak_follow_err_pls == 0.0
    finally:
        ctrl.shutdown()

    # M8: MaintenanceDialog clears BLOCKED: when Servo turns OFF, preserves 4102h message
    m_dlg = MaintenanceDialog()
    m_dlg.set_permissions(True, True, servo_on=True)
    assert m_dlg.lbl_abs_enc_status.text().startswith("BLOCKED:")
    m_dlg.set_permissions(True, True, servo_on=False)
    assert m_dlg.lbl_abs_enc_status.text() == "Status: Idle"
    m_dlg.on_sdo_write_result({"index": 0x4102, "ok": True})
    assert "4102h executed" in m_dlg.lbl_abs_enc_status.text()
    m_dlg.set_permissions(True, True, servo_on=False)
    assert "4102h executed" in m_dlg.lbl_abs_enc_status.text()
    m_dlg.close()

    # H10: Sticky homed=True at Home dispatch must not advance before motion
    runner = SequenceRunner()
    runner.start([SequenceStep("Home")], now=0.0)
    cmd = runner.tick(_snap(homed=True, home_done=True, busy=False), now=0.1)
    assert cmd is not None and cmd["action"] == "home"
    runner.tick(_snap(homed=True, home_done=True, busy=False), now=1.0)
    assert runner.state == "RUNNING" and runner.current_index == 0

    # L3: 0xFxxx G5 sub-error decoding vs unknown non-G5 0xABCD
    info_f = decode_error_id(0xF191)
    assert info_f is not None and "91.1" in info_f.name
    banner_f = format_fault_banner(True, True, 0xF191)
    assert "91.1" in banner_f
    assert decode_error_id(0xABCD) is None


def test_lifecycle_reload_shutdown_worker_exit_and_atomic_config(tmp_path: Path) -> None:
    """H11, H12, H13, M4: Designer survive reload_ui, idempotent shutdown, worker exit, corrupt config."""
    # H13: _merge_config_dict handles corrupt numeric values and atomic save leaves no .tmp
    corrupt = {
        "distance": "bad",
        "velocity": float("nan"),
        "accel": None,
        "presets": {"Bad": {"distance": "oops", "velocity": float("inf")}},
    }
    merged = _merge_config_dict(corrupt)
    assert merged["distance"] == 500_000.0
    assert merged["velocity"] == 500_000.0
    assert merged["presets"]["Bad"]["distance"] == 500_000.0

    cfg_path = tmp_path / "atomic_cfg.json"
    mgr = ConfigManager(cfg_path)
    mgr.save(merged)
    assert cfg_path.exists()
    assert not list(tmp_path.glob("*.tmp"))

    # H11, H12: reload_ui closes modeless designer cleanly; _on_worker_finished resets UI
    QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=cfg_path,
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl._on_open_designer_clicked()
        old_dlg = ctrl._designer_dialog
        assert old_dlg is not None and shiboken6.isValid(old_dlg)
        assert ctrl.reload_ui() is True
        assert ctrl._designer_dialog is None
        ctrl._on_open_designer_clicked()
        assert ctrl._designer_dialog is not None and shiboken6.isValid(ctrl._designer_dialog)

        # _on_worker_finished cleanup
        ctrl._start_csv_recording()
        ctrl._seq_runner.start([SequenceStep("Dwell", dwell_s=10.0)], now=0.0)
        ctrl._set_lamp(ctrl.led_pwr_status, "green")

        class _FinishedWorker:
            def isRunning(self) -> bool:
                return False

            def stop_worker(self) -> None:
                pass

            def wait(self, _ms: int = 0) -> bool:
                return True

        ctrl.worker = _FinishedWorker()  # type: ignore[assignment]
        ctrl._conn_state = "sim"
        ctrl._on_worker_finished()
        assert ctrl.worker is None
        assert ctrl._csv_writer is None
        assert not ctrl._seq_runner.is_running
        assert ctrl.led_pwr_status.property("state") == "off"

        # Idempotent shutdown
        ctrl.shutdown()
        ctrl.shutdown()
    finally:
        ctrl.shutdown()


def test_worker_thread_safety_sdo_bytes_casing_dedup_and_logging(
    tmp_path: Path, monkeypatch: Any, caplog: Any
) -> None:
    """M1, M2, M5, M9, L1: Sim snapshot/seed, SDO bytes/casing, pulse dedup, UI & app logging."""
    QApplication.instance() or QApplication(sys.argv)

    # M1: thread-safe sim snapshot & seed
    w_sim = PlcWorker(ip_address="192.168.250.1", sim_mode=True)
    snap_tags = w_sim.get_sim_tags_snapshot()
    assert snap_tags is not None and "HMI_Act_Pos" in snap_tags
    w_sim.seed_sim_sdo({(0x3100, 0): 55}, axis_id="MC_Axis000")
    w_sim._drain_write_queue()
    assert w_sim._simulator is not None
    assert w_sim._simulator.read_sdo(0x3100, 0) == (True, 55, "")

    # L1: Pulse deduplication (Home deduplicated; cmd_stop never suppressed)
    w_sim.enqueue_pulse("cmd_home", 0.5)
    w_sim._drain_write_queue()
    assert len(w_sim._scheduled_resets) == 1
    w_sim.enqueue_pulse("cmd_home", 0.5)
    w_sim._drain_write_queue()
    assert len(w_sim._scheduled_resets) == 1  # duplicate ignored
    w_sim.enqueue_pulse("cmd_stop", 0.5)
    w_sim._drain_write_queue()
    assert len(w_sim._scheduled_resets) == 2  # stop never suppressed

    # M2 & M5: _step_sdo_write_queue bytes readback + _resolve_live_tag casing
    w_live = PlcWorker(ip_address="192.168.250.1", sim_mode=False)
    w_live._canonical_tags = {
        "hmi_sdo_nodeadr": "hmi_sdo_nodeadr",
        "hmi_sdo_index": "hmi_sdo_index",
        "hmi_sdo_subindex": "hmi_sdo_subindex",
        "hmi_sdo_writedata": "hmi_sdo_writedata",
        "hmi_sdo_writesize": "hmi_sdo_writesize",
        "hmi_sdo_writereq": "hmi_sdo_writereq",
        "hmi_sdo_writedone": "hmi_sdo_writedone",
        "hmi_sdo_writeerr": "hmi_sdo_writeerr",
        "hmi_sdo_readreq": "hmi_sdo_readreq",
        "hmi_sdo_done": "hmi_sdo_done",
        "hmi_sdo_err": "hmi_sdo_err",
        "hmi_sdo_data": "hmi_sdo_data",
    }
    mem: dict[str, Any] = {
        "hmi_sdo_writedone": True,
        "hmi_sdo_writeerr": False,
        "hmi_sdo_done": True,
        "hmi_sdo_err": False,
        "hmi_sdo_data": b"\x27\x00",  # 39 in little-endian WORD bytes
    }

    class _MockSdoEip:
        def write_variable(self, name: str, val: Any) -> None:
            assert name == name.lower(), f"Expected case-resolved tag, got {name}"
            mem[name] = val

        def read_variable(self, name: str) -> Any:
            assert name == name.lower(), f"Expected case-resolved tag, got {name}"
            return mem[name]

    w_live._eip = _MockSdoEip()
    write_results: list[dict[str, Any]] = []
    w_live.sdo_write_result.connect(write_results.append)
    w_live._sdo_write_queue.append(
        (1, {"key": "Pn100", "index": 0x3100, "subindex": 0, "value": 39, "verify": True})
    )
    w_live._step_sdo_write_queue(1.0)  # dispatches write
    w_live._step_sdo_write_queue(1.1)  # write done -> starts verify
    w_live._step_sdo_write_queue(1.2)  # verify done with bytes
    assert len(write_results) == 1
    assert write_results[0]["ok"] is True
    assert write_results[0]["readback_match"] is True

    # M2: _step_drive_scan catches unexpected exceptions without crashing
    scan_finished: list[list[Any]] = []
    w_live.drive_scan_finished.connect(scan_finished.append)
    w_live._drive_scan = {"nodes": [1], "total": "bad", "idx": 0, "results": [], "expected_serials": {}}
    w_live._step_drive_scan(time.monotonic())
    assert w_live._drive_scan is None
    assert len(scan_finished) == 1

    # M9: UI action logging + app_logging hardening
    caplog.set_level(logging.INFO, logger="softhmi")
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "ui_log_cfg.json",
        alarm_history_path=tmp_path / "ui_log_alarms.json",
    )
    try:
        ctrl.worker = w_sim
        ctrl.btn_servo_on.setChecked(True)
        ctrl._on_servo_clicked()
        ctrl._on_jog_fwd_pressed()
        ctrl._on_jog_fwd_released()
        ctrl._on_move_rel_clicked()
        ctrl._on_custom_tag_write("HMI_Custom_Test", True)
        ui_msgs = [r.message for r in caplog.records if r.name == "softhmi.ui"]
        assert any("Servo ON requested" in m for m in ui_msgs)
        assert any("Jog FWD pressed" in m for m in ui_msgs)
        assert any("MoveRelative commanded" in m for m in ui_msgs)
        assert any("[CUSTOM] Write HMI_Custom_Test = True" in m for m in ui_msgs)
    finally:
        ctrl.worker = None
        ctrl.shutdown()

    # app_logging: invalid SOFTHMI_LOG_LEVEL falls back to INFO, propagate=False, stale handlers closed
    monkeypatch.setenv("SOFTHMI_LOG_LEVEL", "raiseExceptions")
    assert app_logging._resolve_log_level(None) == logging.INFO
    dir1 = tmp_path / "log1"
    dir2 = tmp_path / "log2"
    try:
        app_logging.setup_logging(log_dir=dir1, level=logging.INFO)
        logger = logging.getLogger("softhmi")
        assert logger.propagate is False
        app_logging.setup_logging(log_dir=dir2, level=logging.INFO)
        rf_handlers = [h for h in logger.handlers if isinstance(h, logging.handlers.RotatingFileHandler)]
        assert len(rf_handlers) == 1
        assert Path(rf_handlers[0].baseFilename) == (dir2 / "softhmi.log").resolve()
    finally:
        logger = logging.getLogger("softhmi")
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
        logger.propagate = True
