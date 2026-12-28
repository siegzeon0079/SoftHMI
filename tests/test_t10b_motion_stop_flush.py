"""Deterministic T10b tests for sequence fault-to-stop, multi-axis abort, and queue flush."""

from __future__ import annotations

import os
import time
from typing import Any
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from axis_manager import default_axis_config
from plc_worker import PlcWorker, TelemetrySnapshot
from sequence_runner import STEP_TIMEOUT_S, SequenceRunner, SequenceStep
from ui_axis import AxisControlMixin
from ui_motion import MotionControlMixin
from ui_sequence import SequenceTabMixin


class _DummySeqHost(SequenceTabMixin, MotionControlMixin, AxisControlMixin):
    """Minimal headless host combining the sequence/motion/axis mixins under test."""

    def __init__(self, worker: Any, axes: list[dict[str, Any]] | None = None) -> None:
        self.worker = worker
        self._seq_runner = SequenceRunner()
        self._seq_steps: list[SequenceStep] = []
        self._axes = axes or [
            default_axis_config(0).to_dict(),
            default_axis_config(1).to_dict(),
        ]
        self._active_axis_id = str(self._axes[0]["axis_id"])
        self._config: dict[str, Any] = {"axes": self._axes, "active_axis_id": self._active_axis_id}
        self.alarms: list[tuple[str, str, str]] = []
        self.lbl_seq_status = MagicMock()
        self._scaler = MagicMock()
        self._scaler.clamp_vel_pls_s.side_effect = lambda v: v
        self._time_buf: list[float] = []
        self._vel_buf: list[float] = []
        self._torque_buf: list[float] = []
        self._follow_err_buf: list[float] = []
        self._peak_vel_pls = 0.0
        self._peak_torque = 0.0
        self._peak_follow_err_pls = 0.0
        self._last_fault_active = False
        self._last_snapshot = None
        self._drive_params_dialog = None
        self._multi_axis_dialog = None

    def _get_axes_list(self) -> list[dict[str, Any]]:
        return self._axes

    def _append_alarm(self, level: str, source: str, message: str) -> None:
        self.alarms.append((level, source, message))

    def _refresh_sequence_table(self) -> None:
        pass

    def _save_active_axis_from_ui(self) -> None:
        pass

    def _load_active_axis_into_ui(self) -> None:
        pass

    def _refresh_peak_stats_label(self) -> None:
        pass

    def _refresh_hw_topology_offline(self) -> None:
        pass

    def _save_ui_to_config(self) -> None:
        pass

    def _on_escape_stop(self) -> None:
        if self.worker is not None:
            self._on_stop_clicked()


def _base_snap(**overrides: Any) -> TelemetrySnapshot:
    defaults: dict[str, Any] = {
        "timestamp": 0.0,
        "actual_pos": 0.0,
        "actual_vel": 0.0,
        "actual_torque": 0.0,
        "servo_on": True,
        "homed": False,
        "busy": False,
        "axis_error": False,
        "drive_fault": False,
        "error_id": 0,
        "fault_message": "",
        "poll_ms": 1.0,
        "move_done": False,
        "home_done": False,
        "estop_active": False,
        "wd_trip": False,
        "travel_blocked": False,
        "axis_id": "MC_Axis000",
        "all_axes_status": {
            "MC_Axis000": {"servo_on": True, "fault": False, "error_id": 0, "busy": False, "homed": False, "pos": 0.0},
            "MC_Axis001": {"servo_on": True, "fault": False, "error_id": 0, "busy": False, "homed": False, "pos": 0.0},
        },
        "custom_values": {},
    }
    defaults.update(overrides)
    return TelemetrySnapshot(**defaults)


def _make_worker(sim_mode: bool = False) -> PlcWorker:
    axes = [default_axis_config(0).to_dict(), default_axis_config(1).to_dict()]
    return PlcWorker(
        ip_address="192.168.250.1",
        tag_profile="Test Ladder (Section0)",
        sim_mode=sim_mode,
        axes=axes,
        active_axis_id="MC_Axis000",
    )


