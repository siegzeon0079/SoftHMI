"""Focused tab/panel widget classes and diff dialog for UsbDirectDialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Slot
from PySide6.QtGui import QColor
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
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from drive_snapshots import (
    DriveSnapshot,
    diff_drive_snapshots,
    export_diff_markdown,
    summarize_snapshot_diff,
)
from i18n import t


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


class UsbDeviceHeaderBar(QWidget):
    """Top info banner, bench/trace toggles, and Omron USB device table."""

    def __init__(self, *, mock_bench: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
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

    def retranslate(self, lang: str | None = None) -> None:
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


class UsbDevicesTab(QWidget):
    """Tab 0: Device actions, WinUSB driver controls, CN1/snapshot presets, and log output."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        dev_lay = QVBoxLayout(self)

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

    def retranslate(self, lang: str | None = None) -> None:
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


class UsbPnEditorTab(QWidget):
    """Tab 1: Searchable G5 Pn* parameter editor and EEPROM/config actions."""

    def __init__(self, pn_entries: list[tuple[str, Any]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        pn_lay = QVBoxLayout(self)

        pn_filter_row = QHBoxLayout()
        self.line_pn_filter = QLineEdit()
        self.line_pn_filter.setPlaceholderText(t("dlg.usb_direct.pn_search"))
        self.cbo_pn_category = QComboBox()
        self.cbo_pn_category.addItem(t("dlg.usb_direct.pn_all_categories"), "")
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

    def retranslate(self, lang: str | None = None) -> None:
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


class UsbStatusTab(QWidget):
    """Tab 2: Live G5 CN7 identity, CiA 402 status, STO/CN1 I/O, and alarm history."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        st_lay = QVBoxLayout(self)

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

    def retranslate(self, lang: str | None = None) -> None:
        self.btn_status_refresh.setText(t("dlg.usb_direct.status_refresh", lang=lang))
        self.tbl_alarm_history.setHorizontalHeaderLabels(
            [
                t("dlg.usb_direct.col_slot", lang=lang),
                t("dlg.usb_direct.col_code", lang=lang),
                t("dlg.usb_direct.col_fault", lang=lang),
                t("dlg.usb_direct.col_action", lang=lang),
            ]
        )


class UsbJogTab(QWidget):
    """Tab 3: Safety-gated low-speed, torque-capped hold-to-run USB bench test jog."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        jog_lay = QVBoxLayout(self)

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

    def retranslate(self, lang: str | None = None) -> None:
        self.lbl_jog_gate_warning.setText(t("dlg.usb_direct.jog_warning", lang=lang))
        self.lbl_jog_speed.setText(t("dlg.usb_direct.jog_speed_lbl", lang=lang))
        self.lbl_jog_torque.setText(t("dlg.usb_direct.jog_torque_lbl", lang=lang))
        self.chk_usb_jog_safety_ack.setText(t("dlg.usb_direct.jog_safety_ack", lang=lang))
        self.btn_usb_jog_rev.setText(t("dlg.usb_direct.jog_rev", lang=lang))
        self.btn_usb_jog_fwd.setText(t("dlg.usb_direct.jog_fwd", lang=lang))
        self.btn_usb_jog_stop.setText(t("dlg.usb_direct.jog_stop", lang=lang))


class UsbProgressFooter(QWidget):
    """Bottom operation status label, progress bar, Cancel, and Close buttons."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        progress_row = QHBoxLayout(self)
        progress_row.setContentsMargins(0, 0, 0, 0)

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

    def retranslate(self, lang: str | None = None) -> None:
        self.btn_cancel_op.setText(t("dlg.usb_direct.cancel", lang=lang))
        self.btn_close.setText(t("dlg.common.close", lang=lang))
