"""Pure-Python Classroom Lab Exercises & Auto-Grader for SoftHMI.

Zero Qt dependencies. Defines 5 structured motion-control & safety labs
with live telemetry/event auto-grading and EN/ES Markdown & HTML export.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from i18n import normalize_language


@dataclass(frozen=True)
class LabObjectiveSpec:
    """Single auto-graded objective inside a classroom lab exercise."""

    obj_id: str
    title_en: str
    title_es: str

    def title(self, lang: str = "en") -> str:
        return self.title_es if normalize_language(lang) == "es" else self.title_en


@dataclass(frozen=True)
class LabExerciseSpec:
    """Definition of a guided classroom lab exercise."""

    lab_id: str
    title_en: str
    title_es: str
    summary_en: str
    summary_es: str
    objectives: tuple[LabObjectiveSpec, ...]

    def title(self, lang: str = "en") -> str:
        return self.title_es if normalize_language(lang) == "es" else self.title_en

    def summary(self, lang: str = "en") -> str:
        return self.summary_es if normalize_language(lang) == "es" else self.summary_en


LAB_EXERCISES: tuple[LabExerciseSpec, ...] = (
    LabExerciseSpec(
        lab_id="lab1_power_home",
        title_en="Lab 1: Safe Axis Power-Up & Homing",
        title_es="Práctica 1: Energizado Seguro y Origen (Home)",
        summary_en="Enable MC_en, energize MC_Power, home the axis, and verify zero active faults.",
        summary_es="Habilite MC_en, energice MC_Power, ejecute MC_Home y verifique cero fallas activas.",
        objectives=(
            LabObjectiveSpec("l1_servo", "Energize Servo ON (MC_Power)", "Energizar Servo ON (MC_Power)"),
            LabObjectiveSpec("l1_home", "Complete Homing (MC_Home -> HOMED)", "Completar Origen (MC_Home -> HOMED)"),
            LabObjectiveSpec("l1_clean", "Verify Axis Normal (No Faults / E-Stop)", "Verificar Eje Normal (Sin Fallas / E-Stop)"),
        ),
    ),
    LabExerciseSpec(
        lab_id="lab2_controlled_move",
        title_en="Lab 2: Low-Speed Controlled Move",
        title_es="Práctica 2: Movimiento Controlado a Baja Velocidad",
        summary_en="Perform a relative move while keeping peak motor speed at or below 600 RPM.",
        summary_es="Ejecute un movimiento relativo manteniendo la velocidad pico <= 600 RPM.",
        objectives=(
            LabObjectiveSpec("l2_servo", "Servo ON Enabled", "Servo ON Habilitado"),
            LabObjectiveSpec("l2_move", "Execute Move Relative (mv_D = TRUE)", "Ejecutar Mov. Relativo (mv_D = TRUE)"),
            LabObjectiveSpec("l2_speed", "Maintain Peak Speed <= 600 RPM", "Mantener Velocidad Pico <= 600 RPM"),
        ),
    ),
    LabExerciseSpec(
        lab_id="lab3_fault_recovery",
        title_en="Lab 3: Fault & E-Stop Safety Recovery",
        title_es="Práctica 3: Recuperación Segura ante Falla / E-Stop",
        summary_en="Inject/trigger a fault or E-Stop, observe safe stop, then clear and return to normal.",
        summary_es="Active una falla o E-Stop, verifique el paro seguro y restablezca a estado normal.",
        objectives=(
            LabObjectiveSpec("l3_fault_seen", "Trigger Fault or E-Stop Interlock", "Activar Interlock de Falla o E-Stop"),
            LabObjectiveSpec("l3_recovered", "Clear Fault & Return to Normal", "Limpiar Falla y Volver a Normal"),
        ),
    ),
    LabExerciseSpec(
        lab_id="lab4_sequence",
        title_en="Lab 4: Automated Multi-Step Sequence",
        title_es="Práctica 4: Secuencia Automática Multi-Paso",
        summary_en="Run an automated Tab 4 sequence recipe to completion without faults.",
        summary_es="Ejecute una receta automática en Secuencia hasta completarla sin fallas.",
        objectives=(
            LabObjectiveSpec("l4_started", "Start Sequence Execution", "Iniciar Ejecución de Secuencia"),
            LabObjectiveSpec("l4_completed", "Complete Full Sequence Cycle", "Completar Ciclo de Secuencia"),
        ),
    ),
    LabExerciseSpec(
        lab_id="lab5_tuning",
        title_en="Lab 5: Servo Tuning & Following Error",
        title_es="Práctica 5: Ajuste Servo y Error de Seguimiento",
        summary_en="Capture a pre-tuning backup, observe live 60F4h Following Error, and apply tuning.",
        summary_es="Capture respaldo previo, observe Error de Seguimiento 60F4h y aplique ajuste.",
        objectives=(
            LabObjectiveSpec("l5_backup", "Capture Pre-Tuning Snapshot Backup", "Capturar Respaldo Previo al Ajuste"),
            LabObjectiveSpec("l5_fe_seen", "Observe Live Following Error (60F4h)", "Observar Error de Seguimiento (60F4h)"),
            LabObjectiveSpec("l5_applied", "Apply Validated Tuning Parameters", "Aplicar Parámetros de Ajuste"),
        ),
    ),
)

_LABS_BY_ID: dict[str, LabExerciseSpec] = {lab.lab_id: lab for lab in LAB_EXERCISES}


@dataclass
class LabSessionTracker:
    """Tracks objective completion across classroom labs using live telemetry & UI events."""

    active_lab_id: str = LAB_EXERCISES[0].lab_id
    completed_objectives: set[str] = field(default_factory=set)
    peak_rpm: float = 0.0
    peak_torque_pct: float = 0.0
    peak_follow_err_pls: float = 0.0
    saw_fault: bool = False
    _moved_in_lab2: bool = False

    def active_lab(self) -> LabExerciseSpec:
        return _LABS_BY_ID.get(self.active_lab_id, LAB_EXERCISES[0])

    def select_lab(self, lab_id: str) -> None:
        if lab_id in _LABS_BY_ID:
            self.active_lab_id = lab_id

    def reset(self) -> None:
        self.completed_objectives.clear()
        self.peak_rpm = 0.0
        self.peak_torque_pct = 0.0
        self.peak_follow_err_pls = 0.0
        self.saw_fault = False
        self._moved_in_lab2 = False

    def score_pct(self, lab_id: str | None = None) -> float:
        lab = _LABS_BY_ID.get(lab_id or self.active_lab_id, LAB_EXERCISES[0])
        if not lab.objectives:
            return 0.0
        done = sum(1 for o in lab.objectives if o.obj_id in self.completed_objectives)
        return round((done / len(lab.objectives)) * 100.0, 1)

    def process_telemetry(self, snap: Any, pulses_per_rev: float = 10_000.0) -> list[str]:
        """Evaluate ``TelemetrySnapshot`` against lab objectives; return newly completed IDs."""
        newly: list[str] = []
        ppr = max(1.0, float(pulses_per_rev or 10_000.0))
        vel_pls = abs(float(getattr(snap, "actual_vel", 0.0) or 0.0))
        rpm = (vel_pls / ppr) * 60.0
        trq = abs(float(getattr(snap, "actual_torque", 0.0) or 0.0))
        fe = abs(float(getattr(snap, "follow_err", 0.0) or 0.0))

        self.peak_rpm = max(self.peak_rpm, rpm)
        self.peak_torque_pct = max(self.peak_torque_pct, trq)
        self.peak_follow_err_pls = max(self.peak_follow_err_pls, fe)

        servo_on = bool(getattr(snap, "servo_on", False))
        homed = bool(getattr(snap, "homed", False))
        move_done = bool(getattr(snap, "move_done", False))
        has_fault = bool(
            getattr(snap, "axis_error", False)
            or getattr(snap, "drive_fault", False)
            or int(getattr(snap, "error_id", 0) or 0) != 0
            or getattr(snap, "estop_active", False)
        )

        def _complete(oid: str) -> None:
            if oid not in self.completed_objectives:
                self.completed_objectives.add(oid)
                newly.append(oid)

        # Lab 1
        if servo_on and not has_fault:
            _complete("l1_servo")
        if homed and not has_fault:
            _complete("l1_home")
        if "l1_servo" in self.completed_objectives and "l1_home" in self.completed_objectives and not has_fault:
            _complete("l1_clean")

        # Lab 2
        if servo_on:
            _complete("l2_servo")
        if move_done and not has_fault:
            self._moved_in_lab2 = True
            _complete("l2_move")
        if self._moved_in_lab2 and self.peak_rpm <= 600.0:
            _complete("l2_speed")
        elif self.peak_rpm > 600.0 and "l2_speed" in self.completed_objectives:
            self.completed_objectives.discard("l2_speed")

        # Lab 3
        if has_fault:
            self.saw_fault = True
            _complete("l3_fault_seen")
        elif self.saw_fault and not has_fault:
            _complete("l3_recovered")

        # Lab 5
        if fe > 0.1:
            _complete("l5_fe_seen")

        return newly

    def record_event(self, event_name: str) -> list[str]:
        """Record a discrete HMI event (``sequence_started``, ``sequence_completed``, ``tuning_backup``, ``tuning_applied``)."""
        mapping = {
            "sequence_started": "l4_started",
            "sequence_completed": "l4_completed",
            "tuning_backup": "l5_backup",
            "tuning_applied": "l5_applied",
        }
        oid = mapping.get(str(event_name))
        if oid and oid not in self.completed_objectives:
            self.completed_objectives.add(oid)
            return [oid]
        return []


def render_lab_submission_md(
    tracker: LabSessionTracker,
    student_name: str = "",
    lang: str = "en",
) -> str:
    """Render a graded lab submission summary in Markdown."""
    clean_lang = normalize_language(lang)
    lab = tracker.active_lab()
    score = tracker.score_pct(lab.lab_id)
    title = "Entrega de Práctica SoftHMI" if clean_lang == "es" else "SoftHMI Lab Exercise Submission"
    lbl_student = "Estudiante" if clean_lang == "es" else "Student"
    lbl_score = "Calificación" if clean_lang == "es" else "Score"
    lines = [
        f"# {title} — {lab.title(clean_lang)}",
        "",
        f"- **{lbl_student}:** {student_name.strip() or 'N/A'}",
        f"- **Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- **{lbl_score}:** {score:.1f}%",
        f"- **Peak Speed:** {tracker.peak_rpm:,.1f} RPM | **Peak Torque:** {tracker.peak_torque_pct:.1f}% | **Peak FE:** {tracker.peak_follow_err_pls:,.1f} pls",
        "",
        "| # | Objective | Status |",
        "|---|---|---|",
    ]
    for idx, obj in enumerate(lab.objectives, 1):
        passed = obj.obj_id in tracker.completed_objectives
        st_txt = "PASS" if passed else "PENDING"
        lines.append(f"| {idx} | {obj.title(clean_lang)} | **{st_txt}** |")
    return "\n".join(lines) + "\n"


def render_lab_submission_html(
    tracker: LabSessionTracker,
    student_name: str = "",
    lang: str = "en",
) -> str:
    """Render a self-contained HTML5 graded lab submission report."""
    esc = html.escape
    clean_lang = normalize_language(lang)
    lab = tracker.active_lab()
    score = tracker.score_pct(lab.lab_id)
    rows = "".join(
        f"<tr><td>{i}</td><td>{esc(o.title(clean_lang))}</td>"
        f"<td><b>{'PASS' if o.obj_id in tracker.completed_objectives else 'PENDING'}</b></td></tr>"
        for i, o in enumerate(lab.objectives, 1)
    )
    heading = "Entrega de Práctica SoftHMI" if clean_lang == "es" else "SoftHMI Lab Exercise Submission"
    return f"""<!DOCTYPE html>
