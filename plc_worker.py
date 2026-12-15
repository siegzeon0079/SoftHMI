"""PLC communication worker and motion simulator for Omron NJ301-1100.

Supports two EtherNet/IP CIP tag profiles:
1. ``Test Ladder (Section0)`` — matches the user's Sysmac Studio v1.30
   Section0 test ladder variable names (``mc_en``, ``startpg``, ``Lock1``,
   ``pwr_Status``, ``Pwr_Bsy``, ``Hm_D``, ``mv_D``, etc.) plus HMI extension tags.
2. ``Standard (HMI_*)`` — structured ``HMI_Cmd_*`` / ``HMI_Param_*`` /
   ``HMI_Act_*`` / ``HMI_Sts_*`` naming.
"""

from __future__ import annotations

import logging
import math
import queue
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QThread, Signal

from axis_manager import SHARED_STATION_TAG_KEYS, default_axis_config, resolve_axis_tags
from drive_scanner import DriveScanResult, build_scan_result
from error_codes import format_fault_banner
from g5_catalog import (
    G5_MAGIC_ABS_ENC_SETUP,
    G5_MAGIC_CLEAR_HISTORY,
    G5_MAGIC_CONFIG_APPLY,
    G5_MAGIC_ERROR_RESET,
    G5_MAGIC_RESTORE_DEFAULTS,
    G5_MAGIC_SAVE_EEPROM,
    G5_VENDOR_ID,
    G5Capabilities,
    coe_byte_size,
    decode_unit_version,
    lookup_drive_by_model,
    validate_homing_method,
    validate_mode_for_version,
    validate_sdo_write,
)
from g5_decoders import DiagHistoryEntry, decode_diag_history_entry
from unit_scaler import DEFAULT_PULSES_PER_REV, MAX_MOTOR_RPM

log = logging.getLogger("softhmi.plc")
cmd_log = logging.getLogger("softhmi.cmd")

TAG_PROFILES: dict[str, dict[str, str]] = {
    "Test Ladder (Section0)": {
        # HMI -> PLC Commands & Parameters
        "cmd_mc_en": "mc_en",
        "cmd_start_pg": "startpg",
        "cmd_servo_on": "HMI_Cmd_ServoOn",
        "cmd_reset": "HMI_Cmd_Reset",
        "cmd_home": "HMI_Cmd_Home",
        "cmd_stop": "HMI_Cmd_Stop",
        "cmd_jog_fwd": "HMI_Cmd_JogFwd",
        "cmd_jog_rev": "HMI_Cmd_JogRev",
        "cmd_move_rel": "HMI_Cmd_MoveRel",
        "cmd_move_abs": "HMI_Cmd_MoveAbs",
        "param_target_pos": "HMI_Param_TargetPos",
        "param_target_vel": "HMI_Param_TargetVel",
        "param_accel": "HMI_Param_Accel",
        "param_decel": "HMI_Param_Decel",
        "param_jerk": "HMI_Param_Jerk",
        "heartbeat": "HMI_Heartbeat",
        # PLC -> HMI Core Telemetry & Interlocks
        "act_pos": "HMI_Act_Pos",
        "act_vel": "HMI_Act_Vel",
        "act_torque": "HMI_Act_Torque",
        "sts_drv_ready": "HMI_Sts_DrvReady",
        "sts_plc_run": "HMI_Sts_PLCRun",
        "sts_ecat_ok": "HMI_Sts_ECATOk",
        "sts_drv_main_pwr": "HMI_Sts_DrvMainPwr",
        "sts_drv_pot": "HMI_Sts_DrvPOT",
        "sts_drv_not": "HMI_Sts_DrvNOT",
        "sts_lock1": "Lock1",
        "sts_servo_on": "pwr_Status",
        "sts_homed": "pwr_homed",
        "sts_busy": "HMI_Sts_Busy",
        "sts_axis_error": "HMI_Sts_AxisError",
        "sts_drive_fault": "HMI_Sts_DriveFault",
        "sts_error_id": "HMI_Sts_ErrorID",
        "sts_wd_trip": "HMI_Sts_WdTrip",
        "sts_travel_blocked": "HMI_Sts_TravelBlocked",
        # PLC -> HMI Function Block Diagnostics (Section0)
        "fb_pwr_busy": "Pwr_Bsy",
        "fb_pwr_err": "Pwr_Err",
        "fb_pwr_errid": "Pwr_ErrID",
        "fb_hm_done": "Hm_D",
        "fb_hm_busy": "Hm_bsy",
        "fb_hm_ca": "Hm_Ca",
        "fb_hm_err": "Hm_Err",
        "fb_hm_errid": "Hm_ErrID",
        "fb_mv_done": "mv_D",
        "fb_mv_busy": "mv_Bsy",
        "fb_mv_actv": "mv_Actv",
        "fb_mv_ca": "mv_Ca",
        "fb_mv_err": "mv_Err",
        "fb_mv_errid": "mv_ErrID",
    },
    "Standard (HMI_*)": {
        # HMI -> PLC Commands & Parameters
        "cmd_mc_en": "HMI_Cmd_MCEnable",
        "cmd_start_pg": "HMI_Cmd_StartPg",
        "cmd_servo_on": "HMI_Cmd_ServoOn",
        "cmd_reset": "HMI_Cmd_Reset",
        "cmd_home": "HMI_Cmd_Home",
        "cmd_stop": "HMI_Cmd_Stop",
        "cmd_jog_fwd": "HMI_Cmd_JogFwd",
        "cmd_jog_rev": "HMI_Cmd_JogRev",
        "cmd_move_rel": "HMI_Cmd_MoveRel",
        "cmd_move_abs": "HMI_Cmd_MoveAbs",
        "param_target_pos": "HMI_Param_TargetPos",
        "param_target_vel": "HMI_Param_TargetVel",
        "param_accel": "HMI_Param_Accel",
        "param_decel": "HMI_Param_Decel",
        "param_jerk": "HMI_Param_Jerk",
        "heartbeat": "HMI_Heartbeat",
        # PLC -> HMI Core Telemetry & Interlocks
        "act_pos": "HMI_Act_Pos",
        "act_vel": "HMI_Act_Vel",
        "act_torque": "HMI_Act_Torque",
        "sts_drv_ready": "HMI_Sts_DrvReady",
        "sts_plc_run": "HMI_Sts_PLCRun",
        "sts_ecat_ok": "HMI_Sts_ECATOk",
        "sts_drv_main_pwr": "HMI_Sts_DrvMainPwr",
        "sts_drv_pot": "HMI_Sts_DrvPOT",
        "sts_drv_not": "HMI_Sts_DrvNOT",
        "sts_lock1": "HMI_Sts_Lock1",
        "sts_servo_on": "HMI_Sts_ServoOn",
        "sts_homed": "HMI_Sts_Homed",
        "sts_busy": "HMI_Sts_Busy",
        "sts_axis_error": "HMI_Sts_AxisError",
        "sts_drive_fault": "HMI_Sts_DriveFault",
        "sts_error_id": "HMI_Sts_ErrorID",
        "sts_wd_trip": "HMI_Sts_WdTrip",
        "sts_travel_blocked": "HMI_Sts_TravelBlocked",
        # PLC -> HMI Function Block Diagnostics
        "fb_pwr_busy": "HMI_Sts_PwrBusy",
        "fb_pwr_err": "HMI_Sts_PwrErr",
        "fb_pwr_errid": "HMI_Sts_PwrErrID",
        "fb_hm_done": "HMI_Sts_HomeDone",
        "fb_hm_busy": "HMI_Sts_HomeBusy",
        "fb_hm_ca": "HMI_Sts_HomeAborted",
        "fb_hm_err": "HMI_Sts_HomeErr",
        "fb_hm_errid": "HMI_Sts_HomeErrID",
        "fb_mv_done": "HMI_Sts_MoveDone",
        "fb_mv_busy": "HMI_Sts_MoveBusy",
        "fb_mv_actv": "HMI_Sts_MoveActive",
        "fb_mv_ca": "HMI_Sts_MoveAborted",
        "fb_mv_err": "HMI_Sts_MoveErr",
        "fb_mv_errid": "HMI_Sts_MoveErrID",
    },
}

DEFAULT_TAG_PROFILE = "Test Ladder (Section0)"
TAGS: dict[str, str] = TAG_PROFILES["Standard (HMI_*)"]

CORE_READ_KEYS = (
    "act_pos",
    "act_vel",
    "act_torque",
    "sts_servo_on",
    "sts_homed",
    "sts_busy",
    "sts_axis_error",
    "sts_drive_fault",
    "sts_error_id",
)

OPTIONAL_READ_KEYS = (
    "sts_wd_trip",
    "cmd_mc_en",
    "cmd_start_pg",
    "sts_drv_ready",
    "sts_plc_run",
    "sts_ecat_ok",
    "sts_drv_main_pwr",
    "sts_drv_pot",
    "sts_drv_not",
    "sts_lock1",
    "fb_pwr_busy",
    "fb_pwr_err",
    "fb_pwr_errid",
    "fb_hm_done",
    "fb_hm_busy",
    "fb_hm_ca",
    "fb_hm_err",
    "fb_hm_errid",
    "fb_mv_done",
    "fb_mv_busy",
    "fb_mv_actv",
    "fb_mv_ca",
    "fb_mv_err",
    "fb_mv_errid",
)

FAST_OPTIONAL_READ_KEYS = tuple(k for k in OPTIONAL_READ_KEYS if not k.startswith("fb_"))
SLOW_DIAG_READ_KEYS = tuple(k for k in OPTIONAL_READ_KEYS if k.startswith("fb_"))
TOGGLE_VERIFY_KEYS = ("cmd_mc_en", "cmd_start_pg")
MOMENTARY_CMD_KEYS = (
    "cmd_jog_fwd",
    "cmd_jog_rev",
    "cmd_move_rel",
    "cmd_move_abs",
    "cmd_home",
    "cmd_stop",
    "cmd_reset",
)
SAFETY_CRITICAL_READ_KEYS = (
    "sts_wd_trip",
    "sts_drv_ready",
    "sts_plc_run",
    "sts_ecat_ok",
    "sts_drv_main_pwr",
    "sts_drv_pot",
    "sts_drv_not",
    "sts_lock1",
    "cmd_mc_en",
    "cmd_start_pg",
)
MAX_RESET_RETRIES = 3
MAX_HEARTBEAT_FAILS = 3

# Optional CoE SDO mailbox tags (only used on-demand by Drive Parameters -> Read Live)
SDO_MAILBOX_TAGS: dict[str, str] = {
    "node_adr": "HMI_SDO_NodeAdr",
    "index": "HMI_SDO_Index",
    "subindex": "HMI_SDO_SubIndex",
    "read_req": "HMI_SDO_ReadReq",
    "done": "HMI_SDO_Done",
    "err": "HMI_SDO_Err",
    "data": "HMI_SDO_Data",
}
SDO_STR_DATA_TAG = "HMI_SDO_StrData"
SDO_WRITE_MAILBOX_TAGS: dict[str, str] = {
    "node_adr": "HMI_SDO_NodeAdr",
    "index": "HMI_SDO_Index",
    "subindex": "HMI_SDO_SubIndex",
    "data": "HMI_SDO_WriteData",
    "size": "HMI_SDO_WriteSize",
    "write_req": "HMI_SDO_WriteReq",
    "done": "HMI_SDO_WriteDone",
    "err": "HMI_SDO_WriteErr",
}

ESTOP_STATUS_TAG = "HMI_Sts_EStop"
FOLLOW_ERR_TAG = "HMI_Act_FollowErr"

VERIFIED_PARAM_KEYS: tuple[str, ...] = (
    "param_target_pos",
    "param_target_vel",
    "param_accel",
    "param_decel",
    "param_jerk",
)


def _cip_to_int(val: Any) -> int:
    """Convert a CIP value (including little-endian ``bytes`` for IEC ``WORD``) to ``int``."""
    if val is None or isinstance(val, bool):
        return int(val) if isinstance(val, bool) else 0
    if isinstance(val, (bytes, bytearray)):
        return int.from_bytes(val, byteorder="little", signed=False)
    if isinstance(val, str):
        try:
            return int(val.strip(), 0)
        except ValueError:
            return 0
    try:
        return int(val)
    except (TypeError, ValueError):
        return 0


def _infer_iec_type(value: Any) -> str:
    """Infer an IEC 61131-3 type label from a Python value (bool before int!)."""
    if isinstance(value, bool):
        return "BOOL"
    if isinstance(value, int):
        return "DINT"
    if isinstance(value, float):
        return "LREAL"
    if isinstance(value, str):
        return "STRING"
    return ""


def _param_values_match(written: Any, actual: Any, tol: float = 1e-3) -> bool:
    """Compare written parameter against PLC readback within numeric tolerance."""
    if written is None or actual is None:
        return False
    try:
        return abs(float(written) - float(actual)) <= tol
    except (TypeError, ValueError):
        return str(written).strip() == str(actual).strip()


@dataclass(slots=True)
class TelemetrySnapshot:
    """Immutable-style snapshot emitted every 100 ms to the Qt UI thread."""

    timestamp: float
    actual_pos: float
    actual_vel: float
    actual_torque: float
    servo_on: bool
    homed: bool
    busy: bool
    axis_error: bool
    drive_fault: bool
    error_id: int
    fault_message: str
    poll_ms: float
    # Section0 Interlocks & Function Block Diagnostics
    mc_en: bool = True
    startpg: bool = False
    drv_ready: bool = True
    plc_run: bool = True
    ecat_ok: bool = True
    drv_main_pwr: bool = True
    drv_pot: bool = False
    drv_not: bool = False
    lock1: bool = False
    pwr_busy: bool = False
    pwr_err: bool = False
    pwr_err_id: int = 0
    home_done: bool = False
    home_busy: bool = False
    home_aborted: bool = False
    home_err: bool = False
    home_err_id: int = 0
    move_done: bool = False
    move_busy: bool = False
    move_active: bool = False
    move_aborted: bool = False
    move_err: bool = False
    move_err_id: int = 0
    wd_trip: bool = False
    estop_active: bool = False
    sto_active: bool = False
    active_warning: int = 0
    cia402_mode: int = 8
    torque_limit_active: bool = False
    follow_err: float = 0.0
    custom_values: dict[str, Any] = field(default_factory=dict)
    axis_id: str = "MC_Axis000"
    all_axes_status: dict[str, dict[str, Any]] = field(default_factory=dict)


