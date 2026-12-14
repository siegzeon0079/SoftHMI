"""Classroom operator lock and setup bundle export/import."""

from pathlib import Path

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMessageBox,
)

from config_manager import DEFAULT_UI_CUSTOMIZATION
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, UnitScaler
from app_paths import writable_app_dir


class AdminMixin:
    """Mixin for SoftHMIController (uses controller attributes)."""

    # --- Classroom Operator Lock & Setup Bundle Export/Import ---

    @Slot()
    def _on_operator_lock_clicked(self) -> None:
        if not self._operator_locked:
            self.set_operator_locked(True, persist=True)
            return

        expected_pin = str(self._config.get("operator_lock", {}).get("pin", "1234"))
        pin_entered, ok = QInputDialog.getText(
            self.window,
            "Instructor Unlock",
            "Enter Instructor PIN to unlock configuration:",
            QLineEdit.EchoMode.Password,
        )
        if ok and pin_entered == expected_pin:
            self.set_operator_locked(False, persist=True)
        else:
            self.btn_operator_lock.setChecked(True)
            if ok:
                QMessageBox.warning(self.window, "Invalid PIN", "Incorrect Instructor PIN.")

    def set_operator_locked(self, locked: bool, persist: bool = True) -> None:
        """Lock or unlock configuration/designer/recipe-editing controls for lab sessions."""
        self._operator_locked = bool(locked)
        op_lock = self._config.setdefault("operator_lock", {"enabled": False, "pin": "1234"})
        op_lock["enabled"] = self._operator_locked

        if hasattr(self, "btn_operator_lock"):
            self.btn_operator_lock.setChecked(self._operator_locked)
            self.btn_operator_lock.setText("Locked" if self._operator_locked else "Lock")

        is_idle = self.worker is None
        for w in (
            self.cbo_display_unit,
            self.spin_pulses_per_rev,
            self.btn_open_designer,
            self.btn_reload_ui,
            self.btn_save_preset,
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
            w.setEnabled(not self._operator_locked)

        self.spin_pulses_per_unit.setEnabled((not self._operator_locked) and (self._scaler.unit != "pls"))
        if hasattr(self, "btn_load_smc2"):
            self.btn_load_smc2.setEnabled(not self._operator_locked)
        if hasattr(self, "chk_require_ack"):
            self.chk_require_ack.setEnabled(not self._operator_locked)
        self.cbo_tag_profile.setEnabled((not self._operator_locked) and is_idle)
        self.chk_sim_mode.setEnabled((not self._operator_locked) and is_idle)
        self.line_plc_ip.setEnabled((not self._operator_locked) and is_idle and (not self.chk_sim_mode.isChecked()))
        if not self._operator_locked:
            self._on_seq_type_changed(self.cbo_seq_type.currentText())
        if persist:
            self._save_ui_to_config()

    @Slot()
    def _on_export_setup_clicked(self) -> None:
        path_str, _ = QFileDialog.getSaveFileName(
            self._designer_dialog or self.window,
            "Export Classroom Setup Bundle",
            str(writable_app_dir() / "softhmi_setup_bundle.json"),
            "JSON Files (*.json)",
        )
        if path_str:
            self.export_setup_bundle(Path(path_str))

    @Slot()
    def _on_import_setup_clicked(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self._designer_dialog or self.window,
            "Import Classroom Setup Bundle",
            str(writable_app_dir()),
            "JSON Files (*.json)",
        )
        if path_str:
            try:
                self.import_setup_bundle(Path(path_str))
            except Exception as exc:
                QMessageBox.warning(self._designer_dialog or self.window, "Import Failed", str(exc))

    def export_setup_bundle(self, target_path: Path) -> None:
        """Export current HMI config, theme, presets, scaling, and custom widgets."""
        self._save_ui_to_config()
        self._config_mgr.export_bundle(target_path, self._config)
        self._append_alarm("INFO", "CONFIG", f"Exported setup bundle to {target_path.name}.")

    def import_setup_bundle(self, source_path: Path) -> None:
        """Import a classroom setup bundle and apply it live."""
        imported = self._config_mgr.import_bundle(source_path)
        self._config = imported
        init_unit = str(self._config.get("display_unit", "pls"))
        scales_map = self._config.get("scales_by_unit", DEFAULT_SCALES_BY_UNIT)
        self._scaler = UnitScaler(
            init_unit,
            float(scales_map.get(init_unit, 1.0)),
            float(self._config.get("pulses_per_rev", DEFAULT_PULSES_PER_REV)),
        )
        self._load_config_into_ui()
        self.apply_ui_customization(
            self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION),
            persist=True,
        )
        self.set_operator_locked(bool(self._config.get("operator_lock", {}).get("enabled", False)), persist=True)
        self._append_alarm("INFO", "CONFIG", f"Imported setup bundle from {source_path.name}.")
