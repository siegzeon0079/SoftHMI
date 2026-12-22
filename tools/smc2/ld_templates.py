"""Ladder rung templates (3-wire, servo, 3-servo sequence) and ``op_build_ladder``."""

from __future__ import annotations

import math
import re
import sys
from pathlib import Path

from .ld_builders import LadderBuilder, NdjsonLadderBuilder
from .models import DEFAULT_PUBLISH_VALUE, Project, Smc2Error, _safe_xml_fromstring
from .slwd import is_slwd_text, patch_slwd_variables
from .vars import _ensure_local_vars, _op_sync_global, _sync_var_external, read_tsv


def _update_section_mc_mcr(proj: Project, *, using_mc_mcr: bool = False) -> list[str]:
    """Update ``<SectionUsingMCOrMcr>`` in companion section metadata XMLs."""
    log: list[str] = []
    target_val = "true" if using_mc_mcr else "false"
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw = proj.edited.get(info.filename, proj.data[info.filename])
        txt = raw.decode("utf-8-sig", errors="ignore")
        if "<SectionUsingMCOrMcr>" not in txt:
            continue
        new_txt = re.sub(
            r"(<SectionUsingMCOrMcr>)(?:true|false)(</SectionUsingMCOrMcr>)",
            rf"\g<1>{target_val}\g<2>",
            txt,
        )
        if new_txt != txt:
            enc = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            out_bytes = new_txt.encode(enc)
            _safe_xml_fromstring(out_bytes)
            proj.edited[info.filename] = out_bytes
            log.append(f"updated SectionUsingMCOrMcr -> {target_val} in {info.filename.split('/')[-1]}")
    return log


THREE_WIRE_GLOBALS: list[tuple[str, str, str, str]] = [
    ("HMI_Btn_Start", "BOOL", "FALSE", "3-Wire Momentary Start (NO)"),
    ("HMI_Btn_Stop", "BOOL", "FALSE", "3-Wire Momentary Stop (NC)"),
    ("HMI_Sts_Run", "BOOL", "FALSE", "3-Wire Latched Run Status"),
    ("HMI_Sts_Ready", "BOOL", "FALSE", "3-Wire Stopped and Ready Pilot Lamp"),
    ("HMI_Sts_Fault", "BOOL", "FALSE", "3-Wire Fault Interlock Input"),
]

SERVO_LOCAL_VARS: list[tuple[str, str]] = [
    ("pwr1", "MC_Power"),
    ("fbReset", "MC_Reset"),
    ("fbStop", "MC_Stop"),
    ("HM", "MC_Home"),
    ("fbJog", "MC_MoveJog"),
    ("mvr", "MC_MoveRelative"),
    ("fbMoveAbs", "MC_MoveAbsolute"),
    ("rst_Done", "BOOL"),
    ("rst_Busy", "BOOL"),
    ("rst_Err", "BOOL"),
    ("rst_ErrID", "WORD"),
    ("stp_Done", "BOOL"),
    ("stp_Busy", "BOOL"),
    ("stp_Ca", "BOOL"),
    ("stp_Err", "BOOL"),
    ("stp_ErrID", "WORD"),
    ("jog_Ca", "BOOL"),
    ("jog_Busy", "BOOL"),
    ("jog_Err", "BOOL"),
    ("jog_ErrID", "WORD"),
    ("jog_RevPerm", "BOOL"),
    ("abs_Done", "BOOL"),
    ("abs_Busy", "BOOL"),
    ("abs_Actv", "BOOL"),
    ("abs_Ca", "BOOL"),
    ("abs_Err", "BOOL"),
    ("abs_ErrID", "WORD"),
]

THREE_SERVO_SEQUENCE_GLOBALS: list[tuple[str, str, str, str]] = [
    ("HMI_Cmd_ServoOn", "BOOL", "FALSE", "Servo enable request"),
    ("HMI_Btn_Start", "BOOL", "FALSE", "Start sequential three-servo run"),
    ("HMI_Btn_Stop", "BOOL", "FALSE", "Controlled stop and disable"),
    ("HMI_Btn_Reset", "BOOL", "FALSE", "Reset all three servo axes"),
    ("HMI_Cmd_CW", "BOOL", "FALSE", "Request clockwise direction at full speed"),
    ("HMI_Cmd_CCW", "BOOL", "FALSE", "Request counterclockwise direction at full speed"),
    ("HMI_Sts_AllPowered", "BOOL", "FALSE", "All three servo axes powered"),
    ("HMI_Sts_Running", "BOOL", "FALSE", "Three-servo sequence active"),
    ("HMI_Sts_DirCW", "BOOL", "FALSE", "Current direction is clockwise"),
    ("HMI_Sts_DirCCW", "BOOL", "FALSE", "Current direction is counterclockwise"),
    ("HMI_Sts_M1_AtMax", "BOOL", "FALSE", "Motor 1 reached maximum speed"),
    ("HMI_Sts_M2_AtMax", "BOOL", "FALSE", "Motor 2 reached maximum speed"),
    ("HMI_Sts_M3_AtMax", "BOOL", "FALSE", "Motor 3 reached maximum speed"),
    ("HMI_Sts_RevPermissive", "BOOL", "FALSE", "Direction change allowed at maximum speed"),
]


def _three_servo_sequence_global_rows() -> list[dict[str, str]]:
    return [
        {
            "Name": name,
            "Data Type": dtype,
            "Initial Value": initial,
            "Network Publish": "Publish Only",
            "Comment": comment,
        }
        for name, dtype, initial, comment in THREE_SERVO_SEQUENCE_GLOBALS
    ]


