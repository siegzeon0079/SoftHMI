"""One-click HTML and Markdown lab report generator for SoftHMI."""

from __future__ import annotations

import base64
import html
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from i18n import get_language, normalize_language, t


@dataclass
class LabReportData:
    """Structured snapshot of station hardware, peaks, trend chart, sequence, and alarms."""

    generated_at: str
    station_title: str
    plc_ip: str
    mode: str
    tag_profile: str
    active_axis: dict[str, Any] = field(default_factory=dict)
    axes: list[dict[str, Any]] = field(default_factory=list)
    smc2_info: dict[str, Any] = field(default_factory=dict)
    display_unit: str = "pls"
    scale_pls_per_unit: float = 1.0
    pulses_per_rev: float = 10_000.0
    peak_vel_display: float = 0.0
    peak_vel_rpm: float = 0.0
    peak_torque_pct: float = 0.0
    sample_count: int = 0
    chart_png_path: Path | None = None
    sequence_steps: list[dict[str, Any]] = field(default_factory=list)
    alarm_records: list[dict[str, Any]] = field(default_factory=list)
    maintenance_summary: list[dict[str, Any]] = field(default_factory=list)
    language: str = ""


def _format_step_target(step: dict[str, Any]) -> str:
    stype = str(step.get("step_type", ""))
    if stype == "MoveRelative":
        return f"{step.get('distance_disp', 0)} @ {step.get('velocity_disp', 0)}"
    if stype == "Dwell":
        return f"{step.get('dwell_s', 0)} s"
    if stype == "WaitTag":
        return f"{step.get('io_tag', '')} {step.get('io_op', '==')} {step.get('io_value', '')}"
    if stype == "JumpIf":
        return (
            f"if {step.get('io_tag', '')} {step.get('io_op', '==')} {step.get('io_value', '')} "
            f"-> #{step.get('jump_step', 1)}"
        )
    return "Home"


def render_lab_report_markdown(data: LabReportData) -> str:
    """Render a complete lab session report in GitHub-flavored Markdown."""
    lang = normalize_language(data.language) if data.language else get_language()
    ax = data.active_axis
    smc2_proj = str(data.smc2_info.get("project_name", "") or "N/A")
    smc2_drv = str(data.smc2_info.get("drive_model", "") or ax.get("drive_model", "R88D-KN02H-ECT"))
    lines = [
        f"# {t('report.title', lang=lang, station=data.station_title)}",
        "",
        f"- **Generated:** {data.generated_at}",
        f"- **Mode / Target:** {data.mode} (`{data.plc_ip}`)",
        f"- **Tag Profile:** `{data.tag_profile}`",
        f"- **Sysmac Project:** `{smc2_proj}` | **Drive:** `{smc2_drv}`",
        f"- **Active Axis:** `{ax.get('axis_id', 'MC_Axis000')}` "
        f"(ECAT Node {ax.get('ecat_node', 1)}, Prefix `{ax.get('tag_prefix', '') or '(none)'}`)",
        "",
        f"## {t('report.telemetry_peaks', lang=lang)}",
        "",
        f"- **Display Unit:** `{data.display_unit}` (`{data.scale_pls_per_unit:g} pls/{data.display_unit}`, "
        f"`{data.pulses_per_rev:,.0f} pls/rev`)",
        f"- **Peak Velocity:** {data.peak_vel_display:,.3f} {data.display_unit}/s ({data.peak_vel_rpm:,.1f} RPM)",
        f"- **Peak Torque:** {data.peak_torque_pct:.1f}% rated",
        f"- **Trend Samples Captured:** {data.sample_count}",
        "",
    ]

    if data.chart_png_path is not None and data.chart_png_path.is_file():
        lines.extend(
            [
                f"## {t('report.trend_heading', lang=lang)}",
                "",
                f"![Trend Chart]({data.chart_png_path.name})",
                "",
            ]
        )

    lines.extend(
        [
            f"## {t('report.configured_axes', lang=lang)}",
            "",
            "| Axis ID | Label | Prefix | ECAT Node | Drive | Unit | pls/rev |",
            "|---|---|---|---|---|---|---|",
        ]
    )
    for item in data.axes:
        lines.append(
            f"| {item.get('axis_id', '')} | {item.get('label', '')} | "
            f"{item.get('tag_prefix', '') or '(none)'} | {item.get('ecat_node', 1)} | "
            f"{item.get('drive_model', '')} | {item.get('display_unit', 'pls')} | "
            f"{float(item.get('pulses_per_rev', 10000.0)):,.0f} |"
        )

    lines.extend(
        [
            "",
            f"## {t('report.sequence_recipe', lang=lang)}",
            "",
            "| # | Step Type | Parameters | Comment |",
            "|---|---|---|---|",
        ]
    )
    if data.sequence_steps:
        for idx, st in enumerate(data.sequence_steps, 1):
            lines.append(
                f"| {idx} | {st.get('step_type', '')} | {_format_step_target(st)} | {st.get('comment', '')} |"
            )
    else:
        lines.append("| — | — | No sequence steps configured | — |")

    lines.extend(
        [
            "",
            f"## {t('report.alarm_history', lang=lang)}",
            "",
            "| Time | Level | Source | Message | Ack |",
            "|---|---|---|---|---|",
        ]
    )
    if data.alarm_records:
        for rec in data.alarm_records:
            ack = "ACK" if rec.get("acknowledged") else ("UNACKED" if rec.get("requires_ack") else "—")
            lines.append(
                f"| {rec.get('timestamp', '')} | {rec.get('level', '')} | "
                f"{rec.get('source', '')} | {rec.get('message', '')} | {ack} |"
            )
    else:
        lines.append("| — | — | — | No alarm entries recorded | — |")

    if data.maintenance_summary:
        lines.extend(
            [
                "",
                f"## {t('report.maint_summary', lang=lang)}",
                "",
                "| Drive | Motor | Component | Usage | Rated Limit | Status |",
                "|---|---|---|---|---|---|",
            ]
        )
        for m in data.maintenance_summary:
            lines.append(
                f"| {m.get('drive_key', '')} ({m.get('drive_model', '')}) | {m.get('motor_model', '')} | "
                f"{m.get('component', '')} | {m.get('usage', '')} | {m.get('limit', '')} | **{m.get('status', '')}** |"
            )

    return "\n".join(lines) + "\n"