class MotionSimulator:
    """Realistic pure-Python axis simulator matching Section0 ladder interlocks."""

    SOFT_LIMIT_UNITS = 5_000_000.0
    WATCHDOG_TIMEOUT_S = 1.0

    def __init__(self, tags: dict[str, str] | None = None) -> None:
        self.t = tags or TAG_PROFILES[DEFAULT_TAG_PROFILE]
        self.tags: dict[str, Any] = {
            self.t["cmd_mc_en"]: True,
            self.t["cmd_start_pg"]: False,
            self.t["cmd_servo_on"]: False,
            self.t["cmd_reset"]: False,
            self.t["cmd_home"]: False,
            self.t["cmd_stop"]: False,
            self.t["cmd_jog_fwd"]: False,
            self.t["cmd_jog_rev"]: False,
            self.t["cmd_move_rel"]: False,
            self.t["cmd_move_abs"]: False,
            self.t["param_target_pos"]: 500_000.0,
            self.t["param_target_vel"]: 500_000.0,
            self.t["param_accel"]: 500.0,
            self.t["param_decel"]: 500.0,
            self.t["param_jerk"]: 0.0,
            self.t["heartbeat"]: 0,
            self.t["sts_wd_trip"]: False,
            self.t["sts_travel_blocked"]: False,
            ESTOP_STATUS_TAG: False,
            self.t["act_pos"]: 0.0,
            self.t["act_vel"]: 0.0,
            self.t["act_torque"]: 0.0,
            self.t["sts_drv_ready"]: True,
            self.t["sts_plc_run"]: True,
            self.t["sts_ecat_ok"]: True,
            self.t["sts_drv_main_pwr"]: True,
            self.t["sts_drv_pot"]: False,
            self.t["sts_drv_not"]: False,
            self.t["sts_lock1"]: False,
            self.t["sts_servo_on"]: False,
            self.t["sts_homed"]: False,
            self.t["sts_busy"]: False,
            self.t["sts_axis_error"]: False,
            self.t["sts_drive_fault"]: False,
            self.t["sts_error_id"]: 0,
            self.t["fb_pwr_busy"]: False,
            self.t["fb_pwr_err"]: False,
            self.t["fb_pwr_errid"]: 0,
            self.t["fb_hm_done"]: False,
            self.t["fb_hm_busy"]: False,
            self.t["fb_hm_ca"]: False,
            self.t["fb_hm_err"]: False,
            self.t["fb_hm_errid"]: 0,
            self.t["fb_mv_done"]: False,
            self.t["fb_mv_busy"]: False,
            self.t["fb_mv_actv"]: False,
            self.t["fb_mv_ca"]: False,
            self.t["fb_mv_err"]: False,
            self.t["fb_mv_errid"]: 0,
        }
        self._last_move_rel = False
        self._last_move_abs = False
        self._last_home = False
        self._move_remaining = 0.0
        self._move_active = False
        self._move_done = False
        self._move_aborted = False
        self._homing_active = False
        self._home_done = False
        self._home_aborted = False
        self._stopping = False
        self._prev_vel = 0.0
        self._wd_last_hb: Any = 0
        self._wd_age = 0.0
        self._wd_armed = False
        self.write_readback_overrides: dict[str, Any] = {}
        self._sdo_store: dict[tuple[int, int], Any] = {
            (0x3000, 0): 1,       # Pn000: Rotation direction
            (0x3002, 0): 0,       # Pn002: Auto-tuning mode
            (0x3003, 0): 12,      # Pn003: Rigidity
            (0x3004, 0): 72,      # Pn004: Inertia ratio
            (0x3100, 0): 39,      # Pn100: Pos loop gain 1
            (0x3101, 0): 22,      # Pn101: Speed loop gain 1
            (0x3102, 0): 25,      # Pn102: Speed loop int time 1
            (0x3104, 0): 1.03,    # Pn104: Torque filter 1
            (0x3200, 0): 0,       # Adaptive filter
            (0x3201, 0): 5000,    # Notch 1 freq
            (0x3202, 0): 2,       # Notch 1 width
            (0x3203, 0): 0,       # Notch 1 depth
            (0x3204, 0): 5000,    # Notch 2 freq
            (0x3205, 0): 2,       # Notch 2 width
            (0x3206, 0): 0,       # Notch 2 depth
            (0x3214, 0): 0,       # Damping freq 1
            (0x3215, 0): 0,       # Damping filter 1
            (0x3607, 0): 0,       # Torque offset
            (0x3608, 0): 0,       # Fwd friction offset
            (0x3609, 0): 0,       # Rev friction offset
            (0x3623, 0): 0,       # Disturbance gain
            (0x3624, 0): 53,      # Disturbance filter
            (0x371E, 0): 300,     # Pn730: Pos torque limit
            (0x371F, 0): 300,     # Pn731: Neg torque limit
            (0x3727, 0): 2097152, # Pn739: Encoder res
            (0x6072, 0): 3000,    # CiA-402 Max Torque (0.1%)
            (0x1018, 1): G5_VENDOR_ID,
            (0x1018, 2): 0x00000006,
            (0x1018, 3): 0x00020001,
            (0x1018, 4): 0x20260001,
            (0x1008, 0): "R88D-KN02H-ECT",
            (0x100A, 0): "V2.10",
            (0x6060, 0): 8,
            (0x6061, 0): 8,
            (0x6098, 0): 35,
            (0x6099, 1): 10000,
            (0x6099, 2): 2000,
            (0x60E0, 0): 3000,
            (0x60E1, 0): 3000,
            (0x3521, 0): 4,
            (0x3522, 0): 300,
            (0x3525, 0): 300,
            (0x3526, 0): 300,
            (0x607D, 1): -5000000,
            (0x607D, 2): 5000000,
            (0x3801, 0): 3,
            (0x3704, 0): 0,
            (0x3705, 0): 0,
            (0x3706, 0): 0,
            (0x60B8, 0): 0,
            (0x60B9, 0): 0,
            (0x60BA, 0): 0,
            (0x60BB, 0): 0,
            (0x60BC, 0): 0,
            (0x60BD, 0): 0,
            (0x3758, 0): 0,
        }
        self._default_sdo_store: dict[tuple[int, int], Any] = dict(self._sdo_store)
        self._eeprom_sdo_store: dict[tuple[int, int], Any] = dict(self._sdo_store)
        self._active_warning: int = 0
        self._diag_history: list[int] = []
        self._unit_capabilities: G5Capabilities = decode_unit_version(0x00020001, 0x20260001).capabilities
        self._torque_limited: bool = False
        self._follow_err: float = 0.0

    def set_unit_version(self, revision_u32: int, serial_u32: int = 0) -> None:
        """Set simulated drive Unit Version capabilities (e.g. Ver. 2.0 vs 2.1)."""
        self._unit_capabilities = decode_unit_version(revision_u32, serial_u32).capabilities

    def trigger_touch_probe(self, probe: int = 1, edge: str = "pos") -> int:
        """Simulate a Touch Probe 1/2 latch capture at the current position."""
        pos = int(round(float(self.tags.get(self.t["act_pos"], 0.0))))
        status = int(self._sdo_store.get((0x60B9, 0), 0) or 0)
        if int(probe) == 2:
            if edge == "neg":
                self._sdo_store[(0x60BD, 0)] = pos
                status |= 0x0400
            else:
                self._sdo_store[(0x60BC, 0)] = pos
                status |= 0x0200
        else:
            if edge == "neg":
                self._sdo_store[(0x60BB, 0)] = pos
                status |= 0x0004
            else:
                self._sdo_store[(0x60BA, 0)] = pos
                status |= 0x0002
        self._sdo_store[(0x60B9, 0)] = status
        return pos

    def seed_sdo_values(self, values: dict[tuple[int, int], Any]) -> None:
        """Seed simulated CoE SDO parameter dictionary (e.g., from a loaded .smc2)."""
        for k, v in values.items():
            if isinstance(k, tuple) and len(k) == 2:
                self._sdo_store[(int(k[0]), int(k[1]))] = v

    def read_sdo(self, index: int, subindex: int = 0) -> tuple[bool, Any, str]:
        """Return ``(ok, value, error_msg)`` for a simulated CoE SDO read."""
        idx = int(index)
        sub = int(subindex)
        if idx == 0x603F and sub == 0:
            if self._active_warning:
                return (True, f"0x{self._active_warning:04X}", "")
            err_id = int(self.tags.get(self.t["sts_error_id"], 0) or 0)
            return (True, f"0x{err_id:04X}", "")
        if idx == 0x6041 and sub == 0:
            svon = bool(self.tags.get(self.t["sts_servo_on"], False))
            rdy = bool(self.tags.get(self.t["sts_drv_ready"], False))
            flt = bool(self.tags.get(self.t["sts_drive_fault"], False))
            wrn = self._active_warning != 0
            sw = (
                0x0021
                | (0x0002 if rdy else 0)
                | (0x0004 if svon else 0)
                | (0x0008 if flt else 0)
                | (0x0080 if wrn else 0)
            )
            return (True, f"0x{sw:04X}", "")
        if idx == 0x4000 and sub == 0:
            pos = float(self.tags.get(self.t["act_pos"], 0.0) or 0.0)
            vel = float(self.tags.get(self.t["act_vel"], 0.0) or 0.0)
            trq = float(self.tags.get(self.t["act_torque"], 0.0) or 0.0)
            homed = bool(self.tags.get(self.t["sts_homed"], False))
            busy = bool(self.tags.get(self.t["sts_busy"], False))
            rdy = bool(self.tags.get(self.t["sts_drv_ready"], False))
            sw1 = (
                (0x0001 if (homed and abs(pos) < 50.0) else 0)
                | (0x0002 if not busy else 0)
                | (0x0004 if abs(vel) < 10.0 else 0)
                | (0x0008 if (self._torque_limited or abs(trq) >= 295.0) else 0)
                | (0x0200 if rdy else 0)
            )
            return (True, sw1, "")
        if idx == 0x4001 and sub == 0:
            if bool(self.tags.get(ESTOP_STATUS_TAG, False)):
                return (True, 0xF030, "")
            err_id = int(self.tags.get(self.t["sts_error_id"], 0) or 0)
            if err_id == 0:
                return (True, 0, "")
            if 0xF000 <= err_id <= 0xF999:
                return (True, err_id, "")
            return (True, 0xF000 | ((err_id >> 8) & 0xFF) if err_id >= 0x100 else (0xF000 | (err_id & 0xFF)), "")
        if idx == 0x60FD and sub == 0:
            pos = float(self.tags.get(self.t["act_pos"], 0.0) or 0.0)
            homed = bool(self.tags.get(self.t["sts_homed"], False))
            svon = bool(self.tags.get(self.t["sts_servo_on"], False))
            estop = bool(self.tags.get(ESTOP_STATUS_TAG, False))
            pot = bool(self.tags.get(self.t["sts_drv_pot"], False))
            not_in = bool(self.tags.get(self.t["sts_drv_not"], False))
            din = (
                (0x00000001 if not_in else 0)
                | (0x00000002 if pot else 0)
                | (0x00000004 if (homed and abs(pos) < 50.0) else 0)
                | (0x04000000 if not svon else 0)
                | (0x08000000 if not estop else 0)
                | (0x10000000 if not estop else 0)
                | (0x20000000 if estop else 0)
            )
            return (True, din, "")
        if idx == 0x2002 and sub == 1:
            err_id = int(self.tags.get(self.t["sts_error_id"], 0) or 0)
            if err_id:
                return (True, 0x00010000 | (err_id & 0xFFFF), "")
            if self._active_warning:
                return (True, 0x00000001, "")
            return (True, 0, "")
        if idx == 0x10F3:
            if sub == 1:
                return (True, 14, "")
            if sub == 2:
                return (True, (0x06 + len(self._diag_history) - 1) if self._diag_history else 0, "")
            if 0x06 <= sub <= 0x13:
                slot_idx = sub - 0x06
                val = self._diag_history[slot_idx] if slot_idx < len(self._diag_history) else 0
                return (True, val, "")
        if idx == 0x6064 and sub == 0:
            return (True, int(round(float(self.tags.get(self.t["act_pos"], 0.0)))), "")
        if idx == 0x606C and sub == 0:
            return (True, int(round(float(self.tags.get(self.t["act_vel"], 0.0)))), "")
        if idx == 0x6077 and sub == 0:
            return (True, int(round(float(self.tags.get(self.t["act_torque"], 0.0)) * 10.0)), "")
        if idx == 0x60F4 and sub == 0:
            return (True, int(round(self._follow_err)), "")
        if (idx, sub) in self._sdo_store:
            return (True, self._sdo_store[(idx, sub)], "")
        return (False, None, f"CoE 0x{idx:04X}:{sub:02X} not simulated")

    def write_sdo(self, index: int, subindex: int, value: int) -> tuple[bool, Any, str]:
        """Validate and apply a simulated CoE SDO write (including magic commands)."""
        idx = int(index)
        sub = int(subindex)
        val = int(value)
        servo_on = bool(self.tags.get(self.t["sts_servo_on"], False))
        err_id = int(self.tags.get(self.t["sts_error_id"], 0) or 0)
        uv_error = err_id in (0x0011, 0x1100, 0xFF11)
        ok, err_msg = validate_sdo_write(
            idx, sub, val, servo_on=servo_on, uv_error=uv_error, esm_state="OP"
        )
        if not ok:
            return (False, None, err_msg)
        if (idx, sub) == (0x1010, 1) and val == G5_MAGIC_SAVE_EEPROM:
            self._eeprom_sdo_store = dict(self._sdo_store)
            return (True, val, "Saved parameters to EEPROM")
        if (idx, sub) == (0x1011, 1) and val == G5_MAGIC_RESTORE_DEFAULTS:
            self._sdo_store = dict(self._default_sdo_store)
            self._eeprom_sdo_store = dict(self._default_sdo_store)
            return (True, val, "Factory default parameters restored")
        if (idx, sub) == (0x4100, 0) and val == G5_MAGIC_CONFIG_APPLY:
            self.tags[self.t["cmd_servo_on"]] = False
            self.tags[self.t["sts_servo_on"]] = False
            self.inject_fault(0x2707, drive_fault=True)
            return (True, val, "Config applied (Error 27.7 — reset/power-cycle required)")
        if (idx, sub) == (0x4102, 0) and val == G5_MAGIC_ABS_ENC_SETUP:
            self.tags[self.t["act_pos"]] = 0.0
            self.tags[self.t["sts_homed"]] = False
            self.inject_fault(0x2707, drive_fault=True)
            return (True, val, "Absolute encoder setup complete (Error 27.7 — cycle control power OFF/ON)")
        if (idx, sub) == (0x2100, 0) and val == G5_MAGIC_CLEAR_HISTORY:
            self._diag_history.clear()
            return (True, val, "Diagnosis history cleared")
        if (idx, sub) == (0x4107, 0) and val == G5_MAGIC_ERROR_RESET:
            self.tags[self.t["sts_axis_error"]] = False
            self.tags[self.t["sts_drive_fault"]] = False
            self.tags[self.t["sts_error_id"]] = 0
            self._active_warning = 0
            return (True, val, "Drive errors and warnings reset")
        if (idx, sub) == (0x6060, 0):
            if servo_on:
                return (False, None, "Turn Servo OFF before changing Mode of Operation (6060 hex).")
            ok_m, msg_m = validate_mode_for_version(val, self._unit_capabilities)
            if not ok_m:
                return (False, None, msg_m)
            self._sdo_store[(0x6060, 0)] = val
            self._sdo_store[(0x6061, 0)] = val
            return (True, val, "")
        if (idx, sub) == (0x6098, 0):
            ok_h, msg_h = validate_homing_method(val)
            if not ok_h:
                self.inject_fault(0xF191, drive_fault=True)
                return (False, None, msg_h)
        self._sdo_store[(idx, sub)] = val
        return (True, val, "")

    def write(self, tag_name: str, value: Any) -> None:
        """Apply an HMI write to the simulated PLC tag table."""
        if tag_name in self.write_readback_overrides:
            self.tags[tag_name] = self.write_readback_overrides[tag_name]
        else:
            self.tags[tag_name] = value

    def _push_diag_history(self, code: int) -> None:
        self._diag_history.append(int(code) & 0xFFFFFFFF)
        if len(self._diag_history) > 14:
            self._diag_history = self._diag_history[-14:]

    def inject_warning(self, warning_code: int) -> None:
        """Inject a simulated Accurax G5 warning (e.g. ``0xFFA0``)."""
        code = int(warning_code) & 0xFFFF
        if code < 0xFF00:
            code = 0xFF00 | (code & 0xFF)
        self._active_warning = code
        self._push_diag_history(code)

    def inject_fault(self, error_id: int, drive_fault: bool = False) -> None:
        """Inject a simulated axis or G5 drive fault for offline training."""
        eid = int(error_id)
        self.tags[self.t["sts_axis_error"]] = True
        self.tags[self.t["sts_drive_fault"]] = drive_fault
        self.tags[self.t["sts_error_id"]] = eid
        self._move_active = False
        self._homing_active = False
        if eid:
            hist_code = eid if 0xF000 <= eid <= 0xF999 else (0xF000 | ((eid >> 8) & 0xFF) if eid >= 0x100 else (0xF000 | (eid & 0xFF)))
            self._push_diag_history(hist_code)

    def set_drv_ready(self, ready: bool) -> None:
        """Simulate G5 EtherCAT drive ready status changing."""
        self.tags[self.t["sts_drv_ready"]] = bool(ready)

    def set_ecat_ok(self, ok: bool) -> None:
        """Simulate EtherCAT link loss/recovery between NJ301 and G5 drive."""
        self.tags[self.t["sts_ecat_ok"]] = bool(ok)
        if not ok:
            self.tags[self.t["sts_drv_ready"]] = False
            self.tags[self.t["sts_axis_error"]] = True
            self.tags[self.t["sts_drive_fault"]] = True
            self.tags[self.t["sts_error_id"]] = 0x6420
            self._move_active = False
            self._homing_active = False
        else:
            self.tags[self.t["sts_drv_ready"]] = True

    def set_estop(self, active: bool) -> None:
        """Simulate hardwired E-Stop circuit open/closed."""
        flag = bool(active)
        self.tags[ESTOP_STATUS_TAG] = flag
        if flag:
            self._move_active = False
            self._homing_active = False
            self._move_remaining = 0.0
            for key in ("cmd_jog_fwd", "cmd_jog_rev", "cmd_move_rel", "cmd_move_abs", "cmd_home"):
                self.tags[self.t[key]] = False
            self._push_diag_history(0xF030)

    def read_all(self) -> dict[str, Any]:
        """Return a shallow copy of current simulated PLC tags."""
        return dict(self.tags)

    def step(self, dt: float) -> None:
        """Advance simulated servo physics by ``dt`` seconds."""
        dt = max(0.005, min(dt, 0.5))

        # PLC watchdog (mirrors HMI_Interface.st section 8): stale heartbeat -> stop + clear commands
        hb = self.tags[self.t["heartbeat"]]
        if hb != self._wd_last_hb:
            self._wd_last_hb = hb
            self._wd_age = 0.0
            self._wd_armed = True
        else:
            self._wd_age += dt
        wd_trip = self._wd_armed and self._wd_age > self.WATCHDOG_TIMEOUT_S
        self.tags[self.t["sts_wd_trip"]] = wd_trip
        estop = bool(self.tags.get(ESTOP_STATUS_TAG, False))
        if wd_trip or estop:
            for key in ("cmd_jog_fwd", "cmd_jog_rev", "cmd_move_rel", "cmd_move_abs", "cmd_home"):
                self.tags[self.t[key]] = False

        mc_en = bool(self.tags[self.t["cmd_mc_en"]])
        startpg = bool(self.tags[self.t["cmd_start_pg"]])
        drv_ready = bool(self.tags[self.t["sts_drv_ready"]])
        cmd_servo = bool(self.tags[self.t["cmd_servo_on"]])
        cmd_reset = bool(self.tags[self.t["cmd_reset"]])
        cmd_home = bool(self.tags[self.t["cmd_home"]])
        cmd_stop = bool(self.tags[self.t["cmd_stop"]]) or wd_trip or estop
        jog_fwd = bool(self.tags[self.t["cmd_jog_fwd"]])
        jog_rev = bool(self.tags[self.t["cmd_jog_rev"]])
        cmd_move_rel = bool(self.tags[self.t["cmd_move_rel"]])
        cmd_move_abs = bool(self.tags[self.t["cmd_move_abs"]])

        target_dist = float(self.tags[self.t["param_target_pos"]])
        target_vel = max(1.0, abs(float(self.tags[self.t["param_target_vel"]])))
        param_accel = max(1.0, abs(float(self.tags[self.t["param_accel"]])))
        param_decel = max(1.0, abs(float(self.tags[self.t["param_decel"]])))

        pos = float(self.tags[self.t["act_pos"]])
        vel = float(self.tags[self.t["act_vel"]])
        axis_error = bool(self.tags[self.t["sts_axis_error"]])
        drive_fault = bool(self.tags[self.t["sts_drive_fault"]])
        error_id = int(self.tags[self.t["sts_error_id"]])

        # Rising edge on MC_Reset clears latched faults and pulls axis inside soft limit
        if cmd_reset and (axis_error or drive_fault or self._active_warning):
            axis_error = False
            drive_fault = False
            error_id = 0
            self._active_warning = 0
            if abs(pos) > self.SOFT_LIMIT_UNITS:
                pos = math.copysign(self.SOFT_LIMIT_UNITS - 50.0, pos)

        # Section0 Rung 0-2: MC_en -> Lock1 -> MC_Power
        lock1 = mc_en and drv_ready and (startpg or cmd_servo)
        servo_on = lock1 and not axis_error and not drive_fault and not estop
        if not servo_on:
            if self._move_active:
                self._move_aborted = True
            if self._homing_active:
                self._home_aborted = True
            self._move_active = False
            self._homing_active = False
            self._move_remaining = 0.0

        # MC_Stop overrides active motion
        if cmd_stop:
            self._stopping = True
            if self._move_active:
                self._move_aborted = True
            if self._homing_active:
                self._home_aborted = True
            self._move_active = False
            self._homing_active = False
            self._move_remaining = 0.0
        elif abs(vel) < 0.1:
            self._stopping = False

        # Rising edges for MC_Home, MC_MoveRelative, and MC_MoveAbsolute
        home_rising = cmd_home and not self._last_home
        move_rel_rising = cmd_move_rel and not self._last_move_rel
        move_abs_rising = cmd_move_abs and not self._last_move_abs
        self._last_home = cmd_home
        self._last_move_rel = cmd_move_rel
        self._last_move_abs = cmd_move_abs

        if servo_on and not self._stopping:
            if home_rising:
                self._homing_active = True
                self._home_done = False
                self._home_aborted = False
                if self._move_active:
                    self._move_aborted = True
                self._move_active = False
                self._move_remaining = -pos
            elif move_rel_rising and abs(target_dist) > 0.001:
                self._move_active = True
                self._move_done = False
                self._move_aborted = False
                if self._homing_active:
                    self._home_aborted = True
                self._homing_active = False
                self._move_remaining = target_dist
            elif move_abs_rising and abs(target_dist - pos) > 0.001:
                self._move_active = True
                self._move_done = False
                self._move_aborted = False
                if self._homing_active:
                    self._home_aborted = True
                self._homing_active = False
                self._move_remaining = target_dist - pos

        # Compute desired velocity
        desired_vel = 0.0
        if not servo_on or self._stopping:
            desired_vel = 0.0
        elif jog_fwd and not jog_rev:
            if self._move_active:
                self._move_aborted = True
            if self._homing_active:
                self._home_aborted = True
            self._move_active = False
            self._homing_active = False
            desired_vel = target_vel
        elif jog_rev and not jog_fwd:
            if self._move_active:
                self._move_aborted = True
            if self._homing_active:
                self._home_aborted = True
            self._move_active = False
            self._homing_active = False
            desired_vel = -target_vel
        elif self._homing_active:
            dist_to_zero = -pos
            if abs(dist_to_zero) <= 0.5:
                pos = 0.0
                vel = 0.0
                self._homing_active = False
                self._home_done = True
                self.tags[self.t["sts_homed"]] = True
                desired_vel = 0.0
            else:
                home_speed = min(target_vel, max(50.0, abs(dist_to_zero) * 2.5))
                desired_vel = math.copysign(home_speed, dist_to_zero)
        elif self._move_active:
            if abs(self._move_remaining) <= 0.5:
                self._move_active = False
                self._move_done = True
                self._move_remaining = 0.0
                desired_vel = 0.0
            else:
                ramp_speed = math.sqrt(2.0 * param_decel * abs(self._move_remaining))
                cmd_speed = min(target_vel, max(5.0, ramp_speed))
                desired_vel = math.copysign(cmd_speed, self._move_remaining)

        # Apply acceleration / deceleration limits
        if self._stopping or not servo_on:
            accel_limit = max(1500.0, param_decel * 3.0)
        elif abs(desired_vel) > abs(vel) and (desired_vel * vel >= 0):
            accel_limit = param_accel
        else:
            accel_limit = param_decel

        dv_max = accel_limit * dt
        dv = desired_vel - vel
        if abs(dv) <= dv_max:
            vel = desired_vel
        else:
            vel += math.copysign(dv_max, dv)

        # Integrate position
        delta_pos = vel * dt
        if self._homing_active:
            if abs(delta_pos) >= abs(pos):
                pos = 0.0
                vel = 0.0
                delta_pos = 0.0
                self._homing_active = False
                self._home_done = True
                self.tags[self.t["sts_homed"]] = True
        elif self._move_active:
            if abs(delta_pos) >= abs(self._move_remaining):
                delta_pos = self._move_remaining
                self._move_remaining = 0.0
                self._move_active = False
                self._move_done = True
                vel = 0.0
            else:
                self._move_remaining -= delta_pos

        pos += delta_pos

        # Check simulated software overtravel limit
        if abs(pos) > self.SOFT_LIMIT_UNITS and not axis_error:
            axis_error = True
            error_id = 0x5430
            vel = 0.0
            servo_on = False
            self._move_active = False
            self._homing_active = False

        # Estimate motor torque (% rated)
        accel = (vel - self._prev_vel) / dt
        self._prev_vel = vel
        if servo_on:
            torque = (accel / max(200.0, param_accel * 0.5)) * 18.0 + (
                vel / max(1000.0, target_vel)
            ) * 22.0 + random.uniform(-0.35, 0.35)
        else:
            torque = random.uniform(-0.08, 0.08)

        pos_lim = max(0.0, float(self._sdo_store.get((0x60E0, 0), 3000)) / 10.0)
        neg_lim = max(0.0, float(self._sdo_store.get((0x60E1, 0), 3000)) / 10.0)
        if servo_on and torque > pos_lim:
            torque = pos_lim
            self._torque_limited = True
        elif servo_on and torque < -neg_lim:
            torque = -neg_lim
            self._torque_limited = True
        else:
            self._torque_limited = False

        busy = servo_on and (
            self._move_active or self._homing_active or jog_fwd or jog_rev or abs(vel) > 0.5
        )
        if servo_on:
            kp_hz = max(1.0, float(self._sdo_store.get((0x3100, 0), 39) or 39) * 0.1)
            if int(self._sdo_store.get((0x3002, 0), 0) or 0) > 0:
                kp_hz *= 1.0 + 0.04 * float(self._sdo_store.get((0x3003, 0), 12) or 0)
            self._follow_err = round((vel / (kp_hz * 2.0 * math.pi)) + (accel / (kp_hz * 100.0)), 2)
        else:
            self._follow_err = 0.0

        self.tags[self.t["act_pos"]] = round(pos, 2)
        self.tags[self.t["act_vel"]] = round(vel, 2)
        self.tags[self.t["act_torque"]] = round(max(-300.0, min(300.0, torque)), 2)
        self.tags[self.t["sts_lock1"]] = lock1
        self.tags[self.t["sts_servo_on"]] = servo_on
        self.tags[self.t["sts_busy"]] = busy
        self.tags[self.t["sts_axis_error"]] = axis_error
        self.tags[self.t["sts_drive_fault"]] = drive_fault
        self.tags[self.t["sts_error_id"]] = error_id
        self.tags[self.t["sts_drv_pot"]] = pos > self.SOFT_LIMIT_UNITS
        self.tags[self.t["sts_drv_not"]] = pos < -self.SOFT_LIMIT_UNITS

        # FB Diagnostics matching Section0
        self.tags[self.t["fb_pwr_busy"]] = servo_on
        self.tags[self.t["fb_pwr_err"]] = axis_error
        self.tags[self.t["fb_pwr_errid"]] = error_id if axis_error else 0

        self.tags[self.t["fb_hm_done"]] = self._home_done
        self.tags[self.t["fb_hm_busy"]] = self._homing_active
        self.tags[self.t["fb_hm_ca"]] = self._home_aborted
        self.tags[self.t["fb_hm_err"]] = axis_error
        self.tags[self.t["fb_hm_errid"]] = error_id if axis_error else 0

        self.tags[self.t["fb_mv_done"]] = self._move_done
        self.tags[self.t["fb_mv_busy"]] = self._move_active
        self.tags[self.t["fb_mv_actv"]] = self._move_active
        self.tags[self.t["fb_mv_ca"]] = self._move_aborted
        self.tags[self.t["fb_mv_err"]] = axis_error
        self.tags[self.t["fb_mv_errid"]] = error_id if axis_error else 0


