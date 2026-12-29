"""Pure-Python single-axis and multi-axis servo motion simulator for SoftHMI."""

from __future__ import annotations

import math
import random
from typing import Any

from axis_manager import SHARED_STATION_TAG_KEYS
from g5_catalog import (
    G5_MAGIC_ABS_ENC_SETUP,
    G5_MAGIC_CLEAR_HISTORY,
    G5_MAGIC_CONFIG_APPLY,
    G5_MAGIC_ERROR_RESET,
    G5_MAGIC_RESTORE_DEFAULTS,
    G5_MAGIC_SAVE_EEPROM,
    G5_VENDOR_ID,
    G5Capabilities,
    decode_unit_version,
    lookup_drive_by_model,
    validate_homing_method,
    validate_mode_for_version,
    validate_sdo_write,
)
from tag_profiles import DEFAULT_TAG_PROFILE, ESTOP_STATUS_TAG, TAG_PROFILES
from unit_scaler import DEFAULT_PULSES_PER_REV, MAX_MOTOR_RPM

STANDARD_SIMULATION_MODEL = "standard"
THREE_SERVO_SEQUENCE_SIMULATION_MODEL = "three_servo_sequence"


class MotionSimulator:
    """Realistic pure-Python axis simulator matching Section0 ladder interlocks."""

    SOFT_LIMIT_UNITS = 5_000_000.0
    WATCHDOG_TIMEOUT_S = 1.0

    def __init__(
        self,
        tags: dict[str, str] | None = None,
        *,
        soft_limit_units: float | None = None,
    ) -> None:
        self.t = tags or TAG_PROFILES[DEFAULT_TAG_PROFILE]
        self.soft_limit_units = (
            self.SOFT_LIMIT_UNITS if soft_limit_units is None else float(soft_limit_units)
        )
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
        self._move_target = 0.0
        self._move_active = False
        self._move_done = False
        self._move_aborted = False
        self._homing_active = False
        self._home_done = False
        self._home_aborted = False
        self._stopping = False
        self._prev_vel = 0.0
        self._active_injected_faults: set[str] = set()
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
            (0x3730, 0): 300,     # Pn730: Pos torque limit
            (0x3731, 0): 300,     # Pn731: Neg torque limit
            (0x3739, 0): 2097152, # Pn739: Following error window (2 rev @ 1,048,576 counts/rev)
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
            self._clear_resettable_injected_faults()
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

    @property
    def active_injected_faults(self) -> frozenset[str]:
        return frozenset(self._active_injected_faults)

    def inject_fault(self, error_id: int | str, drive_fault: bool = False, axis: int = 1) -> None:
        """Inject a numeric G5 fault or a named offline training fault."""
        if axis != 1:
            raise ValueError("single-axis simulator only supports axis 1")
        if isinstance(error_id, str):
            fault_kind = error_id
            supported = {"overcurrent", "following_error", "positive_limit", "negative_limit", "estop"}
            if fault_kind not in supported:
                raise ValueError(f"unknown fault kind: {fault_kind}")
            if fault_kind == "estop":
                self.set_estop(True)
            elif fault_kind == "overcurrent":
                self._halt_motion()
                self.tags[self.t["sts_axis_error"]] = True
                self.tags[self.t["sts_drive_fault"]] = True
                self.tags[self.t["sts_error_id"]] = 0x2310
            elif fault_kind == "following_error":
                self._halt_motion()
                self.tags[self.t["sts_axis_error"]] = True
                self.tags[self.t["sts_drive_fault"]] = False
                self.tags[self.t["sts_error_id"]] = 0x4310
                self._follow_err = float(self._sdo_store.get((0x3739, 0), 2097152)) + 1.0
            else:
                self._halt_motion()
                self.tags[self.t["sts_axis_error"]] = True
                self.tags[self.t["sts_drive_fault"]] = False
                positive = fault_kind == "positive_limit"
                self.tags[self.t["sts_error_id"]] = 0x5431 if positive else 0x5432
                self.tags[self.t["sts_drv_pot"]] = positive
                self.tags[self.t["sts_drv_not"]] = not positive
            self._active_injected_faults.add(fault_kind)
            if fault_kind != "estop":
                self._push_diag_history(int(self.tags[self.t["sts_error_id"]]))
            return

        eid = int(error_id)
        self.tags[self.t["sts_axis_error"]] = True
        self.tags[self.t["sts_drive_fault"]] = drive_fault
        self.tags[self.t["sts_error_id"]] = eid
        self._move_active = False
        self._homing_active = False
        if eid:
            hist_code = eid if 0xF000 <= eid <= 0xF999 else (0xF000 | ((eid >> 8) & 0xFF) if eid >= 0x100 else (0xF000 | (eid & 0xFF)))
            self._push_diag_history(hist_code)

    def _halt_motion(self) -> None:
        self._move_active = False
        self._homing_active = False
        self._move_remaining = 0.0
        self.tags[self.t["act_vel"]] = 0.0
        self.tags[self.t["sts_busy"]] = False
        self.tags[self.t["sts_servo_on"]] = False

    def clear_injected_faults(self, axis: int | None = None) -> None:
        if axis is not None and axis != 1:
            raise ValueError("single-axis simulator only supports axis 1")
        if "estop" in self._active_injected_faults:
            self.set_estop(False)
        self._active_injected_faults.clear()
        self.tags[self.t["sts_axis_error"]] = False
        self.tags[self.t["sts_drive_fault"]] = False
        self.tags[self.t["sts_error_id"]] = 0
        self.tags[self.t["sts_drv_pot"]] = False
        self.tags[self.t["sts_drv_not"]] = False
        self._follow_err = 0.0

    def _clear_resettable_injected_faults(self) -> None:
        resettable = self._active_injected_faults - {"estop"}
        self._active_injected_faults.difference_update(resettable)
        if resettable:
            self.tags[self.t["sts_axis_error"]] = False
            self.tags[self.t["sts_drive_fault"]] = False
            self.tags[self.t["sts_error_id"]] = 0
            self.tags[self.t["sts_drv_pot"]] = False
            self.tags[self.t["sts_drv_not"]] = False
            self._follow_err = 0.0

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
            self._active_injected_faults.add("estop")
            self._move_active = False
            self._homing_active = False
            self._move_remaining = 0.0
            for key in ("cmd_jog_fwd", "cmd_jog_rev", "cmd_move_rel", "cmd_move_abs", "cmd_home"):
                self.tags[self.t[key]] = False
            self._push_diag_history(0xF030)
        else:
            self._active_injected_faults.discard("estop")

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
            for key in (
                "cmd_jog_fwd",
                "cmd_jog_rev",
                "cmd_move_rel",
                "cmd_move_abs",
                "cmd_home",
                "cmd_start_pg",
                "cmd_servo_on",
            ):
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
            self._clear_resettable_injected_faults()
            if abs(pos) > self.soft_limit_units:
                pos = math.copysign(self.soft_limit_units - 50.0, pos)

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
                self._move_target = pos + target_dist
            elif move_abs_rising and abs(target_dist - pos) > 0.001:
                self._move_active = True
                self._move_done = False
                self._move_aborted = False
                if self._homing_active:
                    self._home_aborted = True
                self._homing_active = False
                self._move_remaining = target_dist - pos
                self._move_target = target_dist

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
            if abs(dist_to_zero) <= 0.5 and abs(vel) <= param_decel * dt:
                pos = 0.0
                vel = 0.0
                self._homing_active = False
                self._home_done = True
                self.tags[self.t["sts_homed"]] = True
                desired_vel = 0.0
            else:
                half_dv = 0.5 * param_decel * dt
                home_speed = min(
                    target_vel,
                    -half_dv + math.sqrt(half_dv * half_dv + 2.0 * param_decel * abs(dist_to_zero)),
                )
                desired_vel = math.copysign(home_speed, dist_to_zero)
        elif self._move_active:
            dist_to_target = self._move_target - pos
            if abs(dist_to_target) <= 0.5 and abs(vel) <= param_decel * dt:
                pos = self._move_target
                self._move_remaining = 0.0
                vel = 0.0
                self._move_active = False
                self._move_done = True
                desired_vel = 0.0
            else:
                half_dv = 0.5 * param_decel * dt
                ramp_speed = min(
                    target_vel,
                    -half_dv
                    + math.sqrt(half_dv * half_dv + 2.0 * param_decel * abs(dist_to_target)),
                )
                desired_vel = math.copysign(ramp_speed, dist_to_target)

        # Apply acceleration / deceleration limits
        if self._stopping or not servo_on:
            accel_limit = max(1500.0, param_decel * 3.0)
        elif abs(desired_vel) > abs(vel) and (desired_vel * vel >= 0):
            accel_limit = param_accel
        else:
            accel_limit = param_decel

        dv_max = accel_limit * dt
        vel_before = vel
        dv = desired_vel - vel
        if abs(dv) <= dv_max:
            vel = desired_vel
        else:
            vel += math.copysign(dv_max, dv)

        # Integrate position
        delta_pos = vel * dt
        if self._homing_active:
            crosses_zero = (
                pos == 0.0
                or (pos > 0.0 and pos + delta_pos <= 0.0)
                or (pos < 0.0 and pos + delta_pos >= 0.0)
            )
            if (abs(pos) <= 0.5 or crosses_zero) and abs(vel_before) <= param_decel * dt:
                pos = 0.0
                vel = 0.0
                delta_pos = 0.0
                self._homing_active = False
                self._home_done = True
                self.tags[self.t["sts_homed"]] = True
        elif self._move_active:
            dist_to_target = self._move_target - pos
            reaches_target = (
                dist_to_target == 0.0
                or (dist_to_target > 0.0 and pos + delta_pos >= self._move_target)
                or (dist_to_target < 0.0 and pos + delta_pos <= self._move_target)
            )
            if (abs(dist_to_target) <= 0.5 or reaches_target) and abs(
                vel_before
            ) <= param_decel * dt:
                pos = self._move_target
                vel = 0.0
                delta_pos = 0.0
                self._move_remaining = 0.0
                self._move_active = False
                self._move_done = True
            else:
                self._move_remaining = self._move_target - (pos + delta_pos)

        pos += delta_pos

        # Check simulated software overtravel limit
        if abs(pos) > self.soft_limit_units and not axis_error:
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
        elif "following_error" not in self._active_injected_faults:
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
        self.tags[self.t["sts_drv_pot"]] = pos > self.soft_limit_units
        self.tags[self.t["sts_drv_not"]] = pos < -self.soft_limit_units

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
        *,
        soft_limit_units: float | None = None,
    ) -> None:
        if not axis_tag_maps:
            axis_tag_maps = {"MC_Axis000": dict(TAG_PROFILES[DEFAULT_TAG_PROFILE])}
        self._soft_limit_units = soft_limit_units
        self._sims: dict[str, MotionSimulator] = {
            aid: MotionSimulator(tmap, soft_limit_units=soft_limit_units)
            for aid, tmap in axis_tag_maps.items()
        }
        self.active_axis_id: str = (
            active_axis_id if active_axis_id in self._sims else next(iter(self._sims))
        )
        self._axis_meta = dict(axis_meta or {})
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
        axis_meta: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if axis_meta is not None:
            self._axis_meta = dict(axis_meta)
            self._sync_sim_nodes_from_meta(axis_meta)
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
                sim = MotionSimulator(tmap, soft_limit_units=self._soft_limit_units)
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

        if tag_name not in self.active_sim.tags:
            for sim in self._sims.values():
                if tag_name in sim.tags:
                    sim.write(tag_name, value)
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

    @property
    def active_injected_faults(self) -> frozenset[str]:
        faults = set()
        for sim in self._sims.values():
            faults.update(sim.active_injected_faults)
        return frozenset(faults)

    def inject_fault(self, error_id: int | str, drive_fault: bool = False, axis: int | None = None) -> None:
        if axis is None:
            target = self.active_sim
        else:
            if axis < 1 or axis > len(self._sims):
                raise ValueError(f"axis must be between 1 and {len(self._sims)}")
            target = list(self._sims.values())[axis - 1]
        if isinstance(error_id, str) and error_id == "estop":
            self.set_estop(True)
            return
        target.inject_fault(error_id, drive_fault=drive_fault, axis=1)

    def clear_injected_faults(self, axis: int | None = None) -> None:
        if axis is None:
            for sim in self._sims.values():
                sim.clear_injected_faults(axis=1)
            return
        if axis < 1 or axis > len(self._sims):
            raise ValueError(f"axis must be between 1 and {len(self._sims)}")
        list(self._sims.values())[axis - 1].clear_injected_faults(axis=1)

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


