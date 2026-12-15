"""In-app Engineer-gated Omron USB Direct commissioning & diagnostic dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from drive_snapshots import load_drive_snapshot, save_drive_snapshot
from g5_usb_direct import G5UsbDirectClient
from i18n import t
from plc_usb_direct import PlcUsbDirectClient, probe_usb_device
from usb_discovery import OmronUsbDevice, enumerate_omron_usb_devices
from usb_transport import UsbDirectTransport, create_usb_transport


class UsbDirectDialog(QDialog):
    """Non-modal bench USB Direct tool for Omron SYSMAC PLC and Accurax G5 drives."""

    g5_snapshot_captured = Signal(object)

    def __init__(
        self,
        *,
        enumerator: Callable[[], list[OmronUsbDevice]] = enumerate_omron_usb_devices,
        transport_factory: Callable[[str], UsbDirectTransport] = create_usb_transport,
        allow_hardware_writes: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.usb_direct.title"))
        self.setMinimumSize(780, 500)
        self._enumerator = enumerator
        self._transport_factory = transport_factory
        self._allow_hardware_writes = bool(allow_hardware_writes)
        self._devices: list[OmronUsbDevice] = []

        root = QVBoxLayout(self)
        root.setSpacing(10)

        lbl_info = QLabel(
            "USB Direct bench tool (PTUsbDrvS7 / NSX_CUSB). EtherNet/IP CIP remains the primary "
            "100 ms cyclic motion transport. Hardware USB writes are locked until Phase 13.6 trace verification."
        )
        lbl_info.setWordWrap(True)
        lbl_info.setStyleSheet("color: #93c5fd; font-weight: 600;")
        root.addWidget(lbl_info)

        self.tbl_devices = QTableWidget(0, 6)
        self.tbl_devices.setHorizontalHeaderLabels(
            ["Kind", "VID:PID", "Device Name", "Driver", "Health", "Interface / Instance"]
        )
        self.tbl_devices.setAlternatingRowColors(True)
        self.tbl_devices.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_devices.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        hdr = self.tbl_devices.horizontalHeader()
        for col in range(5):
            hdr.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tbl_devices, 1)

        btn_row = QHBoxLayout()
        self.btn_refresh = QPushButton(t("dlg.usb_direct.refresh"))
        self.btn_probe = QPushButton(t("dlg.usb_direct.probe"))
        self.btn_g5_dump = QPushButton("Dump G5 Snapshot...")
        self.btn_plc_status = QPushButton("Read PLC USB Status")
        self.btn_close = QPushButton(t("dlg.common.close"))
        for b in (self.btn_refresh, self.btn_probe, self.btn_g5_dump, self.btn_plc_status):
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_close)
        root.addLayout(btn_row)

        cn1_row = QHBoxLayout()
        self.chk_widen_fe = QCheckBox(t("dlg.usb_direct.widen_fe"))
        self.btn_disable_cn1 = QPushButton(t("dlg.usb_direct.disable_cn1"))
        self.btn_restore_snapshot = QPushButton(t("dlg.usb_direct.restore_snapshot"))
        cn1_row.addWidget(self.btn_disable_cn1)
        cn1_row.addWidget(self.btn_restore_snapshot)
        cn1_row.addWidget(self.chk_widen_fe)
        cn1_row.addStretch(1)
        root.addLayout(cn1_row)

        self.txt_output = QPlainTextEdit()
        self.txt_output.setReadOnly(True)
        self.txt_output.setMaximumHeight(150)
        root.addWidget(self.txt_output)

        self.btn_refresh.clicked.connect(self.refresh_devices)
        self.btn_probe.clicked.connect(self._on_probe_clicked)
        self.btn_g5_dump.clicked.connect(self._on_g5_dump_clicked)
        self.btn_plc_status.clicked.connect(self._on_plc_status_clicked)
        self.btn_disable_cn1.clicked.connect(self._on_disable_cn1_clicked)
        self.btn_restore_snapshot.clicked.connect(self._on_restore_snapshot_clicked)
        self.btn_close.clicked.connect(self.close)

        self.refresh_devices()

    def _selected_device(self) -> OmronUsbDevice | None:
        row = self.tbl_devices.currentRow()
        if 0 <= row < len(self._devices):
            return self._devices[row]
        return self._devices[0] if self._devices else None

    @Slot()
    def refresh_devices(self) -> None:
        """Re-enumerate connected Omron ``VID_0590`` USB devices."""
        self._devices = list(self._enumerator())
        self.tbl_devices.setRowCount(len(self._devices))
        for row, dev in enumerate(self._devices):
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
            self.txt_output.setPlainText("No Omron (VID_0590) USB devices detected.")
        else:
            self.tbl_devices.selectRow(0)
            self.txt_output.setPlainText(
                "\n".join(f"{d.friendly_name}: {d.health_note}" for d in self._devices)
            )

    def _open_device_transport(self, dev: OmronUsbDevice) -> UsbDirectTransport:
        backend = "pyusb" if dev.driver_service.upper() in ("WINUSB", "LIBUSBK", "LIBUSB0") else "win32"
        tr = self._transport_factory(backend)
        target = dev.interface_path or f"{dev.vid:04x}:{dev.pid:04x}"
        tr.open(target, timeout=2.0)
        return tr

    @Slot()
    def _on_probe_clicked(self) -> None:
        dev = self._selected_device()
        if dev is None:
            self.txt_output.setPlainText("No Omron USB device selected.")
            return
        backend = "pyusb" if dev.driver_service.upper() in ("WINUSB", "LIBUSBK", "LIBUSB0") else "win32"
        tr = self._transport_factory(backend)
        info = probe_usb_device(dev, tr)
        self.txt_output.setPlainText(
            "\n".join(f"{k}: {v}" for k, v in info.items())
        )

    @Slot()
    def _on_g5_dump_clicked(self) -> None:
        dev = self._selected_device()
        if dev is None:
            self.txt_output.setPlainText("No Omron USB device selected.")
            return
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            snap = G5UsbDirectClient(tr).dump_parameters()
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
        except Exception as exc:
            self.txt_output.setPlainText(f"G5 USB dump failed: {exc}")
        finally:
            if tr is not None:
                tr.close()

    @Slot()
    def _on_plc_status_clicked(self) -> None:
        dev = self._selected_device()
        if dev is None:
            self.txt_output.setPlainText("No Omron USB device selected.")
            return
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            plc = PlcUsbDirectClient(tr)
            st = plc.read_cpu_status()
            clk = plc.read_clock()
            self.txt_output.setPlainText(
                f"PLC Status: {st.status_name} | Mode: {st.mode_name}\n"
                f"Fatal Flags: 0x{st.fatal_error_flags:04X} | Non-Fatal: 0x{st.non_fatal_error_flags:04X}\n"
                f"PLC Clock: {clk.iso_string()}"
            )
        except Exception as exc:
            self.txt_output.setPlainText(f"PLC USB status failed: {exc}")
        finally:
            if tr is not None:
                tr.close()

    @Slot()
    def _on_disable_cn1_clicked(self) -> None:
        dev = self._selected_device()
        if dev is None:
            self.txt_output.setPlainText("No Omron USB device selected.")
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
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            backup_path = writable_app_dir() / "logs" / "g5_cn1_pre_backup.json"
            client = G5UsbDirectClient(tr, allow_hardware_writes=self._allow_hardware_writes)
            res = client.apply_no_cn1_preset(
                widen_following_error=self.chk_widen_fe.isChecked(),
                backup_path=backup_path,
                dry_run=False,
            )
            self.g5_snapshot_captured.emit(res["backup_snapshot"])
            lines = [
                f"CN1 I/O disabled on {res['drive_model']} ({len(res['written'])} writes).",
                f"Backup saved: {res['backup_path']}",
                t("dlg.usb_direct.cn1_power_cycle"),
            ]
            self.txt_output.setPlainText("\n".join(lines))
        except Exception as exc:
            self.txt_output.setPlainText(f"CN1 disable failed: {exc}")
        finally:
            if tr is not None:
                tr.close()

    @Slot()
    def _on_restore_snapshot_clicked(self) -> None:
        dev = self._selected_device()
        if dev is None:
            self.txt_output.setPlainText("No Omron USB device selected.")
            return
        in_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select G5 Snapshot JSON",
            "",
            "JSON Files (*.json)",
        )
        if not in_path:
            return
        snap_path = Path(in_path)
        snap = load_drive_snapshot(snap_path)
        reply = QMessageBox.warning(
            self,
            t("dlg.usb_direct.restore_confirm_title"),
            t("dlg.usb_direct.restore_confirm_body", count=len(snap.parameters), name=snap_path.name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        tr: UsbDirectTransport | None = None
        try:
            tr = self._open_device_transport(dev)
            client = G5UsbDirectClient(tr, allow_hardware_writes=self._allow_hardware_writes)
            restored = client.restore_snapshot(snap, save_eeprom=True)
            lines = [
                f"Restored {len(restored)} G5 parameters from {snap_path.name}.",
                t("dlg.usb_direct.cn1_power_cycle"),
            ]
            self.txt_output.setPlainText("\n".join(lines))
        except Exception as exc:
            self.txt_output.setPlainText(f"G5 snapshot restore failed: {exc}")
        finally:
            if tr is not None:
                tr.close()
