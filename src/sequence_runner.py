"""Multi-step motion sequence & teach runner for SoftHMI."""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from plc_worker import TelemetrySnapshot

STEP_TYPES: tuple[str, ...] = ("MoveRelative", "Home", "Dwell", "WaitTag", "JumpIf")
CONDITION_OPS: tuple[str, ...] = ("==", "!=", ">", ">=", "<", "<=")
STEP_TIMEOUT_S: float = 120.0
MAX_CONSECUTIVE_JUMPS: int = 100
MAX_SEQUENCE_DURATION_S: float = 3600.0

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
    if low in ("true", "on", "yes"):
        return ("bool", True)
    if low in ("false", "off", "no"):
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
    elif a_kind == "num" and e_kind == "bool" and op in ("==", "!=") and a_val in (0.0, 1.0):
        a_kind, a_val = ("bool", bool(int(a_val)))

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
        for field_name in ("distance_pls", "velocity_pls", "accel_pls", "decel_pls", "dwell_s", "timeout_s"):
            val = float(getattr(self, field_name))
            if not math.isfinite(val):
                raise ValueError(f"SequenceStep.{field_name} must be finite, got {val!r}.")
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

DEMO_RECIPE_KEYS: tuple[str, ...] = (
    "indexing_1axis",
    "pick_place_3axis",
    "endurance_cycle",
)