class ThreeServoSequenceSimulator(MultiAxisSimulator):
    """Simulate the three-axis sequence generated by the ``3servo-sequence`` template."""

    REQUIRED_AXIS_IDS = ("MC_Axis000", "MC_Axis001", "MC_Axis002")
    RAMP_SECONDS = 10.0
    INPUT_TAGS = (
        "HMI_Btn_Start",
        "HMI_Btn_Stop",
        "HMI_Btn_Reset",
        "HMI_Cmd_ServoOn",
        "HMI_Cmd_CW",
        "HMI_Cmd_CCW",
    )
    STATUS_TAGS = (
        "HMI_Sts_AllPowered",
        "HMI_Sts_Running",
        "HMI_Sts_DirCW",
        "HMI_Sts_DirCCW",
        "HMI_Sts_M1_AtMax",
        "HMI_Sts_M2_AtMax",
        "HMI_Sts_M3_AtMax",
        "HMI_Sts_RevPermissive",
    )

    def __init__(
        self,
        axis_tag_maps: dict[str, dict[str, str]],
        active_axis_id: str | None = None,
        axis_meta: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(
            axis_tag_maps,
            active_axis_id,
            axis_meta=axis_meta,
            soft_limit_units=math.inf,
        )
        self._axis_meta = dict(axis_meta or {})
        self._sequence_inputs = {tag: False for tag in self.INPUT_TAGS}
        self._sequence_status = {tag: False for tag in self.STATUS_TAGS}
        self._velocities: dict[str, float] = {}
        self._positions: dict[str, float] = {}
        self._max_velocities: dict[str, float] = {}
        self._power_request = False
        self._stop_requested = False
        self._running = False
        self._direction = 0
        self._run_all_axes = False
        self.configuration_error = ""
        self._sync_sequence_axes()

    def _sync_sequence_axes(self) -> None:
        missing = [axis_id for axis_id in self.REQUIRED_AXIS_IDS if axis_id not in self._sims]
        self.configuration_error = (
            (
                "Three-servo sequence simulation requires axes "
                + ", ".join(self.REQUIRED_AXIS_IDS)
                + (f"; missing {', '.join(missing)}." if missing else ".")
            )
            if missing
            else ""
        )
        if self.configuration_error:
            self._running = False
            self._power_request = False
            self._stop_requested = False
            self._direction = 0
            self._velocities = {axis_id: 0.0 for axis_id in self._sims}
            self._positions = {
                axis_id: self._positions.get(axis_id, 0.0) for axis_id in self._sims
            }
            self._max_velocities = {}
            for axis_id, sim in self._sims.items():
                self._positions[axis_id] = float(
                    sim.tags.get(sim.t["act_pos"], self._positions[axis_id]) or 0.0
                )
                sim.tags[sim.t["act_vel"]] = 0.0
                sim.tags[sim.t["sts_servo_on"]] = False
                sim.tags[sim.t["sts_busy"]] = False
            self._publish_sequence_values()
            return

        self._velocities = {
            axis_id: self._velocities.get(axis_id, 0.0) for axis_id in self._sims
        }
        self._positions = {
            axis_id: self._positions.get(axis_id, 0.0) for axis_id in self._sims
        }
        self._max_velocities = {}
        for axis_id in self.REQUIRED_AXIS_IDS:
            meta = self._axis_meta.get(axis_id, {})
            pulses_per_rev = max(
                1.0,
                float(meta.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV),
            )
            self._max_velocities[axis_id] = pulses_per_rev * MAX_MOTOR_RPM / 60.0
        self._publish_sequence_values()

    def sync_axes(
        self,
        axis_tag_maps: dict[str, dict[str, str]],
        active_axis_id: str | None = None,
        axis_meta: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        super().sync_axes(axis_tag_maps, active_axis_id, axis_meta=axis_meta)
        self._sync_sequence_axes()

    def write(self, tag_name: str, value: Any) -> None:
        if tag_name not in self._sequence_inputs:
            super().write(tag_name, value)
            return

        previous = self._sequence_inputs[tag_name]
        current = bool(value)
        self._sequence_inputs[tag_name] = current
        rising_edge = current and not previous

        if not self.configuration_error:
            if tag_name == "HMI_Btn_Start" and rising_edge and not self._stop_requested:
                self._running = True
                self._power_request = True
                self._direction = 1
                self._run_all_axes = False
            elif tag_name == "HMI_Btn_Stop" and rising_edge:
                self._running = False
                self._stop_requested = True
                self._direction = 0
                self._run_all_axes = False
            elif tag_name == "HMI_Cmd_ServoOn" and current and not self._stop_requested:
                self._power_request = True
            elif tag_name == "HMI_Cmd_CCW" and rising_edge:
                if (
                    self._running
                    and self._direction == 1
                    and self._sequence_status["HMI_Sts_RevPermissive"]
                ):
                    self._direction = -1
                    self._run_all_axes = True
            elif tag_name == "HMI_Cmd_CW" and rising_edge:
                if (
                    self._running
                    and self._direction == -1
                    and self._sequence_status["HMI_Sts_RevPermissive"]
                ):
                    self._direction = 1
                    self._run_all_axes = True
            elif tag_name == "HMI_Btn_Reset" and rising_edge:
                for axis_id in self.REQUIRED_AXIS_IDS:
                    sim = self._sims[axis_id]
                    sim.tags[sim.t["sts_axis_error"]] = False
                    sim.tags[sim.t["sts_drive_fault"]] = False
                    sim.tags[sim.t["sts_error_id"]] = 0

        self._publish_sequence_values()

    def step(self, dt: float) -> None:
        dt = max(0.005, min(float(dt), 0.5))
        for sim in self._sims.values():
            for key in (
                "cmd_jog_fwd",
                "cmd_jog_rev",
                "cmd_move_rel",
                "cmd_move_abs",
                "cmd_home",
                "cmd_stop",
            ):
                sim.tags[sim.t[key]] = False
            sim.tags[sim.t["cmd_servo_on"]] = self._power_request
            sim.step(dt)

        if self.configuration_error:
            self._publish_sequence_values()
            return

        if bool(self.active_sim.tags.get(ESTOP_STATUS_TAG, False)) or self._has_axis_fault():
            self._running = False
            self._stop_requested = True
            self._power_request = False
            self._direction = 0

        targets = {axis_id: 0.0 for axis_id in self.REQUIRED_AXIS_IDS}
        powered_axes: dict[str, bool] = {}
        for axis_id in self.REQUIRED_AXIS_IDS:
            sim = self._sims[axis_id]
            powered = (
                self._power_request
                and bool(sim.tags.get(sim.t["sts_drv_ready"], True))
                and not self._has_axis_fault(axis_id)
            )
            sim.tags[sim.t["sts_servo_on"]] = powered
            powered_axes[axis_id] = powered

        if self._running and self._direction and all(powered_axes.values()):
            if self._run_all_axes:
                targets = {
                    axis_id: self._direction * self._max_velocities[axis_id]
                    for axis_id in self.REQUIRED_AXIS_IDS
                }
            else:
                for index, axis_id in enumerate(self.REQUIRED_AXIS_IDS):
                    if index == 0 or self._sequence_status[f"HMI_Sts_M{index}_AtMax"]:
                        targets[axis_id] = self._direction * self._max_velocities[axis_id]
                    else:
                        break

        for axis_id in self.REQUIRED_AXIS_IDS:
            sim = self._sims[axis_id]
            old_velocity = self._velocities[axis_id]
            max_velocity = self._max_velocities[axis_id]
            acceleration = max_velocity / self.RAMP_SECONDS
            delta = targets[axis_id] - old_velocity
            max_delta = acceleration * dt
            new_velocity = (
                targets[axis_id]
                if abs(delta) <= max_delta
                else old_velocity + math.copysign(max_delta, delta)
            )
            self._velocities[axis_id] = new_velocity
            self._positions[axis_id] += new_velocity * dt

            tag_map = sim.t
            sim.tags[tag_map["act_pos"]] = self._positions[axis_id]
            sim.tags[tag_map["act_vel"]] = new_velocity
            sim.tags[tag_map["act_torque"]] = min(
                100.0,
                abs(new_velocity - old_velocity) / max(acceleration * dt, 1e-9) * 100.0,
            )
            sim.tags[tag_map["sts_busy"]] = abs(new_velocity) > 1e-6

        if self._stop_requested and all(
            abs(self._velocities[axis_id]) <= 1e-6
            for axis_id in self.REQUIRED_AXIS_IDS
        ):
            self._power_request = False
            self._stop_requested = False

        if self._run_all_axes and all(
            self._at_max(axis_id, self._direction) for axis_id in self.REQUIRED_AXIS_IDS
        ):
            self._run_all_axes = False
        self._publish_sequence_values()

    def _has_axis_fault(self, axis_id: str | None = None) -> bool:
        axis_ids = (axis_id,) if axis_id else self.REQUIRED_AXIS_IDS
        for current_id in axis_ids:
            sim = self._sims.get(current_id)
            if sim is None:
                return True
            if (
                bool(sim.tags.get(sim.t["sts_axis_error"], False))
                or bool(sim.tags.get(sim.t["sts_drive_fault"], False))
                or int(sim.tags.get(sim.t["sts_error_id"], 0) or 0) != 0
            ):
                return True
        return False

    def _at_max(self, axis_id: str, direction: int) -> bool:
        velocity = self._velocities.get(axis_id, 0.0)
        max_velocity = self._max_velocities.get(axis_id, 0.0)
        return bool(
            self._running
            and direction
            and max_velocity > 0.0
            and velocity * direction >= max_velocity * 0.999
        )

    def _publish_sequence_values(self) -> None:
        all_axes_present = not self.configuration_error
        at_max = [
            all_axes_present and self._at_max(axis_id, self._direction)
            for axis_id in self.REQUIRED_AXIS_IDS
        ]
        powered = all_axes_present and self._power_request and all(
            bool(self._sims[axis_id].tags.get(self._sims[axis_id].t["sts_servo_on"], False))
            for axis_id in self.REQUIRED_AXIS_IDS
        )
        self._sequence_status.update(
            {
                "HMI_Sts_AllPowered": powered,
                "HMI_Sts_Running": self._running and all_axes_present,
                "HMI_Sts_DirCW": self._running and self._direction == 1,
                "HMI_Sts_DirCCW": self._running and self._direction == -1,
                "HMI_Sts_M1_AtMax": at_max[0],
                "HMI_Sts_M2_AtMax": at_max[1],
                "HMI_Sts_M3_AtMax": at_max[2],
                "HMI_Sts_RevPermissive": all(at_max),
            }
        )
        values = {**self._sequence_inputs, **self._sequence_status}
        for sim in self._sims.values():
            sim.tags.update(values)

    def read_all(self) -> dict[str, Any]:
        self._publish_sequence_values()
        return super().read_all()

    def set_estop(self, active: bool) -> None:
        super().set_estop(active)
        if active:
            self._running = False
            self._power_request = False
            self._stop_requested = False
            self._direction = 0
            self._run_all_axes = False
            for axis_id in self._velocities:
                self._velocities[axis_id] = 0.0
        self._publish_sequence_values()