class MultiAxisSimulator:
    """Manages independent ``MotionSimulator`` instances with shared station interlocks."""

    def __init__(
        self,
        axis_tag_maps: dict[str, dict[str, str]],
        active_axis_id: str | None = None,
        axis_meta: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if not axis_tag_maps:
            axis_tag_maps = {"MC_Axis000": dict(TAG_PROFILES[DEFAULT_TAG_PROFILE])}
        self._sims: dict[str, MotionSimulator] = {
            aid: MotionSimulator(tmap) for aid, tmap in axis_tag_maps.items()
        }
        self.active_axis_id: str = (
            active_axis_id if active_axis_id in self._sims else next(iter(self._sims))
        )
        self._sim_nodes: dict[int, dict[str, Any]] = {}
        self._sync_sim_nodes_from_meta(axis_meta)

    @staticmethod
    def _build_default_node_sdo(node_adr: int, drive_model: str = "R88D-KN02H-ECT") -> dict[tuple[int, int], Any]:
        spec = lookup_drive_by_model(drive_model)
        pid = spec.product_code if spec is not None else 0x00000006
        model_name = spec.model if spec is not None else (drive_model or "R88D-KN02H-ECT")
        return {
            (0x1018, 1): G5_VENDOR_ID,
            (0x1018, 2): pid,
            (0x1018, 3): 0x00020001,
            (0x1018, 4): 0x20260000 + int(node_adr),
            (0x1008, 0): model_name,
            (0x100A, 0): "V2.10",
        }

    def _sync_sim_nodes_from_meta(self, axis_meta: dict[str, dict[str, Any]] | None) -> None:
        nodes: dict[int, dict[str, Any]] = {}
        if axis_meta:
            for meta in axis_meta.values():
                node = int(meta.get("ecat_node", 1) or 1)
                model = str(meta.get("drive_model", "R88D-KN02H-ECT"))
                nodes[node] = {"sdo": self._build_default_node_sdo(node, model), "esm": "OP"}
        if not nodes:
            nodes[1] = {"sdo": self._build_default_node_sdo(1, "R88D-KN02H-ECT"), "esm": "OP"}
        self._sim_nodes = nodes

    def set_sim_drive_nodes(self, nodes: dict[int, dict[str, Any]]) -> None:
        """Override simulated EtherCAT slave nodes (used for multi-drive scanner tests)."""
        self._sim_nodes = {
            int(k): {
                "sdo": dict(v.get("sdo", {})),
                "esm": str(v.get("esm", "OP")),
            }
            for k, v in nodes.items()
        }

    def get_sim_node_esm(self, node_adr: int) -> str:
        """Return simulated EtherCAT State Machine string for ``node_adr``."""
        if not bool(self.active_sim.tags.get(self.active_sim.t["sts_ecat_ok"], True)):
            return "INIT"
        node = self._sim_nodes.get(int(node_adr))
        return str(node.get("esm", "UNKNOWN")) if node is not None else "UNKNOWN"

    @property
    def active_sim(self) -> MotionSimulator:
        return self._sims[self.active_axis_id]

    @property
    def tags(self) -> dict[str, Any]:
        return self.active_sim.tags

    @property
    def t(self) -> dict[str, str]:
        return self.active_sim.t

    @property
    def write_readback_overrides(self) -> dict[str, Any]:
        return self.active_sim.write_readback_overrides

    def get_axis_sim(self, axis_id: str) -> MotionSimulator | None:
        return self._sims.get(axis_id)

    def sync_axes(
        self,
        axis_tag_maps: dict[str, dict[str, str]],
        active_axis_id: str | None = None,
    ) -> None:
        if not axis_tag_maps:
            return
        cur = self.active_sim
        shared_estop = bool(cur.tags.get(ESTOP_STATUS_TAG, False))
        shared_ecat = bool(cur.tags.get(cur.t["sts_ecat_ok"], True))
        shared_mc_en = bool(cur.tags.get(cur.t["cmd_mc_en"], True))
        shared_start_pg = bool(cur.tags.get(cur.t["cmd_start_pg"], False))
        shared_hb = cur.tags.get(cur.t["heartbeat"], 0)

        new_sims: dict[str, MotionSimulator] = {}
        for aid, tmap in axis_tag_maps.items():
            existing = self._sims.get(aid)
            if existing is not None and existing.t == tmap:
                new_sims[aid] = existing
            else:
                sim = MotionSimulator(tmap)
                sim.set_estop(shared_estop)
                sim.set_ecat_ok(shared_ecat)
                sim.write(sim.t["cmd_mc_en"], shared_mc_en)
                sim.write(sim.t["cmd_start_pg"], shared_start_pg)
                sim.write(sim.t["heartbeat"], shared_hb)
                new_sims[aid] = sim
        self._sims = new_sims
        if active_axis_id and active_axis_id in self._sims:
            self.active_axis_id = active_axis_id
        elif self.active_axis_id not in self._sims:
            self.active_axis_id = next(iter(self._sims))

    def select_axis(self, axis_id: str) -> bool:
        if axis_id not in self._sims:
            return False
        self.active_axis_id = axis_id
        return True

    def write(self, tag_name: str, value: Any) -> None:
        if tag_name == ESTOP_STATUS_TAG:
            self.set_estop(bool(value))
            return

        cur_t = self.active_sim.t
        matched_shared_key = next(
            (k for k in SHARED_STATION_TAG_KEYS if cur_t.get(k) == tag_name),
            None,
        )
        if matched_shared_key is not None:
            for sim in self._sims.values():
                sim.write(sim.t[matched_shared_key], value)
            return

        self.active_sim.write(tag_name, value)

    def step(self, dt: float) -> None:
        for sim in self._sims.values():
            sim.step(dt)

    def read_all(self) -> dict[str, Any]:
        return self.active_sim.read_all()

    def read_all_axes_summary(self) -> dict[str, dict[str, Any]]:
        summary: dict[str, dict[str, Any]] = {}
        for aid, sim in self._sims.items():
            t = sim.t
            err_id = int(sim.tags.get(t["sts_error_id"], 0) or 0)
            fault = (
                bool(sim.tags.get(t["sts_axis_error"], False))
                or bool(sim.tags.get(t["sts_drive_fault"], False))
                or err_id != 0
                or bool(sim.tags.get(ESTOP_STATUS_TAG, False))
            )
            summary[aid] = {
                "pos": float(sim.tags.get(t["act_pos"], 0.0) or 0.0),
                "vel": float(sim.tags.get(t["act_vel"], 0.0) or 0.0),
                "torque": float(sim.tags.get(t["act_torque"], 0.0) or 0.0),
                "servo_on": bool(sim.tags.get(t["sts_servo_on"], False)),
                "homed": bool(sim.tags.get(t["sts_homed"], False)),
                "busy": bool(sim.tags.get(t["sts_busy"], False)),
                "fault": fault,
                "error_id": err_id,
            }
        return summary

    def inject_fault(self, error_id: int, drive_fault: bool = False) -> None:
        self.active_sim.inject_fault(error_id, drive_fault=drive_fault)

    def inject_warning(self, warning_code: int) -> None:
        self.active_sim.inject_warning(warning_code)

    def trigger_touch_probe(self, probe: int = 1, edge: str = "pos") -> int:
        return self.active_sim.trigger_touch_probe(probe=probe, edge=edge)

    def set_drv_ready(self, ready: bool) -> None:
        self.active_sim.set_drv_ready(ready)

    def set_ecat_ok(self, ok: bool) -> None:
        for sim in self._sims.values():
            sim.set_ecat_ok(ok)

    def set_estop(self, active: bool) -> None:
        for sim in self._sims.values():
            sim.set_estop(active)

    def seed_sdo_values(self, values: dict[tuple[int, int], Any], axis_id: str | None = None) -> None:
        target = self._sims.get(axis_id) if axis_id else self.active_sim
        if target is not None:
            target.seed_sdo_values(values)

    def read_sdo(
        self,
        index: int,
        subindex: int = 0,
        node_adr: int | None = None,
    ) -> tuple[bool, Any, str]:
        if node_adr is None:
            return self.active_sim.read_sdo(index, subindex)
        node = self._sim_nodes.get(int(node_adr))
        if node is None:
            return (False, None, f"No EtherCAT slave at node {int(node_adr)}")
        key = (int(index), int(subindex))
        if key in node["sdo"]:
            return (True, node["sdo"][key], "")
        return (False, None, f"CoE 0x{key[0]:04X}:{key[1]:02X} not simulated on node {int(node_adr)}")

    def write_sdo(
        self,
        index: int,
        subindex: int,
        value: int,
        node_adr: int | None = None,
    ) -> tuple[bool, Any, str]:
        ok, val, msg = self.active_sim.write_sdo(index, subindex, value)
        idx = int(index)
        sub = int(subindex)
        if (
            ok
            and node_adr is not None
            and int(node_adr) in self._sim_nodes
            and (idx, sub) not in ((0x1010, 1), (0x1011, 1), (0x4100, 0))
        ):
            self._sim_nodes[int(node_adr)]["sdo"][(idx, sub)] = val
        return (ok, val, msg)


class PlcWorker(QThread):
    """Background QThread polling Omron NJ301 tags every 100 ms."""

    telemetry_updated = Signal(object)
    connection_changed = Signal(str, str)
    log_message = Signal(str)
    sdo_read_completed = Signal(dict)
    sdo_write_result = Signal(dict)
    param_write_mismatch = Signal(str, object, object)
    symbols_discovered = Signal(list)
    drive_scan_progress = Signal(int, int, int)
    drive_scan_finished = Signal(list)
    drive_io_updated = Signal(dict)
    diag_history_loaded = Signal(dict)
    touch_probe_updated = Signal(dict)

    POLL_INTERVAL_S = 0.10
    RECONNECT_INITIAL_S = 1.0
    RECONNECT_MAX_S = 10.0

    def __init__(
        self,
        ip_address: str,
        sim_mode: bool = True,
        tag_profile: str = DEFAULT_TAG_PROFILE,
        extra_read_tags: list[str] | None = None,
        axes: list[dict[str, Any]] | None = None,
        active_axis_id: str = "MC_Axis000",
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self.ip_address = ip_address.strip()
        self.sim_mode = sim_mode
        self.tag_profile = tag_profile if tag_profile in TAG_PROFILES else DEFAULT_TAG_PROFILE
        self._base_tags = TAG_PROFILES[self.tag_profile]
        self._axis_tags: dict[str, dict[str, str]] = self._build_axis_tag_maps(axes)
        self._axis_meta: dict[str, dict[str, Any]] = self._build_axis_meta(axes)
        self._active_axis_id: str = (
            active_axis_id if active_axis_id in self._axis_tags else next(iter(self._axis_tags))
        )
        self.tags = self._axis_tags[self._active_axis_id]
        self._running = True
        self._sim_lock = threading.RLock()
        self._write_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._scheduled_resets: list[tuple[float, str, Any, int]] = []
        self._simulator = (
            MultiAxisSimulator(self._axis_tags, self._active_axis_id, axis_meta=self._axis_meta)
            if sim_mode
            else None
        )
        self._eip: Any = None
        self._canonical_tags: dict[str, str] = {}
        self._missing_optional_tags: set[str] = set()
        self._extra_read_tags: list[str] = list(dict.fromkeys(t for t in (extra_read_tags or []) if t))
        self._heartbeat = 0
        self._heartbeat_enabled = True
        self._sdo_queue: list[tuple[int, dict[str, Any]]] = []
        self._sdo_active: dict[str, Any] | None = None
        self._sdo_write_queue: list[tuple[int, dict[str, Any]]] = []
        self._sdo_write_active: dict[str, Any] | None = None
        self._last_servo_on: bool = False
        self._drive_scan: dict[str, Any] | None = None
        self._diag_req_queue: list[tuple[str, int]] = []
        self._diag_req_active: dict[str, Any] | None = None
        self._verified_param_tags: set[str] = {
            self.tags[k] for k in VERIFIED_PARAM_KEYS if k in self.tags
        }
        self._toggle_verify_tags: set[str] = {
            self.tags[k].lower() for k in TOGGLE_VERIFY_KEYS if k in self.tags
        }
        self._live_poll_count: int = 0
        self._cached_slow_tags: dict[str, Any] = {}
        self._last_logged_state: dict[str, Any] = {}
        self._poll_ms_total: float = 0.0
        self._poll_samples: int = 0
        self._last_slow_poll_warn: float = 0.0
        self._max_vel_pls_s: float = self._compute_active_max_vel()
        self._heartbeat_fail_count: int = 0
        self._force_reconnect: bool = False

    def _compute_active_max_vel(self) -> float:
        meta = self._axis_meta.get(self._active_axis_id, {})
        ppr = max(1.0, float(meta.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV))
        return (MAX_MOTOR_RPM / 60.0) * ppr

    def _build_axis_meta(self, axes: list[dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
        if not axes:
            ax0 = default_axis_config(0)
            return {
                ax0.axis_id: {
                    "ecat_node": ax0.ecat_node,
                    "drive_model": ax0.drive_model,
                    "pulses_per_rev": ax0.pulses_per_rev,
                }
            }
        meta: dict[str, dict[str, Any]] = {}
        for idx, ax in enumerate(axes):
            if not isinstance(ax, dict):
                continue
            aid = str(ax.get("axis_id", "")).strip() or f"MC_Axis{idx:03d}"
            meta[aid] = {
                "ecat_node": int(ax.get("ecat_node", idx + 1) or (idx + 1)),
                "drive_model": str(ax.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT"),
                "pulses_per_rev": max(1.0, float(ax.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV)),
            }
        if not meta:
            ax0 = default_axis_config(0)
            meta[ax0.axis_id] = {
                "ecat_node": ax0.ecat_node,
                "drive_model": ax0.drive_model,
                "pulses_per_rev": ax0.pulses_per_rev,
            }
        return meta

    def _build_axis_tag_maps(self, axes: list[dict[str, Any]] | None) -> dict[str, dict[str, str]]:
        if not axes:
            ax0 = default_axis_config(0)
            return {ax0.axis_id: resolve_axis_tags(self._base_tags, ax0.tag_prefix)}
        maps: dict[str, dict[str, str]] = {}
        for idx, ax in enumerate(axes):
            if not isinstance(ax, dict):
                continue
            aid = str(ax.get("axis_id", "")).strip() or f"MC_Axis{idx:03d}"
            pfx = str(ax.get("tag_prefix", ""))
            maps[aid] = resolve_axis_tags(self._base_tags, pfx)
        if not maps:
            ax0 = default_axis_config(0)
            maps[ax0.axis_id] = resolve_axis_tags(self._base_tags, ax0.tag_prefix)
        return maps

    def select_axis(self, axis_id: str) -> None:
        """Thread-safe switch of the active PLC axis."""
        self._write_queue.put(("__SELECT_AXIS__", str(axis_id)))

    def update_axes(self, axes: list[dict[str, Any]], active_axis_id: str) -> None:
        """Thread-safe update of configured axes and active axis selection."""
        self._write_queue.put(("__UPDATE_AXES__", (list(axes), str(active_axis_id))))

    def set_extra_read_tags(self, tags: list[str]) -> None:
        """Thread-safe update of custom PLC tags to poll every 100 ms."""
        clean = list(dict.fromkeys(t.strip() for t in tags if t and t.strip()))
        self._write_queue.put(("__SET_EXTRA_TAGS__", clean))

    def request_symbol_list(self) -> None:
        """Thread-safe request to enumerate all available PLC/simulator symbols."""
        self._write_queue.put(("__LIST_SYMBOLS__", None))

    def enqueue_write(self, tag_key_or_name: str, value: Any) -> None:
        """Thread-safe enqueue of a tag write (accepts profile key or raw PLC tag)."""
        self._write_queue.put(("__WRITE_KEY__", (tag_key_or_name, value)))

    def enqueue_pulse(self, tag_key_or_name: str, duration_s: float = 0.30) -> None:
        """Set a BOOL tag True immediately and schedule False after ``duration_s``."""
        self._write_queue.put(("__PULSE_KEY__", (tag_key_or_name, float(duration_s))))

    def enqueue_move_relative(
        self,
        distance: float,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write motion profile parameters and pulse MC_MoveRelative execute."""
        self._write_queue.put(
            (
                "__EXEC_MOVE__",
                {
                    "cmd_key": "cmd_move_rel",
                    "target": float(distance),
                    "vel": float(velocity),
                    "accel": float(accel),
                    "decel": float(decel),
                    "jerk": float(jerk),
                    "duration_s": 0.30,
                },
            )
        )

    def enqueue_move_absolute(
        self,
        position: float,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write motion profile parameters and pulse MC_MoveAbsolute execute."""
        self._write_queue.put(
            (
                "__EXEC_MOVE__",
                {
                    "cmd_key": "cmd_move_abs",
                    "target": float(position),
                    "vel": float(velocity),
                    "accel": float(accel),
                    "decel": float(decel),
                    "jerk": float(jerk),
                    "duration_s": 0.30,
                },
            )
        )

    def enqueue_jog_start(
        self,
        direction: str,
        velocity: float,
        accel: float = 500.0,
        decel: float = 500.0,
        jerk: float = 0.0,
    ) -> None:
        """Atomically write profile parameters and assert JogFwd or JogRev."""
        self._write_queue.put(
            (
                "__START_JOG__",
                {
                    "direction": "fwd" if direction == "fwd" else "rev",
                    "vel": float(velocity),
                    "accel": float(accel),
                    "decel": float(decel),
                    "jerk": float(jerk),
                },
            )
        )

    def inject_sim_fault(self, error_id: int, drive_fault: bool = False) -> None:
        """Thread-safe request to inject a fault into Simulation Mode."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_INJECT_FAULT__", (int(error_id), bool(drive_fault))))

    def toggle_sim_drv_ready(self) -> None:
        """Thread-safe request to toggle simulated DrvStatus.Ready."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_TOGGLE_DRV_READY__", None))

    def toggle_sim_ecat(self) -> None:
        """Thread-safe request to toggle simulated EtherCAT link health."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_TOGGLE_ECAT__", None))

    def toggle_sim_estop(self) -> None:
        """Thread-safe request to toggle simulated hardwired E-Stop."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_TOGGLE_ESTOP__", None))

    def enqueue_sdo_reads(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        """Queue CoE SDO parameter reads (``[{key, index, subindex}, ...]``)."""
        self._write_queue.put(("__ENQUEUE_SDO__", (int(node_adr), list(items))))

    def enqueue_sdo_writes(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        """Queue CoE SDO parameter writes (``[{key, index, subindex, value, verify?}, ...]``)."""
        self._write_queue.put(("__ENQUEUE_SDO_WRITE__", (int(node_adr), list(items))))

    def enqueue_drive_scan(
        self,
        node_addresses: list[int],
        expected_serials: dict[int, int] | None = None,
    ) -> None:
        """Queue a non-blocking EtherCAT drive identity scan across ``node_addresses``."""
        clean_nodes = sorted({max(1, min(99, int(n))) for n in node_addresses})
        exp = {int(k): int(v) for k, v in (expected_serials or {}).items()}
        self._write_queue.put(("__SCAN_DRIVES__", (clean_nodes, exp)))

    def cancel_drive_scan(self) -> None:
        """Cancel any active EtherCAT drive scan."""
        self._write_queue.put(("__CANCEL_SCAN_DRIVES__", None))

    def refresh_drive_io_status(self, node_adr: int = 1) -> None:
        """Queue a read of ``6041``, ``4000``, ``60FD``, and ``2002:01`` for ``node_adr``."""
        self._write_queue.put(("__REFRESH_DRIVE_IO__", int(node_adr)))

    def enqueue_diag_history_read(self, node_adr: int = 1) -> None:
        """Queue a read of ``603F``, ``4001``, ``2002:01``, and ``10F3:01..13``."""
        self._write_queue.put(("__READ_DIAG_HISTORY__", int(node_adr)))

    def inject_sim_warning(self, warning_code: int) -> None:
        """Thread-safe request to inject a simulated G5 warning (e.g. ``0xFFA0``)."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_INJECT_WARNING__", int(warning_code)))

    def trigger_sim_touch_probe(self, probe: int = 1, edge: str = "pos") -> None:
        """Simulate a Touch Probe latch capture and emit updated probe values."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_TRIGGER_PROBE__", (int(probe), str(edge))))

    def read_touch_probe_status(self, node_adr: int = 1) -> None:
        """Queue a read of ``60B8``, ``60B9``, and ``60BA``–``60BD``."""
        self._write_queue.put(("__READ_PROBE__", int(node_adr)))

    def seed_sim_sdo(self, values: dict[tuple[int, int], Any], axis_id: str | None = None) -> None:
        """Thread-safe update of simulated CoE SDO values (e.g., from ``.smc2``)."""
        if self.sim_mode:
            self._write_queue.put(("__SIM_SEED_SDO__", (dict(values), axis_id)))

    def get_sim_tags_snapshot(self) -> dict[str, Any] | None:
        """Return a thread-safe shallow copy of the simulated PLC tag dictionary."""
        if not self.sim_mode or self._simulator is None:
            return None
        with self._sim_lock:
            return self._simulator.read_all()

    def stop_worker(self) -> None:
        """Request clean shutdown of the polling loop."""
        self._running = False

    def run(self) -> None:
        if self.sim_mode:
            self.connection_changed.emit("sim", "● SIMULATION MODE")
            self.log_message.emit(f"Simulation Mode active ({self.tag_profile}, 100 ms poll).")
        else:
            self.connection_changed.emit("connecting", f"● CONNECTING ({self.ip_address})...")
            if not self._connect_live():
                self.connection_changed.emit("error", "● CONNECTION FAILED")
                return
            self.connection_changed.emit("connected", f"● CONNECTED ({self.ip_address})")
            self.log_message.emit(f"Connected to Omron NJ301 at {self.ip_address} ({self.tag_profile}).")

        last_step = time.monotonic()
        try:
            while self._running:
                cycle_start = time.monotonic()

                self._process_scheduled_resets(cycle_start)
                self._drain_write_queue()
                self._write_heartbeat()

                if self.sim_mode:
                    assert self._simulator is not None
                    with self._sim_lock:
                        self._simulator.step(cycle_start - last_step)
                        last_step = cycle_start
                        raw = self._simulator.read_all()
                        for extra_tag in self._extra_read_tags:
                            if extra_tag not in raw:
                                for sim in self._simulator._sims.values():
                                    if extra_tag in sim.tags:
                                        raw[extra_tag] = sim.tags[extra_tag]
                                        break
                else:
                    if self._force_reconnect:
                        self._force_reconnect = False
                        self.connection_changed.emit("error", "● CONNECTION LOST")
                        log.warning("Reconnect requested for %s due to failed command/heartbeat writes", self.ip_address)
                        if not self._reconnect_with_backoff():
                            break
                        continue
                    raw = self._read_live_tags()
                    if raw is None:
                        self.connection_changed.emit("error", "● CONNECTION LOST")
                        log.warning("Connection to %s lost", self.ip_address)
                        if not self._reconnect_with_backoff():
                            break
                        continue

                poll_ms = (time.monotonic() - cycle_start) * 1000.0
                snapshot = self._build_snapshot(raw, poll_ms)
                self.telemetry_updated.emit(snapshot)
                if not self.sim_mode:
                    self._log_live_state_transitions(snapshot)
                self._step_sdo_queue(time.monotonic())
                self._step_sdo_write_queue(time.monotonic())
                self._step_drive_scan(time.monotonic())
                self._step_diag_requests(time.monotonic())

                elapsed = time.monotonic() - cycle_start
                remaining = max(0.0, self.POLL_INTERVAL_S - elapsed)
                self._interruptible_sleep(remaining)
        except Exception as exc:
            log.exception("Unhandled error in PlcWorker poll loop")
            self.connection_changed.emit("error", f"● WORKER ERROR: {exc}")
            self.log_message.emit(f"PlcWorker error: {exc}")
        finally:
            self._safe_shutdown_outputs()
            self._disconnect_live()
            if not self._running:
                self.connection_changed.emit("disconnected", "● DISCONNECTED")

    def _clear_transient_queues(self) -> None:
        """Discard all queued writes, scheduled resets, and pending SDO/diag requests."""
        while True:
            try:
                self._write_queue.get_nowait()
            except queue.Empty:
                break
        self._scheduled_resets.clear()
        self._sdo_queue.clear()
        self._sdo_active = None
        self._sdo_write_queue.clear()
        self._sdo_write_active = None
        self._drive_scan = None
        self._diag_req_queue.clear()
        self._diag_req_active = None

    def _sleep_stoppable(self, seconds: float) -> None:
        """Sleep in 20 ms slices, waking only on stop_worker() (safe for backoff)."""
        deadline = time.monotonic() + seconds
        while self._running and time.monotonic() < deadline:
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))

    def _reconnect_with_backoff(self) -> bool:
        """Retry the live connection with exponential backoff until stopped.

        Pending writes and scheduled pulses are discarded both on entry and
        immediately after reconnecting so stale motion commands never replay.
        """
        self._disconnect_live()
        self._clear_transient_queues()
        self._missing_optional_tags.clear()

        delay = self.RECONNECT_INITIAL_S
        attempt = 0
        while self._running:
            self._sleep_stoppable(delay)
            if not self._running:
                break
            attempt += 1
            self.connection_changed.emit("connecting", f"● RECONNECTING ({self.ip_address}) #{attempt}...")
            log.info("Reconnect attempt %d to %s", attempt, self.ip_address)
            if self._connect_live():
                self._clear_transient_queues()
                self.connection_changed.emit("connected", f"● CONNECTED ({self.ip_address})")
                self.log_message.emit(f"Reconnected to PLC after {attempt} attempt(s).")
                return True
            delay = min(delay * 2.0, self.RECONNECT_MAX_S)
        return False

    def _interruptible_sleep(self, seconds: float) -> None:
        """Sleep in 20 ms slices so stop_worker() and queued writes execute promptly."""
        deadline = time.monotonic() + seconds
        while self._running and self._write_queue.empty() and time.monotonic() < deadline:
            time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))

    def _schedule_dedup_reset(self, due_time: float, tag_name: str, reset_val: Any, retries: int = 0) -> None:
        self._scheduled_resets = [r for r in self._scheduled_resets if r[1] != tag_name]
        self._scheduled_resets.append((due_time, tag_name, reset_val, retries))

    def _process_scheduled_resets(self, now: float) -> None:
        still_pending: list[tuple[float, str, Any, int]] = []
        for entry in self._scheduled_resets:
            due_time, tag_name, reset_val = entry[0], entry[1], entry[2]
            retries = int(entry[3]) if len(entry) >= 4 else 0
            if now >= due_time:
                ok = self._write_single(tag_name, reset_val)
                if not ok:
                    if retries < MAX_RESET_RETRIES:
                        log.warning(
                            "Failed to write reset %s=%r (retry %d/%d)",
                            tag_name,
                            reset_val,
                            retries + 1,
                            MAX_RESET_RETRIES,
                        )
                        still_pending.append((now + 0.05, tag_name, reset_val, retries + 1))
                    else:
                        msg = f"Failed to clear command tag {tag_name} after {MAX_RESET_RETRIES} retries; reconnecting."
                        log.error(msg)
                        self.log_message.emit(msg)
                        self._force_reconnect = True
            else:
                still_pending.append((due_time, tag_name, reset_val, retries))
        self._scheduled_resets = still_pending

    def _drain_write_queue(self) -> None:
        jog_clear_tags = {self.tags[k] for k in ("cmd_jog_fwd", "cmd_jog_rev") if k in self.tags}
        while True:
            try:
                tag_name, payload = self._write_queue.get_nowait()
            except queue.Empty:
                break

            if tag_name == "__WRITE_KEY__":
                key_or_raw, val = payload
                resolved_tag = self.tags.get(key_or_raw, key_or_raw)
                ok = self._write_single(resolved_tag, val)
                if not ok and resolved_tag in jog_clear_tags and val is False:
                    self._schedule_dedup_reset(time.monotonic() + 0.05, resolved_tag, False, retries=1)
            elif tag_name == "__PULSE_KEY__":
                key_or_raw, duration_s = payload
                resolved_tag = self.tags.get(key_or_raw, key_or_raw)
                if resolved_tag != self.tags.get("cmd_stop") and any(
                    r[1] == resolved_tag for r in self._scheduled_resets
                ):
                    cmd_log.debug("Ignored duplicate in-flight pulse for %s", resolved_tag)
                    continue
                if self._write_single(resolved_tag, True):
                    self._schedule_dedup_reset(time.monotonic() + float(duration_s), resolved_tag, False, retries=0)
            elif tag_name == "__EXEC_MOVE__":
                spec = payload
                cmd_tag = self.tags[spec["cmd_key"]]
                if any(r[1] == cmd_tag for r in self._scheduled_resets):
                    cmd_log.debug("Ignored duplicate in-flight move pulse for %s", cmd_tag)
                    continue
                params_ok = all(
                    self._write_single(self.tags[k], spec[sk])
                    for k, sk in (
                        ("param_target_pos", "target"),
                        ("param_target_vel", "vel"),
                        ("param_accel", "accel"),
                        ("param_decel", "decel"),
                        ("param_jerk", "jerk"),
                    )
                )
                if not params_ok:
                    msg = "Move aborted: parameter write or readback verification failed."
                    log.error(msg)
                    self.log_message.emit(msg)
                    continue
                if self._write_single(cmd_tag, True):
                    self._schedule_dedup_reset(
                        time.monotonic() + float(spec.get("duration_s", 0.30)),
                        cmd_tag,
                        False,
                        retries=0,
                    )
            elif tag_name == "__START_JOG__":
                spec = payload
                opp_key = "cmd_jog_rev" if spec["direction"] == "fwd" else "cmd_jog_fwd"
                act_key = "cmd_jog_fwd" if spec["direction"] == "fwd" else "cmd_jog_rev"
                self._write_single(self.tags[opp_key], False)
                params_ok = all(
                    self._write_single(self.tags[k], spec[sk])
                    for k, sk in (
                        ("param_target_vel", "vel"),
                        ("param_accel", "accel"),
                        ("param_decel", "decel"),
                        ("param_jerk", "jerk"),
                    )
                )
                if not params_ok:
                    msg = "Jog aborted: parameter write or readback verification failed."
                    log.error(msg)
                    self.log_message.emit(msg)
                    continue
                self._write_single(self.tags[act_key], True)
            elif tag_name == "__SELECT_AXIS__":
                target_axis = str(payload)
                if target_axis in self._axis_tags and target_axis != self._active_axis_id:
                    for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                        self._write_single(self.tags[j_key], False)
                    self._active_axis_id = target_axis
                    self.tags = self._axis_tags[target_axis]
                    self._max_vel_pls_s = self._compute_active_max_vel()
                    self._verified_param_tags = {
                        self.tags[k] for k in VERIFIED_PARAM_KEYS if k in self.tags
                    }
                    self._toggle_verify_tags = {
                        self.tags[k].lower() for k in TOGGLE_VERIFY_KEYS if k in self.tags
                    }
                    self._missing_optional_tags.clear()
                    if self._simulator is not None:
                        with self._sim_lock:
                            self._simulator.select_axis(target_axis)
                    self.log_message.emit(f"Switched active axis to {target_axis}.")
            elif tag_name == "__UPDATE_AXES__":
                axes_list, target_axis = payload
                self._axis_tags = self._build_axis_tag_maps(axes_list)
                self._axis_meta = self._build_axis_meta(axes_list)
                next_axis = target_axis if target_axis in self._axis_tags else next(iter(self._axis_tags))
                if next_axis != self._active_axis_id:
                    for j_key in ("cmd_jog_fwd", "cmd_jog_rev"):
                        if j_key in self.tags:
                            self._write_single(self.tags[j_key], False)
                self._active_axis_id = next_axis
                self.tags = self._axis_tags[next_axis]
                self._max_vel_pls_s = self._compute_active_max_vel()
                self._verified_param_tags = {
                    self.tags[k] for k in VERIFIED_PARAM_KEYS if k in self.tags
                }
                self._toggle_verify_tags = {
                    self.tags[k].lower() for k in TOGGLE_VERIFY_KEYS if k in self.tags
                }
                self._missing_optional_tags.clear()
                if self._simulator is not None:
                    with self._sim_lock:
                        self._simulator.sync_axes(self._axis_tags, next_axis)
                        self._simulator._sync_sim_nodes_from_meta(self._axis_meta)
            elif tag_name == "__SCHEDULE_RESET__":
                if len(payload) == 3:
                    self._schedule_dedup_reset(float(payload[0]), str(payload[1]), payload[2], retries=0)
                else:
                    self._schedule_dedup_reset(
                        float(payload[0]),
                        str(payload[1]),
                        payload[2],
                        retries=int(payload[3]),
                    )
            elif tag_name == "__SIM_INJECT_FAULT__":
                if self._simulator is not None:
                    with self._sim_lock:
                        self._simulator.inject_fault(*payload)
            elif tag_name == "__SIM_INJECT_WARNING__":
                if self._simulator is not None:
                    with self._sim_lock:
                        self._simulator.inject_warning(int(payload))
            elif tag_name == "__REFRESH_DRIVE_IO__":
                self._diag_req_queue.append(("io", int(payload)))
            elif tag_name == "__READ_DIAG_HISTORY__":
                self._diag_req_queue.append(("history", int(payload)))
            elif tag_name == "__SIM_TRIGGER_PROBE__":
                if self._simulator is not None:
                    probe, edge = payload
                    with self._sim_lock:
                        self._simulator.trigger_touch_probe(probe=probe, edge=edge)
                    self._diag_req_queue.append(("probe", 1))
            elif tag_name == "__READ_PROBE__":
                self._diag_req_queue.append(("probe", int(payload)))
            elif tag_name == "__SIM_TOGGLE_DRV_READY__":
                if self._simulator is not None:
                    with self._sim_lock:
                        cur = bool(self._simulator.tags[self._simulator.t["sts_drv_ready"]])
                        self._simulator.set_drv_ready(not cur)
            elif tag_name == "__SIM_TOGGLE_ECAT__":
                if self._simulator is not None:
                    with self._sim_lock:
                        cur = bool(self._simulator.tags[self._simulator.t["sts_ecat_ok"]])
                        self._simulator.set_ecat_ok(not cur)
            elif tag_name == "__SIM_TOGGLE_ESTOP__":
                if self._simulator is not None:
                    with self._sim_lock:
                        cur = bool(self._simulator.tags.get(ESTOP_STATUS_TAG, False))
                        self._simulator.set_estop(not cur)
            elif tag_name == "__SET_EXTRA_TAGS__":
                self._extra_read_tags = list(payload)
            elif tag_name == "__LIST_SYMBOLS__":
                self._emit_discovered_symbols()
            elif tag_name == "__SIM_SEED_SDO__":
                if self._simulator is not None:
                    with self._sim_lock:
                        if isinstance(payload, tuple) and len(payload) == 2:
                            sdo_vals, target_aid = payload
                            self._simulator.seed_sdo_values(sdo_vals, axis_id=target_aid)
                        else:
                            self._simulator.seed_sdo_values(payload)
            elif tag_name == "__ENQUEUE_SDO__":
                node_adr, items = payload
                for item in items:
                    self._sdo_queue.append((node_adr, item))
            elif tag_name == "__ENQUEUE_SDO_WRITE__":
                node_adr, items = payload
                for item in items:
                    self._sdo_write_queue.append((node_adr, item))
            elif tag_name == "__SCAN_DRIVES__":
                nodes, exp_serials = payload
                if not nodes:
                    self.drive_scan_finished.emit([])
                else:
                    self._drive_scan = {
                        "nodes": list(nodes),
                        "total": len(nodes),
                        "idx": 0,
                        "results": [],
                        "expected_serials": dict(exp_serials),
                        "step_idx": 0,
                        "node_data": {},
                        "active": None,
                    }
            elif tag_name == "__CANCEL_SCAN_DRIVES__":
                if self._drive_scan is not None:
                    results = list(self._drive_scan.get("results", []))
                    self._drive_scan = None
                    if not self.sim_mode and self._eip is not None:
                        try:
                            self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
                        except Exception:
                            pass
                    self.drive_scan_finished.emit(results)
            else:
                self._write_single(tag_name, payload)

    def _emit_discovered_symbols(self) -> None:
        """Discover all published PLC or simulated tags and emit ``symbols_discovered``."""
        if self.sim_mode:
            if self._simulator is None:
                self.symbols_discovered.emit([])
                return
            merged: dict[str, Any] = {}
            with self._sim_lock:
                for sim in self._simulator._sims.values():
                    for k, v in sim.tags.items():
                        if k not in merged:
                            merged[k] = v
            for extra in self._extra_read_tags:
                if extra not in merged:
                    merged[extra] = None
            symbols = [
                {"name": name, "type": _infer_iec_type(val), "value": val}
                for name, val in sorted(merged.items(), key=lambda kv: kv[0].lower())
            ]
            self.symbols_discovered.emit(symbols)
            return

        if self._eip is None:
            self.symbols_discovered.emit([])
            return

        try:
            if hasattr(self._eip, "update_variable_dictionary"):
                self._eip.update_variable_dictionary()
            if hasattr(self._eip, "user_variable_list"):
                names = list(self._eip.user_variable_list())
            elif hasattr(self._eip, "variable_list"):
                names = list(self._eip.variable_list())
            else:
                names = []
            var_dict = getattr(self._eip, "variable_dictionary", None)
            symbols = []
            for name in sorted(set(str(n) for n in names if n), key=str.lower):
                dtype = ""
                if isinstance(var_dict, dict) and name in var_dict:
                    entry = var_dict[name]
                    dtype = str(getattr(entry, "data_type_name", "") or getattr(entry, "type", "") or "")
                symbols.append({"name": name, "type": dtype, "value": None})
            self.symbols_discovered.emit(symbols)
        except Exception as exc:
            self.log_message.emit(f"Symbol discovery failed: {exc}")
            self.symbols_discovered.emit([])

    def _write_heartbeat(self) -> None:
        """Increment the HMI heartbeat counter the PLC watchdog monitors."""
        if not self._heartbeat_enabled:
            return
        self._heartbeat = (self._heartbeat + 1) % 1_000_000
        tag = self.tags["heartbeat"]
        if self.sim_mode:
            assert self._simulator is not None
            with self._sim_lock:
                self._simulator.write(tag, self._heartbeat)
            return
        if self._eip is None:
            return
        resolved = self._resolve_live_tag(tag)
        try:
            self._eip.write_variable(resolved, self._heartbeat)
            self._heartbeat_fail_count = 0
        except Exception as exc:
            if self._canonical_tags and tag.lower() not in self._canonical_tags:
                self._heartbeat_enabled = False
                log.warning("Heartbeat tag %s not published; PLC watchdog inactive: %s", tag, exc)
                self.log_message.emit(f"Heartbeat tag {tag} not published - PLC watchdog inactive.")
                return
            self._heartbeat_fail_count += 1
            log.warning(
                "Heartbeat write error (%s, attempt %d/%d): %s",
                resolved,
                self._heartbeat_fail_count,
                MAX_HEARTBEAT_FAILS,
                exc,
            )
            if self._heartbeat_fail_count >= MAX_HEARTBEAT_FAILS:
                self.log_message.emit(f"Heartbeat write failed {MAX_HEARTBEAT_FAILS}x; reconnecting.")
                self._force_reconnect = True

    def _clear_all_axes_momentary_commands(self) -> None:
        """Clear momentary motion commands across all configured axes."""
        if self.sim_mode and self._simulator is not None:
            with self._sim_lock:
                for aid in list(self._axis_tags):
                    sim = self._simulator.get_axis_sim(aid)
                    if sim is not None:
                        for key in MOMENTARY_CMD_KEYS:
                            if key in sim.t:
                                sim.write(sim.t[key], False)
            return
        if self._eip is None:
            return
        seen_tags: set[str] = set()
        for tmap in self._axis_tags.values():
            for key in MOMENTARY_CMD_KEYS:
                tag = tmap.get(key)
                if not tag or tag.lower() in seen_tags:
                    continue
                seen_tags.add(tag.lower())
                if self._canonical_tags and tag.lower() not in self._canonical_tags:
                    continue
                try:
                    self._eip.write_variable(self._resolve_live_tag(tag), False)
                except Exception as exc:
                    log.debug("Could not clear command tag %s: %s", tag, exc)

    def _clear_motion_commands(self) -> None:
        """Force momentary motion commands FALSE after (re)connecting so nothing stale can move the axis."""
        self._clear_all_axes_momentary_commands()

    def _step_sdo_queue(self, now: float) -> None:
        """Process on-demand CoE SDO parameter reads (1-2/tick in sim, handshake in live)."""
        if self.sim_mode:
            if self._simulator is None or not self._sdo_queue:
                return
            for _ in range(min(2, len(self._sdo_queue))):
                _node_adr, item = self._sdo_queue.pop(0)
                idx = int(item["index"])
                sub = int(item.get("subindex", 0))
                with self._sim_lock:
                    ok, val, err = self._simulator.read_sdo(idx, sub)
                self.sdo_read_completed.emit(
                    {
                        "key": item["key"],
                        "index": idx,
                        "subindex": sub,
                        "ok": ok,
                        "value": val,
                        "error": err,
                    }
                )
            return

        if self._eip is None:
            return

        if self._sdo_active is None:
            if not self._sdo_queue:
                return
            node_adr, item = self._sdo_queue.pop(0)
            idx = int(item["index"])
            sub = int(item.get("subindex", 0))
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["node_adr"]), int(node_adr))
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["index"]), idx)
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["subindex"]), sub)
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
            except Exception as exc:
                msg = (
                    "HMI_SDO_* tags not published on PLC "
                    f"(import SDO_Mailbox_GlobalVariables.tsv & HMI_Interface.st Section 9): {exc}"
                )
                self.sdo_read_completed.emit(
                    {"key": item["key"], "index": idx, "subindex": sub, "ok": False, "value": None, "error": msg}
                )
                while self._sdo_queue:
                    _, rem = self._sdo_queue.pop(0)
                    self.sdo_read_completed.emit(
                        {
                            "key": rem["key"],
                            "index": int(rem["index"]),
                            "subindex": int(rem.get("subindex", 0)),
                            "ok": False,
                            "value": None,
                            "error": msg,
                        }
                    )
                return
            self._sdo_active = {"node_adr": node_adr, "item": item, "deadline": now + 2.0}
            return

        active = self._sdo_active
        item = active["item"]
        idx = int(item["index"])
        sub = int(item.get("subindex", 0))
        try:
            done = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            self._sdo_active = None
            self.sdo_read_completed.emit(
                {"key": item["key"], "index": idx, "subindex": sub, "ok": False, "value": None, "error": str(exc)}
            )
            return

        if done:
            try:
                data = self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
            except Exception as exc:
                data = None
                self.sdo_read_completed.emit(
                    {"key": item["key"], "index": idx, "subindex": sub, "ok": False, "value": None, "error": str(exc)}
                )
            else:
                self.sdo_read_completed.emit(
                    {"key": item["key"], "index": idx, "subindex": sub, "ok": True, "value": data, "error": ""}
                )
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            self._sdo_active = None
        elif err or now > active["deadline"]:
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            self._sdo_active = None
            self.sdo_read_completed.emit(
                {
                    "key": item["key"],
                    "index": idx,
                    "subindex": sub,
                    "ok": False,
                    "value": None,
                    "error": "EC_CoESDORead error" if err else "EC_CoESDORead timeout",
                }
            )

    def _step_drive_scan(self, now: float) -> None:
        """Advance non-blocking EtherCAT drive identity scan (sim or live CoE SDO)."""
        scan = self._drive_scan
        if scan is None:
            return
        try:
            self._step_drive_scan_inner(now, scan)
        except Exception as exc:
            log.exception("Unhandled error in drive scan step")
            self.log_message.emit(f"Drive scan error: {exc}")
            results = list(scan.get("results", []))
            self._drive_scan = None
            self.drive_scan_finished.emit(results)

    def _step_drive_scan_inner(self, now: float, scan: dict[str, Any]) -> None:
        nodes: list[int] = scan["nodes"]
        total: int = scan["total"]
        exp_serials: dict[int, int] = scan["expected_serials"]

        if self.sim_mode:
            if self._simulator is None:
                self._drive_scan = None
                self.drive_scan_finished.emit([])
                return
            for _ in range(4):
                if scan["idx"] >= total:
                    break
                node_adr = nodes[scan["idx"]]
                scan["idx"] += 1
                with self._sim_lock:
                    ok_vid, vid, _ = self._simulator.read_sdo(0x1018, 1, node_adr=node_adr)
                    if ok_vid and vid is not None:
                        _, pid, _ = self._simulator.read_sdo(0x1018, 2, node_adr=node_adr)
                        _, rev, _ = self._simulator.read_sdo(0x1018, 3, node_adr=node_adr)
                        _, ser, _ = self._simulator.read_sdo(0x1018, 4, node_adr=node_adr)
                        ok_name, name, _ = self._simulator.read_sdo(0x1008, 0, node_adr=node_adr)
                        ok_sw, sw, _ = self._simulator.read_sdo(0x100A, 0, node_adr=node_adr)
                        esm_state = self._simulator.get_sim_node_esm(node_adr)
                        scan["results"].append(
                            build_scan_result(
                                node_adr=node_adr,
                                vendor_id=_cip_to_int(vid),
                                product_code=_cip_to_int(pid),
                                revision=_cip_to_int(rev),
                                serial_number=_cip_to_int(ser),
                                device_name=str(name or "") if ok_name else "",
                                sw_version=str(sw or "") if ok_sw else "",
                                esm_state=esm_state,
                                expected_serial=exp_serials.get(node_adr),
                            )
                        )
                self.drive_scan_progress.emit(scan["idx"], total, node_adr)
            if scan["idx"] >= total:
                results: list[DriveScanResult] = list(scan["results"])
                self._drive_scan = None
                self.drive_scan_finished.emit(results)
            return

        if self._eip is None or self._sdo_active is not None:
            return

        if scan["idx"] >= total:
            results = list(scan["results"])
            self._drive_scan = None
            self.drive_scan_finished.emit(results)
            return

        node_adr = nodes[scan["idx"]]
        probes: list[tuple[int, int, str, bool]] = [
            (0x1018, 1, "vendor", False),
            (0x1018, 2, "product", False),
            (0x1018, 3, "revision", False),
            (0x1018, 4, "serial", False),
        ]
        if SDO_STR_DATA_TAG not in self._missing_optional_tags:
            probes.extend(
                [
                    (0x1008, 0, "name", True),
                    (0x100A, 0, "sw", True),
                ]
            )

        active = scan["active"]
        if active is None:
            if scan["step_idx"] >= len(probes):
                nd = scan["node_data"]
                ecat_ok = True
                if "sts_ecat_ok" in self.tags:
                    try:
                        ecat_ok = bool(
                            self._eip.read_variable(self._resolve_live_tag(self.tags["sts_ecat_ok"]))
                        )
                    except Exception:
                        ecat_ok = True
                scan["results"].append(
                    build_scan_result(
                        node_adr=node_adr,
                        vendor_id=_cip_to_int(nd.get("vendor", 0)),
                        product_code=_cip_to_int(nd.get("product", 0)),
                        revision=_cip_to_int(nd.get("revision", 0)),
                        serial_number=_cip_to_int(nd.get("serial", 0)),
                        device_name=str(nd.get("name", "") or ""),
                        sw_version=str(nd.get("sw", "") or ""),
                        esm_state="OP" if ecat_ok else "UNKNOWN",
                        expected_serial=exp_serials.get(node_adr),
                    )
                )
                scan["idx"] += 1
                scan["step_idx"] = 0
                scan["node_data"] = {}
                self.drive_scan_progress.emit(scan["idx"], total, node_adr)
                if scan["idx"] >= total:
                    results = list(scan["results"])
                    self._drive_scan = None
                    self.drive_scan_finished.emit(results)
                return

            idx, sub, field_name, is_str = probes[scan["step_idx"]]
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["node_adr"]), int(node_adr))
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["index"]), idx)
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["subindex"]), sub)
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
            except Exception as exc:
                self.log_message.emit(
                    "Drive scan aborted: HMI_SDO_* tags not published on PLC "
                    f"(import SDO_Mailbox_GlobalVariables.tsv & HMI_Interface.st Section 9): {exc}"
                )
                results = list(scan["results"])
                self._drive_scan = None
                self.drive_scan_finished.emit(results)
                return

            scan["active"] = {
                "field": field_name,
                "is_str": is_str,
                "deadline": now + 0.6,
            }
            return

        try:
            done = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            self.log_message.emit(f"Drive scan read error on node {node_adr}: {exc}")
            scan["active"] = None
            scan["idx"] += 1
            scan["step_idx"] = 0
            scan["node_data"] = {}
            self.drive_scan_progress.emit(scan["idx"], total, node_adr)
            return

        if done:
            field_name = active["field"]
            if active["is_str"]:
                try:
                    val = self._eip.read_variable(self._resolve_live_tag(SDO_STR_DATA_TAG))
                except Exception:
                    self._missing_optional_tags.add(SDO_STR_DATA_TAG)
                    val = ""
                scan["node_data"][field_name] = str(val or "").strip()
            else:
                try:
                    val = self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
                except Exception:
                    val = 0
                scan["node_data"][field_name] = _cip_to_int(val)
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            scan["active"] = None
            scan["step_idx"] += 1
        elif err or now > active["deadline"]:
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            field_name = active["field"]
            scan["active"] = None
            if field_name == "vendor":
                # No slave responded at this node; skip immediately to next node.
                scan["idx"] += 1
                scan["step_idx"] = 0
                scan["node_data"] = {}
                self.drive_scan_progress.emit(scan["idx"], total, node_adr)
                if scan["idx"] >= total:
                    results = list(scan["results"])
                    self._drive_scan = None
                    self.drive_scan_finished.emit(results)
            else:
                scan["step_idx"] += 1

    def _step_sdo_write_queue(self, now: float) -> None:
        """Process CoE SDO parameter writes with optional readback verification."""
        if self.sim_mode:
            if self._simulator is None or not self._sdo_write_queue:
                return
            for _ in range(min(2, len(self._sdo_write_queue))):
                node_adr, item = self._sdo_write_queue.pop(0)
                idx = int(item["index"])
                sub = int(item.get("subindex", 0))
                target_val = int(item["value"])
                verify = bool(item.get("verify", (idx, sub) not in ((0x1010, 1), (0x1011, 1), (0x4100, 0))))
                with self._sim_lock:
                    ok, _val, note = self._simulator.write_sdo(idx, sub, target_val, node_adr=node_adr)
                    if not ok:
                        self.sdo_write_result.emit(
                            {
                                "key": item["key"],
                                "node_adr": node_adr,
                                "index": idx,
                                "subindex": sub,
                                "value": target_val,
                                "ok": False,
                                "readback": None,
                                "readback_match": False,
                                "note": "",
                                "error": note,
                            }
                        )
                        continue
                    rb_val = None
                    rb_match = True
                    if verify:
                        rb_ok, rb_raw, _ = self._simulator.read_sdo(idx, sub)
                        if rb_ok and rb_raw is not None:
                            rb_val = rb_raw
                            if isinstance(rb_raw, (bytes, bytearray)):
                                rb_match = _cip_to_int(rb_raw) == int(target_val)
                            else:
                                try:
                                    rb_match = int(rb_raw) == int(target_val)
                                except (TypeError, ValueError):
                                    rb_match = str(rb_raw) == str(target_val)
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": True,
                        "readback": rb_val,
                        "readback_match": rb_match,
                        "note": note,
                        "error": "" if rb_match else f"Readback mismatch: wrote {target_val}, read {rb_val}",
                    }
                )
            return

        if self._eip is None or self._sdo_active is not None or self._drive_scan is not None:
            return

        if self._sdo_write_active is None:
            while self._sdo_write_queue:
                node_adr, item = self._sdo_write_queue.pop(0)
                idx = int(item["index"])
                sub = int(item.get("subindex", 0))
                target_val = int(item["value"])
                verify = bool(item.get("verify", (idx, sub) not in ((0x1010, 1), (0x1011, 1), (0x4100, 0))))
                valid, reason = validate_sdo_write(
                    idx, sub, target_val, servo_on=self._last_servo_on, esm_state="OP"
                )
                if not valid:
                    self.sdo_write_result.emit(
                        {
                            "key": item["key"],
                            "node_adr": node_adr,
                            "index": idx,
                            "subindex": sub,
                            "value": target_val,
                            "ok": False,
                            "readback": None,
                            "readback_match": False,
                            "note": "",
                            "error": reason,
                        }
                    )
                    continue
                size_bytes = int(item.get("size") or coe_byte_size(idx, sub))
                try:
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["node_adr"]), int(node_adr))
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["index"]), idx)
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["subindex"]), sub)
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["data"]), target_val)
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["size"]), size_bytes)
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["write_req"]), True)
                except Exception as exc:
                    msg = (
                        "HMI_SDO_Write* tags not published on PLC "
                        f"(import SDO_Mailbox_GlobalVariables.tsv & HMI_Interface.st Section 9b): {exc}"
                    )
                    self.sdo_write_result.emit(
                        {
                            "key": item["key"],
                            "node_adr": node_adr,
                            "index": idx,
                            "subindex": sub,
                            "value": target_val,
                            "ok": False,
                            "readback": None,
                            "readback_match": False,
                            "note": "",
                            "error": msg,
                        }
                    )
                    while self._sdo_write_queue:
                        rem_node, rem = self._sdo_write_queue.pop(0)
                        self.sdo_write_result.emit(
                            {
                                "key": rem["key"],
                                "node_adr": rem_node,
                                "index": int(rem["index"]),
                                "subindex": int(rem.get("subindex", 0)),
                                "value": int(rem["value"]),
                                "ok": False,
                                "readback": None,
                                "readback_match": False,
                                "note": "",
                                "error": msg,
                            }
                        )
                    return
                timeout_s = 12.0 if (idx, sub) in ((0x1010, 1), (0x1011, 1)) else 2.5
                self._sdo_write_active = {
                    "node_adr": node_adr,
                    "item": item,
                    "verify": verify,
                    "phase": "write",
                    "deadline": now + timeout_s,
                }
                return
            return

        active = self._sdo_write_active
        item = active["item"]
        node_adr = int(active["node_adr"])
        idx = int(item["index"])
        sub = int(item.get("subindex", 0))
        target_val = int(item["value"])

        if active["phase"] == "write":
            try:
                done = bool(self._eip.read_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["done"])))
                err = bool(self._eip.read_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["err"])))
            except Exception as exc:
                self._sdo_write_active = None
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": False,
                        "readback": None,
                        "readback_match": False,
                        "note": "",
                        "error": str(exc),
                    }
                )
                return

            if done:
                try:
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["write_req"]), False)
                except Exception:
                    pass
                if active["verify"]:
                    try:
                        self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
                    except Exception:
                        self._sdo_write_active = None
                        self.sdo_write_result.emit(
                            {
                                "key": item["key"],
                                "node_adr": node_adr,
                                "index": idx,
                                "subindex": sub,
                                "value": target_val,
                                "ok": True,
                                "readback": None,
                                "readback_match": True,
                                "note": "Written (readback skipped)",
                                "error": "",
                            }
                        )
                        return
                    active["phase"] = "verify"
                    active["deadline"] = now + 2.0
                    return
                self._sdo_write_active = None
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": True,
                        "readback": None,
                        "readback_match": True,
                        "note": "Command accepted",
                        "error": "",
                    }
                )
            elif err or now > active["deadline"]:
                try:
                    self._eip.write_variable(self._resolve_live_tag(SDO_WRITE_MAILBOX_TAGS["write_req"]), False)
                except Exception:
                    pass
                self._sdo_write_active = None
                self.sdo_write_result.emit(
                    {
                        "key": item["key"],
                        "node_adr": node_adr,
                        "index": idx,
                        "subindex": sub,
                        "value": target_val,
                        "ok": False,
                        "readback": None,
                        "readback_match": False,
                        "note": "",
                        "error": "EC_CoESDOWrite error" if err else "EC_CoESDOWrite timeout",
                    }
                )
            return

        # Phase == "verify"
        try:
            done = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception as exc:
            self._sdo_write_active = None
            self.sdo_write_result.emit(
                {
                    "key": item["key"],
                    "node_adr": node_adr,
                    "index": idx,
                    "subindex": sub,
                    "value": target_val,
                    "ok": True,
                    "readback": None,
                    "readback_match": False,
                    "note": "",
                    "error": f"Readback failed: {exc}",
                }
            )
            return

        if done:
            try:
                rb_data = self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
                rb_int = _cip_to_int(rb_data)
            except Exception as exc:
                rb_data = None
                rb_match = False
                err_txt = f"Readback failed: {exc}"
            else:
                rb_match = rb_int == int(target_val)
                err_txt = "" if rb_match else f"Readback mismatch: wrote {target_val}, read {rb_data}"
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            self._sdo_write_active = None
            self.sdo_write_result.emit(
                {
                    "key": item["key"],
                    "node_adr": node_adr,
                    "index": idx,
                    "subindex": sub,
                    "value": target_val,
                    "ok": True,
                    "readback": rb_data,
                    "readback_match": rb_match,
                    "note": "",
                    "error": err_txt,
                }
            )
        elif err or now > active["deadline"]:
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            self._sdo_write_active = None
            self.sdo_write_result.emit(
                {
                    "key": item["key"],
                    "node_adr": node_adr,
                    "index": idx,
                    "subindex": sub,
                    "value": target_val,
                    "ok": True,
                    "readback": None,
                    "readback_match": False,
                    "note": "",
                    "error": "Readback error" if err else "Readback timeout",
                }
            )

    @staticmethod
    def _parse_int_sdo(val: Any) -> int:
        return _cip_to_int(val)

    def _step_diag_requests(self, now: float) -> None:
        """Process on-demand Drive I/O (6041/4000/60FD) and 10F3 Diagnosis History reads."""
        if self.sim_mode:
            if self._simulator is None or not self._diag_req_queue:
                return
            kind, node_adr = self._diag_req_queue.pop(0)
            with self._sim_lock:
                if kind == "io":
                    _, sw, _ = self._simulator.read_sdo(0x6041, 0)
                    _, sw1, _ = self._simulator.read_sdo(0x4000, 0)
                    _, din, _ = self._simulator.read_sdo(0x60FD, 0)
                    _, sysmac, _ = self._simulator.read_sdo(0x2002, 1)
                elif kind == "probe":
                    _, tp_func, _ = self._simulator.read_sdo(0x60B8, 0)
                    _, tp_sts, _ = self._simulator.read_sdo(0x60B9, 0)
                    _, tp1_pos, _ = self._simulator.read_sdo(0x60BA, 0)
                    _, tp1_neg, _ = self._simulator.read_sdo(0x60BB, 0)
                    _, tp2_pos, _ = self._simulator.read_sdo(0x60BC, 0)
                    _, tp2_neg, _ = self._simulator.read_sdo(0x60BD, 0)
                else:
                    _, err_603f, _ = self._simulator.read_sdo(0x603F, 0)
                    _, sub_4001, _ = self._simulator.read_sdo(0x4001, 0)
                    _, sysmac, _ = self._simulator.read_sdo(0x2002, 1)
                    _, newest, _ = self._simulator.read_sdo(0x10F3, 2)
                    entries: list[DiagHistoryEntry] = []
                    for slot, sub in enumerate(range(0x06, 0x14), start=1):
                        ok_e, raw_e, _ = self._simulator.read_sdo(0x10F3, sub)
                        if ok_e and raw_e:
                            entries.append(decode_diag_history_entry(slot, self._parse_int_sdo(raw_e)))
            if kind == "io":
                self.drive_io_updated.emit(
                    {
                        "node_adr": node_adr,
                        "statusword": self._parse_int_sdo(sw),
                        "statusword1": self._parse_int_sdo(sw1),
                        "digital_inputs": self._parse_int_sdo(din),
                        "sysmac_error": self._parse_int_sdo(sysmac),
                    }
                )
            elif kind == "probe":
                self.touch_probe_updated.emit(
                    {
                        "node_adr": node_adr,
                        "func": self._parse_int_sdo(tp_func),
                        "status": self._parse_int_sdo(tp_sts),
                        "tp1_pos": self._parse_int_sdo(tp1_pos),
                        "tp1_neg": self._parse_int_sdo(tp1_neg),
                        "tp2_pos": self._parse_int_sdo(tp2_pos),
                        "tp2_neg": self._parse_int_sdo(tp2_neg),
                    }
                )
            else:
                self.diag_history_loaded.emit(
                    {
                        "node_adr": node_adr,
                        "error_603f": self._parse_int_sdo(err_603f),
                        "sub_error_4001": self._parse_int_sdo(sub_4001),
                        "sysmac_error": self._parse_int_sdo(sysmac),
                        "newest_sub": self._parse_int_sdo(newest),
                        "entries": entries,
                    }
                )
            return

        if (
            self._eip is None
            or self._sdo_active is not None
            or self._sdo_write_active is not None
            or self._drive_scan is not None
        ):
            return

        if self._diag_req_active is None:
            if not self._diag_req_queue:
                return
            kind, node_adr = self._diag_req_queue.pop(0)
            if kind == "io":
                probes = [
                    (0x6041, 0, "statusword"),
                    (0x4000, 0, "statusword1"),
                    (0x60FD, 0, "digital_inputs"),
                    (0x2002, 1, "sysmac_error"),
                ]
            elif kind == "probe":
                probes = [
                    (0x60B8, 0, "func"),
                    (0x60B9, 0, "status"),
                    (0x60BA, 0, "tp1_pos"),
                    (0x60BB, 0, "tp1_neg"),
                    (0x60BC, 0, "tp2_pos"),
                    (0x60BD, 0, "tp2_neg"),
                ]
            else:
                probes = [
                    (0x603F, 0, "error_603f"),
                    (0x4001, 0, "sub_error_4001"),
                    (0x2002, 1, "sysmac_error"),
                    (0x10F3, 2, "newest_sub"),
                ] + [(0x10F3, s, f"slot_{s - 5}") for s in range(0x06, 0x14)]
            self._diag_req_active = {
                "kind": kind,
                "node_adr": node_adr,
                "probes": probes,
                "step_idx": 0,
                "data": {},
                "waiting": False,
                "deadline": 0.0,
            }
            return

        act = self._diag_req_active
        probes = act["probes"]
        if not act["waiting"]:
            if act["step_idx"] >= len(probes):
                d = act["data"]
                if act["kind"] == "io":
                    self.drive_io_updated.emit(
                        {
                            "node_adr": act["node_adr"],
                            "statusword": self._parse_int_sdo(d.get("statusword", 0)),
                            "statusword1": self._parse_int_sdo(d.get("statusword1", 0)),
                            "digital_inputs": self._parse_int_sdo(d.get("digital_inputs", 0)),
                            "sysmac_error": self._parse_int_sdo(d.get("sysmac_error", 0)),
                        }
                    )
                elif act["kind"] == "probe":
                    self.touch_probe_updated.emit(
                        {
                            "node_adr": act["node_adr"],
                            "func": self._parse_int_sdo(d.get("func", 0)),
                            "status": self._parse_int_sdo(d.get("status", 0)),
                            "tp1_pos": self._parse_int_sdo(d.get("tp1_pos", 0)),
                            "tp1_neg": self._parse_int_sdo(d.get("tp1_neg", 0)),
                            "tp2_pos": self._parse_int_sdo(d.get("tp2_pos", 0)),
                            "tp2_neg": self._parse_int_sdo(d.get("tp2_neg", 0)),
                        }
                    )
                else:
                    entries = []
                    for slot in range(1, 15):
                        raw_e = self._parse_int_sdo(d.get(f"slot_{slot}", 0))
                        if raw_e:
                            entries.append(decode_diag_history_entry(slot, raw_e))
                    self.diag_history_loaded.emit(
                        {
                            "node_adr": act["node_adr"],
                            "error_603f": self._parse_int_sdo(d.get("error_603f", 0)),
                            "sub_error_4001": self._parse_int_sdo(d.get("sub_error_4001", 0)),
                            "sysmac_error": self._parse_int_sdo(d.get("sysmac_error", 0)),
                            "newest_sub": self._parse_int_sdo(d.get("newest_sub", 0)),
                            "entries": entries,
                        }
                    )
                self._diag_req_active = None
                return

            idx, sub, _key = probes[act["step_idx"]]
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["node_adr"]), int(act["node_adr"]))
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["index"]), idx)
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["subindex"]), sub)
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), True)
            except Exception as exc:
                self.log_message.emit(f"Drive diagnostics SDO read aborted: {exc}")
                self._diag_req_active = None
                return
            act["waiting"] = True
            act["deadline"] = now + 1.0
            return

        try:
            done = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["done"])))
            err = bool(self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["err"])))
        except Exception:
            self._diag_req_active = None
            return

        if done:
            _idx, _sub, key = probes[act["step_idx"]]
            try:
                act["data"][key] = self._eip.read_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["data"]))
            except Exception:
                act["data"][key] = 0
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            act["waiting"] = False
            act["step_idx"] += 1
        elif err or now > act["deadline"]:
            try:
                self._eip.write_variable(self._resolve_live_tag(SDO_MAILBOX_TAGS["read_req"]), False)
            except Exception:
                pass
            act["waiting"] = False
            act["step_idx"] += 1

    def _write_single(self, tag_name: str, value: Any) -> bool:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            fval = float(value)
            if not math.isfinite(fval):
                log.warning("Rejected non-finite write (%s=%r)", tag_name, value)
                self.log_message.emit(f"Rejected non-finite value for {tag_name}.")
                return False
            if tag_name == self.tags.get("param_target_vel"):
                clamped = max(0.0, min(fval, self._max_vel_pls_s))
                if clamped != fval:
                    log.warning("Clamped target velocity %s from %.1f to %.1f pls/s", tag_name, fval, clamped)
                    value = clamped

        if self.sim_mode:
            assert self._simulator is not None
            with self._sim_lock:
                self._simulator.write(tag_name, value)
                if tag_name in self._verified_param_tags:
                    actual = self._simulator.tags.get(tag_name)
                    if not _param_values_match(value, actual):
                        log.warning("Parameter readback mismatch (%s): wrote %s, read %s", tag_name, value, actual)
                        self.param_write_mismatch.emit(tag_name, value, actual)
                        self.log_message.emit(f"Param mismatch ({tag_name}): wrote {value}, read {actual}")
                        return False
            return True

        if self._eip is None:
            return False
        resolved = self._resolve_live_tag(tag_name)
        t0 = time.monotonic()
        try:
            self._eip.write_variable(resolved, value)
            dt_ms = (time.monotonic() - t0) * 1000.0
            status_suffix = ""
            ok = True
            if tag_name in self._verified_param_tags:
                actual = self._eip.read_variable(resolved)
                if not _param_values_match(value, actual):
                    status_suffix = f" [MISMATCH: plc={actual!r}]"
                    log.warning("Parameter readback mismatch (%s): wrote %s, read %s", tag_name, value, actual)
                    self.param_write_mismatch.emit(tag_name, value, actual)
                    self.log_message.emit(f"Param mismatch ({tag_name}): wrote {value}, read {actual}")
                    ok = False
                else:
                    status_suffix = " [confirmed]"
            elif tag_name.lower() in self._toggle_verify_tags:
                actual = self._eip.read_variable(resolved)
                if bool(actual) != bool(value):
                    status_suffix = f" [MISMATCH: plc={actual!r}]"
                    log.warning(
                        "Toggle write did not stick (%s): wrote %s, PLC read back %s",
                        resolved,
                        value,
                        actual,
                    )
                    self.log_message.emit(
                        f"Toggle write did not stick ({resolved}): wrote {value}, PLC read back {actual}"
                    )
                else:
                    status_suffix = " [confirmed]"
            cmd_log.info("WRITE %s (plc=%s) = %r (%.1f ms)%s", tag_name, resolved, value, dt_ms, status_suffix)
            return ok
        except Exception as exc:
            cmd_log.error("WRITE FAILED %s (plc=%s) = %r: %s", tag_name, resolved, value, exc)
            self.log_message.emit(f"Write failed ({tag_name}): {exc}")
            return False

    def _resolve_live_tag(self, tag_name: str) -> str:
        """Resolve a tag name case-insensitively against the connected PLC dictionary."""
        return self._canonical_tags.get(tag_name.lower(), tag_name)

    def _populate_canonical_tags(self, eip: Any) -> None:
        names: list[str] = []
        if hasattr(eip, "user_variable_list"):
            try:
                names = list(eip.user_variable_list())
            except Exception:
                names = []
        if not names and hasattr(eip, "variable_list"):
            try:
                names = list(eip.variable_list())
            except Exception:
                names = []
        if not names:
            dispatcher = getattr(eip, "connected_cip_dispatcher", None)
            var_dict = getattr(dispatcher, "variables", None)
            if isinstance(var_dict, dict):
                names = list(var_dict.keys())
        self._canonical_tags = {str(n).lower(): str(n) for n in names if not str(n).startswith("_")}

    def _connect_live(self) -> bool:
        try:
            from aphyt import omron  # Lazy import so Sim Mode works without aphyt installed
            from aphyt_patch import patch_aphyt_eip

            patch_aphyt_eip()
        except ImportError as exc:
            self.log_message.emit(f"aphyt library not installed: {exc}")
            return False

        eip: Any = None
        t0 = time.monotonic()
        log.info(
            "Connecting to NJ301 at %s (profile=%s, axis=%s)...",
            self.ip_address,
            self.tag_profile,
            self._active_axis_id,
        )
        try:
            eip_cls = getattr(omron, "NSeries", None) or omron.n_series.NSeriesEIP
            eip = eip_cls()
            try:
                eip.connect_explicit(self.ip_address, connection_timeout=3.0)
            except TypeError:
                eip.connect_explicit(self.ip_address)
            if hasattr(eip, "register_session"):
                eip.register_session()
            eip.update_variable_dictionary()
            self._populate_canonical_tags(eip)
            remapped = {
                t: self._resolve_live_tag(t)
                for t in self.tags.values()
                if self._resolve_live_tag(t) != t
            }
            log.info(
                "CIP session ready for %s in %.0f ms (%d published user tags, %d case-remapped: %s)",
                self.ip_address,
                (time.monotonic() - t0) * 1000.0,
                len(self._canonical_tags),
                len(remapped),
                remapped or "none",
            )
            self._eip = eip
            self._missing_optional_tags.clear()
            if self._canonical_tags:
                for key in OPTIONAL_READ_KEYS:
                    t_opt = self.tags[key]
                    if t_opt.lower() not in self._canonical_tags:
                        self._missing_optional_tags.add(t_opt)
                for extra_opt in (ESTOP_STATUS_TAG, FOLLOW_ERR_TAG):
                    if extra_opt.lower() not in self._canonical_tags:
                        self._missing_optional_tags.add(extra_opt)
                self._heartbeat_enabled = self.tags["heartbeat"].lower() in self._canonical_tags
            else:
                self._heartbeat_enabled = True
            self._heartbeat_fail_count = 0
            self._force_reconnect = False
            self._live_poll_count = 0
            self._cached_slow_tags.clear()
            self._last_logged_state.clear()
            self._poll_ms_total = 0.0
            self._poll_samples = 0
            self._last_slow_poll_warn = 0.0
            self._clear_motion_commands()
            return True
        except Exception as exc:
            log.error("PLC connection error (%s): %s", self.ip_address, exc)
            self.log_message.emit(f"PLC connection error ({self.ip_address}): {exc}")
            if eip is not None:
                if hasattr(eip, "unregister_session"):
                    try:
                        eip.unregister_session()
                    except Exception:
                        pass
                try:
                    eip.close_explicit()
                except Exception:
                    pass
            self._eip = None
            self._live_poll_count = 0
            self._cached_slow_tags.clear()
            return False

    def _read_live_tags(self) -> dict[str, Any] | None:
        if self._eip is None:
            return None

        data: dict[str, Any] = {}
        try:
            for key in CORE_READ_KEYS:
                tag = self.tags[key]
                data[tag] = self._eip.read_variable(self._resolve_live_tag(tag))
        except Exception as exc:
            self.log_message.emit(f"Tag read error: {exc}")
            return None

        for key in FAST_OPTIONAL_READ_KEYS:
            tag = self.tags[key]
            if tag in self._missing_optional_tags:
                continue
            try:
                data[tag] = self._eip.read_variable(self._resolve_live_tag(tag))
            except Exception as exc:
                if self._canonical_tags and tag.lower() in self._canonical_tags and key in SAFETY_CRITICAL_READ_KEYS:
                    self.log_message.emit(f"Safety tag read error ({tag}): {exc}")
                    return None
                self._missing_optional_tags.add(tag)
                self.log_message.emit(f"Optional PLC tag not published: {tag}")

        read_slow_now = (self._live_poll_count % 3) == 0
        for key in SLOW_DIAG_READ_KEYS:
            tag = self.tags[key]
            if tag in self._missing_optional_tags:
                continue
            if read_slow_now or tag not in self._cached_slow_tags:
                try:
                    val = self._eip.read_variable(self._resolve_live_tag(tag))
                    self._cached_slow_tags[tag] = val
                    data[tag] = val
                except Exception:
                    self._missing_optional_tags.add(tag)
                    self.log_message.emit(f"Optional PLC tag not published: {tag}")
            else:
                data[tag] = self._cached_slow_tags[tag]

        for tag in self._extra_read_tags:
            if tag in data or tag in self._missing_optional_tags:
                continue
            try:
                data[tag] = self._eip.read_variable(self._resolve_live_tag(tag))
            except Exception:
                self._missing_optional_tags.add(tag)
                self.log_message.emit(f"Custom PLC tag not published: {tag}")

        if ESTOP_STATUS_TAG not in data and ESTOP_STATUS_TAG not in self._missing_optional_tags:
            try:
                data[ESTOP_STATUS_TAG] = self._eip.read_variable(self._resolve_live_tag(ESTOP_STATUS_TAG))
            except Exception as exc:
                if self._canonical_tags and ESTOP_STATUS_TAG.lower() in self._canonical_tags:
                    self.log_message.emit(f"E-Stop tag read error ({ESTOP_STATUS_TAG}): {exc}")
                    return None
                self._missing_optional_tags.add(ESTOP_STATUS_TAG)
                self.log_message.emit(f"Optional PLC tag not published: {ESTOP_STATUS_TAG}")

        if FOLLOW_ERR_TAG not in data and FOLLOW_ERR_TAG not in self._missing_optional_tags:
            try:
                data[FOLLOW_ERR_TAG] = self._eip.read_variable(self._resolve_live_tag(FOLLOW_ERR_TAG))
            except Exception:
                self._missing_optional_tags.add(FOLLOW_ERR_TAG)

        self._live_poll_count += 1
        return data

    def _safe_shutdown_outputs(self) -> None:
        """Ensure all momentary motion commands are cleared on disconnect/exit."""
        self._clear_all_axes_momentary_commands()

    def _disconnect_live(self) -> None:
        if self._eip is None:
            return
        if hasattr(self._eip, "unregister_session"):
            try:
                self._eip.unregister_session()
            except Exception:
                pass
        try:
            self._eip.close_explicit()
        except Exception:
            pass
        if self._poll_samples > 0:
            avg_ms = self._poll_ms_total / self._poll_samples
            log.info(
                "Disconnected from %s (polls=%d, avg_poll=%.1f ms)",
                self.ip_address,
                self._poll_samples,
                avg_ms,
            )
        else:
            log.info("Disconnected from %s", self.ip_address)
        self._eip = None
        self._live_poll_count = 0
        self._cached_slow_tags.clear()
        self._last_logged_state.clear()
        self._poll_ms_total = 0.0
        self._poll_samples = 0

    def _log_live_state_transitions(self, snap: TelemetrySnapshot) -> None:
        """Record slow-poll warnings and PLC interlock/status edge transitions."""
        self._poll_ms_total += float(snap.poll_ms)
        self._poll_samples += 1
        now = time.monotonic()
        if snap.poll_ms > 250.0 and (now - self._last_slow_poll_warn) >= 30.0:
            self._last_slow_poll_warn = now
            avg_ms = self._poll_ms_total / max(1, self._poll_samples)
            log.warning(
                "Slow live CIP poll: %.1f ms (avg %.1f ms over %d polls)",
                snap.poll_ms,
                avg_ms,
                self._poll_samples,
            )

        state = {
            "mc_en": bool(snap.mc_en),
            "startpg": bool(snap.startpg),
            "lock1": bool(snap.lock1),
            "servo_on": bool(snap.servo_on),
            "homed": bool(snap.homed),
            "drv_ready": bool(snap.drv_ready),
            "drv_main_pwr": bool(snap.drv_main_pwr),
            "axis_error": bool(snap.axis_error),
            "drive_fault": bool(snap.drive_fault),
            "error_id": int(snap.error_id),
            "estop_active": bool(snap.estop_active),
            "wd_trip": bool(snap.wd_trip),
            "home_done": bool(snap.home_done),
            "move_done": bool(snap.move_done),
        }
        if not self._last_logged_state:
            self._last_logged_state = state
            summary = ", ".join(f"{k}={v}" for k, v in state.items())
            log.info("Initial live PLC state: %s", summary)
            return

        diffs = [
            f"{k}: {self._last_logged_state[k]} -> {v}"
            for k, v in state.items()
            if self._last_logged_state.get(k) != v
        ]
        if diffs:
            self._last_logged_state = state
            log.info("PLC state change: %s", ", ".join(diffs))

    def _build_snapshot(self, raw: dict[str, Any], poll_ms: float) -> TelemetrySnapshot:
        t = self.tags
        axis_error = bool(raw.get(t["sts_axis_error"], False))
        drive_fault = bool(raw.get(t["sts_drive_fault"], False))
        error_id = _cip_to_int(raw.get(t["sts_error_id"], 0))
        estop_active = bool(raw.get(ESTOP_STATUS_TAG, False))

        if estop_active:
            fault_msg = "E-STOP ACTIVE — HARDWIRED SAFETY CIRCUIT OPEN (release E-Stop, then MC_Reset)"
        else:
            fault_msg = format_fault_banner(axis_error, drive_fault, error_id)

        if self.sim_mode and self._simulator is not None:
            with self._sim_lock:
                all_axes_status = self._simulator.read_all_axes_summary()
                active_warning = self._simulator.active_sim._active_warning
                cia402_mode = int(self._simulator.active_sim._sdo_store.get((0x6061, 0), 8))
                torque_limit_active = self._simulator.active_sim._torque_limited
                follow_err = self._simulator.active_sim._follow_err
        else:
            all_axes_status = {
                self._active_axis_id: {
                    "pos": float(raw.get(t["act_pos"], 0.0) or 0.0),
                    "vel": float(raw.get(t["act_vel"], 0.0) or 0.0),
                    "torque": float(raw.get(t["act_torque"], 0.0) or 0.0),
                    "servo_on": bool(raw.get(t["sts_servo_on"], False)),
                    "homed": bool(raw.get(t["sts_homed"], False)),
                    "busy": bool(raw.get(t["sts_busy"], False)),
                    "fault": axis_error or drive_fault or error_id != 0 or estop_active,
                    "error_id": error_id,
                }
            }
            active_warning = 0
            cia402_mode = 8
            torque_limit_active = False
            follow_err = float(raw.get(FOLLOW_ERR_TAG, 0.0) or 0.0)

        servo_on = bool(raw.get(t["sts_servo_on"], False))
        self._last_servo_on = servo_on
        return TelemetrySnapshot(
            timestamp=time.monotonic(),
            actual_pos=float(raw.get(t["act_pos"], 0.0) or 0.0),
            actual_vel=float(raw.get(t["act_vel"], 0.0) or 0.0),
            actual_torque=float(raw.get(t["act_torque"], 0.0) or 0.0),
            servo_on=servo_on,
            homed=bool(raw.get(t["sts_homed"], False)),
            busy=bool(raw.get(t["sts_busy"], False)),
            axis_error=axis_error,
            drive_fault=drive_fault,
            error_id=error_id,
            fault_message=fault_msg,
            poll_ms=poll_ms,
            mc_en=bool(raw.get(t["cmd_mc_en"], True)),
            startpg=bool(raw.get(t["cmd_start_pg"], False)),
            drv_ready=bool(raw.get(t["sts_drv_ready"], True)),
            plc_run=bool(raw.get(t["sts_plc_run"], True)),
            ecat_ok=bool(raw.get(t["sts_ecat_ok"], True)),
            drv_main_pwr=bool(raw.get(t["sts_drv_main_pwr"], True)),
            drv_pot=bool(raw.get(t["sts_drv_pot"], False)),
            drv_not=bool(raw.get(t["sts_drv_not"], False)),
            lock1=bool(raw.get(t["sts_lock1"], False)),
            pwr_busy=bool(raw.get(t["fb_pwr_busy"], False)),
            pwr_err=bool(raw.get(t["fb_pwr_err"], False)),
            pwr_err_id=_cip_to_int(raw.get(t["fb_pwr_errid"], 0)),
            home_done=bool(raw.get(t["fb_hm_done"], False)),
            home_busy=bool(raw.get(t["fb_hm_busy"], False)),
            home_aborted=bool(raw.get(t["fb_hm_ca"], False)),
            home_err=bool(raw.get(t["fb_hm_err"], False)),
            home_err_id=_cip_to_int(raw.get(t["fb_hm_errid"], 0)),
            move_done=bool(raw.get(t["fb_mv_done"], False)),
            move_busy=bool(raw.get(t["fb_mv_busy"], False)),
            move_active=bool(raw.get(t["fb_mv_actv"], False)),
            move_aborted=bool(raw.get(t["fb_mv_ca"], False)),
            move_err=bool(raw.get(t["fb_mv_err"], False)),
            move_err_id=_cip_to_int(raw.get(t["fb_mv_errid"], 0)),
            wd_trip=bool(raw.get(t["sts_wd_trip"], False)),
            estop_active=estop_active,
            sto_active=estop_active,
            active_warning=active_warning,
            cia402_mode=cia402_mode,
            torque_limit_active=torque_limit_active,
            follow_err=follow_err,
            custom_values={tag: raw.get(tag) for tag in self._extra_read_tags},
            axis_id=self._active_axis_id,
            all_axes_status=all_axes_status,
        )
