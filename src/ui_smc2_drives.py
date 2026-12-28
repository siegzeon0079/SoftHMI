"""Sysmac .smc2 import, Accurax G5 drive params, scanner, diagnostics, tuning, and tools mixin."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import Slot
from PySide6.QtWidgets import QMessageBox

from axis_manager import axis_configs_from_smc2
from commissioning_dialog import CommissioningWizardDialog
from config_manager import DEFAULT_SCALES_BY_UNIT
from drive_diag_dialog import DriveDiagDialog
from drive_params_dialog import DriveParamsDialog
from drive_scanner import DriveScanResult
from drive_scanner_dialog import DriveScannerDialog
from g5_catalog import G5_MAGIC_CLEAR_HISTORY, G5_MAGIC_ERROR_RESET
from g5_decoders import DiagHistoryEntry, decode_cia402_statusword, decode_g5_digital_inputs
from lab_exercises_dialog import LabExercisesDialog
from maintenance_dialog import MaintenanceDialog
from maintenance_tracker import DriveMaintenanceRecord, is_absolute_motor
from motion_simulator import MotionSimulator
from profile_dialog import MotionProfileDialog
from smc2_dialog import Smc2ImportDialog
from smc2_reader import (
    ServoDriveInfo,
    ServoParam,
    Smc2Summary,
    lookup_g5_param,
    pn_to_coe,
    read_smc2,
)
from tag_watch_dialog import TagWatchDialog
from tuning_dialog import TuningAssistantDialog
from user_roles import ROLE_ENGINEER, get_permissions


class Smc2DrivesMixin:
    """Mixin for .smc2 import, G5 drive parameters, scanner, SDO, and engineering dialogs."""

    def _seed_worker_sdo_from_config(self) -> None:
        if self.worker is None or not self.worker.sim_mode:
            return
        smc2_cfg = self._config.get("smc2_project", {})
        by_node = smc2_cfg.get("pn_params_by_node", {}) if isinstance(smc2_cfg, dict) else {}
        axes = self._get_axes_list()
        if by_node:
            for ax in axes:
                node_key = str(int(ax.get("ecat_node", 1) or 1))
                entry = by_node.get(node_key)
                pn_map = entry.get("pn_params", {}) if isinstance(entry, dict) else {}
                sdo_vals: dict[tuple[int, int], Any] = {}
                for idx_name, val in pn_map.items():
                    coe = pn_to_coe(str(idx_name))
                    if coe is not None:
                        try:
                            num = float(val)
                            sdo_vals[coe] = int(num) if num.is_integer() else num
                        except (TypeError, ValueError):
                            sdo_vals[coe] = val
                if sdo_vals:
                    self.worker.seed_sim_sdo(sdo_vals, axis_id=str(ax["axis_id"]))
            return
        pn_map = smc2_cfg.get("pn_params", {}) if isinstance(smc2_cfg, dict) else {}
        sdo_values: dict[tuple[int, int], Any] = {}
        for idx_name, val in pn_map.items():
            coe = pn_to_coe(str(idx_name))
            if coe is not None:
                try:
                    num = float(val)
                    sdo_values[coe] = int(num) if num.is_integer() else num
                except (TypeError, ValueError):
                    sdo_values[coe] = val
        if sdo_values:
            self.worker.seed_sim_sdo(sdo_values)

    def load_smc2_project(
        self,
        path: Path,
        apply_options: dict[str, bool] | None = None,
    ) -> Smc2Summary:
        """Read a Sysmac Studio ``.smc2`` archive and apply selected settings to SoftHMI."""
        summary = read_smc2(Path(path))
        self._apply_smc2_summary(summary, apply_options)
        return summary

    def _apply_smc2_summary(
        self,
        summary: Smc2Summary,
        apply_options: dict[str, bool] | None = None,
    ) -> None:
        if not get_permissions(self._active_role).can_load_smc2:
            self._append_alarm("WARN", "ROLE", "Blocked .smc2 apply: Engineer role required.")
            self.statusbar.showMessage("Permission denied: Engineer role required to load .smc2 projects.")
            return
        opts = {
            "apply_ip": True,
            "apply_profile": True,
            "apply_scaling": True,
            "apply_hw_labels": True,
            "apply_drive_params": True,
            "apply_soft_limits": any(ax.soft_limit_enabled for ax in summary.axes),
            "apply_axes": True,
        }
        if apply_options:
            opts.update(apply_options)

        self._smc2_summary = summary
        smc2_cfg = self._config.setdefault("smc2_project", {})
        if not isinstance(smc2_cfg, dict):
            smc2_cfg = {}
            self._config["smc2_project"] = smc2_cfg
        smc2_cfg["path"] = str(summary.path)
        smc2_cfg["project_name"] = summary.controller.project_name or summary.path.stem

        is_idle = self.worker is None
        if opts["apply_ip"] and is_idle and summary.controller.ip_address:
            self.line_plc_ip.setText(summary.controller.ip_address)

        if opts["apply_profile"] and is_idle:
            p_idx = self.cbo_tag_profile.findText(summary.recommended_profile)
            if p_idx >= 0:
                self.cbo_tag_profile.setCurrentIndex(p_idx)

        if opts.get("apply_axes", True) and summary.axes:
            existing_by_id = {ax["axis_id"]: ax for ax in self._get_axes_list()}
            imported_axes = []
            for ax_cfg in axis_configs_from_smc2(summary):
                ax_dict = ax_cfg.to_dict()
                prev = existing_by_id.get(ax_dict["axis_id"])
                if prev:
                    for m_key in ("distance", "velocity", "accel", "decel", "jerk"):
                        ax_dict[m_key] = prev.get(m_key, ax_dict[m_key])
                    if not opts["apply_scaling"]:
                        ax_dict["display_unit"] = prev.get("display_unit", ax_dict["display_unit"])
                        ax_dict["scales_by_unit"] = prev.get("scales_by_unit", ax_dict["scales_by_unit"])
                        ax_dict["pulses_per_rev"] = prev.get("pulses_per_rev", ax_dict["pulses_per_rev"])
                    if not opts["apply_soft_limits"]:
                        ax_dict["travel_limit_pls"] = prev.get("travel_limit_pls", ax_dict["travel_limit_pls"])
                elif not opts["apply_soft_limits"]:
                    ax_dict["travel_limit_pls"] = MotionSimulator.SOFT_LIMIT_UNITS
                imported_axes.append(ax_dict)
            target_aid = (
                self._active_axis_id
                if self._active_axis_id in {a["axis_id"] for a in imported_axes}
                else imported_axes[0]["axis_id"]
            )
            self.apply_axes_config(imported_axes, active_axis_id=target_aid, persist=False)
        else:
            if opts["apply_scaling"] and summary.axes:
                ax = summary.axes[0]
                self.spin_pulses_per_rev.blockSignals(True)
                self.spin_pulses_per_rev.setValue(ax.pulses_per_rev)
                self.spin_pulses_per_rev.blockSignals(False)
                self._on_ppr_changed(ax.pulses_per_rev)

                scales = self._config.setdefault("scales_by_unit", dict(DEFAULT_SCALES_BY_UNIT))
                if ax.unit_label != "pls":
                    scales[ax.unit_label] = max(1e-6, float(ax.pulses_per_unit))
                self.cbo_display_unit.blockSignals(True)
                u_idx = self.cbo_display_unit.findText(ax.unit_label)
                if u_idx >= 0:
                    self.cbo_display_unit.setCurrentIndex(u_idx)
                self.cbo_display_unit.blockSignals(False)
                self._switch_scaler(ax.unit_label, float(scales.get(ax.unit_label, 1.0)))

            if opts["apply_soft_limits"] and summary.axes and summary.axes[0].soft_limit_enabled:
                ax = summary.axes[0]
                lim_disp = max(abs(ax.soft_limit_pos), abs(ax.soft_limit_neg))
                lim_pls = max(1.0, lim_disp * ax.pulses_per_unit)
                self._travel_limit_pls = lim_pls
                smc2_cfg["travel_limit_pls"] = lim_pls

        if opts["apply_hw_labels"]:
            plc_lbl = f"OMRON {summary.controller.model} PLC"
            if summary.drives:
                d = summary.drives[0]
                active_ax_cfg = self._get_active_axis_dict()
                drv_model = str(active_ax_cfg.get("drive_model", d.model))
                drv_lbl = (
                    f"ACCURAX G5 ({drv_model} | {active_ax_cfg['axis_id']})"
                    if len(self._get_axes_list()) > 1
                    else f"ACCURAX G5 ({drv_model})"
                )
                smc2_cfg["ecat_node"] = d.node_address
                smc2_cfg["drive_model"] = d.model
                smc2_cfg["drive_firmware"] = d.firmware
            else:
                drv_lbl = None
            smc2_cfg["plc_label"] = plc_lbl
            if drv_lbl:
                smc2_cfg["drive_label"] = drv_lbl
            self.hw_topology.set_hardware_labels(plc_label=plc_lbl, drive_label=drv_lbl)

        if opts["apply_drive_params"] and summary.drives:
            d = summary.drives[0]
            smc2_cfg["ecat_node"] = d.node_address
            smc2_cfg["drive_model"] = d.model
            smc2_cfg["drive_firmware"] = d.firmware
            smc2_cfg["pn_params"] = {p.index: p.value for p in d.parameters}
            smc2_cfg["pn_params_by_node"] = {
                str(drv.node_address): {
                    "model": drv.model,
                    "firmware": drv.firmware,
                    "pn_params": {p.index: p.value for p in drv.parameters},
                }
                for drv in summary.drives
            }
            self._seed_worker_sdo_from_config()

        if self._last_snapshot is not None:
            self._on_telemetry_updated(self._last_snapshot)
        else:
            self._refresh_hw_topology_offline()

        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            drv, proj_name = self._current_drive_info()
            active_node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
            self._drive_params_dialog.set_default_node_adr(active_node)
            self._drive_params_dialog.set_project_params(drv, proj_name)

        self._save_ui_to_config()
        self._append_alarm(
            "INFO",
            "SMC2",
            f"Loaded {summary.path.name}: {summary.controller.model} ({summary.controller.ip_address}), "
            f"{len(summary.published_global_names)} published globals.",
        )

    @Slot()
    def _on_load_smc2_clicked(self) -> None:
        if not get_permissions(self._active_role).can_load_smc2:
            self._append_alarm("WARN", "ROLE", "Blocked .smc2 load: Engineer role required.")
            self.statusbar.showMessage("Permission denied: Engineer role required to load .smc2 projects.")
            return
        dlg = Smc2ImportDialog(
            summary=self._smc2_summary,
            on_apply=self._apply_smc2_summary,
            on_open_drive_params=self._on_drive_params_clicked,
            parent=self.window,
        )
        dlg.exec()

    @Slot()
    def _on_load_nahmi_layout_clicked(self) -> None:
        """Open a single-file ``.smc2`` NA-HMI layout in a non-invasive secondary dialog."""
        from PySide6.QtWidgets import QFileDialog

        from nahmi_canvas import NahmiLayoutDialog
        from nahmi_loader import load_nahmi_layout
        from smc2_reader import Smc2ReadError

        selected, _ = QFileDialog.getOpenFileName(
            self.window,
            "Open .smc2 NA-HMI Layout",
            "",
            "Sysmac Studio Projects (*.smc2);;All Files (*)",
        )
        if not selected:
            return
        try:
            layout = load_nahmi_layout(selected)
        except Smc2ReadError as exc:
            QMessageBox.warning(self.window, "Load .smc2 Layout", str(exc))
            return

        local_cache: dict[str, Any] = {}

        def _read_tag(name: str) -> Any:
            if name in local_cache:
                return local_cache[name]
            snap = getattr(self, "_last_snapshot", None)
            if snap is not None:
                extras = getattr(snap, "extra_tags", None)
                if isinstance(extras, dict) and name in extras:
                    return extras[name]
                if hasattr(snap, name):
                    return getattr(snap, name)
            return None

        def _write_tag(name: str, value: Any) -> None:
            local_cache[name] = value
            worker = getattr(self, "worker", None)
            if worker is not None:
                worker.enqueue_write(name, value)

        if self._nahmi_layout_dialog is not None and shiboken6.isValid(self._nahmi_layout_dialog):
            self._nahmi_layout_dialog.close()
        dlg = NahmiLayoutDialog(
            layout,
            read_tag=_read_tag,
            write_tag=_write_tag,
            parent=self.window,
        )
        self._nahmi_layout_dialog = dlg
        dlg.show()

    def _current_drive_info(self) -> tuple[ServoDriveInfo | None, str]:
        active_ax = self._get_active_axis_dict()
        active_node = int(active_ax.get("ecat_node", 1) or 1)
        if self._smc2_summary is not None and self._smc2_summary.drives:
            proj_title = self._smc2_summary.controller.project_name or self._smc2_summary.path.stem
            matched = next((d for d in self._smc2_summary.drives if d.node_address == active_node), None)
            return matched or self._smc2_summary.drives[0], proj_title
        smc2_cfg = self._config.get("smc2_project", {})
        by_node = smc2_cfg.get("pn_params_by_node", {}) if isinstance(smc2_cfg, dict) else {}
        node_entry = by_node.get(str(active_node)) if isinstance(by_node, dict) else None
        if isinstance(node_entry, dict) and node_entry.get("pn_params"):
            pn_map = node_entry["pn_params"]
            drv_model = str(node_entry.get("model", active_ax.get("drive_model", "R88D-KN02H-ECT")))
            drv_fw = str(node_entry.get("firmware", ""))
            drv_node = active_node
        else:
            pn_map = smc2_cfg.get("pn_params", {}) if isinstance(smc2_cfg, dict) else {}
            drv_model = str(smc2_cfg.get("drive_model", "R88D-KN02H-ECT"))
            drv_fw = str(smc2_cfg.get("drive_firmware", ""))
            drv_node = int(smc2_cfg.get("ecat_node", active_node) or active_node)
        if pn_map:
            params: list[ServoParam] = []
            for idx_name, val in pn_map.items():
                coe = pn_to_coe(str(idx_name))
                desc, unit, cat = lookup_g5_param(str(idx_name))
                params.append(
                    ServoParam(
                        index=str(idx_name),
                        value=str(val),
                        coe_index=coe[0] if coe else None,
                        coe_subindex=coe[1] if coe else 0,
                        description=desc,
                        unit=unit,
                        category=cat,
                    )
                )
            drv = ServoDriveInfo(
                model=drv_model,
                firmware=drv_fw,
                node_address=drv_node,
                parameters=params,
            )
            return drv, str(smc2_cfg.get("project_name", ""))
        return None, ""

    def _sync_drive_params_permissions(self) -> None:
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            perms = get_permissions(self._active_role)
            self._drive_params_dialog.set_write_permission(
                perms.can_write_drive_sdo,
                is_online,
                can_load_smc2=perms.can_load_smc2,
            )

    @Slot()
    def _on_drive_params_clicked(self) -> None:
        drv, proj_name = self._current_drive_info()
        active_node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        if self._drive_params_dialog is None or not shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog = DriveParamsDialog(
                drive_info=drv,
                project_name=proj_name,
                on_read_live=self._request_live_sdo_reads,
                on_load_smc2=self._on_load_smc2_clicked,
                on_write_live=self._request_live_sdo_writes,
                on_open_tuning=self._on_open_tuning_assistant,
                on_open_maintenance=self._on_open_maintenance_dialog,
                travel_limit_pls=self._travel_limit_pls,
                default_node_adr=active_node,
                parent=self.window,
            )
        else:
            self._drive_params_dialog.set_default_node_adr(active_node)
            self._drive_params_dialog.set_project_params(drv, proj_name)
            self._drive_params_dialog.set_travel_limit_pls(self._travel_limit_pls)
        self._sync_drive_params_permissions()
        self._drive_params_dialog.show()
        self._drive_params_dialog.raise_()
        self._drive_params_dialog.activateWindow()

    def _sync_tuning_permissions(self) -> None:
        if self._tuning_dialog is not None and shiboken6.isValid(self._tuning_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            self._tuning_dialog.set_permissions(can_write, is_online)

    @Slot()
    def _on_open_tuning_assistant(self) -> None:
        drv, proj_name = self._current_drive_info()
        ax = self._get_active_axis_dict()
        node = drv.node_address if drv is not None else int(ax.get("ecat_node", 1) or 1)
        model = drv.model if drv is not None else str(ax.get("drive_model", "R88D-KN02H-ECT"))
        if self._tuning_dialog is None or not shiboken6.isValid(self._tuning_dialog):
            self._tuning_dialog = TuningAssistantDialog(
                node_adr=node,
                drive_model=model,
                project_name=proj_name,
                on_write_live=self._request_live_sdo_writes,
                on_reset_peak_fe=self._on_reset_peaks_clicked,
                parent=self.window,
            )
        else:
            self._tuning_dialog.set_target(node, model, proj_name)
        self._sync_tuning_permissions()
        self._tuning_dialog.show()
        self._tuning_dialog.raise_()
        self._tuning_dialog.activateWindow()

    def _get_active_maintenance_record(self) -> DriveMaintenanceRecord:
        ax = self._get_active_axis_dict()
        node = int(ax.get("ecat_node", 1) or 1)
        drive_key = f"Node {node}"
        drive_model = str(ax.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT")
        records = self._config.setdefault("maintenance_records", {})
        raw = records.get(drive_key)
        if isinstance(raw, dict):
            rec = DriveMaintenanceRecord.from_dict(raw, default_key=drive_key)
        else:
            motor = "R88M-K20030H-BS2"
            rec = DriveMaintenanceRecord(
                drive_key=drive_key,
                drive_model=drive_model,
                motor_model=motor,
                is_absolute_encoder=is_absolute_motor(motor),
            )
            records[drive_key] = rec.to_dict()
        return rec

    def _update_maintenance_counters(self, snap: Any) -> None:
        records = self._config.setdefault("maintenance_records", {})
        rec = self._get_active_maintenance_record()
        now_ts = float(snap.timestamp)
        if self._last_maint_ts is not None and 0.0 < (now_ts - self._last_maint_ts) < 5.0:
            rec.operating_hours += (now_ts - self._last_maint_ts) / 3600.0
        self._last_maint_ts = now_ts
        if snap.servo_on and not self._last_maint_servo_on:
            rec.servo_on_cycles += 1
        self._last_maint_servo_on = bool(snap.servo_on)
        records[rec.drive_key] = rec.to_dict()
        if self._maintenance_dialog is not None and shiboken6.isValid(self._maintenance_dialog):
            self._sync_maintenance_permissions()

    def _sync_maintenance_permissions(self) -> None:
        if self._maintenance_dialog is not None and shiboken6.isValid(self._maintenance_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            servo_on = bool(getattr(self._last_snapshot, "servo_on", False))
            self._maintenance_dialog.set_permissions(can_write, is_online, servo_on)

    def _on_save_maintenance_record(self, rec: DriveMaintenanceRecord) -> None:
        records = self._config.setdefault("maintenance_records", {})
        records[rec.drive_key] = rec.to_dict()
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.set_motor_model(rec.motor_model)
        if self._save_on_exit:
            self._save_ui_to_config()

    @Slot()
    def _on_open_maintenance_dialog(self) -> None:
        ax = self._get_active_axis_dict()
        node = int(ax.get("ecat_node", 1) or 1)
        rec = self._get_active_maintenance_record()
        if self._maintenance_dialog is None or not shiboken6.isValid(self._maintenance_dialog):
            self._maintenance_dialog = MaintenanceDialog(
                record=rec,
                node_adr=node,
                on_save_record=self._on_save_maintenance_record,
                on_write_live=self._request_live_sdo_writes,
                parent=self.window,
            )
        else:
            self._maintenance_dialog.set_record(rec, node)
        self._sync_maintenance_permissions()
        self._maintenance_dialog.show()
        self._maintenance_dialog.raise_()
        self._maintenance_dialog.activateWindow()

    def _sync_commissioning_permissions(self) -> None:
        if self._commissioning_dialog is not None and shiboken6.isValid(self._commissioning_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            self._commissioning_dialog.set_permissions(can_write, is_online)
            self._commissioning_dialog.set_calibration_connection(
                is_online,
                self._conn_state == "sim",
            )

    @Slot()
    def _on_open_commissioning_wizard(self) -> None:
        ax = self._get_active_axis_dict()
        node = int(ax.get("ecat_node", 1) or 1)
        drv_model = str(ax.get("drive_model", "R88D-KN02H-ECT") or "R88D-KN02H-ECT")
        rec = self._get_active_maintenance_record()
        ip_addr = self.line_plc_ip.text().strip() or "192.168.250.1"
        if self._commissioning_dialog is None or not shiboken6.isValid(self._commissioning_dialog):
            self._commissioning_dialog = CommissioningWizardDialog(
                state=self._commissioning_state,
                on_write_live=self._request_live_sdo_writes,
                on_read_position=self._request_live_sdo_reads,
                parent=self.window,
            )
        self._commissioning_dialog.set_target(
            drv_model,
            rec.motor_model,
            ip_addr,
            node,
            axis_id=str(ax.get("axis_id", "MC_Axis000")),
            pulses_per_rev=float(ax.get("pulses_per_rev", self._scaler.pulses_per_rev)),
        )
        self._sync_commissioning_permissions()
        self._commissioning_dialog.show()
        self._commissioning_dialog.raise_()
        self._commissioning_dialog.activateWindow()

    def _pull_tab1_motion_params(self) -> dict[str, float]:
        return {
            "distance": self._scaler.to_plc(self.spin_target_pos.value()),
            "velocity": self._scaler.to_plc(self.spin_target_vel.value()),
            "accel": self._scaler.to_plc(self.spin_accel.value()),
            "decel": self._scaler.to_plc(self.spin_decel.value()),
            "jerk": float(self.spin_jerk.value()),
            "pulses_per_rev": self._scaler.pulses_per_rev,
        }

    def _apply_profile_to_tab1(
        self,
        distance_pls: float,
        velocity_pls_s: float,
        accel_pls_s2: float,
        decel_pls_s2: float,
        jerk_pls_s3: float,
    ) -> None:
        self.spin_target_pos.setValue(self._scaler.to_display(distance_pls))
        self.spin_target_vel.setValue(self._scaler.to_display(velocity_pls_s))
        self.spin_accel.setValue(self._scaler.to_display(accel_pls_s2))
        self.spin_decel.setValue(self._scaler.to_display(decel_pls_s2))
        self.spin_jerk.setValue(float(jerk_pls_s3))

    @Slot()
    def _on_open_profile_preview(self) -> None:
        params = self._pull_tab1_motion_params()
        if self._profile_dialog is None or not shiboken6.isValid(self._profile_dialog):
            self._profile_dialog = MotionProfileDialog(
                distance_pls=params["distance"],
                velocity_pls_s=params["velocity"],
                accel_pls_s2=params["accel"],
                decel_pls_s2=params["decel"],
                jerk_pls_s3=params["jerk"],
                pulses_per_rev=params["pulses_per_rev"],
                on_pull_tab1=self._pull_tab1_motion_params,
                on_apply_tab1=self._apply_profile_to_tab1,
                parent=self.window,
            )
        else:
            self._profile_dialog.set_parameters(
                params["distance"],
                params["velocity"],
                params["accel"],
                params["decel"],
                params["jerk"],
                params["pulses_per_rev"],
            )
        self._profile_dialog.show()
        self._profile_dialog.raise_()
        self._profile_dialog.activateWindow()

    @Slot()
    def _on_open_lab_exercises(self) -> None:
        if self._lab_dialog is None or not shiboken6.isValid(self._lab_dialog):
            self._lab_dialog = LabExercisesDialog(self._lab_tracker, parent=self.window)
        else:
            self._lab_dialog.refresh_ui()
        self._lab_dialog.show()
        self._lab_dialog.raise_()
        self._lab_dialog.activateWindow()

    def _request_live_sdo_reads(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        if self.worker is None:
            QMessageBox.information(
                self.window,
                "Not Connected",
                "Connect in Simulation Mode or to a live NJ301 PLC before reading drive CoE parameters.",
            )
            return
        self.worker.enqueue_sdo_reads(node_adr, items)

    def _request_live_sdo_writes(self, node_adr: int, items: list[dict[str, Any]]) -> None:
        if not get_permissions(self._active_role).can_write_drive_sdo:
            QMessageBox.warning(
                self.window,
                "Engineer Role Required",
                "Switch to Engineer role before writing CoE SDO parameters to the Servo Drive.",
            )
            return
        if self.worker is None:
            QMessageBox.information(
                self.window,
                "Not Connected",
                "Connect in Simulation Mode or to a live NJ301 PLC before writing drive CoE parameters.",
            )
            return
        self.worker.enqueue_sdo_writes(node_adr, items)

    @Slot(dict)
    def _on_sdo_read_completed(self, result: dict[str, Any]) -> None:
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.on_sdo_result(result)
        if self._commissioning_dialog is not None and shiboken6.isValid(self._commissioning_dialog):
            self._commissioning_dialog.on_sdo_read_completed(result)

    @Slot(dict)
    def _on_sdo_write_result(self, result: dict[str, Any]) -> None:
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.on_sdo_write_result(result)
        if self._maintenance_dialog is not None and shiboken6.isValid(self._maintenance_dialog):
            self._maintenance_dialog.on_sdo_write_result(result)
        key = str(result.get("key", ""))
        if result.get("ok") and result.get("readback_match", True):
            self._append_alarm("INFO", "SDO", f"SDO write OK: {key} = {result.get('value')}")
        else:
            self._append_alarm("ALARM", "SDO", f"SDO write failed ({key}): {result.get('error', '')}")

    # --- Live PLC Tag Watch & Symbol Browser ---

    def _sync_tag_watch_permissions(self) -> None:
        if self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            self._tag_watch_dialog.set_write_permission(
                self._active_role == ROLE_ENGINEER,
                is_online,
            )

    @Slot()
    def _on_tag_watch_clicked(self) -> None:
        if self._tag_watch_dialog is None or not shiboken6.isValid(self._tag_watch_dialog):
            self._tag_watch_dialog = TagWatchDialog(
                initial_watch_tags=self._watch_tags,
                on_refresh_symbols=self._request_tag_watch_symbols,
                on_watch_tags_changed=self._on_watch_tags_changed,
                on_write_tag=self._on_tag_watch_write,
                parent=self.window,
            )
        self._sync_tag_watch_permissions()
        self._tag_watch_dialog.show()
        self._tag_watch_dialog.raise_()
        self._tag_watch_dialog.activateWindow()
        self._request_tag_watch_symbols()

    def _request_tag_watch_symbols(self) -> None:
        if self.worker is not None:
            self.worker.request_symbol_list()

    @Slot(list)
    def _on_symbols_discovered(self, symbols: list[dict[str, Any]]) -> None:
        if self._tag_watch_dialog is not None and shiboken6.isValid(self._tag_watch_dialog):
            self._tag_watch_dialog.set_symbols(symbols)

    # --- EtherCAT Servo Drive Network Scanner ---

    def _sync_drive_scanner_permissions(self) -> None:
        if self._drive_scanner_dialog is not None and shiboken6.isValid(self._drive_scanner_dialog):
            is_online = self.worker is not None and self._conn_state in ("connected", "sim")
            self._drive_scanner_dialog.set_permissions(
                self._active_role == ROLE_ENGINEER,
                is_online,
            )

    @Slot()
    def _on_scan_drives_clicked(self) -> None:
        nodes = [int(ax.get("ecat_node", 1) or 1) for ax in self._get_axes_list()]
        if self._drive_scanner_dialog is None or not shiboken6.isValid(self._drive_scanner_dialog):
            self._drive_scanner_dialog = DriveScannerDialog(
                initial_range="1-8",
                configured_nodes=nodes,
                on_start_scan=self._request_drive_scan,
                on_cancel_scan=self._cancel_drive_scan,
                on_bind_axis=self._on_bind_scanned_drive,
                parent=self.window,
            )
        else:
            self._drive_scanner_dialog.set_configured_nodes(nodes)
        self._sync_drive_scanner_permissions()
        self._drive_scanner_dialog.show()
        self._drive_scanner_dialog.raise_()
        self._drive_scanner_dialog.activateWindow()

    def _request_drive_scan(self, nodes: list[int]) -> None:
        if self.worker is None:
            QMessageBox.information(
                self.window,
                "Not Connected",
                "Connect in Simulation Mode or to a live NJ301 PLC before scanning EtherCAT drives.",
            )
            return
        self.worker.enqueue_drive_scan(nodes)

    def _cancel_drive_scan(self) -> None:
        if self.worker is not None:
            self.worker.cancel_drive_scan()

    @Slot(int, int, int)
    def _on_drive_scan_progress(self, done: int, total: int, current_node: int) -> None:
        if self._drive_scanner_dialog is not None and shiboken6.isValid(self._drive_scanner_dialog):
            self._drive_scanner_dialog.on_scan_progress(done, total, current_node)

    @Slot(list)
    def _on_drive_scan_finished(self, results: list[Any]) -> None:
        if self._drive_scanner_dialog is not None and shiboken6.isValid(self._drive_scanner_dialog):
            self._drive_scanner_dialog.on_scan_finished(results)

    def _on_bind_scanned_drive(self, result: DriveScanResult) -> None:
        if not get_permissions(self._active_role).can_edit_tag_profile:
            self._append_alarm("WARN", "ROLE", "Blocked drive bind: Engineer role required.")
            self.statusbar.showMessage("Permission denied: Engineer role required to bind drives.")
            return
        ax = self._get_active_axis_dict()
        ax["ecat_node"] = int(result.node_adr)
        ax["drive_model"] = str(result.device_name or "R88D-KN02H-ECT")
        self._load_active_axis_into_ui()
        if self._drive_params_dialog is not None and shiboken6.isValid(self._drive_params_dialog):
            self._drive_params_dialog.set_default_node_adr(int(result.node_adr))
        if self.worker is not None:
            self.worker.update_axes(self._get_axes_list(), self._active_axis_id)
        self._save_ui_to_config()
        self._append_alarm(
            "INFO",
            "ECAT",
            f"Bound {ax['axis_id']} to Node {result.node_adr} ({ax['drive_model']}).",
        )
        self.statusbar.showMessage(f"Bound {ax['axis_id']} to Node {result.node_adr} ({ax['drive_model']}).")

    # --- Accurax G5 Statusword, CN1/CN8 I/O & 10F3 Diagnosis History ---

    def _sync_drive_diag_permissions(self) -> None:
        is_online = self.worker is not None and self._conn_state in ("connected", "sim")
        if hasattr(self, "btn_refresh_drive_io"):
            self.btn_refresh_drive_io.setEnabled(is_online)
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            can_write = get_permissions(self._active_role).can_write_drive_sdo
            self._drive_diag_dialog.set_permissions(can_write, is_online)

    @Slot()
    def _on_refresh_drive_io_clicked(self) -> None:
        if self.worker is None:
            return
        node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        self.worker.refresh_drive_io_status(node)

    @Slot()
    def _on_drive_history_clicked(self) -> None:
        node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        if self._drive_diag_dialog is None or not shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog = DriveDiagDialog(
                node_adr=node,
                on_refresh=self._request_drive_diag_refresh,
                on_error_reset=self._on_drive_error_reset_requested,
                on_clear_history=self._on_clear_drive_history_requested,
                on_merge_alarms=self._on_merge_diag_history_to_alarms,
                on_arm_tp=self._on_arm_touch_probe_requested,
                on_sim_latch=self._on_sim_latch_requested,
                on_read_tp=self._on_read_touch_probe_requested,
                parent=self.window,
            )
        else:
            self._drive_diag_dialog.set_node_adr(node)
        self._sync_drive_diag_permissions()
        self._drive_diag_dialog.show()
        self._drive_diag_dialog.raise_()
        self._drive_diag_dialog.activateWindow()
        if self.worker is not None and self._conn_state in ("connected", "sim"):
            self._request_drive_diag_refresh(node)

    def _request_drive_diag_refresh(self, node_adr: int) -> None:
        if self.worker is None:
            return
        self.worker.refresh_drive_io_status(node_adr)
        self.worker.enqueue_diag_history_read(node_adr)

    def _reset_drive_diag_indicators(self) -> None:
        self._last_drive_sto_active = False
        if hasattr(self, "lbl_g5_state_pill"):
            self.lbl_g5_state_pill.setText("CiA 402: --")
        self._update_sto_pill(sto_active=False, sto_known=False, sto_age_s=None)
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.reset_indicators()

    @Slot(dict)
    def _on_drive_io_updated(self, payload: dict[str, Any]) -> None:
        payload_node = payload.get("node_adr")
        active_node = int(self._get_active_axis_dict().get("ecat_node", 1) or 1)
        if payload_node is not None and int(payload_node) != active_node:
            return
        sw_raw = payload.get("statusword")
        din_raw = payload.get("digital_inputs")
        if sw_raw is None:
            self.lbl_g5_state_pill.setText("CiA 402: --")
        else:
            sw = decode_cia402_statusword(int(sw_raw))
            self.lbl_g5_state_pill.setText(f"CiA 402: {sw.state_name}")
        if din_raw is not None:
            din = decode_g5_digital_inputs(int(din_raw))
            self._last_drive_sto_active = din.sto_active
            self._update_sto_pill(sto_active=din.sto_active, sto_known=True, sto_age_s=0.0)
        elif getattr(self, "_last_drive_sto_active", False):
            self._update_sto_pill(sto_active=True, sto_known=True, sto_age_s=None)
        else:
            self._update_sto_pill(sto_active=False, sto_known=False, sto_age_s=None)
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.update_drive_io(payload)

    @Slot(dict)
    def _on_diag_history_loaded(self, payload: dict[str, Any]) -> None:
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.update_diag_history(payload)

    def _on_drive_error_reset_requested(self, node_adr: int) -> None:
        self._request_live_sdo_writes(
            node_adr,
            [{"key": "Error Reset (4107)", "index": 0x4107, "subindex": 0, "value": G5_MAGIC_ERROR_RESET, "verify": False}],
        )
        if self.worker is not None:
            self._request_drive_diag_refresh(node_adr)

    def _on_clear_drive_history_requested(self, node_adr: int) -> None:
        self._request_live_sdo_writes(
            node_adr,
            [{"key": "Clear History (2100)", "index": 0x2100, "subindex": 0, "value": G5_MAGIC_CLEAR_HISTORY, "verify": False}],
        )
        if self.worker is not None:
            self.worker.enqueue_diag_history_read(node_adr)

    def _on_merge_diag_history_to_alarms(self, entries: list[DiagHistoryEntry]) -> None:
        for entry in entries:
            if entry.severity == "EMPTY":
                continue
            lvl = "WARN" if entry.severity == "WARN" else "FAULT"
            self._append_alarm(lvl, "G5_10F3", f"[{entry.code_hex}] {entry.title}")

    def _on_arm_touch_probe_requested(self, node_adr: int) -> None:
        self._request_live_sdo_writes(
            node_adr,
            [{"key": "Touch Probe (60B8)", "index": 0x60B8, "subindex": 0, "value": 0x0011, "verify": True}],
        )

    def _on_sim_latch_requested(self) -> None:
        if self.worker is not None and self.worker.sim_mode:
            self.worker.trigger_sim_touch_probe(probe=1, edge="pos")

    def _on_read_touch_probe_requested(self, node_adr: int) -> None:
        if self.worker is not None:
            self.worker.read_touch_probe_status(node_adr)

    @Slot(dict)
    def _on_touch_probe_updated(self, payload: dict[str, Any]) -> None:
        if self._drive_diag_dialog is not None and shiboken6.isValid(self._drive_diag_dialog):
            self._drive_diag_dialog.update_touch_probe(payload)

    def _on_watch_tags_changed(self, tags: list[str]) -> None:
        self._watch_tags = list(dict.fromkeys(str(t_val).strip() for t_val in tags if str(t_val).strip()))
        self._config["watch_tags"] = list(self._watch_tags)
        if self.worker is not None:
            self.worker.set_extra_read_tags(self._collect_extra_read_tags())
        if self._save_on_exit:
            self._save_ui_to_config()

    def _on_tag_watch_write(self, tag_name: str, value: Any) -> None:
        if self._active_role != ROLE_ENGINEER or self.worker is None:
            return
        self.worker.enqueue_write(tag_name, value)
        self._append_alarm("WARN", "TAGWATCH", f"Engineer wrote {tag_name} = {value!r}")
