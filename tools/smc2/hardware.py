"""Clean-room hardware, PLC task, and axis settings inspector for ``.smc2`` archives.

Relies strictly on plain UTF-8 XML inside ``.oem``, ``<guid>.drive``,
``<guid>.xml`` (``NexTask``), and ``Project.axes()``. Never parses binary
``.dat`` blobs or CAD mesh payloads (compatible with ``skip_cad_payloads=True``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from xml.etree.ElementTree import ParseError

from .models import AxisInfo, Project, _safe_xml_fromstring


@dataclass
class PlcTaskInfo:
    """Metadata for a single PLC ``NexTask`` entity."""

    name: str
    entity_id: str
    xml_entry: str = ""
    period_us: int | None = None
    period_ms: float | None = None
    priority: int | None = None
    cycle_time_over_detection: str = ""
    timeout_us: int | None = None
    timeout_ms: float | None = None
    variable_access_time_ratio: str = ""
    programs: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ServoDriveInfo:
    """Metadata for a ``Device`` entity and optional ``<guid>.drive`` XML descriptor."""

    name: str
    subtype: str
    entity_id: str
    drive_entry: str = ""
    drive_type: str = ""
    family: str = ""
    subfamily: str = ""
    model: str = ""
    firmware: str = ""
    motor_model: str | None = None
    has_drive_xml: bool = False


@dataclass
class HardwareSummary:
    """Combined controller, PLC task, servo drive/device, and axis inspection summary."""

    project_name: str
    controller: str
    version: str
    var_formats: list[str]
    ladder_formats: list[str]
    tasks: list[PlcTaskInfo]
    drives: list[ServoDriveInfo]
    axes: list[AxisInfo]

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary to a JSON-compatible dictionary."""
        return {
            "project_name": self.project_name,
            "controller": self.controller,
            "version": self.version,
            "var_formats": list(self.var_formats),
            "ladder_formats": list(self.ladder_formats),
            "tasks": [asdict(task) for task in self.tasks],
            "drives": [asdict(drive) for drive in self.drives],
            "axes": [asdict(axis) for axis in self.axes],
        }


