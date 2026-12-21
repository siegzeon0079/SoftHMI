"""Standalone SoftHMI-USB desktop utility for Omron NJ301 (NSX_CUSB) & Accurax G5 (CN7).

Hosts ``UsbDirectDialog`` and a USB-mode ``FinsDiagDialog`` launcher with EN/ES
live switching and dark QSS styling, without importing ``pyqtgraph``, ``numpy``,
or EtherNet/IP CIP transport modules.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent
for _dir in (_ROOT_DIR / "src_usb", _ROOT_DIR / "src"):
    if _dir.is_dir() and str(_dir) not in sys.path:
        sys.path.insert(0, str(_dir))

import shiboken6  # noqa: E402
from PySide6.QtCore import Qt, Slot  # noqa: E402
from PySide6.QtGui import QCloseEvent, QIcon  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from usb_direct_dialog import UsbDirectDialog  # noqa: E402
from usb_discovery import OmronUsbDevice, enumerate_omron_usb_devices  # noqa: E402
from usb_transport import UsbDirectTransport, create_usb_transport  # noqa: E402

from app_logging import install_exception_hooks, log_session_banner, setup_logging  # noqa: E402
from app_paths import resource_path  # noqa: E402
from fins_diag_dialog import FinsDiagDialog  # noqa: E402
from i18n import get_language, normalize_language, set_language, t  # noqa: E402

FORBIDDEN_STANDALONE_MODULES = (
    "pyqtgraph",
    "numpy",
    "aphyt",
    "native_cip",
    "plc_transport",
    "plc_worker",
)


def load_dark_stylesheet(app: QApplication) -> None:
    """Apply SoftHMI's dark QSS theme if ``styles.qss`` is available."""
    qss_path = resource_path("styles.qss")
    if qss_path.exists():
        app.setStyleSheet(qss_path.read_text(encoding="utf-8"))