def render_lab_report_html(data: LabReportData) -> str:
    """Render a self-contained HTML5 lab report with embedded base64 chart PNG."""
    esc = html.escape
    lang = normalize_language(data.language) if data.language else get_language()
    ax = data.active_axis
    smc2_proj = str(data.smc2_info.get("project_name", "") or "N/A")
    smc2_drv = str(data.smc2_info.get("drive_model", "") or ax.get("drive_model", "R88D-KN02H-ECT"))

    chart_html = "<p class='muted'>No trend chart image captured.</p>"
    if data.chart_png_path is not None and data.chart_png_path.is_file():
        b64 = base64.b64encode(data.chart_png_path.read_bytes()).decode("ascii")
        chart_html = (
            f"<img src='data:image/png;base64,{b64}' "
            f"alt='Velocity and Torque Trend' style='max-width:100%;border-radius:6px;border:1px solid #cbd5e1;'/>"
        )

    axes_rows = "".join(
        "<tr>"
        f"<td>{esc(str(i.get('axis_id', '')))}</td>"
        f"<td>{esc(str(i.get('label', '')))}</td>"
        f"<td>{esc(str(i.get('tag_prefix', '') or '(none)'))}</td>"
        f"<td>{int(i.get('ecat_node', 1) or 1)}</td>"
        f"<td>{esc(str(i.get('drive_model', '')))}</td>"
        f"<td>{esc(str(i.get('display_unit', 'pls')))}</td>"
        f"<td>{float(i.get('pulses_per_rev', 10000.0)):,.0f}</td>"
        "</tr>"
        for i in data.axes
    ) or "<tr><td colspan='7'>No axes configured</td></tr>"

    seq_rows = "".join(
        "<tr>"
        f"<td>{idx}</td>"
        f"<td>{esc(str(st.get('step_type', '')))}</td>"
        f"<td>{esc(_format_step_target(st))}</td>"
        f"<td>{esc(str(st.get('comment', '')))}</td>"
        "</tr>"
        for idx, st in enumerate(data.sequence_steps, 1)
    ) or "<tr><td colspan='4'>No sequence steps configured</td></tr>"

    alarm_rows = "".join(
        "<tr>"
        f"<td>{esc(str(r.get('timestamp', '')))}</td>"
        f"<td>{esc(str(r.get('level', '')))}</td>"
        f"<td>{esc(str(r.get('source', '')))}</td>"
        f"<td>{esc(str(r.get('message', '')))}</td>"
        f"<td>{esc('ACK' if r.get('acknowledged') else ('UNACKED' if r.get('requires_ack') else '—'))}</td>"
        "</tr>"
        for r in data.alarm_records
    ) or "<tr><td colspan='5'>No alarm entries recorded</td></tr>"

    maint_section = ""
    if data.maintenance_summary:
        maint_rows = "".join(
            "<tr>"
            f"<td>{esc(str(m.get('drive_key', '')))} ({esc(str(m.get('drive_model', '')))})</td>"
            f"<td>{esc(str(m.get('motor_model', '')))}</td>"
            f"<td>{esc(str(m.get('component', '')))}</td>"
            f"<td>{esc(str(m.get('usage', '')))}</td>"
            f"<td>{esc(str(m.get('limit', '')))}</td>"
            f"<td><b>{esc(str(m.get('status', '')))}</b></td>"
            "</tr>"
            for m in data.maintenance_summary
        )
        maint_section = (
            f"\n  <h2>{esc(t('report.maint_summary', lang=lang))}</h2>\n"
            "  <table>\n"
            "    <thead><tr><th>Drive</th><th>Motor</th><th>Component</th><th>Usage</th><th>Rated Limit</th><th>Status</th></tr></thead>\n"
            f"    <tbody>{maint_rows}</tbody>\n"
            "  </table>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>{esc(t('report.title', lang=lang, station=data.station_title))}</title>
<style>
  body {{ font-family: Segoe UI, Arial, sans-serif; margin: 28px; color: #0f172a; background: #f8fafc; }}
  h1 {{ margin-bottom: 4px; color: #0f172a; }}
  h2 {{ margin-top: 24px; border-bottom: 2px solid #cbd5e1; padding-bottom: 4px; color: #1e293b; }}
  .muted {{ color: #475569; font-size: 13px; }}
  .cards {{ display: flex; flex-wrap: wrap; gap: 12px; margin: 14px 0; }}
  .card {{ background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 12px 16px; min-width: 180px; }}
  .card .k {{ font-size: 12px; color: #64748b; text-transform: uppercase; }}
  .card .v {{ font-size: 18px; font-weight: 700; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; background: #ffffff; margin-top: 8px; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; }}
  th {{ background: #e2e8f0; }}
  @media print {{ body {{ background: #ffffff; margin: 12px; }} }}
</style>
</head>
<body>
  <h1>{esc(t('report.title', lang=lang, station=data.station_title))}</h1>
  <p class="muted">
    Generated: {esc(data.generated_at)} | Mode: {esc(data.mode)} ({esc(data.plc_ip)}) |
    Profile: {esc(data.tag_profile)} | Sysmac Project: {esc(smc2_proj)} | Drive: {esc(smc2_drv)}
  </p>

  <div class="cards">
    <div class="card"><div class="k">Active Axis</div><div class="v">{esc(str(ax.get('axis_id', 'MC_Axis000')))}</div></div>
    <div class="card"><div class="k">Peak Velocity</div><div class="v">{data.peak_vel_display:,.3f} {esc(data.display_unit)}/s ({data.peak_vel_rpm:,.1f} RPM)</div></div>
    <div class="card"><div class="k">Peak Torque</div><div class="v">{data.peak_torque_pct:.1f}%</div></div>
    <div class="card"><div class="k">Unit Scaling</div><div class="v">{data.scale_pls_per_unit:g} pls/{esc(data.display_unit)}</div></div>
    <div class="card"><div class="k">Samples</div><div class="v">{data.sample_count}</div></div>
  </div>

  <h2>{esc(t('report.trend_heading', lang=lang))}</h2>
  {chart_html}

  <h2>{esc(t('report.configured_axes', lang=lang))}</h2>
  <table>
    <thead><tr><th>Axis ID</th><th>Label</th><th>Prefix</th><th>ECAT Node</th><th>Drive</th><th>Unit</th><th>pls/rev</th></tr></thead>
    <tbody>{axes_rows}</tbody>
  </table>

  <h2>{esc(t('report.sequence_recipe', lang=lang))}</h2>
  <table>
    <thead><tr><th>#</th><th>Step Type</th><th>Parameters</th><th>Comment</th></tr></thead>
    <tbody>{seq_rows}</tbody>
  </table>

  <h2>{esc(t('report.alarm_history', lang=lang))}</h2>
  <table>
    <thead><tr><th>Time</th><th>Level</th><th>Source</th><th>Message</th><th>Ack</th></tr></thead>
    <tbody>{alarm_rows}</tbody>
  </table>{maint_section}
</body>
</html>
"""


def export_lab_report(data: LabReportData, target_path: Path) -> Path:
    """Write a lab report to ``.html`` or ``.md`` based on file extension."""
    out = Path(target_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.suffix.lower() in (".md", ".markdown"):
        content = render_lab_report_markdown(data)
    else:
        content = render_lab_report_html(data)
    out.write_text(content, encoding="utf-8")
    return out
