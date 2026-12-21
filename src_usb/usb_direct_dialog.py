"""In-app Engineer-gated Omron USB Direct commissioning & diagnostic dialog."""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import shiboken6
from g5_usb_direct import G5UsbDirectClient, sanitize_snapshot_for_clone
from plc_usb_direct import PlcUsbDirectClient, probe_usb_device
from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QColor, QHideEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from usb_discovery import OmronUsbDevice, enumerate_omron_usb_devices
from usb_transport import (
    MockUsbBench,
    MockUsbTransport,
    TracingUsbTransport,
    UsbDirectTransport,
    UsbOperationCancelledError,
    UsbTraceLogger,
    create_usb_transport,
    make_usb_trace_path,
    resolve_usb_backend_and_target,
    unwrap_usb_transport,
)
from winusb_installer import (
    WinUsbInstallResult,
    bind_winusb,
    can_revert_driver,
    is_hvci_blocked,
    needs_winusb,
    revert_driver,
)

from app_paths import writable_app_dir
from drive_snapshots import (
    DriveSnapshot,
    diff_drive_snapshots,
    export_diff_markdown,
    load_drive_snapshot,
    save_drive_snapshot,
    summarize_snapshot_diff,
)
from g5_catalog import list_writable_g5_usb_params
from i18n import t

log = logging.getLogger(__name__)


