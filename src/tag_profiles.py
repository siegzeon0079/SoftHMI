"""Pure-Python CIP tag profiles, read/write key groups, and telemetry snapshot for SoftHMI.

Zero Qt dependencies so CLI tools (e.g. ``tools/plc_tag_checker.py``) can import
``TAG_PROFILES`` and ``DEFAULT_TAG_PROFILE`` without loading PySide6.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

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
    "sts_travel_blocked",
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

CRITICAL_OPTIONAL_READ_KEYS = (
    "sts_wd_trip",
    "sts_drv_ready",
    "sts_drv_pot",
    "sts_drv_not",
    "sts_lock1",
    "cmd_mc_en",
    "cmd_start_pg",
)
STAGGERED_STATUS_READ_KEYS = (
    "sts_plc_run",
    "sts_ecat_ok",
    "sts_drv_main_pwr",
    "sts_travel_blocked",
)
SLOW_TAGS_PER_TICK = 4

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
G5_WARNING_TAG = "HMI_Sts_G5Warning"
CIA402_MODE_TAG = "HMI_Sts_CiA402Mode"
TORQUE_LIMIT_TAG = "HMI_Sts_TorqueLim"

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


STO_FRESHNESS_THRESHOLD_S: float = 30.0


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
    travel_blocked: bool = False
    estop_active: bool = False
    sto_active: bool = False
    sto_known: bool = False
    sto_age_s: float | None = None
    active_warning: int = 0
    cia402_mode: int = 8
    torque_limit_active: bool = False
    follow_err: float = 0.0
    custom_values: dict[str, Any] = field(default_factory=dict)
    axis_id: str = "MC_Axis000"
    all_axes_status: dict[str, dict[str, Any]] = field(default_factory=dict)
