"""Tests for Phase 7: English / Spanish (EN / ES) localization and 1024x720 clearance."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication, QTabWidget

from config_manager import DEFAULT_UI_CUSTOMIZATION, ConfigManager
from drive_snapshots import DriveSnapshot, diff_drive_snapshots, export_diff_markdown
from error_codes import decode_error_id, format_fault_banner
from i18n import CATALOGS, set_language, t
from lab_report import LabReportData, render_lab_report_html, render_lab_report_markdown
from main import SoftHMIController
from smc2_reader import lookup_g5_param

_PLACEHOLDER_RE = re.compile(r"\{([A-Za-z0-9_]+)\}")


def test_i18n_catalog_key_and_placeholder_parity() -> None:
    en = CATALOGS["en"]
    es = CATALOGS["es"]
    assert set(en) == set(es)
    for k in en:
        assert set(_PLACEHOLDER_RE.findall(en[k])) == set(_PLACEHOLDER_RE.findall(es[k])), k


def test_config_language_persistence_and_fallback(tmp_path: Path) -> None:
    cfg_path = tmp_path / "cfg.json"
    mgr = ConfigManager(cfg_path)
    cfg = mgr.load()
    assert cfg["language"] == "en"
    assert set(cfg["operator_lock"]) == {"enabled", "pin"}

    cfg["language"] = "es"
    mgr.save(cfg)
    reloaded = mgr.load()
    assert reloaded["language"] == "es"
    assert set(reloaded["operator_lock"]) == {"enabled", "pin"}

    reloaded["language"] = "fr"
    mgr.save(reloaded)
    assert mgr.load()["language"] == "en"


def test_error_codes_categories_and_reports_in_spanish(tmp_path: Path) -> None:
    try:
        set_language("es")
        err = decode_error_id(0x5430)
        assert err is not None
        assert "Límite de software" in err.name
        banner = format_fault_banner(True, False, 0x5430)
        assert "ERROR DE EJE" in banner
        assert "Pulse RESET FALLA" in banner

        _, _, cat = lookup_g5_param("Pn100")
        assert cat == "Ganancia"

        data = LabReportData(
            generated_at="2026-12-14 12:30:00",
            station_title="Estación 1",
            plc_ip="192.168.250.1",
            mode="Simulación",
            tag_profile="Test Ladder (Section0)",
            language="es",
        )
        md = render_lab_report_markdown(data)
        html_out = render_lab_report_html(data)
        assert "Informe de Laboratorio SoftHMI" in md
        assert "Informe de Laboratorio SoftHMI" in html_out

        b = DriveSnapshot(parameters={"Pn100": "39"})
        tgt = DriveSnapshot(parameters={"Pn100": "50"})
        diff_path = export_diff_markdown(b, tgt, diff_drive_snapshots(b, tgt), tmp_path / "diff.md")
        diff_txt = diff_path.read_text(encoding="utf-8")
        assert t("diff.title", lang="es") in diff_txt
    finally:
        set_language("en")


def test_live_spanish_switch_label_overrides_and_1024x720_clearance(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        tabs = ctrl.window.findChild(QTabWidget, "tab_main")
        assert tabs is not None

        # Custom label override must be preserved when switching to Spanish
        ui_cfg = dict(DEFAULT_UI_CUSTOMIZATION)
        ui_cfg["label_overrides"] = {"btn_home": "Custom Home"}
        ctrl.apply_ui_customization(ui_cfg, persist=False)

        ctrl.apply_language("es", persist=False)
        app.processEvents()
        assert tabs.tabText(0) == t("tab.motion", lang="es")
        assert ctrl.btn_connect.text() == "Conectar"
        assert ctrl.btn_operator_lock.text() == "Ing"
        assert ctrl.btn_home.text() == "Custom Home"
        assert ctrl.btn_reset.text() == "RESET FALLA (MC_Reset)"
        assert ctrl.btn_open_designer.x() + ctrl.btn_open_designer.width() <= ctrl.window.width()

        # Verify touch mode at 1024x720 in Spanish
        ui_cfg["touch_mode"] = True
        ctrl.apply_ui_customization(ui_cfg, persist=False)
        ctrl.apply_language("es", persist=False)
        app.processEvents()
        assert ctrl.btn_connect.width() > 40
        assert ctrl.btn_operator_lock.x() + ctrl.btn_operator_lock.width() <= ctrl.window.width()

        # Switch back to English cleanly
        ctrl.apply_language("en", persist=False)
        assert ctrl.btn_connect.text() == "Connect"
        assert ctrl.btn_operator_lock.text() == "Eng"
    finally:
        set_language("en")
        ctrl.shutdown()
