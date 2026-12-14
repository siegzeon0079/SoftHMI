"""Pure-Python First-Power-Up Bench Commissioning Wizard for Accurax G5.

Zero Qt dependencies. Guides engineers/instructors through safe bench setup
(CN8 STO, 24 VDC brake, CN1 disabled inputs 3504=1 / 3400=0, motor-drive pairing,
30% safe torque limits, and live low-speed verification) with Markdown sign-off export.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from g5_catalog import validate_motor_drive_pairing


@dataclass
class CommissioningStep:
    """Single step in the first-power-up bench commissioning checklist."""

    step_id: str
    stage: str
    title: str
    instruction: str
    checked: bool = False
    auto_verified: bool = False
    notes: str = ""


@dataclass
class CommissioningState:
    """Complete state of a bench commissioning session."""

    drive_model: str = "R88D-KN02H-ECT"
    motor_model: str = "R88M-K20030H-BS2"
    plc_ip: str = "192.168.250.1"
    node_adr: int = 1
    cn1_cable_installed: bool = False
    brake_direct_24v: bool = True
    steps: list[CommissioningStep] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.steps:
            self.steps = default_commissioning_steps(self.cn1_cable_installed)


def default_commissioning_steps(cn1_cable_installed: bool = False) -> list[CommissioningStep]:
    """Build the 9 ordered bench commissioning steps across 4 stages."""
    cn1_instr = (
        "Verify physical NC POT/NOT/STOP limit switches wired on CN1."
        if cn1_cable_installed
        else "CN1 cable absent: write 3504h=1 (disable POT/NOT) and 3400h=0 (disable STOP), then Apply Config (4100h)."
    )
    return [
        CommissioningStep(
            step_id="cn8_sto",
            stage="Pre-Power Safety",
            title="Verify CN8 STO Jumper / Safety Circuit",
            instruction="Confirm CN8 factory STO jumper plug is seated (or SF1/SF2 24 VDC safety relay closed).",
        ),
        CommissioningStep(
            step_id="brake_wiring",
            stage="Pre-Power Safety",
            title="Verify 24 VDC Holding Brake Supply",
            instruction="Confirm 24 VDC holding brake (0.36 A) is powered safely or wired via MY2 relay on CN1 Pin 1/2 (OUTM1).",
        ),
        CommissioningStep(
            step_id="cn1_inputs",
            stage="CN1 / Pairing",
            title="Configure CN1 Limit / Stop Inputs",
            instruction=cn1_instr,
        ),
        CommissioningStep(
            step_id="motor_pairing",
            stage="CN1 / Pairing",
            title="Validate Motor-Drive Pairing",
            instruction="Confirm R88D-KN02H-ECT matches R88M-K20030H-BS2 (200 VAC, 200 W, 20-bit incremental).",
        ),
        CommissioningStep(
            step_id="safe_torque",
            stage="Safe Torque & Power",
            title="Set Safe Lab 30% Torque Limits",
            instruction="Write 60E0h = 300 (30.0%) and 60E1h = 300 (30.0%) before first rotation.",
        ),
        CommissioningStep(
            step_id="servo_on",
            stage="Safe Torque & Power",
            title="Enable Servo Power (MC_Power)",
            instruction="Enable mc_en and SERVO ON with zero active axis/drive faults.",
        ),
        CommissioningStep(
            step_id="low_speed_jog",
            stage="Low-Speed Verification",
            title="Low-Speed Jog Test (<= 60 RPM)",
            instruction="Jog gently at <= 60 RPM and verify smooth rotation and immediate release stop.",
        ),
        CommissioningStep(
            step_id="home_axis",
            stage="Low-Speed Verification",
            title="Verify Homing (MC_Home)",
            instruction="Execute MC_Home and confirm HOMED status transitions TRUE.",
        ),
        CommissioningStep(
            step_id="rel_move",
            stage="Low-Speed Verification",
            title="Verify Controlled Relative Move",
            instruction="Execute a short MC_MoveRelative and confirm mv_D (Done) completes cleanly.",
        ),
    ]


def build_no_cn1_sdo_writes() -> list[dict[str, Any]]:
    """Return CoE SDO write items to disable CN1 POT/NOT (3504h=1) and STOP (3400h=0)."""
    return [
        {"key": "0x3504:00", "index": 0x3504, "subindex": 0, "value": 1, "verify": True},
        {"key": "0x3400:00", "index": 0x3400, "subindex": 0, "value": 0, "verify": True},
    ]


def build_safe_lab_torque_writes(pct: float = 30.0) -> list[dict[str, Any]]:
    """Return CoE SDO write items for Forward/Reverse Torque Limits (60E0h/60E1h) in 0.1%."""
    val_tenth = max(0, min(5000, int(round(float(pct) * 10.0))))
    return [
        {"key": "0x60E0:00", "index": 0x60E0, "subindex": 0, "value": val_tenth, "verify": True},
        {"key": "0x60E1:00", "index": 0x60E1, "subindex": 0, "value": val_tenth, "verify": True},
    ]


def evaluate_telemetry_progress(
    state: CommissioningState,
    snap: Any,
    pulses_per_rev: float = 10_000.0,
) -> list[str]:
    """Update live auto-verified steps from ``TelemetrySnapshot``; return newly completed IDs."""
    by_id = {s.step_id: s for s in state.steps}
    newly_done: list[str] = []

    ppr = max(1.0, float(pulses_per_rev or 10_000.0))
    vel_pls_s = abs(float(getattr(snap, "actual_vel", 0.0) or 0.0))
    rpm = (vel_pls_s / ppr) * 60.0
    servo_on = bool(getattr(snap, "servo_on", False))
    homed = bool(getattr(snap, "homed", False))
    move_done = bool(getattr(snap, "move_done", False))
    has_fault = bool(
        getattr(snap, "axis_error", False)
        or getattr(snap, "drive_fault", False)
        or int(getattr(snap, "error_id", 0) or 0) != 0
        or getattr(snap, "estop_active", False)
    )

    def _mark(sid: str, note: str) -> None:
        st = by_id.get(sid)
        if st is not None and not st.checked:
            st.checked = True
            st.auto_verified = True
            if note:
                st.notes = note
            newly_done.append(sid)

    if servo_on and not has_fault:
        _mark("servo_on", "Auto-verified via live Servo ON")
    if servo_on and not has_fault and 0.5 < rpm <= 60.0:
        _mark("low_speed_jog", f"Auto-verified @ {rpm:.1f} RPM")
    if homed and not has_fault:
        _mark("home_axis", "Auto-verified via MC_Home Done")
    if move_done and not has_fault:
        _mark("rel_move", "Auto-verified via MC_MoveRelative Done")

    return newly_done


def completion_stats(state: CommissioningState) -> tuple[int, int, float]:
    """Return ``(completed_count, total_count, percentage)``."""
    total = len(state.steps)
    done = sum(1 for s in state.steps if s.checked)
    pct = (done / total * 100.0) if total else 0.0
    return done, total, round(pct, 1)


def render_commissioning_report_md(state: CommissioningState, operator: str = "") -> str:
    """Render a Markdown bench commissioning sign-off report."""
    done, total, pct = completion_stats(state)
    pair_ok, pair_msg = validate_motor_drive_pairing(state.drive_model, state.motor_model)
    lines = [
        "# SoftHMI First-Power-Up Bench Commissioning Sign-Off",
        "",
        f"- **Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **Operator / Engineer:** {operator.strip() or 'N/A'}",
        f"- **PLC IP / EtherCAT Node:** `{state.plc_ip}` / Node `{state.node_adr}`",
        f"- **Drive / Motor:** `{state.drive_model}` + `{state.motor_model}`",
        f"- **Pairing Check:** {'PASS' if pair_ok else 'WARNING'} — {pair_msg}",
        f"- **CN1 Cable Installed:** {'Yes' if state.cn1_cable_installed else 'No (3504=1, 3400=0 mode)'}",
        f"- **Brake Supply:** {'Direct 24 VDC' if state.brake_direct_24v else 'Drive CN1 Pin 1/2 Relay'}",
        f"- **Progress:** {done}/{total} steps complete ({pct:.1f}%)",
        "",
        "| # | Stage | Step | Status | Verification | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for idx, st in enumerate(state.steps, 1):
        status = "DONE" if st.checked else "PENDING"
        ver = "Auto" if st.auto_verified else ("Manual" if st.checked else "—")
        lines.append(
            f"| {idx} | {st.stage} | {st.title} | **{status}** | {ver} | {st.notes or '—'} |"
        )
    return "\n".join(lines) + "\n"


def export_commissioning_report(
    state: CommissioningState,
    path: Path,
    operator: str = "",
) -> Path:
    """Write the Markdown bench commissioning sign-off report to ``path``."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_commissioning_report_md(state, operator=operator), encoding="utf-8")
    return out