def get_builtin_demo_recipes(axis_ids: list[str] | None = None) -> dict[str, list[SequenceStep]]:
    """Return built-in classroom demonstration sequence recipes keyed by recipe ID."""
    resolved = [str(aid).strip() for aid in (axis_ids or []) if str(aid).strip()]
    ax0 = resolved[0] if len(resolved) >= 1 else "MC_Axis000"
    ax1 = resolved[1] if len(resolved) >= 2 else "MC_Axis001"
    ax2 = resolved[2] if len(resolved) >= 3 else "MC_Axis002"

    return {
        "indexing_1axis": [
            SequenceStep("Home", note="Reference zero"),
            SequenceStep("MoveRelative", distance_pls=100_000.0, velocity_pls=120_000.0, accel_pls=200_000.0, decel_pls=200_000.0, note="Station 1 (+100k)"),
            SequenceStep("Dwell", dwell_s=0.5, note="Inspect 0.5 s"),
            SequenceStep("MoveRelative", distance_pls=100_000.0, velocity_pls=120_000.0, accel_pls=200_000.0, decel_pls=200_000.0, note="Station 2 (+200k)"),
            SequenceStep("Dwell", dwell_s=0.5, note="Inspect 0.5 s"),
            SequenceStep("MoveRelative", distance_pls=-200_000.0, velocity_pls=150_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Return home"),
        ],
        "pick_place_3axis": [
            SequenceStep("Home", axis_id=ax0, note="Home X"),
            SequenceStep("Home", axis_id=ax1, note="Home Y"),
            SequenceStep("Home", axis_id=ax2, note="Home Z"),
            SequenceStep("MoveRelative", axis_id=ax0, distance_pls=180_000.0, velocity_pls=180_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Move X to pick"),
            SequenceStep("MoveRelative", axis_id=ax1, distance_pls=120_000.0, velocity_pls=150_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Move Y to pick"),
            SequenceStep("MoveRelative", axis_id=ax2, distance_pls=-60_000.0, velocity_pls=100_000.0, accel_pls=200_000.0, decel_pls=200_000.0, note="Lower Z (pick)"),
            SequenceStep("Dwell", dwell_s=0.4, note="Gripper close 0.4 s"),
            SequenceStep("MoveRelative", axis_id=ax2, distance_pls=60_000.0, velocity_pls=100_000.0, accel_pls=200_000.0, decel_pls=200_000.0, note="Lift Z"),
            SequenceStep("MoveRelative", axis_id=ax0, distance_pls=160_000.0, velocity_pls=180_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Move X to place"),
            SequenceStep("MoveRelative", axis_id=ax1, distance_pls=-90_000.0, velocity_pls=150_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Move Y to place"),
            SequenceStep("MoveRelative", axis_id=ax2, distance_pls=-60_000.0, velocity_pls=100_000.0, accel_pls=200_000.0, decel_pls=200_000.0, note="Lower Z (place)"),
            SequenceStep("Dwell", dwell_s=0.4, note="Gripper release 0.4 s"),
            SequenceStep("MoveRelative", axis_id=ax2, distance_pls=60_000.0, velocity_pls=100_000.0, accel_pls=200_000.0, decel_pls=200_000.0, note="Retract Z"),
            SequenceStep("MoveRelative", axis_id=ax0, distance_pls=-340_000.0, velocity_pls=200_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Return X origin"),
            SequenceStep("MoveRelative", axis_id=ax1, distance_pls=-30_000.0, velocity_pls=150_000.0, accel_pls=250_000.0, decel_pls=250_000.0, note="Return Y origin"),
        ],
        "endurance_cycle": [
            SequenceStep("Home", note="Reference zero"),
            SequenceStep("MoveRelative", distance_pls=250_000.0, velocity_pls=250_000.0, accel_pls=300_000.0, decel_pls=300_000.0, note="Forward stroke"),
            SequenceStep("Dwell", dwell_s=0.3, note="Pause fwd"),
            SequenceStep("MoveRelative", distance_pls=-250_000.0, velocity_pls=250_000.0, accel_pls=300_000.0, decel_pls=300_000.0, note="Reverse stroke"),
            SequenceStep("Dwell", dwell_s=0.3, note="Pause rev"),
        ],
    }


class SequenceRunner:
    """Deterministic state machine executing ``SequenceStep`` items against telemetry."""

    def __init__(
        self,
        max_consecutive_jumps: int = MAX_CONSECUTIVE_JUMPS,
        max_sequence_duration_s: float = MAX_SEQUENCE_DURATION_S,
    ) -> None:
        self.steps: list[SequenceStep] = []
        self.loop: bool = False
        self.state: str = "IDLE"
        self.current_index: int = -1
        self.cycle_count: int = 0
        self.status_message: str = "Sequence: IDLE"
        self.max_consecutive_jumps: int = max(1, int(max_consecutive_jumps))
        self.max_sequence_duration_s: float = max(0.0, float(max_sequence_duration_s))
        self._sequence_started_at: float = 0.0
        self._consecutive_jumps: int = 0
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
        t_now = time.monotonic() if now is None else now
        self._sequence_started_at = t_now
        self._consecutive_jumps = 0
        self._begin_step(t_now)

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
        self._consecutive_jumps = 0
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
        if getattr(snap, "wd_trip", False):
            self.state = "FAULTED"
            self.status_message = "Sequence: FAULTED — PLC watchdog tripped"
            return None
        if getattr(snap, "travel_blocked", False):
            self.state = "FAULTED"
            self.status_message = "Sequence: FAULTED — Software travel limit blocked"
            return None
        if self.max_sequence_duration_s > 0.0 and (t_now - self._sequence_started_at) > self.max_sequence_duration_s:
            self.state = "FAULTED"
            self.status_message = (
                f"Sequence: FAULTED — Sequence watchdog expired ({self.max_sequence_duration_s:.1f}s)"
            )
            return None
        step = self.steps[self.current_index]
        all_axes = getattr(snap, "all_axes_status", None)
        target_st = all_axes.get(step.axis_id) if step.axis_id and isinstance(all_axes, dict) else None
        if step.axis_id and target_st is None:
            snap_axis_id = str(getattr(snap, "axis_id", "") or "")
            if not (step.axis_id == snap_axis_id and not all_axes):
                self.state = "FAULTED"
                self.status_message = f"Sequence: FAULTED — Axis '{step.axis_id}' not found"
                return None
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
                self._consecutive_jumps += 1
                if self._consecutive_jumps > self.max_consecutive_jumps:
                    self.state = "FAULTED"
                    self.status_message = (
                        f"Sequence: FAULTED — Consecutive JumpIf limit exceeded ({self.max_consecutive_jumps})"
                    )
                    return None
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