# --------------------------------------------------------------------------- 1. Sequence fault-to-stop


@pytest.mark.parametrize(
    "case",
    [
        "estop",
        "wd_trip",
        "travel_blocked",
        "seq_watchdog",
        "wait_tag_timeout",
        "jump_if_limit",
        "step_timeout",
        "single_axis_servo_off",
        "single_axis_error",
        "multi_axis_fault",
        "multi_axis_missing",
    ],
)
def test_tick_sequence_runner_fault_dispatches_stop_all_axes(case: str) -> None:
    worker = MagicMock()
    host = _DummySeqHost(worker)
    snap = _base_snap()

    if case == "estop":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        snap = _base_snap(estop_active=True)
    elif case == "wd_trip":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        snap = _base_snap(wd_trip=True)
    elif case == "travel_blocked":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        snap = _base_snap(travel_blocked=True)
    elif case == "seq_watchdog":
        host._seq_runner = SequenceRunner(max_sequence_duration_s=1.0)
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        host._seq_runner._sequence_started_at = time.monotonic() - 10.0
    elif case == "wait_tag_timeout":
        host._seq_runner.start(
            [SequenceStep("WaitTag", io_tag="Sensor1", condition_op="==", condition_value="TRUE", timeout_s=0.5)],
            now=0.0,
        )
        host._seq_runner._step_started_at = time.monotonic() - 10.0
    elif case == "jump_if_limit":
        host._seq_runner = SequenceRunner(max_consecutive_jumps=2)
        host._seq_runner.start(
            [
                SequenceStep(
                    "JumpIf",
                    io_tag="servo_on",
                    condition_op="==",
                    condition_value="TRUE",
                    jump_target=1,
                )
            ],
            now=0.0,
        )
        host._seq_runner._consecutive_jumps = 2
    elif case == "step_timeout":
        host._seq_runner.start(
            [SequenceStep("MoveRelative", distance_pls=1000.0, velocity_pls=500.0)],
            now=0.0,
        )
        host._seq_runner._dispatched = True
        host._seq_runner._step_started_at = time.monotonic() - (STEP_TIMEOUT_S + 10.0)
    elif case == "single_axis_servo_off":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        snap = _base_snap(all_axes_status=None, servo_on=False)
    elif case == "single_axis_error":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0)], now=0.0)
        snap = _base_snap(all_axes_status=None, axis_error=True, error_id=0x1234)
    elif case == "multi_axis_fault":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis001")], now=0.0)
        st = dict(_base_snap().all_axes_status)
        st["MC_Axis001"] = {
            "servo_on": True,
            "fault": True,
            "error_id": 0x0042,
            "busy": False,
            "homed": False,
            "pos": 0.0,
        }
        snap = _base_snap(all_axes_status=st)
    elif case == "multi_axis_missing":
        host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis999")], now=0.0)

    host._tick_sequence_runner(snap)

    assert host._seq_runner.state == "FAULTED"
    worker.stop_all_axes.assert_called_once()
    assert host.alarms and host.alarms[-1][0] == "FAULT"

    # Subsequent tick while already FAULTED must not re-dispatch stop_all_axes()
    host._tick_sequence_runner(snap)
    worker.stop_all_axes.assert_called_once()


# --------------------------------------------------------------------------- 2. Multi-axis abort paths


def test_manual_seq_stop_dispatches_stop_all_axes() -> None:
    worker = MagicMock()
    host = _DummySeqHost(worker)
    host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis001")], now=0.0)

    host._on_seq_stop_clicked()

    assert host._seq_runner.state == "STOPPED"
    worker.stop_all_axes.assert_called_once()
    worker.enqueue_pulse.assert_not_called()


def test_escape_during_active_sequence_dispatches_stop_all_axes() -> None:
    worker = MagicMock()
    host = _DummySeqHost(worker)
    host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis001")], now=0.0)

    host._on_escape_stop()

    assert host._seq_runner.state == "STOPPED"
    worker.stop_all_axes.assert_called_once()
    worker.enqueue_pulse.assert_not_called()


