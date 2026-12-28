"""Multi-axis selection, configuration, and per-axis UI state switching mixin."""

from __future__ import annotations

import copy
from typing import Any

import shiboken6
from PySide6.QtCore import Slot
from PySide6.QtWidgets import QDialog

from axis_dialog import AxesConfigDialog
from axis_manager import default_axis_config, normalize_axes_list
from multi_axis_dialog import MultiAxisOverviewDialog
from plc_worker import MotionSimulator
from stage_visualizer_dialog import StageVisualizerDialog
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, UnitScaler
from user_roles import get_permissions


class AxisControlMixin:
    """Mixin for SoftHMIController managing multi-axis selection and per-axis settings."""

    def _get_axes_list(self) -> list[dict[str, Any]]:
        axes = self._config.get("axes")
        if not isinstance(axes, list) or not axes:
            axes = normalize_axes_list(None, fallback_cfg=self._config)
            self._config["axes"] = axes
        return axes

    def _get_active_axis_dict(self) -> dict[str, Any]:
        axes = self._get_axes_list()
        for ax in axes:
            if ax.get("axis_id") == self._active_axis_id:
                return ax
        self._active_axis_id = str(axes[0]["axis_id"])
        self._config["active_axis_id"] = self._active_axis_id
        return axes[0]

    def _populate_axis_selector(self) -> None:
        if not hasattr(self, "cbo_active_axis"):
            return
        axes = self._get_axes_list()
        self.cbo_active_axis.blockSignals(True)
        self.cbo_active_axis.clear()
        for ax in axes:
            self.cbo_active_axis.addItem(str(ax.get("label", ax["axis_id"])), ax["axis_id"])
        idx = self.cbo_active_axis.findData(self._active_axis_id)
        if idx < 0:
            idx = 0
            if axes:
                self._active_axis_id = str(axes[0]["axis_id"])
                self._config["active_axis_id"] = self._active_axis_id
        self.cbo_active_axis.setCurrentIndex(idx)
        self.cbo_active_axis.blockSignals(False)
        multi = len(axes) > 1
        if hasattr(self, "btn_axis_overview"):
            self.btn_axis_overview.setVisible(multi)
        if hasattr(self, "btn_stop_all_axes"):
            self.btn_stop_all_axes.setVisible(multi)
            self.btn_stop_all_axes.setEnabled(self.worker is not None and self._conn_state in ("connected", "sim"))
        if hasattr(self, "_sync_multi_axis_trend_curves"):
            self._sync_multi_axis_trend_curves()
        self._refresh_axis_summary_label()

    def _save_active_axis_from_ui(self) -> None:
        ax = self._get_active_axis_dict()
        ax["display_unit"] = self._scaler.unit
        scales = ax.setdefault("scales_by_unit", copy.deepcopy(DEFAULT_SCALES_BY_UNIT))
        scales[self._scaler.unit] = self._scaler.effective_scale
        ax["pulses_per_rev"] = self._scaler.pulses_per_rev
        ax["travel_limit_pls"] = float(self._travel_limit_pls)
        if hasattr(self, "spin_target_pos"):
            ax["distance"] = self._scaler.to_plc(self.spin_target_pos.value())
            ax["velocity"] = self._scaler.clamp_vel_pls_s(
                self._scaler.to_plc(self.spin_target_vel.value())
            )
            ax["accel"] = self._scaler.to_plc(self.spin_accel.value())
            ax["decel"] = self._scaler.to_plc(self.spin_decel.value())
            ax["jerk"] = float(self.spin_jerk.value())

    def _load_active_axis_into_ui(self) -> None:
        ax = self._get_active_axis_dict()
        unit = str(ax.get("display_unit", "pls"))
        scales = dict(ax.get("scales_by_unit", DEFAULT_SCALES_BY_UNIT))
        scale = float(scales.get(unit, 1.0))
        ppr = float(ax.get("pulses_per_rev", DEFAULT_PULSES_PER_REV))

        self._config["display_unit"] = unit
        self._config["scales_by_unit"] = copy.deepcopy(scales)
        self._config["pulses_per_rev"] = ppr

        self._scaler = UnitScaler(unit, scale, ppr)
        self._travel_limit_pls = max(
            1.0, float(ax.get("travel_limit_pls", MotionSimulator.SOFT_LIMIT_UNITS))
        )

        self.cbo_display_unit.blockSignals(True)
        u_idx = self.cbo_display_unit.findText(self._scaler.unit)
        if u_idx >= 0:
            self.cbo_display_unit.setCurrentIndex(u_idx)
        self.cbo_display_unit.blockSignals(False)

        self.spin_pulses_per_unit.blockSignals(True)
        self.spin_pulses_per_unit.setValue(self._scaler.effective_scale)
        perms = get_permissions(self._active_role)
        self.spin_pulses_per_unit.setEnabled(perms.can_edit_scaling and (self._scaler.unit != "pls"))
        self.spin_pulses_per_unit.blockSignals(False)

        self.spin_pulses_per_rev.blockSignals(True)
        self.spin_pulses_per_rev.setValue(self._scaler.pulses_per_rev)
        self.spin_pulses_per_rev.blockSignals(False)

        self._apply_unit_formatting()
        self._set_motion_spinboxes_from_plc(
            distance_pls=float(ax.get("distance", 500_000.0)),
            velocity_pls=float(ax.get("velocity", 500_000.0)),
            accel_pls=float(ax.get("accel", 500.0)),
            decel_pls=float(ax.get("decel", 500.0)),
            jerk=float(ax.get("jerk", 0.0)),
        )

        axes = self._get_axes_list()
        drive_model = str(ax.get("drive_model", "R88D-KN02H-ECT"))
        if len(axes) > 1:
            drv_lbl = f"ACCURAX G5 ({drive_model} | {ax['axis_id']})"
        else:
            drv_lbl = f"ACCURAX G5 ({drive_model})"
        plc_lbl = self._config.get("smc2_project", {}).get("plc_label")
        self.hw_topology.set_hardware_labels(plc_label=plc_lbl, drive_label=drv_lbl)
        self._refresh_axis_summary_label()

    def _refresh_axis_summary_label(
        self,
        all_axes_status: dict[str, dict[str, Any]] | None = None,
    ) -> None:
        if not hasattr(self, "lbl_axis_summary"):
            return
        axes = self._get_axes_list()
        ax = self._get_active_axis_dict()
        pfx = str(ax.get("tag_prefix", "")) or "(none)"
        node = int(ax.get("ecat_node", 1) or 1)
        drive = str(ax.get("drive_model", "R88D-KN02H-ECT"))

        if len(axes) > 1 and all_axes_status:
            parts: list[str] = []
            for idx, item in enumerate(axes):
                aid = str(item["axis_id"])
                st = all_axes_status.get(aid)
                if st is None:
                    parts.append(f"Ax{idx}: --")
                elif st.get("fault"):
                    parts.append(f"Ax{idx}: FLT")
                elif st.get("busy"):
                    parts.append(f"Ax{idx}: RUN")
                elif st.get("servo_on"):
                    parts.append(f"Ax{idx}: ON")
                else:
                    parts.append(f"Ax{idx}: OFF")
            self.lbl_axis_summary.setText(
                f"Node {node} | Prefix: {pfx} | {' | '.join(parts)}"
            )
        else:
            self.lbl_axis_summary.setText(f"Node {node} | Prefix: {pfx} | {drive}")

    @Slot(int)
    def _on_active_axis_changed(self, index: int) -> None:
        if index < 0 or not hasattr(self, "cbo_active_axis"):
            return
        axis_id = str(self.cbo_active_axis.itemData(index) or "").strip()
        if axis_id:
            self.select_axis(axis_id, persist=True)

    def select_axis(self, axis_id: str, *, persist: bool = True) -> bool:
        """Switch the active motion axis, preserving outgoing axis settings."""
        axes = self._get_axes_list()
        if not any(ax.get("axis_id") == axis_id for ax in axes):
            return False
        if axis_id == self._active_axis_id:
            return True

        self._abort_sequence("Aborted: active axis changed")
        self._save_active_axis_from_ui()

        self._active_axis_id = axis_id
        self._config["active_axis_id"] = axis_id
        self._load_active_axis_into_ui()

        self._time_buf.clear()
        self._vel_buf.clear()
        self._torque_buf.clear()
        self._follow_err_buf.clear()
        self._peak_vel_pls = 0.0
        self._peak_torque = 0.0
        self._peak_follow_err_pls = 0.0
        if hasattr(self, "curve_vel"):
            self.curve_vel.setData([], [])
        if hasattr(self, "curve_torque"):
            self.curve_torque.setData([], [])
        if hasattr(self, "curve_follow_err"):
            self.curve_follow_err.setData([], [])
        if hasattr(self, "_clear_multi_axis_trend_bufs"):
            self._clear_multi_axis_trend_bufs()
        if hasattr(self, "_sync_multi_axis_trend_curves"):
            self._sync_multi_axis_trend_curves()
        self._refresh_peak_stats_label()
        self._last_fault_active = False
        self._last_snapshot = None
        if hasattr(self, "_reset_drive_diag_indicators"):
            self._reset_drive_diag_indicators()

        if self.worker is not None:
            self.worker.select_axis(axis_id)
        else:
            self._refresh_hw_topology_offline()

        if hasattr(self, "cbo_active_axis"):
            self.cbo_active_axis.blockSignals(True)
            idx = self.cbo_active_axis.findData(axis_id)
            if idx >= 0:
                self.cbo_active_axis.setCurrentIndex(idx)
            self.cbo_active_axis.blockSignals(False)

        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            drv, proj_name = self._current_drive_info()
            active_node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
            self._drive_params_dialog.set_default_node_adr(active_node)
            self._drive_params_dialog.set_project_params(drv, proj_name)

        if self._multi_axis_dialog is not None and shiboken6.isValid(self._multi_axis_dialog):
            self._multi_axis_dialog.set_axes(self._get_axes_list(), self._active_axis_id)

        self._append_alarm("INFO", "AXIS", f"Active axis switched to {axis_id}.")
        if persist:
            self._save_ui_to_config()
        return True

    @Slot()
    def _on_manage_axes_clicked(self) -> None:
        self._save_active_axis_from_ui()
        dlg = AxesConfigDialog(
            axes=self._get_axes_list(),
            active_axis_id=self._active_axis_id,
            parent=self.window,
        )
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.apply_axes_config(dlg.result_axes(), persist=True)

    def apply_axes_config(
        self,
        new_axes: list[dict[str, Any]],
        *,
        active_axis_id: str | None = None,
        persist: bool = True,
    ) -> None:
        """Apply an updated list of axis configurations live and persist."""
        normalized = normalize_axes_list(new_axes, fallback_cfg=self._config)
        self._config["axes"] = normalized
        valid_ids = [ax["axis_id"] for ax in normalized]
        target_id = active_axis_id if active_axis_id in valid_ids else self._active_axis_id
        if target_id not in valid_ids:
            target_id = valid_ids[0] if valid_ids else default_axis_config(0).axis_id
        self._active_axis_id = target_id
        self._config["active_axis_id"] = target_id

        self._populate_axis_selector()
        self._load_active_axis_into_ui()

        if self.worker is not None:
            self.worker.update_axes(normalized, target_id)
        else:
            self._refresh_hw_topology_offline()

        if self._multi_axis_dialog is not None and shiboken6.isValid(self._multi_axis_dialog):
            self._multi_axis_dialog.set_axes(normalized, target_id)
        if self._stage_visualizer_dialog is not None and shiboken6.isValid(self._stage_visualizer_dialog):
            self._stage_visualizer_dialog.set_axes(normalized)

        if persist:
            self._save_ui_to_config()

    @Slot()
    def _on_stop_all_axes_clicked(self) -> None:
        self._abort_sequence("Stopped all axes")
        if self.worker is not None:
            self.worker.stop_all_axes()
            self._append_alarm("WARN", "SAFETY", "STOP ALL AXES issued across all configured axes.")

    @Slot()
    def _on_axis_overview_clicked(self) -> None:
        if self._multi_axis_dialog is not None and shiboken6.isValid(self._multi_axis_dialog):
            self._multi_axis_dialog.set_axes(self._get_axes_list(), self._active_axis_id)
            self._multi_axis_dialog.set_controls_enabled(self.worker is not None and self._conn_state in ("connected", "sim"))
            if self._last_snapshot is not None:
                self._multi_axis_dialog.update_snapshot(self._last_snapshot)
            self._multi_axis_dialog.show()
            self._multi_axis_dialog.raise_()
            self._multi_axis_dialog.activateWindow()
            return

        dlg = MultiAxisOverviewDialog(
            axes=self._get_axes_list(),
            active_axis_id=self._active_axis_id,
            connected=(self.worker is not None and self._conn_state in ("connected", "sim")),
            parent=self.window,
        )
        dlg.stop_all_requested.connect(self._on_stop_all_axes_clicked)
        dlg.servo_off_all_requested.connect(
            lambda: self.worker.servo_off_all_axes() if self.worker is not None else None
        )
        dlg.axis_servo_toggled.connect(
            lambda aid, en: self.worker.enqueue_write_for_axis(aid, "cmd_servo_on", en) if self.worker is not None else None
        )
        dlg.axis_home_requested.connect(
            lambda aid: self.worker.enqueue_pulse_for_axis(aid, "cmd_home") if self.worker is not None else None
        )
        dlg.axis_stop_requested.connect(
            lambda aid: self.worker.enqueue_pulse_for_axis(aid, "cmd_stop") if self.worker is not None else None
        )
        dlg.axis_select_requested.connect(lambda aid: self.select_axis(aid, persist=True))
        dlg.stage_view_requested.connect(self._on_stage_view_clicked)
        if self._last_snapshot is not None:
            dlg.update_snapshot(self._last_snapshot)
        self._multi_axis_dialog = dlg
        dlg.show()

    @Slot()
    def _on_stage_view_clicked(self) -> None:
        seq_dicts = [s.to_dict() for s in getattr(self, "_seq_steps", [])]
        if self._stage_visualizer_dialog is not None and shiboken6.isValid(self._stage_visualizer_dialog):
            self._stage_visualizer_dialog.set_axes(self._get_axes_list())
            self._stage_visualizer_dialog.set_sequence_steps(seq_dicts)
            if self._last_snapshot is not None:
                self._stage_visualizer_dialog.update_snapshot(self._last_snapshot)
            self._stage_visualizer_dialog.show()
            self._stage_visualizer_dialog.raise_()
            self._stage_visualizer_dialog.activateWindow()
            return
        dlg = StageVisualizerDialog(
            self._get_axes_list(),
            sequence_steps=seq_dicts,
            parent=self.window,
        )
        if self._last_snapshot is not None:
            dlg.update_snapshot(self._last_snapshot)
        self._stage_visualizer_dialog = dlg
        dlg.show()
