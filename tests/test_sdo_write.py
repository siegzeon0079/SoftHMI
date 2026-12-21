"""Tests for CoE SDO write validation, simulator/worker SDO write, and DriveParamsDialog write UI."""

from __future__ import annotations

import os
import sys
import time
import types
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from g5_catalog import (
    G5_MAGIC_CONFIG_APPLY,
    G5_MAGIC_RESTORE_DEFAULTS,
    G5_MAGIC_SAVE_EEPROM,
    coe_byte_size,
    validate_sdo_write,
)
from main import SoftHMIController
from plc_worker import MotionSimulator, PlcWorker


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_validate_sdo_write_rules() -> None:
    # Read-only object rejected
    ok, msg = validate_sdo_write(0x6041, 0, 1)
    assert ok is False and "read-only" in msg.lower()

    # Bounds enforced
    ok, msg = validate_sdo_write(0x3003, 0, 99)
    assert ok is False and "maximum" in msg.lower()
    assert validate_sdo_write(0x3003, 0, 15, servo_on=True)[0] is True  # Attribute A allowed while Servo ON

    # Attribute B/C blocked while Servo ON
    ok, msg = validate_sdo_write(0x3000, 0, 1, servo_on=True)
    assert ok is False and "servo off" in msg.lower()
    assert validate_sdo_write(0x3000, 0, 1, servo_on=False)[0] is True

    # Attribute D requires Pre-Op (check via synthetic or 0x1010/0x1011/0x4100 magic values)
    assert validate_sdo_write(0x1010, 1, 1234)[0] is False
    assert validate_sdo_write(0x1010, 1, G5_MAGIC_SAVE_EEPROM, uv_error=True)[0] is False
    assert validate_sdo_write(0x1010, 1, G5_MAGIC_SAVE_EEPROM, uv_error=False)[0] is True

    assert validate_sdo_write(0x1011, 1, G5_MAGIC_RESTORE_DEFAULTS, servo_on=True)[0] is False
    assert validate_sdo_write(0x1011, 1, G5_MAGIC_RESTORE_DEFAULTS, uv_error=True)[0] is False
    assert validate_sdo_write(0x1011, 1, G5_MAGIC_RESTORE_DEFAULTS)[0] is True

    assert coe_byte_size(0x3100, 0) == 2
    assert coe_byte_size(0x1010, 1) == 4
    assert coe_byte_size(0x6060, 0) == 1


def test_motion_simulator_write_sdo_and_magic_commands() -> None:
    sim = MotionSimulator()
    # Normal write
    ok, val, _ = sim.write_sdo(0x3100, 0, 75)
    assert ok is True and val == 75
    assert sim.read_sdo(0x3100, 0) == (True, 75, "")

    # Save to EEPROM
    ok_save, _, note_save = sim.write_sdo(0x1010, 1, G5_MAGIC_SAVE_EEPROM)
    assert ok_save is True and "EEPROM" in note_save

    # Config (4100) forces Servo OFF and triggers fault 27.7 (0x2707)
    sim.tags[sim.t["sts_servo_on"]] = True
    ok_cfg, _, _ = sim.write_sdo(0x4100, 0, G5_MAGIC_CONFIG_APPLY)
    assert ok_cfg is True
    assert sim.tags[sim.t["sts_servo_on"]] is False
    assert sim.tags[sim.t["sts_drive_fault"]] is True
    assert sim.tags[sim.t["sts_error_id"]] == 0x2707

    # Restore factory defaults resets Pn100 back to 39
    ok_rst, _, _ = sim.write_sdo(0x1011, 1, G5_MAGIC_RESTORE_DEFAULTS)
    assert ok_rst is True
    assert sim.read_sdo(0x3100, 0) == (True, 39, "")


def test_plc_worker_sim_sdo_write_and_interlock() -> None:
    app = _get_app()
    worker = PlcWorker("192.168.250.1", sim_mode=True)
    results: list[dict] = []
    worker.sdo_write_result.connect(results.append)

    worker.start()
    try:
        # Write Pn100 = 55 with readback verification
        worker.enqueue_sdo_writes(1, [{"key": "Pn100", "index": 0x3100, "subindex": 0, "value": 55, "verify": True}])
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and len(results) < 1:
            app.processEvents()
            time.sleep(0.03)
        assert len(results) == 1
        assert results[0]["ok"] is True
        assert results[0]["readback"] == 55
        assert results[0]["readback_match"] is True

        # Turn Servo ON and verify Attribute C (Pn000 = 0x3000) is blocked
        assert worker._simulator is not None
        worker.enqueue_write("cmd_start_pg", True)
        worker.enqueue_write("cmd_servo_on", True)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not bool(
            worker._simulator.active_sim.tags.get(worker._simulator.active_sim.t["sts_servo_on"], False)
        ):
            app.processEvents()
            time.sleep(0.03)
        worker.enqueue_sdo_writes(1, [{"key": "Pn000", "index": 0x3000, "subindex": 0, "value": 0, "verify": True}])
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and len(results) < 2:
            app.processEvents()
            time.sleep(0.03)
        assert len(results) == 2
        assert results[1]["ok"] is False
        assert "Servo OFF" in results[1]["error"]
    finally:
        worker.stop_worker()
        worker.wait(2000)


