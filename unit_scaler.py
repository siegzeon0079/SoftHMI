"""Engineering unit scaling helpers (raw PLC pulses <-> mm / deg / rev & RPM)."""

from __future__ import annotations

SUPPORTED_UNITS: tuple[str, ...] = ("pls", "mm", "deg", "rev")

DEFAULT_PULSES_PER_REV: float = 10_000.0
MAX_MOTOR_RPM: float = 3_000.0

DEFAULT_SCALES_BY_UNIT: dict[str, float] = {
    "pls": 1.0,
    "mm": 1.0,
    "deg": 1.0,
    "rev": DEFAULT_PULSES_PER_REV,
}


class UnitScaler:
    """Converts between native PLC pulses (``pls``), display units, and motor RPM."""

    def __init__(
        self,
        unit: str = "pls",
        pulses_per_unit: float = 1.0,
        pulses_per_rev: float = DEFAULT_PULSES_PER_REV,
    ) -> None:
        self.unit = unit if unit in SUPPORTED_UNITS else "pls"
        self.pulses_per_unit = max(1e-6, float(pulses_per_unit))
        self.pulses_per_rev = max(1e-6, float(pulses_per_rev))

    @property
    def effective_scale(self) -> float:
        """Return pulses per display unit (always 1.0 when unit is ``pls``)."""
        if self.unit == "pls":
            return 1.0
        return max(1e-6, float(self.pulses_per_unit))

    def to_display(self, raw_pulses: float) -> float:
        """Convert raw PLC pulses to HMI display units."""
        return float(raw_pulses) / self.effective_scale

    def to_plc(self, display_val: float) -> float:
        """Convert HMI display units to raw PLC pulses."""
        return float(display_val) * self.effective_scale

    def to_rpm(self, raw_vel_pls_s: float) -> float:
        """Convert raw PLC velocity (``pls/s``) to equivalent motor RPM."""
        return (float(raw_vel_pls_s) / self.pulses_per_rev) * 60.0

    def max_vel_pls_s(self) -> float:
        """Maximum allowed PLC velocity (``pls/s``) at ``MAX_MOTOR_RPM``."""
        return (MAX_MOTOR_RPM / 60.0) * self.pulses_per_rev

    def max_vel_display(self) -> float:
        """Maximum allowed velocity in current display units."""
        return self.to_display(self.max_vel_pls_s())

    def clamp_vel_pls_s(self, raw_vel_pls_s: float) -> float:
        """Clamp raw PLC velocity (``pls/s``) to ``[0.0, max_vel_pls_s()]``."""
        return max(0.0, min(float(raw_vel_pls_s), self.max_vel_pls_s()))

    def pos_suffix(self) -> str:
        return f" {self.unit}"

    def vel_suffix(self) -> str:
        return f" {self.unit}/s"

    def accel_suffix(self) -> str:
        return f" {self.unit}/s²"

    def pos_decimals(self) -> int:
        if self.unit == "pls":
            return 1
        if self.unit == "rev":
            return 3
        return 2

    def vel_decimals(self) -> int:
        return 1 if self.unit == "pls" else 2

    def format_hint(self) -> str:
        if self.unit == "pls":
            return f"Raw PLC pulses (max {MAX_MOTOR_RPM:,.0f} RPM)"
        return f"{self.effective_scale:g} pls = 1 {self.unit} (max {MAX_MOTOR_RPM:,.0f} RPM)"