def _three_servo_sequence_local_vars() -> list[tuple[str, str]]:
    specs = [
        ("StartPulse", "BOOL"),
        ("PowerReq", "BOOL"),
        ("StopReq", "BOOL"),
        ("AllAtMax_CW", "BOOL"),
        ("AllAtMax_CCW", "BOOL"),
    ]
    for motor in range(1, 4):
        axis_suffix = f"M{motor}"
        specs.extend(
            [
                (f"fbPwr_{axis_suffix}", "MC_Power"),
                (f"{axis_suffix}_PwrOk", "BOOL"),
                (f"pwrBusy_{axis_suffix}", "BOOL"),
                (f"pwrErr_{axis_suffix}", "BOOL"),
                (f"pwrErrID_{axis_suffix}", "WORD"),
                (f"fbVel{motor}_CW", "MC_MoveVelocity"),
                (f"fbVel{motor}_CCW", "MC_MoveVelocity"),
                (f"{axis_suffix}_AtMax_CW", "BOOL"),
                (f"{axis_suffix}_AtMax_CCW", "BOOL"),
                (f"velBusy_{axis_suffix}_CW", "BOOL"),
                (f"velActive_{axis_suffix}_CW", "BOOL"),
                (f"velAborted_{axis_suffix}_CW", "BOOL"),
                (f"velErr_{axis_suffix}_CW", "BOOL"),
                (f"velErrID_{axis_suffix}_CW", "WORD"),
                (f"velBusy_{axis_suffix}_CCW", "BOOL"),
                (f"velActive_{axis_suffix}_CCW", "BOOL"),
                (f"velAborted_{axis_suffix}_CCW", "BOOL"),
                (f"velErr_{axis_suffix}_CCW", "BOOL"),
                (f"velErrID_{axis_suffix}_CCW", "WORD"),
                (f"fbStop_{axis_suffix}", "MC_Stop"),
                (f"StopDone_{axis_suffix}", "BOOL"),
                (f"{axis_suffix}_StoppedOk", "BOOL"),
                (f"stopBusy_{axis_suffix}", "BOOL"),
                (f"stopAborted_{axis_suffix}", "BOOL"),
                (f"stopErr_{axis_suffix}", "BOOL"),
                (f"stopErrID_{axis_suffix}", "WORD"),
                (f"fbReset_{axis_suffix}", "MC_Reset"),
                (f"ResetDone_{axis_suffix}", "BOOL"),
                (f"resetBusy_{axis_suffix}", "BOOL"),
                (f"resetErr_{axis_suffix}", "BOOL"),
                (f"resetErrID_{axis_suffix}", "WORD"),
            ]
        )
    return specs


def _standard_hmi_global_rows() -> list[dict[str, str]]:
    """Return standard HMI globals plus repository-defined safety/telemetry extras."""
    root_dir = Path(__file__).resolve().parent.parent.parent
    src_dir = root_dir / "src"
    if str(src_dir) not in sys.path:
        sys.path.insert(0, str(src_dir))
    from tag_profiles import TAG_PROFILES

    std_names = list(dict.fromkeys(
        list(TAG_PROFILES["Standard (HMI_*)"].values())
        + ["HMI_Sts_EStop", "HMI_Act_FollowErr"]
    ))
    tsv_path = root_dir / "sysmac_plc" / "GlobalVariables_Sysmac.tsv"
    tsv_meta: dict[str, dict[str, str]] = {}
    if tsv_path.is_file():
        tsv_meta = {r["Name"].lower(): r for r in read_tsv(tsv_path)}

    safe_defaults = {
        "HMI_Param_TargetPos": "10000.0",
        "HMI_Param_TargetVel": "10000.0",
        "HMI_Param_Accel": "10000.0",
        "HMI_Param_Decel": "10000.0",
        "HMI_Param_Jerk": "0.0",
    }
    rows: list[dict[str, str]] = []
    for name in std_names:
        meta = tsv_meta.get(name.lower(), {})
        dtype = meta.get("Data Type") or (
            "UDINT" if name == "HMI_Heartbeat"
            else "WORD" if name.endswith("ErrID") or name == "HMI_Sts_ErrorID"
            else "LREAL" if name.startswith("HMI_Param_") or name.startswith("HMI_Act_")
            else "BOOL"
        )
        init = safe_defaults.get(name, meta.get("Initial Value", ""))
        if not init:
            init = "0.0" if dtype == "LREAL" else ("0" if dtype in ("UDINT", "WORD") else "FALSE")
        rows.append(
            {
                "Name": name,
                "Data Type": dtype,
                "Initial Value": init,
                "Network Publish": "Publish Only",
                "Comment": meta.get("Comment", ""),
            }
        )
    return rows