def test_escape_when_idle_issues_single_axis_stop() -> None:
    worker = MagicMock()
    host = _DummySeqHost(worker)

    host._on_escape_stop()

    worker.stop_all_axes.assert_not_called()
    worker.enqueue_pulse.assert_called_once_with("cmd_stop")


def test_select_axis_during_active_sequence_dispatches_stop_all_axes() -> None:
    worker = MagicMock()
    host = _DummySeqHost(worker)
    host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis001")], now=0.0)

    switched = host.select_axis("MC_Axis001", persist=False)

    assert switched is True
    assert host._seq_runner.state == "STOPPED"
    worker.stop_all_axes.assert_called_once()
    worker.select_axis.assert_called_once_with("MC_Axis001")


def test_disconnect_during_active_sequence_dispatches_stop_all_axes() -> None:
    # Exercise the exact _disconnect abort contract via SoftHMIController._disconnect
    import main as main_mod

    worker = MagicMock()
    worker.wait.return_value = True
    host = _DummySeqHost(worker)
    host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis001")], now=0.0)
    host._active_role = "engineer"
    host._pending_toggle_writes = {}
    for attr in (
        "_stop_csv_recording",
        "_stop_3d_telemetry_server",
        "_set_motion_controls_enabled",
        "_sync_sim_mode_ui",
        "_set_status_pill",
        "_reset_lamps",
        "_reset_drive_diag_indicators",
        "_sync_tag_watch_permissions",
        "_sync_drive_scanner_permissions",
        "_sync_drive_params_permissions",
        "_sync_drive_diag_permissions",
        "_sync_tuning_permissions",
        "_sync_maintenance_permissions",
        "_sync_commissioning_permissions",
    ):
        setattr(host, attr, MagicMock())
    for attr in ("chk_3d_telemetry", "chk_sim_mode", "statusbar", "btn_connect", "cbo_conn_mode", "cbo_tag_profile"):
        setattr(host, attr, MagicMock())
    host.chk_sim_mode.isChecked.return_value = False

    main_mod.SoftHMIController._disconnect(host)  # type: ignore[arg-type]

    assert host._seq_runner.state == "STOPPED"
    worker.stop_all_axes.assert_called_once()
    worker.stop_worker.assert_called_once()


# --------------------------------------------------------------------------- 3. Complete queue flush


def test_active_axis_stop_flushes_generic_write_and_pulse_motion_starts_only_for_active_axis() -> None:
    worker = _make_worker()
    writes: list[tuple[str, Any]] = []
    worker._write_single = lambda tag, val: writes.append((tag, val)) or True  # type: ignore[method-assign]

    ax0 = worker._axis_tags["MC_Axis000"]
    ax1 = worker._axis_tags["MC_Axis001"]

    # Active axis motion-start assertions (logical keys + resolved tags)
    worker.enqueue_write("cmd_jog_fwd", True)
    worker.enqueue_write(ax0["cmd_jog_rev"], True)
    worker.enqueue_write("cmd_move_rel", True)
    worker.enqueue_pulse("cmd_move_abs")
    worker.enqueue_pulse(ax0["cmd_home"])
    worker.enqueue_write_for_axis("MC_Axis000", "cmd_jog_fwd", True)
    worker.enqueue_pulse_for_axis("MC_Axis000", ax0["cmd_home"])
    # Non-assertion release on active axis must be preserved
    worker.enqueue_write("cmd_jog_fwd", False)
    # Unrelated axis valid motion commands must be preserved
    worker.enqueue_write_for_axis("MC_Axis001", "cmd_jog_fwd", True)
    worker.enqueue_pulse_for_axis("MC_Axis001", ax1["cmd_home"])

    worker.enqueue_pulse("cmd_stop")
    worker._drain_write_queue()

    assert (ax0["cmd_stop"], True) in writes
    assert (ax0["cmd_jog_fwd"], False) in writes
    # All active-axis motion-start assertions must have been dropped
    assert (ax0["cmd_jog_fwd"], True) not in writes
    assert (ax0["cmd_jog_rev"], True) not in writes
    assert (ax0["cmd_move_rel"], True) not in writes
    assert (ax0["cmd_move_abs"], True) not in writes
    assert (ax0["cmd_home"], True) not in writes
    # Inactive axis commands must remain intact
    assert (ax1["cmd_jog_fwd"], True) in writes
    assert (ax1["cmd_home"], True) in writes