<html lang="{esc(clean_lang)}"><head><meta charset="utf-8"/>
<title>{esc(heading)}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#0f172a;}}
table{{border-collapse:collapse;width:100%;margin-top:12px;}}
th,td{{border:1px solid #cbd5e1;padding:6px 10px;text-align:left;}}th{{background:#e2e8f0;}}</style>
</head><body>
<h1>{esc(heading)} — {esc(lab.title(clean_lang))}</h1>
<p>Student: <b>{esc(student_name.strip() or 'N/A')}</b> | Score: <b>{score:.1f}%</b> |
Peak Speed: {tracker.peak_rpm:,.1f} RPM | Peak Torque: {tracker.peak_torque_pct:.1f}% | Peak FE: {tracker.peak_follow_err_pls:,.1f} pls</p>
<table><thead><tr><th>#</th><th>Objective</th><th>Status</th></tr></thead><tbody>{rows}</tbody></table>
</body></html>"""


def export_lab_submission(
    tracker: LabSessionTracker,
    student_name: str,
    path: Path,
    lang: str = "en",
) -> Path:
    """Write a graded lab submission to ``.md`` or ``.html``."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() in (".html", ".htm"):
        content = render_lab_submission_html(tracker, student_name=student_name, lang=lang)
    else:
        content = render_lab_submission_md(tracker, student_name=student_name, lang=lang)
    out.write_text(content, encoding="utf-8")
    return out
