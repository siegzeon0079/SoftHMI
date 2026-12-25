"""Clean-room hardware, PLC task, and axis settings inspector for ``.smc2`` archives.

Relies strictly on plain UTF-8 XML inside ``.oem``, ``<guid>.drive``,
``<guid>.xml`` (``NexTask``, ``Servo``, controller, and ``PC21ConfigurationSubstance``),
and ``Project.axes()``. Never parses binary ``.dat`` blobs or CAD mesh payloads
(compatible with ``skip_cad_payloads=True``).
"""

from __future__ import annotations

import json
import re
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
    """Metadata for a ``Device`` or ``Servo`` entity and optional XML descriptor."""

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
    node_address: str = ""
    ip_address: str = ""
    param_count: int = 0


@dataclass
class RackUnitInfo:
    """Metadata for a single slot in a ``PC21ConfigurationSubstance`` rack XML."""

    unit_type: str = ""
    model: str = ""
    rack_index: int = 0
    slot_index: int = 0
    entity_id: str = ""


@dataclass
class HardwareSummary:
    """Combined controller, PLC task, servo drive/device, rack unit, and axis summary."""

    project_name: str
    controller: str
    version: str
    var_formats: list[str]
    ladder_formats: list[str]
    tasks: list[PlcTaskInfo]
    drives: list[ServoDriveInfo]
    axes: list[AxisInfo]
    rack_units: list[RackUnitInfo] = field(default_factory=list)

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
            "rack_units": [asdict(unit) for unit in self.rack_units],
        }


def _safe_export_project_name(project_name: str) -> str:
    """Remove filesystem/archive path components from exported project names."""
    text = str(project_name or "").strip()
    text = text.replace("\\", "/")
    text = text.rsplit("/", 1)[-1]
    text = re.sub(r"\.(smc2|zip)$", "", text, flags=re.IGNORECASE)
    return text or "—"


def _axis_export(axis: AxisInfo) -> dict[str, Any]:
    return {
        "name": axis.name or "—",
        "axis_number": axis.axis_number,
        "axis_type": axis.axis_type or "—",
        "output_device": axis.output_device or "—",
        "unit": axis.unit or "—",
        "max_velocity": axis.max_velocity or "—",
        "max_jog_velocity": axis.max_jog_velocity or "—",
        "max_accel": axis.max_accel or "—",
        "max_decel": axis.max_decel or "—",
        "soft_limit_neg": axis.soft_limit_neg or "—",
        "soft_limit_pos": axis.soft_limit_pos or "—",
        "homing_mode": axis.homing_mode or "—",
        "count_mode": axis.count_mode or "—",
        "encoder_type": axis.encoder_type or "—",
    }


def hardware_summary_to_json(summary: HardwareSummary) -> str:
    """Return a deterministic, path-free JSON topology export."""
    rack_units = sorted(summary.rack_units, key=lambda unit: (unit.rack_index, unit.slot_index))
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "project_name": _safe_export_project_name(summary.project_name),
        "controller": summary.controller or "—",
        "version": summary.version or "—",
        "rack_units": [
            {
                "rack_index": unit.rack_index,
                "slot_index": unit.slot_index,
                "unit_type": unit.unit_type or "—",
                "model": unit.model or "—",
            }
            for unit in rack_units
        ],
        "drives": [
            {
                "node_address": drive.node_address or "—",
                "name": drive.name or "—",
                "subtype": drive.subtype or "—",
                "drive_type": drive.drive_type or "—",
                "family": drive.family or "—",
                "model": drive.model or "—",
                "firmware": drive.firmware or "—",
                "ip_address": drive.ip_address or "—",
                "motor_model": drive.motor_model or "—",
                "param_count": drive.param_count,
            }
            for drive in summary.drives
        ],
        "tasks": [
            {
                "name": task.name or "—",
                "period_us": task.period_us,
                "period_ms": task.period_ms,
                "priority": task.priority,
                "timeout_ms": task.timeout_ms,
                "programs": [dict(program) for program in task.programs],
            }
            for task in summary.tasks
        ],
        "axes": [_axis_export(axis) for axis in summary.axes],
    }
    return json.dumps(data, indent=2, ensure_ascii=False)