def test_per_axis_stop_flushes_only_target_axis_and_clears_jogs() -> None:
    worker = _make_worker()
    writes: list[tuple[str, Any]] = []
    worker._write_single = lambda tag, val: writes.append((tag, val)) or True  # type: ignore[method-assign]

    ax0 = worker._axis_tags["MC_Axis000"]
    ax1 = worker._axis_tags["MC_Axis001"]

    worker.enqueue_write("cmd_jog_fwd", True)
    worker.enqueue_pulse("cmd_home")
    worker.enqueue_write_for_axis("MC_Axis001", "cmd_jog_fwd", True)
    worker.enqueue_write_for_axis("MC_Axis001", ax1["cmd_move_rel"], True)
    worker.enqueue_pulse_for_axis("MC_Axis001", "cmd_move_abs")
    worker.enqueue_pulse_for_axis("MC_Axis001", ax1["cmd_home"])

    worker.enqueue_pulse_for_axis("MC_Axis001", "cmd_stop")
    worker._drain_write_queue()

    # Target axis jogs cleared before stop pulse
    assert writes[0] == (ax1["cmd_jog_fwd"], False)
    assert writes[1] == (ax1["cmd_jog_rev"], False)
    assert writes[2] == (ax1["cmd_stop"], True)
    # Target axis motion starts dropped
    assert (ax1["cmd_jog_fwd"], True) not in writes
    assert (ax1["cmd_move_rel"], True) not in writes
    assert (ax1["cmd_move_abs"], True) not in writes
    assert (ax1["cmd_home"], True) not in writes
    # Active axis commands preserved
    assert (ax0["cmd_jog_fwd"], True) in writes
    assert (ax0["cmd_home"], True) in writes


def test_stop_all_axes_flushes_all_generic_and_axis_motion_starts() -> None:
    worker = _make_worker()
    writes: list[tuple[str, Any]] = []
    worker._write_single = lambda tag, val: writes.append((tag, val)) or True  # type: ignore[method-assign]

    ax0 = worker._axis_tags["MC_Axis000"]
    ax1 = worker._axis_tags["MC_Axis001"]

    worker.enqueue_write("cmd_jog_fwd", True)
    worker.enqueue_pulse("cmd_move_rel")
    worker.enqueue_write_for_axis("MC_Axis001", ax1["cmd_jog_rev"], True)
    worker.enqueue_pulse_for_axis("MC_Axis001", "cmd_home")
    worker.enqueue_write("param_target_pos", 42.0)

    worker.stop_all_axes()
    worker._drain_write_queue()

    assert (ax0["cmd_jog_fwd"], True) not in writes
    assert (ax0["cmd_move_rel"], True) not in writes
    assert (ax1["cmd_jog_rev"], True) not in writes
    assert (ax1["cmd_home"], True) not in writes
    assert (ax0["cmd_stop"], True) in writes
    assert (ax1["cmd_stop"], True) in writes
    assert (ax0["param_target_pos"], 42.0) in writes


def test_per_axis_stop_clears_jogs_in_sim_mode() -> None:
    worker = _make_worker(sim_mode=True)
    ax1 = worker._axis_tags["MC_Axis001"]
    sim1 = worker._simulator._sims["MC_Axis001"]
    sim1.write(ax1["cmd_jog_fwd"], True)
    sim1.write(ax1["cmd_jog_rev"], True)

    worker.enqueue_pulse_for_axis("MC_Axis001", "cmd_stop")
    worker._drain_write_queue()

    tags = sim1.read_all()
    assert tags[ax1["cmd_jog_fwd"]] is False
    assert tags[ax1["cmd_jog_rev"]] is False
    assert tags[ax1["cmd_stop"]] is True


