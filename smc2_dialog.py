"""Dialogs for Sysmac Studio (.smc2) project auto-import and Accurax G5 drive parameters."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from g5_catalog import (
    CIA402_MODES,
    G5_HOMING_METHODS,
    G5_MAGIC_CONFIG_APPLY,
    G5_MAGIC_RESTORE_DEFAULTS,
    G5_MAGIC_SAVE_EEPROM,
    lookup_coe_object,
    validate_motor_drive_pairing,
)
from i18n import t
from drive_snapshots import (
    DriveSnapshot,
    diff_drive_snapshots,
    export_diff_markdown,
    load_drive_snapshot,
    save_drive_snapshot,
)
from smc2_reader import (
    CIA402_LIVE_OBJECTS,
    ServoDriveInfo,
    Smc2ReadError,
    Smc2Summary,
    lookup_g5_param,
    pn_to_coe,
    read_smc2,
)


def _values_match(proj_str: str, live_val: Any) -> bool:
    """Compare a project parameter string against a live SDO value."""
    p_str = str(proj_str).strip()
    l_str = str(live_val).strip()
    if p_str == l_str:
        return True
    try:
        return abs(float(p_str) - float(l_str)) < 1e-6
    except (TypeError, ValueError):
        return p_str.lower() == l_str.lower()


class Smc2ImportDialog(QDialog):
    """Preview and apply settings extracted from a Sysmac Studio ``.smc2`` file."""

    def __init__(
        self,
        summary: Smc2Summary | None,
        on_apply: Callable[[Smc2Summary, dict[str, bool]], None],
        on_open_drive_params: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.smc2.title"))
        self.resize(680, 520)
        self._summary = summary
        self._on_apply = on_apply
        self._on_open_drive_params = on_open_drive_params

        root = QVBoxLayout(self)

        top_bar = QHBoxLayout()
        self.lbl_path = QLabel("No .smc2 file loaded.")
        self.lbl_path.setWordWrap(True)
        self.btn_browse = QPushButton("Load .smc2...")
        self.btn_browse.clicked.connect(self._on_browse_clicked)
        top_bar.addWidget(self.lbl_path, 1)
        top_bar.addWidget(self.btn_browse)
        root.addLayout(top_bar)

        self.txt_summary = QTextEdit()
        self.txt_summary.setReadOnly(True)
        self.txt_summary.setMinimumHeight(210)
        root.addWidget(self.txt_summary)

        self.lbl_profile_status = QLabel("")
        self.lbl_profile_status.setWordWrap(True)
        root.addWidget(self.lbl_profile_status)

        motor_row = QHBoxLayout()
        motor_row.addWidget(QLabel("Motor Model:"))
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
        self.cbo_motor_model.setCurrentText("R88M-K20030H-BS2")
        self.cbo_motor_model.currentTextChanged.connect(self._refresh_pairing_status)
        motor_row.addWidget(self.cbo_motor_model)
        self.lbl_pairing_status = QLabel("")
        self.lbl_pairing_status.setWordWrap(True)
        motor_row.addWidget(self.lbl_pairing_status, 1)
        root.addLayout(motor_row)

        self.chk_apply_ip = QCheckBox("Apply PLC IP address (when disconnected)")
        self.chk_apply_profile = QCheckBox("Apply recommended Tag Profile (when disconnected)")
        self.chk_apply_scaling = QCheckBox("Apply Axis unit scaling (pls/rev, pls/unit, display unit)")
        self.chk_apply_hw_labels = QCheckBox("Update Hardware Topology mimic labels (PLC / G5 Drive)")
        self.chk_apply_drive_params = QCheckBox("Load saved G5 Servo Drive parameters (Pn*)")
        self.chk_apply_soft_limits = QCheckBox("Apply Axis software travel limits to Travel Bar")
        self.chk_apply_axes = QCheckBox("Import all detected Axes into Multi-Axis selector")

        for chk in (
            self.chk_apply_ip,
            self.chk_apply_profile,
            self.chk_apply_scaling,
            self.chk_apply_hw_labels,
            self.chk_apply_drive_params,
            self.chk_apply_axes,
        ):
            chk.setChecked(True)
            root.addWidget(chk)
        root.addWidget(self.chk_apply_soft_limits)

        btn_row = QHBoxLayout()
        self.btn_apply = QPushButton("Apply Selected to HMI")
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        self.btn_drive_params = QPushButton("Open Drive Parameters")
        self.btn_drive_params.clicked.connect(self._on_drive_params_clicked)
        self.btn_pretransfer_audit = QPushButton("Pre-Transfer Audit")
        self.btn_pretransfer_audit.setObjectName("btn_pretransfer_audit")
        self.btn_pretransfer_audit.clicked.connect(self._on_pretransfer_audit_clicked)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        btn_row.addWidget(self.btn_apply)
        btn_row.addWidget(self.btn_drive_params)
        btn_row.addWidget(self.btn_pretransfer_audit)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.set_summary(summary)

    @Slot()
    def _refresh_pairing_status(self) -> None:
        if not hasattr(self, "lbl_pairing_status"):
            return
        if self._summary is None or not self._summary.drives:
            self.lbl_pairing_status.setText("Pairing check: load an .smc2 with a G5 drive.")
            self.lbl_pairing_status.setStyleSheet("color: #94a3b8;")
            return
        drv_model = self._summary.drives[0].model
        motor_model = self.cbo_motor_model.currentText().strip()
        ok, msg = validate_motor_drive_pairing(drv_model, motor_model)
        self.lbl_pairing_status.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_status.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )

    def set_summary(self, summary: Smc2Summary | None) -> None:
        self._summary = summary
        has_sum = summary is not None
        self.btn_apply.setEnabled(has_sum)
        self.btn_drive_params.setEnabled(has_sum and bool(summary.drives))
        self.btn_pretransfer_audit.setEnabled(has_sum and summary.path.is_file())
        if summary is None:
            self.lbl_path.setText("No .smc2 file loaded. Click 'Load .smc2...' to inspect a Sysmac project.")
            self.txt_summary.clear()
            self.lbl_profile_status.clear()
            self.chk_apply_soft_limits.setChecked(False)
            return

        self.lbl_path.setText(str(summary.path))
        c = summary.controller
        lines = [
            f"Project:    {c.project_name or summary.path.stem}",
            f"Controller: {c.model} (fw {c.version or '?'})  |  IP: {c.ip_address} / {c.subnet_mask}",
            f"Variables:  {summary.global_var_count} globals ({len(summary.published_global_names)} published), "
            f"{len(summary.local_var_names)} POU-local",
        ]
        if summary.drives:
            for idx, d in enumerate(summary.drives):
                prefix = f"Servo Drive {idx + 1}" if len(summary.drives) > 1 else "Servo Drive"
                lines.append(
                    f"{prefix}: {d.model} (fw {d.firmware or '?'}, device {d.device_name}, "
                    f"EtherCAT Node {d.node_address}) — {len(d.parameters)} saved Pn* params"
                )
        else:
            lines.append("Servo Drive: None detected in .smc2")

        if summary.axes:
            any_soft_lim = False
            for ax in summary.axes:
                lim_txt = (
                    f"Enabled ({ax.soft_limit_neg:,.0f} .. +{ax.soft_limit_pos:,.0f})"
                    if ax.soft_limit_enabled
                    else "Disabled (Invalid)"
                )
                if ax.soft_limit_enabled:
                    any_soft_lim = True
                lines.append(
                    f"Axis ({ax.axis_name}, Node {ax.ecat_node}): {ax.pulses_per_rev:,.0f} pls/rev, "
                    f"{ax.pulses_per_unit:g} pls/{ax.unit_label} (unit={ax.unit_label}), "
                    f"Homing={ax.homing_mode or 'Default'}, Soft Limits={lim_txt}"
                )
            self.chk_apply_soft_limits.setChecked(any_soft_lim)
        else:
            lines.append("Axis: None detected in .smc2")
            self.chk_apply_soft_limits.setChecked(False)

        self.txt_summary.setPlainText("\n".join(lines))
        self._refresh_pairing_status()

        pm = summary.profile_matches.get(summary.recommended_profile)
        if pm is not None:
            if pm.published_matched == pm.total:
                self.lbl_profile_status.setStyleSheet("color: #34d399; font-weight: 600;")
                self.lbl_profile_status.setText(
                    f"Recommended Profile '{pm.profile_name}': {pm.published_matched}/{pm.total} "
                    "published globals ready for CIP."
                )
            else:
                self.lbl_profile_status.setStyleSheet("color: #fbbf24; font-weight: 600;")
                self.lbl_profile_status.setText(
                    f"Recommended Profile '{pm.profile_name}': {pm.published_matched}/{pm.total} published, "
                    f"{len(pm.local_only)} POU-local only, {len(pm.missing)} missing. "
                    "Run tools/smc2_tool.py sync to publish globals."
                )

    @Slot()
    def _on_browse_clicked(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Open Sysmac Studio Project",
            str(writable_app_dir()),
            "Sysmac Studio Project (*.smc2)",
        )
        if not path_str:
            return
        try:
            summary = read_smc2(Path(path_str))
        except Smc2ReadError as exc:
            QMessageBox.warning(self, "Read .smc2 Failed", str(exc))
            return
        self.set_summary(summary)

    @Slot()
    def _refresh_pairing_status(self) -> None:
        if not hasattr(self, "lbl_pairing_status"):
            return
        if self._summary is None or not self._summary.drives:
            self.lbl_pairing_status.setText("Pairing check: load an .smc2 with a G5 drive.")
            self.lbl_pairing_status.setStyleSheet("color: #94a3b8;")
            return
        drv_model = self._summary.drives[0].model
        motor_model = self.cbo_motor_model.currentText().strip()
        ok, msg = validate_motor_drive_pairing(drv_model, motor_model)
        self.lbl_pairing_status.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_status.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )

    def apply_options(self) -> dict[str, bool]:
        return {
            "apply_ip": self.chk_apply_ip.isChecked(),
            "apply_profile": self.chk_apply_profile.isChecked(),
            "apply_scaling": self.chk_apply_scaling.isChecked(),
            "apply_hw_labels": self.chk_apply_hw_labels.isChecked(),
            "apply_drive_params": self.chk_apply_drive_params.isChecked(),
            "apply_soft_limits": self.chk_apply_soft_limits.isChecked(),
            "apply_axes": self.chk_apply_axes.isChecked(),
        }

    @Slot()
    def _on_apply_clicked(self) -> None:
        if self._summary is None:
            return
        self._on_apply(self._summary, self.apply_options())
        self.accept()

    @Slot()
    def _on_drive_params_clicked(self) -> None:
        if self._summary is not None:
            self._on_apply(self._summary, self.apply_options())
        if self._on_open_drive_params is not None:
            self._on_open_drive_params()

    @Slot()
    def _on_pretransfer_audit_clicked(self) -> None:
        if self._summary is None or not self._summary.path.is_file():
            return
        from tools.smc2_tool import audit_project

        rows = audit_project(self._summary.path, motor_model=self.cbo_motor_model.currentText().strip() or "R88M-K20030H-BS2")
        lines = [f"[{r['status']}] {r['check']}: {r['detail']}" for r in rows]
        self.txt_summary.append("\n--- Pre-Transfer Safety Audit ---\n" + "\n".join(lines))


class DriveParamsDialog(QDialog):
    """Accurax G5 Servo Drive parameter viewer (offline .smc2 + live CoE SDO readback)."""

    COL_PARAM = 0
    COL_COE = 1
    COL_DESC = 2
    COL_UNIT = 3
    COL_PROJECT = 4
    COL_LIVE = 5
    COL_STATUS = 6
    COL_ATTR = 7
    COL_WRITE = 8

    def __init__(
        self,
        drive_info: ServoDriveInfo | None = None,
        project_name: str = "",
        on_read_live: Callable[[int, list[dict[str, Any]]], None] | None = None,
        on_load_smc2: Callable[[], None] | None = None,
        on_write_live: Callable[[int, list[dict[str, Any]]], None] | None = None,
        on_open_tuning: Callable[[], None] | None = None,
        on_open_maintenance: Callable[[], None] | None = None,
        motor_model: str = "R88M-K20030H-BS2",
        travel_limit_pls: float = 5_000_000.0,
        default_node_adr: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.drive_params.title"))
        self.resize(960, 600)
        self._drive_info: ServoDriveInfo | None = None
        self._default_node_adr: int = max(1, int(default_node_adr or 1))
        self._project_name: str = project_name
        self._compare_snapshot: DriveSnapshot | None = None
        self._on_read_live = on_read_live
        self._on_load_smc2 = on_load_smc2
        self._on_write_live = on_write_live
        self._on_open_tuning = on_open_tuning
        self._on_open_maintenance = on_open_maintenance
        self._motor_model: str = str(motor_model or "R88M-K20030H-BS2")
        self._travel_limit_pls = float(travel_limit_pls)
        self._can_write = False
        self._is_online = False
        self._row_items: list[dict[str, Any]] = []
        self._row_by_coe: dict[tuple[int, int], int] = {}
        self._row_by_key: dict[str, int] = {}
        self._live_total = 0
        self._live_done = 0
        self._live_mismatches = 0

        root = QVBoxLayout(self)

        self.lbl_drive_summary = QLabel("")
        self.lbl_drive_summary.setStyleSheet("font-weight: 600;")
        root.addWidget(self.lbl_drive_summary)

        self.lbl_pairing_status = QLabel("")
        self.lbl_pairing_status.setWordWrap(True)
        root.addWidget(self.lbl_pairing_status)

        self.tab_drive = QTabWidget()
        tab_params = QWidget()
        params_layout = QVBoxLayout(tab_params)

        toolbar = QHBoxLayout()
        self.line_filter = QLineEdit()
        self.line_filter.setPlaceholderText("Filter Param / Description / Status...")
        self.line_filter.textChanged.connect(self._apply_filter)
        self.cbo_category = QComboBox()
        self.cbo_category.addItems(
            [
                "All Categories",
                "Basic",
                "Tuning",
                "Gain",
                "Position",
                "Speed",
                "Limits",
                "I/O",
                "Power",
                "Torque",
                "CiA-402",
                "Other",
            ]
        )
        self.cbo_category.currentTextChanged.connect(self._apply_filter)
        self.chk_mismatches_only = QCheckBox("Changes / Mismatches only")
        self.chk_mismatches_only.toggled.connect(self._apply_filter)
        self.btn_load_smc2 = QPushButton("Load .smc2")
        self.btn_load_smc2.clicked.connect(self._on_load_clicked)
        self.btn_read_live = QPushButton("Read Live from Drive")
        self.btn_read_live.clicked.connect(self.read_live_requested)
        self.btn_export_csv = QPushButton("Export CSV")
        self.btn_export_csv.clicked.connect(lambda: self.export_csv(None))
        toolbar.addWidget(self.line_filter, 1)
        toolbar.addWidget(self.cbo_category)
        toolbar.addWidget(self.chk_mismatches_only)
        toolbar.addWidget(self.btn_load_smc2)
        toolbar.addWidget(self.btn_read_live)
        toolbar.addWidget(self.btn_export_csv)
        params_layout.addLayout(toolbar)

        snap_bar = QHBoxLayout()
        self.btn_save_snapshot = QPushButton("Save Snapshot...")
        self.btn_save_snapshot.clicked.connect(lambda: self.save_snapshot(None))
        self.btn_compare_snapshot = QPushButton("Compare Snapshot / .smc2...")
        self.btn_compare_snapshot.clicked.connect(self._on_compare_clicked)
        self.btn_export_diff_md = QPushButton("Export Diff (.md)")
        self.btn_export_diff_md.clicked.connect(
            lambda: self.export_diff_report(None, changes_only=self.chk_mismatches_only.isChecked())
        )
        self.btn_tuning_assistant = QPushButton("Tuning Assistant...")
        self.btn_tuning_assistant.setObjectName("btn_tuning_assistant")
        self.btn_tuning_assistant.clicked.connect(self._on_tuning_assistant_clicked)
        self.btn_maintenance = QPushButton("Maintenance / Abs Enc...")
        self.btn_maintenance.setObjectName("btn_maintenance")
        self.btn_maintenance.clicked.connect(self._on_maintenance_clicked)
        snap_bar.addWidget(self.btn_save_snapshot)
        snap_bar.addWidget(self.btn_compare_snapshot)
        snap_bar.addWidget(self.btn_export_diff_md)
        snap_bar.addWidget(self.btn_tuning_assistant)
        snap_bar.addWidget(self.btn_maintenance)
        snap_bar.addStretch(1)
        params_layout.addLayout(snap_bar)

        write_bar = QHBoxLayout()
        self.btn_write_selected = QPushButton("Write Selected")
        self.btn_write_selected.setObjectName("btn_write_selected")
        self.btn_write_selected.clicked.connect(self.write_selected_requested)
        self.btn_apply_config = QPushButton("Apply Config (4100)")
        self.btn_apply_config.setObjectName("btn_apply_config")
        self.btn_apply_config.clicked.connect(self._on_apply_config_clicked)
        self.btn_save_eeprom = QPushButton("Save to EEPROM (1010:01)")
        self.btn_save_eeprom.setObjectName("btn_save_eeprom")
        self.btn_save_eeprom.clicked.connect(self._on_save_eeprom_clicked)
        self.btn_restore_defaults = QPushButton("Restore Defaults (1011:01)")
        self.btn_restore_defaults.setObjectName("btn_restore_defaults")
        self.btn_restore_defaults.clicked.connect(self._on_restore_defaults_clicked)
        write_bar.addWidget(self.btn_write_selected)
        write_bar.addWidget(self.btn_apply_config)
        write_bar.addWidget(self.btn_save_eeprom)
        write_bar.addWidget(self.btn_restore_defaults)
        write_bar.addStretch(1)
        params_layout.addLayout(write_bar)

        self.tbl_params = QTableWidget(0, 9)
        self.tbl_params.setHorizontalHeaderLabels(
            ["Param", "CoE", "Description", "Unit", "Project (.smc2)", "Live Drive", "Status", "Attr", "Write Value"]
        )
        self.tbl_params.setAlternatingRowColors(True)
        self.tbl_params.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_params.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        hdr = self.tbl_params.horizontalHeader()
        hdr.setSectionResizeMode(self.COL_DESC, QHeaderView.ResizeMode.Stretch)
        for col in (
            self.COL_PARAM,
            self.COL_COE,
            self.COL_UNIT,
            self.COL_PROJECT,
            self.COL_LIVE,
            self.COL_STATUS,
            self.COL_ATTR,
            self.COL_WRITE,
        ):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        params_layout.addWidget(self.tbl_params, 1)

        self.tab_drive.addTab(tab_params, "Parameters (CoE SDO)")
        self.tab_drive.addTab(self._build_mode_limits_tab(), "Mode, Torque & Limits")
        root.addWidget(self.tab_drive, 1)

        bottom = QHBoxLayout()
        self.lbl_live_progress = QLabel("Offline view. Connect to PLC or Simulation Mode to read live CoE SDOs.")
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.lbl_live_progress, 1)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self.set_project_params(drive_info, project_name)
        self.set_write_permission(False, False)
        self._refresh_limit_mismatch_label()

    def _build_mode_limits_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(10)

        # 1. Operating Mode & Homing
        grp_mode = QGroupBox("CiA 402 Operating Mode & Homing (Servo OFF)")
        g_mode = QGridLayout(grp_mode)
        self.cbo_cia_mode = QComboBox()
        for code, (abbr, name) in CIA402_MODES.items():
            self.cbo_cia_mode.addItem(f"{abbr} ({code}) — {name}", code)
        self.cbo_cia_mode.setCurrentIndex(2)  # CSP (8)
        self.cbo_homing_method = QComboBox()
        for m_code, m_desc in G5_HOMING_METHODS.items():
            self.cbo_homing_method.addItem(m_desc, m_code)
        self.cbo_homing_method.setCurrentIndex(len(G5_HOMING_METHODS) - 1)  # 35
        self.spin_home_speed_sw = QSpinBox()
        self.spin_home_speed_sw.setRange(1, 500_000_000)
        self.spin_home_speed_sw.setValue(10000)
        self.spin_home_speed_zero = QSpinBox()
        self.spin_home_speed_zero.setRange(1, 500_000_000)
        self.spin_home_speed_zero.setValue(2000)
        self.btn_apply_mode_homing = QPushButton("Apply Mode & Homing")
        self.btn_apply_mode_homing.clicked.connect(self._on_apply_mode_homing_clicked)

        g_mode.addWidget(QLabel("Mode (6060h):"), 0, 0)
        g_mode.addWidget(self.cbo_cia_mode, 0, 1)
        g_mode.addWidget(QLabel("Homing Method (6098h):"), 0, 2)
        g_mode.addWidget(self.cbo_homing_method, 0, 3)
        g_mode.addWidget(QLabel("Switch Speed (6099:01):"), 1, 0)
        g_mode.addWidget(self.spin_home_speed_sw, 1, 1)
        g_mode.addWidget(QLabel("Zero Speed (6099:02):"), 1, 2)
        g_mode.addWidget(self.spin_home_speed_zero, 1, 3)
        g_mode.addWidget(self.btn_apply_mode_homing, 2, 3)
        lay.addWidget(grp_mode)

        # 2. Dynamic Torque Limits
        grp_trq = QGroupBox("Dynamic Torque Limits (60E0h / 60E1h)")
        g_trq = QGridLayout(grp_trq)
        self.spin_trq_lim_fwd = QDoubleSpinBox()
        self.spin_trq_lim_fwd.setRange(0.0, 500.0)
        self.spin_trq_lim_fwd.setDecimals(1)
        self.spin_trq_lim_fwd.setSuffix(" %")
        self.spin_trq_lim_fwd.setValue(300.0)
        self.spin_trq_lim_rev = QDoubleSpinBox()
        self.spin_trq_lim_rev.setRange(0.0, 500.0)
        self.spin_trq_lim_rev.setDecimals(1)
        self.spin_trq_lim_rev.setSuffix(" %")
        self.spin_trq_lim_rev.setValue(300.0)
        self.btn_trq_preset_30 = QPushButton("Safe Lab 30%")
        self.btn_trq_preset_30.clicked.connect(lambda: self._set_torque_preset(30.0))
        self.btn_trq_preset_100 = QPushButton("Medium 100%")
        self.btn_trq_preset_100.clicked.connect(lambda: self._set_torque_preset(100.0))
        self.btn_trq_preset_300 = QPushButton("Rated 300%")
        self.btn_trq_preset_300.clicked.connect(lambda: self._set_torque_preset(300.0))
        self.btn_apply_torque_limits = QPushButton("Write Torque Limits")
        self.btn_apply_torque_limits.clicked.connect(self._on_apply_torque_limits_clicked)

        g_trq.addWidget(QLabel("Forward Limit (60E0h):"), 0, 0)
        g_trq.addWidget(self.spin_trq_lim_fwd, 0, 1)
        g_trq.addWidget(QLabel("Reverse Limit (60E1h):"), 0, 2)
        g_trq.addWidget(self.spin_trq_lim_rev, 0, 3)
        preset_row = QHBoxLayout()
        preset_row.addWidget(self.btn_trq_preset_30)
        preset_row.addWidget(self.btn_trq_preset_100)
        preset_row.addWidget(self.btn_trq_preset_300)
        preset_row.addStretch(1)
        preset_row.addWidget(self.btn_apply_torque_limits)
        g_trq.addLayout(preset_row, 1, 0, 1, 4)
        lay.addWidget(grp_trq)

        # 3. Software Position Limits & Backlash Compensation
        grp_lim = QGroupBox("Software Position Limits (607Dh / 3801h) & Backlash (3704–3706h)")
        g_lim = QGridLayout(grp_lim)
        self.spin_sw_lim_min = QSpinBox()
        self.spin_sw_lim_min.setRange(-2_000_000_000, 2_000_000_000)
        self.spin_sw_lim_min.setValue(-5_000_000)
        self.spin_sw_lim_min.valueChanged.connect(self._refresh_limit_mismatch_label)
        self.spin_sw_lim_max = QSpinBox()
        self.spin_sw_lim_max.setRange(-2_000_000_000, 2_000_000_000)
        self.spin_sw_lim_max.setValue(5_000_000)
        self.spin_sw_lim_max.valueChanged.connect(self._refresh_limit_mismatch_label)
        self.cbo_sw_lim_func = QComboBox()
        self.cbo_sw_lim_func.addItems(["0: Disabled", "1: Pos Enabled", "2: Neg Enabled", "3: Both Enabled"])
        self.cbo_sw_lim_func.setCurrentIndex(3)
        self.lbl_limit_mismatch = QLabel("")

        self.cbo_backlash_sel = QComboBox()
        self.cbo_backlash_sel.addItems(["0: Disabled", "1: Forward Comp", "2: Reverse Comp"])
        self.spin_backlash_amt = QSpinBox()
        self.spin_backlash_amt.setRange(-32768, 32767)
        self.spin_backlash_tc = QSpinBox()
        self.spin_backlash_tc.setRange(0, 6400)
        self.btn_apply_limits_backlash = QPushButton("Write Limits & Backlash")
        self.btn_apply_limits_backlash.clicked.connect(self._on_apply_limits_backlash_clicked)

        g_lim.addWidget(QLabel("Min Limit (607D:01):"), 0, 0)
        g_lim.addWidget(self.spin_sw_lim_min, 0, 1)
        g_lim.addWidget(QLabel("Max Limit (607D:02):"), 0, 2)
        g_lim.addWidget(self.spin_sw_lim_max, 0, 3)
        g_lim.addWidget(QLabel("Limit Func (3801h):"), 1, 0)
        g_lim.addWidget(self.cbo_sw_lim_func, 1, 1)
        g_lim.addWidget(self.lbl_limit_mismatch, 1, 2, 1, 2)
        g_lim.addWidget(QLabel("Backlash Mode (3704h):"), 2, 0)
        g_lim.addWidget(self.cbo_backlash_sel, 2, 1)
        g_lim.addWidget(QLabel("Backlash Amt (3705h):"), 2, 2)
        g_lim.addWidget(self.spin_backlash_amt, 2, 3)
        g_lim.addWidget(QLabel("Time Const (3706h):"), 3, 0)
        g_lim.addWidget(self.spin_backlash_tc, 3, 1)
        g_lim.addWidget(self.btn_apply_limits_backlash, 3, 3)
        lay.addWidget(grp_lim)
        lay.addStretch(1)
        return tab

    def set_default_node_adr(self, node_adr: int) -> None:
        self._default_node_adr = max(1, int(node_adr or 1))

    def _target_node_adr(self) -> int:
        return self._drive_info.node_address if self._drive_info is not None else self._default_node_adr

    def set_travel_limit_pls(self, limit_pls: float) -> None:
        self._travel_limit_pls = max(1.0, float(limit_pls))
        self._refresh_limit_mismatch_label()

    def _refresh_limit_mismatch_label(self) -> None:
        if not hasattr(self, "lbl_limit_mismatch"):
            return
        lim = int(round(self._travel_limit_pls))
        lo = self.spin_sw_lim_min.value()
        hi = self.spin_sw_lim_max.value()
        if abs(lo) != lim or abs(hi) != lim:
            self.lbl_limit_mismatch.setText(f"Mismatch vs HMI/PLC ±{lim:,} pls")
            self.lbl_limit_mismatch.setStyleSheet("color: #fbbf24; font-weight: 600;")
        else:
            self.lbl_limit_mismatch.setText(f"Matches HMI/PLC ±{lim:,} pls")
            self.lbl_limit_mismatch.setStyleSheet("color: #34d399;")

    def _set_torque_preset(self, pct: float) -> None:
        self.spin_trq_lim_fwd.setValue(pct)
        self.spin_trq_lim_rev.setValue(pct)

    @Slot()
    def _on_tuning_assistant_clicked(self) -> None:
        if self._on_open_tuning is not None:
            self._on_open_tuning()

    @Slot()
    def _on_maintenance_clicked(self) -> None:
        if self._on_open_maintenance is not None:
            self._on_open_maintenance()

    def set_motor_model(self, motor_model: str) -> None:
        self._motor_model = str(motor_model or "R88M-K20030H-BS2")
        self._refresh_pairing_status()

    def _refresh_pairing_status(self) -> None:
        if not hasattr(self, "lbl_pairing_status"):
            return
        drv_model = self._drive_info.model if self._drive_info is not None else "R88D-KN02H-ECT"
        ok, msg = validate_motor_drive_pairing(drv_model, self._motor_model)
        self.lbl_pairing_status.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_status.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )

    @Slot()
    def _on_apply_mode_homing_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        node_adr = self._target_node_adr()
        items = [
            {"key": "0x6060:00", "index": 0x6060, "subindex": 0, "value": int(self.cbo_cia_mode.currentData()), "verify": True},
            {"key": "0x6098:00", "index": 0x6098, "subindex": 0, "value": int(self.cbo_homing_method.currentData()), "verify": True},
            {"key": "0x6099:01", "index": 0x6099, "subindex": 1, "value": int(self.spin_home_speed_sw.value()), "verify": True},
            {"key": "0x6099:02", "index": 0x6099, "subindex": 2, "value": int(self.spin_home_speed_zero.value()), "verify": True},
        ]
        self._on_write_live(node_adr, items)

    @Slot()
    def _on_apply_torque_limits_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        node_adr = self._target_node_adr()
        fwd_tenth = int(round(self.spin_trq_lim_fwd.value() * 10.0))
        rev_tenth = int(round(self.spin_trq_lim_rev.value() * 10.0))
        items = [
            {"key": "0x60E0:00", "index": 0x60E0, "subindex": 0, "value": fwd_tenth, "verify": True},
            {"key": "0x60E1:00", "index": 0x60E1, "subindex": 0, "value": rev_tenth, "verify": True},
        ]
        self._on_write_live(node_adr, items)

    @Slot()
    def _on_apply_limits_backlash_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        node_adr = self._target_node_adr()
        items = [
            {"key": "0x607D:01", "index": 0x607D, "subindex": 1, "value": int(self.spin_sw_lim_min.value()), "verify": True},
            {"key": "0x607D:02", "index": 0x607D, "subindex": 2, "value": int(self.spin_sw_lim_max.value()), "verify": True},
            {"key": "0x3801:00", "index": 0x3801, "subindex": 0, "value": int(self.cbo_sw_lim_func.currentIndex()), "verify": True},
            {"key": "0x3704:00", "index": 0x3704, "subindex": 0, "value": int(self.cbo_backlash_sel.currentIndex()), "verify": True},
            {"key": "0x3705:00", "index": 0x3705, "subindex": 0, "value": int(self.spin_backlash_amt.value()), "verify": True},
            {"key": "0x3706:00", "index": 0x3706, "subindex": 0, "value": int(self.spin_backlash_tc.value()), "verify": True},
        ]
        self._on_write_live(node_adr, items)

    @staticmethod
    def _coe_attr_label(index: int | None, subindex: int) -> str:
        if index is None:
            return "-"
        spec = lookup_coe_object(int(index), int(subindex))
        if spec is None:
            return "A" if 0x3000 <= int(index) <= 0x3FFF else "-"
        if spec.access.upper() == "RO":
            return "RO"
        return spec.attribute or "A"

    def set_write_permission(
        self,
        can_write: bool,
        is_online: bool,
        can_load_smc2: bool | None = None,
    ) -> None:
        self._can_write = bool(can_write)
        self._is_online = bool(is_online)
        if hasattr(self, "btn_load_smc2"):
            allow_load = self._can_write if can_load_smc2 is None else bool(can_load_smc2)
            self.btn_load_smc2.setEnabled(allow_load and self._on_load_smc2 is not None)
        if hasattr(self, "btn_read_live"):
            self.btn_read_live.setEnabled(self._is_online and self._on_read_live is not None)
        if hasattr(self, "btn_tuning_assistant"):
            self.btn_tuning_assistant.setEnabled(self._can_write)
        allow = self._can_write and self._is_online and self._on_write_live is not None
        for btn in (
            self.btn_write_selected,
            self.btn_apply_config,
            self.btn_save_eeprom,
            self.btn_restore_defaults,
            self.btn_apply_mode_homing,
            self.btn_apply_torque_limits,
            self.btn_apply_limits_backlash,
        ):
            btn.setEnabled(allow)
        for r in range(self.tbl_params.rowCount()):
            attr_item = self.tbl_params.item(r, self.COL_ATTR)
            wr_item = self.tbl_params.item(r, self.COL_WRITE)
            if wr_item is None:
                continue
            attr_txt = attr_item.text().strip() if attr_item else "-"
            editable = self._can_write and attr_txt not in ("RO", "-")
            flags = wr_item.flags()
            if editable:
                wr_item.setFlags(flags | Qt.ItemFlag.ItemIsEditable)
            else:
                wr_item.setFlags(flags & ~Qt.ItemFlag.ItemIsEditable)

    def set_project_params(self, drive_info: ServoDriveInfo | None, project_name: str = "") -> None:
        self._drive_info = drive_info
        self._project_name = project_name
        self._compare_snapshot = None
        self.tbl_params.horizontalHeaderItem(self.COL_LIVE).setText("Live Drive")
        self._row_items.clear()
        self._row_by_coe.clear()
        self._row_by_key.clear()

        if drive_info is not None:
            proj_tag = f" ({project_name})" if project_name else ""
            self.lbl_drive_summary.setText(
                f"Drive: {drive_info.model} (fw {drive_info.firmware or '?'}, "
                f"Node {drive_info.node_address}){proj_tag} — {len(drive_info.parameters)} Pn* parameters"
            )
            for p in drive_info.parameters:
                self._row_items.append(
                    {
                        "key": p.index,
                        "index": p.coe_index,
                        "subindex": p.coe_subindex,
                        "description": p.description,
                        "unit": p.unit,
                        "category": p.category,
                        "project_val": p.value,
                    }
                )
        else:
            self.lbl_drive_summary.setText("No .smc2 drive snapshot loaded — showing default G5 & CiA-402 CoE objects.")
            for idx_name in ("Pn000", "Pn004", "Pn100", "Pn101", "Pn102", "Pn730", "Pn731", "Pn739"):
                coe = pn_to_coe(idx_name)
                desc, unit, cat = lookup_g5_param(idx_name)
                self._row_items.append(
                    {
                        "key": idx_name,
                        "index": coe[0] if coe else None,
                        "subindex": coe[1] if coe else 0,
                        "description": desc,
                        "unit": unit,
                        "category": cat,
                        "project_val": "",
                    }
                )

        for obj in CIA402_LIVE_OBJECTS:
            self._row_items.append(
                {
                    "key": obj["key"],
                    "index": obj["index"],
                    "subindex": obj["subindex"],
                    "description": obj["description"],
                    "unit": obj["unit"],
                    "category": obj["category"],
                    "project_val": "",
                }
            )

        self.tbl_params.setRowCount(len(self._row_items))
        for r, item in enumerate(self._row_items):
            coe_txt = f"0x{item['index']:04X}:{item['subindex']:02X}" if item["index"] is not None else "—"
            attr_txt = self._coe_attr_label(item["index"], int(item["subindex"]))
            vals = [
                item["key"],
                coe_txt,
                item["description"],
                item["unit"],
                item["project_val"],
                "—",
                "PROJECT" if item["project_val"] else "LIVE ONLY",
                attr_txt,
                "",
            ]
            for c, txt in enumerate(vals):
                cell = QTableWidgetItem(txt)
                if c in (
                    self.COL_PARAM,
                    self.COL_COE,
                    self.COL_UNIT,
                    self.COL_PROJECT,
                    self.COL_LIVE,
                    self.COL_STATUS,
                    self.COL_ATTR,
                    self.COL_WRITE,
                ):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if c != self.COL_WRITE or (not self._can_write or attr_txt in ("RO", "-")):
                    cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_params.setItem(r, c, cell)
            self._row_by_key[item["key"]] = r
            if item["index"] is not None:
                self._row_by_coe[(int(item["index"]), int(item["subindex"]))] = r
        self._apply_filter()
        self._refresh_pairing_status()

    @Slot()
    def _on_load_clicked(self) -> None:
        if self._on_load_smc2 is not None:
            self._on_load_smc2()

    @Slot()
    def read_live_requested(self) -> None:
        if self._on_read_live is None:
            return
        node_adr = self._target_node_adr()
        items = [
            {"key": it["key"], "index": it["index"], "subindex": it["subindex"]}
            for it in self._row_items
            if it["index"] is not None
        ]
        self._live_total = len(items)
        self._live_done = 0
        self._live_mismatches = 0
        for r in range(self.tbl_params.rowCount()):
            self.tbl_params.item(r, self.COL_LIVE).setText("...")
            self.tbl_params.item(r, self.COL_STATUS).setText("PENDING")
        self.lbl_live_progress.setText(f"Reading 0/{self._live_total} from Node {node_adr}...")
        self._on_read_live(node_adr, items)

    def on_sdo_result(self, result: dict[str, Any]) -> None:
        key = str(result.get("key", ""))
        row = self._row_by_key.get(key)
        if row is None and result.get("index") is not None:
            row = self._row_by_coe.get((int(result["index"]), int(result.get("subindex", 0))))
        if row is None:
            return

        ok = bool(result.get("ok", False))
        live_item = self.tbl_params.item(row, self.COL_LIVE)
        sts_item = self.tbl_params.item(row, self.COL_STATUS)
        proj_val = self.tbl_params.item(row, self.COL_PROJECT).text().strip()

        if ok:
            live_str = str(result.get("value", ""))
            live_item.setText(live_str)
            if not proj_val:
                sts_item.setText("LIVE")
                sts_item.setForeground(QColor("#38bdf8"))
            elif _values_match(proj_val, live_str):
                sts_item.setText("MATCH")
                sts_item.setForeground(QColor("#34d399"))
            else:
                sts_item.setText("MISMATCH")
                sts_item.setForeground(QColor("#fbbf24"))
                self._live_mismatches += 1
        else:
            err_msg = str(result.get("error", "Error"))
            live_item.setText(err_msg[:36])
            sts_item.setText("ERROR")
            sts_item.setForeground(QColor("#ef4444"))

        self._live_done += 1
        self.lbl_live_progress.setText(
            f"Live read: {self._live_done}/{self._live_total} — {self._live_mismatches} mismatch(es)"
        )
        self._apply_filter()

    @Slot()
    def write_selected_requested(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        selected_rows = sorted({idx.row() for idx in self.tbl_params.selectionModel().selectedRows()})
        candidate_rows = selected_rows if selected_rows else list(range(self.tbl_params.rowCount()))
        items: list[dict[str, Any]] = []
        for r in candidate_rows:
            if r >= len(self._row_items):
                continue
            wr_item = self.tbl_params.item(r, self.COL_WRITE)
            raw_txt = wr_item.text().strip() if wr_item else ""
            if not raw_txt:
                continue
            spec = self._row_items[r]
            if spec["index"] is None:
                continue
            try:
                val = int(raw_txt, 0)
            except ValueError:
                QMessageBox.warning(
                    self,
                    "Invalid Value",
                    f"Cannot parse integer write value '{raw_txt}' for {spec['key']}.",
                )
                return
            items.append(
                {
                    "key": spec["key"],
                    "index": int(spec["index"]),
                    "subindex": int(spec["subindex"]),
                    "value": val,
                    "verify": True,
                }
            )
        if not items:
            QMessageBox.information(
                self,
                "Nothing to Write",
                "Enter one or more integer values in the 'Write Value' column first.",
            )
            return
        node_adr = self._target_node_adr()
        self.lbl_live_progress.setText(f"Writing {len(items)} SDO item(s) to Node {node_adr}...")
        self._on_write_live(node_adr, items)

    @Slot()
    def _on_apply_config_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        ans = QMessageBox.question(
            self,
            "Apply Config (4100 hex)",
            "Executing Config (4100 hex = 0x666E6F63) forces Servo OFF and triggers Fault 27.7 "
            "(reset / power-cycle required to apply Attribute C objects).\n\nProceed?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        node_adr = self._target_node_adr()
        self._on_write_live(
            node_adr,
            [{"key": "Config (4100)", "index": 0x4100, "subindex": 0, "value": G5_MAGIC_CONFIG_APPLY, "verify": False}],
        )

    @Slot()
    def _on_save_eeprom_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        ans = QMessageBox.question(
            self,
            "Save to EEPROM (1010:01)",
            "Save all savable parameters to Servo Drive EEPROM (up to 10 seconds; "
            "do not cycle control power during save)?",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        node_adr = self._target_node_adr()
        self._on_write_live(
            node_adr,
            [{"key": "Store EEPROM (1010:01)", "index": 0x1010, "subindex": 1, "value": G5_MAGIC_SAVE_EEPROM, "verify": False}],
        )

    @Slot()
    def _on_restore_defaults_clicked(self) -> None:
        if self._on_write_live is None or not self._can_write:
            return
        ans = QMessageBox.warning(
            self,
            "Restore Factory Defaults (1011:01)",
            "This will overwrite Servo Drive EEPROM parameters with factory defaults "
            "(Servo must be OFF; power-cycle required afterward).\n\nContinue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        confirm_txt, ok = QInputDialog.getText(
            self,
            "Confirm Factory Restore",
            "Type RESTORE to confirm writing 1011:01 = 0x64616F6C:",
        )
        if not ok or confirm_txt.strip().upper() != "RESTORE":
            return
        node_adr = self._target_node_adr()
        self._on_write_live(
            node_adr,
            [{"key": "Restore Defaults (1011:01)", "index": 0x1011, "subindex": 1, "value": G5_MAGIC_RESTORE_DEFAULTS, "verify": False}],
        )

    def on_sdo_write_result(self, result: dict[str, Any]) -> None:
        key = str(result.get("key", ""))
        row = self._row_by_key.get(key)
        if row is None and result.get("index") is not None:
            row = self._row_by_coe.get((int(result["index"]), int(result.get("subindex", 0))))
        ok = bool(result.get("ok", False))
        rb_match = bool(result.get("readback_match", True))
        note = str(result.get("note", "") or "")
        err_msg = str(result.get("error", "") or "")

        if row is not None:
            live_item = self.tbl_params.item(row, self.COL_LIVE)
            sts_item = self.tbl_params.item(row, self.COL_STATUS)
            if ok and rb_match:
                val_str = str(result.get("readback") if result.get("readback") is not None else result.get("value", ""))
                live_item.setText(val_str)
                sts_item.setText("WRITTEN")
                sts_item.setForeground(QColor("#34d399"))
            elif ok and not rb_match:
                live_item.setText(str(result.get("readback", "")))
                sts_item.setText("VERIFY MISMATCH")
                sts_item.setForeground(QColor("#fbbf24"))
            else:
                sts_item.setText("WRITE ERR")
                sts_item.setForeground(QColor("#ef4444"))

        if ok and rb_match:
            detail = note or f"{key} written ({result.get('value')})"
            self.lbl_live_progress.setText(f"SDO Write OK: {detail}")
        else:
            self.lbl_live_progress.setText(f"SDO Write Failed ({key}): {err_msg or 'Unknown error'}")
        self._apply_filter()

    @Slot()
    def _apply_filter(self) -> None:
        query = self.line_filter.text().strip().lower()
        only_mm = self.chk_mismatches_only.isChecked()
        selected_cat = self.cbo_category.currentText() if hasattr(self, "cbo_category") else "All Categories"
        for r in range(self.tbl_params.rowCount()):
            sts = self.tbl_params.item(r, self.COL_STATUS).text()
            if only_mm and sts not in ("MISMATCH", "CHANGED", "ADDED", "REMOVED"):
                self.tbl_params.setRowHidden(r, True)
                continue
            if selected_cat != "All Categories":
                row_cat = self._row_items[r].get("category", "") if r < len(self._row_items) else ""
                if row_cat != selected_cat:
                    self.tbl_params.setRowHidden(r, True)
                    continue
            if query:
                row_cat = self._row_items[r].get("category", "") if r < len(self._row_items) else ""
                row_txt = " ".join(self.tbl_params.item(r, c).text().lower() for c in range(7)) + " " + row_cat.lower()
                self.tbl_params.setRowHidden(r, query not in row_txt)
            else:
                self.tbl_params.setRowHidden(r, False)

    def current_snapshot(self, *, prefer_live: bool = True) -> DriveSnapshot:
        """Build a ``DriveSnapshot`` from current project and/or live table values."""
        params: dict[str, str] = {}
        has_live = False
        has_proj = False
        for r in range(self.tbl_params.rowCount()):
            key = self.tbl_params.item(r, self.COL_PARAM).text().strip()
            proj = self.tbl_params.item(r, self.COL_PROJECT).text().strip()
            live = self.tbl_params.item(r, self.COL_LIVE).text().strip()
            sts = self.tbl_params.item(r, self.COL_STATUS).text().strip()
            live_valid = live not in ("", "—", "...") and sts not in ("ERROR", "PENDING")
            if prefer_live and live_valid:
                params[key] = live
                has_live = True
            elif proj:
                params[key] = proj
                has_proj = True
        source = "live" if has_live and not has_proj else ("combined" if has_live else "smc2")
        return DriveSnapshot(
            source=source,
            project_name=self._project_name,
            drive_model=self._drive_info.model if self._drive_info else "R88D-KN02H-ECT",
            firmware=self._drive_info.firmware if self._drive_info else "",
            node_address=self._target_node_adr(),
            parameters=params,
        )

    def save_snapshot(self, target_path: Path | None = None) -> Path | None:
        if target_path is None:
            logs_dir = writable_app_dir() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            path_str, _ = QFileDialog.getSaveFileName(
                self,
                "Save Drive Parameter Snapshot",
                str(logs_dir / "drive_snapshot.json"),
                "Snapshot JSON (*.json)",
            )
            if not path_str:
                return None
            target_path = Path(path_str)
        snap = self.current_snapshot(prefer_live=True)
        return save_drive_snapshot(snap, target_path)

    @Slot()
    def _on_compare_clicked(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        path_str, _ = QFileDialog.getOpenFileName(
            self,
            "Compare Against Snapshot or .smc2",
            str(logs_dir if logs_dir.exists() else writable_app_dir()),
            "Drive Snapshots / Projects (*.json *.smc2)",
        )
        if path_str:
            try:
                self.compare_with_file(Path(path_str))
            except Exception as exc:
                QMessageBox.warning(self, "Compare Failed", str(exc))

    def compare_with_file(self, path: Path) -> dict[str, int]:
        """Compare the loaded project parameters against a saved snapshot or ``.smc2``."""
        node_adr = self._drive_info.node_address if self._drive_info else None
        target = load_drive_snapshot(Path(path), node_address=node_adr)
        self._compare_snapshot = target
        self.tbl_params.horizontalHeaderItem(self.COL_LIVE).setText(
            f"Compare ({target.project_name or Path(path).stem})"
        )

        # Append any keys only present in target
        for key, val in target.parameters.items():
            if key not in self._row_by_key:
                coe = pn_to_coe(key)
                desc, unit, cat = lookup_g5_param(key)
                r = self.tbl_params.rowCount()
                self.tbl_params.insertRow(r)
                self._row_items.append(
                    {
                        "key": key,
                        "index": coe[0] if coe else None,
                        "subindex": coe[1] if coe else 0,
                        "description": desc,
                        "unit": unit,
                        "category": cat,
                        "project_val": "",
                    }
                )
                coe_txt = f"0x{coe[0]:04X}:{coe[1]:02X}" if coe is not None else "—"
                attr_txt = self._coe_attr_label(coe[0] if coe else None, coe[1] if coe else 0)
                for c, txt in enumerate([key, coe_txt, desc, unit, "", val, "ADDED", attr_txt, ""]):
                    cell = QTableWidgetItem(txt)
                    if c in (
                        self.COL_PARAM,
                        self.COL_COE,
                        self.COL_UNIT,
                        self.COL_PROJECT,
                        self.COL_LIVE,
                        self.COL_STATUS,
                        self.COL_ATTR,
                        self.COL_WRITE,
                    ):
                        cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if c != self.COL_WRITE or (not self._can_write or attr_txt in ("RO", "-")):
                        cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    self.tbl_params.setItem(r, c, cell)
                self._row_by_key[key] = r

        counts = {"match": 0, "mismatch": 0, "added": 0, "removed": 0}
        for r in range(self.tbl_params.rowCount()):
            key = self.tbl_params.item(r, self.COL_PARAM).text().strip()
            proj_val = self.tbl_params.item(r, self.COL_PROJECT).text().strip()
            live_item = self.tbl_params.item(r, self.COL_LIVE)
            sts_item = self.tbl_params.item(r, self.COL_STATUS)
            if key in target.parameters:
                t_val = target.parameters[key]
                live_item.setText(t_val)
                if not proj_val:
                    sts_item.setText("ADDED")
                    sts_item.setForeground(QColor("#38bdf8"))
                    counts["added"] += 1
                elif _values_match(proj_val, t_val):
                    sts_item.setText("MATCH")
                    sts_item.setForeground(QColor("#34d399"))
                    counts["match"] += 1
                else:
                    sts_item.setText("MISMATCH")
                    sts_item.setForeground(QColor("#fbbf24"))
                    counts["mismatch"] += 1
            else:
                live_item.setText("—")
                if proj_val:
                    sts_item.setText("REMOVED")
                    sts_item.setForeground(QColor("#ef4444"))
                    counts["removed"] += 1
                else:
                    sts_item.setText("LIVE ONLY")
                    sts_item.setForeground(QColor("#94a3b8"))

        self.lbl_live_progress.setText(
            f"Diff vs {Path(path).name}: {counts['mismatch']} changed, "
            f"{counts['added']} added, {counts['removed']} removed, {counts['match']} match"
        )
        self._apply_filter()
        return counts

    def export_diff_report(
        self,
        target_path: Path | None = None,
        *,
        changes_only: bool = False,
    ) -> Path | None:
        if target_path is None:
            logs_dir = writable_app_dir() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            path_str, _ = QFileDialog.getSaveFileName(
                self,
                "Export Drive Parameter Diff Report",
                str(logs_dir / "drive_param_diff.md"),
                "Markdown Files (*.md)",
            )
            if not path_str:
                return None
            target_path = Path(path_str)

        baseline = DriveSnapshot(
            source="smc2" if self._drive_info else "default",
            project_name=self._project_name,
            drive_model=self._drive_info.model if self._drive_info else "R88D-KN02H-ECT",
            firmware=self._drive_info.firmware if self._drive_info else "",
            node_address=self._target_node_adr(),
            parameters={
                self.tbl_params.item(r, self.COL_PARAM).text().strip(): self.tbl_params.item(r, self.COL_PROJECT).text().strip()
                for r in range(self.tbl_params.rowCount())
                if self.tbl_params.item(r, self.COL_PROJECT).text().strip()
            },
        )
        target = self._compare_snapshot or self.current_snapshot(prefer_live=True)
        diff_rows = diff_drive_snapshots(baseline, target)
        return export_diff_markdown(baseline, target, diff_rows, target_path, changes_only=changes_only)

    def export_csv(self, target_path: Path | None = None) -> Path | None:
        if target_path is None:
            logs_dir = writable_app_dir() / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            path_str, _ = QFileDialog.getSaveFileName(
                self,
                "Export Drive Parameters CSV",
                str(logs_dir / "g5_drive_parameters.csv"),
                "CSV Files (*.csv)",
            )
            if not path_str:
                return None
            target_path = Path(path_str)

        target_path = Path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        headers = [self.tbl_params.horizontalHeaderItem(c).text() for c in range(7)]
        with target_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(headers)
            for r in range(self.tbl_params.rowCount()):
                writer.writerow([self.tbl_params.item(r, c).text() for c in range(7)])
        return target_path
