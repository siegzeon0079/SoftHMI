"""UI customization, HMI Designer integration, live language switching, and UI reload mixin."""

from __future__ import annotations

import copy
import logging
import re
import sys
from pathlib import Path
from typing import Any

import shiboken6
from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QWidget,
)

from app_paths import resource_path, writable_app_dir
from config_manager import DEFAULT_CARD_ORDER, DEFAULT_UI_CUSTOMIZATION
from designer_launcher import ensure_editable_ui_files, launch_designer
from hmi_designer import CUSTOMIZABLE_LABELS, HmiDesignerDialog
from i18n import get_language, normalize_language, set_language, t
from plc_transport import DEFAULT_BACKEND, VALID_BACKENDS
from sequence_runner import BUILTIN_SNAPSHOT_ALIASES
from user_roles import (
    DEFAULT_ENGINEER_PIN,
    DEFAULT_INSTRUCTOR_PIN,
    get_role_label,
    get_role_short_label,
    hash_pin,
)


def _escape_groupbox_title(text: str) -> str:
    """Escape single '&' as '&&' so QGroupBox displays '&' instead of an underline mnemonic."""
    return re.sub(r"(?<!&)&(?!&)", "&&", str(text))


class CustomizationMixin:
    """Mixin providing HMI Designer, custom PLC widgets, i18n, and UI reload for ``SoftHMIController``."""

    @Slot()
    def _on_open_designer_clicked(self) -> None:
        if (
            self._designer_dialog is not None
            and shiboken6.isValid(self._designer_dialog)
            and self._designer_dialog.isVisible()
        ):
            self._designer_dialog.raise_()
            self._designer_dialog.activateWindow()
            return

        current_ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        ur_cfg = self._config.get("user_roles", {})
        pin = str(ur_cfg.get("instructor_pin", self._config.get("operator_lock", {}).get("pin", DEFAULT_INSTRUCTOR_PIN)))
        eng_pin = str(ur_cfg.get("engineer_pin", DEFAULT_ENGINEER_PIN))
        dlg = HmiDesignerDialog(
            current_ui_cfg,
            self._default_labels,
            lock_pin=pin,
            engineer_pin=eng_pin,
            language=str(self._config.get("language", "en")),
            connection_backend=str(self._config.get("connection_backend", DEFAULT_BACKEND)),
            is_connected=bool(self.worker is not None and self.worker.isRunning()),
            parent=self.window,
        )
        self._designer_dialog = dlg
        dlg.customization_applied.connect(self._on_designer_customization_applied)
        dlg.reset_requested.connect(self.reset_ui_customization)
        dlg.open_qt_designer_requested.connect(self._launch_external_qt_designer)
        dlg.export_setup_requested.connect(self._on_export_setup_clicked)
        dlg.import_setup_requested.connect(self._on_import_setup_clicked)
        dlg.show()

    @Slot(dict)
    def _on_designer_customization_applied(self, cfg: dict[str, Any]) -> None:
        dlg = self._designer_dialog
        if dlg is None or not shiboken6.isValid(dlg):
            return
        self._apply_designer_changes(
            cfg,
            dlg.get_lock_pin(),
            dlg.get_engineer_pin(),
            dlg.get_connection_backend(),
        )

    def _apply_designer_changes(
        self,
        cfg: dict[str, Any],
        lock_pin: str,
        engineer_pin: str = DEFAULT_ENGINEER_PIN,
        connection_backend: str | None = None,
    ) -> None:
        clean_inst = hash_pin(str(lock_pin or DEFAULT_INSTRUCTOR_PIN))
        clean_eng = hash_pin(str(engineer_pin or DEFAULT_ENGINEER_PIN))
        op_lock = self._config.setdefault("operator_lock", {"enabled": False, "pin": clean_inst})
        op_lock["pin"] = clean_inst
        ur_cfg = self._config.setdefault(
            "user_roles",
            {"active_role": self._active_role, "instructor_pin": clean_inst, "engineer_pin": clean_eng},
        )
        ur_cfg["instructor_pin"] = clean_inst
        ur_cfg["engineer_pin"] = clean_eng
        if connection_backend is not None:
            clean_backend = str(connection_backend).strip().lower()
            if clean_backend in VALID_BACKENDS:
                self._config["connection_backend"] = clean_backend
                if hasattr(self, "_sync_conn_mode_combo"):
                    self._sync_conn_mode_combo()
        self.apply_ui_customization(cfg, persist=True)

    @Slot()
    def _launch_external_qt_designer(self) -> None:
        try:
            ui_target = ensure_editable_ui_files(
                writable_app_dir(),
                resource_path("main_window.ui"),
                resource_path("styles.qss"),
            )
            watched = set(self._ui_watcher.files())
            if str(ui_target) not in watched:
                self._ui_watcher.addPath(str(ui_target))
            launch_designer(ui_target)
            self._append_alarm("INFO", "DESIGNER", f"Opened {ui_target.name} in Qt Designer (Advanced).")
            self.statusbar.showMessage(f"Qt Designer launched ({ui_target}). Save and click 'Reload UI'.")
        except Exception as exc:
            QMessageBox.warning(self.window, "Qt Designer Launch Error", str(exc))

    @Slot(str)
    def _on_external_ui_changed(self, path_str: str) -> None:
        if shiboken6.isValid(self.btn_reload_ui):
            self.btn_reload_ui.setText(f"{t('btn.reload_ui')} *")
        self.statusbar.showMessage(f"Detected changes in {Path(path_str).name}. Click 'Reload UI *' to apply.")
        if path_str not in self._ui_watcher.files() and Path(path_str).exists():
            self._ui_watcher.addPath(path_str)

    def _capture_default_labels(self) -> None:
        defaults: dict[str, str] = {}
        for obj_name, _ in CUSTOMIZABLE_LABELS:
            w = self.window.findChild(QWidget, obj_name)
            if isinstance(w, QGroupBox):
                defaults[obj_name] = w.title()
            elif isinstance(w, QPushButton):
                defaults[obj_name] = w.text()
        self._default_labels = defaults

    def _collect_extra_read_tags(self) -> list[str]:
        ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        tags: list[str] = []
        for cw in ui_cfg.get("custom_widgets", []):
            tag = str(cw.get("plc_tag", "")).strip()
            if tag:
                tags.append(tag)
        for step in getattr(self, "_seq_steps", ()):
            io_tag = str(getattr(step, "io_tag", "")).strip()
            if io_tag and io_tag.lower() not in BUILTIN_SNAPSHOT_ALIASES:
                tags.append(io_tag)
        for w_tag in getattr(self, "_watch_tags", ()):
            w_clean = str(w_tag).strip()
            if w_clean:
                tags.append(w_clean)
        return list(dict.fromkeys(tags))

    def apply_language(self, lang: str, persist: bool = True) -> None:
        """Apply UI language (``'en'`` or ``'es'``) live across tabs, controls, and custom widgets."""
        clean_lang = set_language(lang)
        self._config["language"] = clean_lang

        tab_widget = self.window.findChild(QTabWidget, "tab_main")
        if tab_widget is not None:
            for idx, key in enumerate(("tab.motion", "tab.telemetry", "tab.diagnostics", "tab.sequence")):
                if idx < tab_widget.count():
                    tab_widget.setTabText(idx, t(key, lang=clean_lang))

        ui_cfg = self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION)
        overrides = ui_cfg.get("label_overrides", {}) if isinstance(ui_cfg, dict) else {}

        widget_keys: list[tuple[QWidget, str, str]] = [
            (self.grp_axis_power, "grp.axis_power", "grp_axis_power"),
            (self.grp_jog_control, "grp.jog_control", "grp_jog_control"),
            (self.grp_move_relative, "grp.move_relative", "grp_move_relative"),
            (self.grp_motion_status, "grp.motion_status", "grp_motion_status"),
            (self.btn_reset, "btn.reset", "btn_reset"),
            (self.btn_home, "btn.home", "btn_home"),
            (self.btn_stop, "btn.stop", "btn_stop"),
            (self.btn_jog_rev, "btn.jog_rev", "btn_jog_rev"),
            (self.btn_jog_fwd, "btn.jog_fwd", "btn_jog_fwd"),
            (self.btn_move_rel, "btn.move_rel", "btn_move_rel"),
            (self.btn_profile_preview, "btn.profile_preview", ""),
            (self.chk_sim_mode, "chk.sim_mode", ""),
            (self.btn_open_designer, "btn.open_designer", ""),
            (self.btn_reload_ui, "btn.reload_ui", ""),
            (self.btn_manage_axes, "btn.manage_axes", ""),
            (self.btn_axis_overview, "btn.axis_overview", ""),
            (self.btn_stop_all_axes, "btn.stop_all_axes", ""),
            (self.btn_save_preset, "btn.save_preset", ""),
            (self.chk_3d_telemetry, "chk.3d_telemetry", ""),
            (self.chk_show_follow_err, "chk.follow_err", ""),
            (self.chk_show_all_axes_trend, "chk.all_axes_trend", ""),
            (self.btn_fins_diag, "btn.fins_diag", ""),
            (self.btn_export_chart, "btn.export_chart", ""),
            (self.btn_load_csv, "btn.load_csv", ""),
            (self.btn_export_report, "btn.export_report", ""),
            (self.btn_reset_peaks, "btn.reset_peaks", ""),
            (self.btn_verify_tags, "btn.verify_tags", ""),
            (self.btn_clear_log, "btn.clear_log", ""),
            (self.btn_load_smc2, "btn.load_smc2", ""),
            (self.btn_drive_params, "btn.drive_params", ""),
            (self.btn_tag_watch, "btn.tag_watch", ""),
            (self.btn_scan_drives, "btn.scan_drives", ""),
            (self.btn_refresh_drive_io, "btn.refresh_drive_io", ""),
            (self.btn_drive_history, "btn.drive_history", ""),
            (self.btn_commissioning_wizard, "btn.commissioning_wizard", ""),
            (self.btn_lab_exercises, "btn.lab_exercises", ""),
            (self.chk_require_ack, "chk.require_ack", ""),
            (self.btn_ack_selected, "btn.ack_selected", ""),
            (self.btn_ack_all, "btn.ack_all", ""),
            (self.btn_export_alarms, "btn.export_alarms", ""),
            (self.btn_seq_add, "btn.seq_add", ""),
            (self.btn_seq_teach, "btn.seq_teach", ""),
            (self.btn_seq_remove, "btn.seq_remove", ""),
            (self.btn_seq_run, "btn.seq_run", ""),
            (self.btn_seq_stop, "btn.seq_stop", ""),
            (self.btn_seq_save, "btn.seq_save", ""),
            (self.btn_seq_load, "btn.seq_load", ""),
            (self.btn_seq_demo, "btn.seq_demo", ""),
            (self.chk_seq_loop, "chk.seq_loop", ""),
        ]
        for w, key, ov_key in widget_keys:
            if ov_key:
                self._default_labels[ov_key] = t(key, lang=clean_lang)
            if ov_key and str(overrides.get(ov_key, "")).strip():
                continue
            txt = t(key, lang=clean_lang)
            if isinstance(w, QGroupBox):
                w.setTitle(_escape_groupbox_title(txt))
            elif isinstance(w, (QPushButton, QCheckBox)):
                w.setText(txt)

        if hasattr(self, "cbo_fault_kind"):
            for index, kind in enumerate(
                (
                    "overcurrent",
                    "following_error",
                    "positive_limit",
                    "negative_limit",
                    "estop",
                )
            ):
                key = "fault.kind.estop" if kind == "estop" else f"fault.{kind}"
                self.cbo_fault_kind.setItemText(index, t(key, lang=clean_lang))
            self.btn_inject_fault.setText(t("btn.inject_fault", lang=clean_lang))
            self.btn_clear_faults.setText(t("btn.clear_faults", lang=clean_lang))

        self.btn_connect.setText(
            t("btn.disconnect", lang=clean_lang) if self.worker is not None else t("btn.connect", lang=clean_lang)
        )
        if hasattr(self, "cbo_conn_mode"):
            self.cbo_conn_mode.setItemText(0, t("conn_mode.sim", lang=clean_lang))
            self.cbo_conn_mode.setItemText(1, t("conn_mode.native_cip", lang=clean_lang))
            self.cbo_conn_mode.setItemText(2, t("conn_mode.aphyt", lang=clean_lang))
            self.cbo_conn_mode.setToolTip(t("conn_mode.tooltip", lang=clean_lang))
        self.btn_record_csv.setText(
            t("btn.stop_recording", lang=clean_lang) if self._csv_file is not None else t("btn.record_csv", lang=clean_lang)
        )
        self.btn_pause_trend.setText(
            t("btn.resume_trend", lang=clean_lang) if self._trend_paused else t("btn.pause_trend", lang=clean_lang)
        )
        self.btn_servo_on.setText(
            t("btn.servo_on", lang=clean_lang) if self.btn_servo_on.isChecked() else t("btn.servo_off", lang=clean_lang)
        )
        if self._conn_state in ("sim", "disconnected", "error"):
            self._set_status_pill(self._conn_state, t(f"conn.{self._conn_state}", lang=clean_lang))
        elif self._conn_state == "connected":
            ip_txt = self.worker.ip_address if self.worker is not None else self.line_plc_ip.text().strip()
            pill_txt = f"{t('conn.connected', lang=clean_lang)} ({ip_txt})" if ip_txt else t("conn.connected", lang=clean_lang)
            self._set_status_pill("connected", pill_txt)
        if self.lbl_fault_banner.property("fault") != "true":
            self.lbl_fault_banner.setText(t("fault.normal", lang=clean_lang))
        if hasattr(self, "btn_operator_lock"):
            self.btn_operator_lock.setText(get_role_short_label(self._active_role, lang=clean_lang))
            self.btn_operator_lock.setToolTip(
                f"Active Role: {get_role_label(self._active_role, lang=clean_lang)}"
            )
        if self._last_snapshot is None:
            self.lbl_sts_servo.setText(t("sts.disabled", lang=clean_lang))
            self.lbl_sts_homed.setText(t("sts.not_homed", lang=clean_lang))
            self.lbl_sts_busy.setText(t("sts.idle", lang=clean_lang))
            if hasattr(self, "lbl_g5_warn_banner"):
                self.lbl_g5_warn_banner.setText(t("g5.warn_none", lang=clean_lang))
            self._update_sto_pill(sto_active=False, sto_known=False, sto_age_s=None, lang=clean_lang)
        else:
            snap = self._last_snapshot
            self.lbl_sts_servo.setText(t("sts.enabled", lang=clean_lang) if snap.servo_on else t("sts.disabled", lang=clean_lang))
            self.lbl_sts_homed.setText(t("sts.homed", lang=clean_lang) if snap.homed else t("sts.not_homed", lang=clean_lang))
            self.lbl_sts_busy.setText(t("sts.busy", lang=clean_lang) if snap.busy else t("sts.idle", lang=clean_lang))
            if hasattr(self, "lbl_g5_warn_banner") and not snap.active_warning:
                self.lbl_g5_warn_banner.setText(t("g5.warn_none", lang=clean_lang))
            self._update_sto_pill(
                sto_active=snap.sto_active,
                sto_known=snap.sto_known,
                sto_age_s=snap.sto_age_s,
                lang=clean_lang,
            )

        if hasattr(self, "_rebuild_demo_recipe_menu"):
            self._rebuild_demo_recipe_menu(lang=clean_lang)
        for attr in ("_fins_diag_dialog",):
            dlg = getattr(self, attr, None)
            if dlg is not None and shiboken6.isValid(dlg) and hasattr(dlg, "retranslate"):
                dlg.retranslate(clean_lang)
        self.hw_topology.update()
        self.motor_gauge.update()
        self.travel_bar.update()

        if persist and self._save_on_exit:
            self._save_ui_to_config()

    def apply_ui_customization(self, custom_cfg: dict[str, Any], persist: bool = True) -> None:
        """Apply theme, visibility, 2x2 card order, labels, and custom PLC widgets live."""
        cfg = copy.deepcopy(DEFAULT_UI_CUSTOMIZATION)
        cfg.update(custom_cfg)
        if "language" in cfg:
            self._config["language"] = normalize_language(cfg.pop("language"))
        self._config["ui_customization"] = cfg

        # 1. Branding & Theme
        station_title = str(cfg.get("station_title", "SoftHMI | NJ301-1100")).strip() or "SoftHMI | NJ301-1100"
        self.lbl_app_title.setText(station_title)
        self.window.setWindowTitle(f"{station_title} — Omron NJ301 / Accurax G5")
        self._apply_stylesheet()

        # 2. Panel Visibility
        self.frame_hw_status.setVisible(bool(cfg.get("show_hw_mimic", True)))
        self.frame_motor_visual.setVisible(bool(cfg.get("show_motor_gauge", True)))
        show_mc = bool(cfg.get("show_mc_interlocks", True))
        self.btn_mc_enable.setVisible(show_mc)
        self.btn_start_pg.setVisible(show_mc)

        show_adv = bool(cfg.get("show_advanced_profile", True))
        for w in (
            self.lbl_accel,
            self.spin_accel,
            self.lbl_decel,
            self.spin_decel,
            self.lbl_jerk,
            self.spin_jerk,
        ):
            w.setVisible(show_adv)

        show_csv = bool(cfg.get("show_csv_bar", True))
        self.btn_record_csv.setVisible(show_csv)
        self.lbl_record_status.setVisible(show_csv)
        if hasattr(self, "travel_bar"):
            self.travel_bar.setVisible(bool(cfg.get("show_travel_bar", True)))
        show_move_exec = bool(cfg.get("show_move_exec", True))
        for move_w_name in (
            "lbl_preset",
            "cbo_preset",
            "btn_save_preset",
            "lbl_target_pos",
            "cbo_move_mode",
            "spin_target_pos",
            "btn_move_rel",
            "btn_profile_preview",
        ):
            mw = self.window.findChild(QWidget, move_w_name)
            if mw is not None:
                mw.setVisible(show_move_exec)

        # 3. 2x2 Card Order on Motion Tab
        card_map: dict[str, QGroupBox] = {
            "grp_axis_power": self.grp_axis_power,
            "grp_jog_control": self.grp_jog_control,
            "grp_move_relative": self.grp_move_relative,
            "grp_motion_status": self.grp_motion_status,
        }
        order = cfg.get("card_order", DEFAULT_CARD_ORDER)
        if (
            not isinstance(order, list)
            or len(order) != len(DEFAULT_CARD_ORDER)
            or set(order) != set(DEFAULT_CARD_ORDER)
        ):
            order = list(DEFAULT_CARD_ORDER)
        custom_pos = str(cfg.get("custom_panel_position", "bottom")).strip().lower()
        grid = self.motion_grid_host.layout()
        if isinstance(grid, QGridLayout):
            if custom_pos == "top":
                positions = [(2, 0), (2, 1), (3, 0), (3, 1)]
                custom_row = 1
            else:
                positions = [(1, 0), (1, 1), (2, 0), (2, 1)]
                custom_row = 3
            for key in DEFAULT_CARD_ORDER:
                grid.removeWidget(card_map[key])
            grid.removeWidget(self.grp_custom_widgets)
            grid.addWidget(self.grp_custom_widgets, custom_row, 0, 1, 2)
            for key, (r, c) in zip(order, positions, strict=True):
                grid.addWidget(card_map[key], r, c)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)

        # 4. Friendly Label Overrides
        overrides = cfg.get("label_overrides", {})
        for obj_name, _ in CUSTOMIZABLE_LABELS:
            w = self.window.findChild(QWidget, obj_name)
            text = str(overrides.get(obj_name, "")).strip() or self._default_labels.get(obj_name, "")
            if isinstance(w, QGroupBox):
                w.setTitle(_escape_groupbox_title(text))
            elif isinstance(w, QPushButton):
                w.setText(text)

        # 5. Custom PLC-Bound Widgets
        self._rebuild_custom_widgets(cfg.get("custom_widgets", []))
        if self.worker is not None:
            self.worker.set_extra_read_tags(self._collect_extra_read_tags())

        self.apply_language(str(self._config.get("language", get_language())), persist=False)

        if persist and self._save_on_exit:
            self._save_ui_to_config()

    @Slot()
    def reset_ui_customization(self) -> None:
        """Restore all UI customization settings to factory defaults."""
        if getattr(sys, "frozen", False):
            for fname in ("main_window.ui", "styles.qss"):
                override = writable_app_dir() / fname
                if override.exists():
                    override.unlink(missing_ok=True)
        self.apply_ui_customization(copy.deepcopy(DEFAULT_UI_CUSTOMIZATION), persist=True)
        self._append_alarm("INFO", "DESIGNER", "Reset HMI Designer settings to defaults.")

    def _rebuild_custom_widgets(self, custom_widgets: list[dict[str, Any]]) -> None:
        layout = self.grp_custom_widgets.layout()
        if not isinstance(layout, QGridLayout):
            return

        self._custom_widget_refs.clear()
        while layout.count():
            item = layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not custom_widgets:
            self.grp_custom_widgets.setVisible(False)
            return

        self.grp_custom_widgets.setVisible(True)
        online = self._conn_state in ("connected", "sim")

        btn_palettes = {
            "green": ("#15803d", "#16a34a", "#166534", "#22c55e"),
            "red": ("#b91c1c", "#dc2626", "#991b1b", "#ef4444"),
            "amber": ("#b45309", "#d97706", "#92400e", "#f59e0b"),
            "blue": ("#1d4ed8", "#2563eb", "#1e40af", "#3b82f6"),
        }

        def _custom_btn_qss(color_key: str) -> str:
            bg, hov, prs, brd = btn_palettes.get(color_key.lower(), btn_palettes["blue"])
            return (
                f"QPushButton {{ background-color: {bg}; color: #ffffff; border: 1px solid {brd}; "
                "border-radius: 6px; font-weight: 700; min-height: 36px; padding: 6px 14px; }"
                f"QPushButton:hover {{ background-color: {hov}; }}"
                f"QPushButton:pressed {{ background-color: {prs}; }}"
                "QPushButton:disabled { background-color: #1e293b; color: #64748b; border-color: #334155; }"
            )

        def _build_cell(cw: dict[str, Any]) -> QFrame:
            w_type = str(cw.get("widget_type", "Pilot Lamp"))
            label = str(cw.get("label", "Custom"))
            tag = str(cw.get("plc_tag", "")).strip()
            on_color = str(cw.get("on_color", "green"))
            unit = str(cw.get("unit", ""))

            cell = QFrame(self.grp_custom_widgets)
            cell_lay = QHBoxLayout(cell)
            cell_lay.setContentsMargins(6, 4, 6, 4)
            cell_lay.setSpacing(8)

            if w_type == "Pilot Lamp":
                lamp = QLabel(cell)
                lamp.setProperty("lamp", "true")
                lamp.setProperty("state", "off")
                self._repolish(lamp)
                lbl = QLabel(label, cell)
                cell_lay.addWidget(lamp)
                cell_lay.addWidget(lbl, 1)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "color": on_color,
                    "widget": lamp,
                })
            elif w_type == "Toggle Button":
                btn = QPushButton(label, cell)
                btn.setCheckable(True)
                btn.setEnabled(online)
                btn.setStyleSheet(_custom_btn_qss(on_color))
                btn.clicked.connect(
                    lambda checked, tag_name=tag: self._on_custom_tag_write(tag_name, bool(checked))
                )
                cell_lay.addWidget(btn)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "widget": btn,
                })
            elif w_type == "Momentary Button":
                btn = QPushButton(label, cell)
                btn.setEnabled(online)
                btn.setStyleSheet(_custom_btn_qss(on_color))
                btn.pressed.connect(
                    lambda tag_name=tag: self._on_custom_tag_write(tag_name, True)
                )
                btn.released.connect(
                    lambda tag_name=tag: self._on_custom_tag_write(tag_name, False)
                )
                cell_lay.addWidget(btn)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "widget": btn,
                })
            else:  # Numeric Readout
                lbl_cap = QLabel(f"{label}:", cell)
                lbl_val = QLabel(f"0.0 {unit}".strip(), cell)
                lbl_val.setStyleSheet("font-weight: 700; color: #38bdf8;")
                cell_lay.addWidget(lbl_cap)
                cell_lay.addWidget(lbl_val, 1)
                self._custom_widget_refs.append({
                    "type": w_type,
                    "tag": tag,
                    "unit": unit,
                    "widget": lbl_val,
                })
            return cell

        btn_items = [
            cw for cw in custom_widgets
            if str(cw.get("widget_type", "")) in ("Toggle Button", "Momentary Button")
        ]
        ind_items = [
            cw for cw in custom_widgets
            if str(cw.get("widget_type", "")) not in ("Toggle Button", "Momentary Button")
        ]

        # 6-column balanced grid: buttons fill row(s) evenly, indicators fill row(s) evenly
        for col_idx in range(6):
            layout.setColumnStretch(col_idx, 1)

        def _place_balanced(items: list[dict[str, Any]], start_row: int) -> int:
            if not items:
                return start_row
            row = start_row
            for offset in range(0, len(items), 3):
                chunk = items[offset:offset + 3]
                span = 6 // len(chunk)
                for j, cw in enumerate(chunk):
                    layout.addWidget(_build_cell(cw), row, j * span, 1, span)
                row += 1
            return row

        next_row = _place_balanced(btn_items, 0)
        _place_balanced(ind_items, next_row)

    def _on_custom_tag_write(self, tag: str, value: Any) -> None:
        if self.worker is None:
            return
        logging.getLogger("softhmi.ui").info("[CUSTOM] Write %s = %r", tag, value)
        self.worker.enqueue_write(tag, value)

    def _update_custom_widgets(self, custom_values: dict[str, Any]) -> None:
        for ref in self._custom_widget_refs:
            widget = ref.get("widget")
            if widget is None or not shiboken6.isValid(widget):
                continue
            tag = ref["tag"]
            if tag not in custom_values or custom_values[tag] is None:
                continue
            val = custom_values[tag]
            w_type = ref["type"]
            if w_type == "Pilot Lamp":
                self._set_lamp(widget, ref["color"] if bool(val) else "off")
            elif w_type == "Toggle Button":
                widget.setChecked(bool(val))
            elif w_type == "Numeric Readout":
                unit = ref.get("unit", "")
                if isinstance(val, float):
                    txt = f"{val:,.2f} {unit}".strip()
                else:
                    txt = f"{val} {unit}".strip()
                widget.setText(txt)

    def _close_modeless_dialogs(self) -> None:
        """Close and clear all open modeless child dialogs cleanly."""
        for attr in (
            "_designer_dialog",
            "_drive_params_dialog",
            "_tag_watch_dialog",
            "_drive_scanner_dialog",
            "_drive_diag_dialog",
            "_tuning_dialog",
            "_maintenance_dialog",
            "_commissioning_dialog",
            "_profile_dialog",
            "_multi_axis_dialog",
            "_fins_diag_dialog",
            "_stage_visualizer_dialog",
            "_lab_dialog",
            "_nahmi_layout_dialog",
        ):
            dlg = getattr(self, attr, None)
            if dlg is not None and shiboken6.isValid(dlg):
                try:
                    dlg.close()
                    dlg.deleteLater()
                except Exception:
                    pass
            setattr(self, attr, None)

    def _release_window_widgets(
        self,
        *,
        demo_btn: Any = None,
        plot_widget: Any = None,
    ) -> None:
        """Break Python<->Qt signal/closure cycles on a window's sequence menu and trend plot."""
        if demo_btn is not None and shiboken6.isValid(demo_btn):
            old_menu = demo_btn.menu()
            if old_menu is not None and shiboken6.isValid(old_menu):
                old_menu.clear()
        if plot_widget is not None and shiboken6.isValid(plot_widget):
            try:
                scene = plot_widget.scene()
                if scene is not None:
                    scene.sigMouseMoved.disconnect(self._on_trend_mouse_moved)
            except (RuntimeError, TypeError):
                pass
            try:
                plot_item = plot_widget.getPlotItem()
                if plot_item is not None and plot_item.vb is not None:
                    plot_item.vb.sigResized.disconnect(self._sync_right_viewbox)
            except (RuntimeError, TypeError):
                pass

    @Slot()
    def reload_ui(self) -> bool:
        """Reload main_window.ui and styles.qss safely without restarting the app."""
        old_window = self.window
        old_demo_btn = getattr(self, "btn_seq_demo", None)
        old_plot = getattr(self, "plot_widget", None)
        was_visible = old_window.isVisible()
        self._close_modeless_dialogs()
        self._disconnect()
        if self._save_on_exit:
            self._save_ui_to_config()

        try:
            new_window = self._load_ui()
        except Exception as exc:
            QMessageBox.warning(old_window, "Reload UI Failed", str(exc))
            return False

        try:
            if shiboken6.isValid(old_window):
                old_window.removeEventFilter(self)
            self.window = new_window
            self._apply_stylesheet()
            self._bind_widgets()
            self._capture_default_labels()
            self._apply_icons()
            self._setup_hw_topology()
            self._setup_travel_bar()
            self._setup_motor_gauge()
            self._setup_trend_chart()
            self._setup_alarm_table()
            self._setup_sequence_table()
            self._load_config_into_ui()
            self.apply_ui_customization(
                self._config.get("ui_customization", DEFAULT_UI_CUSTOMIZATION),
                persist=False,
            )
            self.apply_language(str(self._config.get("language", "en")), persist=False)
            self._connect_signals()
            self.set_user_role(self._active_role, persist=False)
            self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.window)
            self._esc_shortcut.activated.connect(self._on_escape_stop)
            self.window.installEventFilter(self)
            self._sync_sim_mode_ui(self.chk_sim_mode.isChecked())
            self._set_motion_controls_enabled(False)
            self._set_status_pill("disconnected", t("conn.disconnected"))
            self._refresh_hw_topology_offline()
            self.btn_reload_ui.setText(t("btn.reload_ui"))
            if was_visible:
                self.window.show()
            self._release_window_widgets(
                demo_btn=old_demo_btn,
                plot_widget=old_plot,
            )
            if shiboken6.isValid(old_window):
                old_window.close()
                old_window.deleteLater()
            self._append_alarm("INFO", "UI", "Reloaded main_window.ui and styles.qss.")
            return True
        except Exception as exc:
            self.window = old_window
            if shiboken6.isValid(old_window):
                old_window.installEventFilter(self)
            QMessageBox.warning(old_window, "Reload UI Failed", f"Reverted to previous UI:\n{exc}")
            return False

    def _refresh_hw_topology_offline(self) -> None:
        if hasattr(self, "travel_bar"):
            self.travel_bar.update_state(
                pos_pls=0.0,
                limit_pls=self._travel_limit_pls,
                display_scale=self._scaler.effective_scale,
                unit=self._scaler.unit,
            )
        self.hw_topology.update_state(
            conn_state=self._conn_state,
            ip_address=self.line_plc_ip.text().strip(),
            poll_ms=0.0,
            plc_run=False,
            ecat_ok=False,
            drv_main_pwr=False,
            drv_ready=False,
            servo_on=False,
            drive_fault=False,
            axis_error=False,
            error_id=0,
            drv_pot=False,
            drv_not=False,
            busy=False,
            homed=False,
            torque=0.0,
        )
