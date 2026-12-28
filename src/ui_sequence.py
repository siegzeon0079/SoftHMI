"""Tab 4 motion sequence & teach handlers."""

from pathlib import Path

import shiboken6
from PySide6.QtCore import Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QMenu,
    QMessageBox,
    QTableWidgetItem,
)

from app_paths import writable_app_dir
from i18n import t
from plc_worker import TelemetrySnapshot
from sequence_runner import (
    DEMO_RECIPE_KEYS,
    SequenceStep,
    get_builtin_demo_recipes,
    load_sequence_json,
    save_sequence_json,
)
from user_roles import get_permissions


class SequenceTabMixin:
    """Mixin for SoftHMIController (uses controller attributes)."""

    # --- Tab 4: Motion Sequence & Teach ---

    @Slot(str)
    def _on_seq_type_changed(self, step_type: str) -> None:
        is_move = step_type == "MoveRelative"
        is_dwell = step_type == "Dwell"
        is_wait = step_type == "WaitTag"
        is_jump = step_type == "JumpIf"
        is_cond = is_wait or is_jump

        self.spin_seq_dist.setEnabled(is_move)
        self.spin_seq_vel.setEnabled(is_move)
        self.spin_seq_dwell.setEnabled(is_dwell or is_wait)
        if hasattr(self, "line_seq_tag"):
            self.line_seq_tag.setEnabled(is_cond)
            self.cbo_seq_op.setEnabled(is_cond)
            self.line_seq_val.setEnabled(is_cond)
            self.spin_seq_jump.setEnabled(is_jump)

    @Slot()
    def _on_seq_add_clicked(self) -> None:
        stype = self.cbo_seq_type.currentText()
        vel_pls = self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_seq_vel.value()))
        io_tag = self.line_seq_tag.text().strip() if hasattr(self, "line_seq_tag") else ""
        cond_op = self.cbo_seq_op.currentText() if hasattr(self, "cbo_seq_op") else "=="
        cond_val = self.line_seq_val.text().strip() if hasattr(self, "line_seq_val") else "TRUE"
        jump_tgt = int(self.spin_seq_jump.value()) if hasattr(self, "spin_seq_jump") else 1

        if stype in ("WaitTag", "JumpIf") and not io_tag:
            QMessageBox.warning(self.window, "Missing Tag", f"Enter a PLC tag or alias for {stype} (e.g. Sensor1 or homed).")
            return

        if stype == "WaitTag":
            note = f"Wait {io_tag} {cond_op} {cond_val}"
        elif stype == "JumpIf":
            note = f"If {io_tag} {cond_op} {cond_val} -> Step {jump_tgt}"
        else:
            note = "Manual step"

        step = SequenceStep(
            step_type=stype,
            distance_pls=self._scaler.to_plc(self.spin_seq_dist.value()) if stype == "MoveRelative" else 0.0,
            velocity_pls=max(1.0, vel_pls),
            accel_pls=max(1.0, self._scaler.to_plc(self.spin_accel.value())),
            decel_pls=max(1.0, self._scaler.to_plc(self.spin_decel.value())),
            dwell_s=float(self.spin_seq_dwell.value()) if stype == "Dwell" else 0.0,
            note=note,
            io_tag=io_tag if stype in ("WaitTag", "JumpIf") else "",
            condition_op=cond_op,
            condition_value=cond_val or "TRUE",
            jump_target=jump_tgt,
            timeout_s=float(self.spin_seq_dwell.value()) if stype == "WaitTag" else 10.0,
        )
        self._seq_steps.append(step)
        if self.worker is not None:
            self.worker.set_extra_read_tags(self._collect_extra_read_tags())
        self._refresh_sequence_table()

    @Slot()
    def _on_seq_teach_clicked(self) -> None:
        if not get_permissions(self._active_role).can_edit_recipes:
            return
        cur_pos_pls = self._last_snapshot.actual_pos if self._last_snapshot is not None else 0.0
        taught_pls = sum(s.distance_pls for s in self._seq_steps if s.step_type == "MoveRelative")
        delta_pls = cur_pos_pls - taught_pls
        if abs(delta_pls) < 1e-3:
            delta_pls = cur_pos_pls
        vel_pls = max(1.0, self._scaler.clamp_vel_pls_s(self._scaler.to_plc(self.spin_seq_vel.value())))
        self._seq_steps.append(
            SequenceStep(
                step_type="MoveRelative",
                distance_pls=delta_pls,
                velocity_pls=vel_pls,
                accel_pls=max(1.0, self._scaler.to_plc(self.spin_accel.value())),
                decel_pls=max(1.0, self._scaler.to_plc(self.spin_decel.value())),
                note=f"Taught @ {self._scaler.to_display(cur_pos_pls):,.1f} {self._scaler.unit}",
            )
        )
        self._refresh_sequence_table()

    @Slot()
    def _on_seq_remove_clicked(self) -> None:
        row = self.tbl_sequence.currentRow()
        if 0 <= row < len(self._seq_steps):
            self._seq_steps.pop(row)
            self._refresh_sequence_table()

    def _move_seq_step(self, delta: int) -> None:
        row = self.tbl_sequence.currentRow()
        new_row = row + delta
        if 0 <= row < len(self._seq_steps) and 0 <= new_row < len(self._seq_steps):
            self._seq_steps[row], self._seq_steps[new_row] = self._seq_steps[new_row], self._seq_steps[row]
            self._refresh_sequence_table()
            self.tbl_sequence.selectRow(new_row)

    @Slot()
    def _on_seq_run_clicked(self) -> None:
        if self.worker is None:
            self._append_alarm("WARN", "SEQ", "Connect to PLC or Simulator before running a sequence.")
            return
        if not self._seq_steps:
            self._append_alarm("WARN", "SEQ", "Sequence is empty.")
            return
        self.worker.set_extra_read_tags(self._collect_extra_read_tags())
        self._seq_runner.start(self._seq_steps, loop=self.chk_seq_loop.isChecked())
        if hasattr(self, "_lab_tracker"):
            self._lab_tracker.record_event("sequence_started")
        self.lbl_seq_status.setText(self._seq_runner.status_message)
        self._refresh_sequence_table()
        self._append_alarm("INFO", "SEQ", self._seq_runner.status_message)

    @Slot()
    def _on_seq_stop_clicked(self) -> None:
        self._abort_sequence("Stopped by operator", send_stop=True)

    def _abort_sequence(self, reason: str, *, send_stop: bool = False) -> None:
        was_running = self._seq_runner.is_running
        if was_running:
            self._seq_runner.stop(reason)
            self.lbl_seq_status.setText(self._seq_runner.status_message)
            self._refresh_sequence_table()
            self._append_alarm("WARN", "SEQ", self._seq_runner.status_message)
        if (send_stop or was_running) and self.worker is not None:
            self.worker.stop_all_axes()

    def _tick_sequence_runner(self, snap: TelemetrySnapshot) -> None:
        prev_idx = self._seq_runner.current_index
        prev_state = self._seq_runner.state
        cmd = self._seq_runner.tick(snap)
        if cmd is not None and self.worker is not None:
            target_axis = str(cmd.get("axis_id", "") or "").strip()
            if cmd["action"] == "home":
                if target_axis:
                    self.worker.enqueue_pulse_for_axis(target_axis, "cmd_home")
                else:
                    self.worker.enqueue_pulse("cmd_home")
            elif cmd["action"] == "move_rel":
                vel_clamped = self._scaler.clamp_vel_pls_s(float(cmd["velocity_pls"]))
                if target_axis:
                    self.worker.enqueue_move_relative_for_axis(
                        target_axis,
                        float(cmd["distance_pls"]),
                        vel_clamped,
                        float(cmd["accel_pls"]),
                        float(cmd["decel_pls"]),
                        0.0,
                    )
                else:
                    self.worker.enqueue_move_relative(
                        float(cmd["distance_pls"]),
                        vel_clamped,
                        float(cmd["accel_pls"]),
                        float(cmd["decel_pls"]),
                        0.0,
                    )
        self.lbl_seq_status.setText(self._seq_runner.status_message)
        if self._seq_runner.current_index != prev_idx or not self._seq_runner.is_running:
            self._refresh_sequence_table()
        if self._seq_runner.state in ("COMPLETED", "FAULTED"):
            if self._seq_runner.state == "FAULTED" and prev_state == "RUNNING" and self.worker is not None:
                self.worker.stop_all_axes()
            if self._seq_runner.state == "COMPLETED" and hasattr(self, "_lab_tracker"):
                self._lab_tracker.record_event("sequence_completed")
            lvl = "INFO" if self._seq_runner.state == "COMPLETED" else "FAULT"
            self._append_alarm(lvl, "SEQ", self._seq_runner.status_message)

    def _refresh_sequence_table(self) -> None:
        if not hasattr(self, "tbl_sequence"):
            return
        pos_dec = self._scaler.pos_decimals()
        vel_dec = self._scaler.vel_decimals()
        self.tbl_sequence.setRowCount(len(self._seq_steps))
        for idx, step in enumerate(self._seq_steps):
            if step.step_type == "MoveRelative":
                dist_txt = f"{self._scaler.to_display(step.distance_pls):,.{pos_dec}f} {self._scaler.unit}"
                vel_disp = self._scaler.to_display(self._scaler.clamp_vel_pls_s(step.velocity_pls))
                rpm = self._scaler.to_rpm(self._scaler.clamp_vel_pls_s(step.velocity_pls))
                vel_txt = f"{vel_disp:,.{vel_dec}f} ({rpm:,.0f} RPM)"
                dwell_txt = "—"
            elif step.step_type == "Dwell":
                dist_txt, vel_txt = "—", "—"
                dwell_txt = f"{step.dwell_s:.2f}"
            elif step.step_type == "WaitTag":
                dist_txt = step.io_tag
                vel_txt = f"{step.condition_op} {step.condition_value}"
                dwell_txt = f"≤{step.timeout_s:.1f}s"
            elif step.step_type == "JumpIf":
                dist_txt = f"-> Step {step.jump_target}"
                vel_txt = f"{step.io_tag} {step.condition_op} {step.condition_value}"
                dwell_txt = "—"
            else:
                dist_txt, vel_txt, dwell_txt = "0 (Home)", "PLC Home", "—"

            if self._seq_runner.is_running and idx == self._seq_runner.current_index:
                status_txt = "ACTIVE"
            elif self._seq_runner.is_running and idx < self._seq_runner.current_index:
                status_txt = "DONE"
            elif self._seq_runner.state == "COMPLETED":
                status_txt = "DONE"
            else:
                status_txt = "PENDING"

            step_label = f"{step.step_type} [{step.axis_id}]" if step.axis_id else step.step_type
            row_vals = (str(idx + 1), step_label, dist_txt, vel_txt, dwell_txt, step.note, status_txt)
            for col, val in enumerate(row_vals):
                item = QTableWidgetItem(val)
                if status_txt == "ACTIVE":
                    item.setForeground(QColor("#38bdf8"))
                elif status_txt == "DONE":
                    item.setForeground(QColor("#6ee7b7"))
                self.tbl_sequence.setItem(idx, col, item)
        stage_dlg = getattr(self, "_stage_visualizer_dialog", None)
        if stage_dlg is not None and shiboken6.isValid(stage_dlg):
            stage_dlg.set_sequence_steps([s.to_dict() for s in self._seq_steps])

    @Slot()
    def _on_seq_up_clicked(self) -> None:
        self._move_seq_step(-1)

    @Slot()
    def _on_seq_down_clicked(self) -> None:
        self._move_seq_step(1)

    def _rebuild_demo_recipe_menu(self, lang: str | None = None) -> None:
        if not hasattr(self, "btn_seq_demo") or not shiboken6.isValid(self.btn_seq_demo):
            return
        old_menu = self.btn_seq_demo.menu()
        menu = QMenu(self.btn_seq_demo)
        for key in DEMO_RECIPE_KEYS:
            act = menu.addAction(t(f"seq.demo.{key}", lang=lang))
            act.triggered.connect(lambda _checked=False, rkey=key: self.load_demo_recipe(rkey))
        self.btn_seq_demo.setMenu(menu)
        if old_menu is not None and shiboken6.isValid(old_menu):
            old_menu.clear()
            old_menu.deleteLater()

    def load_demo_recipe(self, recipe_key: str) -> None:
        """Load one of the built-in classroom demo sequence recipes into Tab 4."""
        axis_ids = [str(ax.get("axis_id", "")) for ax in self._get_axes_list()]
        recipes = get_builtin_demo_recipes(axis_ids)
        steps = recipes.get(recipe_key)
        if steps is None:
            return
        self._seq_steps = steps
        if self.worker is not None:
            self.worker.set_extra_read_tags(self._collect_extra_read_tags())
        self._refresh_sequence_table()
        label = t(f"seq.demo.{recipe_key}")
        self._append_alarm("INFO", "SEQ", f"Loaded demo recipe '{label}' ({len(self._seq_steps)} steps).")
        if recipe_key == "pick_place_3axis" and len(axis_ids) < 3:
            self._append_alarm(
                "INFO",
                "SEQ",
                "Hint: Configure 3 axes via 'Manage Axes' to run all X/Y/Z axes simultaneously.",
            )

    @Slot()
    def _on_seq_save_clicked(self) -> None:
        recipes_dir = writable_app_dir() / "recipes"
        recipes_dir.mkdir(parents=True, exist_ok=True)
        path_str, _ = QFileDialog.getSaveFileName(
            self.window,
            "Save Sequence Recipe",
            str(recipes_dir / "sequence_recipe.json"),
            "JSON Files (*.json)",
        )
        if path_str:
            save_sequence_json(Path(path_str), self._seq_steps)
            self._append_alarm("INFO", "SEQ", f"Saved sequence recipe: {Path(path_str).name}")

    @Slot()
    def _on_seq_load_clicked(self) -> None:
        recipes_dir = writable_app_dir() / "recipes"
        path_str, _ = QFileDialog.getOpenFileName(
            self.window,
            "Load Sequence Recipe",
            str(recipes_dir if recipes_dir.exists() else writable_app_dir()),
            "JSON Files (*.json)",
        )
        if path_str:
            try:
                self._seq_steps = load_sequence_json(Path(path_str))
                if self.worker is not None:
                    self.worker.set_extra_read_tags(self._collect_extra_read_tags())
                self._refresh_sequence_table()
                self._append_alarm("INFO", "SEQ", f"Loaded {len(self._seq_steps)} steps from {Path(path_str).name}")
            except Exception as exc:
                QMessageBox.warning(self.window, "Load Recipe Failed", str(exc))
