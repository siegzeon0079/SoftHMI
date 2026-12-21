"""First-Power-Up Bench Commissioning Wizard dialog for Accurax G5."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from commissioning_wizard import (
    CommissioningState,
    build_no_cn1_sdo_writes,
    build_safe_lab_torque_writes,
    completion_stats,
    default_commissioning_steps,
    evaluate_telemetry_progress,
    export_commissioning_report,
)
from g5_catalog import validate_motor_drive_pairing
from i18n import t
from position_calibration_dialog import PositionCalibrationDialog


class CommissioningWizardDialog(QDialog):
    """Guided bench commissioning checklist with Engineer-gated quick actions."""

    def __init__(
        self,
        state: CommissioningState | None = None,
        on_write_live: Callable[[int, list[dict[str, Any]]], None] | None = None,
        on_read_position: Callable[[int, list[dict[str, Any]]], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.commissioning.title"))
        self.resize(860, 580)
        self._state = state or CommissioningState()
        self._on_write_live = on_write_live
        self._on_read_position = on_read_position
        self._can_write = False
        self._is_online = False
        self._is_simulation = False
        self._axis_id = "MC_Axis000"
        self._pulses_per_rev = 10_000.0
        self._calibration_dialog: PositionCalibrationDialog | None = None
        self._syncing_table = False

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # Hardware options & pairing badge
        grp_cfg = QGroupBox("Bench Hardware Configuration")
        cfg_lay = QVBoxLayout(grp_cfg)

        opts_row = QHBoxLayout()
        self.chk_cn1_installed = QCheckBox("CN1 I/O Cable Installed")
        self.chk_cn1_installed.setChecked(self._state.cn1_cable_installed)
        self.chk_cn1_installed.toggled.connect(self._on_hw_options_changed)
        self.chk_brake_direct_24v = QCheckBox("24 VDC Holding Brake Powered Directly")
        self.chk_brake_direct_24v.setChecked(self._state.brake_direct_24v)
        self.chk_brake_direct_24v.toggled.connect(self._on_hw_options_changed)
        opts_row.addWidget(self.chk_cn1_installed)
        opts_row.addWidget(self.chk_brake_direct_24v)
        opts_row.addStretch(1)
        cfg_lay.addLayout(opts_row)

        self.lbl_pairing_badge = QLabel("")
        self.lbl_pairing_badge.setWordWrap(True)
        cfg_lay.addWidget(self.lbl_pairing_badge)

        quick_row = QHBoxLayout()
        self.btn_apply_no_cn1 = QPushButton("Disable CN1 NC Inputs (3504=1, 3400=0)")
        self.btn_apply_no_cn1.setObjectName("btn_apply_no_cn1")
        self.btn_apply_no_cn1.clicked.connect(self._on_apply_no_cn1_clicked)
        self.btn_apply_safe_torque = QPushButton("Set Safe Lab 30% Torque Limits (60E0/60E1)")
        self.btn_apply_safe_torque.setObjectName("btn_apply_safe_torque")
        self.btn_apply_safe_torque.clicked.connect(self._on_apply_safe_torque_clicked)
        quick_row.addWidget(self.btn_apply_no_cn1)
        quick_row.addWidget(self.btn_apply_safe_torque)
        self.btn_position_calibration = QPushButton("Calibrate Position Scaling...")
        self.btn_position_calibration.setObjectName("btn_position_calibration")
        self.btn_position_calibration.clicked.connect(self._on_open_position_calibration)
        quick_row.addWidget(self.btn_position_calibration)
        quick_row.addStretch(1)
        cfg_lay.addLayout(quick_row)
        root.addWidget(grp_cfg)

        # Progress bar
        prog_row = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.lbl_progress = QLabel("0/9 steps complete")
        prog_row.addWidget(self.progress_bar, 1)
        prog_row.addWidget(self.lbl_progress)
        root.addLayout(prog_row)

        # Checklist table
        self.tbl_steps = QTableWidget(0, 5)
        self.tbl_steps.setHorizontalHeaderLabels(["Done", "Stage", "Step", "Instruction / Verification", "Notes"])
        self.tbl_steps.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_steps.verticalHeader().setVisible(False)
        hdr = self.tbl_steps.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_steps.itemChanged.connect(self._on_step_item_changed)
        root.addWidget(self.tbl_steps, 1)

        # Bottom sign-off row
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Operator:"))
        self.line_operator = QLineEdit()
        self.line_operator.setPlaceholderText("Engineer / Instructor name")
        self.line_operator.setMaximumWidth(220)
        bottom.addWidget(self.line_operator)

        self.btn_export_signoff = QPushButton("Export Sign-Off (.md)")
        self.btn_export_signoff.setObjectName("btn_export_signoff")
        self.btn_export_signoff.clicked.connect(lambda: self.export_signoff(None))
        bottom.addWidget(self.btn_export_signoff)
        bottom.addStretch(1)

        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self._refresh_pairing_badge()
        self._populate_table()
        self.set_permissions(False, False)

    def set_target(
        self,
        drive_model: str,
        motor_model: str,
        plc_ip: str,
        node_adr: int,
        axis_id: str = "MC_Axis000",
        pulses_per_rev: float = 10_000.0,
    ) -> None:
        self._state.drive_model = str(drive_model or "R88D-KN02H-ECT")
        self._state.motor_model = str(motor_model or "R88M-K20030H-BS2")
        self._state.plc_ip = str(plc_ip or "192.168.250.1")
        self._state.node_adr = max(1, int(node_adr or 1))
        self._axis_id = str(axis_id or "MC_Axis000")
        self._pulses_per_rev = float(pulses_per_rev)
        self._refresh_pairing_badge()
        if self._calibration_dialog is not None:
            self._calibration_dialog.set_target(self._axis_id, self._state.node_adr, self._pulses_per_rev)

    def set_permissions(self, can_write: bool, is_online: bool) -> None:
        self._can_write = bool(can_write)
        self._is_online = bool(is_online)
        allow = self._can_write and self._is_online and self._on_write_live is not None
        self.btn_apply_no_cn1.setEnabled(allow)
        self.btn_apply_safe_torque.setEnabled(allow)

    def set_calibration_connection(self, is_online: bool, is_simulation: bool) -> None:
        self._is_online = bool(is_online)
        self._is_simulation = bool(is_simulation)
        if self._calibration_dialog is not None:
            self._calibration_dialog.set_connection(self._is_online, self._is_simulation)

    def _refresh_pairing_badge(self) -> None:
        ok, msg = validate_motor_drive_pairing(self._state.drive_model, self._state.motor_model)
        self.lbl_pairing_badge.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_badge.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )

    @Slot()
    def _on_hw_options_changed(self) -> None:
        self._state.cn1_cable_installed = self.chk_cn1_installed.isChecked()
        self._state.brake_direct_24v = self.chk_brake_direct_24v.isChecked()
        new_defaults = {s.step_id: s.instruction for s in default_commissioning_steps(self._state.cn1_cable_installed)}
        for st in self._state.steps:
            if st.step_id in new_defaults:
                st.instruction = new_defaults[st.step_id]
        self._populate_table()

    def _populate_table(self) -> None:
        self._syncing_table = True
        try:
            self.tbl_steps.setRowCount(len(self._state.steps))
            for r, st in enumerate(self._state.steps):
                chk_item = QTableWidgetItem("")
                chk_item.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                chk_item.setCheckState(Qt.CheckState.Checked if st.checked else Qt.CheckState.Unchecked)
                self.tbl_steps.setItem(r, 0, chk_item)

                for c, txt in enumerate((st.stage, st.title, st.instruction, st.notes), start=1):
                    cell = QTableWidgetItem(txt)
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if st.auto_verified and c == 4:
                        cell.setForeground(QColor("#34d399"))
                    self.tbl_steps.setItem(r, c, cell)
        finally:
            self._syncing_table = False
        self._refresh_progress()

    @Slot(QTableWidgetItem)
    def _on_step_item_changed(self, item: QTableWidgetItem) -> None:
        if self._syncing_table or item.column() != 0:
            return
        r = item.row()
        if 0 <= r < len(self._state.steps):
            self._state.steps[r].checked = item.checkState() == Qt.CheckState.Checked
            if not self._state.steps[r].checked:
                self._state.steps[r].auto_verified = False
            self._refresh_progress()

    def _refresh_progress(self) -> None:
        done, total, pct = completion_stats(self._state)
        self.progress_bar.setValue(int(round(pct)))
        self.lbl_progress.setText(f"{done}/{total} steps complete ({pct:.0f}%)")

    def update_telemetry(self, snap: Any, pulses_per_rev: float = 10_000.0) -> None:
        newly_done = evaluate_telemetry_progress(self._state, snap, pulses_per_rev=pulses_per_rev)
        if self._calibration_dialog is not None:
            self._calibration_dialog.update_telemetry(snap)
        if newly_done:
            self._populate_table()

    def on_sdo_read_completed(self, result: dict[str, Any]) -> None:
        if self._calibration_dialog is not None:
            self._calibration_dialog.on_sdo_read_completed(result)

    @Slot()
    def _on_open_position_calibration(self) -> None:
        if self._calibration_dialog is None:
            self._calibration_dialog = PositionCalibrationDialog(
                axis_id=self._axis_id,
                node_adr=self._state.node_adr,
                current_pulses_per_rev=self._pulses_per_rev,
                on_read_sdo=self._on_read_position,
                parent=self,
            )
        self._calibration_dialog.set_target(self._axis_id, self._state.node_adr, self._pulses_per_rev)
        self._calibration_dialog.set_connection(self._is_online, self._is_simulation)
        self._calibration_dialog.show()
        self._calibration_dialog.raise_()
        self._calibration_dialog.activateWindow()

    @Slot()
    def _on_apply_no_cn1_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write or not self._is_online:
            return
        self._on_write_live(self._state.node_adr, build_no_cn1_sdo_writes())
        for st in self._state.steps:
            if st.step_id == "cn1_inputs":
                st.checked = True
                st.notes = "Wrote 3504=1, 3400=0"
        self._populate_table()

    @Slot()
    def _on_apply_safe_torque_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write or not self._is_online:
            return
        self._on_write_live(self._state.node_adr, build_safe_lab_torque_writes(30.0))
        for st in self._state.steps:
            if st.step_id == "safe_torque":
                st.checked = True
                st.notes = "Wrote 60E0=300, 60E1=300 (30%)"
        self._populate_table()

    def export_signoff(self, target_path: Path | None = None) -> Path | None:
        if target_path is None:
            logs_dir = writable_app_dir() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            path_str, _ = QFileDialog.getSaveFileName(
                self,
                "Export Bench Commissioning Sign-Off",
                str(logs_dir / "bench_commissioning_signoff.md"),
                "Markdown Files (*.md)",
            )
            if not path_str:
                return None
            target_path = Path(path_str)
        out = export_commissioning_report(self._state, target_path, operator=self.line_operator.text())
        QMessageBox.information(self, "Sign-Off Exported", f"Saved commissioning report to:\n{out}")
        return out