def _markdown_value(value: Any) -> str:
    return str(value if value not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")


def hardware_summary_to_markdown(summary: HardwareSummary) -> str:
    """Return a clean, self-contained Markdown topology report."""
    lines = [
        "# Hardware & Rack Topology",
        "",
        "## Controller Identity",
        "",
        f"- Project: {_markdown_value(_safe_export_project_name(summary.project_name))}",
        f"- Controller: {_markdown_value(summary.controller)}",
        f"- Version: {_markdown_value(summary.version)}",
        f"- Rack Units: {len(summary.rack_units)}",
        f"- EtherCAT / Servo Drives: {len(summary.drives)}",
        f"- PLC Tasks: {len(summary.tasks)}",
        f"- Axes: {len(summary.axes)}",
        "",
        "## CPU Rack Units",
        "",
        "| Rack | Slot | Unit Type | Model |",
        "| --- | --- | --- | --- |",
    ]
    rack_units = sorted(summary.rack_units, key=lambda unit: (unit.rack_index, unit.slot_index))
    if rack_units:
        for unit in rack_units:
            lines.append(
                f"| {_markdown_value(unit.rack_index)} | {_markdown_value(unit.slot_index)} "
                f"| {_markdown_value(unit.unit_type)} | {_markdown_value(unit.model)} |"
            )
    else:
        lines.append("| — | — | None | — |")

    lines.extend(
        [
            "",
            "## EtherCAT / Servo Drives",
            "",
            "| Node Address | Name | Type / Subtype | Model / Family | Firmware / IP | Motor | Param Count |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    if summary.drives:
        for drive in summary.drives:
            model_family = (
                f"{drive.model} ({drive.family})"
                if drive.model and drive.family
                else drive.model or drive.family or "—"
            )
            firmware_ip = (
                f"{drive.firmware} ({drive.ip_address})"
                if drive.firmware and drive.ip_address
                else drive.firmware or drive.ip_address or "—"
            )
            lines.append(
                f"| {_markdown_value(drive.node_address)} | {_markdown_value(drive.name)} "
                f"| {_markdown_value(drive.drive_type or drive.subtype)} "
                f"| {_markdown_value(model_family)} | {_markdown_value(firmware_ip)} "
                f"| {_markdown_value(drive.motor_model)} | {_markdown_value(drive.param_count)} |"
            )
    else:
        lines.append("| — | — | None | — | — | — | — |")

    lines.extend(
        [
            "",
            "## Axes",
            "",
            "| Name | Number | Type | Output Device | Unit | Soft Limit Neg | Soft Limit Pos |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    if summary.axes:
        for axis in summary.axes:
            lines.append(
                f"| {_markdown_value(axis.name)} | {_markdown_value(axis.axis_number)} "
                f"| {_markdown_value(axis.axis_type)} | {_markdown_value(axis.output_device)} "
                f"| {_markdown_value(axis.unit)} | {_markdown_value(axis.soft_limit_neg)} "
                f"| {_markdown_value(axis.soft_limit_pos)} |"
            )
    else:
        lines.append("| — | — | None | — | — | — | — |")
    return "\n".join(lines) + "\n"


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


def _child_text(parent: Any, local_name: str) -> str:
    for child in parent.iter():
        if child is parent:
            continue
        if _local_tag(child.tag) == local_name:
            return (child.text or "").strip()
    return ""


def _is_controller_subtype(subtype: str) -> bool:
    return subtype.strip().upper().startswith(("NJ", "NX", "NY"))


def _parse_servo_xml(drive: ServoDriveInfo, raw: bytes) -> bool:
    """Parse Accurax G5 ``<Servo>`` NexECAT XML into ``drive``. Returns True if matched."""
    try:
        root = _safe_xml_fromstring(raw)
    except (ParseError, UnicodeDecodeError):
        return False

    servo_el = root if _local_tag(root.tag) == "Servo" else None
    if servo_el is None:
        for el in root.iter():
            if _local_tag(el.tag) == "Servo":
                servo_el = el
                break
    if servo_el is None:
        return False

    drive.has_drive_xml = True

    device_name = _child_text(servo_el, "DeviceName")
    if device_name:
        drive.name = device_name

    model = _child_text(servo_el, "Model") or _child_text(servo_el, "TypeName")
    if model:
        drive.model = model

    family = _child_text(servo_el, "Family")
    if family:
        drive.family = family

    firmware = _child_text(servo_el, "Firmware")
    if firmware:
        drive.firmware = firmware

    for el in servo_el.iter():
        tag = _local_tag(el.tag)
        if tag == "Address" and not drive.node_address:
            drive.node_address = (el.attrib.get("Value") or el.text or "").strip()
        elif tag == "Drive" and not drive.drive_type:
            for sub in el.iter():
                if _local_tag(sub.tag) == "Type":
                    type_name = (sub.attrib.get("Name") or "").strip()
                    if type_name:
                        drive.drive_type = type_name
                        break
        elif tag == "ParameterCollection":
            drive.param_count += sum(
                1 for sub in el if _local_tag(sub.tag) == "Parameter"
            )

    if not drive.drive_type:
        drive.drive_type = "Servo"
    return True


def _parse_controller_xml(drive: ServoDriveInfo, raw: bytes) -> bool:
    """Parse controller ``<guid>.xml`` into ``drive``. Returns True if matched."""
    try:
        root = _safe_xml_fromstring(raw)
    except (ParseError, UnicodeDecodeError):
        return False

    ctrl_el = root if _local_tag(root.tag) == "Controller" else None
    if ctrl_el is None:
        for el in root.iter():
            if _local_tag(el.tag) == "Controller":
                ctrl_el = el
                break
    if ctrl_el is None:
        return False

    model_name = _child_text(ctrl_el, "ModelName")
    model_detail = _child_text(ctrl_el, "ModelDetail")
    if model_name:
        drive.model = f"{model_name}-{model_detail}" if model_detail else model_name

    major = _child_text(ctrl_el, "MajorVersion")
    minor = _child_text(ctrl_el, "MinorVersion")
    revision = _child_text(ctrl_el, "Revision")
    if major:
        drive.firmware = f"v{major}.{minor or '0'}.{revision or '0'}"

    ip_addr = _child_text(ctrl_el, "CommsRemortIPAddress")
    if ip_addr:
        drive.ip_address = ip_addr

    drive.drive_type = "Controller"
    drive.family = drive.family or drive.subtype or "Nex"
    return bool(model_name or major or ip_addr)


def _parse_rack_xml(entity_id: str, raw: bytes) -> list[RackUnitInfo]:
    """Parse ``PC21ConfigurationSubstance`` ``<UnitList><Rack><Slot .../>`` XML."""
    try:
        root = _safe_xml_fromstring(raw)
    except (ParseError, UnicodeDecodeError):
        return []

    units: list[RackUnitInfo] = []
    rack_idx = 0
    for el in root.iter():
        if _local_tag(el.tag) != "Rack":
            continue
        r_attr = (
            el.attrib.get("No")
            or el.attrib.get("RackNo")
            or el.attrib.get("Index")
        )
        r_num = _parse_int(r_attr)
        cur_rack = r_num if r_num is not None else rack_idx
        slot_idx = 0
        for child in el.iter():
            if _local_tag(child.tag) != "Slot":
                continue
            s_attr = (
                child.attrib.get("No")
                or child.attrib.get("SlotNo")
                or child.attrib.get("Index")
            )
            s_num = _parse_int(s_attr)
            cur_slot = s_num if s_num is not None else slot_idx
            unit_type = (child.attrib.get("UnitType") or "").strip()
            model = (child.attrib.get("MdlNm") or "").strip()
            if unit_type or model:
                units.append(
                    RackUnitInfo(
                        unit_type=unit_type,
                        model=model,
                        rack_index=cur_rack,
                        slot_index=cur_slot,
                        entity_id=entity_id,
                    )
                )
            slot_idx += 1
        rack_idx += 1
    return units


def inspect_hardware(project: Project) -> HardwareSummary:
    """Inspect controller metadata, PLC tasks, devices/servo drives, rack units, and axes."""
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
    rack_units: list[RackUnitInfo] = []
    seen_task_ids: set[str] = set()
    seen_drive_ids: set[str] = set()
    seen_rack_ids: set[str] = set()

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
                if not drive.has_drive_xml and _is_controller_subtype(subtype):
                    ctrl_path, ctrl_raw = _resolve_entry(entry_map, by_lower_stem, oem_dir, eid, "xml")
                    parsed_ctrl = False
                    if ctrl_raw is not None:
                        parsed_ctrl = _parse_controller_xml(drive, ctrl_raw)
                        if parsed_ctrl:
                            drive.drive_entry = ctrl_path
                    if not parsed_ctrl:
                        meta_ctrl = str(meta.get("controller") or "").strip()
                        meta_ver = str(meta.get("version") or "").strip()
                        if meta_ctrl:
                            drive.drive_type = "Controller"
                            drive.model = meta_ctrl
                            drive.family = subtype or "Nex"
                            drive.firmware = meta_ver
                drives.append(drive)

            elif etype == "Servo":
                key = eid.lower()
                if key in seen_drive_ids:
                    continue
                seen_drive_ids.add(key)
                subtype = (ent.attrib.get("subtype") or "").strip()
                xml_path, xml_raw = _resolve_entry(entry_map, by_lower_stem, oem_dir, eid, "xml")
                drive = ServoDriveInfo(
                    name=ename or eid,
                    subtype=subtype,
                    entity_id=eid,
                    drive_entry=xml_path if xml_raw is not None else "",
                    drive_type="Servo",
                )
                if xml_raw is not None:
                    _parse_servo_xml(drive, xml_raw)
                drives.append(drive)

            elif (
                etype == "NexPC21Configuration"
                or (ent.attrib.get("subtype") or "").strip() == "PC21ConfigurationSubstance"
            ):
                key = eid.lower()
                if key in seen_rack_ids:
                    continue
                seen_rack_ids.add(key)
                _rack_path, rack_raw = _resolve_entry(entry_map, by_lower_stem, oem_dir, eid, "xml")
                if rack_raw is not None:
                    rack_units.extend(_parse_rack_xml(eid, rack_raw))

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
        rack_units=rack_units,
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
            if drv.has_drive_xml or drv.model or drv.drive_type or drv.firmware or drv.ip_address:
                parts = [
                    drv.drive_type or "Drive",
                    f"model={drv.model}" if drv.model else "",
                    f"family={drv.family}" if drv.family else "",
                    f"fw={drv.firmware}" if drv.firmware else "",
                    f"addr={drv.node_address}" if drv.node_address else "",
                    f"ip={drv.ip_address}" if drv.ip_address else "",
                    f"params={drv.param_count}" if drv.param_count else "",
                    f"motor={drv.motor_model}" if drv.motor_model else "",
                ]
                detail = ", ".join(p for p in parts if p)
                lines.append(f"  - {drv.name} [{drv.subtype or 'Device'}]: {detail}")
            else:
                lines.append(f"  - {drv.name} [{drv.subtype or 'Device'}]")

    if summary.rack_units:
        lines.append(f"\nCPU / IO Rack Units ({len(summary.rack_units)}):")
        for unit in summary.rack_units:
            model_s = unit.model or "n/a"
            type_s = f" ({unit.unit_type})" if unit.unit_type else ""
            lines.append(f"  - Rack {unit.rack_index} Slot {unit.slot_index}: {model_s}{type_s}")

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