def _add_3wire_rungs(lb: LadderBuilder | NdjsonLadderBuilder, *, parallel_latch: bool = False) -> None:
    if parallel_latch:
        lb.add_parallel_or_rung(
            "3-Wire Start/Seal-In Latch (Parallel OR)",
            [[("HMI_Btn_Start", False)], [("HMI_Sts_Run", False)]],
            "HMI_Sts_Run",
            post_contacts=[("HMI_Btn_Stop", True), ("HMI_Sts_Fault", True)],
        )
        lb.add_series_rung(
            "Stopped and Ready Pilot Lamp",
            [("HMI_Sts_Run", True), ("HMI_Sts_Fault", True)],
            "HMI_Sts_Ready",
        )
        return

    lb.add_series_rung(
        "3-Wire Start Latch (SoftHMI)",
        [("HMI_Btn_Start", False), ("HMI_Btn_Stop", True), ("HMI_Sts_Fault", True)],
        "HMI_Sts_Run",
        set_coil=True,
    )
    lb.add_series_rung(
        "3-Wire Stop Unlatch (Stop-Dominant)",
        [("HMI_Btn_Stop", False)],
        "HMI_Sts_Run",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Fault Interlock Unlatch",
        [("HMI_Sts_Fault", False)],
        "HMI_Sts_Run",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Stopped and Ready Pilot Lamp",
        [("HMI_Sts_Run", True), ("HMI_Sts_Fault", True)],
        "HMI_Sts_Ready",
    )


