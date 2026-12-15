"""Pure-Python Preventive Maintenance & Absolute Encoder tracking for Omron Accurax G5.

Zero Qt dependencies. Evaluates drive/motor component life expectancy against
Omron i576 Accurax G5 User's Manual Section 12-5 guidelines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

CAPACITOR_LIFE_HOURS_55C = 28_000.0
FAN_WARN_HOURS = 10_000.0
FAN_OVERDUE_HOURS = 30_000.0
INRUSH_RELAY_LIFE_OPS = 20_000
BATTERY_LIFE_YEARS = 3.0
INSPECTION_INTERVAL_YEARS = 5.0

_MOTOR_ENC_RE = re.compile(r"R88M-?K[0-9A-Z]+([HTLSCF])(?:-|$)", re.IGNORECASE)


def is_absolute_motor(motor_model: str) -> bool:
    """Return True if an Omron ``R88M-K*`` motor has an absolute encoder (T/S/C)."""
    m = _MOTOR_ENC_RE.search(str(motor_model or "").strip().upper())
    if m is None:
        return False
    return m.group(1) in ("T", "S", "C")


def _parse_iso_date(val: str, fallback: date) -> date:
    try:
        return date.fromisoformat(str(val or "").strip()[:10])
    except ValueError:
        return fallback


@dataclass
class DriveMaintenanceRecord:
    """Persistent maintenance & usage record for a single Servo Drive."""

    drive_key: str = "Node 1"
    drive_model: str = "R88D-KN02H-ECT"
    motor_model: str = "R88M-K20030H-BS2"
    install_date: str = ""
    battery_install_date: str = ""
    operating_hours: float = 0.0
    servo_on_cycles: int = 0
    ambient_temp_c: float = 40.0
    is_absolute_encoder: bool = False

    def __post_init__(self) -> None:
        today_str = date.today().isoformat()
        if not self.install_date:
            self.install_date = today_str
        if not self.battery_install_date:
            self.battery_install_date = self.install_date
        self.operating_hours = max(0.0, float(self.operating_hours or 0.0))
        self.servo_on_cycles = max(0, int(self.servo_on_cycles or 0))
        self.ambient_temp_c = max(0.0, min(70.0, float(self.ambient_temp_c or 40.0)))
        self.is_absolute_encoder = bool(self.is_absolute_encoder)

    def to_dict(self) -> dict[str, Any]:
        return {
            "drive_key": self.drive_key,
            "drive_model": self.drive_model,
            "motor_model": self.motor_model,
            "install_date": self.install_date,
            "battery_install_date": self.battery_install_date,
            "operating_hours": round(float(self.operating_hours), 4),
            "servo_on_cycles": int(self.servo_on_cycles),
            "ambient_temp_c": float(self.ambient_temp_c),
            "is_absolute_encoder": bool(self.is_absolute_encoder),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], *, default_key: str = "Node 1") -> DriveMaintenanceRecord:
        if not isinstance(raw, dict):
            return cls(drive_key=default_key)
        motor = str(raw.get("motor_model", "R88M-K20030H-BS2") or "R88M-K20030H-BS2")
        abs_flag = raw.get("is_absolute_encoder")
        if abs_flag is None:
            abs_flag = is_absolute_motor(motor)
        return cls(
            drive_key=str(raw.get("drive_key", default_key) or default_key),
            drive_model=str(raw.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT"),
            motor_model=motor,
            install_date=str(raw.get("install_date", "") or ""),
            battery_install_date=str(raw.get("battery_install_date", "") or ""),
            operating_hours=float(raw.get("operating_hours", 0.0) or 0.0),
            servo_on_cycles=int(raw.get("servo_on_cycles", 0) or 0),
            ambient_temp_c=float(raw.get("ambient_temp_c", 40.0) or 40.0),
            is_absolute_encoder=bool(abs_flag),
        )


@dataclass(frozen=True)
class MaintenanceItem:
    """Evaluated health status for a single i576 Section 12-5 component."""

    component: str
    current_usage: str
    limit_spec: str
    pct_used: float
    status: str  # "OK", "DUE SOON", "OVERDUE", "N/A"
    recommendation: str


def evaluate_maintenance_health(
    rec: DriveMaintenanceRecord,
    *,
    today: date | None = None,
) -> list[MaintenanceItem]:
    """Evaluate a ``DriveMaintenanceRecord`` against i576 Section 12-5 limits."""
    ref_today = today or date.today()
    inst_date = _parse_iso_date(rec.install_date, ref_today)
    bat_date = _parse_iso_date(rec.battery_install_date, inst_date)
    hrs = max(0.0, float(rec.operating_hours))
    cycles = max(0, int(rec.servo_on_cycles))
    temp_c = max(25.0, min(55.0, float(rec.ambient_temp_c)))

    # 1. Aluminum Electrolytic Capacitors: 28,000 h @ 55 C (life doubles per -10 C)
    cap_effective_life = CAPACITOR_LIFE_HOURS_55C * (2.0 ** ((55.0 - temp_c) / 10.0))
    cap_pct = (hrs / cap_effective_life) * 100.0 if cap_effective_life > 0 else 0.0
    cap_status = "OVERDUE" if cap_pct >= 100.0 else ("DUE SOON" if cap_pct >= 80.0 else "OK")
    cap_item = MaintenanceItem(
        component="Electrolytic Capacitors",
        current_usage=f"{hrs:,.1f} h @ {rec.ambient_temp_c:.0f} °C",
        limit_spec=f"28,000 h @ 55 °C ({cap_effective_life:,.0f} h derated)",
        pct_used=round(cap_pct, 1),
        status=cap_status,
        recommendation="Replace servo drive if overdue." if cap_status != "OK" else "Within rated life.",
    )

    # 2. Cooling Fan: 10,000 - 30,000 h
    fan_pct = (hrs / FAN_OVERDUE_HOURS) * 100.0
    fan_status = "OVERDUE" if hrs >= FAN_OVERDUE_HOURS else ("DUE SOON" if hrs >= FAN_WARN_HOURS else "OK")
    fan_item = MaintenanceItem(
        component="Cooling Fan",
        current_usage=f"{hrs:,.1f} h",
        limit_spec="10,000–30,000 h",
        pct_used=round(fan_pct, 1),
        status=fan_status,
        recommendation="Inspect/replace cooling fan for noise or airflow loss." if fan_status != "OK" else "Normal operation.",
    )

    # 3. Inrush Current Relay: 20,000 Servo/Power cycles
    relay_pct = (cycles / INRUSH_RELAY_LIFE_OPS) * 100.0
    relay_status = "OVERDUE" if cycles >= INRUSH_RELAY_LIFE_OPS else ("DUE SOON" if relay_pct >= 80.0 else "OK")
    relay_item = MaintenanceItem(
        component="Inrush Current Relay",
        current_usage=f"{cycles:,} cycles",
        limit_spec="20,000 ops",
        pct_used=round(relay_pct, 1),
        status=relay_status,
        recommendation="Plan drive/relay replacement." if relay_status != "OK" else "Within contact life.",
    )

    # 4. Absolute Encoder Battery (R88A-BAT01G): 3 years (N/A for incremental motors)
    if not rec.is_absolute_encoder:
        bat_item = MaintenanceItem(
            component="Abs Encoder Battery (R88A-BAT01G)",
            current_usage="N/A (Incremental)",
            limit_spec="3 years (Absolute only)",
            pct_used=0.0,
            status="N/A",
            recommendation=f"{rec.motor_model} uses an incremental encoder — no battery needed.",
        )
    else:
        bat_years = max(0.0, (ref_today - bat_date).days / 365.25)
        bat_pct = (bat_years / BATTERY_LIFE_YEARS) * 100.0
        bat_status = "OVERDUE" if bat_years >= BATTERY_LIFE_YEARS else ("DUE SOON" if bat_pct >= 85.0 else "OK")
        bat_item = MaintenanceItem(
            component="Abs Encoder Battery (R88A-BAT01G)",
            current_usage=f"{bat_years:.2f} yr (installed {bat_date.isoformat()})",
            limit_spec="3.0 years",
            pct_used=round(bat_pct, 1),
            status=bat_status,
            recommendation="Replace R88A-BAT01G with control power ON, then clear 4107h." if bat_status != "OK" else "Battery OK.",
        )

    # 5. Periodic Inspection: 5 years
    insp_years = max(0.0, (ref_today - inst_date).days / 365.25)
    insp_pct = (insp_years / INSPECTION_INTERVAL_YEARS) * 100.0
    insp_status = "OVERDUE" if insp_years >= INSPECTION_INTERVAL_YEARS else ("DUE SOON" if insp_pct >= 85.0 else "OK")
    insp_item = MaintenanceItem(
        component="Periodic Inspection",
        current_usage=f"{insp_years:.2f} yr (since {inst_date.isoformat()})",
        limit_spec="5.0 years",
        pct_used=round(insp_pct, 1),
        status=insp_status,
        recommendation="Perform 5-year terminal torque, insulation, and fan inspection." if insp_status != "OK" else "Within inspection interval.",
    )

    return [cap_item, fan_item, relay_item, bat_item, insp_item]


def summarize_maintenance_records(
    records: dict[str, dict[str, Any]],
    *,
    today: date | None = None,
) -> list[dict[str, Any]]:
    """Build flat summary rows for Lab Report export from persisted maintenance records."""
    rows: list[dict[str, Any]] = []
    for key, raw in sorted(records.items()):
        rec = DriveMaintenanceRecord.from_dict(raw, default_key=key)
        for item in evaluate_maintenance_health(rec, today=today):
            rows.append(
                {
                    "drive_key": rec.drive_key,
                    "drive_model": rec.drive_model,
                    "motor_model": rec.motor_model,
                    "component": item.component,
                    "usage": item.current_usage,
                    "limit": item.limit_spec,
                    "status": item.status,
                }
            )
    return rows
