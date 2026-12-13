"""Omron NJ301 Motion Control & Accurax G5 Servo Drive error code decoder."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ErrorInfo:
    """Human-readable diagnostic metadata for an Omron ErrorID."""

    code: int
    name: str
    source: str
    action: str


OMRON_ERROR_CODES: dict[int, ErrorInfo] = {
    0x5420: ErrorInfo(
        code=0x5420,
        name="Servo OFF During Motion Command",
        source="NJ301 Motion Control",
        action="Ensure Lock1 and MC_Power.Status are TRUE before executing motion.",
    ),
    0x5430: ErrorInfo(
        code=0x5430,
        name="Software Limit Exceeded",
        source="NJ301 Motion Control",
        action="Jog or home back inside travel limits, then press RESET FAULT.",
    ),
    0x5431: ErrorInfo(
        code=0x5431,
        name="Hardware Overtravel Input Active (POT/NOT)",
        source="NJ301 Motion Control",
        action="Clear physical limit switch and jog away from end-of-travel.",
    ),
    0x5440: ErrorInfo(
        code=0x5440,
        name="Following Error (Deviation Counter) Overflow",
        source="NJ301 Motion Control",
        action="Check mechanical binding, accel/decel rate, or servo gain.",
    ),
    0x5450: ErrorInfo(
        code=0x5450,
        name="Command Velocity Exceeds Maximum Limit",
        source="NJ301 Motion Control",
        action="Reduce Target Velocity below axis maximum velocity parameter.",
    ),
    0x6420: ErrorInfo(
        code=0x6420,
        name="EtherCAT Process Data / Slave Communication Error",
        source="NJ301 EtherCAT Master",
        action="Verify CAT5e cable, slave power, and EtherCAT OP state in Sysmac Studio.",
    ),
    0x7420: ErrorInfo(
        code=0x7420,
        name="Home Position Not Defined",
        source="NJ301 Motion Control",
        action="Run MC_Home before commanding absolute positioning.",
    ),
    0x1100: ErrorInfo(
        code=0x1100,
        name="G5 Alarm 11.0 — Control Power Supply Undervoltage",
        source="Accurax G5 Drive",
        action="Check 24 VDC / control power input to R88D-KN02H-ECT.",
    ),
    0x1300: ErrorInfo(
        code=0x1300,
        name="G5 Alarm 13.0 — Main Power Supply Undervoltage",
        source="Accurax G5 Drive",
        action="Verify main AC supply and contactor/STO circuit.",
    ),
    0x1400: ErrorInfo(
        code=0x1400,
        name="G5 Alarm 14.0 — Overcurrent Detected",
        source="Accurax G5 Drive",
        action="Inspect motor U/V/W wiring for shorts and power-cycle drive.",
    ),
    0x1600: ErrorInfo(
        code=0x1600,
        name="G5 Alarm 16.0 — Motor / Drive Overload",
        source="Accurax G5 Drive",
        action="Allow motor/drive to cool, reduce load or accel rate, then reset.",
    ),
    0x2400: ErrorInfo(
        code=0x2400,
        name="G5 Alarm 24.0 — Position Deviation Counter Overflow",
        source="Accurax G5 Drive",
        action="Check mechanical jam, encoder cable, or torque limit.",
    ),
    0x3800: ErrorInfo(
        code=0x3800,
        name="G5 Alarm 38.0 — Drive Prohibition Input (POT/NOT)",
        source="Accurax G5 Drive",
        action="Verify overtravel sensor wiring and polarity on CN1.",
    ),
}


def decode_error_id(error_id: int) -> ErrorInfo | None:
    """Return decoded ``ErrorInfo`` for ``error_id``, or ``None`` if unknown."""
    if error_id <= 0:
        return None
    return OMRON_ERROR_CODES.get(error_id)


def format_fault_banner(axis_error: bool, drive_fault: bool, error_id: int) -> str:
    """Format a concise, actionable fault banner string for the HMI header."""
    if not (axis_error or drive_fault or error_id):
        return "SYSTEM NORMAL — NO ACTIVE FAULTS"

    parts: list[str] = []
    if axis_error:
        parts.append("AXIS ERROR")
    if drive_fault:
        parts.append("G5 DRIVE FAULT")
    if error_id:
        info = decode_error_id(error_id)
        if info is not None:
            parts.append(f"0x{error_id:04X}: {info.name}")
        else:
            parts.append(f"ErrorID 0x{error_id:04X}")

    return " — ".join(parts) + " (Press RESET FAULT)"
