from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from plc_worker import TelemetrySnapshot
from position_calibration import (
    PositionCalibrationReading,
    calculate_position_calibration,
)
from position_calibration_dialog import PositionCalibrationDialog


def test_position_calibration_averages_forward_and_reverse_half_turns() -> None:
    result = calculate_position_calibration(
        PositionCalibrationReading(10_000, 20.0),
        PositionCalibrationReading(141_000, 5_020.0),
        PositionCalibrationReading(9_000, 19.0),
        turns_per_leg=0.5,
    )

    assert result.drive_forward_units_per_rev == pytest.approx(262_000.0)
    assert result.drive_reverse_units_per_rev == pytest.approx(264_000.0)
    assert result.drive_units_per_rev == pytest.approx(263_000.0)
    assert result.axis_forward_units_per_rev == pytest.approx(10_000.0)
    assert result.axis_reverse_units_per_rev == pytest.approx(10_002.0)
    assert result.axis_units_per_rev == pytest.approx(10_001.0)
    assert result.drive_direction == 1
    assert result.axis_direction == 1
    assert result.drive_consistency_pct > 0.0
    assert result.axis_consistency_pct > 0.0


def test_position_calibration_handles_signed_32_bit_rollover() -> None:
    result = calculate_position_calibration(
        PositionCalibrationReading(2_147_483_600, 0.0),
        PositionCalibrationReading(-2_147_483_596, 100.0),
        PositionCalibrationReading(2_147_483_600, 0.0),
        turns_per_leg=1.0,
    )

    assert result.drive_forward_units_per_rev == pytest.approx(100.0)
    assert result.drive_reverse_units_per_rev == pytest.approx(100.0)
    assert result.axis_units_per_rev == pytest.approx(100.0)


@pytest.mark.parametrize(
    ("drive_start", "axis_position"),
    [(1 << 31, 0.0), (0, float("nan")), (0, float("inf"))],
)
def test_position_calibration_rejects_invalid_position_samples(
    drive_start: int,
    axis_position: float,
) -> None:
    with pytest.raises(ValueError):
        calculate_position_calibration(
            PositionCalibrationReading(drive_start, 0.0),
            PositionCalibrationReading(100, axis_position),
            PositionCalibrationReading(0, 0.0),
            turns_per_leg=0.5,
        )