def _add_servo_rungs(lb: LadderBuilder, axis_name: str, *, include_3wire: bool) -> None:
    # Status mapping rungs
    lb.add_series_rung("PLC Run Flag", [("P_On", False)], "HMI_Sts_PLCRun")
    lb.add_series_rung("EtherCAT Process Data Active", [(f"{axis_name}.DrvStatus.Ready", False)], "HMI_Sts_ECATOk")
    lb.add_series_rung("Drive Ready Status", [(f"{axis_name}.DrvStatus.Ready", False)], "HMI_Sts_DrvReady")
    lb.add_series_rung("Drive Main Power Status", [(f"{axis_name}.DrvStatus.MainPower", False)], "HMI_Sts_DrvMainPwr")
    lb.add_series_rung("Drive Positive Overtravel", [(f"{axis_name}.DrvStatus.P_OT", False)], "HMI_Sts_DrvPOT")
    lb.add_series_rung("Drive Negative Overtravel", [(f"{axis_name}.DrvStatus.N_OT", False)], "HMI_Sts_DrvNOT")
    lb.add_series_rung("Axis Homed Status", [(f"{axis_name}.Details.Homed", False)], "HMI_Sts_Homed")
    lb.add_series_rung("Axis Error Status", [(f"{axis_name}.MFaultLvl.Active", False)], "HMI_Sts_AxisError")
    lb.add_series_rung("Drive Fault Status", [(f"{axis_name}.DrvStatus.DrvAlarm", False)], "HMI_Sts_DriveFault")
    lb.add_series_rung("Axis Motion Busy Status", [(f"{axis_name}.Status.Discrete", False)], "HMI_Sts_Busy")

    # Master permissive Lock1
    lock_contacts: list[tuple[str, bool]] = []
    if include_3wire:
        lb.add_series_rung(
            "E-Stop Unlatch (3-Wire Run)",
            [("HMI_Sts_EStop", False)],
            "HMI_Sts_Run",
            reset_coil=True,
        )
        lock_contacts.append(("HMI_Sts_Run", False))
    else:
        lock_contacts.extend([("HMI_Cmd_MCEnable", False), ("HMI_Cmd_StartPg", False)])
    lock_contacts.extend([
        ("HMI_Cmd_ServoOn", False),
        ("HMI_Sts_EStop", True),
        (f"{axis_name}.DrvStatus.Ready", False),
        (f"{axis_name}.MFaultLvl.Active", True),
        (f"{axis_name}.DrvStatus.DrvAlarm", True),
    ])
    lb.add_series_rung(
        "Servo Enable Interlock (3-Wire Run + ServoOn + Ready)" if include_3wire
        else "Servo Enable Interlock (MCEnable + StartPg + ServoOn + Ready)",
        lock_contacts,
        "HMI_Sts_Lock1",
    )

    # Motion Control FBs
    lb.add_fb_rung(
        "Servo Power (MC_Power)",
        [("HMI_Sts_Lock1", False)],
        "MC_Power",
        "pwr1",
        in_pins=[("Axis", "_sAXIS_REF", axis_name)],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "HMI_Sts_PwrBusy"),
            ("Error", "BOOL", "HMI_Sts_PwrErr"),
            ("ErrorID", "WORD", "HMI_Sts_PwrErrID"),
        ],
        out_coil_var="HMI_Sts_ServoOn",
        in_power_pin="Enable",
        out_power_pin="Status",
    )
    lb.add_fb_rung(
        "Axis Fault Reset (MC_Reset)",
        [("HMI_Cmd_Reset", False, True)],
        "MC_Reset",
        "fbReset",
        in_pins=[("Axis", "_sAXIS_REF", axis_name)],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "rst_Busy"),
            ("Error", "BOOL", "rst_Err"),
            ("ErrorID", "WORD", "rst_ErrID"),
        ],
        out_coil_var="rst_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_fb_rung(
        "Controlled Stop (MC_Stop)",
        [("HMI_Cmd_Stop", False)],
        "MC_Stop",
        "fbStop",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
            ("Jerk", "LREAL", "LREAL#0.0"),
            ("BufferMode", "_eMC_BUFFER_MODE", ""),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "stp_Busy"),
            ("CommandAborted", "BOOL", "stp_Ca"),
            ("Error", "BOOL", "stp_Err"),
            ("ErrorID", "WORD", "stp_ErrID"),
        ],
        out_coil_var="stp_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_fb_rung(
        "Axis Homing (MC_Home)",
        [("HMI_Sts_ServoOn", False), ("HMI_Cmd_Home", False, True)],
        "MC_Home",
        "HM",
        in_pins=[("Axis", "_sAXIS_REF", axis_name)],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "HMI_Sts_HomeBusy"),
            ("CommandAborted", "BOOL", "HMI_Sts_HomeAborted"),
            ("Error", "BOOL", "HMI_Sts_HomeErr"),
            ("ErrorID", "WORD", "HMI_Sts_HomeErrID"),
        ],
        out_coil_var="HMI_Sts_HomeDone",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_series_rung(
        "Manual Jog Reverse Interlock",
        [
            ("HMI_Sts_ServoOn", False),
            ("HMI_Cmd_JogRev", False),
            ("HMI_Cmd_JogFwd", True),
            ("HMI_Cmd_Stop", True),
            ("HMI_Sts_EStop", True),
        ],
        "jog_RevPerm",
    )
    lb.add_fb_rung(
        "Manual Jog (MC_MoveJog)",
        [
            ("HMI_Sts_ServoOn", False),
            ("HMI_Cmd_JogFwd", False),
            ("HMI_Cmd_JogRev", True),
            ("HMI_Cmd_Stop", True),
            ("HMI_Sts_EStop", True),
        ],
        "MC_MoveJog",
        "fbJog",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("NegativeEnable", "BOOL", "jog_RevPerm"),
            ("Velocity", "LREAL", "HMI_Param_TargetVel"),
            ("Acceleration", "LREAL", "HMI_Param_Accel"),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("CommandAborted", "BOOL", "jog_Ca"),
            ("Error", "BOOL", "jog_Err"),
            ("ErrorID", "WORD", "jog_ErrID"),
        ],
        out_coil_var="jog_Busy",
        in_power_pin="PositiveEnable",
        out_power_pin="Busy",
    )
    lb.add_fb_rung(
        "Relative Move (MC_MoveRelative)",
        [("HMI_Sts_ServoOn", False), ("HMI_Cmd_MoveRel", False, True)],
        "MC_MoveRelative",
        "mvr",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Distance", "LREAL", "HMI_Param_TargetPos"),
            ("Velocity", "LREAL", "HMI_Param_TargetVel"),
            ("Acceleration", "LREAL", "HMI_Param_Accel"),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
            ("Jerk", "LREAL", "HMI_Param_Jerk"),
            ("BufferMode", "_eMC_BUFFER_MODE", ""),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "HMI_Sts_MoveBusy"),
            ("Active", "BOOL", "HMI_Sts_MoveActive"),
            ("CommandAborted", "BOOL", "HMI_Sts_MoveAborted"),
            ("Error", "BOOL", "HMI_Sts_MoveErr"),
            ("ErrorID", "WORD", "HMI_Sts_MoveErrID"),
        ],
        out_coil_var="HMI_Sts_MoveDone",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_fb_rung(
        "Absolute Move (MC_MoveAbsolute)",
        [("HMI_Sts_ServoOn", False), ("HMI_Cmd_MoveAbs", False, True)],
        "MC_MoveAbsolute",
        "fbMoveAbs",
        in_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Position", "LREAL", "HMI_Param_TargetPos"),
            ("Velocity", "LREAL", "HMI_Param_TargetVel"),
            ("Acceleration", "LREAL", "HMI_Param_Accel"),
            ("Deceleration", "LREAL", "HMI_Param_Decel"),
            ("Jerk", "LREAL", "HMI_Param_Jerk"),
            ("Direction", "_eMC_DIRECTION", ""),
            ("BufferMode", "_eMC_BUFFER_MODE", ""),
        ],
        out_pins=[
            ("Axis", "_sAXIS_REF", axis_name),
            ("Busy", "BOOL", "abs_Busy"),
            ("Active", "BOOL", "abs_Actv"),
            ("CommandAborted", "BOOL", "abs_Ca"),
            ("Error", "BOOL", "abs_Err"),
            ("ErrorID", "WORD", "abs_ErrID"),
        ],
        out_coil_var="abs_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )

    # MOVE telemetry rungs
    # Pure-LD note: HMI_Act_FollowErr is declared/published in globals and populated in ST
    # (sysmac_plc/HMI_Interface.st); pure-LD templates keep it published-only until SUB XML is F7-verified.
    lb.add_move_rung("Actual Position Telemetry", f"{axis_name}.Act.Pos", "HMI_Act_Pos", "LREAL")
    lb.add_move_rung("Actual Velocity Telemetry", f"{axis_name}.Act.Vel", "HMI_Act_Vel", "LREAL")
    lb.add_move_rung("Actual Torque Telemetry", f"{axis_name}.Act.Trq", "HMI_Act_Torque", "LREAL")
    lb.add_move_rung("Axis Error Code Telemetry", f"{axis_name}.MFaultLvl.Code", "HMI_Sts_ErrorID", "WORD")