class _UsbOperationThread(QThread):
    """Background worker executing USB Direct operations without blocking the HMI GUI."""

    progress = Signal(int, int, str)
    finished_result = Signal(dict)

    def __init__(
        self,
        op_name: str,
        work_fn: Callable[[Callable[[int, int, str], None], Callable[[], bool]], Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._op_name = op_name
        self._work_fn = work_fn
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def _emit_progress(self, current: int, total: int, label: str) -> None:
        self.progress.emit(int(current), int(total), str(label))

    def run(self) -> None:
        try:
            payload = self._work_fn(self._emit_progress, self.is_cancelled)
            if self._cancel_event.is_set():
                self.finished_result.emit(
                    {"ok": False, "cancelled": True, "op": self._op_name, "error": ""}
                )
            else:
                self.finished_result.emit(
                    {"ok": True, "cancelled": False, "op": self._op_name, "payload": payload}
                )
        except UsbOperationCancelledError:
            self.finished_result.emit(
                {"ok": False, "cancelled": True, "op": self._op_name, "error": ""}
            )
        except Exception as exc:
            self.finished_result.emit(
                {"ok": False, "cancelled": False, "op": self._op_name, "error": str(exc)}
            )


class UsbSnapshotDiffDialog(QDialog):
    """Color-coded visual parameter diff preview for pre-restore and .smc2 comparison."""

    _STATUS_COLORS: dict[str, tuple[str, str | None]] = {
        "CHANGED": ("#fde68a", "#451a03"),
        "ADDED": ("#93c5fd", "#172554"),
        "REMOVED": ("#fca5a5", "#450a0a"),
        "MATCH": ("#6ee7b7", None),
    }

    def __init__(
        self,
        current_snapshot: DriveSnapshot,
        target_snapshot: DriveSnapshot,
        *,
        target_label: str = "",
        confirm_restore: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.usb_direct.diff_title"))
        self.setMinimumSize(820, 480)
        self._current_snapshot = current_snapshot
        self._target_snapshot = target_snapshot
        self._target_label = target_label or target_snapshot.project_name or target_snapshot.drive_model
        self._confirm_restore = bool(confirm_restore)
        self._diff_rows = diff_drive_snapshots(current_snapshot, target_snapshot)
        self._summary = summarize_snapshot_diff(self._diff_rows)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        self.lbl_summary = QLabel(
            t(
                "dlg.usb_direct.diff_summary",
                target=self._target_label,
                changed=self._summary["changed"],
                added=self._summary["added"],
                removed=self._summary["removed"],
                match=self._summary["match"],
            )
        )
        self.lbl_summary.setWordWrap(True)
        self.lbl_summary.setStyleSheet("font-weight: 600; color: #e2e8f0;")
        root.addWidget(self.lbl_summary)

        filter_row = QHBoxLayout()
        self.chk_changes_only = QCheckBox(t("dlg.usb_direct.diff_changes_only"))
        filter_row.addWidget(self.chk_changes_only)
        filter_row.addStretch(1)
        root.addLayout(filter_row)

        self.tbl_diff = QTableWidget(0, 6)
        self.tbl_diff.setHorizontalHeaderLabels(
            [
                "Param",
                "CoE",
                "Description",
                t("dlg.usb_direct.diff_col_current"),
                t("dlg.usb_direct.diff_col_target"),
                "Status",
            ]
        )
        self.tbl_diff.setAlternatingRowColors(True)
        self.tbl_diff.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_diff.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.tbl_diff.horizontalHeader()
        for col in (0, 1, 3, 4, 5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tbl_diff, 1)

        footer = QHBoxLayout()
        self.btn_export_diff = QPushButton(t("dlg.usb_direct.diff_export"))
        footer.addWidget(self.btn_export_diff)
        footer.addStretch(1)
        if self._confirm_restore:
            self.btn_confirm_restore = QPushButton(
                t("dlg.usb_direct.diff_confirm_restore", count=len(target_snapshot.parameters))
            )
            self.btn_cancel = QPushButton(t("dlg.usb_direct.cancel"))
            self.btn_confirm_restore.clicked.connect(self.accept)
            self.btn_cancel.clicked.connect(self.reject)
            footer.addWidget(self.btn_confirm_restore)
            footer.addWidget(self.btn_cancel)
        else:
            self.btn_close = QPushButton(t("dlg.common.close"))
            self.btn_close.clicked.connect(self.reject)
            footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.chk_changes_only.toggled.connect(self._populate_table)
        self.btn_export_diff.clicked.connect(self._on_export_clicked)
        self._populate_table()

    @Slot()
    def _populate_table(self) -> None:
        changes_only = self.chk_changes_only.isChecked()
        rows = [r for r in self._diff_rows if not changes_only or r["status"] != "MATCH"]
        self.tbl_diff.setRowCount(len(rows))
        for row_idx, r in enumerate(rows):
            status = str(r["status"])
            fg_hex, bg_hex = self._STATUS_COLORS.get(status, ("#cbd5e1", None))
            vals = (
                str(r["key"]),
                str(r["coe"]),
                str(r["description"]),
                str(r["baseline"] or "—"),
                str(r["target"] or "—"),
                status,
            )
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                item.setForeground(QColor(fg_hex))
                if bg_hex is not None:
                    item.setBackground(QColor(bg_hex))
                self.tbl_diff.setItem(row_idx, col, item)

    @Slot()
    def _on_export_clicked(self) -> None:
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            t("dlg.usb_direct.diff_export"),
            "g5_usb_diff.md",
            "Markdown Files (*.md)",
        )
        if not out_path:
            return
        export_diff_markdown(
            self._current_snapshot,
            self._target_snapshot,
            self._diff_rows,
            Path(out_path),
            changes_only=self.chk_changes_only.isChecked(),
        )


class UsbDirectDialog(QDialog):
    """Non-modal bench USB Direct tool for Omron SYSMAC PLC and Accurax G5 drives."""

    g5_snapshot_captured = Signal(object)
    plc_ip_recovered = Signal(str)

    def __init__(
        self,
        *,
        enumerator: Callable[[], list[OmronUsbDevice]] = enumerate_omron_usb_devices,
        transport_factory: Callable[[str], UsbDirectTransport] = create_usb_transport,
        allow_hardware_writes: bool = False,
        hardware_trace_verified: bool = False,
        hotplug_interval_ms: int = 2000,
        mock_bench: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.usb_direct.title"))
        self.setMinimumSize(760, 540)
        self._enumerator = enumerator
        self._transport_factory = transport_factory
        self._allow_hardware_writes = bool(allow_hardware_writes)
        self._hardware_trace_verified = bool(hardware_trace_verified)
        self._devices: list[OmronUsbDevice] = []
        self._last_device_sig: list[tuple[Any, ...]] | None = None
        self._worker: _UsbOperationThread | None = None
        self._detached_workers: list[_UsbOperationThread] = []
        self._closing: bool = False
        self._op_use_mock: bool = bool(mock_bench)
        self._on_op_success: Callable[[Any], None] | None = None
        self._jog_active: bool = False
        self._pending_jog_stop: bool = False
        self._last_recovered_plc_ip: str = ""
        self._last_ip_copy_result: tuple[bool, str] | None = None
        self._trace_logger: UsbTraceLogger | None = None
        self._mock_bench = MockUsbBench()

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.lbl_info = QLabel(t("dlg.usb_direct.info_banner"))
        self.lbl_info.setWordWrap(True)
        self.lbl_info.setStyleSheet("color: #93c5fd; font-weight: 600;")
        root.addWidget(self.lbl_info)

        options_row = QHBoxLayout()
        self.chk_auto_refresh = QCheckBox(t("dlg.usb_direct.auto_refresh"))
        self.chk_auto_refresh.setChecked(True)
        self.chk_mock_bench = QCheckBox(t("dlg.usb_direct.mock_bench"))
        self.chk_mock_bench.setChecked(bool(mock_bench))
        self.chk_trace_log = QCheckBox(t("dlg.usb_direct.trace_log"))
        options_row.addWidget(self.chk_auto_refresh)
        options_row.addWidget(self.chk_mock_bench)
        options_row.addWidget(self.chk_trace_log)
        options_row.addStretch(1)
        root.addLayout(options_row)

        self._hotplug_timer = QTimer(self)
        self._hotplug_timer.setInterval(max(20, int(hotplug_interval_ms)))
        self._hotplug_timer.timeout.connect(self._on_hotplug_tick)

        self.tbl_devices = QTableWidget(0, 6)
        self.tbl_devices.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_kind"),
                t("dlg.usb_direct.col_vid_pid"),
                t("dlg.usb_direct.col_device_name"),
                t("dlg.usb_direct.col_driver"),
                t("dlg.usb_direct.col_health"),
                t("dlg.usb_direct.col_interface"),
            ]
        )
        self.tbl_devices.setAlternatingRowColors(True)
        self.tbl_devices.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_devices.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_devices.setMaximumHeight(135)
        hdr = self.tbl_devices.horizontalHeader()
        for col in range(5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tbl_devices)

        self.tab_usb = QTabWidget()
        tab_devices = QWidget()
        dev_lay = QVBoxLayout(tab_devices)

        btn_grid = QGridLayout()
        btn_grid.setSpacing(6)
        self.btn_refresh = QPushButton(t("dlg.usb_direct.refresh"))
        self.btn_probe = QPushButton(t("dlg.usb_direct.probe"))
        self.btn_g5_dump = QPushButton(t("dlg.usb_direct.g5_dump"))
        self.btn_plc_status = QPushButton(t("dlg.usb_direct.plc_status"))
        self.btn_read_plc_ip = QPushButton(t("dlg.usb_direct.read_plc_ip"))
        self.btn_copy_ip_hmi = QPushButton(t("dlg.usb_direct.copy_ip_hmi"))
        self.btn_copy_ip_hmi.setEnabled(False)
        self.btn_bind_winusb = QPushButton(t("dlg.usb_direct.bind_winusb"))
        self.btn_bind_winusb.setEnabled(False)
        self.btn_revert_driver = QPushButton(t("dlg.usb_direct.revert_driver"))
        self.btn_revert_driver.setEnabled(False)
        for idx_b, b in enumerate(
            (
                self.btn_refresh,
                self.btn_probe,
                self.btn_g5_dump,
                self.btn_plc_status,
                self.btn_read_plc_ip,
                self.btn_copy_ip_hmi,
            )
        ):
            btn_grid.addWidget(b, idx_b // 3, idx_b % 3)
        dev_lay.addLayout(btn_grid)

        drv_row = QHBoxLayout()
        drv_row.setSpacing(6)
        drv_row.addWidget(self.btn_bind_winusb)
        drv_row.addWidget(self.btn_revert_driver)
        drv_row.addStretch(1)
        dev_lay.addLayout(drv_row)

        cn1_grid = QGridLayout()
        cn1_grid.setSpacing(6)
        self.chk_widen_fe = QCheckBox(t("dlg.usb_direct.widen_fe"))
        self.btn_disable_cn1 = QPushButton(t("dlg.usb_direct.disable_cn1"))
        self.btn_restore_snapshot = QPushButton(t("dlg.usb_direct.restore_snapshot"))
        self.btn_compare_smc2 = QPushButton(t("dlg.usb_direct.compare_smc2"))
        cn1_grid.addWidget(self.btn_disable_cn1, 0, 0)
        cn1_grid.addWidget(self.btn_restore_snapshot, 0, 1)
        cn1_grid.addWidget(self.btn_compare_smc2, 0, 2)
        cn1_grid.addWidget(self.chk_widen_fe, 1, 0, 1, 3)
        dev_lay.addLayout(cn1_grid)

        presets_row = QGridLayout()
        presets_row.setSpacing(6)
        self.btn_torque_cap_30 = QPushButton(t("dlg.usb_direct.torque_cap_30"))
        self.btn_restore_cn1_defaults = QPushButton(t("dlg.usb_direct.restore_cn1_defaults"))
        self.btn_clone_drive = QPushButton(t("dlg.usb_direct.clone_drive"))
        presets_row.addWidget(self.btn_torque_cap_30, 0, 0)
        presets_row.addWidget(self.btn_restore_cn1_defaults, 0, 1)
        presets_row.addWidget(self.btn_clone_drive, 0, 2)
        dev_lay.addLayout(presets_row)

        self.txt_output = QPlainTextEdit()
        self.txt_output.setReadOnly(True)
        dev_lay.addWidget(self.txt_output, 1)
        self.tab_usb.addTab(tab_devices, t("dlg.usb_direct.tab_devices"))

        tab_pn = QWidget()
        pn_lay = QVBoxLayout(tab_pn)
        pn_filter_row = QHBoxLayout()
        self.line_pn_filter = QLineEdit()
        self.line_pn_filter.setPlaceholderText(t("dlg.usb_direct.pn_search"))
        self.cbo_pn_category = QComboBox()
        self.cbo_pn_category.addItem(t("dlg.usb_direct.pn_all_categories"), "")
        pn_entries = list_writable_g5_usb_params()
        for cat in sorted({spec.category or "Other" for _, spec in pn_entries}):
            self.cbo_pn_category.addItem(cat, cat)
        pn_filter_row.addWidget(self.line_pn_filter, 1)
        pn_filter_row.addWidget(self.cbo_pn_category)
        pn_lay.addLayout(pn_filter_row)

        self.tbl_pn_editor = QTableWidget(0, 8)
        self.tbl_pn_editor.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_param"),
                t("dlg.usb_direct.col_coe"),
                t("dlg.usb_direct.col_desc"),
                t("dlg.usb_direct.col_attr"),
                t("dlg.usb_direct.col_current"),
                t("dlg.usb_direct.col_new_val"),
                t("dlg.usb_direct.col_unit"),
                t("dlg.usb_direct.col_range"),
            ]
        )
        self.tbl_pn_editor.setAlternatingRowColors(True)
        self.tbl_pn_editor.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        pn_hdr = self.tbl_pn_editor.horizontalHeader()
        for col in (0, 1, 3, 4, 5, 6, 7):
            pn_hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        pn_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        pn_lay.addWidget(self.tbl_pn_editor, 1)

        pn_btn_row = QGridLayout()
        pn_btn_row.setSpacing(6)
        self.btn_pn_read_all = QPushButton(t("dlg.usb_direct.pn_read_all"))
        self.btn_pn_write_edited = QPushButton(t("dlg.usb_direct.pn_write_edited"))
        self.btn_pn_save_eeprom = QPushButton(t("dlg.usb_direct.pn_save_eeprom"))
        self.btn_pn_apply_config = QPushButton(t("dlg.usb_direct.pn_apply_config"))
        self.btn_pn_factory_restore = QPushButton(t("dlg.usb_direct.pn_factory_restore"))
        for idx_p, b in enumerate(
            (
                self.btn_pn_read_all,
                self.btn_pn_write_edited,
                self.btn_pn_save_eeprom,
                self.btn_pn_apply_config,
                self.btn_pn_factory_restore,
            )
        ):
            pn_btn_row.addWidget(b, idx_p // 3, idx_p % 3)
        pn_lay.addLayout(pn_btn_row)
        self.tab_usb.addTab(tab_pn, t("dlg.usb_direct.tab_pn_editor"))

        tab_status = QWidget()
        st_lay = QVBoxLayout(tab_status)
        st_top = QHBoxLayout()
        self.btn_status_refresh = QPushButton(t("dlg.usb_direct.status_refresh"))
        self.lbl_g5_identity = QLabel("G5 Identity: —")
        self.lbl_g5_identity.setStyleSheet("font-weight: 600; color: #e2e8f0;")
        st_top.addWidget(self.btn_status_refresh)
        st_top.addWidget(self.lbl_g5_identity, 1)
        st_lay.addLayout(st_top)

        self.lbl_g5_fault_banner = QLabel(t("dlg.usb_direct.status_normal"))
        self.lbl_g5_fault_banner.setWordWrap(True)
        self.lbl_g5_fault_banner.setStyleSheet(
            "padding: 6px 10px; border-radius: 4px; background: #064e3b; color: #6ee7b7; font-weight: 600;"
        )
        st_lay.addWidget(self.lbl_g5_fault_banner)

        self.lbl_g5_cia402 = QLabel("CiA 402 (6041h): — | Statusword 1 (4000h): —")
        self.lbl_g5_cia402.setWordWrap(True)
        st_lay.addWidget(self.lbl_g5_cia402)

        self.lbl_g5_sto_io = QLabel("CN8 STO / CN1 I/O (60FDh): —")
        self.lbl_g5_sto_io.setWordWrap(True)
        st_lay.addWidget(self.lbl_g5_sto_io)

        self.tbl_alarm_history = QTableWidget(0, 4)
        self.tbl_alarm_history.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_slot"),
                t("dlg.usb_direct.col_code"),
                t("dlg.usb_direct.col_fault"),
                t("dlg.usb_direct.col_action"),
            ]
        )
        self.tbl_alarm_history.setAlternatingRowColors(True)
        self.tbl_alarm_history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_alarm_history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        st_hdr = self.tbl_alarm_history.horizontalHeader()
        st_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        st_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        st_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        st_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        st_lay.addWidget(self.tbl_alarm_history, 1)
        self.tab_usb.addTab(tab_status, t("dlg.usb_direct.tab_status"))

        tab_jog = QWidget()
        jog_lay = QVBoxLayout(tab_jog)
        self.lbl_jog_gate_warning = QLabel(t("dlg.usb_direct.jog_warning"))
        self.lbl_jog_gate_warning.setWordWrap(True)
        self.lbl_jog_gate_warning.setStyleSheet(
            "padding: 6px 10px; border-radius: 4px; background: #451a03; color: #fde68a; font-weight: 600;"
        )
        jog_lay.addWidget(self.lbl_jog_gate_warning)

        jog_params_row = QHBoxLayout()
        self.lbl_jog_speed = QLabel(t("dlg.usb_direct.jog_speed_lbl"))
        jog_params_row.addWidget(self.lbl_jog_speed)
        self.spin_usb_jog_rpm = QDoubleSpinBox()
        self.spin_usb_jog_rpm.setRange(1.0, 100.0)
        self.spin_usb_jog_rpm.setDecimals(0)
        self.spin_usb_jog_rpm.setValue(30.0)
        self.spin_usb_jog_rpm.setSuffix(" RPM")
        jog_params_row.addWidget(self.spin_usb_jog_rpm)

        self.lbl_jog_torque = QLabel(t("dlg.usb_direct.jog_torque_lbl"))
        jog_params_row.addWidget(self.lbl_jog_torque)
        self.spin_usb_jog_torque = QDoubleSpinBox()
        self.spin_usb_jog_torque.setRange(1.0, 30.0)
        self.spin_usb_jog_torque.setDecimals(1)
        self.spin_usb_jog_torque.setValue(20.0)
        self.spin_usb_jog_torque.setSuffix(" %")
        jog_params_row.addWidget(self.spin_usb_jog_torque)
        jog_params_row.addStretch(1)
        jog_lay.addLayout(jog_params_row)

        self.chk_usb_jog_safety_ack = QCheckBox(t("dlg.usb_direct.jog_safety_ack"))
        jog_lay.addWidget(self.chk_usb_jog_safety_ack)

        jog_btn_row = QHBoxLayout()
        self.btn_usb_jog_rev = QPushButton(t("dlg.usb_direct.jog_rev"))
        self.btn_usb_jog_fwd = QPushButton(t("dlg.usb_direct.jog_fwd"))
        self.btn_usb_jog_stop = QPushButton(t("dlg.usb_direct.jog_stop"))
        self.btn_usb_jog_stop.setStyleSheet("background: #7f1d1d; color: #fecaca; font-weight: 700;")
        jog_btn_row.addWidget(self.btn_usb_jog_rev)
        jog_btn_row.addWidget(self.btn_usb_jog_fwd)
        jog_btn_row.addWidget(self.btn_usb_jog_stop)
        jog_btn_row.addStretch(1)
        jog_lay.addLayout(jog_btn_row)
        jog_lay.addStretch(1)
        self.tab_usb.addTab(tab_jog, t("dlg.usb_direct.tab_jog"))

        root.addWidget(self.tab_usb, 1)

        progress_row = QHBoxLayout()
        self.lbl_op_status = QLabel("")
        self.lbl_op_status.setStyleSheet("color: #cbd5e1;")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self.progress_bar.setMinimumWidth(180)
        self.btn_cancel_op = QPushButton(t("dlg.usb_direct.cancel"))
        self.btn_cancel_op.setEnabled(False)
        self.btn_close = QPushButton(t("dlg.common.close"))
        progress_row.addWidget(self.lbl_op_status, 1)
        progress_row.addWidget(self.progress_bar)
        progress_row.addWidget(self.btn_cancel_op)
        progress_row.addWidget(self.btn_close)
        root.addLayout(progress_row)

        self._pn_entries = pn_entries
        self._populate_pn_editor_rows()

        self.btn_refresh.clicked.connect(lambda _checked=False: self.refresh_devices())
        self.btn_probe.clicked.connect(self._on_probe_clicked)
        self.btn_g5_dump.clicked.connect(self._on_g5_dump_clicked)
        self.btn_plc_status.clicked.connect(self._on_plc_status_clicked)
        self.btn_read_plc_ip.clicked.connect(self._on_read_plc_ip_clicked)
        self.btn_copy_ip_hmi.clicked.connect(self._on_copy_ip_hmi_clicked)
        self.btn_bind_winusb.clicked.connect(self._on_bind_winusb_clicked)
        self.btn_revert_driver.clicked.connect(self._on_revert_driver_clicked)
        self.tbl_devices.itemSelectionChanged.connect(self._sync_winusb_buttons)
        self.btn_disable_cn1.clicked.connect(self._on_disable_cn1_clicked)
        self.btn_restore_snapshot.clicked.connect(self._on_restore_snapshot_clicked)
        self.btn_compare_smc2.clicked.connect(self._on_compare_smc2_clicked)
        self.btn_torque_cap_30.clicked.connect(self._on_torque_cap_30_clicked)
        self.btn_restore_cn1_defaults.clicked.connect(self._on_restore_cn1_defaults_clicked)
        self.btn_clone_drive.clicked.connect(self._on_clone_drive_clicked)
        self.line_pn_filter.textChanged.connect(self._filter_pn_editor_rows)
        self.cbo_pn_category.currentIndexChanged.connect(self._filter_pn_editor_rows)
        self.btn_pn_read_all.clicked.connect(self._on_pn_read_all_clicked)
        self.btn_pn_write_edited.clicked.connect(self._on_pn_write_edited_clicked)
        self.btn_pn_save_eeprom.clicked.connect(self._on_pn_save_eeprom_clicked)
        self.btn_pn_apply_config.clicked.connect(self._on_pn_apply_config_clicked)
        self.btn_pn_factory_restore.clicked.connect(self._on_pn_factory_restore_clicked)
        self.btn_status_refresh.clicked.connect(self._on_status_refresh_clicked)
        self.chk_usb_jog_safety_ack.toggled.connect(self._on_usb_jog_safety_toggled)
        self.btn_usb_jog_rev.pressed.connect(lambda: self._on_usb_jog_pressed(-1))
        self.btn_usb_jog_rev.released.connect(self._on_usb_jog_released)
        self.btn_usb_jog_fwd.pressed.connect(lambda: self._on_usb_jog_pressed(1))
        self.btn_usb_jog_fwd.released.connect(self._on_usb_jog_released)
        self.btn_usb_jog_stop.clicked.connect(self._on_usb_jog_stop_clicked)
        self.btn_cancel_op.clicked.connect(self._on_cancel_op_clicked)
        self.chk_auto_refresh.toggled.connect(self._on_auto_refresh_toggled)
        self.chk_mock_bench.toggled.connect(self._on_mock_bench_toggled)
        self.chk_trace_log.toggled.connect(self._on_trace_log_toggled)
        self.btn_close.clicked.connect(self.close)
        self.tab_usb.currentChanged.connect(self._on_tab_changed)
        self.installEventFilter(self)
        self.btn_usb_jog_rev.installEventFilter(self)
        self.btn_usb_jog_fwd.installEventFilter(self)

        self.refresh_devices()
        self._sync_usb_jog_controls()
        if self.chk_mock_bench.isChecked():
            self.lbl_op_status.setText(t("dlg.usb_direct.mock_bench_hint"))

    def _selected_device(self) -> OmronUsbDevice | None:
        row = self.tbl_devices.currentRow()
        if 0 <= row < len(self._devices):
            return self._devices[row]
        return self._devices[0] if self._devices else None

    def _require_selected_device(self) -> OmronUsbDevice | None:
        dev = self._selected_device()
        if dev is None:
            self.txt_output.setPlainText(t("dlg.usb_direct.no_device"))
        return dev

    def retranslate(self, lang: str | None = None) -> None:
        """Update all dialog labels, tabs, table headers, and buttons for ``lang``."""
        self.setWindowTitle(t("dlg.usb_direct.title", lang=lang))
        self.lbl_info.setText(t("dlg.usb_direct.info_banner", lang=lang))
        self.chk_auto_refresh.setText(t("dlg.usb_direct.auto_refresh", lang=lang))
        self.chk_mock_bench.setText(t("dlg.usb_direct.mock_bench", lang=lang))
        self.chk_trace_log.setText(t("dlg.usb_direct.trace_log", lang=lang))
        self.tbl_devices.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_kind", lang=lang),
                t("dlg.usb_direct.col_vid_pid", lang=lang),
                t("dlg.usb_direct.col_device_name", lang=lang),
                t("dlg.usb_direct.col_driver", lang=lang),
                t("dlg.usb_direct.col_health", lang=lang),
                t("dlg.usb_direct.col_interface", lang=lang),
            ]
        )
        self.tab_usb.setTabText(0, t("dlg.usb_direct.tab_devices", lang=lang))
        self.tab_usb.setTabText(1, t("dlg.usb_direct.tab_pn_editor", lang=lang))
        self.tab_usb.setTabText(2, t("dlg.usb_direct.tab_status", lang=lang))
        self.tab_usb.setTabText(3, t("dlg.usb_direct.tab_jog", lang=lang))
        self.btn_refresh.setText(t("dlg.usb_direct.refresh", lang=lang))
        self.btn_probe.setText(t("dlg.usb_direct.probe", lang=lang))
        self.btn_g5_dump.setText(t("dlg.usb_direct.g5_dump", lang=lang))
        self.btn_plc_status.setText(t("dlg.usb_direct.plc_status", lang=lang))
        self.btn_read_plc_ip.setText(t("dlg.usb_direct.read_plc_ip", lang=lang))
        self.btn_copy_ip_hmi.setText(t("dlg.usb_direct.copy_ip_hmi", lang=lang))
        self.btn_bind_winusb.setText(t("dlg.usb_direct.bind_winusb", lang=lang))
        self.btn_revert_driver.setText(t("dlg.usb_direct.revert_driver", lang=lang))
        self.btn_disable_cn1.setText(t("dlg.usb_direct.disable_cn1", lang=lang))
        self.btn_restore_snapshot.setText(t("dlg.usb_direct.restore_snapshot", lang=lang))
        self.btn_compare_smc2.setText(t("dlg.usb_direct.compare_smc2", lang=lang))
        self.chk_widen_fe.setText(t("dlg.usb_direct.widen_fe", lang=lang))
        self.btn_torque_cap_30.setText(t("dlg.usb_direct.torque_cap_30", lang=lang))
        self.btn_restore_cn1_defaults.setText(t("dlg.usb_direct.restore_cn1_defaults", lang=lang))
        self.btn_clone_drive.setText(t("dlg.usb_direct.clone_drive", lang=lang))
        self.line_pn_filter.setPlaceholderText(t("dlg.usb_direct.pn_search", lang=lang))
        self.cbo_pn_category.setItemText(0, t("dlg.usb_direct.pn_all_categories", lang=lang))
        self.tbl_pn_editor.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_param", lang=lang),
                t("dlg.usb_direct.col_coe", lang=lang),
                t("dlg.usb_direct.col_desc", lang=lang),
                t("dlg.usb_direct.col_attr", lang=lang),
                t("dlg.usb_direct.col_current", lang=lang),
                t("dlg.usb_direct.col_new_val", lang=lang),
                t("dlg.usb_direct.col_unit", lang=lang),
                t("dlg.usb_direct.col_range", lang=lang),
            ]
        )
        self.btn_pn_read_all.setText(t("dlg.usb_direct.pn_read_all", lang=lang))
        self.btn_pn_write_edited.setText(t("dlg.usb_direct.pn_write_edited", lang=lang))
        self.btn_pn_save_eeprom.setText(t("dlg.usb_direct.pn_save_eeprom", lang=lang))
        self.btn_pn_apply_config.setText(t("dlg.usb_direct.pn_apply_config", lang=lang))
        self.btn_pn_factory_restore.setText(t("dlg.usb_direct.pn_factory_restore", lang=lang))
        self.btn_status_refresh.setText(t("dlg.usb_direct.status_refresh", lang=lang))
        self.tbl_alarm_history.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_slot", lang=lang),
                t("dlg.usb_direct.col_code", lang=lang),
                t("dlg.usb_direct.col_fault", lang=lang),
                t("dlg.usb_direct.col_action", lang=lang),
            ]
        )
        self.lbl_jog_gate_warning.setText(t("dlg.usb_direct.jog_warning", lang=lang))
        self.lbl_jog_speed.setText(t("dlg.usb_direct.jog_speed_lbl", lang=lang))
        self.lbl_jog_torque.setText(t("dlg.usb_direct.jog_torque_lbl", lang=lang))
        self.chk_usb_jog_safety_ack.setText(t("dlg.usb_direct.jog_safety_ack", lang=lang))
        self.btn_usb_jog_rev.setText(t("dlg.usb_direct.jog_rev", lang=lang))
        self.btn_usb_jog_fwd.setText(t("dlg.usb_direct.jog_fwd", lang=lang))
        self.btn_usb_jog_stop.setText(t("dlg.usb_direct.jog_stop", lang=lang))
        self.btn_cancel_op.setText(t("dlg.usb_direct.cancel", lang=lang))
        self.btn_close.setText(t("dlg.common.close", lang=lang))

    @contextmanager
    def _device_transport_ctx(self, dev: OmronUsbDevice) -> Iterator[UsbDirectTransport]:
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            yield tr
        finally:
            if tr is not None:
                tr.close()

    def _set_busy(self, busy: bool) -> None:
        for w in (
            self.btn_refresh,
            self.btn_probe,
            self.btn_g5_dump,
            self.btn_plc_status,
            self.btn_read_plc_ip,
            self.btn_disable_cn1,
            self.btn_restore_snapshot,
            self.btn_compare_smc2,
            self.btn_torque_cap_30,
            self.btn_restore_cn1_defaults,
            self.btn_clone_drive,
            self.chk_widen_fe,
            self.chk_mock_bench,
            self.chk_trace_log,
            self.btn_pn_read_all,
            self.btn_pn_write_edited,
            self.btn_pn_save_eeprom,
            self.btn_pn_apply_config,
            self.btn_pn_factory_restore,
            self.btn_status_refresh,
        ):
            w.setEnabled(not busy)
        if busy:
            self.btn_usb_jog_rev.setEnabled(False)
            self.btn_usb_jog_fwd.setEnabled(False)
            self.btn_bind_winusb.setEnabled(False)
            self.btn_revert_driver.setEnabled(False)
        else:
            self._sync_usb_jog_controls()
            self._sync_winusb_buttons()
        self.btn_copy_ip_hmi.setEnabled((not busy) and bool(self._last_recovered_plc_ip))
        self.btn_cancel_op.setEnabled(busy)
        self.progress_bar.setVisible(busy)
        if not busy:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)

    def _start_async_op(
        self,
        op_name: str,
        work_fn: Callable[[Callable[[int, int, str], None], Callable[[], bool]], Any],
        on_success: Callable[[Any], None],
    ) -> bool:
        if self._closing or not shiboken6.isValid(self):
            return False
        if self._worker is not None and self._worker.isRunning():
            return False
        self._op_use_mock = bool(self.chk_mock_bench.isChecked())
        self._on_op_success = on_success
        self._set_busy(True)
        self.progress_bar.setRange(0, 0)
        self.lbl_op_status.setText(t("dlg.usb_direct.op_running", op=op_name))

        worker = _UsbOperationThread(op_name, work_fn, parent=self)
        worker.progress.connect(self._on_worker_progress)
        worker.finished_result.connect(self._on_worker_finished)
        self._worker = worker
        worker.start()
        return True

    @Slot(int, int, str)
    def _on_worker_progress(self, current: int, total: int, label: str) -> None:
        if self._closing or not shiboken6.isValid(self):
            return
        if total > 0:
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(current, total))
            self.lbl_op_status.setText(f"{label} ({current}/{total})")
        elif label:
            self.lbl_op_status.setText(label)

    @Slot(dict)
    def _on_worker_finished(self, res: dict[str, Any]) -> None:
        on_success = self._on_op_success
        self._on_op_success = None
        self._worker = None
        if self._closing or not shiboken6.isValid(self):
            return
        self._set_busy(False)
        if res.get("cancelled"):
            msg = t("dlg.usb_direct.op_cancelled")
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)
            if self._pending_jog_stop:
                self._pending_jog_stop = False
                self._on_usb_jog_stop_clicked()
            return
        if not res.get("ok"):
            err = str(res.get("error", "USB operation failed."))
            op_name = str(res.get("op", "USB operation"))
            self.lbl_op_status.setText(f"{op_name}: {err}")
            self.txt_output.setPlainText(f"{op_name} failed: {err}")
            if self._pending_jog_stop:
                self._pending_jog_stop = False
                self._on_usb_jog_stop_clicked()
            return
        self.lbl_op_status.setText("")
        if on_success is not None:
            on_success(res.get("payload"))
        if self._pending_jog_stop:
            self._pending_jog_stop = False
            self._on_usb_jog_stop_clicked()

    @Slot()
    def _on_cancel_op_clicked(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_cancel()
            self.btn_cancel_op.setEnabled(False)
            self.lbl_op_status.setText("Cancelling...")

    def _effective_allow_writes(self, tr: UsbDirectTransport) -> bool:
        return self._allow_hardware_writes or (
            self._op_use_mock and isinstance(unwrap_usb_transport(tr), MockUsbTransport)
        )

    @property
    def trace_log_path(self) -> Path | None:
        return self._trace_logger.path if self._trace_logger is not None else None

    @Slot(bool)
    def _on_trace_log_toggled(self, checked: bool) -> None:
        if checked:
            path = make_usb_trace_path(writable_app_dir() / "logs")
            self._trace_logger = UsbTraceLogger(path)
            self.lbl_op_status.setText(t("dlg.usb_direct.trace_active", path=path.name))
        else:
            self._trace_logger = None
            self.lbl_op_status.setText(t("dlg.usb_direct.trace_off"))

    def _populate_pn_editor_rows(self) -> None:
        self.tbl_pn_editor.setRowCount(len(self._pn_entries))
        for row_idx, (code, spec) in enumerate(self._pn_entries):
            coe_txt = f"0x{spec.index:04X}:{spec.subindex:02X}"
            if spec.min_val is not None or spec.max_val is not None:
                rng = f"{spec.min_val if spec.min_val is not None else '-'}..{spec.max_val if spec.max_val is not None else '-'}"
            else:
                rng = "—"
            vals = (
                code,
                coe_txt,
                spec.name,
                spec.attribute,
                "",
                "",
                spec.unit or "—",
                rng,
            )
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, code)
                    item.setData(Qt.ItemDataRole.UserRole + 1, spec.category or "Other")
                if col != 5:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tbl_pn_editor.setItem(row_idx, col, item)
        self._filter_pn_editor_rows()

    @Slot()
    def _filter_pn_editor_rows(self) -> None:
        needle = self.line_pn_filter.text().strip().lower()
        cat = str(self.cbo_pn_category.currentData() or "")
        for row_idx in range(self.tbl_pn_editor.rowCount()):
            item0 = self.tbl_pn_editor.item(row_idx, 0)
            row_cat = str(item0.data(Qt.ItemDataRole.UserRole + 1) or "") if item0 else ""
            cat_ok = (not cat) or (row_cat == cat)
            if not cat_ok:
                self.tbl_pn_editor.setRowHidden(row_idx, True)
                continue
            if not needle:
                self.tbl_pn_editor.setRowHidden(row_idx, False)
                continue
            haystack = " ".join(
                (self.tbl_pn_editor.item(row_idx, c).text() if self.tbl_pn_editor.item(row_idx, c) else "")
                for c in (0, 1, 2)
            ).lower()
            self.tbl_pn_editor.setRowHidden(row_idx, needle not in haystack)

    @Slot()
    def _on_pn_read_all_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        codes = [code for code, _ in self._pn_entries]

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> Any:
            tr: UsbDirectTransport | None = None
            try:
                tr = self._open_device_transport(dev)
                return G5UsbDirectClient(tr).dump_parameters(
                    param_codes=codes,
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                )
            finally:
                if tr is not None:
                    tr.close()

        def _done(snap: Any) -> None:
            self.g5_snapshot_captured.emit(snap)
            for row_idx in range(self.tbl_pn_editor.rowCount()):
                item0 = self.tbl_pn_editor.item(row_idx, 0)
                code = str(item0.data(Qt.ItemDataRole.UserRole) or "") if item0 else ""
                if code in snap.parameters:
                    val = str(snap.parameters[code])
                    cur_item = self.tbl_pn_editor.item(row_idx, 4)
                    new_item = self.tbl_pn_editor.item(row_idx, 5)
                    if cur_item is not None:
                        cur_item.setText(val)
                    if new_item is not None:
                        new_item.setText(val)
            msg = f"Read {len(snap.parameters)} G5 parameters from {snap.drive_model}."
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        self._start_async_op("Read all G5 params", _work, _done)

    @Slot()
    def _on_pn_write_edited_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        updates: dict[str, int] = {}
        for row_idx in range(self.tbl_pn_editor.rowCount()):
            item0 = self.tbl_pn_editor.item(row_idx, 0)
            cur_item = self.tbl_pn_editor.item(row_idx, 4)
            new_item = self.tbl_pn_editor.item(row_idx, 5)
            if item0 is None or new_item is None:
                continue
            code = str(item0.data(Qt.ItemDataRole.UserRole) or "")
            new_txt = new_item.text().strip()
            cur_txt = cur_item.text().strip() if cur_item is not None else ""
            if not new_txt or new_txt == cur_txt:
                continue
            try:
                updates[code] = int(new_txt, 0)
            except ValueError:
                self.txt_output.setPlainText(f"Invalid integer value for {code}: '{new_txt}'")
                return
        if not updates:
            self.lbl_op_status.setText("No edited parameters to write.")
            return
        preview = ", ".join(f"{k}={v}" for k, v in list(updates.items())[:12])
        if len(updates) > 12:
            preview += f", ... (+{len(updates) - 12} more)"
        reply = QMessageBox.question(
            self,
            t("dlg.usb_direct.pn_write_edited"),
            t("dlg.usb_direct.pn_write_confirm", count=len(updates), preview=preview),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        def _work(
            progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
        ) -> list[tuple[str, int]]:
            with self._device_transport_ctx(dev) as tr:
                client = G5UsbDirectClient(tr, allow_hardware_writes=self._effective_allow_writes(tr))
                return client.write_parameters(
                    updates,
                    save_eeprom=False,
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                )

        def _done(written: list[tuple[str, int]]) -> None:
            written_map = dict(written)
            for row_idx in range(self.tbl_pn_editor.rowCount()):
                item0 = self.tbl_pn_editor.item(row_idx, 0)
                code = str(item0.data(Qt.ItemDataRole.UserRole) or "") if item0 else ""
                if code in written_map:
                    val_str = str(written_map[code])
                    if self.tbl_pn_editor.item(row_idx, 4) is not None:
                        self.tbl_pn_editor.item(row_idx, 4).setText(val_str)
                    if self.tbl_pn_editor.item(row_idx, 5) is not None:
                        self.tbl_pn_editor.item(row_idx, 5).setText(val_str)
            msg = f"Wrote {len(written)} G5 parameter(s): {', '.join(f'{c}={v}' for c, v in written)}"
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        self._start_async_op("Write edited G5 params", _work, _done)

    @Slot()
    def _on_pn_save_eeprom_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        reply = QMessageBox.question(
            self,
            t("dlg.usb_direct.pn_save_eeprom"),
            t("dlg.usb_direct.pn_save_eeprom_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> str:
            if cancel_check():
                raise UsbOperationCancelledError("EEPROM save cancelled.")
            with self._device_transport_ctx(dev) as tr:
                client = G5UsbDirectClient(tr, allow_hardware_writes=self._effective_allow_writes(tr))
                progress_cb(1, 1, "1010:01")
                client.save_eeprom()
                return "Saved G5 parameters to EEPROM (1010:01)."

        def _done(msg: str) -> None:
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        self._start_async_op("Save EEPROM", _work, _done)

    @Slot()
    def _on_pn_apply_config_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        reply = QMessageBox.question(
            self,
            t("dlg.usb_direct.pn_apply_config"),
            t("dlg.usb_direct.pn_apply_config_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> str:
            if cancel_check():
                raise UsbOperationCancelledError("Apply Config cancelled.")
            with self._device_transport_ctx(dev) as tr:
                client = G5UsbDirectClient(tr, allow_hardware_writes=self._effective_allow_writes(tr))
                progress_cb(1, 1, "4100:00")
                client.apply_config()
                return "Applied Attribute C Config (4100:00). Cycle power if prompted."

        def _done(msg: str) -> None:
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        self._start_async_op("Apply Config", _work, _done)

    @Slot()
    def _on_pn_factory_restore_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        reply = QMessageBox.warning(
            self,
            t("dlg.usb_direct.pn_factory_restore"),
            t("dlg.usb_direct.pn_factory_confirm"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        typed, ok = QInputDialog.getText(
            self,
            t("dlg.usb_direct.pn_factory_restore"),
            t("dlg.usb_direct.pn_factory_type_confirm"),
        )
        if not ok or typed.strip() != "RESTORE":
            self.lbl_op_status.setText("Factory restore cancelled.")
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> str:
            if cancel_check():
                raise UsbOperationCancelledError("Factory restore cancelled.")
            with self._device_transport_ctx(dev) as tr:
                client = G5UsbDirectClient(tr, allow_hardware_writes=self._effective_allow_writes(tr))
                progress_cb(1, 1, "1011:01")
                client.restore_factory_defaults(save_eeprom=True)
                return f"Factory defaults restored (1011:01) & saved to EEPROM. {t('dlg.usb_direct.cn1_power_cycle')}"

        def _done(msg: str) -> None:
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        self._start_async_op("Factory Restore", _work, _done)

    @Slot()
    def _on_status_refresh_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> Any:
            if cancel_check():
                raise UsbOperationCancelledError("G5 status read cancelled.")
            tr: UsbDirectTransport | None = None
            try:
                tr = self._open_device_transport(dev)
                progress_cb(1, 1, "Read G5 Status & Alarms")
                return G5UsbDirectClient(tr).read_live_status()
            finally:
                if tr is not None:
                    tr.close()

        def _done(st: Any) -> None:
            info = st.info
            self.lbl_g5_identity.setText(
                f"{info.model} | FW: {info.firmware} | Unit Ver: {info.unit_version} | Serial: 0x{info.serial_number:08X}"
            )
            if info.active_alarm_code:
                fault_msg = f"[{st.active_alarm_code_str}] {st.active_alarm_name}"
                if st.active_alarm_action:
                    fault_msg += f" — {st.active_alarm_action}"
                self.lbl_g5_fault_banner.setText(fault_msg)
                self.lbl_g5_fault_banner.setStyleSheet(
                    "padding: 6px 10px; border-radius: 4px; background: #7f1d1d; color: #fecaca; font-weight: 700;"
                )
            else:
                self.lbl_g5_fault_banner.setText(t("dlg.usb_direct.status_normal"))
                self.lbl_g5_fault_banner.setStyleSheet(
                    "padding: 6px 10px; border-radius: 4px; background: #064e3b; color: #6ee7b7; font-weight: 600;"
                )

            flags = ", ".join(st.statusword1.active_flags()) or "None"
            self.lbl_g5_cia402.setText(
                f"CiA 402 (6041h=0x{st.cia402.raw:04X}): {st.cia402.state_name} | "
                f"Statusword 1 (4000h=0x{st.statusword1.raw:04X}): {flags}"
            )
            di = st.digital_inputs
            sto_txt = "STO ACTIVE (SF1/SF2 Open)" if di.sto_active else "STO OK (SF1+SF2 Closed)"
            self.lbl_g5_sto_io.setText(
                f"CN8 STO: {sto_txt} (SF1={int(di.sf1)}, SF2={int(di.sf2)}, EDM={int(di.edm)}) | "
                f"CN1: POT={int(di.pot_in)}, NOT={int(di.not_in)}, HOME={int(di.home_dec)}, STOP={int(di.stop_in)}, BKIR={int(di.bkir)}"
            )
            hist = st.alarm_history
            self.tbl_alarm_history.setRowCount(len(hist))
            for r, entry in enumerate(hist):
                vals = (
                    str(entry["slot"]),
                    str(entry.get("code_str", f"0x{entry['code']:04X}")),
                    str(entry["name"]),
                    str(entry.get("action", "")),
                )
                for c, txt in enumerate(vals):
                    self.tbl_alarm_history.setItem(r, c, QTableWidgetItem(txt))
            self.lbl_op_status.setText(f"G5 status updated ({len(hist)} history entries).")

        self._start_async_op("Read G5 Status & Alarms", _work, _done)

    @staticmethod
    def _device_signature(devices: list[OmronUsbDevice]) -> list[tuple[Any, ...]]:
        return [
            (
                d.vid,
                d.pid,
                d.instance_id,
                d.driver_service,
                d.problem_code,
                d.interface_path,
                d.ready,
            )
            for d in devices
        ]

    @Slot()
    def refresh_devices(self, *, silent: bool = False) -> None:
        """Re-enumerate connected Omron ``VID_0590`` USB devices."""
        devices = (
            list(self._mock_bench.devices())
            if self.chk_mock_bench.isChecked()
            else list(self._enumerator())
        )
        sig = self._device_signature(devices)
        if silent and self._last_device_sig == sig:
            return
        self._last_device_sig = sig

        prev_selected = self._selected_device()
        prev_instance_id = prev_selected.instance_id if prev_selected is not None else ""

        self._devices = devices
        self.tbl_devices.setRowCount(len(self._devices))
        restored_row = 0
        for row, dev in enumerate(self._devices):
            if prev_instance_id and dev.instance_id == prev_instance_id:
                restored_row = row
            health_txt = "READY" if dev.ready else "ISSUE"
            vals = (
                dev.device_kind,
                f"0x{dev.vid:04X}:0x{dev.pid:04X}",
                dev.friendly_name,
                dev.driver_service or "<none>",
                health_txt,
                dev.interface_path or dev.instance_id,
            )
            for col, text in enumerate(vals):
                item = QTableWidgetItem(text)
                if col == 4:
                    item.setForeground(QColor("#6ee7b7" if dev.ready else "#fca5a5"))
                self.tbl_devices.setItem(row, col, item)
        if not self._devices:
            if not silent or not self.txt_output.toPlainText().strip():
                self.txt_output.setPlainText("No Omron (VID_0590) USB devices detected.")
        else:
            self.tbl_devices.selectRow(restored_row)
            if not silent or not self.txt_output.toPlainText().strip():
                self.txt_output.setPlainText(
                    "\n".join(f"{d.friendly_name}: {d.health_note}" for d in self._devices)
                )
        if silent:
            self.lbl_op_status.setText(
                t("dlg.usb_direct.hotplug_detected", count=len(self._devices))
            )
        self._sync_winusb_buttons()

    def _sync_winusb_buttons(self) -> None:
        busy = self._worker is not None and self._worker.isRunning()
        dev = self._selected_device()
        is_mock = self.chk_mock_bench.isChecked()
        allow_bind = (not busy) and (not is_mock) and dev is not None and needs_winusb(dev)
        allow_revert = (not busy) and (not is_mock) and dev is not None and can_revert_driver(dev)
        self.btn_bind_winusb.setEnabled(allow_bind)
        self.btn_revert_driver.setEnabled(allow_revert)
        if allow_bind and dev is not None and is_hvci_blocked(dev):
            self.btn_bind_winusb.setStyleSheet(
                "background: #92400e; color: #fef3c7; font-weight: 700; border: 1px solid #f59e0b;"
            )
            self.btn_bind_winusb.setToolTip(
                f"Code {dev.problem_code}: Click to bind Microsoft inbox WinUSB.sys via elevated libwdi."
            )
        else:
            self.btn_bind_winusb.setStyleSheet("")
            self.btn_bind_winusb.setToolTip("")

    @Slot()
    def _on_bind_winusb_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None or self.chk_mock_bench.isChecked():
            return
        reply = QMessageBox.question(
            self,
            t("dlg.usb_direct.bind_winusb"),
            t(
                "dlg.usb_direct.bind_winusb_confirm",
                name=dev.friendly_name,
                vid=f"0x{dev.vid:04X}",
                pid=f"0x{dev.pid:04X}",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        def _work(
            progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
        ) -> WinUsbInstallResult:
            if cancel_check():
                raise UsbOperationCancelledError("WinUSB bind cancelled.")
            progress_cb(0, 0, t("dlg.usb_direct.bind_winusb"))
            return bind_winusb(dev)

        def _done(res: WinUsbInstallResult) -> None:
            self.txt_output.setPlainText(f"{res.message}\nLog: {res.log_path}")
            self.lbl_op_status.setText(res.message)
            self.refresh_devices()

        self._start_async_op("Bind WinUSB", _work, _done)

    @Slot()
    def _on_revert_driver_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None or self.chk_mock_bench.isChecked():
            return
        reply = QMessageBox.question(
            self,
            t("dlg.usb_direct.revert_driver"),
            t(
                "dlg.usb_direct.revert_driver_confirm",
                name=dev.friendly_name,
                vid=f"0x{dev.vid:04X}",
                pid=f"0x{dev.pid:04X}",
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        def _work(
            progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
        ) -> WinUsbInstallResult:
            if cancel_check():
                raise UsbOperationCancelledError("Driver revert cancelled.")
            progress_cb(0, 0, t("dlg.usb_direct.revert_driver"))
            return revert_driver(dev)

        def _done(res: WinUsbInstallResult) -> None:
            self.txt_output.setPlainText(f"{res.message}\nLog: {res.log_path}")
            self.lbl_op_status.setText(res.message)
            self.refresh_devices()

        self._start_async_op("Revert USB Driver", _work, _done)

    @Slot()
    def _on_hotplug_tick(self) -> None:
        if (
            not self.isVisible()
            or not self.chk_auto_refresh.isChecked()
            or self.chk_mock_bench.isChecked()
        ):
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self.refresh_devices(silent=True)

    @Slot(bool)
    def _on_mock_bench_toggled(self, checked: bool) -> None:
        self._op_use_mock = bool(checked)
        self._last_device_sig = None
        self.refresh_devices()
        self._sync_usb_jog_controls()
        self.lbl_op_status.setText(t("dlg.usb_direct.mock_bench_hint") if checked else "")

    def _is_usb_jog_transport_unlocked(self) -> bool:
        return self.chk_mock_bench.isChecked() or (
            self._allow_hardware_writes and self._hardware_trace_verified
        )

    def _sync_usb_jog_controls(self) -> None:
        unlocked = self._is_usb_jog_transport_unlocked()
        can_jog = unlocked and self.chk_usb_jog_safety_ack.isChecked()
        self.btn_usb_jog_rev.setEnabled(can_jog)
        self.btn_usb_jog_fwd.setEnabled(can_jog)
        self.btn_usb_jog_stop.setEnabled(unlocked)

    @Slot(bool)
    def _on_usb_jog_safety_toggled(self, checked: bool) -> None:
        if not checked and self._jog_active:
            self._on_usb_jog_stop_clicked()
        self._sync_usb_jog_controls()

    def _on_usb_jog_pressed(self, direction: int) -> None:
        if not self._is_usb_jog_transport_unlocked() or not self.chk_usb_jog_safety_ack.isChecked():
            return
        dev = self._require_selected_device()
        if dev is None:
            return
        rpm = float(self.spin_usb_jog_rpm.value())
        torque = float(self.spin_usb_jog_torque.value())
        use_mock = self.chk_mock_bench.isChecked()

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> dict[str, Any]:
            if cancel_check():
                raise UsbOperationCancelledError("USB bench jog cancelled.")
            tr: UsbDirectTransport | None = None
            try:
                tr = self._open_device_transport(dev)
                is_mock_tr = use_mock and isinstance(unwrap_usb_transport(tr), MockUsbTransport)
                client = G5UsbDirectClient(
                    tr,
                    allow_hardware_writes=self._allow_hardware_writes or is_mock_tr,
                )
                progress_cb(1, 1, f"USB Jog {'FWD' if direction > 0 else 'REV'} ({rpm:.0f} RPM)")
                return client.bench_test_jog(
                    direction,
                    speed_rpm=rpm,
                    torque_limit_pct=torque,
                    hardware_trace_verified=self._hardware_trace_verified or is_mock_tr,
                )
            finally:
                if tr is not None:
                    tr.close()

        def _done(res: dict[str, Any]) -> None:
            msg = (
                f"USB Bench Jog dir={res['direction']} @ {res['speed_rpm']} RPM "
                f"(torque cap {res['torque_limit_pct']:.1f}%)."
            )
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        if self._start_async_op("USB Bench Jog", _work, _done):
            self._jog_active = True

    @Slot()
    def _on_usb_jog_released(self) -> None:
        if not self._jog_active:
            return
        if self._worker is not None and self._worker.isRunning():
            self._pending_jog_stop = True
            return
        self._on_usb_jog_stop_clicked()

    @Slot()
    def _on_usb_jog_stop_clicked(self) -> None:
        self._jog_active = False
        if self._worker is not None and self._worker.isRunning():
            self._pending_jog_stop = True
            return
        dev = self._selected_device()
        if dev is None:
            return
        use_mock = self.chk_mock_bench.isChecked()

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> dict[str, Any]:
            del cancel_check
            tr: UsbDirectTransport | None = None
            try:
                tr = self._open_device_transport(dev)
                is_mock_tr = use_mock and isinstance(unwrap_usb_transport(tr), MockUsbTransport)
                client = G5UsbDirectClient(
                    tr,
                    allow_hardware_writes=self._allow_hardware_writes or is_mock_tr,
                )
                progress_cb(1, 1, "USB Bench Jog STOP")
                return client.bench_test_jog_stop(
                    hardware_trace_verified=self._hardware_trace_verified or is_mock_tr,
                )
            finally:
                if tr is not None:
                    tr.close()

        def _done(_res: dict[str, Any]) -> None:
            msg = "USB Bench Jog stopped."
            self.lbl_op_status.setText(msg)
            self.txt_output.setPlainText(msg)

        self._start_async_op("USB Bench Jog Stop", _work, _done)

    @Slot(bool)
    def _on_auto_refresh_toggled(self, checked: bool) -> None:
        if checked and self.isVisible():
            self._hotplug_timer.start()
        else:
            self._hotplug_timer.stop()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.chk_auto_refresh.isChecked():
            self._hotplug_timer.start()

    @Slot(int)
    def _on_tab_changed(self, _index: int) -> None:
        if self._jog_active:
            self._on_usb_jog_stop_clicked()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if self._jog_active:
            etype = event.type()
            if watched is self and etype in (
                QEvent.Type.WindowDeactivate,
                QEvent.Type.FocusOut,
                QEvent.Type.Hide,
            ):
                self._on_usb_jog_released()
            elif watched in (self.btn_usb_jog_rev, self.btn_usb_jog_fwd) and etype in (
                QEvent.Type.FocusOut,
                QEvent.Type.Leave,
                QEvent.Type.Hide,
            ):
                self._on_usb_jog_released()
        return super().eventFilter(watched, event)

    def _send_sync_jog_stop(self) -> None:
        self._jog_active = False
        self._pending_jog_stop = False
        dev = self._selected_device()
        if dev is None:
            return
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            is_mock_tr = self._op_use_mock and isinstance(unwrap_usb_transport(tr), MockUsbTransport)
            client = G5UsbDirectClient(
                tr,
                allow_hardware_writes=self._allow_hardware_writes or is_mock_tr,
            )
            client.bench_test_jog_stop(
                hardware_trace_verified=self._hardware_trace_verified or is_mock_tr,
            )
        except Exception as exc:
            log.debug("USB bench jog stop call ignored: %s", exc)
        finally:
            if tr is not None:
                try:
                    tr.close()
                except Exception as close_exc:
                    log.debug("USB bench jog stop transport close ignored: %s", close_exc)

    def hideEvent(self, event: QHideEvent) -> None:
        self._hotplug_timer.stop()
        if not self._closing and self._jog_active:
            self._on_usb_jog_stop_clicked()
        super().hideEvent(event)

    def _on_hotplug_native_refresh(self) -> None:
        if (
            not self._closing
            and shiboken6.isValid(self)
            and self.isVisible()
            and (self._worker is None or not self._worker.isRunning())
        ):
            self.refresh_devices(silent=True)

    def nativeEvent(self, eventType: Any, message: Any) -> tuple[bool, int]:
        if sys.platform == "win32" and self.chk_auto_refresh.isChecked():
            try:
                import ctypes.wintypes

                msg = ctypes.wintypes.MSG.from_address(int(message))
                WM_DEVICECHANGE = 0x0219
                DBT_DEVNODES_CHANGED = 0x0007
                DBT_DEVICEARRIVAL = 0x8000
                DBT_DEVICEREMOVECOMPLETE = 0x8004
                if msg.message == WM_DEVICECHANGE and msg.wParam in (
                    DBT_DEVNODES_CHANGED,
                    DBT_DEVICEARRIVAL,
                    DBT_DEVICEREMOVECOMPLETE,
                ):
                    QTimer.singleShot(150, self, self._on_hotplug_native_refresh)
            except Exception as exc:
                log.debug("WM_DEVICECHANGE nativeEvent parse ignored: %s", exc)
        return super().nativeEvent(eventType, message)

    def _create_device_transport(self, dev: OmronUsbDevice) -> UsbDirectTransport:
        if self._op_use_mock:
            tr: UsbDirectTransport = self._mock_bench.create_transport("mock")
        else:
            backend, _ = resolve_usb_backend_and_target(dev)
            tr = self._transport_factory(backend)
        if self._trace_logger is not None:
            return TracingUsbTransport(tr, self._trace_logger)
        return tr

    def _open_device_transport(self, dev: OmronUsbDevice) -> UsbDirectTransport:
        tr = self._create_device_transport(dev)
        _, target = resolve_usb_backend_and_target(dev)
        tr.open(target, timeout=2.0)
        return tr

    @Slot()
    def _on_probe_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> dict[str, Any]:
            if cancel_check():
                raise UsbOperationCancelledError("USB probe cancelled.")
            progress_cb(1, 1, dev.friendly_name)
            tr = self._create_device_transport(dev)
            return probe_usb_device(dev, tr)

        def _done(info: dict[str, Any]) -> None:
            self.txt_output.setPlainText("\n".join(f"{k}: {v}" for k, v in info.items()))

        self._start_async_op("Bench Probe", _work, _done)

    @Slot()
    def _on_g5_dump_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> Any:
            with self._device_transport_ctx(dev) as tr:
                return G5UsbDirectClient(tr).dump_parameters(
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                )

        def _done(snap: Any) -> None:
            self.g5_snapshot_captured.emit(snap)
            out_path, _ = QFileDialog.getSaveFileName(
                self,
                "Save G5 USB Snapshot",
                "g5_usb_snapshot.json",
                "JSON Files (*.json)",
            )
            if out_path:
                save_drive_snapshot(snap, Path(out_path))
                self.txt_output.setPlainText(
                    f"Captured {len(snap.parameters)} G5 parameters from {snap.drive_model} -> {out_path}"
                )
            else:
                self.txt_output.setPlainText(
                    f"Captured {len(snap.parameters)} G5 parameters from {snap.drive_model}."
                )

        self._start_async_op("G5 USB dump", _work, _done)

    @Slot()
    def _on_plc_status_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> tuple[Any, Any]:
            tr: UsbDirectTransport | None = None
            try:
                if cancel_check():
                    raise UsbOperationCancelledError("PLC USB status cancelled.")
                tr = self._open_device_transport(dev)
                plc = PlcUsbDirectClient(tr)
                progress_cb(1, 2, "FINS 0601")
                st = plc.read_cpu_status()
                if cancel_check():
                    raise UsbOperationCancelledError("PLC USB status cancelled.")
                progress_cb(2, 2, "FINS 0701")
                clk = plc.read_clock()
                return st, clk
            finally:
                if tr is not None:
                    tr.close()

        def _done(payload: tuple[Any, Any]) -> None:
            st, clk = payload
            self.txt_output.setPlainText(
                f"PLC Status: {st.status_name} | Mode: {st.mode_name}\n"
                f"Fatal Flags: 0x{st.fatal_error_flags:04X} | Non-Fatal: 0x{st.non_fatal_error_flags:04X}\n"
                f"PLC Clock: {clk.iso_string()}"
            )

        self._start_async_op("PLC USB status", _work, _done)

    @Slot()
    def _on_read_plc_ip_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> Any:
            if cancel_check():
                raise UsbOperationCancelledError("PLC IP read cancelled.")
            tr: UsbDirectTransport | None = None
            try:
                tr = self._open_device_transport(dev)
                progress_cb(1, 1, "FINS 0502")
                return PlcUsbDirectClient(tr).read_ethernet_ip_config()
            finally:
                if tr is not None:
                    tr.close()

        def _done(cfg: Any) -> None:
            self._last_recovered_plc_ip = str(cfg.ip_address)
            self.btn_copy_ip_hmi.setEnabled(True)
            msg = (
                f"PLC EtherNet/IP: {cfg.ip_address}\n"
                f"Subnet Mask: {cfg.subnet_mask}\n"
                f"Gateway: {cfg.gateway}"
            )
            self.lbl_op_status.setText(f"Recovered PLC IP: {cfg.ip_address}")
            self.txt_output.setPlainText(msg)

        self._start_async_op("Recover PLC IP", _work, _done)

    def set_ip_copy_result(self, ok: bool, message: str) -> None:
        """Record the host HMI's acceptance or refusal of a recovered PLC IP."""
        self._last_ip_copy_result = (bool(ok), str(message))

    @Slot()
    def _on_copy_ip_hmi_clicked(self) -> None:
        if not self._last_recovered_plc_ip:
            return
        self._last_ip_copy_result = None
        self.plc_ip_recovered.emit(self._last_recovered_plc_ip)
        if self._last_ip_copy_result is None:
            msg = t("dlg.usb_direct.ip_copied", ip=self._last_recovered_plc_ip)
        else:
            _ok, msg = self._last_ip_copy_result
        self.lbl_op_status.setText(msg)
        self.txt_output.setPlainText(msg)

    @staticmethod
    def _timestamped_backup_path(prefix: str) -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
        return writable_app_dir() / "logs" / f"{prefix}_{stamp}.json"

    @Slot()
    def _on_disable_cn1_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        reply = QMessageBox.warning(
            self,
            t("dlg.usb_direct.cn1_confirm_title"),
            t("dlg.usb_direct.cn1_confirm_body"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        widen_fe = self.chk_widen_fe.isChecked()
        use_mock_dry_run = self.chk_mock_bench.isChecked() and not self._allow_hardware_writes
        backup_path = self._timestamped_backup_path("g5_cn1_pre_backup")

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> dict[str, Any]:
            with self._device_transport_ctx(dev) as tr:
                client = G5UsbDirectClient(tr, allow_hardware_writes=self._allow_hardware_writes)
                return client.apply_no_cn1_preset(
                    widen_following_error=widen_fe,
                    backup_path=backup_path,
                    dry_run=use_mock_dry_run,
                    progress_cb=progress_cb,
                    cancel_check=cancel_check,
                )

        def _done(res: dict[str, Any]) -> None:
            self.g5_snapshot_captured.emit(res["backup_snapshot"])
            if res.get("dry_run"):
                planned = res.get("planned_writes", [])
                lines = [
                    f"[MOCK BENCH DRY-RUN] {res['drive_model']} — {len(planned)} planned writes:",
                    *(f"  {code} <- {val} ({desc})" for code, val, desc in planned),
                    f"Backup saved: {res['backup_path']}",
                    *res.get("safety_reminders", []),
                ]
            else:
                lines = [
                    f"CN1 I/O disabled on {res['drive_model']} ({len(res['written'])} writes).",
                    f"Backup saved: {res['backup_path']}",
                    t("dlg.usb_direct.cn1_power_cycle"),
                ]
            self.txt_output.setPlainText("\n".join(lines))

        self._start_async_op("CN1 disable", _work, _done)

    def _run_preset_action(
        self,
        *,
        op_name: str,
        confirm_title: str,
        confirm_body: str,
        backup_filename: str,
        apply_fn: Callable[[G5UsbDirectClient, Path, bool, Callable[[int, int, str], None], Callable[[], bool]], dict[str, Any]],
        applied_label: str,
    ) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        reply = QMessageBox.warning(
            self,
            confirm_title,
            confirm_body,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        use_mock_dry_run = self.chk_mock_bench.isChecked() and not self._allow_hardware_writes
        backup_path = self._timestamped_backup_path(backup_filename)

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> dict[str, Any]:
            with self._device_transport_ctx(dev) as tr:
                client = G5UsbDirectClient(tr, allow_hardware_writes=self._allow_hardware_writes)
                return apply_fn(client, backup_path, use_mock_dry_run, progress_cb, cancel_check)

        def _done(res: dict[str, Any]) -> None:
            self.g5_snapshot_captured.emit(res["backup_snapshot"])
            if res.get("dry_run"):
                planned = res.get("planned_writes", [])
                lines = [
                    f"[MOCK BENCH DRY-RUN] {res['drive_model']} — {len(planned)} planned writes:",
                    *(f"  {code} <- {val} ({desc})" for code, val, desc in planned),
                    f"Backup saved: {res['backup_path']}",
                    *res.get("safety_reminders", []),
                ]
            else:
                lines = [
                    f"{applied_label} on {res['drive_model']} ({len(res['written'])} writes).",
                    f"Backup saved: {res['backup_path']}",
                    *res.get("safety_reminders", []),
                ]
            self.txt_output.setPlainText("\n".join(lines))

        self._start_async_op(op_name, _work, _done)

    @Slot()
    def _on_torque_cap_30_clicked(self) -> None:
        self._run_preset_action(
            op_name="Torque cap 30%",
            confirm_title=t("dlg.usb_direct.torque_cap_30"),
            confirm_body=t("dlg.usb_direct.torque_cap_confirm_body"),
            backup_filename="g5_torque_cap_pre_backup",
            apply_fn=lambda client, bp, dry, pcb, cchk: client.apply_torque_cap_preset(
                limit_percent=30.0,
                backup_path=bp,
                dry_run=dry,
                progress_cb=pcb,
                cancel_check=cchk,
            ),
            applied_label="Safe 30% torque cap applied",
        )

    @Slot()
    def _on_restore_cn1_defaults_clicked(self) -> None:
        self._run_preset_action(
            op_name="Restore factory CN1",
            confirm_title=t("dlg.usb_direct.restore_cn1_defaults"),
            confirm_body=t("dlg.usb_direct.restore_cn1_confirm_body"),
            backup_filename="g5_factory_cn1_pre_backup",
            apply_fn=lambda client, bp, dry, pcb, cchk: client.apply_factory_cn1_preset(
                backup_path=bp,
                dry_run=dry,
                progress_cb=pcb,
                cancel_check=cchk,
            ),
            applied_label="Factory CN1 I/O defaults restored",
        )

    def _read_current_snapshot_for_diff(
        self,
        dev: OmronUsbDevice,
        target_snap: DriveSnapshot,
        progress_cb: Callable[[int, int, str], None],
        cancel_check: Callable[[], bool],
    ) -> DriveSnapshot:
        codes = list(target_snap.parameters.keys())
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            client = G5UsbDirectClient(tr)
            if cancel_check():
                raise UsbOperationCancelledError("G5 parameter read cancelled.")
            info = client.read_drive_info()
            params: dict[str, str] = {}
            total = len(codes)
            for idx, code in enumerate(codes, start=1):
                if cancel_check():
                    raise UsbOperationCancelledError("G5 parameter read cancelled.")
                try:
                    params[code] = str(client.read_parameter(code))
                except ValueError as exc:
                    log.debug("Skipping unreadable G5 parameter %s during target read: %s", code, exc)
                progress_cb(idx, total, code)
            return DriveSnapshot(
                source="usb_direct",
                project_name="Current Drive (USB)",
                drive_model=info.model,
                firmware=info.firmware,
                node_address=max(1, target_snap.node_address or 1),
                parameters=params,
            )
        finally:
            if tr is not None:
                tr.close()

    def _show_diff_dialog(
        self,
        current_snap: DriveSnapshot,
        target_snap: DriveSnapshot,
        *,
        target_label: str,
        confirm_restore: bool,
    ) -> bool:
        dlg = UsbSnapshotDiffDialog(
            current_snap,
            target_snap,
            target_label=target_label,
            confirm_restore=confirm_restore,
            parent=self,
        )
        return dlg.exec() == QDialog.DialogCode.Accepted

    @Slot()
    def _on_compare_smc2_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        in_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select G5 Snapshot / .smc2",
            "",
            "Drive Snapshots (*.json *.smc2);;JSON Files (*.json);;Sysmac Projects (*.smc2)",
        )
        if not in_path:
            return
        snap_path = Path(in_path)
        try:
            target_snap = load_drive_snapshot(snap_path)
        except Exception as exc:
            self.txt_output.setPlainText(f"Failed to load {snap_path.name}: {exc}")
            return

        def _work(progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]) -> DriveSnapshot:
            return self._read_current_snapshot_for_diff(dev, target_snap, progress_cb, cancel_check)

        def _done(current_snap: DriveSnapshot) -> None:
            rows = diff_drive_snapshots(current_snap, target_snap)
            summary = summarize_snapshot_diff(rows)
            self.txt_output.setPlainText(
                t(
                    "dlg.usb_direct.diff_summary",
                    target=snap_path.name,
                    changed=summary["changed"],
                    added=summary["added"],
                    removed=summary["removed"],
                    match=summary["match"],
                )
            )
            self._show_diff_dialog(
                current_snap,
                target_snap,
                target_label=snap_path.name,
                confirm_restore=False,
            )

        self._start_async_op("Compare G5 snapshot", _work, _done)

    @Slot()
    def _on_restore_snapshot_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        in_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select G5 Snapshot / .smc2",
            "",
            "Drive Snapshots (*.json *.smc2);;JSON Files (*.json);;Sysmac Projects (*.smc2)",
        )
        if not in_path:
            return
        snap_path = Path(in_path)
        try:
            snap = load_drive_snapshot(snap_path)
        except Exception as exc:
            self.txt_output.setPlainText(f"Failed to load {snap_path.name}: {exc}")
            return
        use_mock_bench = self.chk_mock_bench.isChecked()

        def _read_current(
            progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
        ) -> DriveSnapshot:
            return self._read_current_snapshot_for_diff(dev, snap, progress_cb, cancel_check)

        def _after_read(current_snap: DriveSnapshot) -> None:
            if not self._show_diff_dialog(
                current_snap,
                snap,
                target_label=snap_path.name,
                confirm_restore=True,
            ):
                return

            def _work(
                progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
            ) -> list[str]:
                tr: UsbDirectTransport | None = None
                try:
                    tr = self._open_device_transport(dev)
                    allow_writes = self._allow_hardware_writes or (
                        use_mock_bench and isinstance(unwrap_usb_transport(tr), MockUsbTransport)
                    )
                    client = G5UsbDirectClient(tr, allow_hardware_writes=allow_writes)
                    return client.restore_snapshot(
                        snap,
                        save_eeprom=True,
                        progress_cb=progress_cb,
                        cancel_check=cancel_check,
                    )
                finally:
                    if tr is not None:
                        tr.close()

            def _done(restored: list[str]) -> None:
                lines = [
                    f"Restored {len(restored)} G5 parameters from {snap_path.name}.",
                    t("dlg.usb_direct.cn1_power_cycle"),
                ]
                self.txt_output.setPlainText("\n".join(lines))

            self._start_async_op("G5 snapshot restore", _work, _done)

        self._start_async_op("Read current G5 parameters", _read_current, _after_read)

    @Slot()
    def _on_clone_drive_clicked(self) -> None:
        dev = self._require_selected_device()
        if dev is None:
            return
        in_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Source Drive 1 Snapshot / .smc2",
            "",
            "Drive Snapshots (*.json *.smc2);;JSON Files (*.json);;Sysmac Projects (*.smc2)",
        )
        if not in_path:
            return
        snap_path = Path(in_path)
        try:
            source_snap = load_drive_snapshot(snap_path)
        except Exception as exc:
            self.txt_output.setPlainText(f"Failed to load {snap_path.name}: {exc}")
            return

        sanitized_snap, stripped = sanitize_snapshot_for_clone(source_snap)
        use_mock_dry_run = self.chk_mock_bench.isChecked() and not self._allow_hardware_writes
        backup_path = self._timestamped_backup_path("g5_clone_target_backup")

        def _read_target(
            progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
        ) -> DriveSnapshot:
            return self._read_current_snapshot_for_diff(dev, sanitized_snap, progress_cb, cancel_check)

        def _after_read(current_snap: DriveSnapshot) -> None:
            if not self._show_diff_dialog(
                current_snap,
                sanitized_snap,
                target_label=f"Clone {snap_path.name}",
                confirm_restore=True,
            ):
                return

            def _work(
                progress_cb: Callable[[int, int, str], None], cancel_check: Callable[[], bool]
            ) -> dict[str, Any]:
                with self._device_transport_ctx(dev) as tr:
                    client = G5UsbDirectClient(tr, allow_hardware_writes=self._effective_allow_writes(tr))
                    return client.clone_from_snapshot(
                        source_snap,
                        target_backup_path=backup_path,
                        save_eeprom=True,
                        dry_run=use_mock_dry_run,
                        progress_cb=progress_cb,
                        cancel_check=cancel_check,
                    )

            def _done(res: dict[str, Any]) -> None:
                self.g5_snapshot_captured.emit(res["backup_snapshot"])
                if res.get("dry_run"):
                    planned = res.get("planned_keys", [])
                    lines = [
                        f"[MOCK BENCH DRY-RUN] {res['target_model']} — {len(planned)} planned clone writes "
                        f"(stripped {len(stripped)} identity/RO keys):",
                        *(f"  {code}" for code in planned[:20]),
                        f"Target backup saved: {res['backup_path']}",
                    ]
                else:
                    lines = [
                        f"Cloned {len(res['written'])} parameters from {snap_path.name} -> {res['target_model']} "
                        f"(stripped {len(stripped)} identity/RO keys).",
                        f"Target backup saved: {res['backup_path']}",
                        t("dlg.usb_direct.cn1_power_cycle"),
                    ]
                self.txt_output.setPlainText("\n".join(lines))

            self._start_async_op("Clone G5 drive", _work, _done)

        self._start_async_op("Read target G5 parameters", _read_target, _after_read)

    def _shutdown_dialog(self) -> None:
        self._closing = True
        self._hotplug_timer.stop()
        worker = self._worker
        if worker is not None:
            try:
                worker.progress.disconnect(self._on_worker_progress)
            except Exception as exc:
                log.debug("Worker progress disconnect on shutdown ignored: %s", exc)
            try:
                worker.finished_result.disconnect(self._on_worker_finished)
            except Exception as exc:
                log.debug("Worker finished_result disconnect on shutdown ignored: %s", exc)
            if worker.isRunning():
                worker.request_cancel()
                if not worker.wait(2500):
                    worker.setParent(None)
                    self._detached_workers.append(worker)
                    worker.finished.connect(
                        lambda w=worker: (
                            self._detached_workers.remove(w) if w in self._detached_workers else None,
                            w.deleteLater(),
                        )
                    )
            self._worker = None
        self._on_op_success = None
        if self._jog_active or self._pending_jog_stop:
            self._send_sync_jog_stop()

    def reject(self) -> None:
        self._shutdown_dialog()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._shutdown_dialog()
        super().closeEvent(event)