class UsbBenchWindow(QMainWindow):
    """Standalone main window hosting Omron USB Direct & FINS-over-USB tools."""

    def __init__(
        self,
        *,
        mock_bench: bool = False,
        enumerator: Callable[[], list[OmronUsbDevice]] = enumerate_omron_usb_devices,
        transport_factory: Callable[[str], UsbDirectTransport] = create_usb_transport,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._fins_diag_dialog: FinsDiagDialog | None = None
        self._enumerator = enumerator
        self._transport_factory = transport_factory

        icon_path = resource_path("assets/softhmi.ico")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.setMinimumSize(900, 620)
        self.resize(1000, 700)

        central = QWidget(self)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        header = QFrame(central)
        header.setObjectName("frame_header")
        hdr_lay = QHBoxLayout(header)
        hdr_lay.setContentsMargins(12, 8, 12, 8)
        hdr_lay.setSpacing(10)

        self.lbl_app_title = QLabel(t("usb_bench.header_title"), header)
        self.lbl_app_title.setObjectName("lbl_app_title")
        hdr_lay.addWidget(self.lbl_app_title)
        hdr_lay.addStretch(1)

        self.btn_fins_usb = QPushButton(t("usb_bench.btn_fins_usb"), header)
        self.btn_fins_usb.setObjectName("btn_fins_usb")
        hdr_lay.addWidget(self.btn_fins_usb)

        self.lbl_lang = QLabel(t("usb_bench.lang_label"), header)
        hdr_lay.addWidget(self.lbl_lang)

        self.cbo_lang = QComboBox(header)
        self.cbo_lang.setObjectName("cbo_usb_bench_lang")
        self.cbo_lang.addItem("English", "en")
        self.cbo_lang.addItem("Español", "es")
        cur_idx = self.cbo_lang.findData(get_language())
        if cur_idx >= 0:
            self.cbo_lang.setCurrentIndex(cur_idx)
        hdr_lay.addWidget(self.cbo_lang)

        root.addWidget(header)

        self.usb_dialog = UsbDirectDialog(
            enumerator=enumerator,
            transport_factory=transport_factory,
            mock_bench=mock_bench,
            parent=central,
        )
        self.usb_dialog.setWindowFlags(Qt.WindowType.Widget)
        self.usb_dialog.btn_close.hide()
        root.addWidget(self.usb_dialog, 1)

        self.setCentralWidget(central)

        self.btn_fins_usb.clicked.connect(self.open_fins_usb)
        self.cbo_lang.currentIndexChanged.connect(self._on_lang_changed)
        self.usb_dialog.plc_ip_recovered.connect(self._on_plc_ip_recovered)

        self.retranslate(get_language())

    @Slot(int)
    def _on_lang_changed(self, index: int) -> None:
        lang = str(self.cbo_lang.itemData(index) or "en")
        self.apply_language(lang)

    def apply_language(self, lang: str) -> None:
        """Switch active EN/ES language across the standalone shell and child dialogs."""
        clean_lang = normalize_language(lang)
        set_language(clean_lang)
        idx = self.cbo_lang.findData(clean_lang)
        if idx >= 0 and self.cbo_lang.currentIndex() != idx:
            self.cbo_lang.blockSignals(True)
            self.cbo_lang.setCurrentIndex(idx)
            self.cbo_lang.blockSignals(False)
        self.retranslate(clean_lang)

    def retranslate(self, lang: str | None = None) -> None:
        """Update all standalone shell and embedded dialog strings for ``lang``."""
        clean_lang = normalize_language(lang if lang is not None else get_language())
        self.setWindowTitle(t("usb_bench.title", lang=clean_lang))
        self.lbl_app_title.setText(t("usb_bench.header_title", lang=clean_lang))
        self.btn_fins_usb.setText(t("usb_bench.btn_fins_usb", lang=clean_lang))
        self.lbl_lang.setText(t("usb_bench.lang_label", lang=clean_lang))
        self.usb_dialog.retranslate(clean_lang)
        if self._fins_diag_dialog is not None and shiboken6.isValid(self._fins_diag_dialog):
            self._fins_diag_dialog.retranslate(clean_lang)

    @Slot()
    def open_fins_usb(self) -> FinsDiagDialog:
        """Open (or focus) the FINS diagnostic dialog in Direct USB (NSX_CUSB) mode."""
        sim = self.usb_dialog.chk_mock_bench.isChecked()
        if self._fins_diag_dialog is not None and shiboken6.isValid(self._fins_diag_dialog):
            self._fins_diag_dialog.set_connection_context("192.168.250.1", sim)
            idx_usb = self._fins_diag_dialog.cbo_transport.findData("usb")
            if idx_usb >= 0:
                self._fins_diag_dialog.cbo_transport.setCurrentIndex(idx_usb)
            self._fins_diag_dialog.show()
            self._fins_diag_dialog.raise_()
            self._fins_diag_dialog.activateWindow()
            return self._fins_diag_dialog

        dlg = FinsDiagDialog(
            ip_address="192.168.250.1",
            sim_mode=sim,
            transport_mode="usb",
            usb_enumerator=self._enumerator,
            usb_transport_factory=self._transport_factory,
            parent=self,
        )
        self._fins_diag_dialog = dlg
        dlg.show()
        return dlg

    @Slot(str)
    def _on_plc_ip_recovered(self, ip_address: str) -> None:
        clean_ip = str(ip_address or "").strip()
        if not clean_ip:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(clean_ip)
        self.usb_dialog.set_ip_copy_result(
            True, t("usb_bench.ip_copied_clipboard", ip=clean_ip)
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._fins_diag_dialog is not None and shiboken6.isValid(self._fins_diag_dialog):
            try:
                self._fins_diag_dialog.close()
            except Exception:
                pass
            self._fins_diag_dialog = None
        if shiboken6.isValid(self.usb_dialog):
            self.usb_dialog.close()
        super().closeEvent(event)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    smoke_test = "--smoke-test" in args
    if not smoke_test:
        log_path = setup_logging()
        install_exception_hooks()
        log_session_banner(log_path, frozen=getattr(sys, "frozen", False))

    app = QApplication.instance() or QApplication(sys.argv)
    assert isinstance(app, QApplication)
    app.setStyle("Fusion")
    app.setApplicationName("SoftHMI-USB")
    load_dark_stylesheet(app)

    try:
        win = UsbBenchWindow(mock_bench=smoke_test)
    except Exception as exc:
        if not smoke_test:
            QMessageBox.critical(None, "SoftHMI-USB Startup Error", str(exc))
        raise

    if smoke_test:
        try:
            assert win.usb_dialog.tbl_devices.rowCount() >= 2, (
                "Smoke test expected synthetic NJ301 + G5 devices in mock bench mode"
            )
            fins_dlg = win.open_fins_usb()
            assert fins_dlg.cbo_transport.currentData() == "usb", (
                "Smoke test expected FinsDiagDialog to default to USB transport"
            )
            fins_dlg.close()
            loaded_forbidden = [
                mod for mod in FORBIDDEN_STANDALONE_MODULES if mod in sys.modules
            ]
            assert not loaded_forbidden, (
                f"Forbidden heavy/CIP modules imported in SoftHMI-USB: {loaded_forbidden}"
            )
            return 0
        finally:
            win.close()

    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
