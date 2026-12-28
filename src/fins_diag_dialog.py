"""Non-modal in-app Omron FINS/UDP (9600/UDP) diagnostic dialog for SoftHMI."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import datetime
from typing import Any

import shiboken6
from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fins_diag import FINS_AREA_CODES, FINS_DEFAULT_PORT, FinsDiagnosticClient
from i18n import t

try:
    from plc_usb_direct import PlcUsbDirectClient, discover_plc_usb_target
    from usb_discovery import OmronUsbDevice, enumerate_omron_usb_devices
    from usb_transport import MockUsbBench, UsbDirectTransport, create_usb_transport

    _HAS_USB_DIRECT = True
except ImportError:
    PlcUsbDirectClient = None  # type: ignore[assignment,misc]
    discover_plc_usb_target = None  # type: ignore[assignment]
    OmronUsbDevice = Any  # type: ignore[assignment,misc]
    enumerate_omron_usb_devices = None  # type: ignore[assignment]
    MockUsbBench = None  # type: ignore[assignment,misc]
    UsbDirectTransport = Any  # type: ignore[assignment,misc]
    create_usb_transport = None  # type: ignore[assignment]
    _HAS_USB_DIRECT = False


def _build_sim_fins_result(
    area: str,
    addr: int,
    count: int,
    *,
    read_memory: bool,
) -> dict[str, Any]:
    now = datetime.now()
    words = [((addr + i) * 10 + 100) & 0xFFFF for i in range(count)] if read_memory else []
    return {
        "ok": True,
        "error": "",
        "mode_name": "RUN",
        "status_name": "RUN",
        "fatal_flags": 0,
        "non_fatal_flags": 0,
        "clock_str": now.strftime("%Y-%m-%d %H:%M:%S"),
        "errors": [],
        "area": area,
        "addr": addr,
        "words": words,
    }


def _query_fins_via_client(
    client: Any,
    area: str,
    addr: int,
    count: int,
    *,
    read_memory: bool,
) -> dict[str, Any]:
    st = client.read_cpu_status()
    clk = client.read_clock()
    errs = client.read_error_log(count=10)
    words = client.read_memory_words(area, addr, count) if read_memory else []
    return {
        "ok": True,
        "error": "",
        "mode_name": st.mode_name,
        "status_name": st.status_name,
        "fatal_flags": st.fatal_error_flags,
        "non_fatal_flags": st.non_fatal_error_flags,
        "clock_str": clk.iso_string(),
        "errors": [
            {
                "code": f"0x{e.error_code:04X}",
                "detail": f"0x{e.detail:04X}",
                "timestamp": e.timestamp,
            }
            for e in errs
        ],
        "area": area,
        "addr": addr,
        "words": words,
    }


class _FinsQueryThread(QThread):
    """Background worker for non-blocking FINS/UDP or FINS-over-USB diagnostic queries."""

    finished_result = Signal(dict)

    def __init__(
        self,
        ip: str,
        port: int,
        *,
        transport_mode: str = "udp",
        usb_enumerator: Callable[[], list[OmronUsbDevice]] | None = None,
        usb_transport_factory: Callable[[str], UsbDirectTransport] | None = None,
        area: str = "DM",
        addr: int = 0,
        count: int = 8,
        read_memory: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ip = ip
        self._port = int(port)
        self._transport_mode = str(transport_mode or "udp").strip().lower()
        self._usb_enumerator = (
            enumerate_omron_usb_devices if usb_enumerator is None else usb_enumerator
        )
        self._usb_transport_factory = (
            create_usb_transport if usb_transport_factory is None else usb_transport_factory
        )
        self._area = area
        self._addr = int(addr)
        self._count = int(count)
        self._read_memory = bool(read_memory)
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def run(self) -> None:
        try:
            if self._transport_mode == "usb":
                if (
                    not _HAS_USB_DIRECT
                    or PlcUsbDirectClient is None
                    or discover_plc_usb_target is None
                    or self._usb_enumerator is None
                    or self._usb_transport_factory is None
                ):
                    raise RuntimeError(
                        "Direct USB (NSX_CUSB) is unavailable in this build; use SoftHMI-USB."
                    )
                _dev, backend, target = discover_plc_usb_target(list(self._usb_enumerator()))
                tr: UsbDirectTransport | None = None
                try:
                    tr = self._usb_transport_factory(backend)
                    tr.open(target, timeout=2.0)
                    res = _query_fins_via_client(
                        PlcUsbDirectClient(tr),
                        self._area,
                        self._addr,
                        self._count,
                        read_memory=self._read_memory,
                    )
                finally:
                    if tr is not None:
                        tr.close()
            else:
                with FinsDiagnosticClient(self._ip, port=self._port, timeout=2.0) as client:
                    res = _query_fins_via_client(
                        client,
                        self._area,
                        self._addr,
                        self._count,
                        read_memory=self._read_memory,
                    )
            if not self._cancel_event.is_set():
                self.finished_result.emit(res)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.finished_result.emit({"ok": False, "error": str(exc)})


class FinsDiagDialog(QDialog):
    """Non-modal Omron FINS/UDP (9600/UDP) & Direct USB (NSX_CUSB) diagnostic dialog."""

    def __init__(
        self,
        ip_address: str = "192.168.250.1",
        *,
        sim_mode: bool = True,
        port: int = FINS_DEFAULT_PORT,
        transport_mode: str = "udp",
        usb_enumerator: Callable[[], list[OmronUsbDevice]] | None = None,
        usb_transport_factory: Callable[[str], UsbDirectTransport] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.fins_diag.title"))
        self.setMinimumSize(700, 480)
        self._sim_mode = bool(sim_mode)
        self._usb_enumerator = (
            enumerate_omron_usb_devices if usb_enumerator is None else usb_enumerator
        )
        self._usb_transport_factory = (
            create_usb_transport if usb_transport_factory is None else usb_transport_factory
        )
        self._thread: _FinsQueryThread | None = None
        self._finishing_threads: list[_FinsQueryThread] = []
        self._detached_threads: list[_FinsQueryThread] = []
        self._closing: bool = False

        root = QVBoxLayout(self)
        root.setSpacing(10)

        top_bar = QHBoxLayout()
        self.lbl_transport = QLabel(t("dlg.fins_diag.transport"))
        top_bar.addWidget(self.lbl_transport)
        self.cbo_transport = QComboBox()
        self.cbo_transport.addItem(t("dlg.fins_diag.transport_udp"), "udp")
        if _HAS_USB_DIRECT:
            self.cbo_transport.addItem(t("dlg.fins_diag.transport_usb"), "usb")
        idx_mode = self.cbo_transport.findData(str(transport_mode or "udp").strip().lower())
        if idx_mode >= 0:
            self.cbo_transport.setCurrentIndex(idx_mode)
        top_bar.addWidget(self.cbo_transport)
        top_bar.addStretch(1)

        self.lbl_mode_pill = QLabel("MODE: --")
        self.lbl_mode_pill.setStyleSheet(
            "padding: 4px 10px; border-radius: 4px; background: #1e293b; color: #cbd5e1; font-weight: 700;"
        )
        top_bar.addWidget(self.lbl_mode_pill)
        root.addLayout(top_bar)

        conn_bar = QHBoxLayout()
        self.lbl_plc_ip = QLabel(t("dlg.fins_diag.plc_ip"))
        conn_bar.addWidget(self.lbl_plc_ip)
        self.line_ip = QLineEdit(str(ip_address or "192.168.250.1").strip())
        self.line_ip.setMinimumWidth(130)
        conn_bar.addWidget(self.line_ip)

        self.lbl_port = QLabel(t("dlg.fins_diag.port"))
        conn_bar.addWidget(self.lbl_port)
        self.spin_port = QSpinBox()
        self.spin_port.setRange(1, 65535)
        self.spin_port.setValue(int(port))
        conn_bar.addWidget(self.spin_port)

        self.btn_refresh = QPushButton(t("dlg.fins_diag.refresh"))
        conn_bar.addWidget(self.btn_refresh)
        conn_bar.addStretch(1)
        root.addLayout(conn_bar)

        info_row = QHBoxLayout()
        self.lbl_clock_status = QLabel("Clock: --")
        self.lbl_flags = QLabel("Fatal: 0x0000 | Non-Fatal: 0x0000")
        info_row.addWidget(self.lbl_clock_status, 1)
        info_row.addWidget(self.lbl_flags)
        root.addLayout(info_row)

        self.lbl_error_log_hdr = QLabel(t("dlg.fins_diag.error_log_hdr"))
        root.addWidget(self.lbl_error_log_hdr)
        self.tbl_errors = QTableWidget(0, 3)
        self.tbl_errors.setHorizontalHeaderLabels(
            [t("dlg.fins_diag.col_code"), t("dlg.fins_diag.col_detail"), t("dlg.fins_diag.col_timestamp")]
        )
        self.tbl_errors.setAlternatingRowColors(True)
        self.tbl_errors.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_errors.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        err_hdr = self.tbl_errors.horizontalHeader()
        err_hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        err_hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        err_hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.tbl_errors.setMaximumHeight(130)
        root.addWidget(self.tbl_errors)

        mem_bar = QHBoxLayout()
        self.lbl_area = QLabel(t("dlg.fins_diag.area"))
        mem_bar.addWidget(self.lbl_area)
        self.cbo_area = QComboBox()
        for area in FINS_AREA_CODES:
            self.cbo_area.addItem(area, area)
        mem_bar.addWidget(self.cbo_area)

        self.lbl_address = QLabel(t("dlg.fins_diag.address"))
        mem_bar.addWidget(self.lbl_address)
        self.spin_addr = QSpinBox()
        self.spin_addr.setRange(0, 32767)
        mem_bar.addWidget(self.spin_addr)

        self.lbl_count = QLabel(t("dlg.fins_diag.count"))
        mem_bar.addWidget(self.lbl_count)
        self.spin_count = QSpinBox()
        self.spin_count.setRange(1, 64)
        self.spin_count.setValue(8)
        mem_bar.addWidget(self.spin_count)

        self.btn_read_mem = QPushButton(t("dlg.fins_diag.read_mem"))
        mem_bar.addWidget(self.btn_read_mem)
        mem_bar.addStretch(1)
        root.addLayout(mem_bar)

        self.tbl_memory = QTableWidget(0, 4)
        self.tbl_memory.setHorizontalHeaderLabels(
            [
                t("dlg.fins_diag.col_addr"),
                t("dlg.fins_diag.col_hex"),
                t("dlg.fins_diag.col_u16"),
                t("dlg.fins_diag.col_i16"),
            ]
        )
        self.tbl_memory.setAlternatingRowColors(True)
        self.tbl_memory.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        mem_hdr = self.tbl_memory.horizontalHeader()
        for c in range(3):
            mem_hdr.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
        mem_hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tbl_memory, 1)

        footer = QHBoxLayout()
        self.lbl_status = QLabel("")
        footer.addWidget(self.lbl_status, 1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.cbo_transport.currentIndexChanged.connect(self._on_transport_changed)
        self.btn_refresh.clicked.connect(lambda: self.run_query(read_memory=False))
        self.btn_read_mem.clicked.connect(lambda: self.run_query(read_memory=True))

        self._on_transport_changed()
        self.run_query(read_memory=False)

    @Slot()
    def _on_transport_changed(self) -> None:
        is_usb = self.cbo_transport.currentData() == "usb"
        self.line_ip.setEnabled(not is_usb)
        self.spin_port.setEnabled(not is_usb)

    def retranslate(self, lang: str | None = None) -> None:
        """Update all dialog labels, headers, and buttons for the given language."""
        self.setWindowTitle(t("dlg.fins_diag.title", lang=lang))
        self.lbl_transport.setText(t("dlg.fins_diag.transport", lang=lang))
        self.cbo_transport.setItemText(0, t("dlg.fins_diag.transport_udp", lang=lang))
        if self.cbo_transport.count() > 1:
            self.cbo_transport.setItemText(1, t("dlg.fins_diag.transport_usb", lang=lang))
        self.lbl_plc_ip.setText(t("dlg.fins_diag.plc_ip", lang=lang))
        self.lbl_port.setText(t("dlg.fins_diag.port", lang=lang))
        self.btn_refresh.setText(t("dlg.fins_diag.refresh", lang=lang))
        self.lbl_error_log_hdr.setText(t("dlg.fins_diag.error_log_hdr", lang=lang))
        self.tbl_errors.setHorizontalHeaderLabels(
            [
                t("dlg.fins_diag.col_code", lang=lang),
                t("dlg.fins_diag.col_detail", lang=lang),
                t("dlg.fins_diag.col_timestamp", lang=lang),
            ]
        )
        self.lbl_area.setText(t("dlg.fins_diag.area", lang=lang))
        self.lbl_address.setText(t("dlg.fins_diag.address", lang=lang))
        self.lbl_count.setText(t("dlg.fins_diag.count", lang=lang))
        self.btn_read_mem.setText(t("dlg.fins_diag.read_mem", lang=lang))
        self.tbl_memory.setHorizontalHeaderLabels(
            [
                t("dlg.fins_diag.col_addr", lang=lang),
                t("dlg.fins_diag.col_hex", lang=lang),
                t("dlg.fins_diag.col_u16", lang=lang),
                t("dlg.fins_diag.col_i16", lang=lang),
            ]
        )
        self.btn_close.setText(t("dlg.common.close", lang=lang))

    def set_connection_context(self, ip_address: str, sim_mode: bool) -> None:
        """Update target PLC IP and simulation mode flag."""
        if ip_address:
            self.line_ip.setText(ip_address.strip())
        self._sim_mode = bool(sim_mode)

    @Slot()
    def run_query(self, *, read_memory: bool = False) -> None:
        """Query FINS CPU status, clock, error log, and optionally memory words."""
        area = str(self.cbo_area.currentData() or "DM")
        addr = int(self.spin_addr.value())
        count = int(self.spin_count.value())
        mode = str(self.cbo_transport.currentData() or "udp")

        if mode == "usb" and (not _HAS_USB_DIRECT or PlcUsbDirectClient is None):
            self._apply_result(
                {
                    "ok": False,
                    "error": "Direct USB (NSX_CUSB) is unavailable in this build; use SoftHMI-USB.",
                }
            )
            return

        if self._sim_mode:
            if mode == "usb":
                if MockUsbBench is None or PlcUsbDirectClient is None:
                    self._apply_result(
                        {
                            "ok": False,
                            "error": "Direct USB (NSX_CUSB) is unavailable in this build; use SoftHMI-USB.",
                        }
                    )
                    return
                bench = MockUsbBench()
                tr = bench.create_transport("mock")
                try:
                    tr.open("mock://usb/nj301_plc", timeout=1.0)
                    res = _query_fins_via_client(
                        PlcUsbDirectClient(tr),
                        area,
                        addr,
                        count,
                        read_memory=read_memory,
                    )
                finally:
                    tr.close()
                self._apply_result(res)
            else:
                self._apply_result(_build_sim_fins_result(area, addr, count, read_memory=read_memory))
            return

        if self._thread is not None and self._thread.isRunning():
            return
        self.cbo_transport.setEnabled(False)
        self.btn_refresh.setEnabled(False)
        self.btn_read_mem.setEnabled(False)
        self.lbl_status.setText(
            "Querying FINS over USB (NSX_CUSB)..." if mode == "usb" else "Querying FINS/UDP..."
        )
        raw_ip = self.line_ip.text().strip() or "192.168.250.1"
        host = raw_ip.rsplit(":", 1)[0] if ":" in raw_ip else raw_ip
        th = _FinsQueryThread(
            host,
            self.spin_port.value(),
            transport_mode=mode,
            usb_enumerator=self._usb_enumerator,
            usb_transport_factory=self._usb_transport_factory,
            area=area,
            addr=addr,
            count=count,
            read_memory=read_memory,
            parent=self,
        )
        th.finished_result.connect(self._on_thread_finished)
        th.finished.connect(lambda t=th: self._on_qthread_finished(t))
        self._thread = th
        th.start()

    def _on_qthread_finished(self, th: _FinsQueryThread) -> None:
        if th in self._finishing_threads:
            self._finishing_threads.remove(th)
        if th in self._detached_threads:
            self._detached_threads.remove(th)
        if self._thread is th:
            self._thread = None
        if shiboken6.isValid(th):
            th.deleteLater()

    @Slot(dict)
    def _on_thread_finished(self, res: dict[str, Any]) -> None:
        th = self._thread
        self._thread = None
        if th is not None and shiboken6.isValid(th) and th.isRunning() and th not in self._finishing_threads:
            self._finishing_threads.append(th)
        if self._closing or not shiboken6.isValid(self):
            return
        self.cbo_transport.setEnabled(True)
        self.btn_refresh.setEnabled(True)
        self.btn_read_mem.setEnabled(True)
        self._apply_result(res)

    def _apply_result(self, res: dict[str, Any]) -> None:
        if not res.get("ok"):
            err = str(res.get("error", "FINS query failed"))
            self.lbl_mode_pill.setText("MODE: ERROR")
            self.lbl_mode_pill.setStyleSheet(
                "padding: 4px 10px; border-radius: 4px; background: #7f1d1d; color: #fecaca; font-weight: 700;"
            )
            self.lbl_status.setText(f"Error: {err}")
            return

        mode = str(res.get("mode_name", "UNKNOWN"))
        status = str(res.get("status_name", "UNKNOWN"))
        self.lbl_mode_pill.setText(f"{status} | {mode}")
        if mode == "RUN":
            pill_css = "background: #064e3b; color: #6ee7b7;"
        elif mode == "MONITOR":
            pill_css = "background: #78350f; color: #fde68a;"
        else:
            pill_css = "background: #7f1d1d; color: #fecaca;"
        self.lbl_mode_pill.setStyleSheet(f"padding: 4px 10px; border-radius: 4px; font-weight: 700; {pill_css}")

        is_usb = self.cbo_transport.currentData() == "usb"
        if self._sim_mode:
            sim_tag = " [SIM USB]" if is_usb else " [SIM]"
        else:
            sim_tag = " [USB]" if is_usb else ""
        self.lbl_clock_status.setText(f"Clock: {res.get('clock_str', '--')}{sim_tag}")
        self.lbl_flags.setText(
            f"Fatal: 0x{int(res.get('fatal_flags', 0)):04X} | Non-Fatal: 0x{int(res.get('non_fatal_flags', 0)):04X}"
        )

        errors = res.get("errors", [])
        self.tbl_errors.setRowCount(len(errors))
        for r, entry in enumerate(errors):
            self.tbl_errors.setItem(r, 0, QTableWidgetItem(str(entry.get("code", ""))))
            self.tbl_errors.setItem(r, 1, QTableWidgetItem(str(entry.get("detail", ""))))
            self.tbl_errors.setItem(r, 2, QTableWidgetItem(str(entry.get("timestamp", ""))))

        words = res.get("words", [])
        if words:
            area = str(res.get("area", "DM"))
            base = int(res.get("addr", 0))
            self.tbl_memory.setRowCount(len(words))
            for i, w in enumerate(words):
                u16 = int(w) & 0xFFFF
                i16 = u16 - 0x10000 if u16 & 0x8000 else u16
                self.tbl_memory.setItem(i, 0, QTableWidgetItem(f"{area}{base + i}"))
                self.tbl_memory.setItem(i, 1, QTableWidgetItem(f"0x{u16:04X}"))
                self.tbl_memory.setItem(i, 2, QTableWidgetItem(str(u16)))
                self.tbl_memory.setItem(i, 3, QTableWidgetItem(str(i16)))
        self.lbl_status.setText("FINS diagnostics updated." + sim_tag)

    def _shutdown_thread(self) -> None:
        self._closing = True
        candidates: list[_FinsQueryThread] = []
        if self._thread is not None:
            candidates.append(self._thread)
        for t_fin in self._finishing_threads:
            if t_fin not in candidates:
                candidates.append(t_fin)
        self._thread = None
        self._finishing_threads.clear()

        for th in candidates:
            if not shiboken6.isValid(th):
                continue
            try:
                th.finished_result.disconnect(self._on_thread_finished)
            except Exception:
                pass
            if th.isRunning():
                th.request_cancel()
                if not th.wait(2500):
                    th.setParent(None)
                    if th not in self._detached_threads:
                        self._detached_threads.append(th)
                elif shiboken6.isValid(th):
                    th.deleteLater()
            else:
                th.deleteLater()

    def reject(self) -> None:
        self._shutdown_thread()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self._shutdown_thread()
        super().closeEvent(event)
