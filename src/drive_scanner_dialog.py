"""EtherCAT Servo Drive Network Scanner / Find / List dialog."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QFileDialog,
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
)

from drive_scanner import DriveScanResult, export_scan_results_csv, parse_node_range
from g5_catalog import validate_motor_drive_pairing
from i18n import t


class DriveScannerDialog(QDialog):
    """Non-modal EtherCAT drive discovery, unit-version, and axis-binding dialog."""

    _COLUMNS = (
        "Node",
        "Model",
        "Product Code",
        "Unit Ver",
        "SW Ver",
        "Serial",
        "ESM",
        "Status / Capabilities",
    )

    def __init__(
        self,
        initial_range: str = "1-8",
        configured_nodes: list[int] | None = None,
        on_start_scan: Callable[[list[int]], None] | None = None,
        on_cancel_scan: Callable[[], None] | None = None,
        on_bind_axis: Callable[[DriveScanResult], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.drive_scanner.title"))
        self.resize(920, 480)
        self._on_start_scan = on_start_scan
        self._on_cancel_scan = on_cancel_scan
        self._on_bind_axis = on_bind_axis
        self._configured_nodes: list[int] = sorted(
            {max(1, min(99, int(n))) for n in (configured_nodes or [1])}
        )
        self._results: list[DriveScanResult] = []
        self._can_bind = False
        self._is_online = False
        self._scanning = False

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # Top scan bar
        top = QHBoxLayout()
        top.addWidget(QLabel(t("dlg.scan.nodes")))
        self.line_node_range = QLineEdit(initial_range)
        self.line_node_range.setPlaceholderText("e.g. 1-8, 12")
        self.line_node_range.setMaximumWidth(180)
        top.addWidget(self.line_node_range)

        self.cbo_preset = QComboBox()
        self.cbo_preset.addItems(["1-8", "1-16", "1-99", "Axes"])
        self.cbo_preset.currentTextChanged.connect(self._on_preset_changed)
        top.addWidget(self.cbo_preset)

        self.btn_start_scan = QPushButton(t("dlg.scan.start"))
        self.btn_start_scan.setObjectName("btn_start_scan")
        self.btn_start_scan.clicked.connect(self._on_start_clicked)
        top.addWidget(self.btn_start_scan)

        self.btn_cancel_scan = QPushButton(t("dlg.common.cancel"))
        self.btn_cancel_scan.setObjectName("btn_cancel_scan")
        self.btn_cancel_scan.setEnabled(False)
        self.btn_cancel_scan.clicked.connect(self._on_cancel_clicked)
        top.addWidget(self.btn_cancel_scan)

        top.addStretch(1)
        root.addLayout(top)

        # Progress row
        prog = QHBoxLayout()
        self.progress_scan = QProgressBar()
        self.progress_scan.setRange(0, 100)
        self.progress_scan.setValue(0)
        self.progress_scan.setMaximumWidth(260)
        prog.addWidget(self.progress_scan)

        self.lbl_scan_status = QLabel(t("dlg.scan.status_ready"))
        prog.addWidget(self.lbl_scan_status, 1)
        root.addLayout(prog)

        # Results table
        self.tbl_drives = QTableWidget(0, len(self._COLUMNS))
        self.tbl_drives.setHorizontalHeaderLabels(list(self._COLUMNS))
        self.tbl_drives.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_drives.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tbl_drives.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_drives.verticalHeader().setVisible(False)
        header = self.tbl_drives.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.tbl_drives.itemSelectionChanged.connect(self._sync_button_states)
        root.addWidget(self.tbl_drives, 1)

        # Motor-drive pairing check row
        pair_row = QHBoxLayout()
        pair_row.addWidget(QLabel("Expected Motor:"))
        self.cbo_expected_motor = QComboBox()
        self.cbo_expected_motor.setEditable(True)
        self.cbo_expected_motor.addItems(
            [
                "R88M-K20030H-BS2",
                "R88M-K20030T-BS2",
                "R88M-K10030H",
                "R88M-K40030H",
                "R88M-K75030H",
            ]
        )
        self.cbo_expected_motor.setCurrentText("R88M-K20030H-BS2")
        self.cbo_expected_motor.currentTextChanged.connect(self._refresh_pairing_warning)
        pair_row.addWidget(self.cbo_expected_motor)
        self.lbl_pairing_warning = QLabel("Select a scanned drive to validate motor pairing.")
        self.lbl_pairing_warning.setWordWrap(True)
        pair_row.addWidget(self.lbl_pairing_warning, 1)
        root.addLayout(pair_row)

        # Bottom action bar
        bottom = QHBoxLayout()
        self.btn_bind_axis = QPushButton(t("dlg.scan.bind"))
        self.btn_bind_axis.setObjectName("btn_bind_axis")
        self.btn_bind_axis.clicked.connect(self._on_bind_clicked)
        bottom.addWidget(self.btn_bind_axis)

        self.btn_export_csv = QPushButton(t("dlg.common.export_csv"))
        self.btn_export_csv.setObjectName("btn_export_scan_csv")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.clicked.connect(self._on_export_csv_clicked)
        bottom.addWidget(self.btn_export_csv)

        bottom.addStretch(1)

        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self._sync_button_states()

    def set_configured_nodes(self, nodes: list[int]) -> None:
        self._configured_nodes = sorted({max(1, min(99, int(n))) for n in (nodes or [1])})

    def set_permissions(self, can_bind: bool, is_online: bool) -> None:
        self._can_bind = bool(can_bind)
        self._is_online = bool(is_online)
        if not self._is_online and self._scanning:
            self._scanning = False
            self.lbl_scan_status.setText("Scan interrupted: disconnected.")
        self._sync_button_states()

    def _sync_button_states(self) -> None:
        self.btn_start_scan.setEnabled(self._is_online and not self._scanning)
        self.btn_cancel_scan.setEnabled(self._scanning)
        has_sel = self.selected_result() is not None
        self.btn_bind_axis.setEnabled(self._can_bind and has_sel and not self._scanning)
        self.btn_export_csv.setEnabled(bool(self._results) and not self._scanning)
        self._refresh_pairing_warning()

    @Slot()
    def _refresh_pairing_warning(self) -> None:
        if not hasattr(self, "lbl_pairing_warning"):
            return
        sel = self.selected_result()
        if sel is None:
            self.lbl_pairing_warning.setText("Select a scanned drive to validate motor pairing.")
            self.lbl_pairing_warning.setStyleSheet("color: #94a3b8;")
            return
        motor_model = self.cbo_expected_motor.currentText().strip()
        ok, msg = validate_motor_drive_pairing(sel.device_name, motor_model)
        self.lbl_pairing_warning.setText(f"Pairing OK: {msg}" if ok else f"Pairing Warning: {msg}")
        self.lbl_pairing_warning.setStyleSheet(
            "color: #34d399; font-weight: 600;" if ok else "color: #fbbf24; font-weight: 600;"
        )

    @Slot(str)
    def _on_preset_changed(self, text: str) -> None:
        if text == "Axes":
            self.line_node_range.setText(",".join(str(n) for n in self._configured_nodes))
        else:
            self.line_node_range.setText(text)

    @Slot()
    def _on_start_clicked(self) -> None:
        try:
            nodes = parse_node_range(self.line_node_range.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Node Range", str(exc))
            return
        self._scanning = True
        self._results = []
        self.tbl_drives.setRowCount(0)
        self.progress_scan.setRange(0, len(nodes))
        self.progress_scan.setValue(0)
        self.lbl_scan_status.setText(f"Scanning {len(nodes)} EtherCAT node(s)...")
        self._sync_button_states()
        if self._on_start_scan is not None:
            self._on_start_scan(nodes)

    @Slot()
    def _on_cancel_clicked(self) -> None:
        if self._on_cancel_scan is not None:
            self._on_cancel_scan()
        self.lbl_scan_status.setText("Cancelling scan...")

    def on_scan_progress(self, done: int, total: int, current_node: int) -> None:
        self.progress_scan.setRange(0, max(1, int(total)))
        self.progress_scan.setValue(int(done))
        self.lbl_scan_status.setText(f"Scanning node {current_node} ({done}/{total})...")

    def on_scan_finished(self, results: list[DriveScanResult]) -> None:
        self._scanning = False
        self._results = list(results or [])
        self._populate_table()
        if self._results:
            self.lbl_scan_status.setText(f"Scan complete: {len(self._results)} drive(s) found.")
        else:
            self.lbl_scan_status.setText("Scan complete: no EtherCAT drives responded.")
        self._sync_button_states()

    def _populate_table(self) -> None:
        self.tbl_drives.setRowCount(len(self._results))
        amber = QColor("#f59e0b")
        green = QColor("#22c55e")
        for row, res in enumerate(self._results):
            unit_ver = res.version_info.unit_version if res.version_info else "-"
            if res.version_info and res.version_info.is_sysmac_device:
                unit_ver = f"{unit_ver} (Sysmac)"
            elif res.version_info and res.version_info.unit_version == "2.0":
                unit_ver = "2.0 (Limited)"
            sw_ver = res.sw_version or (res.version_info.sw_version if res.version_info else "") or "-"
            serial_txt = f"0x{res.serial_number:08X}" if res.serial_number else "0 (N/A)"
            cells = [
                str(res.node_adr),
                res.device_name,
                f"0x{res.product_code:08X}",
                unit_ver,
                sw_ver,
                serial_txt,
                res.esm_state,
                res.status_note,
            ]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if res.serial_mismatch:
                    item.setForeground(amber)
                elif col == 6 and res.esm_state == "OP":
                    item.setForeground(green)
                self.tbl_drives.setItem(row, col, item)
        if self._results:
            self.tbl_drives.selectRow(0)

    def selected_result(self) -> DriveScanResult | None:
        rows = self.tbl_drives.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        if 0 <= r < len(self._results):
            return self._results[r]
        return None

    @Slot()
    def _on_bind_clicked(self) -> None:
        sel = self.selected_result()
        if sel is None:
            return
        if self._on_bind_axis is not None:
            self._on_bind_axis(sel)
        self.lbl_scan_status.setText(
            f"Bound Node {sel.node_adr} ({sel.device_name}) to active axis."
        )

    @Slot()
    def _on_export_csv_clicked(self) -> None:
        if not self._results:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export EtherCAT Drive Scan",
            "ethercat_drive_scan.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        export_scan_results_csv(path, self._results)
        self.lbl_scan_status.setText(f"Exported {len(self._results)} row(s) to {path}.")
