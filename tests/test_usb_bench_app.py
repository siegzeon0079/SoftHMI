"""Headless tests for the standalone SoftHMI-USB bench application (Phase 18.2d)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT_DIR / "src"
for _p in (ROOT_DIR, SRC_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def test_usb_bench_smoke_test_and_no_heavy_imports() -> None:
    env = dict(os.environ)
    env["QT_QPA_PLATFORM"] = "offscreen"
    res = subprocess.run(
        [sys.executable, str(ROOT_DIR / "usb_bench_main.py"), "--smoke-test"],
        cwd=str(ROOT_DIR),
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"

    spec_text = (ROOT_DIR / "scripts" / "SoftHMI-USB.spec").read_text(encoding="utf-8")
    assert "usb_bench_main.py" in spec_text
    for excluded in ('"pyqtgraph"', '"numpy"', '"aphyt"', '"PySide6.QtDesigner"'):
        assert excluded in spec_text


def test_usb_bench_window_en_es_1024x720_and_fins_usb(qapp: Any) -> None:
    from PySide6.QtWidgets import QApplication

    import usb_bench_main

    win = usb_bench_main.UsbBenchWindow(mock_bench=True)
    try:
        win.resize(1024, 720)
        win.show()
        qapp.processEvents()

        assert win.usb_dialog.btn_close.isHidden()
        assert win.usb_dialog.tbl_devices.rowCount() >= 2

        # Launch USB FINS dialog from header button
        win.btn_fins_usb.click()
        qapp.processEvents()
        fins_dlg = win._fins_diag_dialog
        assert fins_dlg is not None and fins_dlg.isVisible()
        assert fins_dlg.cbo_transport.currentData() == "usb"

        # EN / ES live switching + 1024x720 geometry clearance
        for lang, expected_title_part in (("es", "Banco USB"), ("en", "USB Direct Bench")):
            idx = win.cbo_lang.findData(lang)
            assert idx >= 0
            win.cbo_lang.setCurrentIndex(idx)
            qapp.processEvents()
            assert expected_title_part in win.windowTitle()
            assert win.btn_fins_usb.isVisible() and win.btn_fins_usb.width() > 0
            assert win.cbo_lang.isVisible() and win.cbo_lang.width() > 0
            assert not win.btn_fins_usb.geometry().intersects(win.cbo_lang.geometry())
            assert win.usb_dialog.width() > 0 and win.usb_dialog.height() > 0

        # Recover PLC IP in standalone mode copies to clipboard
        win.usb_dialog.plc_ip_recovered.emit("192.168.250.42")
        qapp.processEvents()
        cb = QApplication.clipboard()
        if cb is not None:
            assert cb.text() == "192.168.250.42"
        assert win.usb_dialog._last_ip_copy_result is not None
        assert win.usb_dialog._last_ip_copy_result[0] is True
    finally:
        win.apply_language("en")
        win.close()
        qapp.processEvents()
        assert win._fins_diag_dialog is None
