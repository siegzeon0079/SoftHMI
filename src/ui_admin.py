"""User roles, classroom operator lock, and setup bundle export/import."""

from __future__ import annotations

import json
from pathlib import Path

import shiboken6
from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QWidget,
)

from app_paths import writable_app_dir
from config_manager import DEFAULT_UI_CUSTOMIZATION
from i18n import t
from user_roles import (
    DEFAULT_ENGINEER_PIN,
    DEFAULT_INSTRUCTOR_PIN,
    ROLE_ENGINEER,
    ROLE_LABELS,
    ROLE_OPERATOR,
    ROLE_RANK,
    VALID_ROLES,
    get_permissions,
    get_role_label,
    get_role_short_label,
    verify_role_switch,
)


class RoleSwitchDialog(QDialog):
    """Dialog to switch between Operator, Instructor, and Engineer roles."""

    def __init__(self, current_role: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.role.title"))
        self.setMinimumWidth(340)
        self._current_role = current_role if current_role in VALID_ROLES else ROLE_OPERATOR

        lay = QFormLayout(self)
        self.lbl_current = QLabel(get_role_label(self._current_role))
        self.lbl_current.setStyleSheet("font-weight: 700;")
        lay.addRow(t("dlg.role.current"), self.lbl_current)

        self.cbo_role = QComboBox()
        for r in VALID_ROLES:
            self.cbo_role.addItem(get_role_label(r), r)
        idx = self.cbo_role.findData(self._current_role)
        if idx >= 0:
            self.cbo_role.setCurrentIndex(idx)
        lay.addRow(t("dlg.role.target"), self.cbo_role)

        self.txt_pin = QLineEdit()
        self.txt_pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_pin.setPlaceholderText(t("dlg.role.pin_placeholder"))
        lay.addRow(t("dlg.role.pin"), self.txt_pin)

        self.lbl_hint = QLabel(t("dlg.role.hint"))
        self.lbl_hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay.addRow(self.lbl_hint)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addRow(buttons)

        self.cbo_role.currentIndexChanged.connect(self._sync_pin_needed)
        self._sync_pin_needed()

    def _sync_pin_needed(self) -> None:
        target = str(self.cbo_role.currentData() or ROLE_OPERATOR)
        needs_pin = ROLE_RANK.get(target, 0) > ROLE_RANK.get(self._current_role, 0) and target != ROLE_OPERATOR
        self.txt_pin.setEnabled(needs_pin)
        if not needs_pin:
            self.txt_pin.clear()

    def selected_role(self) -> str:
        return str(self.cbo_role.currentData() or ROLE_OPERATOR)

    def entered_pin(self) -> str:
        return self.txt_pin.text()


class AdminMixin:
    """Mixin for SoftHMIController (uses controller attributes)."""

    # --- User Roles, Classroom Operator Lock & Setup Bundle Export/Import ---

    @Slot()
    def _on_operator_lock_clicked(self) -> None:
        dlg = RoleSwitchDialog(self._active_role, parent=self.window)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            self.btn_operator_lock.setChecked(self._active_role == ROLE_OPERATOR)
            return

        target_role = dlg.selected_role()
        ok, err = self.switch_user_role(target_role, dlg.entered_pin(), persist=True)
        if not ok:
            self.btn_operator_lock.setChecked(self._active_role == ROLE_OPERATOR)
            QMessageBox.warning(self.window, "Role Switch Denied", err)

    def switch_user_role(self, target_role: str, pin: str = "", persist: bool = True) -> tuple[bool, str]:
        """Validate PIN if elevating and apply ``target_role``."""
        ur_cfg = self._config.get("user_roles", {})
        op_cfg = self._config.get("operator_lock", {})
        inst_pin = str(ur_cfg.get("instructor_pin", op_cfg.get("pin", DEFAULT_INSTRUCTOR_PIN)))
        eng_pin = str(ur_cfg.get("engineer_pin", DEFAULT_ENGINEER_PIN))

        ok, err = verify_role_switch(self._active_role, target_role, pin, inst_pin, eng_pin)
        if not ok:
            self._append_alarm("WARN", "AUTH", f"Failed role switch to {target_role}: {err}")
            return False, err

        prev = self._active_role
        self.set_user_role(target_role, persist=persist)
        if prev != target_role:
            self._append_alarm("INFO", "AUTH", f"Active user role changed: {ROLE_LABELS[prev]} -> {ROLE_LABELS[target_role]}.")
        return True, ""

    def set_user_role(self, role: str, persist: bool = True) -> None:
        """Apply ``operator`` / ``instructor`` / ``engineer`` permissions to UI controls."""
        clean_role = str(role).lower() if str(role).lower() in VALID_ROLES else ROLE_OPERATOR
        self._active_role = clean_role
        self._operator_locked = clean_role == ROLE_OPERATOR

        perms = get_permissions(clean_role)
        ur_cfg = self._config.setdefault(
            "user_roles",
            {
                "active_role": clean_role,
                "instructor_pin": DEFAULT_INSTRUCTOR_PIN,
                "engineer_pin": DEFAULT_ENGINEER_PIN,
            },
        )
        ur_cfg["active_role"] = clean_role
        op_lock = self._config.setdefault("operator_lock", {"enabled": False, "pin": DEFAULT_INSTRUCTOR_PIN})
        op_lock["enabled"] = self._operator_locked

        if hasattr(self, "btn_operator_lock"):
            self.btn_operator_lock.setChecked(self._operator_locked)
            self.btn_operator_lock.setText(get_role_short_label(clean_role))
            self.btn_operator_lock.setToolTip(f"Active Role: {get_role_label(clean_role)} (click to switch role)")

        is_idle = self.worker is None
        for w in (
            self.cbo_display_unit,
            self.spin_pulses_per_rev,
        ):
            w.setEnabled(perms.can_edit_scaling)
        self.spin_pulses_per_unit.setEnabled(perms.can_edit_scaling and (self._scaler.unit != "pls"))

        self.btn_save_preset.setEnabled(perms.can_edit_presets)
        for w in (
            self.cbo_seq_type,
            self.spin_seq_dist,
            self.spin_seq_vel,
            self.spin_seq_dwell,
            self.btn_seq_add,
            self.btn_seq_remove,
            self.btn_seq_up,
            self.btn_seq_down,
            self.btn_seq_save,
            self.btn_seq_load,
        ):
            w.setEnabled(perms.can_edit_recipes)
        for opt_name in ("line_seq_tag", "cbo_seq_op", "line_seq_val", "spin_seq_jump", "btn_seq_demo"):
            if hasattr(self, opt_name):
                getattr(self, opt_name).setEnabled(perms.can_edit_recipes)
        is_online = self.worker is not None and self._conn_state in ("connected", "sim")
        if hasattr(self, "btn_seq_teach"):
            self.btn_seq_teach.setEnabled(is_online and perms.can_edit_recipes)

        if hasattr(self, "chk_require_ack"):
            self.chk_require_ack.setEnabled(perms.can_edit_ack_policy)
        if hasattr(self, "btn_load_smc2"):
            self.btn_load_smc2.setEnabled(perms.can_load_smc2)
        if hasattr(self, "btn_manage_axes"):
            self.btn_manage_axes.setEnabled(perms.can_edit_tag_profile)
        if hasattr(self, "_sync_tag_watch_permissions"):
            self._sync_tag_watch_permissions()
        if hasattr(self, "_sync_drive_scanner_permissions"):
            self._sync_drive_scanner_permissions()
        if hasattr(self, "_sync_drive_params_permissions"):
            self._sync_drive_params_permissions()
        if hasattr(self, "_sync_drive_diag_permissions"):
            self._sync_drive_diag_permissions()
        if hasattr(self, "_sync_tuning_permissions"):
            self._sync_tuning_permissions()
        if hasattr(self, "_sync_maintenance_permissions"):
            self._sync_maintenance_permissions()
        if hasattr(self, "_sync_commissioning_permissions"):
            self._sync_commissioning_permissions()
        self.btn_open_designer.setEnabled(perms.can_use_designer)
        self.btn_reload_ui.setEnabled(perms.can_use_designer)

        self.cbo_tag_profile.setEnabled(perms.can_edit_tag_profile and is_idle)
        self.chk_sim_mode.setEnabled(perms.can_edit_connection and is_idle)
        if hasattr(self, "cbo_conn_mode"):
            self.cbo_conn_mode.setEnabled(perms.can_edit_connection and is_idle)
        self.line_plc_ip.setEnabled(
            perms.can_edit_connection and is_idle and (not self.chk_sim_mode.isChecked())
        )
        if perms.can_edit_recipes:
            self._on_seq_type_changed(self.cbo_seq_type.currentText())
        if persist:
            self._save_ui_to_config()

    def set_operator_locked(self, locked: bool, persist: bool = True) -> None:
        """Backward-compatible wrapper: True -> Operator role, False -> Engineer role."""
        self.set_user_role(ROLE_OPERATOR if locked else ROLE_ENGINEER, persist=persist)

    @Slot()
    def _on_export_setup_clicked(self) -> None:
        parent = (
            self._designer_dialog
            if (self._designer_dialog is not None and shiboken6.isValid(self._designer_dialog))
            else self.window
        )
        path_str, _ = QFileDialog.getSaveFileName(
            parent,
            "Export Classroom Setup Bundle",
            str(writable_app_dir() / "softhmi_setup_bundle.json"),
            "JSON Files (*.json)",
        )
        if path_str:
            self.export_setup_bundle(Path(path_str))

    @Slot()
    def _on_import_setup_clicked(self) -> None:
        parent = (
            self._designer_dialog
            if (self._designer_dialog is not None and shiboken6.isValid(self._designer_dialog))
            else self.window
        )
        path_str, _ = QFileDialog.getOpenFileName(
            parent,
            "Import Classroom Setup Bundle",
            str(writable_app_dir()),
            "JSON Files (*.json)",
        )
        if path_str:
            try:
                bundle_path = Path(path_str)
                overwrite_pins = False
                raw_bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
                if isinstance(raw_bundle, dict):
                    op_raw = raw_bundle.get("operator_lock") if isinstance(raw_bundle.get("operator_lock"), dict) else {}
                    ur_raw = raw_bundle.get("user_roles") if isinstance(raw_bundle.get("user_roles"), dict) else {}
                    has_pins = bool(
                        "pin" in op_raw or "instructor_pin" in ur_raw or "engineer_pin" in ur_raw
                    )
                    if has_pins:
                        reply = QMessageBox.question(
                            parent,
                            "Overwrite Local Role PINs?",
                            "This setup bundle includes role PINs.\n\n"
                            "Overwrite this station's local Instructor and Engineer PINs?",
                            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                            QMessageBox.StandardButton.No,
                        )
                        overwrite_pins = reply == QMessageBox.StandardButton.Yes
                self.import_setup_bundle(bundle_path, overwrite_pins=overwrite_pins)
            except Exception as exc:
                QMessageBox.warning(parent, "Import Failed", str(exc))

    def export_setup_bundle(self, target_path: Path) -> None:
        """Export current HMI config, theme, presets, scaling, and custom widgets."""
        self._save_ui_to_config()
        self._config_mgr.export_bundle(target_path, self._config)
        self._append_alarm("INFO", "CONFIG", f"Exported setup bundle to {target_path.name}.")

    def import_setup_bundle(
        self,
        source_path: Path,
        *,
        overwrite_pins: bool = False,
    ) -> None:
        """Import a classroom setup bundle and apply it live, preserving local PINs unless confirmed."""
        cur_ur = self._config.get("user_roles", {})
        cur_op = self._config.get("operator_lock", {})
        fallback_pins = {
            "instructor_pin": str(cur_ur.get("instructor_pin", cur_op.get("pin", ""))),
            "engineer_pin": str(cur_ur.get("engineer_pin", "")),
        }
        imported = self._config_mgr.import_bundle(source_path, fallback_pins=fallback_pins)
        if not overwrite_pins:
            if fallback_pins["instructor_pin"]:
                imported["operator_lock"]["pin"] = fallback_pins["instructor_pin"]
                imported["user_roles"]["instructor_pin"] = fallback_pins["instructor_pin"]
            if fallback_pins["engineer_pin"]:
                imported["user_roles"]["engineer_pin"] = fallback_pins["engineer_pin"]
        self._config = imported
        self._active_axis_id = str(self._config.get("active_axis_id", "MC_Axis000"))
        self._watch_tags = list(self._config.get("watch_tags", []))
        self._populate_axis_selector()
        self._load_active_axis_into_ui()
        self._load_config_into_ui()
        self.apply_ui_customization(
            self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION),
            persist=True,
        )
        if hasattr(self, "apply_language"):
            self.apply_language(str(self._config.get("language", "en")), persist=False)
        ur_cfg = self._config.get("user_roles", {})
        role = str(ur_cfg.get("active_role", "")).lower()
        if role not in VALID_ROLES:
            role = ROLE_OPERATOR if bool(self._config.get("operator_lock", {}).get("enabled", False)) else ROLE_ENGINEER
        self.set_user_role(role, persist=True)
        self._append_alarm("INFO", "CONFIG", f"Imported setup bundle from {source_path.name}.")