def _parse_int(value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _us_to_ms(value_us: int | None) -> float | None:
    if value_us is None:
        return None
    return value_us / 1000.0


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _resolve_entry(
    entries: dict[str, bytes],
    by_lower_stem: dict[tuple[str, str], tuple[str, bytes]],
    oem_dir: str,
    entity_id: str,
    ext: str,
) -> tuple[str, bytes | None]:
    expected = f"{oem_dir}/{entity_id}.{ext}" if oem_dir else f"{entity_id}.{ext}"
    if expected in entries:
        return expected, entries[expected]
    found = by_lower_stem.get((entity_id.lower(), ext.lower()))
    if found is not None:
        return found[0], found[1]
    return expected, None


def _parse_task_xml(task: PlcTaskInfo, raw: bytes) -> None:
    try:
        root = _safe_xml_fromstring(raw)
    except (ParseError, UnicodeDecodeError):
        return

    for el in root.iter():
        if _local_tag(el.tag) == "GeneralSettingsData":
            period_us = _parse_int(el.attrib.get("TaskExecutionCondition"))
            timeout_us = _parse_int(el.attrib.get("TimeOutValue"))
            task.period_us = period_us
            task.period_ms = _us_to_ms(period_us)
            task.priority = _parse_int(el.attrib.get("ExecutionPriority"))
            task.cycle_time_over_detection = (el.attrib.get("CycleTimeOverDetection") or "").strip()
            task.timeout_us = timeout_us
            task.timeout_ms = _us_to_ms(timeout_us)
            task.variable_access_time_ratio = (el.attrib.get("VariableAccessTimeRatio") or "").strip()
            break

    programs: list[dict[str, Any]] = []
    for el in root.iter():
        if _local_tag(el.tag) != "AssociatedProgramData":
            continue
        prog_name = (el.attrib.get("ProgramName") or "").strip()
        inst_name = (el.attrib.get("InstanceName") or "").strip()
        if not prog_name and not inst_name:
            continue
        programs.append(
            {
                "program_name": prog_name,
                "instance_name": inst_name,
                "startup_setting": (el.attrib.get("StartupSetting") or "").strip(),
                "sequence_number": _parse_int(el.attrib.get("SequenceNumber")),
            }
        )
    if programs:
        programs.sort(
            key=lambda p: (
                p["sequence_number"] is None,
                p["sequence_number"] if p["sequence_number"] is not None else 0,
                p["program_name"].lower(),
            )
        )
        task.programs = programs


def _parse_drive_xml(drive: ServoDriveInfo, raw: bytes) -> None:
    try:
        root = _safe_xml_fromstring(raw)
    except (ParseError, UnicodeDecodeError):
        return

    for el in root.iter():
        if _local_tag(el.tag) != "driveInformation":
            continue
        drive.has_drive_xml = True
        drive.drive_type = (el.attrib.get("driveType") or "").strip()
        drive.family = (el.attrib.get("family") or "").strip()
        drive.subfamily = (el.attrib.get("subfamily") or "").strip()
        drive.model = (el.attrib.get("model") or "").strip()
        drive.firmware = (el.attrib.get("firmware") or "").strip()
        motor_attr = (
            el.attrib.get("motor")
            or el.attrib.get("motorModel")
            or el.attrib.get("MotorModel")
            or ""
        ).strip()
        drive.motor_model = motor_attr or None
        break


def inspect_hardware(project: Project) -> HardwareSummary:
    """Inspect controller metadata, PLC tasks, devices/servo drives, and axes."""
    meta = project.project_metadata()
    all_entries = project._iter_entries()
    entry_map = dict(all_entries)
    by_lower_stem: dict[tuple[str, str], tuple[str, bytes]] = {}
    for name, raw in all_entries:
        base = name.rsplit("/", 1)[-1]
        if "." not in base:
            continue
        stem, ext = base.rsplit(".", 1)
        by_lower_stem.setdefault((stem.lower(), ext.lower()), (name, raw))

    tasks: list[PlcTaskInfo] = []
    drives: list[ServoDriveInfo] = []
    seen_task_ids: set[str] = set()
    seen_drive_ids: set[str] = set()

    for name, raw in all_entries:
        if not name.lower().endswith(".oem"):
            continue
        oem_dir = name.rsplit("/", 1)[0] if "/" in name else ""
        try:
            root = _safe_xml_fromstring(raw)
        except (ParseError, UnicodeDecodeError):
            continue

        for ent in root.iter("Entity"):
            etype = ent.attrib.get("type", "")
            eid = (ent.attrib.get("id") or "").strip()
            ename = (ent.attrib.get("name") or "").strip()
            if not eid:
                continue

            if etype == "NexTask":
                key = eid.lower()
                if key in seen_task_ids:
                    continue
                seen_task_ids.add(key)
                xml_path, xml_raw = _resolve_entry(entry_map, by_lower_stem, oem_dir, eid, "xml")
                task = PlcTaskInfo(
                    name=ename or eid,
                    entity_id=eid,
                    xml_entry=xml_path if xml_raw is not None else "",
                )
                if xml_raw is not None:
                    _parse_task_xml(task, xml_raw)
                if not task.programs:
                    fallback_progs: list[dict[str, Any]] = []
                    for child in ent.iter("Entity"):
                        if child is ent or child.attrib.get("type") != "NexAssociatedProgram":
                            continue
                        aname = (child.attrib.get("name") or "").strip()
                        if aname:
                            fallback_progs.append(
                                {
                                    "program_name": aname,
                                    "instance_name": aname,
                                    "startup_setting": "",
                                    "sequence_number": None,
                                }
                            )
                    if fallback_progs:
                        task.programs = fallback_progs
                tasks.append(task)

            elif etype == "Device":
                key = eid.lower()
                if key in seen_drive_ids:
                    continue
                seen_drive_ids.add(key)
                subtype = (ent.attrib.get("subtype") or "").strip()
                drive_path, drive_raw = _resolve_entry(entry_map, by_lower_stem, oem_dir, eid, "drive")
                drive = ServoDriveInfo(
                    name=ename or eid,
                    subtype=subtype,
                    entity_id=eid,
                    drive_entry=drive_path if drive_raw is not None else "",
                )
                if drive_raw is not None:
                    _parse_drive_xml(drive, drive_raw)
                drives.append(drive)

    axes = project.axes()
    return HardwareSummary(
        project_name=project.path.name,
        controller=str(meta.get("controller") or ""),
        version=str(meta.get("version") or ""),
        var_formats=list(meta.get("var_formats") or []),
        ladder_formats=list(meta.get("ladder_formats") or []),
        tasks=tasks,
        drives=drives,
        axes=axes,
    )


def format_hardware_report(summary: HardwareSummary) -> str:
    """Format a human-readable hardware, task, and axis settings report."""
    lines: list[str] = []
    ctrl = f"{summary.controller} {summary.version}".strip() or "unknown"
    fmts = "/".join(summary.var_formats + summary.ladder_formats)
    header = f"Project: {summary.project_name} | Controller: {ctrl}"
    if fmts:
        header += f" | Formats: {fmts}"
    lines.append(header)

    lines.append(f"\nPLC Tasks ({len(summary.tasks)}):")
    if not summary.tasks:
        lines.append("  (none)")
    else:
        for task in summary.tasks:
            period_s = f"{task.period_ms:g} ms" if task.period_ms is not None else "n/a"
            prio_s = str(task.priority) if task.priority is not None else "n/a"
            timeout_s = f"{task.timeout_ms:g} ms" if task.timeout_ms is not None else "n/a"
            bits = [f"period={period_s}", f"priority={prio_s}", f"timeout={timeout_s}"]
            if task.cycle_time_over_detection:
                bits.append(f"overrun={task.cycle_time_over_detection}")
            if task.variable_access_time_ratio:
                bits.append(f"varRatio={task.variable_access_time_ratio}")
            lines.append(f"  - {task.name}: {', '.join(bits)}")
            if task.programs:
                prog_desc = ", ".join(
                    f"{p['program_name']}"
                    + (f" ({p['startup_setting']})" if p.get("startup_setting") else "")
                    for p in task.programs
                )
                lines.append(f"      programs: {prog_desc}")

    lines.append(f"\nDevices / Servo Drives ({len(summary.drives)}):")
    if not summary.drives:
        lines.append("  (none)")
    else:
        for drv in summary.drives:
            if drv.has_drive_xml:
                parts = [
                    drv.drive_type or "Drive",
                    f"model={drv.model}" if drv.model else "",
                    f"family={drv.family}" if drv.family else "",
                    f"fw={drv.firmware}" if drv.firmware else "",
                    f"motor={drv.motor_model}" if drv.motor_model else "",
                ]
                detail = ", ".join(p for p in parts if p)
                lines.append(f"  - {drv.name} [{drv.subtype or 'Device'}]: {detail}")
            else:
                lines.append(f"  - {drv.name} [{drv.subtype or 'Device'}]")

    lines.append(f"\nMotion Axes ({len(summary.axes)}):")
    if not summary.axes:
        lines.append("  (none)")
    else:
        for ax in summary.axes:
            unit = ax.unit or ""
            limits = f"{ax.soft_limit_neg}..{ax.soft_limit_pos} {unit}".strip()
            lines.append(
                f"  - [{ax.axis_number}] {ax.name} ({ax.axis_type}, {ax.use_axis}): "
                f"unit={unit or 'n/a'}, ppr={ax.pulses_per_rev or 'n/a'}, trv/rev={ax.travel_per_rev or 'n/a'}, "
                f"vel={ax.max_velocity or 'n/a'}, jog={ax.max_jog_velocity or 'n/a'}, "
                f"acc/dec={ax.max_accel or 'n/a'}/{ax.max_decel or 'n/a'}, "
                f"torque={ax.max_torque_pos or 'n/a'}/{ax.max_torque_neg or 'n/a'}, "
                f"limits={limits} ({ax.soft_limit_mode or 'n/a'}), "
                f"home={ax.homing_mode or 'n/a'}@{ax.homing_velocity or 'n/a'}, "
                f"count={ax.count_mode or 'n/a'}, enc={ax.encoder_type or 'n/a'}"
            )

    return "\n".join(lines)
