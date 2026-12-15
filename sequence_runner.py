"""Multi-step motion sequence & teach runner for SoftHMI."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from plc_worker import TelemetrySnapshot

STEP_TYPES: tuple[str, ...] = ("MoveRelative", "Home", "Dwell", "WaitTag", "JumpIf")
CONDITION_OPS: tuple[str, ...] = ("==", "!=", ">", ">=", "<", "<=")
STEP_TIMEOUT_S: float = 120.0

BUILTIN_SNAPSHOT_ALIASES: dict[str, str] = {
    "homed": "homed",
    "servo_on": "servo_on",
    "drv_ready": "drv_ready",
    "drv_pot": "drv_pot",
    "drv_not": "drv_not",
    "lock1": "lock1",
    "actual_pos": "actual_pos",
    "actual_vel": "actual_vel",
    "actual_torque": "actual_torque",
}


def resolve_tag_value(snap: TelemetrySnapshot, tag: str) -> Any:
    """Resolve a built-in snapshot alias or custom PLC tag value."""
    key = tag.strip()
    if not key:
        return None
    attr = BUILTIN_SNAPSHOT_ALIASES.get(key.lower())
    if attr is not None:
        return getattr(snap, attr, None)
    return snap.custom_values.get(key)


def _coerce_bool_or_float(val: Any) -> tuple[str, Any]:
    if isinstance(val, bool):
        return ("bool", val)
    if isinstance(val, (int, float)):
        return ("num", float(val))
    s = str(val).strip()
    low = s.lower()
    if low in ("true", "1", "on", "yes"):
        return ("bool", True)
    if low in ("false", "0", "off", "no"):
        return ("bool", False)
    try:
        return ("num", float(s))
    except ValueError:
        return ("str", s)


def evaluate_condition(actual: Any, op: str, expected_str: str) -> bool:
    """Evaluate ``actual <op> expected_str`` safely across bool, float, and string."""
    if actual is None:
        return False

    a_kind, a_val = ("bool", actual) if isinstance(actual, bool) else (
        ("num", float(actual)) if isinstance(actual, (int, float)) else _coerce_bool_or_float(actual)
    )
    e_kind, e_val = _coerce_bool_or_float(expected_str)

    if a_kind == "bool" and e_kind == "num" and e_val in (0.0, 1.0):
        e_kind, e_val = ("bool", bool(int(e_val)))
    elif a_kind == "num" and e_kind == "bool":
        a_kind, a_val = ("bool", bool(a_val))

    if a_kind != e_kind:
        if op == "==":
            return str(actual).strip().lower() == str(expected_str).strip().lower()
        if op == "!=":
            return str(actual).strip().lower() != str(expected_str).strip().lower()
        return False

    if op == "==":
        return a_val == e_val
    if op == "!=":
        return a_val != e_val
    if a_kind == "num":
        if op == ">":
            return a_val > e_val
        if op == ">=":
            return a_val >= e_val
        if op == "<":
            return a_val < e_val
        if op == "<=":
            return a_val <= e_val
    return False


@dataclass
class SequenceStep:
    """Single step in a SoftHMI motion sequence recipe."""

    step_type: str
    distance_pls: float = 0.0
    velocity_pls: float = 10_000.0
    accel_pls: float = 500.0
    decel_pls: float = 500.0
    dwell_s: float = 1.0
    note: str = ""
    io_tag: str = ""
    condition_op: str = "=="
    condition_value: str = "TRUE"
    jump_target: int = 1
    timeout_s: float = 10.0
    axis_id: str = ""

    def __post_init__(self) -> None:
        if self.step_type not in STEP_TYPES:
            raise ValueError(f"Unsupported step_type '{self.step_type}'. Expected one of {STEP_TYPES}.")
        self.distance_pls = float(self.distance_pls)
        self.velocity_pls = max(1.0, abs(float(self.velocity_pls)))
        self.accel_pls = max(1.0, abs(float(self.accel_pls)))
        self.decel_pls = max(1.0, abs(float(self.decel_pls)))
        self.dwell_s = max(0.0, float(self.dwell_s))
        self.note = str(self.note)
        self.io_tag = str(self.io_tag).strip()
        self.condition_op = self.condition_op if self.condition_op in CONDITION_OPS else "=="
        self.condition_value = str(self.condition_value).strip() or "TRUE"
        self.jump_target = max(1, int(self.jump_target))
        self.timeout_s = max(0.0, float(self.timeout_s))
        self.axis_id = str(self.axis_id or "").strip()

    def to_dict(self) -> dict[str, Any]:
        """Serialize step to a JSON-compatible dictionary."""
        return {
            "step_type": self.step_type,
            "distance_pls": self.distance_pls,
            "velocity_pls": self.velocity_pls,
            "accel_pls": self.accel_pls,
            "decel_pls": self.decel_pls,
            "dwell_s": self.dwell_s,
            "note": self.note,
            "io_tag": self.io_tag,
            "condition_op": self.condition_op,
            "condition_value": self.condition_value,
            "jump_target": self.jump_target,
            "timeout_s": self.timeout_s,
            "axis_id": self.axis_id,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SequenceStep:
        """Deserialize step from a dictionary with safe defaults."""
        stype = str(raw.get("step_type", "MoveRelative"))
        if stype not in STEP_TYPES:
            stype = "MoveRelative"
        return cls(
            step_type=stype,
            distance_pls=float(raw.get("distance_pls", 0.0)),
            velocity_pls=float(raw.get("velocity_pls", 10_000.0)),
            accel_pls=float(raw.get("accel_pls", 500.0)),
            decel_pls=float(raw.get("decel_pls", 500.0)),
            dwell_s=float(raw.get("dwell_s", 1.0)),
            note=str(raw.get("note", "")),
            io_tag=str(raw.get("io_tag", "")),
            condition_op=str(raw.get("condition_op", "==")),
            condition_value=str(raw.get("condition_value", "TRUE")),
            jump_target=int(raw.get("jump_target", 1)),
            timeout_s=float(raw.get("timeout_s", 10.0)),
            axis_id=str(raw.get("axis_id", "") or ""),
        )


DEFAULT_SEQUENCE: list[SequenceStep] = [
    SequenceStep("Home", note="Reference zero"),
    SequenceStep("MoveRelative", distance_pls=10_000.0, velocity_pls=10_000.0, accel_pls=5_000.0, decel_pls=5_000.0, note="+1 rev"),
    SequenceStep("Dwell", dwell_s=1.0, note="Pause 1.0 s"),
    SequenceStep("MoveRelative", distance_pls=-10_000.0, velocity_pls=10_000.0, accel_pls=5_000.0, decel_pls=5_000.0, note="-1 rev"),
    SequenceStep("Dwell", dwell_s=0.5, note="Cycle end"),
]


class SequenceRunner:
    """Deterministic state machine executing ``SequenceStep`` items against telemetry."""

    def __init__(self) -> None:
        self.steps: list[SequenceStep] = []
        self.loop: bool = False
        self.state: str = "IDLE"
        self.current_index: int = -1
        self.cycle_count: int = 0
        self.status_message: str = "Sequence: IDLE"
        self._step_started_at: float = 0.0
        self._dispatched: bool = False
        self._saw_busy: bool = False
        self._step_initial_pos: float | None = None
        self._step_initial_done: bool = False

    @property
    def is_running(self) -> bool:
        return self.state == "RUNNING"

    def start(self, steps: list[SequenceStep], loop: bool = False, now: float | None = None) -> None:
        """Start executing a copy of ``steps``."""
        if not steps:
            raise ValueError("Cannot start an empty sequence.")
        self.steps = [SequenceStep.from_dict(s.to_dict()) for s in steps]
        self.loop = bool(loop)
        self.state = "RUNNING"
        self.current_index = 0
        self.cycle_count = 0
        self._begin_step(time.monotonic() if now is None else now)

    def stop(self, reason: str = "Stopped by operator") -> None:
        """Halt sequence execution immediately."""
        if self.state == "RUNNING":
            self.state = "STOPPED"
            self.status_message = f"Sequence: {reason}"

    def _begin_step(self, now: float) -> None:
        self._step_started_at = now
        self._dispatched = False
        self._saw_busy = False
        self._step_initial_pos = None
        self._step_initial_done = False
        step = self.steps[self.current_index]
        self.status_message = (
            f"RUNNING Step {self.current_index + 1}/{len(self.steps)}: "
            f"{step.step_type} (Cycle {self.cycle_count + 1})"
        )

    def _advance(self, now: float) -> None:
        if self.current_index + 1 < len(self.steps):
            self.current_index += 1
            self._begin_step(now)
            return
        self.cycle_count += 1
        if self.loop:
            self.current_index = 0
            self._begin_step(now)
            return
        self.state = "COMPLETED"
        self.current_index = -1
        self.status_message = f"Sequence: COMPLETED ({self.cycle_count} cycle)"

    def tick(self, snap: TelemetrySnapshot, now: float | None = None) -> dict[str, Any] | None:
        """Advance sequence state from latest ``TelemetrySnapshot`` and return optional command."""
        if self.state != "RUNNING":
            return None

        t_now = time.monotonic() if now is None else now
        if getattr(snap, "estop_active", False):
            self.state = "FAULTED"
            self.status_message = "Sequence: FAULTED — Hardwired E-Stop active"
            return None
        step = self.steps[self.current_index]
        target_st = (
            snap.all_axes_status.get(step.axis_id)
            if step.axis_id and isinstance(getattr(snap, "all_axes_status", None), dict)
            else None
        )
        ax_servo_on = bool(target_st["servo_on"]) if target_st is not None else snap.servo_on
        ax_fault = bool(target_st["fault"]) if target_st is not None else (
            snap.axis_error or snap.drive_fault or snap.error_id != 0
        )
        ax_error_id = int(target_st.get("error_id", 0) or 0) if target_st is not None else snap.error_id
        ax_busy = bool(target_st["busy"]) if target_st is not None else snap.busy
        ax_homed = bool(target_st["homed"]) if target_st is not None else snap.homed
        ax_pos = float(target_st["pos"]) if target_st is not None else float(snap.actual_pos)

        if not ax_servo_on or ax_fault:
            self.state = "FAULTED"
            reason = "Servo disabled" if not ax_servo_on else f"Axis fault (0x{ax_error_id:04X})"
            self.status_message = f"Sequence: FAULTED — {reason}"
            return None

        elapsed = t_now - self._step_started_at

        if ax_busy:
            self._saw_busy = True

        if step.step_type == "Dwell":
            if elapsed >= step.dwell_s:
                self._advance(t_now)
            return None

        if step.step_type == "WaitTag":
            actual = resolve_tag_value(snap, step.io_tag)
            if evaluate_condition(actual, step.condition_op, step.condition_value):
                self._advance(t_now)
            elif step.timeout_s > 0.0 and elapsed >= step.timeout_s:
                self.state = "FAULTED"
                self.status_message = (
                    f"Sequence: FAULTED — Step {self.current_index + 1} WaitTag '{step.io_tag}' timed out"
                )
            return None

        if step.step_type == "JumpIf":
            actual = resolve_tag_value(snap, step.io_tag)
            if evaluate_condition(actual, step.condition_op, step.condition_value):
                self.current_index = max(0, min(len(self.steps) - 1, step.jump_target - 1))
                self._begin_step(t_now)
            else:
                self._advance(t_now)
            return None

        if elapsed > STEP_TIMEOUT_S:
            self.state = "FAULTED"
            self.status_message = f"Sequence: FAULTED — Step {self.current_index + 1} timed out"
            return None

        if step.step_type == "Home":
            if not self._dispatched:
                self._dispatched = True
                self._step_initial_done = bool(ax_homed or (snap.home_done if target_st is None else False))
                cmd: dict[str, Any] = {"action": "home"}
                if step.axis_id:
                    cmd["axis_id"] = step.axis_id
                return cmd
            done_now = ax_homed or (snap.home_done if target_st is None else False)
            if (self._saw_busy and not ax_busy) or (
                elapsed >= 0.5 and not ax_busy and done_now and not self._step_initial_done
            ):
                self._advance(t_now)
            return None

        if step.step_type == "MoveRelative":
            if not self._dispatched:
                self._dispatched = True
                self._step_initial_pos = ax_pos
                self._step_initial_done = bool(snap.move_done) if target_st is None else False
                cmd = {
                    "action": "move_rel",
                    "distance_pls": step.distance_pls,
                    "velocity_pls": step.velocity_pls,
                    "accel_pls": step.accel_pls,
                    "decel_pls": step.decel_pls,
                }
                if step.axis_id:
                    cmd["axis_id"] = step.axis_id
                return cmd
            pos_moved = self._step_initial_pos is not None and abs(ax_pos - self._step_initial_pos) >= 1.0
            if (
                (self._saw_busy and not ax_busy)
                or abs(step.distance_pls) < 1e-6
                or (
                    elapsed >= 0.5
                    and not ax_busy
                    and (((snap.move_done if target_st is None else False) and not self._step_initial_done) or pos_moved)
                )
            ):
                self._advance(t_now)
            return None

        return None


def save_sequence_json(path: Path, steps: list[SequenceStep]) -> None:
    """Save sequence steps to a JSON recipe file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "steps": [s.to_dict() for s in steps]}
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_sequence_json(path: Path) -> list[SequenceStep]:
    """Load sequence steps from a JSON recipe file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw_steps = raw.get("steps", []) if isinstance(raw, dict) else raw
    if not isinstance(raw_steps, list):
        raise ValueError("Invalid sequence recipe JSON: expected a 'steps' list.")
    return [SequenceStep.from_dict(item) for item in raw_steps if isinstance(item, dict)]
