"""Phase 19 Wave A regression tests for multi-axis safety and sequence guards."""

from __future__ import annotations

from pathlib import Path
import sys
from unittest.mock import MagicMock

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from axis_manager import default_axis_config  # noqa: E402
from plc_worker import PlcWorker, TelemetrySnapshot  # noqa: E402
from sequence_runner import SequenceRunner, SequenceStep  # noqa: E402


def test_worker_rejects_unknown_axis_commands_without_primary_fallback() -> None:
    axes = [default_axis_config(0).to_dict()]
    worker = PlcWorker(
        ip_address="192.168.250.1",
        tag_profile="Test Ladder (Section0)",
        sim_mode=False,
        axes=axes,
        active_axis_id="MC_Axis000",
    )
    mock_transport = MagicMock()
    worker._transport = mock_transport

    status_msgs: list[str] = []
    worker.log_message.connect(status_msgs.append)

    worker.enqueue_write_for_axis("MC_Axis002", "cmd_servo_on", True)
    worker.enqueue_pulse_for_axis("MC_Axis002", "cmd_home", 0.30)
    worker.enqueue_move_relative_for_axis("MC_Axis002", 1000.0, 5000.0, 1000.0, 1000.0, 0.0)
    worker._drain_write_queue()

    mock_transport.write_tag.assert_not_called()
    assert len(status_msgs) == 3
    assert all("MC_Axis002" in msg for msg in status_msgs)


def test_worker_sim_mode_rejects_unknown_axis_without_touching_primary() -> None:
    axes = [default_axis_config(0).to_dict()]
    worker = PlcWorker(
        ip_address="192.168.250.1",
        tag_profile="Test Ladder (Section0)",
        sim_mode=True,
        axes=axes,
        active_axis_id="MC_Axis000",
    )
    assert worker._simulator is not None
    primary_sim = worker._simulator._sims["MC_Axis000"]
    primary_sim.servo_on = False

    worker.enqueue_write_for_axis("MC_Axis002", "cmd_servo_on", True)
    worker.enqueue_pulse_for_axis("MC_Axis002", "cmd_home", 0.30)
    worker.enqueue_move_relative_for_axis("MC_Axis002", 1000.0, 5000.0, 1000.0, 1000.0, 0.0)
    worker._drain_write_queue()

    assert primary_sim.servo_on is False
    assert worker._scheduled_resets == []


def test_sequence_runner_faults_when_explicit_axis_id_is_missing() -> None:
    steps = [
        SequenceStep(
            "MoveRelative",
            axis_id="MC_Axis002",
            distance_pls=1000.0,
            velocity_pls=5000.0,
            accel_pls=1000.0,
            decel_pls=1000.0,
        )
    ]

    def _snap(all_axes_status: dict) -> TelemetrySnapshot:
        return TelemetrySnapshot(
            timestamp=1.1,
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
            axis_id="MC_Axis000",
            all_axes_status=all_axes_status,
        )

    # Case 1: all_axes_status populated without MC_Axis002
    runner1 = SequenceRunner()
    runner1.start(steps, now=1.0)
    snap1 = _snap(
        {
            "MC_Axis000": {
                "servo_on": True,
                "fault": False,
                "error_id": 0,
                "busy": False,
                "homed": True,
                "pos": 0.0,
            }
        }
    )
    cmd1 = runner1.tick(snap1, now=1.1)
    assert cmd1 is None
    assert runner1.state == "FAULTED"
    assert "MC_Axis002" in runner1.status_message

    # Case 2: empty all_axes_status must still fault when step.axis_id != snap.axis_id
    runner2 = SequenceRunner()
    runner2.start(steps, now=1.0)
    snap2 = _snap({})
    cmd2 = runner2.tick(snap2, now=1.1)
    assert cmd2 is None
    assert runner2.state == "FAULTED"
    assert "MC_Axis002" in runner2.status_message
