"""Regression tests for T10h: STOP after axis switch binds to intended axis + eventFilter guard."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QObject

from main import SoftHMIController
from plc_worker import PlcWorker
from tag_profiles import DEFAULT_TAG_PROFILE


def _two_axis_configs() -> list[dict[str, Any]]:
    return [
        {"axis_id": "MC_Axis000", "label": "Axis 0", "tag_prefix": ""},
        {"axis_id": "MC_Axis001", "label": "Axis 1", "tag_prefix": "Ax1_"},
    ]


def _make_sim_worker() -> PlcWorker:
    return PlcWorker(
        ip_address="127.0.0.1",
        tag_profile=DEFAULT_TAG_PROFILE,
        sim_mode=True,
        axes=_two_axis_configs(),
        active_axis_id="MC_Axis000",
    )


def test_select_axis_then_stop_pulse_targets_new_axis() -> None:
    worker = _make_sim_worker()
    worker.select_axis("MC_Axis001")
    worker.enqueue_pulse("cmd_stop")

    worker._drain_write_queue()

    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    assert ax1.tags[ax1.t["cmd_stop"]] is True
    assert ax0.tags[ax0.t["cmd_stop"]] is False


def test_select_axis_then_stop_write_targets_new_axis() -> None:
    worker = _make_sim_worker()
    worker.select_axis("MC_Axis001")
    worker.enqueue_write("cmd_stop", True)

    worker._drain_write_queue()

    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    assert ax1.tags[ax1.t["cmd_stop"]] is True
    assert ax0.tags[ax0.t["cmd_stop"]] is False


def test_select_axis_then_jog_release_targets_new_axis() -> None:
    worker = _make_sim_worker()
    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    ax0.tags[ax0.t["cmd_jog_fwd"]] = True
    ax1.tags[ax1.t["cmd_jog_fwd"]] = True

    worker.select_axis("MC_Axis001")
    worker.enqueue_write("cmd_jog_fwd", False)
    # Process only the safety-priority jog release first (before __SELECT_AXIS__)
    prio, _seq, cmd, payload = worker._write_queue.get_nowait()
    assert prio == worker._PRIORITY_SAFETY
    assert cmd == "__WRITE_AXIS_KEY__"
    worker._handle_write_axis_key(payload)

    assert ax1.tags[ax1.t["cmd_jog_fwd"]] is False
    assert ax0.tags[ax0.t["cmd_jog_fwd"]] is True


def test_stop_remains_at_safety_priority() -> None:
    worker = _make_sim_worker()
    worker.select_axis("MC_Axis001")
    worker.enqueue_pulse("cmd_stop")

    prio, _seq, cmd, _payload = worker._write_queue.get_nowait()
    assert prio == worker._PRIORITY_SAFETY
    assert cmd == "__PULSE_AXIS_KEY__"


def test_a_to_b_to_a_switches_before_drain() -> None:
    worker = _make_sim_worker()
    worker.select_axis("MC_Axis001")
    worker.select_axis("MC_Axis000")
    worker.enqueue_pulse("cmd_stop")

    worker._drain_write_queue()

    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    assert ax0.tags[ax0.t["cmd_stop"]] is True
    assert ax1.tags[ax1.t["cmd_stop"]] is False


def test_a_to_b_stop_then_a_stop_before_drain() -> None:
    worker = _make_sim_worker()
    worker.select_axis("MC_Axis001")
    worker.enqueue_pulse("cmd_stop")
    worker.select_axis("MC_Axis000")
    worker.enqueue_write("cmd_stop", True)

    worker._drain_write_queue()

    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    assert ax1.tags[ax1.t["cmd_stop"]] is True
    assert ax0.tags[ax0.t["cmd_stop"]] is True


def test_select_axis_stop_then_shutdown_drain_targets_new_axis() -> None:
    worker = _make_sim_worker()
    worker.select_axis("MC_Axis001")
    worker.enqueue_pulse("cmd_stop", duration_s=0.0)

    worker._drain_pending_shutdown_stops()

    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    assert ax1.tags[ax1.t["cmd_stop"]] is True
    assert ax0.tags[ax0.t["cmd_stop"]] is False


def test_unknown_axis_stop_is_logged_and_not_routed_to_previous_axis(
    caplog: pytest.LogCaptureFixture,
) -> None:
    worker = _make_sim_worker()
    emitted: list[str] = []
    worker.log_message.connect(emitted.append)

    worker.select_axis("MC_Axis999")
    worker.enqueue_pulse("cmd_stop")

    with caplog.at_level(logging.ERROR):
        worker._drain_write_queue()

    assert worker._simulator is not None
    ax0 = worker._simulator._sims["MC_Axis000"]
    ax1 = worker._simulator._sims["MC_Axis001"]
    assert ax0.tags[ax0.t["cmd_stop"]] is False
    assert ax1.tags[ax1.t["cmd_stop"]] is False
    assert any("MC_Axis999" in rec.message for rec in caplog.records)
    assert any("MC_Axis999" in msg for msg in emitted)


def test_stop_all_axes_still_stops_every_axis() -> None:
    worker = _make_sim_worker()
    worker.enqueue_move_relative_for_axis("MC_Axis000", 100.0, 50.0)
    worker.enqueue_move_relative_for_axis("MC_Axis001", 100.0, 50.0)
    worker.stop_all_axes()

    worker._drain_write_queue()

    assert worker._simulator is not None
    for aid in ("MC_Axis000", "MC_Axis001"):
        sim = worker._simulator._sims[aid]
        assert sim.tags[sim.t["cmd_stop"]] is True


def test_event_filter_handles_missing_window_attribute() -> None:
    ctrl = SoftHMIController.__new__(SoftHMIController)
    watched = QObject()
    event = QEvent(QEvent.Type.Resize)
    assert SoftHMIController.eventFilter(ctrl, watched, event) is False