# --------------------------------------------------------------------------- 4. Inactive-axis jog release flush


@pytest.mark.parametrize("use_raw_tag", [False, True])
def test_inactive_axis_jog_press_then_release_drops_stale_true(use_raw_tag: bool) -> None:
    worker = _make_worker()
    writes: list[tuple[str, Any]] = []
    worker._write_single = lambda tag, val: writes.append((tag, val)) or True  # type: ignore[method-assign]

    ax0 = worker._axis_tags["MC_Axis000"]
    ax1 = worker._axis_tags["MC_Axis001"]
    key_or_tag = ax1["cmd_jog_fwd"] if use_raw_tag else "cmd_jog_fwd"

    # Active axis jog stays untouched when inactive axis jog is released
    worker.enqueue_write("cmd_jog_fwd", True)
    worker.enqueue_write_for_axis("MC_Axis001", key_or_tag, True)
    worker.enqueue_write_for_axis("MC_Axis001", key_or_tag, False)
    worker._drain_write_queue()

    assert (ax1["cmd_jog_fwd"], True) not in writes
    assert (ax1["cmd_jog_fwd"], False) in writes
    assert writes[0] == (ax1["cmd_jog_fwd"], False)
    assert (ax0["cmd_jog_fwd"], True) in writes


# --------------------------------------------------------------------------- 5. T10b.1 shutdown stop drain


def _make_disconnect_host(worker: Any) -> _DummySeqHost:
    host = _DummySeqHost(worker)
    host._active_role = "engineer"
    host._pending_toggle_writes = {}
    for attr in (
        "_stop_csv_recording",
        "_stop_3d_telemetry_server",
        "_set_motion_controls_enabled",
        "_sync_sim_mode_ui",
        "_set_status_pill",
        "_reset_lamps",
        "_reset_drive_diag_indicators",
        "_sync_tag_watch_permissions",
        "_sync_drive_scanner_permissions",
        "_sync_drive_params_permissions",
        "_sync_drive_diag_permissions",
        "_sync_tuning_permissions",
        "_sync_maintenance_permissions",
        "_sync_commissioning_permissions",
    ):
        setattr(host, attr, MagicMock())
    for attr in ("chk_3d_telemetry", "chk_sim_mode", "statusbar", "btn_connect", "cbo_conn_mode", "cbo_tag_profile"):
        setattr(host, attr, MagicMock())
    host.chk_sim_mode.isChecked.return_value = False
    return host


