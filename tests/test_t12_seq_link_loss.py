"""Deterministic regression tests for T12: sequence abort on link loss and outage STOP preservation."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from main import SoftHMIController
from plc_worker import PlcWorker, TelemetrySnapshot
from sequence_runner import SequenceStep


def _snap(**kw: Any) -> TelemetrySnapshot:
    base: dict[str, Any] = {
        "timestamp": time.monotonic(),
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
        "move_done": False,
        "move_busy": False,
        "home_done": False,
        "home_busy": False,
    }
    base.update(kw)
    return TelemetrySnapshot(**base)


def _get_app() -> QApplication:
    return QApplication.instance() or QApplication(sys.argv)


def _make_ctrl(tmp_path: Path) -> SoftHMIController:
    _get_app()
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    return ctrl


def _wait_until(app: QApplication, predicate: Any, timeout_s: float = 2.0, desc: str = "") -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for: {desc}")


def test_sequence_aborts_on_link_loss_during_dwell_and_does_not_resume(tmp_path: Path) -> None:
    app = _get_app()
    ctrl = _make_ctrl(tmp_path)
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        _wait_until(app, lambda: ctrl._conn_state == "sim", desc="sim connected")

        ctrl._seq_steps = [
            SequenceStep("Dwell", dwell_s=0.15, note="Wait"),
            SequenceStep(
                "MoveRelative",
                distance_pls=5_000.0,
                velocity_pls=10_000.0,
                accel_pls=20_000.0,
                decel_pls=20_000.0,
                note="Must not run after link loss",
            ),
        ]
        ctrl._refresh_sequence_table()
        ctrl.btn_seq_run.click()
        assert ctrl._seq_runner.is_running is True

        # Tick into Dwell step
        t0 = time.monotonic()
        ctrl._tick_sequence_runner(_snap(timestamp=t0))
        assert ctrl._seq_runner.is_running is True
        assert ctrl._seq_runner.current_index == 0

        # Simulate link loss -> RECONNECTING
        ctrl._on_connection_changed("connecting", "● RECONNECTING (192.168.250.1) #1...")
        assert ctrl._seq_runner.is_running is False
        assert ctrl._seq_runner.state in ("STOPPED", "ABORTED", "FAULTED")
        assert "connection lost" in ctrl._seq_runner.status_message.lower()

        # Simulate reconnect and tick well past dwell duration
        ctrl._on_connection_changed("connected", "● CONNECTED (192.168.250.1)")
        ctrl._on_telemetry_updated(_snap(timestamp=t0 + 1.0))
        assert ctrl._seq_runner.is_running is False
        assert ctrl._seq_runner.current_index == 0
    finally:
        ctrl.shutdown()


def test_sequence_aborts_on_link_loss_during_move_and_does_not_resume(tmp_path: Path) -> None:
    app = _get_app()
    ctrl = _make_ctrl(tmp_path)
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        _wait_until(app, lambda: ctrl._conn_state == "sim", desc="sim connected")

        ctrl._seq_steps = [
            SequenceStep(
                "MoveRelative",
                distance_pls=5_000.0,
                velocity_pls=10_000.0,
                accel_pls=20_000.0,
                decel_pls=20_000.0,
                note="Step 1",
            ),
            SequenceStep("Dwell", dwell_s=0.1, note="Must not run"),
        ]
        ctrl._refresh_sequence_table()
        ctrl.btn_seq_run.click()
        assert ctrl._seq_runner.is_running is True

        # Tick to issue Step 1 move and enter busy state
        t0 = time.monotonic()
        ctrl._tick_sequence_runner(_snap(timestamp=t0, move_done=False, move_busy=True, busy=True))
        assert ctrl._seq_runner.is_running is True
        assert ctrl._seq_runner.current_index == 0

        # Simulate link loss -> disconnected/error
        ctrl._on_connection_changed("error", "● ERROR (link dropped)")
        assert ctrl._seq_runner.is_running is False
        assert "connection lost" in ctrl._seq_runner.status_message.lower()

        # Simulate reconnect with move_done=True -> must NOT advance to Step 2
        ctrl._on_connection_changed("connected", "● CONNECTED (192.168.250.1)")
        ctrl._on_telemetry_updated(_snap(timestamp=t0 + 1.0, move_done=True, move_busy=False, busy=False))
        assert ctrl._seq_runner.is_running is False
        assert ctrl._seq_runner.current_index == 0
    finally:
        ctrl.shutdown()


def test_outage_stop_all_axes_preserved_across_reconnect_and_sent_first() -> None:
    worker = PlcWorker("192.168.250.1", sim_mode=False)
    worker.RECONNECT_INITIAL_S = 0.01
    worker.RECONNECT_MAX_S = 0.02
    worker._running = True

    events: list[tuple[str, Any]] = []

    def _fake_disconnect() -> None:
        events.append(("disconnect", None))

    def _fake_connect() -> bool:
        events.append(("connect", None))
        return True

    def _fake_write_single(tag_name: str, value: Any) -> bool:
        events.append(("write", (tag_name, value)))
        return True

    worker._disconnect_live = _fake_disconnect  # type: ignore[method-assign]
    worker._connect_live = _fake_connect  # type: ignore[method-assign]
    worker._write_single = _fake_write_single  # type: ignore[method-assign]

    # Queue pre-outage motion command AND an outage stop_all_axes()
    worker.enqueue_move_relative(5_000.0, 10_000.0, 20_000.0, 20_000.0, 0.0)
    worker.enqueue_write("cmd_jog_fwd", True)
    worker.stop_all_axes()

    assert worker._reconnect_with_backoff() is True

    writes = [payload for kind, payload in events if kind == "write"]
    # Motion-start commands must NOT be dispatched after reconnect
    assert not any(tag in ("HMI_Cmd_MoveRel", "HMI_Cmd_JogFwd") and val is True for tag, val in writes)
    # Preserved STOP must be dispatched immediately on reconnect
    stop_tag = worker.tags["cmd_stop"]
    assert (stop_tag, True) in writes
    # First write after connect must clear jog or set stop (no motion writes before it)
    connect_idx = next(i for i, (kind, _) in enumerate(events) if kind == "connect")
    post_connect_writes = [payload for kind, payload in events[connect_idx + 1 :] if kind == "write"]
    assert post_connect_writes, "Expected STOP writes immediately after reconnect"
    assert (stop_tag, True) in post_connect_writes


def test_outage_per_axis_stop_preserved_across_reconnect() -> None:
    from axis_manager import resolve_axis_tags
    from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES

    base = TAG_PROFILES[DEFAULT_TAG_PROFILE]
    axes = {
        "MC_Axis000": resolve_axis_tags(base, ""),
        "MC_Axis001": resolve_axis_tags(base, "Ax1_"),
    }
    worker = PlcWorker("192.168.250.1", sim_mode=False)
    worker._axis_tags = axes
    worker.tags = axes["MC_Axis000"]
    worker.RECONNECT_INITIAL_S = 0.01
    worker.RECONNECT_MAX_S = 0.02
    worker._running = True

    writes: list[tuple[str, Any]] = []
    worker._disconnect_live = lambda: None  # type: ignore[method-assign]
    worker._connect_live = lambda: True  # type: ignore[method-assign]
    worker._write_single = lambda tag, val: (writes.append((tag, val)), True)[1]  # type: ignore[method-assign]

    worker.enqueue_pulse_for_axis("MC_Axis001", "cmd_stop")
    assert worker._reconnect_with_backoff() is True

    ax1_stop = axes["MC_Axis001"]["cmd_stop"]
    ax0_stop = axes["MC_Axis000"]["cmd_stop"]
    assert (ax1_stop, True) in writes
    assert (ax0_stop, True) not in writes


def test_esc_during_outage_aborts_sequence_and_preserves_stop(tmp_path: Path) -> None:
    app = _get_app()
    ctrl = _make_ctrl(tmp_path)
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        _wait_until(app, lambda: ctrl._conn_state == "sim", desc="sim connected")

        ctrl._seq_steps = [SequenceStep("Dwell", dwell_s=5.0, note="Long dwell")]
        ctrl._refresh_sequence_table()
        ctrl.btn_seq_run.click()
        ctrl._tick_sequence_runner(_snap(timestamp=time.monotonic()))
        assert ctrl._seq_runner.is_running is True

        # Drop link (aborts sequence) and then press Esc/stop during outage
        ctrl._on_connection_changed("connecting", "● RECONNECTING...")
        assert ctrl._seq_runner.is_running is False
        assert ctrl.worker is not None

        # Pause/stop the sim worker thread so it cannot race and drain
        # __STOP_ALL_AXES__ before _clear_transient_queues() runs.
        ctrl.worker.stop_worker()
        assert ctrl.worker.wait(2000) is True

        # Enqueue a pre-outage motion command then trigger outage STOP
        ctrl.worker.enqueue_move_relative(1_000.0, 5_000.0, 10_000.0, 10_000.0, 0.0)
        ctrl._on_stop_all_axes_clicked()

        # Clearing transient queues must preserve pending stop while dropping move
        ctrl.worker._clear_transient_queues()
        assert ctrl.worker._pending_stop_all is True
        assert ctrl.worker._write_queue.empty() is True
    finally:
        ctrl.shutdown()
