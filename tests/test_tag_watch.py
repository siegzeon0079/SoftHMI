"""Tests for Live PLC Tag Watch & Symbol Browser (v1.1.0)."""

from __future__ import annotations

import sys
import time
import types
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from config_manager import ConfigManager  # noqa: E402
from main import SoftHMIController  # noqa: E402
from plc_worker import TAG_PROFILES, PlcWorker  # noqa: E402
from tag_watch_dialog import parse_tag_write_value  # noqa: E402
from user_roles import ROLE_ENGINEER, ROLE_INSTRUCTOR, ROLE_OPERATOR  # noqa: E402


def _wait_until(app: QApplication, pred, timeout_s: float = 3.0, desc: str = "cond") -> None:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        app.processEvents()
        if pred():
            return
        time.sleep(0.015)
    raise AssertionError(f"Timeout waiting for {desc}")


def test_parse_tag_write_value_types() -> None:
    assert parse_tag_write_value("true", False) is True
    assert parse_tag_write_value("0", True) is False
    assert parse_tag_write_value("FALSE") is False
    assert parse_tag_write_value("0x10", 5) == 16
    assert parse_tag_write_value("123.5", 0.0) == 123.5
    assert parse_tag_write_value("42") == 42
    assert parse_tag_write_value("hello") == "hello"

    with pytest.raises(ValueError):
        parse_tag_write_value("", False)
    with pytest.raises(ValueError):
        parse_tag_write_value("not_bool", True)


def test_worker_symbol_discovery_sim_and_mocked_live(monkeypatch) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker("192.168.250.1", sim_mode=True)
    discovered: list[list[dict]] = []
    worker.symbols_discovered.connect(discovered.append)
    worker.start()
    try:
        worker.request_symbol_list()
        _wait_until(app, lambda: len(discovered) >= 1, desc="sim symbols")
        names = {s["name"] for s in discovered[-1]}
        assert "HMI_Act_Pos" in names
        assert "HMI_Cmd_ServoOn" in names
    finally:
        worker.stop_worker()
        worker.wait(2000)

    class FakeVarEntry:
        def __init__(self, dtype: str) -> None:
            self.data_type_name = dtype

    class FakeEip:
        def __init__(self) -> None:
            self.variable_dictionary = {
                "HMI_Act_Pos": FakeVarEntry("LREAL"),
                "HMI_Cmd_ServoOn": FakeVarEntry("BOOL"),
            }

        def connect_explicit(self, ip: str, connection_timeout: float = 3.0) -> None:
            pass

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def user_variable_list(self) -> list[str]:
            return ["HMI_Act_Pos", "HMI_Cmd_ServoOn"]

        def read_variable(self, name: str):
            return False if "Cmd_" in name or "sts_" in name.lower() or "pwr_" in name else 0.0

        def write_variable(self, name: str, value: object) -> None:
            pass

        def close_explicit(self) -> None:
            pass

    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeEip
    fake_aphyt = types.ModuleType("aphyt")
    fake_aphyt.omron = fake_omron
    monkeypatch.setitem(sys.modules, "aphyt", fake_aphyt)
    monkeypatch.setitem(sys.modules, "aphyt.omron", fake_omron)

    live_worker = PlcWorker(
        "192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    live_syms: list[list[dict]] = []
    live_worker.symbols_discovered.connect(live_syms.append)
    live_worker.start()
    try:
        live_worker.request_symbol_list()
        _wait_until(app, lambda: len(live_syms) >= 1, desc="live symbols")
        by_name = {s["name"]: s["type"] for s in live_syms[-1]}
        assert by_name["HMI_Act_Pos"] == "LREAL"
        assert by_name["HMI_Cmd_ServoOn"] == "BOOL"
    finally:
        live_worker.stop_worker()
        live_worker.wait(2000)


def test_tag_watch_dialog_controller_persistence_and_role_gating(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    cfg_path = tmp_path / "cfg.json"
    ctrl = SoftHMIController(
        save_on_exit=True,
        config_path=cfg_path,
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        _wait_until(app, lambda: ctrl.lbl_conn_status.property("status") == "sim", desc="sim connect")

        ctrl.btn_tag_watch.click()
        dlg = ctrl._tag_watch_dialog
        assert dlg is not None
        _wait_until(app, lambda: dlg.tbl_symbols.rowCount() >= len(TAG_PROFILES["Test Ladder (Section0)"]), desc="symbol list")

        # Filter symbols and add HMI_Custom_Test + HMI_Heartbeat
        dlg.line_symbol_filter.setText("HMI_Heartbeat")
        assert dlg.tbl_symbols.rowCount() >= 1
        assert dlg.add_watch_tag("HMI_Heartbeat")
        assert dlg.add_watch_tag("HMI_Custom_Test")

        # Wait for live 100ms updates to populate watch table
        _wait_until(
            app,
            lambda: dlg.tbl_watch.item(0, dlg.WATCH_COL_VAL).text() not in ("", "—"),
            desc="live watch update",
        )

        # Operator & Instructor cannot write; Engineer can write
        ctrl.set_user_role(ROLE_OPERATOR, persist=False)
        assert not dlg.btn_write_value.isEnabled()
        assert not dlg.btn_toggle_bool.isEnabled()

        ctrl.set_user_role(ROLE_INSTRUCTOR, persist=False)
        assert not dlg.btn_write_value.isEnabled()

        ctrl.set_user_role(ROLE_ENGINEER, persist=False)
        assert dlg.btn_write_value.isEnabled()
        assert dlg.btn_toggle_bool.isEnabled()

        # Select HMI_Custom_Test (row 1) and write 77
        dlg.tbl_watch.selectRow(1)
        assert dlg.write_selected_tag("77", confirm=False)
        _wait_until(
            app,
            lambda: ctrl.worker._simulator.tags.get("HMI_Custom_Test") == 77,
            desc="simulator custom tag written",
        )

        # CSV export
        csv_out = dlg.export_watch_csv(tmp_path / "watch.csv")
        assert csv_out.is_file()
        assert "HMI_Heartbeat" in csv_out.read_text(encoding="utf-8")

        # Config persistence preserves watch_tags and 2-key operator_lock
        loaded = ConfigManager(cfg_path).load()
        assert "HMI_Heartbeat" in loaded["watch_tags"]
        assert "HMI_Custom_Test" in loaded["watch_tags"]
        assert set(loaded["operator_lock"].keys()) == {"enabled", "pin"}
    finally:
        ctrl.shutdown()
