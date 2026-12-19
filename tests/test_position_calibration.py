from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from position_calibration import (
    PositionCalibrationReading,
    calculate_position_calibration,
)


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
