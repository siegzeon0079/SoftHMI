"""Omron NJ301 Motion Control & Accurax G5 Servo Drive error code decoder."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from i18n import G5_SUB_ERROR_ES, OMRON_ERROR_ES, get_language, normalize_language, t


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
    0x543C: ErrorInfo(
        code=0x543C,
        name="Multi-Execution Disabled (Conflicting Motion FB)",
        source="NJ301 Motion Control",
        action="Do not trigger two motion FBs (e.g. Start 3-Wire + Manual Jog) simultaneously; press RESET FAULT.",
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
    0x6456: ErrorInfo(
        code=0x6456,
        name="Illegal Following Error (30-bit Pulse / Deviation Limit)",
        source="NJ301 Motion Control",
        action="Check command vs. actual position tracking, modulo range, and press RESET FAULT.",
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


def decode_error_id(error_id: int, lang: str | None = None) -> ErrorInfo | None:
    """Return decoded ``ErrorInfo`` for ``error_id``, or ``None`` if unknown."""
    if error_id <= 0:
        return None
    info = OMRON_ERROR_CODES.get(error_id)
    if info is None:
        if 0xF000 <= error_id <= 0xF999:
            hi_nib = (error_id >> 4) & 0x0F
            lo_nib = error_id & 0x0F
            if hi_nib <= 9 and lo_nib <= 9:
                return decode_g5_sub_error(error_id, lang=lang)
        return None
    target = normalize_language(lang if lang is not None else get_language())
    if target == "es" and error_id in OMRON_ERROR_ES:
        es_name, es_action = OMRON_ERROR_ES[error_id]
        return ErrorInfo(code=info.code, name=es_name, source=info.source, action=es_action)
    return info


def format_fault_banner(axis_error: bool, drive_fault: bool, error_id: int, lang: str | None = None) -> str:
    """Format a concise, actionable fault banner string for the HMI header."""
    target = normalize_language(lang if lang is not None else get_language())
    if not (axis_error or drive_fault or error_id):
        return t("fault.normal", lang=target)

    parts: list[str] = []
    if axis_error:
        parts.append(t("fault.axis_error", lang=target))
    if drive_fault:
        parts.append(t("fault.drive_fault", lang=target))
    if error_id:
        info = decode_error_id(error_id, lang=target)
        if info is not None:
            parts.append(f"0x{error_id:04X}: {info.name}")
        else:
            parts.append(f"ErrorID 0x{error_id:04X}")

    return " — ".join(parts) + f" {t('fault.press_reset', lang=target)}"


G5_SUB_ERRORS: dict[tuple[int, int], ErrorInfo] = {
    (11, 0): ErrorInfo(0xF011, "G5 Error 11.0 — Control Power Supply Undervoltage", "Accurax G5 Drive", "Check 24 VDC / 200 VAC control power input."),
    (12, 0): ErrorInfo(0xF012, "G5 Error 12.0 — Overvoltage", "Accurax G5 Drive", "Check main AC voltage and regeneration resistor."),
    (13, 0): ErrorInfo(0xF013, "G5 Error 13.0 — Main Power Undervoltage (P-N)", "Accurax G5 Drive", "Check main AC supply and contactor."),
    (13, 1): ErrorInfo(0xF113, "G5 Error 13.1 — Main Power Undervoltage (AC Cutoff)", "Accurax G5 Drive", "Check main AC supply phase loss or momentary dip."),
    (14, 0): ErrorInfo(0xF014, "G5 Error 14.0 — Overcurrent", "Accurax G5 Drive", "Check U/V/W wiring for shorts and cycle power."),
    (14, 1): ErrorInfo(0xF114, "G5 Error 14.1 — IPM Error", "Accurax G5 Drive", "Check motor insulation and drive heatsink."),
    (15, 0): ErrorInfo(0xF015, "G5 Error 15.0 — Servo Drive Overheat", "Accurax G5 Drive", "Improve cabinet cooling and check fan."),
    (16, 0): ErrorInfo(0xF016, "G5 Error 16.0 — Overload (10 s cooldown)", "Accurax G5 Drive", "Reduce load/accel, wait 10 s, then reset."),
    (18, 0): ErrorInfo(0xF018, "G5 Error 18.0 — Regeneration Overload", "Accurax G5 Drive", "Increase decel time or add external regen resistor."),
    (21, 0): ErrorInfo(0xF021, "G5 Error 21.0 — Encoder Comm Disconnection", "Accurax G5 Drive", "Verify CN2 encoder cable R88A-CRKA* seating."),
    (21, 1): ErrorInfo(0xF121, "G5 Error 21.1 — Encoder Comm Error", "Accurax G5 Drive", "Check encoder shield/grounding against EMI."),
    (24, 0): ErrorInfo(0xF024, "G5 Error 24.0 — Position Deviation Counter Overflow", "Accurax G5 Drive", "Check mechanical binding, gains, or torque limit."),
    (27, 1): ErrorInfo(0xF127, "G5 Error 27.1 — Absolute Value Cleared", "Accurax G5 Drive", "Re-run absolute encoder setup and cycle power."),
    (27, 7): ErrorInfo(0xF727, "G5 Error 27.7 — Position Data Initialized (Config/Reset)", "Accurax G5 Drive", "Cycle control power or execute fault reset."),
    (30, 0): ErrorInfo(0xF030, "G5 Error 30.0 — Safety Input Error (STO)", "Accurax G5 Drive", "Check CN8 jumper plug or SF1/SF2 safety relay."),
    (34, 0): ErrorInfo(0xF034, "G5 Error 34.0 — Overrun Limit Error", "Accurax G5 Drive", "Increase 3514 hex overrun limit or check gains."),
    (38, 0): ErrorInfo(0xF038, "G5 Error 38.0 — Drive Prohibition Input Error 1", "Accurax G5 Drive", "Check CN1 POT/NOT wiring or set 3504 hex = 1."),
    (38, 1): ErrorInfo(0xF138, "G5 Error 38.1 — Drive Prohibition Input Error 2", "Accurax G5 Drive", "Check CN1 POT/NOT logic and 3504/3505 hex."),
    (40, 0): ErrorInfo(0xF040, "G5 Error 40.0 — Absolute Encoder System Down", "Accurax G5 Drive", "Replace R88A-BAT01G battery and setup encoder."),
    (83, 1): ErrorInfo(0xF183, "G5 Error 83.1 — EtherCAT State Change Error", "Accurax G5 Drive", "Check EtherCAT master state transitions."),
    (83, 2): ErrorInfo(0xF283, "G5 Error 83.2 — EtherCAT Illegal State Change", "Accurax G5 Drive", "Verify ESM state request from NJ301."),
    (83, 3): ErrorInfo(0xF383, "G5 Error 83.3 — Communications Synchronization Error", "Accurax G5 Drive", "Check EtherCAT cables and DC sync settings."),
    (83, 4): ErrorInfo(0xF483, "G5 Error 83.4 — Synchronization Error", "Accurax G5 Drive", "Check Sync0 interrupt / DC cycle time."),
    (83, 5): ErrorInfo(0xF583, "G5 Error 83.5 — Sync Manager WDT Error", "Accurax G5 Drive", "Check EtherCAT master cyclic task."),
    (87, 0): ErrorInfo(0xF087, "G5 Error 87.0 — Immediate Stop Input Error", "Accurax G5 Drive", "Check CN1 IN1 (STOP) or disable 3400 hex."),
    (88, 0): ErrorInfo(0xF088, "G5 Error 88.0 — Node Address Setting Error", "Accurax G5 Drive", "Set front rotary switches between 00 and 99."),
    (88, 2): ErrorInfo(0xF288, "G5 Error 88.2 — EtherCAT Interruption Error", "Accurax G5 Drive", "Inspect EtherCAT link and RJ45 connectors."),
    (91, 1): ErrorInfo(0xF191, "G5 Error 91.1 — Command Error", "Accurax G5 Drive", "Verify homing method (6098 hex) or mode (6060 hex)."),
    (93, 4): ErrorInfo(0xF493, "G5 Error 93.4 — Function Setting Error", "Accurax G5 Drive", "Check unit version support for selected mode."),
}


def decode_g5_sub_error(code_4001: int, lang: str | None = None) -> ErrorInfo | None:
    """Decode CoE ``4001 hex`` Sub Error Code (upper byte 0xF0..0xF9=Sub, lower byte BCD Main)."""
    val = int(code_4001) & 0xFFFF
    if val == 0:
        return None
    high = (val >> 8) & 0xFF
    low = val & 0xFF
    sub = (high & 0x0F) if 0xF0 <= high <= 0xF9 else high
    hi_nib = (low >> 4) & 0x0F
    lo_nib = low & 0x0F
    main = (hi_nib * 10 + lo_nib) if (hi_nib <= 9 and lo_nib <= 9) else low
    target = normalize_language(lang if lang is not None else get_language())
    if (main, sub) in G5_SUB_ERRORS:
        info = G5_SUB_ERRORS[(main, sub)]
        if target == "es" and (main, sub) in G5_SUB_ERROR_ES:
            es_name, es_action = G5_SUB_ERROR_ES[(main, sub)]
            return ErrorInfo(code=info.code, name=es_name, source=info.source, action=es_action)
        return info
    if main == 0 and sub == 0:
        return None
    return ErrorInfo(
        code=val,
        name=f"G5 Alarm {main}.{sub}",
        source="Accurax G5 Drive",
        action="Consult i576 Section 12-3/12-4 for corrective action.",
    )


def format_g5_alarm_code(code_4001: int) -> str:
    """Format a CoE ``4001 hex`` G5 sub-error code as ``E.Main.Sub`` (or ``Normal`` / hex)."""
    val = int(code_4001) & 0xFFFF
    if val == 0:
        return "Normal"
    high = (val >> 8) & 0xFF
    low = val & 0xFF
    hi_nib = (low >> 4) & 0x0F
    lo_nib = low & 0x0F
    if 0xF0 <= high <= 0xF9 and hi_nib <= 9 and lo_nib <= 9:
        sub = high & 0x0F
        main = hi_nib * 10 + lo_nib
        return f"E.{main}.{sub}"
    return f"0x{val:04X}"


G5_WARNINGS: dict[int, ErrorInfo] = {
    0xA0: ErrorInfo(0xFFA0, "Warning A0 — Overload Warning (>= 85%)", "Accurax G5 Drive", "Reduce load/duty cycle before Error 16.0 trips."),
    0xA1: ErrorInfo(0xFFA1, "Warning A1 — Excessive Regeneration (>= 85%)", "Accurax G5 Drive", "Increase decel time or check regen resistor."),
    0xA2: ErrorInfo(0xFFA2, "Warning A2 — Battery Warning (<= 3.2 V)", "Accurax G5 Drive", "Replace R88A-BAT01G with control power ON, then reset (4107 hex)."),
    0xA3: ErrorInfo(0xFFA3, "Warning A3 — Fan Warning", "Accurax G5 Drive", "Inspect/replace servo drive cooling fan."),
    0xA4: ErrorInfo(0xFFA4, "Warning A4 — Encoder Communications Warning", "Accurax G5 Drive", "Check CN2 cable shielding and routing."),
    0xA5: ErrorInfo(0xFFA5, "Warning A5 — Encoder Overheating (20-bit Inc.)", "Accurax G5 Drive", "Reduce motor ambient temperature / duty cycle."),
    0xA6: ErrorInfo(0xFFA6, "Warning A6 — Vibration Detection Warning", "Accurax G5 Drive", "Lower rigidity (Pn003) or enable notch/adaptive filter."),
    0xA7: ErrorInfo(0xFFA7, "Warning A7 — Life Expectancy Warning", "Accurax G5 Drive", "Schedule capacitor/fan preventive maintenance."),
    0xA8: ErrorInfo(0xFFA8, "Warning A8 — External Encoder Error Warning", "Accurax G5 Drive", "Check CN4 external encoder."),
    0xA9: ErrorInfo(0xFFA9, "Warning A9 — External Encoder Comm Warning", "Accurax G5 Drive", "Check CN4 cable shielding."),
    0xB0: ErrorInfo(0xFFB0, "Warning B0 — Data Setting Warning", "Accurax G5 Drive", "Command argument or SDO value out of range."),
    0xB1: ErrorInfo(0xFFB1, "Warning B1 — Command Warning", "Accurax G5 Drive", "Command preconditions not met (e.g. Servo ON or mode unset)."),
    0xB2: ErrorInfo(0xFFB2, "Warning B2 — EtherCAT Communications Warning", "Accurax G5 Drive", "Check EtherCAT frame timing and cable integrity."),
}


def decode_g5_warning(code_603f: int) -> ErrorInfo | None:
    """Decode CoE ``603F hex`` warning (``0xFFA0..0xFFB2``) or raw ``0xA0..0xB2``."""
    val = int(code_603f) & 0xFFFF
    if 0xFFA0 <= val <= 0xFFB2:
        return G5_WARNINGS.get(val & 0xFF)
    if 0xA0 <= val <= 0xB2:
        return G5_WARNINGS.get(val)
    return None


AL_STATUS_CODES: dict[int, ErrorInfo] = {
    0x0011: ErrorInfo(0x0011, "AL 0x0011 — Illegal State Transition Request", "EtherCAT ESM", "Check master ESM state request."),
    0x0012: ErrorInfo(0x0012, "AL 0x0012 — Error State Transition Request", "EtherCAT ESM", "Check master ESM state request."),
    0x0013: ErrorInfo(0x0013, "AL 0x0013 — Bootstrap State Request", "EtherCAT ESM", "Do not request Bootstrap mode on G5."),
    0x0014: ErrorInfo(0x0014, "AL 0x0014 — Slave Unit Verification Error", "EtherCAT ESM", "Verify SII EEPROM contents and cycle power."),
    0x0016: ErrorInfo(0x0016, "AL 0x0016 — Mailbox Setting Error", "EtherCAT ESM", "Check Sync Manager mailbox configuration."),
    0x001A: ErrorInfo(0x001A, "AL 0x001A — Communications / Sync Error", "EtherCAT ESM", "Check DC Sync0 and 2200 hex error count."),
    0x001B: ErrorInfo(0x001B, "AL 0x001B — Sync Manager Watchdog Timeout", "EtherCAT ESM", "Check cyclic PDO transmission from NJ301."),
    0x001D: ErrorInfo(0x001D, "AL 0x001D — Invalid Output Configuration", "EtherCAT ESM", "Verify RxPDO mapping in Sysmac Studio."),
    0x001E: ErrorInfo(0x001E, "AL 0x001E — Invalid Input Configuration", "EtherCAT ESM", "Verify TxPDO mapping in Sysmac Studio."),
    0x0024: ErrorInfo(0x0024, "AL 0x0024 — Invalid Sync Manager Configuration", "EtherCAT ESM", "Check Sync Manager PDO assignments."),
    0x0028: ErrorInfo(0x0028, "AL 0x0028 — Synchronization Not Supported", "EtherCAT ESM", "Check DC mode settings."),
    0x002D: ErrorInfo(0x002D, "AL 0x002D — No Sync0 Signal", "EtherCAT ESM", "Verify DC cycle (250 us / 500 us / 1 / 2 / 4 ms)."),
    0x0030: ErrorInfo(0x0030, "AL 0x0030 — Invalid DC Sync Configuration", "EtherCAT ESM", "Verify DC Sync0/Sync1 timing."),
}


def decode_al_status(code: int) -> ErrorInfo | None:
    """Decode an EtherCAT AL Status Code (i576 Section 12-4-2)."""
    return AL_STATUS_CODES.get(int(code) & 0xFFFF)


def decode_sysmac_error_status(val: int) -> dict[str, Any]:
    """Decode CoE ``2002:01 hex`` Sysmac Error Status (U32)."""
    raw = int(val) & 0xFFFFFFFF
    return {
        "raw": raw,
        "raw_hex": f"0x{raw:08X}",
        "active": raw != 0,
        "summary": "Normal" if raw == 0 else f"Sysmac Error Active (0x{raw:08X})",
    }