def test_plc_worker_mocked_live_sdo_write_and_verify(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _get_app()
    plc_mem: dict[str, object] = {
        "HMI_Act_Pos": 0.0,
        "HMI_Act_Vel": 0.0,
        "HMI_Act_Torque": 0.0,
        "pwr_Status": False,
        "pwr_homed": False,
        "HMI_Sts_Busy": False,
        "HMI_Sts_AxisError": False,
        "HMI_Sts_DriveFault": False,
        "HMI_Sts_ErrorID": 0,
        "HMI_SDO_NodeAdr": 1,
        "HMI_SDO_Index": 0,
        "HMI_SDO_SubIndex": 0,
        "HMI_SDO_ReadReq": False,
        "HMI_SDO_Done": False,
        "HMI_SDO_Err": False,
        "HMI_SDO_Data": 0,
        "HMI_SDO_WriteData": 0,
        "HMI_SDO_WriteSize": 2,
        "HMI_SDO_WriteReq": False,
        "HMI_SDO_WriteDone": False,
        "HMI_SDO_WriteErr": False,
    }
    drive_mem: dict[tuple[int, int], int] = {(0x3100, 0): 39}

    class _FakeEip:
        def connect_explicit(self, _ip: str) -> None:
            return None

        def register_session(self) -> None:
            return None

        def update_variable_dictionary(self) -> None:
            return None

        def close_explicit(self) -> None:
            return None

        def read_variable(self, name: str):
            return plc_mem[name]

        def write_variable(self, name: str, value) -> None:
            plc_mem[name] = value
            if name == "HMI_SDO_WriteReq" and value is True:
                idx = int(plc_mem["HMI_SDO_Index"])
                sub = int(plc_mem["HMI_SDO_SubIndex"])
                drive_mem[(idx, sub)] = int(plc_mem["HMI_SDO_WriteData"])
                plc_mem["HMI_SDO_WriteDone"] = True
                plc_mem["HMI_SDO_WriteErr"] = False
            elif name == "HMI_SDO_WriteReq" and value is False:
                plc_mem["HMI_SDO_WriteDone"] = False
            elif name == "HMI_SDO_ReadReq" and value is True:
                idx = int(plc_mem["HMI_SDO_Index"])
                sub = int(plc_mem["HMI_SDO_SubIndex"])
                plc_mem["HMI_SDO_Data"] = drive_mem.get((idx, sub), 0)
                plc_mem["HMI_SDO_Done"] = True
                plc_mem["HMI_SDO_Err"] = False
            elif name == "HMI_SDO_ReadReq" and value is False:
                plc_mem["HMI_SDO_Done"] = False

    fake_eip = _FakeEip()
    fake_mod = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = _FakeEip
    fake_mod.omron = fake_omron
    monkeypatch.setitem(sys.modules, "aphyt", fake_mod)
    monkeypatch.setitem(sys.modules, "aphyt.omron", fake_omron)
    monkeypatch.setattr("plc_worker.PlcWorker._connect_live", lambda self: setattr(self, "_eip", fake_eip) or True)

    worker = PlcWorker("192.168.250.1", sim_mode=False, connection_backend="aphyt")
    results: list[dict] = []
    worker.sdo_write_result.connect(results.append)
    worker.start()
    try:
        worker.enqueue_sdo_writes(1, [{"key": "Pn100", "index": 0x3100, "subindex": 0, "value": 88, "verify": True}])
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and not results:
            app.processEvents()
            time.sleep(0.03)
        assert len(results) == 1
        assert results[0]["ok"] is True
        assert results[0]["readback"] == 88
        assert results[0]["readback_match"] is True
        assert plc_mem["HMI_SDO_WriteSize"] == 2
    finally:
        worker.stop_worker()
        worker.wait(2000)


def test_drive_params_dialog_role_gated_sdo_write(tmp_path: Path) -> None:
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

        ctrl.btn_drive_params.click()
        app.processEvents()
        dlg = ctrl._drive_params_dialog
        assert dlg is not None

        # Operator & Instructor cannot write
        for role in ("operator", "instructor"):
            ctrl.set_user_role(role, persist=False)
            app.processEvents()
            assert dlg.btn_write_selected.isEnabled() is False
            assert dlg.btn_save_eeprom.isEnabled() is False
            assert dlg.btn_restore_defaults.isEnabled() is False

        # Engineer can write
        ctrl.set_user_role("engineer", persist=False)
        app.processEvents()
        assert dlg.btn_write_selected.isEnabled() is True
        assert dlg.btn_apply_config.isEnabled() is True
        assert dlg.btn_save_eeprom.isEnabled() is True
        assert dlg.btn_restore_defaults.isEnabled() is True

        r_100 = dlg._row_by_key["Pn100"]
        dlg.tbl_params.item(r_100, dlg.COL_WRITE).setText("55")
        dlg.tbl_params.selectRow(r_100)
        dlg.btn_write_selected.click()

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and dlg.tbl_params.item(r_100, dlg.COL_STATUS).text() != "WRITTEN":
            app.processEvents()
            time.sleep(0.03)

        assert dlg.tbl_params.item(r_100, dlg.COL_STATUS).text() == "WRITTEN"
        assert dlg.tbl_params.item(r_100, dlg.COL_LIVE).text() == "55"
        dlg.close()
    finally:
        ctrl.shutdown()


def test_sdo_mailbox_reset_failure_logged(caplog) -> None:
    import logging
    from unittest.mock import MagicMock

    from sdo_mailbox import SDO_MAILBOX_TAGS, SdoMailboxMixin

    class _DummyMailbox(SdoMailboxMixin):
        def __init__(self) -> None:
            self._transport = MagicMock()
            self._transport.write_tag.side_effect = RuntimeError("CIP write failed")

        @staticmethod
        def _resolve_live_tag(tag_name: str) -> str:
            return tag_name

    dummy = _DummyMailbox()
    with caplog.at_level(logging.WARNING, logger="sdo_mailbox"):
        dummy._reset_sdo_req("read_req")

    assert any(
        rec.levelno == logging.WARNING
        and SDO_MAILBOX_TAGS["read_req"] in rec.message
        and "CIP write failed" in rec.message
        for rec in caplog.records
    )