@pytest.mark.parametrize(
    ("forward_drive", "return_drive", "forward_axis", "return_axis", "message"),
    [
        (100, 200, 10.0, 0.0, "opposite directions"),
        (100, 0, 10.0, 20.0, "opposite directions"),
        (0, 0, 0.0, 0.0, "did not change"),
    ],
)
def test_position_calibration_rejects_non_reversing_or_zero_samples(
    forward_drive: int,
    return_drive: int,
    forward_axis: float,
    return_axis: float,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        calculate_position_calibration(
            PositionCalibrationReading(0, 0.0),
            PositionCalibrationReading(forward_drive, forward_axis),
            PositionCalibrationReading(return_drive, return_axis),
            turns_per_leg=0.5,
        )


@pytest.mark.parametrize("turns", [0.0, -0.5, float("nan"), float("inf")])
def test_position_calibration_rejects_invalid_turn_count(turns: float) -> None:
    with pytest.raises(ValueError, match="Turns per measurement leg"):
        calculate_position_calibration(
            PositionCalibrationReading(0, 0.0),
            PositionCalibrationReading(100, 1.0),
            PositionCalibrationReading(0, 0.0),
            turns_per_leg=turns,
        )


def test_consistency_pct_uses_gate_a3_max_denominator() -> None:
    result = calculate_position_calibration(
        PositionCalibrationReading(0, 0.0),
        PositionCalibrationReading(1_000, 100.0),
        PositionCalibrationReading(200, -25.0),
        turns_per_leg=1.0,
    )
    # drive: fwd=1000, rev=800 -> |1000-800|/1000 * 100 = 20.0%
    # axis:  fwd=100,  rev=125 -> |100-125|/125 * 100   = 20.0%
    assert result.drive_consistency_pct == pytest.approx(20.0)
    assert result.axis_consistency_pct == pytest.approx(20.0)


def test_position_calibration_supports_negative_first_rotation() -> None:
    result = calculate_position_calibration(
        PositionCalibrationReading(10_000, 50.0),
        PositionCalibrationReading(-40_000, -50.0),
        PositionCalibrationReading(10_000, 50.0),
        turns_per_leg=0.5,
    )
    assert result.drive_direction == -1
    assert result.axis_direction == -1
    assert result.drive_units_per_rev == pytest.approx(100_000.0)
    assert result.axis_units_per_rev == pytest.approx(200.0)
    assert result.drive_consistency_pct == pytest.approx(0.0)
    assert result.axis_consistency_pct == pytest.approx(0.0)


def test_position_calibration_rejects_boolean_drive_positions() -> None:
    with pytest.raises(ValueError, match="signed 32-bit integers"):
        calculate_position_calibration(
            PositionCalibrationReading(True, 0.0),  # type: ignore[arg-type]
            PositionCalibrationReading(100, 10.0),
            PositionCalibrationReading(0, 0.0),
            turns_per_leg=1.0,
        )


def _make_snap(pos: float = 0.0, *, servo_on: bool = False) -> TelemetrySnapshot:
    return TelemetrySnapshot(
        timestamp=time.monotonic(),
        actual_pos=pos,
        actual_vel=0.0,
        actual_torque=0.0,
        servo_on=servo_on,
        homed=False,
        busy=False,
        axis_error=False,
        drive_fault=False,
        error_id=0,
        fault_message="",
        poll_ms=5.0,
    )


def _make_dialog(
    *,
    ppr: float = 10_000.0,
    requests: list[tuple[int, list[dict]]] | None = None,
) -> PositionCalibrationDialog:
    QApplication.instance() or QApplication(sys.argv)
    reqs = requests if requests is not None else []
    dlg = PositionCalibrationDialog(
        axis_id="MC_Axis000",
        node_adr=2,
        current_pulses_per_rev=ppr,
        on_read_sdo=lambda node, items: reqs.append((node, items)),
    )
    dlg.set_connection(online=True, simulation=False)
    dlg.chk_servo_disabled.setChecked(True)
    dlg.chk_brake_released.setChecked(True)
    dlg.chk_load_secured.setChecked(True)
    return dlg


def _capture_sample(
    dlg: PositionCalibrationDialog,
    reqs: list[tuple[int, list[dict]]],
    axis_pos: float,
    drive_pos: int | bool,
    *,
    drift_axis_pos: float | None = None,
) -> None:
    dlg.update_telemetry(_make_snap(axis_pos))
    dlg.btn_capture.click()
    _, items = reqs[-1]
    if drift_axis_pos is not None:
        dlg.update_telemetry(_make_snap(drift_axis_pos))
    dlg.on_sdo_read_completed({"key": items[0]["key"], "ok": True, "value": drive_pos})


def test_dialog_set_target_updates_label_title_and_resets() -> None:
    reqs: list[tuple[int, list[dict]]] = []
    dlg = _make_dialog(requests=reqs)
    try:
        _capture_sample(dlg, reqs, 0.0, 100)
        assert dlg._stage_index == 1

        dlg.set_target("MC_Axis002", 5, 262_144.0)
        assert "MC_Axis002" in dlg.lbl_target.text()
        assert "node: 5" in dlg.lbl_target.text()
        assert "MC_Axis002" in dlg.windowTitle()
        assert dlg._stage_index == 0
        assert dlg._readings == []
        assert dlg._pending_stage is None
    finally:
        dlg.close()


def test_dialog_servo_on_four_states_and_disconnect_preserves_completed() -> None:
    reqs: list[tuple[int, list[dict]]] = []
    dlg = _make_dialog(requests=reqs)
    try:
        reset_calls = 0
        orig_reset = dlg._reset

        def count_reset(*args, **kwargs):
            nonlocal reset_calls
            reset_calls += 1
            return orig_reset(*args, **kwargs)

        dlg._reset = count_reset  # type: ignore[method-assign]

        # 1. Idle: servo_on does not spam _reset()
        dlg.update_telemetry(_make_snap(0.0, servo_on=True))
        assert reset_calls == 0

        # 2. Baseline in-flight: servo_on aborts and resets
        dlg.update_telemetry(_make_snap(0.0, servo_on=False))
        dlg.btn_capture.click()
        assert dlg._pending_stage == "baseline"
        dlg.update_telemetry(_make_snap(0.0, servo_on=True))
        assert reset_calls == 1
        assert dlg._pending_stage is None

        # 3. Mid-run: servo_on aborts and resets
        _capture_sample(dlg, reqs, 0.0, 100)
        assert dlg._stage_index == 1
        dlg.update_telemetry(_make_snap(0.0, servo_on=True))
        assert reset_calls == 2
        assert dlg._stage_index == 0

        # 4. Completed: both servo_on and disconnect preserve read-only review
        _capture_sample(dlg, reqs, 0.0, 100)
        _capture_sample(dlg, reqs, 5_000.0, 131_100)
        _capture_sample(dlg, reqs, 0.0, 100)
        assert dlg._result is not None
        assert dlg._stage_index == 3
        saved_text = dlg.txt_result.toPlainText()

        dlg.update_telemetry(_make_snap(0.0, servo_on=True))
        dlg.set_connection(online=False, simulation=False)
        dlg.set_connection(online=True, simulation=True)
        assert reset_calls == 2
        assert dlg._result is not None
        assert dlg.txt_result.toPlainText() == saved_text
    finally:
        dlg.close()


def test_dialog_close_and_reject_stop_sample_timeout() -> None:
    reqs: list[tuple[int, list[dict]]] = []
    dlg = _make_dialog(requests=reqs)
    dlg.update_telemetry(_make_snap(0.0))
    dlg.btn_capture.click()
    assert dlg._sample_timeout.isActive()
    assert dlg._pending_stage == "baseline"
    dlg.close()
    assert not dlg._sample_timeout.isActive()
    assert dlg._pending_stage is None

    dlg2 = _make_dialog(requests=reqs)
    dlg2.update_telemetry(_make_snap(0.0))
    dlg2.btn_capture.click()
    assert dlg2._sample_timeout.isActive()
    assert dlg2._pending_stage == "baseline"
    dlg2.reject()
    assert not dlg2._sample_timeout.isActive()
    assert dlg2._pending_stage is None


def test_dialog_unit_aware_drift_threshold() -> None:
    reqs: list[tuple[int, list[dict]]] = []
    # High-res axis (1,048,576 pls/rev) -> drift limit = 1,048.576 pls
    dlg = _make_dialog(ppr=1_048_576.0, requests=reqs)
    try:
        _capture_sample(dlg, reqs, 0.0, 100, drift_axis_pos=500.0)
        assert dlg._stage_index == 1  # 500 <= 1048.576 accepted

        # Drift > 1,048.576 rejected
        _capture_sample(dlg, reqs, 500.0, 100, drift_axis_pos=2_000.0)
        assert dlg._stage_index == 1
        assert "changed during the read" in dlg.lbl_feedback.text()
    finally:
        dlg.close()


def test_dialog_timeout_and_atomic_final_sample_retry() -> None:
    reqs: list[tuple[int, list[dict]]] = []
    dlg = _make_dialog(requests=reqs)
    try:
        # SDO timeout clears pending stage and allows retry
        dlg.update_telemetry(_make_snap(0.0))
        dlg.btn_capture.click()
        assert dlg._pending_stage == "baseline"
        dlg._on_sample_timeout()
        assert dlg._pending_stage is None
        assert "timed out" in dlg.lbl_feedback.text()

        # Boolean drive feedback rejected without advancing
        _capture_sample(dlg, reqs, 0.0, True)
        assert dlg._stage_index == 0
        assert "non-integer" in dlg.lbl_feedback.text()

        # Capture valid baseline and direction A
        _capture_sample(dlg, reqs, 0.0, 100)
        _capture_sample(dlg, reqs, 5_000.0, 131_100)
        assert dlg._stage_index == 2
        assert len(dlg._readings) == 2

        # Reject final sample (same direction, not reversing) -> state remains at stage 2 with 2 readings
        _capture_sample(dlg, reqs, 10_000.0, 262_100)
        assert dlg._stage_index == 2
        assert len(dlg._readings) == 2
        assert dlg._result is None
        assert "rejected" in dlg.lbl_feedback.text().lower()

        # Direct retry succeeds without restarting
        _capture_sample(dlg, reqs, 0.0, 100)
        assert dlg._stage_index == 3
        assert len(dlg._readings) == 3
        assert dlg._result is not None
    finally:
        dlg.close()