def _add_three_servo_sequence_rungs(
    lb: LadderBuilder | NdjsonLadderBuilder,
    *,
    max_rpm: float,
    pulses_per_rev: float,
    ramp_seconds: float,
) -> None:
    velocity = pulses_per_rev * max_rpm / 60.0
    ramp = velocity / ramp_seconds
    velocity_lit = f"LREAL#{velocity:.1f}"
    ramp_lit = f"LREAL#{ramp:.1f}"
    axes = [(1, "MC_Axis000"), (2, "MC_Axis001"), (3, "MC_Axis002")]

    start_cond = [
        ("HMI_Btn_Start", False, True),
        ("StopReq", True),
        ("HMI_Sts_Running", True),
        ("MC_Axis000.MFaultLvl.Active", True),
        ("MC_Axis001.MFaultLvl.Active", True),
        ("MC_Axis002.MFaultLvl.Active", True),
        ("MC_Axis000.DrvStatus.DrvAlarm", True),
        ("MC_Axis001.DrvStatus.DrvAlarm", True),
        ("MC_Axis002.DrvStatus.DrvAlarm", True),
    ]
    lb.add_series_rung("Start edge pulse (prevents same-scan self-blocking)", start_cond, "StartPulse")
    start = [("StartPulse", False)]
    lb.add_series_rung("Start requests servo power", start, "PowerReq", set_coil=True)
    lb.add_series_rung("Start defaults to clockwise", start, "HMI_Sts_DirCW", set_coil=True)
    lb.add_series_rung("Start clears counterclockwise state", start, "HMI_Sts_DirCCW", reset_coil=True)
    lb.add_series_rung("Start sequence and auto-enable servos", start, "HMI_Sts_Running", set_coil=True)

    lb.add_series_rung(
        "Servo On requests power",
        [("HMI_Cmd_ServoOn", False, True), ("StopReq", True)],
        "PowerReq",
        set_coil=True,
    )
    stop = [("HMI_Btn_Stop", False, True)]
    lb.add_series_rung("Stop latches controlled-stop request", stop, "StopReq", set_coil=True)
    lb.add_series_rung("Stop clears running state", stop, "HMI_Sts_Running", reset_coil=True)
    lb.add_series_rung("Stop clears clockwise state", stop, "HMI_Sts_DirCW", reset_coil=True)
    lb.add_series_rung("Stop clears counterclockwise state", stop, "HMI_Sts_DirCCW", reset_coil=True)

    for motor, axis in axes:
        suffix = f"M{motor}"
        for fault_sig, label in (
            (f"{axis}.MFaultLvl.Active", "axis fault"),
            (f"{axis}.DrvStatus.DrvAlarm", "drive alarm"),
        ):
            cond = [(fault_sig, False)]
            lb.add_series_rung(f"{suffix} {label} clears running state", cond, "HMI_Sts_Running", reset_coil=True)
            lb.add_series_rung(f"{suffix} {label} clears CW state", cond, "HMI_Sts_DirCW", reset_coil=True)
            lb.add_series_rung(f"{suffix} {label} clears CCW state", cond, "HMI_Sts_DirCCW", reset_coil=True)
            lb.add_series_rung(
                f"{suffix} {label} latches controlled-stop request",
                [("PowerReq", False), (fault_sig, False)],
                "StopReq",
                set_coil=True,
            )

    all_stopped = [
        ("M1_StoppedOk", False),
        ("M2_StoppedOk", False),
        ("M3_StoppedOk", False),
    ]
    lb.add_series_rung(
        "Disable servo power after all axes stop",
        all_stopped,
        "PowerReq",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Clear stop request after all axes stop",
        all_stopped,
        "StopReq",
        reset_coil=True,
    )

    for motor, axis in axes:
        suffix = f"M{motor}"
        lb.add_fb_rung(
            f"Servo power {suffix} ({axis})",
            [("PowerReq", False)],
            "MC_Power",
            f"fbPwr_{suffix}",
            in_pins=[("Axis", "_sAXIS_REF", axis)],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"pwrBusy_{suffix}"),
                ("Error", "BOOL", f"pwrErr_{suffix}"),
                ("ErrorID", "WORD", f"pwrErrID_{suffix}"),
            ],
            out_coil_var=f"{suffix}_PwrOk",
            in_power_pin="Enable",
            out_power_pin="Status",
        )
    lb.add_series_rung(
        "All three servo axes powered",
        [("M1_PwrOk", False), ("M2_PwrOk", False), ("M3_PwrOk", False)],
        "HMI_Sts_AllPowered",
    )

    lb.add_series_rung(
        "All three motors at maximum speed clockwise",
        [("M1_AtMax_CW", False), ("M2_AtMax_CW", False), ("M3_AtMax_CW", False)],
        "AllAtMax_CW",
    )
    lb.add_series_rung(
        "All three motors at maximum speed counterclockwise",
        [("M1_AtMax_CCW", False), ("M2_AtMax_CCW", False), ("M3_AtMax_CCW", False)],
        "AllAtMax_CCW",
    )

    to_ccw = [
        ("HMI_Sts_Running", False),
        ("HMI_Sts_RevPermissive", False),
        ("AllAtMax_CW", False),
        ("HMI_Cmd_CCW", False, True),
    ]
    lb.add_series_rung("Allow CCW request only at full CW speed", to_ccw, "HMI_Sts_DirCCW", set_coil=True)
    lb.add_series_rung("CCW request clears CW state", to_ccw, "HMI_Sts_DirCW", reset_coil=True)
    to_cw = [
        ("HMI_Sts_Running", False),
        ("HMI_Sts_RevPermissive", False),
        ("AllAtMax_CCW", False),
        ("HMI_Cmd_CW", False, True),
    ]
    lb.add_series_rung("Allow CW request only at full CCW speed", to_cw, "HMI_Sts_DirCW", set_coil=True)
    lb.add_series_rung("CW request clears CCW state", to_cw, "HMI_Sts_DirCCW", reset_coil=True)

    for motor, axis in axes:
        prior_at_max = [] if motor == 1 else [(f"M{motor - 1}_AtMax_CW", False)]
        lb.add_fb_rung(
            f"Start CW sequence M{motor} ({axis})",
            [("HMI_Sts_Running", False), ("HMI_Sts_AllPowered", False), ("HMI_Sts_DirCW", False), *prior_at_max],
            "MC_MoveVelocity",
            f"fbVel{motor}_CW",
            in_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Velocity", "LREAL", velocity_lit),
                ("Acceleration", "LREAL", ramp_lit),
                ("Deceleration", "LREAL", ramp_lit),
                ("Jerk", "LREAL", "LREAL#0.0"),
                ("Direction", "_eMC_DIRECTION", "_eMC_DIRECTION#_mcPositiveDirection"),
                ("BufferMode", "_eMC_BUFFER_MODE", "_eMC_BUFFER_MODE#_mcAborting"),
            ],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"velBusy_M{motor}_CW"),
                ("Active", "BOOL", f"velActive_M{motor}_CW"),
                ("CommandAborted", "BOOL", f"velAborted_M{motor}_CW"),
                ("Error", "BOOL", f"velErr_M{motor}_CW"),
                ("ErrorID", "WORD", f"velErrID_M{motor}_CW"),
            ],
            out_coil_var=f"M{motor}_AtMax_CW",
            in_power_pin="Execute",
            out_power_pin="InVelocity",
        )
    for motor, axis in axes:
        lb.add_fb_rung(
            f"Reverse CCW simultaneously M{motor} ({axis})",
            [("HMI_Sts_Running", False), ("HMI_Sts_AllPowered", False), ("HMI_Sts_DirCCW", False)],
            "MC_MoveVelocity",
            f"fbVel{motor}_CCW",
            in_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Velocity", "LREAL", velocity_lit),
                ("Acceleration", "LREAL", ramp_lit),
                ("Deceleration", "LREAL", ramp_lit),
                ("Jerk", "LREAL", "LREAL#0.0"),
                ("Direction", "_eMC_DIRECTION", "_eMC_DIRECTION#_mcNegativeDirection"),
                ("BufferMode", "_eMC_BUFFER_MODE", "_eMC_BUFFER_MODE#_mcAborting"),
            ],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"velBusy_M{motor}_CCW"),
                ("Active", "BOOL", f"velActive_M{motor}_CCW"),
                ("CommandAborted", "BOOL", f"velAborted_M{motor}_CCW"),
                ("Error", "BOOL", f"velErr_M{motor}_CCW"),
                ("ErrorID", "WORD", f"velErrID_M{motor}_CCW"),
            ],
            out_coil_var=f"M{motor}_AtMax_CCW",
            in_power_pin="Execute",
            out_power_pin="InVelocity",
        )

    for motor, _axis in axes:
        suffix = f"M{motor}"
        lb.add_series_rung(
            f"Clear {suffix} at-speed status while stopped",
            [("HMI_Sts_Running", True)],
            f"HMI_Sts_{suffix}_AtMax",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Clear {suffix} CW at-speed status below target",
            [("HMI_Sts_DirCW", False), (f"{suffix}_AtMax_CW", True)],
            f"HMI_Sts_{suffix}_AtMax",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Clear {suffix} CCW at-speed status below target",
            [("HMI_Sts_DirCCW", False), (f"{suffix}_AtMax_CCW", True)],
            f"HMI_Sts_{suffix}_AtMax",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Set {suffix} at-speed status CW",
            [("HMI_Sts_DirCW", False), (f"{suffix}_AtMax_CW", False)],
            f"HMI_Sts_{suffix}_AtMax",
            set_coil=True,
        )
        lb.add_series_rung(
            f"Set {suffix} at-speed status CCW",
            [("HMI_Sts_DirCCW", False), (f"{suffix}_AtMax_CCW", False)],
            f"HMI_Sts_{suffix}_AtMax",
            set_coil=True,
        )

    lb.add_series_rung(
        "Clear reversal permissive while stopped",
        [("HMI_Sts_Running", True)],
        "HMI_Sts_RevPermissive",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Clear CW reversal permissive below maximum speed",
        [("HMI_Sts_DirCW", False), ("AllAtMax_CW", True)],
        "HMI_Sts_RevPermissive",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Clear CCW reversal permissive below maximum speed",
        [("HMI_Sts_DirCCW", False), ("AllAtMax_CCW", True)],
        "HMI_Sts_RevPermissive",
        reset_coil=True,
    )
    lb.add_series_rung(
        "Enable reversal permissive at maximum CW speed",
        [("HMI_Sts_Running", False), ("HMI_Sts_DirCW", False), ("AllAtMax_CW", False)],
        "HMI_Sts_RevPermissive",
        set_coil=True,
    )
    lb.add_series_rung(
        "Enable reversal permissive at maximum CCW speed",
        [("HMI_Sts_Running", False), ("HMI_Sts_DirCCW", False), ("AllAtMax_CCW", False)],
        "HMI_Sts_RevPermissive",
        set_coil=True,
    )

    for motor, axis in axes:
        suffix = f"M{motor}"
        lb.add_fb_rung(
            f"Controlled stop {suffix} ({axis})",
            [("StopReq", False), (f"{axis}.Status.ErrorStop", True), (f"{axis}.Status.Disabled", True)],
            "MC_Stop",
            f"fbStop_{suffix}",
            in_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Deceleration", "LREAL", ramp_lit),
                ("Jerk", "LREAL", "LREAL#0.0"),
                ("BufferMode", "_eMC_BUFFER_MODE", "_eMC_BUFFER_MODE#_mcAborting"),
            ],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"stopBusy_{suffix}"),
                ("CommandAborted", "BOOL", f"stopAborted_{suffix}"),
                ("Error", "BOOL", f"stopErr_{suffix}"),
                ("ErrorID", "WORD", f"stopErrID_{suffix}"),
            ],
            out_coil_var=f"StopDone_{suffix}",
            in_power_pin="Execute",
            out_power_pin="Done",
        )
        lb.add_series_rung(
            f"Reset {suffix} stopped flag when StopReq inactive",
            [("StopReq", True)],
            f"{suffix}_StoppedOk",
            reset_coil=True,
        )
        lb.add_series_rung(
            f"Mark {suffix} stopped when MC_Stop Done",
            [(f"StopDone_{suffix}", False)],
            f"{suffix}_StoppedOk",
            set_coil=True,
        )
        lb.add_series_rung(
            f"Mark {suffix} stopped on ErrorStop (avoid MC_Stop deadlock)",
            [("StopReq", False), (f"{axis}.Status.ErrorStop", False)],
            f"{suffix}_StoppedOk",
            set_coil=True,
        )
        lb.add_series_rung(
            f"Mark {suffix} stopped when Disabled (avoid MC_Stop deadlock)",
            [("StopReq", False), (f"{axis}.Status.Disabled", False)],
            f"{suffix}_StoppedOk",
            set_coil=True,
        )
    for motor, axis in axes:
        suffix = f"M{motor}"
        lb.add_fb_rung(
            f"Reset servo axis {suffix} ({axis})",
            [("HMI_Btn_Reset", False, True)],
            "MC_Reset",
            f"fbReset_{suffix}",
            in_pins=[("Axis", "_sAXIS_REF", axis)],
            out_pins=[
                ("Axis", "_sAXIS_REF", axis),
                ("Busy", "BOOL", f"resetBusy_{suffix}"),
                ("Error", "BOOL", f"resetErr_{suffix}"),
                ("ErrorID", "WORD", f"resetErrID_{suffix}"),
            ],
            out_coil_var=f"ResetDone_{suffix}",
            in_power_pin="Execute",
            out_power_pin="Done",
        )


