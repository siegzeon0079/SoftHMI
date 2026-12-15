"""Non-modal in-app Omron FINS/UDP (9600/UDP) diagnostic dialog for SoftHMI."""

from __future__ import annotations

from datetime import datetime
from typing import Any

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


class _FinsQueryThread(QThread):
    """Background worker for non-blocking FINS/UDP diagnostic queries."""

    finished_result = Signal(dict)

    def __init__(
        self,
        ip: str,
        port: int,
        *,
        area: str = "DM",
        addr: int = 0,
        count: int = 8,
        read_memory: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ip = ip
        self._port = int(port)
        self._area = area
        self._addr = int(addr)
        self._count = int(count)
        self._read_memory = bool(read_memory)

    def run(self) -> None:
        try:
            with FinsDiagnosticClient(self._ip, port=self._port, timeout=2.0) as client:
                st = client.read_cpu_status()
                clk = client.read_clock()
                errs = client.read_error_log(count=10)
                words = (
                    client.read_memory_words(self._area, self._addr, self._count)
                    if self._read_memory
                    else []
                )
            self.finished_result.emit(
                {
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
                    "area": self._area,
                    "addr": self._addr,
                    "words": words,
                }
            )
        except Exception as exc:
            self.finished_result.emit({"ok": False, "error": str(exc)})


class FinsDiagDialog(QDialog):
    """Non-modal Omron FINS/UDP (9600/UDP) diagnostic & memory viewer dialog."""

    def __init__(
        self,
        ip_address: str = "192.168.250.1",
        *,
        sim_mode: bool = True,
        port: int = FINS_DEFAULT_PORT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.fins_diag.title"))
        self.setMinimumSize(720, 480)
        self._sim_mode = bool(sim_mode)
        self._thread: _FinsQueryThread | None = None

        root = QVBoxLayout(self)
        root.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.addWidget(QLabel("PLC IP:"))
        self.line_ip = QLineEdit(str(ip_address or "192.168.250.1").strip())
        self.line_ip.setMinimumWidth(140)
        top_bar.addWidget(self.line_ip)

        top_bar.addWidget(QLabel("Port:"))
        self.spin_port = QSpinBox()
        self.spin_port.setRange(1, 65535)
        self.spin_port.setValue(int(port))
        top_bar.addWidget(self.spin_port)

        self.btn_refresh = QPushButton(t("dlg.fins_diag.refresh"))
        top_bar.addWidget(self.btn_refresh)
        top_bar.addStretch(1)

        self.lbl_mode_pill = QLabel("MODE: --")
        self.lbl_mode_pill.setStyleSheet(
            "padding: 4px 10px; border-radius: 4px; background: #1e293b; color: #cbd5e1; font-weight: 700;"
        )
        top_bar.addWidget(self.lbl_mode_pill)
        root.addLayout(top_bar)

        info_row = QHBoxLayout()
        self.lbl_clock_status = QLabel("Clock: --")
        self.lbl_flags = QLabel("Fatal: 0x0000 | Non-Fatal: 0x0000")
        info_row.addWidget(self.lbl_clock_status, 1)
        info_row.addWidget(self.lbl_flags)
        root.addLayout(info_row)

        root.addWidget(QLabel("CPU Error Log (FINS 2102):"))
        self.tbl_errors = QTableWidget(0, 3)
        self.tbl_errors.setHorizontalHeaderLabels(["Code", "Detail", "Timestamp"])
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
        mem_bar.addWidget(QLabel("Area:"))
        self.cbo_area = QComboBox()
        for area in FINS_AREA_CODES:
            self.cbo_area.addItem(area, area)
        mem_bar.addWidget(self.cbo_area)

        mem_bar.addWidget(QLabel("Address:"))
        self.spin_addr = QSpinBox()
        self.spin_addr.setRange(0, 32767)
        mem_bar.addWidget(self.spin_addr)

        mem_bar.addWidget(QLabel("Count:"))
        self.spin_count = QSpinBox()
        self.spin_count.setRange(1, 64)
        self.spin_count.setValue(8)
        mem_bar.addWidget(self.spin_count)

        self.btn_read_mem = QPushButton(t("dlg.fins_diag.read_mem"))
        mem_bar.addWidget(self.btn_read_mem)
        mem_bar.addStretch(1)
        root.addLayout(mem_bar)

        self.tbl_memory = QTableWidget(0, 4)
        self.tbl_memory.setHorizontalHeaderLabels(["Address", "Hex", "Unsigned (U16)", "Signed (INT16)"])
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

        self.btn_refresh.clicked.connect(lambda: self.run_query(read_memory=False))
        self.btn_read_mem.clicked.connect(lambda: self.run_query(read_memory=True))

        self.run_query(read_memory=False)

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

        if self._sim_mode:
            self._apply_result(_build_sim_fins_result(area, addr, count, read_memory=read_memory))
            return

        if self._thread is not None and self._thread.isRunning():
            return
        self.btn_refresh.setEnabled(False)
        self.btn_read_mem.setEnabled(False)
        self.lbl_status.setText("Querying FINS/UDP...")
        raw_ip = self.line_ip.text().strip() or "192.168.250.1"
        host = raw_ip.rsplit(":", 1)[0] if ":" in raw_ip else raw_ip
        th = _FinsQueryThread(
            host,
            self.spin_port.value(),
            area=area,
            addr=addr,
            count=count,
            read_memory=read_memory,
            parent=self,
        )
        th.finished_result.connect(self._on_thread_finished)
        self._thread = th
        th.start()

    @Slot(dict)
    def _on_thread_finished(self, res: dict[str, Any]) -> None:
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

        sim_tag = " [SIM]" if self._sim_mode else ""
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

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._thread is not None and self._thread.isRunning():
            self._thread.wait(2500)
        super().closeEvent(event)
