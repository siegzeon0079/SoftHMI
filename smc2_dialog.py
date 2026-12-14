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
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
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
        self.setWindowTitle("Load Sysmac Studio Project (.smc2)")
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
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        btn_row.addWidget(self.btn_apply)
        btn_row.addWidget(self.btn_drive_params)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        self.set_summary(summary)

    def set_summary(self, summary: Smc2Summary | None) -> None:
        self._summary = summary
        has_sum = summary is not None
        self.btn_apply.setEnabled(has_sum)
        self.btn_drive_params.setEnabled(has_sum and bool(summary.drives))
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


class DriveParamsDialog(QDialog):
    """Accurax G5 Servo Drive parameter viewer (offline .smc2 + live CoE SDO readback)."""

    COL_PARAM = 0
    COL_COE = 1
    COL_DESC = 2
    COL_UNIT = 3
    COL_PROJECT = 4
    COL_LIVE = 5
    COL_STATUS = 6

    def __init__(
        self,
        drive_info: ServoDriveInfo | None = None,
        project_name: str = "",
        on_read_live: Callable[[int, list[dict[str, Any]]], None] | None = None,
        on_load_smc2: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Accurax G5 Servo Drive Parameters")
        self.resize(860, 560)
        self._drive_info: ServoDriveInfo | None = None
        self._on_read_live = on_read_live
        self._on_load_smc2 = on_load_smc2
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

        toolbar = QHBoxLayout()
        self.line_filter = QLineEdit()
        self.line_filter.setPlaceholderText("Filter Param / Description / Status...")
        self.line_filter.textChanged.connect(self._apply_filter)
        self.chk_mismatches_only = QCheckBox("Mismatches only")
        self.chk_mismatches_only.toggled.connect(self._apply_filter)
        self.btn_load_smc2 = QPushButton("Load .smc2")
        self.btn_load_smc2.clicked.connect(self._on_load_clicked)
        self.btn_read_live = QPushButton("Read Live from Drive")
        self.btn_read_live.clicked.connect(self.read_live_requested)
        self.btn_export_csv = QPushButton("Export CSV")
        self.btn_export_csv.clicked.connect(lambda: self.export_csv(None))
        toolbar.addWidget(self.line_filter, 1)
        toolbar.addWidget(self.chk_mismatches_only)
        toolbar.addWidget(self.btn_load_smc2)
        toolbar.addWidget(self.btn_read_live)
        toolbar.addWidget(self.btn_export_csv)
        root.addLayout(toolbar)

        self.tbl_params = QTableWidget(0, 7)
        self.tbl_params.setHorizontalHeaderLabels(
            ["Param", "CoE", "Description", "Unit", "Project (.smc2)", "Live Drive", "Status"]
        )
        self.tbl_params.setAlternatingRowColors(True)
        self.tbl_params.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_params.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.tbl_params.horizontalHeader()
        hdr.setSectionResizeMode(self.COL_DESC, QHeaderView.ResizeMode.Stretch)
        for col in (self.COL_PARAM, self.COL_COE, self.COL_UNIT, self.COL_PROJECT, self.COL_LIVE, self.COL_STATUS):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl_params, 1)

        bottom = QHBoxLayout()
        self.lbl_live_progress = QLabel("Offline view. Connect to PLC or Simulation Mode to read live CoE SDOs.")
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.lbl_live_progress, 1)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self.set_project_params(drive_info, project_name)

    def set_project_params(self, drive_info: ServoDriveInfo | None, project_name: str = "") -> None:
        self._drive_info = drive_info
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
                        "project_val": p.value,
                    }
                )
        else:
            self.lbl_drive_summary.setText("No .smc2 drive snapshot loaded — showing default G5 & CiA-402 CoE objects.")
            for idx_name in ("Pn000", "Pn004", "Pn100", "Pn101", "Pn102", "Pn730", "Pn731", "Pn739"):
                coe = pn_to_coe(idx_name)
                desc, unit, _ = lookup_g5_param(idx_name)
                self._row_items.append(
                    {
                        "key": idx_name,
                        "index": coe[0] if coe else None,
                        "subindex": coe[1] if coe else 0,
                        "description": desc,
                        "unit": unit,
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
                    "project_val": "",
                }
            )

        self.tbl_params.setRowCount(len(self._row_items))
        for r, item in enumerate(self._row_items):
            coe_txt = f"0x{item['index']:04X}:{item['subindex']:02X}" if item["index"] is not None else "—"
            vals = [
                item["key"],
                coe_txt,
                item["description"],
                item["unit"],
                item["project_val"],
                "—",
                "PROJECT" if item["project_val"] else "LIVE ONLY",
            ]
            for c, txt in enumerate(vals):
                cell = QTableWidgetItem(txt)
                if c in (self.COL_PARAM, self.COL_COE, self.COL_UNIT, self.COL_PROJECT, self.COL_LIVE, self.COL_STATUS):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_params.setItem(r, c, cell)
            self._row_by_key[item["key"]] = r
            if item["index"] is not None:
                self._row_by_coe[(int(item["index"]), int(item["subindex"]))] = r
        self._apply_filter()

    @Slot()
    def _on_load_clicked(self) -> None:
        if self._on_load_smc2 is not None:
            self._on_load_smc2()

    @Slot()
    def read_live_requested(self) -> None:
        if self._on_read_live is None:
            return
        node_adr = self._drive_info.node_address if self._drive_info is not None else 1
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
    def _apply_filter(self) -> None:
        query = self.line_filter.text().strip().lower()
        only_mm = self.chk_mismatches_only.isChecked()
        for r in range(self.tbl_params.rowCount()):
            sts = self.tbl_params.item(r, self.COL_STATUS).text()
            if only_mm and sts != "MISMATCH":
                self.tbl_params.setRowHidden(r, True)
                continue
            if query:
                row_txt = " ".join(self.tbl_params.item(r, c).text().lower() for c in range(7))
                self.tbl_params.setRowHidden(r, query not in row_txt)
            else:
                self.tbl_params.setRowHidden(r, False)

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
