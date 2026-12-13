"""Multi-step motion sequence & teach runner for SoftHMI."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from plc_worker import TelemetrySnapshot

STEP_TYPES: tuple[str, ...] = ("MoveRelative", "Home", "Dwell")
STEP_TIMEOUT_S: float = 120.0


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

    def __post_init__(self) -> None:
        if self.step_type not in STEP_TYPES:
            raise ValueError(f"Unsupported step_type '{self.step_type}'. Expected one of {STEP_TYPES}.")
        self.distance_pls = float(self.distance_pls)
        self.velocity_pls = max(1.0, abs(float(self.velocity_pls)))
        self.accel_pls = max(1.0, abs(float(self.accel_pls)))
        self.decel_pls = max(1.0, abs(float(self.decel_pls)))
        self.dwell_s = max(0.0, float(self.dwell_s))
        self.note = str(self.note)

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
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "SequenceStep":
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
        if not snap.servo_on or snap.axis_error or snap.drive_fault or snap.error_id != 0:
            self.state = "FAULTED"
            reason = "Servo disabled" if not snap.servo_on else f"Axis fault (0x{snap.error_id:04X})"
            self.status_message = f"Sequence: FAULTED — {reason}"
            return None

        step = self.steps[self.current_index]
        elapsed = t_now - self._step_started_at

        if elapsed > STEP_TIMEOUT_S:
            self.state = "FAULTED"
            self.status_message = f"Sequence: FAULTED — Step {self.current_index + 1} timed out"
            return None

        if snap.busy:
            self._saw_busy = True

        if step.step_type == "Dwell":
            if elapsed >= step.dwell_s:
                self._advance(t_now)
            return None

        if step.step_type == "Home":
            if not self._dispatched:
                self._dispatched = True
                return {"action": "home"}
            if (self._saw_busy and not snap.busy) or (
                elapsed >= 0.5 and not snap.busy and (snap.homed or snap.home_done)
            ):
                self._advance(t_now)
            return None

        if step.step_type == "MoveRelative":
            if not self._dispatched:
                self._dispatched = True
                return {
                    "action": "move_rel",
                    "distance_pls": step.distance_pls,
                    "velocity_pls": step.velocity_pls,
                    "accel_pls": step.accel_pls,
                    "decel_pls": step.decel_pls,
                }
            if (self._saw_busy and not snap.busy) or (
                elapsed >= 0.5
                and not snap.busy
                and (snap.move_done or abs(step.distance_pls) < 1e-6)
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
