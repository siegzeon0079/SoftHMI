"""Tests for rotating file logging, crash hooks, UI alarm mirroring, and PLC state logging."""

from __future__ import annotations

import logging
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest

import app_logging

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _clear_softhmi_file_handlers() -> None:
    logger = logging.getLogger("softhmi")
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    logger.propagate = True


def test_setup_logging_env_banner_and_recent_lines(tmp_path: Path, monkeypatch: Any) -> None:
    """setup_logging honors SOFTHMI_LOG_LEVEL, stays idempotent, and logs startup banner."""
    _clear_softhmi_file_handlers()
    orig_level = logging.getLogger("softhmi").level
    monkeypatch.setenv("SOFTHMI_LOG_LEVEL", "DEBUG")
    try:
        log_path = app_logging.setup_logging(log_dir=tmp_path)
        assert log_path == tmp_path / "softhmi.log"
        assert app_logging.get_log_file_path() == log_path
        assert logging.getLogger("softhmi").level == logging.DEBUG

        count_before = len(logging.getLogger("softhmi").handlers)
        log_path_2 = app_logging.setup_logging(log_dir=tmp_path)
        assert log_path_2 == log_path
        assert len(logging.getLogger("softhmi").handlers) == count_before

        app_logging.log_session_banner(log_path, frozen=False)
        for h in logging.getLogger("softhmi").handlers:
            h.flush()
        lines = app_logging.read_recent_log_lines(50, log_path=log_path)
        assert any("SoftHMI session start" in line and "mode=source" in line for line in lines)
    finally:
        _clear_softhmi_file_handlers()
        logging.getLogger("softhmi").setLevel(orig_level)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_install_exception_hooks_logs_thread_crash(tmp_path: Path) -> None:
    """Uncaught worker thread exceptions are recorded to softhmi.crash."""
    _clear_softhmi_file_handlers()
    prev_sys_hook = sys.excepthook
    prev_thr_hook = getattr(threading, "excepthook", None)
    orig_hooks_flag = app_logging._HOOKS_INSTALLED
    try:
        log_path = app_logging.setup_logging(log_dir=tmp_path, level=logging.INFO)
        assert log_path is not None
        app_logging._HOOKS_INSTALLED = False
        app_logging.install_exception_hooks()

        def _boom() -> None:
            raise RuntimeError("boom in thread")

        t = threading.Thread(target=_boom, name="TestCrashThread")
        t.start()
        t.join(timeout=2.0)

        for h in logging.getLogger("softhmi").handlers:
            h.flush()
        lines = app_logging.read_recent_log_lines(100, log_path=log_path)
        joined = "\n".join(lines)
        assert "Uncaught exception in thread TestCrashThread" in joined
        assert "RuntimeError: boom in thread" in joined
    finally:
        sys.excepthook = prev_sys_hook
        if hasattr(threading, "excepthook") and prev_thr_hook is not None:
            threading.excepthook = prev_thr_hook
        app_logging._HOOKS_INSTALLED = orig_hooks_flag
        _clear_softhmi_file_handlers()


def test_ui_alarm_mirrored_and_plc_worker_live_logging(tmp_path: Path, caplog: Any) -> None:
    """UI alarms mirror to softhmi.ui and live PlcWorker logs connect, state edges, writes, and stats."""
    from PySide6.QtWidgets import QApplication

    from main import SoftHMIController
    from plc_worker import PlcWorker, TelemetrySnapshot

    app = QApplication.instance() or QApplication(sys.argv)
    caplog.set_level(logging.INFO, logger="softhmi")

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl._append_alarm("WARN", "TEST", "sample warning")
        assert any("softhmi.ui" in rec.name and "[TEST] sample warning" in rec.message for rec in caplog.records)
    finally:
        ctrl.shutdown()

    mem: dict[str, Any] = {
        "HMI_Act_Pos": 0.0, "HMI_Act_Vel": 0.0, "HMI_Act_Torque": 0.0,
        "pwr_Status": False, "pwr_homed": False, "HMI_Sts_Busy": False,
        "HMI_Sts_AxisError": False, "HMI_Sts_DriveFault": False, "HMI_Sts_ErrorID": b"\x00\x00",
        "HMI_Heartbeat": 0, "HMI_Cmd_JogFwd": False, "HMI_Cmd_JogRev": False,
        "HMI_Cmd_MoveRel": False, "HMI_Cmd_MoveAbs": False, "HMI_Cmd_Home": False,
        "MC_en": True, "startpg": False,
    }

    class FakeLoggingNSeries:
        def connect_explicit(self, host: str, connection_timeout: float | None = None) -> None:
            pass

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def user_variable_list(self) -> list[str]:
            return list(mem.keys())

        def read_variable(self, name: str) -> Any:
            return mem[name]

        def write_variable(self, name: str, value: Any) -> None:
            mem[name] = value

        def close_explicit(self) -> None:
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeLoggingNSeries
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron

    snaps: list[TelemetrySnapshot] = []
    worker = PlcWorker(
        ip_address="192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.telemetry_updated.connect(snaps.append)
    try:
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not snaps:
            app.processEvents()
            time.sleep(0.02)
        assert snaps
        worker.enqueue_write("cmd_start_pg", True)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not any(s.startpg for s in snaps):
            app.processEvents()
            time.sleep(0.02)
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)

    msgs = [rec.message for rec in caplog.records if rec.name.startswith("softhmi.")]
    assert any("CIP session ready for 192.168.250.1" in m for m in msgs)
    assert any("Initial live PLC state:" in m for m in msgs)
    assert any("WRITE startpg (plc=startpg) = True" in m and "[confirmed]" in m for m in msgs)
    assert any("PLC state change:" in m and "startpg: False -> True" in m for m in msgs)
    assert any("Disconnected from 192.168.250.1 (polls=" in m for m in msgs)