def test_shutdown_drains_stop_all_axes_before_clearing_outputs_sim(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _make_worker(sim_mode=True)
    ax0 = worker._axis_tags["MC_Axis000"]
    ax1 = worker._axis_tags["MC_Axis001"]
    events: list[tuple[str, Any]] = []

    orig_handle_stop = worker._handle_stop_all_axes
    orig_safe_clear = worker._safe_shutdown_outputs

    def record_stop() -> None:
        orig_handle_stop()
        events.append(("stop_all", {
            "ax0_stop": worker._simulator._sims["MC_Axis000"].read_all()[ax0["cmd_stop"]],
            "ax1_stop": worker._simulator._sims["MC_Axis001"].read_all()[ax1["cmd_stop"]],
        }))

    def record_clear() -> None:
        events.append(("safe_shutdown", None))
        orig_safe_clear()

    monkeypatch.setattr(worker, "_handle_stop_all_axes", record_stop)
    monkeypatch.setattr(worker, "_safe_shutdown_outputs", record_clear)
    monkeypatch.setattr("plc_worker.time.sleep", lambda s: events.append(("sleep", s)))

    worker.enqueue_write("cmd_jog_fwd", True)
    worker.stop_all_axes()
    worker.stop_worker()
    worker.run()

    assert events[0] == ("stop_all", {"ax0_stop": True, "ax1_stop": True})
    assert events[1] == ("sleep", worker.SHUTDOWN_STOP_HOLD_S)
    assert events[2] == ("safe_shutdown", None)
    assert worker._simulator._sims["MC_Axis000"].read_all()[ax0["cmd_stop"]] is False
    assert worker._simulator._sims["MC_Axis001"].read_all()[ax1["cmd_stop"]] is False
    assert worker._simulator._sims["MC_Axis000"].read_all()[ax0["cmd_jog_fwd"]] is False


def test_shutdown_drains_stop_all_axes_before_clearing_outputs_live(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _make_worker(sim_mode=False)
    ax0 = worker._axis_tags["MC_Axis000"]
    ax1 = worker._axis_tags["MC_Axis001"]
    events: list[tuple[str, Any]] = []

    transport = MagicMock()
    transport.write_tag.side_effect = lambda tag, val: events.append(("write", tag, val))
    transport.close.side_effect = lambda: events.append(("close", None))

    def fake_connect() -> bool:
        worker._transport = transport
        return True

    monkeypatch.setattr(worker, "_connect_live", fake_connect)
    monkeypatch.setattr("plc_worker.time.sleep", lambda s: events.append(("sleep", s)))

    worker.enqueue_write("cmd_jog_fwd", True)
    worker.stop_all_axes()
    worker.stop_worker()
    worker.run()

    stop_ax0_idx = events.index(("write", ax0["cmd_stop"], True))
    stop_ax1_idx = events.index(("write", ax1["cmd_stop"], True))
    sleep_idx = events.index(("sleep", worker.SHUTDOWN_STOP_HOLD_S))
    clear_ax0_idx = events.index(("write", ax0["cmd_stop"], False))
    clear_ax1_idx = events.index(("write", ax1["cmd_stop"], False))
    close_idx = events.index(("close", None))

    assert stop_ax0_idx < sleep_idx < clear_ax0_idx < close_idx
    assert stop_ax1_idx < sleep_idx < clear_ax1_idx < close_idx
    assert ("write", ax0["cmd_jog_fwd"], True) not in events


def test_shutdown_skips_stop_drain_when_transport_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = _make_worker(sim_mode=False)
    worker._transport = None
    sleeps: list[float] = []
    handle_called = False

    def fake_stop() -> None:
        nonlocal handle_called
        handle_called = True

    monkeypatch.setattr(worker, "_handle_stop_all_axes", fake_stop)
    monkeypatch.setattr("plc_worker.time.sleep", lambda s: sleeps.append(s))

    worker.stop_all_axes()
    worker._drain_pending_shutdown_stops()

    assert handle_called is False
    assert sleeps == []
    assert worker._write_queue.empty()


def test_disconnect_without_active_sequence_queues_stop_all_before_stop_worker() -> None:
    import main as main_mod

    call_order: list[str] = []
    worker = MagicMock()
    worker.stop_all_axes.side_effect = lambda: call_order.append("stop_all_axes")
    worker.stop_worker.side_effect = lambda: call_order.append("stop_worker")
    worker.wait.return_value = True

    host = _make_disconnect_host(worker)
    assert host._seq_runner.is_running is False

    main_mod.SoftHMIController._disconnect(host)  # type: ignore[arg-type]

    assert call_order == ["stop_all_axes", "stop_worker"]
    worker.stop_all_axes.assert_called_once()
    worker.stop_worker.assert_called_once()


def test_disconnect_mid_sequence_calls_stop_all_once_before_stop_worker() -> None:
    import main as main_mod

    call_order: list[str] = []
    worker = MagicMock()
    worker.stop_all_axes.side_effect = lambda: call_order.append("stop_all_axes")
    worker.stop_worker.side_effect = lambda: call_order.append("stop_worker")
    worker.wait.return_value = True

    host = _make_disconnect_host(worker)
    host._seq_runner.start([SequenceStep("Dwell", dwell_s=5.0, axis_id="MC_Axis001")], now=0.0)

    main_mod.SoftHMIController._disconnect(host)  # type: ignore[arg-type]

    assert host._seq_runner.state == "STOPPED"
    assert call_order == ["stop_all_axes", "stop_worker"]
    worker.stop_all_axes.assert_called_once()
    worker.stop_worker.assert_called_once()
