"""Position-feedback calibration calculations for manually measured shaft turns."""

from __future__ import annotations

import math
from dataclasses import dataclass

INT32_MODULUS = 1 << 32
INT32_HALF_RANGE = 1 << 31


@dataclass(frozen=True)
class PositionCalibrationReading:
    """Paired drive command-unit and Sysmac axis-position sample."""

    drive_position_units: int
    axis_position: float


@dataclass(frozen=True)
class PositionCalibrationResult:
    """Measured position units per motor revolution for both feedback sources."""

    turns_per_leg: float
    drive_units_per_rev: float
    axis_units_per_rev: float
    drive_forward_units_per_rev: float
    drive_reverse_units_per_rev: float
    axis_forward_units_per_rev: float
    axis_reverse_units_per_rev: float
    drive_consistency_pct: float
    axis_consistency_pct: float
    drive_direction: int
    axis_direction: int


def _signed_int32_delta(start: int, end: int) -> int:
    if isinstance(start, bool) or isinstance(end, bool):
        raise ValueError("Drive position samples must be signed 32-bit integers.")
    if not -(1 << 31) <= int(start) < (1 << 31) or not -(1 << 31) <= int(end) < (1 << 31):
        raise ValueError("Drive position sample is outside the signed 32-bit range.")
    delta = (int(end) - int(start)) % INT32_MODULUS
    if delta >= INT32_HALF_RANGE:
        delta -= INT32_MODULUS
    return delta


def _consistency_pct(forward: float, reverse: float) -> float:
    mean = (forward + reverse) / 2.0
    if mean <= 0.0:
        raise ValueError("Measured position change must be non-zero in both directions.")
    return abs(forward - reverse) / mean * 100.0


def calculate_position_calibration(
    start: PositionCalibrationReading,
    forward: PositionCalibrationReading,
    returned: PositionCalibrationReading,
    turns_per_leg: float,
) -> PositionCalibrationResult:
    """Calculate drive and Sysmac units/rev from a same-angle out-and-back hand turn."""
    turns = float(turns_per_leg)
    if not math.isfinite(turns) or turns <= 0.0:
        raise ValueError("Turns per measurement leg must be finite and greater than zero.")

    for reading in (start, forward, returned):
        if not math.isfinite(float(reading.axis_position)):
            raise ValueError("Sysmac axis position samples must be finite.")
        if isinstance(reading.drive_position_units, bool) or not isinstance(reading.drive_position_units, int):
            raise ValueError("Drive position samples must be signed 32-bit integers.")

    drive_forward_delta = _signed_int32_delta(start.drive_position_units, forward.drive_position_units)
    drive_reverse_delta = _signed_int32_delta(forward.drive_position_units, returned.drive_position_units)
    axis_forward_delta = float(forward.axis_position) - float(start.axis_position)
    axis_reverse_delta = float(returned.axis_position) - float(forward.axis_position)

    if drive_forward_delta == 0 or drive_reverse_delta == 0:
        raise ValueError("Drive position did not change in both measurement directions.")
    if axis_forward_delta == 0.0 or axis_reverse_delta == 0.0:
        raise ValueError("Sysmac axis position did not change in both measurement directions.")
    if (drive_forward_delta > 0) == (drive_reverse_delta > 0):
        raise ValueError("Drive position samples do not show opposite directions.")
    if (axis_forward_delta > 0.0) == (axis_reverse_delta > 0.0):
        raise ValueError("Sysmac position samples do not show opposite directions.")

    drive_fwd = abs(drive_forward_delta) / turns
    drive_rev = abs(drive_reverse_delta) / turns
    axis_fwd = abs(axis_forward_delta) / turns
    axis_rev = abs(axis_reverse_delta) / turns

    return PositionCalibrationResult(
        turns_per_leg=turns,
        drive_units_per_rev=(drive_fwd + drive_rev) / 2.0,
        axis_units_per_rev=(axis_fwd + axis_rev) / 2.0,
        drive_forward_units_per_rev=drive_fwd,
        drive_reverse_units_per_rev=drive_rev,
        axis_forward_units_per_rev=axis_fwd,
        axis_reverse_units_per_rev=axis_rev,
        drive_consistency_pct=_consistency_pct(drive_fwd, drive_rev),
        axis_consistency_pct=_consistency_pct(axis_fwd, axis_rev),
        drive_direction=1 if drive_forward_delta > 0 else -1,
        axis_direction=1 if axis_forward_delta > 0.0 else -1,
    )
