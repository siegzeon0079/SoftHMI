"""Absolute Encoder Setup (4102h), Battery Guide & Preventive Maintenance Dialog."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from g5_catalog import G5_MAGIC_ABS_ENC_SETUP, G5_MAGIC_ERROR_RESET, validate_motor_drive_pairing
from i18n import t
from maintenance_tracker import (
    DriveMaintenanceRecord,
    evaluate_maintenance_health,
    is_absolute_motor,
)


class MaintenanceDialog(QDialog):
    """Preventive Maintenance Tracker + Absolute Encoder Setup & Battery Wizard."""

    def __init__(
        self,
        record: DriveMaintenanceRecord | None = None,
        node_adr: int = 1,
        on_save_record: Callable[[DriveMaintenanceRecord], None] | None = None,
        on_write_live: Callable[[int, list[dict[str, Any]]], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.maint.title"))
        self.resize(820, 580)
        self._node_adr = max(1, int(node_adr or 1))
        self._record = record or DriveMaintenanceRecord(drive_key=f"Node {self._node_adr}")
        self._on_save_record = on_save_record
        self._on_write_live = on_write_live
        self._can_write = False
        self._is_online = False
        self._servo_on = False

        root = QVBoxLayout(self)
        self.tabs = QTabWidget()

        # Tab 0: Motor-Drive Pairing & Component Health Tracker
        tab_maint = QWidget()
        m_lay = QVBoxLayout(tab_maint)

        grp_info = QGroupBox("Drive & Motor Pairing + Usage Counters (i576 Section 12-5)")
        g = QGridLayout(grp_info)
        self.line_drive_model = QLineEdit(self._record.drive_model)
        self.line_drive_model.textChanged.connect(self._refresh_pairing_and_table)
        self.cbo_motor_model = QComboBox()
        self.cbo_motor_model.setEditable(True)
        self.cbo_motor_model.addItems(
            [
                "R88M-K20030H-BS2",
                "R88M-K20030T-BS2",
                "R88M-K10030H",
                "R88M-K40030H",
                "R88M-K75030H",
            ]
        )
        self.cbo_motor_model.setCurrentText(self._record.motor_model)
        self.cbo_motor_model.currentTextChanged.connect(self._on_motor_changed)

        self.lbl_pairing_status = QLabel("")
        self.lbl_pairing_status.setWordWrap(True)

        self.line_install_date = QLineEdit(self._record.install_date)
        self.line_install_date.setPlaceholderText("YYYY-MM-DD")
        self.line_install_date.textChanged.connect(self._refresh_health_table)
        self.line_battery_date = QLineEdit(self._record.battery_install_date)
        self.line_battery_date.setPlaceholderText("YYYY-MM-DD")
        self.line_battery_date.textChanged.connect(self._refresh_health_table)

        self.spin_operating_hours = QDoubleSpinBox()
        self.spin_operating_hours.setRange(0.0, 500_000.0)
        self.spin_operating_hours.setDecimals(1)
        self.spin_operating_hours.setSuffix(" h")
        self.spin_operating_hours.setValue(self._record.operating_hours)
        self.spin_operating_hours.valueChanged.connect(self._refresh_health_table)

        self.spin_servo_cycles = QSpinBox()
        self.spin_servo_cycles.setRange(0, 10_000_000)
        self.spin_servo_cycles.setValue(self._record.servo_on_cycles)
        self.spin_servo_cycles.valueChanged.connect(self._refresh_health_table)

        self.spin_ambient_temp = QDoubleSpinBox()
        self.spin_ambient_temp.setRange(0.0, 70.0)
        self.spin_ambient_temp.setDecimals(1)
        self.spin_ambient_temp.setSuffix(" °C")
        self.spin_ambient_temp.setValue(self._record.ambient_temp_c)
        self.spin_ambient_temp.valueChanged.connect(self._refresh_health_table)

        self.chk_abs_encoder = QCheckBox("Absolute Encoder Motor (requires R88A-BAT01G)")
        self.chk_abs_encoder.setChecked(self._record.is_absolute_encoder)
        self.chk_abs_encoder.toggled.connect(self._refresh_health_table)

        g.addWidget(QLabel("Drive Model:"), 0, 0)
        g.addWidget(self.line_drive_model, 0, 1)
        g.addWidget(QLabel("Motor Model:"), 0, 2)
        g.addWidget(self.cbo_motor_model, 0, 3)
        g.addWidget(self.lbl_pairing_status, 1, 0, 1, 4)
        g.addWidget(QLabel("Install Date:"), 2, 0)
        g.addWidget(self.line_install_date, 2, 1)
        g.addWidget(QLabel("Battery Date:"), 2, 2)
        g.addWidget(self.line_battery_date, 2, 3)
        g.addWidget(QLabel("Operating Hours:"), 3, 0)
        g.addWidget(self.spin_operating_hours, 3, 1)
        g.addWidget(QLabel("Servo-ON Cycles:"), 3, 2)
        g.addWidget(self.spin_servo_cycles, 3, 3)
        g.addWidget(QLabel("Ambient Temp:"), 4, 0)
        g.addWidget(self.spin_ambient_temp, 4, 1)
        g.addWidget(self.chk_abs_encoder, 4, 2, 1, 2)
        m_lay.addWidget(grp_info)

        self.tbl_maint_health = QTableWidget(0, 5)
        self.tbl_maint_health.setHorizontalHeaderLabels(
            ["Component", "Current Usage", "Rated Limit (i576)", "Status", "Recommendation"]
        )
        self.tbl_maint_health.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_maint_health.verticalHeader().setVisible(False)
        hdr = self.tbl_maint_health.horizontalHeader()
        for c in range(4):
            hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        m_lay.addWidget(self.tbl_maint_health, 1)

        save_row = QHBoxLayout()
        self.btn_save_maint = QPushButton("Save Maintenance Record")
        self.btn_save_maint.setObjectName("btn_save_maint")
        self.btn_save_maint.clicked.connect(self._on_save_clicked)
        save_row.addWidget(self.btn_save_maint)
        save_row.addStretch(1)
        m_lay.addLayout(save_row)

        # Tab 1: Absolute Encoder Setup (4102h) & R88A-BAT01G Battery Guide
        tab_abs = QWidget()
        a_lay = QVBoxLayout(tab_abs)

        grp_abs = QGroupBox("Absolute Encoder Multi-Turn Reset (4102 hex = 0x6A646165)")
        a_g = QVBoxLayout(grp_abs)
        self.lbl_abs_info = QLabel(
            "Clears absolute encoder multi-turn counter and resets zero position.\n"
            "• Servo MUST be OFF (interlocked).\n"
            "• Note: R88M-K20030H-BS2 uses a 20-bit incremental encoder (no battery or multi-turn reset needed)."
        )
        self.lbl_abs_info.setWordWrap(True)
        self.chk_confirm_servo_off = QCheckBox(
            "I confirm the axis is mechanically safe, Servo is OFF, and I am ready to cycle control power after Fault 27.7."
        )
        self.chk_confirm_servo_off.toggled.connect(self._sync_button_states)
        self.btn_abs_enc_reset = QPushButton("Execute Abs Encoder Reset (4102h)")
        self.btn_abs_enc_reset.setObjectName("btn_abs_enc_reset")
        self.btn_abs_enc_reset.clicked.connect(self._on_abs_reset_clicked)
        self.lbl_abs_enc_status = QLabel("Status: Idle")
        self.lbl_abs_enc_status.setWordWrap(True)
        a_g.addWidget(self.lbl_abs_info)
        a_g.addWidget(self.chk_confirm_servo_off)
        a_g.addWidget(self.btn_abs_enc_reset)
        a_g.addWidget(self.lbl_abs_enc_status)
        a_lay.addWidget(grp_abs)

        grp_bat = QGroupBox("R88A-BAT01G Battery Replacement Guide & Warning Clear (4107 hex)")
        b_g = QVBoxLayout(grp_bat)
        self.lbl_bat_warning = QLabel(
            "WARNING: KEEP CONTROL POWER ON while replacing the R88A-BAT01G battery to preserve multi-turn data!\n"
            "1. Keep main/control 24V/200V control power ON with Servo OFF.\n"
            "2. Disconnect old R88A-BAT01G and install new battery within capacitor hold-up time.\n"
            "3. Record today's battery date and clear the drive battery warning (4107 hex = 0x74737274)."
        )
        self.lbl_bat_warning.setWordWrap(True)
        self.lbl_bat_warning.setStyleSheet(
            "color: #fbbf24; background-color: #451a03; padding: 8px; border-radius: 4px; font-weight: 600;"
        )
        bat_btns = QHBoxLayout()
        self.btn_mark_battery_replaced = QPushButton("Record Battery Replaced Today")
        self.btn_mark_battery_replaced.clicked.connect(self._on_mark_battery_clicked)
        self.btn_clear_battery_warn = QPushButton("Clear Battery Warning (4107h)")
        self.btn_clear_battery_warn.setObjectName("btn_clear_battery_warn")
        self.btn_clear_battery_warn.clicked.connect(self._on_clear_battery_warn_clicked)
        bat_btns.addWidget(self.btn_mark_battery_replaced)
        bat_btns.addWidget(self.btn_clear_battery_warn)
        bat_btns.addStretch(1)
        b_g.addWidget(self.lbl_bat_warning)
        b_g.addLayout(bat_btns)
        a_lay.addWidget(grp_bat)
        a_lay.addStretch(1)

        self.tabs.addTab(tab_maint, "Pairing & Preventive Maintenance")
        self.tabs.addTab(tab_abs, "Abs Encoder (4102h) & Battery")
        root.addWidget(self.tabs, 1)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self._refresh_pairing_and_table()
        self.set_permissions(False, False, False)

    def set_record(self, record: DriveMaintenanceRecord, node_adr: int) -> None:
        self._node_adr = max(1, int(node_adr or 1))
        self._record = record
        self.line_drive_model.setText(record.drive_model)
        self.cbo_motor_model.setCurrentText(record.motor_model)
        self.line_install_date.setText(record.install_date)
        self.line_battery_date.setText(record.battery_install_date)
        self.spin_operating_hours.setValue(record.operating_hours)
        self.spin_servo_cycles.setValue(record.servo_on_cycles)
        self.spin_ambient_temp.setValue(record.ambient_temp_c)
        self.chk_abs_encoder.setChecked(record.is_absolute_encoder)
        self._refresh_pairing_and_table()

    def current_record(self) -> DriveMaintenanceRecord:
        return DriveMaintenanceRecord(
            drive_key=self._record.drive_key or f"Node {self._node_adr}",
            drive_model=self.line_drive_model.text().strip() or "R88D-KN02H-ECT",
            motor_model=self.cbo_motor_model.currentText().strip() or "R88M-K20030H-BS2",
            install_date=self.line_install_date.text().strip(),
            battery_install_date=self.line_battery_date.text().strip(),
            operating_hours=float(self.spin_operating_hours.value()),
            servo_on_cycles=int(self.spin_servo_cycles.value()),
            ambient_temp_c=float(self.spin_ambient_temp.value()),
            is_absolute_encoder=bool(self.chk_abs_encoder.isChecked()),
        )

    def set_permissions(self, can_write: bool, is_online: bool, servo_on: bool = False) -> None:
        self._can_write = bool(can_write)
        self._is_online = bool(is_online)
        self._servo_on = bool(servo_on)
        self._sync_button_states()

    @Slot()
    def _sync_button_states(self) -> None:
        can_cmd = self._can_write and self._is_online and self._on_write_live is not None
        self.btn_abs_enc_reset.setEnabled(
            can_cmd and (not self._servo_on) and self.chk_confirm_servo_off.isChecked()
        )
        self.btn_clear_battery_warn.setEnabled(can_cmd)
        if self._servo_on:
            self.lbl_abs_enc_status.setText("BLOCKED: Turn Servo OFF before executing 4102h Absolute Encoder Reset.")
            self.lbl_abs_enc_status.setStyleSheet("color: #ef4444; font-weight: 600;")
        elif self.lbl_abs_enc_status.text().startswith("BLOCKED:"):
            self.lbl_abs_enc_status.setText("Status: Idle")
            self.lbl_abs_enc_status.setStyleSheet("")

    @Slot(str)
    def _on_motor_changed(self, text: str) -> None:
        self.chk_abs_encoder.setChecked(is_absolute_motor(text))
        self._refresh_pairing_and_table()

    @Slot()
    def _refresh_pairing_and_table(self) -> None:
        ok, msg = validate_motor_drive_pairing(
            self.line_drive_model.text().strip(),
            self.cbo_motor_model.currentText().strip(),
        )
        self.lbl_pairing_status.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_status.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )
        self._refresh_health_table()

    @Slot()
    def _refresh_health_table(self) -> None:
        items = evaluate_maintenance_health(self.current_record())
        self.tbl_maint_health.setRowCount(len(items))
        colors = {
            "OK": QColor("#34d399"),
            "DUE SOON": QColor("#fbbf24"),
            "OVERDUE": QColor("#ef4444"),
            "N/A": QColor("#94a3b8"),
        }
        for row, it in enumerate(items):
            vals = [it.component, it.current_usage, it.limit_spec, it.status, it.recommendation]
            for col, txt in enumerate(vals):
                cell = QTableWidgetItem(txt)
                if col == 3:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    cell.setForeground(colors.get(it.status, QColor("#e2e8f0")))
                self.tbl_maint_health.setItem(row, col, cell)

    @Slot()
    def _on_save_clicked(self) -> None:
        rec = self.current_record()
        self._record = rec
        if self._on_save_record is not None:
            self._on_save_record(rec)

    @Slot()
    def _on_abs_reset_clicked(self) -> None:
        if not self._can_write or not self._is_online or self._on_write_live is None:
            return
        if self._servo_on:
            QMessageBox.warning(self, "Servo ON", "Turn Servo OFF before Absolute Encoder Setup (4102 hex).")
            return
        self._on_write_live(
            self._node_adr,
            [
                {
                    "key": "Abs Encoder Reset (4102)",
                    "index": 0x4102,
                    "subindex": 0,
                    "value": G5_MAGIC_ABS_ENC_SETUP,
                    "verify": False,
                }
            ],
        )

    @Slot()
    def _on_mark_battery_clicked(self) -> None:
        self.line_battery_date.setText(date.today().isoformat())
        self._on_save_clicked()

    @Slot()
    def _on_clear_battery_warn_clicked(self) -> None:
        if not self._can_write or not self._is_online or self._on_write_live is None:
            return
        self._on_write_live(
            self._node_adr,
            [
                {
                    "key": "Error Reset (4107)",
                    "index": 0x4107,
                    "subindex": 0,
                    "value": G5_MAGIC_ERROR_RESET,
                    "verify": False,
                }
            ],
        )

    def on_sdo_write_result(self, result: dict[str, Any]) -> None:
        idx = result.get("index")
        if idx == 0x4102:
            if result.get("ok"):
                self.lbl_abs_enc_status.setText(
                    "4102h executed — Fault 27.7 active. Post-clear checklist: "
                    "(1) Cycle drive control power OFF then ON, (2) Verify Error 27.7 clears, (3) Re-home axis."
                )
                self.lbl_abs_enc_status.setStyleSheet("color: #fbbf24; font-weight: 600;")
            else:
                self.lbl_abs_enc_status.setText(f"4102h failed: {result.get('error', '')}")
                self.lbl_abs_enc_status.setStyleSheet("color: #ef4444; font-weight: 600;")
