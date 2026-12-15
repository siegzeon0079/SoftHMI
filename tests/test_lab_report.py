"""Tests for One-Click HTML/Markdown Lab Report Generator (v1.1.0)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from lab_report import (  # noqa: E402
    LabReportData,
    export_lab_report,
    render_lab_report_html,
    render_lab_report_markdown,
)
from main import SoftHMIController  # noqa: E402


def test_render_html_and_markdown_escapes_and_embeds_chart(tmp_path: Path) -> None:
    fake_png = tmp_path / "chart.png"
    fake_png.write_bytes(b"\x89PNG\r\n\x1a\nfakepng")

    data = LabReportData(
        generated_at="2026-12-14 07:30:00",
        station_title="Cell <1> & Test",
        plc_ip="192.168.250.1",
        mode="Simulation Mode",
        tag_profile="Test Ladder (Section0)",
        active_axis={"axis_id": "MC_Axis000", "ecat_node": 2, "tag_prefix": "", "drive_model": "R88D-KN02H-ECT"},
        axes=[{"axis_id": "MC_Axis000", "label": "Axis 0", "tag_prefix": "", "ecat_node": 2, "drive_model": "R88D-KN02H-ECT", "display_unit": "mm", "pulses_per_rev": 10000.0}],
        smc2_info={"project_name": "sample_project", "drive_model": "R88D-KN02H-ECT"},
        display_unit="mm",
        scale_pls_per_unit=100.0,
        pulses_per_rev=10000.0,
        peak_vel_display=250.5,
        peak_vel_rpm=1503.0,
        peak_torque_pct=42.5,
        sample_count=120,
        chart_png_path=fake_png,
        sequence_steps=[{"step_type": "MoveRelative", "distance_disp": 100.0, "velocity_disp": 50.0, "comment": "Step 1"}],
        alarm_records=[{"timestamp": "07:29:59", "level": "INFO", "source": "HMI", "message": "Ready <ok>", "requires_ack": False, "acknowledged": False}],
    )

    html_out = render_lab_report_html(data)
    assert "Cell &lt;1&gt; &amp; Test" in html_out
    assert "Ready &lt;ok&gt;" in html_out
    assert "data:image/png;base64," in html_out
    assert "250.500 mm/s" in html_out

    md_out = render_lab_report_markdown(data)
    assert "# SoftHMI Lab Report — Cell <1> & Test" in md_out
    assert "![Trend Chart](chart.png)" in md_out
    assert "MoveRelative" in md_out

    out_file = export_lab_report(data, tmp_path / "out.html")
    assert out_file.is_file()


def test_controller_export_lab_report_html_and_markdown(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and (ctrl._conn_state != "sim" or len(ctrl._time_buf) < 2):
            app.processEvents()
            time.sleep(0.02)

        html_path = ctrl.export_lab_report(tmp_path / "session_report.html")
        assert html_path.is_file()
        html_txt = html_path.read_text(encoding="utf-8")
        assert "data:image/png;base64," in html_txt
        assert "SoftHMI Lab Report" in html_txt
        assert not (tmp_path / "._session_report_tmp_trend.png").exists()

        md_path = ctrl.export_lab_report(tmp_path / "session_report.md")
        assert md_path.is_file()
        assert (tmp_path / "session_report_trend.png").is_file()
        md_txt = md_path.read_text(encoding="utf-8")
        assert "![Trend Chart](session_report_trend.png)" in md_txt
        assert any(r.source == "REPORT" for r in ctrl._alarm_mgr.records)
    finally:
        ctrl.shutdown()