def op_build_ladder(
    proj: Project,
    template: str = "3wire-servo",
    *,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
    axis_name: str = "MC_Axis000",
    backend: str = "auto",
    parallel_latch: bool = False,
    max_rpm: float = 3000.0,
    pulses_per_rev: float = 1_048_576.0,
    ramp_seconds: float = 10.0,
) -> list[str]:
    """Generate a pure-Ladder (LD-only) section (v1.30 XML or v1.40+ NDJSON) and sync all tables."""
    templates = ("3wire", "servo", "3wire-servo", "3servo-sequence")
    if template not in templates:
        raise Smc2Error(f"Unknown ladder template '{template}' (expected {', '.join(templates)}).")
    if backend not in ("auto", "xml", "ndjson"):
        raise Smc2Error(f"Unknown ladder backend '{backend}' (expected auto, xml, or ndjson).")
    if template == "3servo-sequence" and any(
        not math.isfinite(value) or value <= 0
        for value in (max_rpm, pulses_per_rev, ramp_seconds)
    ):
        raise Smc2Error("3servo-sequence max RPM, pulses per revolution, and ramp seconds must be finite and > 0.")

    xml_ladder_entry: str | None = None
    ndjson_ladder_entry: str | None = None
    text_exts = (".xml", ".txt", ".ld", ".st", ".json")
    for info in proj.infos:
        low_name = info.filename.lower()
        if not low_name.endswith(text_exts):
            continue
        txt = proj.data[info.filename].decode("utf-8-sig", errors="ignore")
        if xml_ladder_entry is None and low_name.endswith(".xml") and "<LadderDiagram" in txt:
            xml_ladder_entry = info.filename
        first_line = txt.lstrip().splitlines()[0] if txt.strip() else ""
        if ndjson_ladder_entry is None and first_line.startswith("{") and '"CLs"' in first_line:
            ndjson_ladder_entry = info.filename
        if backend == "xml" and xml_ladder_entry is not None:
            break
        if backend == "ndjson" and ndjson_ladder_entry is not None:
            break
        if backend == "auto" and xml_ladder_entry is not None and ndjson_ladder_entry is not None:
            break

    resolved_backend = backend
    if resolved_backend == "auto":
        resolved_backend = "ndjson" if (ndjson_ladder_entry and not xml_ladder_entry) else "xml"

    ladder_entry = ndjson_ladder_entry or xml_ladder_entry if resolved_backend == "ndjson" else xml_ladder_entry
    if ladder_entry is None:
        raise Smc2Error("No <LadderDiagram> XML or NDJSON ladder entry found in baseline .smc2 archive.")

    log: list[str] = []
    rows: list[dict[str, str]] = []
    if template in ("servo", "3wire-servo"):
        rows.extend(_standard_hmi_global_rows())
    if template == "3servo-sequence":
        rows.extend(_three_servo_sequence_global_rows())
    if template in ("3wire", "3wire-servo"):
        for name, dtype, init, comment in THREE_WIRE_GLOBALS:
            rows.append(
                {
                    "Name": name,
                    "Data Type": dtype,
                    "Initial Value": init,
                    "Network Publish": "Publish Only",
                    "Comment": comment,
                }
            )

    has_xml_tables = any(t.is_global and not t.is_slwd for t in proj.tables())
    if has_xml_tables and template in ("servo", "3wire-servo"):
        global_vars = {v.name: v for t in proj.tables() if t.is_global for v in t.vars}
        if axis_name not in global_vars:
            raise Smc2Error(
                f"{template} baseline is missing configured axis global '{axis_name}' in VAR_GLOBAL."
            )
        if global_vars[axis_name].data_type != "_sAXIS_REF":
            raise Smc2Error(
                f"{template} axis global '{axis_name}' must use _sAXIS_REF "
                f"(found '{global_vars[axis_name].data_type}')."
            )
    if template == "3servo-sequence":
        if not has_xml_tables:
            raise Smc2Error("3servo-sequence requires an XML VAR_GLOBAL table and three configured servo axes.")
        global_vars = {v.name: v for t in proj.tables() if t.is_global for v in t.vars}
        axis_names = [f"MC_Axis{idx:03d}" for idx in range(3)]
        missing_axes = [name for name in axis_names if name not in global_vars]
        if missing_axes:
            raise Smc2Error(
                "3servo-sequence baseline is missing configured axis globals: " + ", ".join(missing_axes)
            )
        wrong_axis_types = [name for name in axis_names if global_vars[name].data_type != "_sAXIS_REF"]
        if wrong_axis_types:
            raise Smc2Error(
                "3servo-sequence axis globals must use _sAXIS_REF: " + ", ".join(wrong_axis_types)
            )
    if has_xml_tables:
        log.extend(_op_sync_global(proj, rows, publish_value))
        if template in ("servo", "3wire-servo"):
            log.extend(_ensure_local_vars(proj, SERVO_LOCAL_VARS))
        elif template == "3servo-sequence":
            log.extend(_ensure_local_vars(proj, _three_servo_sequence_local_vars()))
    else:
        # Patch v1.40+ [SLWD version=1.0] variable tables if present
        for info in proj.infos:
            raw = proj.data[info.filename]
            txt = raw.decode("utf-8-sig", errors="ignore")
            if not is_slwd_text(txt) or "_EN=Variables" not in txt:
                continue
            if "+GN=VAR_GLOBAL" in txt:
                patched = patch_slwd_variables(txt, "VAR_GLOBAL", rows)
                if patched != txt:
                    proj.edited[info.filename] = patched.encode("utf-8")
                    log.append(f"patched SLWD VAR_GLOBAL in {info.filename.split('/')[-1]}")
            elif "+GN=VAR_EXTERNAL" in txt or "+GN=VAR" in txt:
                ext_rows = [
                    {**r, "Network Publish": "NoPublication", "Initial Value": ""}
                    for r in rows
                ]
                patched = patch_slwd_variables(txt, "VAR_EXTERNAL", ext_rows)
                if template in ("servo", "3wire-servo"):
                    local_rows = [
                        {"Name": n, "Data Type": dt, "Initial Value": "", "Network Publish": "NoPublication"}
                        for n, dt in SERVO_LOCAL_VARS
                    ]
                    patched = patch_slwd_variables(patched, "VAR", local_rows)
                elif template == "3servo-sequence":
                    local_rows = [
                        {"Name": n, "Data Type": dt, "Initial Value": "", "Network Publish": "NoPublication"}
                        for n, dt in _three_servo_sequence_local_vars()
                    ]
                    patched = patch_slwd_variables(patched, "VAR", local_rows)
                if patched != txt:
                    proj.edited[info.filename] = patched.encode("utf-8")
                    log.append(f"patched SLWD VAR/VAR_EXTERNAL in {info.filename.split('/')[-1]}")

    lb: LadderBuilder | NdjsonLadderBuilder = (
        NdjsonLadderBuilder() if resolved_backend == "ndjson" else LadderBuilder()
    )
    if template in ("3wire", "3wire-servo"):
        _add_3wire_rungs(lb, parallel_latch=parallel_latch)
    if template in ("servo", "3wire-servo"):
        _add_servo_rungs(lb, axis_name, include_3wire=(template == "3wire-servo"))
    if template == "3servo-sequence":
        _add_three_servo_sequence_rungs(
            lb,
            max_rpm=max_rpm,
            pulses_per_rev=pulses_per_rev,
            ramp_seconds=ramp_seconds,
        )

    if isinstance(lb, NdjsonLadderBuilder):
        ndjson_str = lb.to_ndjson()
        NdjsonLadderBuilder.parse_ndjson(ndjson_str)
        proj.edited[ladder_entry] = ndjson_str.encode("utf-8")
        log.append(f"generated {len(lb._rungs)} NDJSON rungs ({template}) in {ladder_entry.split('/')[-1]}")
    else:
        xml_str = lb.to_xml()
        _safe_xml_fromstring(xml_str.encode("utf-8"))
        proj.edited[ladder_entry] = xml_str.encode("utf-8-sig")
        log.append(f"generated {len(lb._rungs)} pure-ladder rungs ({template}) in {ladder_entry.split('/')[-1]}")

    if has_xml_tables:
        referenced = {r["Name"] for r in rows}
        if template in ("servo", "3wire-servo"):
            referenced.add(axis_name)
        elif template == "3servo-sequence":
            referenced.update(f"MC_Axis{idx:03d}" for idx in range(3))
        log.extend(_sync_var_external(proj, referenced))
        log.extend(_update_section_mc_mcr(proj, using_mc_mcr=False))
    return log
