"""Motion axis XML helpers, ``op_set_axis`` / ``op_add_axis``, and multi-axis TSV generator."""

from __future__ import annotations

import html
import math
import re
from datetime import datetime
from pathlib import Path

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405

from .ld_builders import _xml_text
from .models import (
    _AXIS_COUNT_MODE_NAME_TO_ENUM,
    _AXIS_SOFT_LIMIT_ENUM_TO_NAME,
    _AXIS_SOFT_LIMIT_NAME_TO_ENUM,
    _AXIS_TYPE_NAME_TO_ENUM,
    _AXIS_UNIT_NAME_TO_ENUM,
    _AXIS_UNIT_VALUE2_TAGS,
    _AXIS_USE_NAME_TO_ENUM,
    Project,
    Smc2Error,
    _safe_xml_fromstring,
)
from .slwd import patch_slwd_variables


def _format_compact_number(value: float) -> str:
    if not math.isfinite(value):
        raise Smc2Error(f"Numeric value must be finite (got {value!r}).")
    if value == int(value):
        return str(int(value))
    return f"{value:.12g}"


def _parse_axis_number(value: str | float, label: str, *, require_positive: bool = False) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise Smc2Error(f"Invalid numeric value for {label}: {value!r}") from exc
    if not math.isfinite(num):
        raise Smc2Error(f"{label} must be finite (got {value!r}).")
    if require_positive and num <= 0:
        raise Smc2Error(f"{label} must be > 0 (got {value!r}).")
    return num


def _set_axis_xml_field(
    xml_text: str,
    tag: str,
    *,
    current_value: str | None = None,
    is_enabled: bool | None = None,
) -> tuple[str, bool]:
    """Update ``<CurrentValue>`` and/or ``<IsEnabled>`` inside ``<tag>...</tag>`` textually."""
    pattern = re.compile(rf"(<{re.escape(tag)}\b[^>]*>)(.*?)(</{re.escape(tag)}>)", re.DOTALL)
    m = pattern.search(xml_text)
    if not m:
        return xml_text, False
    body = m.group(2)
    changed = False
    if current_value is not None:
        esc = _xml_text(current_value)
        cv_re = re.compile(r"(<CurrentValue>)(.*?)(</CurrentValue>|<CurrentValue\s*/>)", re.DOTALL)
        if cv_re.search(body):
            new_body = cv_re.sub(lambda cm: f"{cm.group(1)}{esc}</CurrentValue>", body, count=1)
        else:
            cv_self = re.compile(r"<CurrentValue\s*/>")
            if not cv_self.search(body):
                return xml_text, False
            new_body = cv_self.sub(f"<CurrentValue>{esc}</CurrentValue>", body, count=1)
        if new_body != body:
            body = new_body
            changed = True
    if is_enabled is not None:
        en_str = "true" if is_enabled else "false"
        en_re = re.compile(r"(<IsEnabled>)(?:true|false)(</IsEnabled>)")
        if en_re.search(body):
            new_body = en_re.sub(rf"\g<1>{en_str}\g<2>", body, count=1)
            if new_body != body:
                body = new_body
                changed = True
    if not changed:
        return xml_text, False
    return xml_text[: m.start(2)] + body + xml_text[m.end(2):], True


def _get_axis_xml_value(xml_text: str, tag: str) -> str:
    pattern = re.compile(rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>", re.DOTALL)
    m = pattern.search(xml_text)
    if not m:
        return ""
    cv = re.search(r"<CurrentValue>(.*?)</CurrentValue>", m.group(1), re.DOTALL)
    return html.unescape(cv.group(1).strip()) if cv else ""


def _get_axis_xml_options(xml_text: str, tag: str) -> list[str]:
    pattern = re.compile(rf"<{re.escape(tag)}\b[^>]*>(.*?)</{re.escape(tag)}>", re.DOTALL)
    m = pattern.search(xml_text)
    if not m:
        return []
    return [html.unescape(opt.strip()) for opt in re.findall(r"<Option>(.*?)</Option>", m.group(1), re.DOTALL)]


def _apply_axis_xml_updates(
    xml_text: str,
    *,
    unit: str | None = None,
    pulses_per_rev: str | float | None = None,
    travel_per_rev: str | float | None = None,
    max_vel: str | float | None = None,
    max_jog_vel: str | float | None = None,
    max_accel: str | float | None = None,
    max_decel: str | float | None = None,
    max_torque_pos: str | float | None = None,
    max_torque_neg: str | float | None = None,
    soft_limit_mode: str | None = None,
    soft_limit_pos: str | float | None = None,
    soft_limit_neg: str | float | None = None,
    homing_mode: str | None = None,
    homing_vel: str | float | None = None,
    count_mode: str | None = None,
    axis_type: str | None = None,
    use_axis: str | None = None,
) -> tuple[str, list[str]]:
    """Apply validated settings changes to an axis XML document, returning ``(xml, log)``."""
    log: list[str] = []
    text = xml_text

    def _set(tag: str, val: str, desc: str | None = None, *, is_enabled: bool | None = None) -> None:
        nonlocal text
        new_text, ok = _set_axis_xml_field(text, tag, current_value=val, is_enabled=is_enabled)
        if ok:
            text = new_text
            log.append(desc or f"{tag} -> {val}")

    if unit is not None:
        unit_key = unit.strip().lower()
        if unit_key not in _AXIS_UNIT_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid unit '{unit}'. Expected one of: {', '.join(_AXIS_UNIT_NAME_TO_ENUM)}."
            )
        unit_enum = _AXIS_UNIT_NAME_TO_ENUM[unit_key]
        unit_tag = "NexAxisUnitsConversion" if "<NexAxisUnitsConversion>" in text else "NexAxisUnit"
        _set(unit_tag, unit_enum, f"unit -> {unit_key} ({unit_enum})")
        for label_tag, fmt in _AXIS_UNIT_VALUE2_TAGS:
            new_text, ok = _set_axis_xml_field(text, label_tag, current_value=fmt.format(unit=unit_key))
            if ok:
                text = new_text

    ppr_num: float | None = None
    tpr_num: float | None = None
    if pulses_per_rev is not None:
        ppr_num = _parse_axis_number(pulses_per_rev, "--pulses-per-rev", require_positive=True)
        _set("NexAxisUnitsNumerator", _format_compact_number(ppr_num), f"pulses_per_rev -> {_format_compact_number(ppr_num)}")
    if travel_per_rev is not None:
        tpr_num = _parse_axis_number(travel_per_rev, "--travel-per-rev", require_positive=True)
        _set("NexAxisUnitsDenominator", _format_compact_number(tpr_num), f"travel_per_rev -> {_format_compact_number(tpr_num)}")
    if ppr_num is not None or tpr_num is not None:
        eff_ppr = ppr_num if ppr_num is not None else _parse_axis_number(
            _get_axis_xml_value(text, "NexAxisUnitsNumerator") or "1",
            "NexAxisUnitsNumerator",
            require_positive=True,
        )
        eff_tpr = tpr_num if tpr_num is not None else _parse_axis_number(
            _get_axis_xml_value(text, "NexAxisUnitsDenominator") or "1",
            "NexAxisUnitsDenominator",
            require_positive=True,
        )
        ratio_str = _format_compact_number(eff_tpr / eff_ppr)
        _set("NexAxisPulseDenominator", ratio_str, f"pulse_denominator -> {ratio_str}")

    if max_vel is not None:
        v = _parse_axis_number(max_vel, "--max-vel", require_positive=True)
        _set("NexAxisMaxVelocity", _format_compact_number(v), f"max_vel -> {_format_compact_number(v)}")
    if max_jog_vel is not None:
        v = _parse_axis_number(max_jog_vel, "--max-jog-vel", require_positive=True)
        _set("NexAxisMaxJogVelocity", _format_compact_number(v), f"max_jog_vel -> {_format_compact_number(v)}")
    if max_accel is not None:
        v = _parse_axis_number(max_accel, "--max-accel")
        if v < 0:
            raise Smc2Error(f"--max-accel must be >= 0 (got {max_accel!r}).")
        _set("NexAxisMaxAcceleration", _format_compact_number(v), f"max_accel -> {_format_compact_number(v)}")
    if max_decel is not None:
        v = _parse_axis_number(max_decel, "--max-decel")
        if v < 0:
            raise Smc2Error(f"--max-decel must be >= 0 (got {max_decel!r}).")
        _set("NexAxisMaxDeceleration", _format_compact_number(v), f"max_decel -> {_format_compact_number(v)}")
    if max_torque_pos is not None:
        v = _parse_axis_number(max_torque_pos, "--max-torque-pos", require_positive=True)
        _set("NexAxisMaxPositiveTorqueLimit", _format_compact_number(v), f"max_torque_pos -> {_format_compact_number(v)}")
    if max_torque_neg is not None:
        v = _parse_axis_number(max_torque_neg, "--max-torque-neg", require_positive=True)
        _set("NexAxisMaxNegativeTorqueLimit", _format_compact_number(v), f"max_torque_neg -> {_format_compact_number(v)}")

    if soft_limit_mode is not None:
        sl_key = soft_limit_mode.strip()
        if sl_key.lower() in _AXIS_SOFT_LIMIT_NAME_TO_ENUM:
            sl_enum = _AXIS_SOFT_LIMIT_NAME_TO_ENUM[sl_key.lower()]
        elif sl_key in _AXIS_SOFT_LIMIT_ENUM_TO_NAME:
            sl_enum = sl_key
        else:
            valid = ", ".join(list(_AXIS_SOFT_LIMIT_NAME_TO_ENUM) + list(_AXIS_SOFT_LIMIT_ENUM_TO_NAME))
            raise Smc2Error(f"Invalid --soft-limit-mode '{soft_limit_mode}'. Expected: {valid}.")
        _set("NexAxisSoftwareLimitMode", sl_enum, f"soft_limit_mode -> {sl_enum}")
        enable_limits = sl_enum != "NexAxisInvalid"
        for lim_tag in ("NexAxisPositiveSoftwareLimit", "NexAxisNegativeSoftwareLimit"):
            new_text, ok = _set_axis_xml_field(text, lim_tag, is_enabled=enable_limits)
            if ok:
                text = new_text
                log.append(f"{lim_tag}.IsEnabled -> {str(enable_limits).lower()}")

    if soft_limit_pos is not None:
        v = _parse_axis_number(soft_limit_pos, "--soft-limit-pos")
        _set("NexAxisPositiveSoftwareLimit", _format_compact_number(v), f"soft_limit_pos -> {_format_compact_number(v)}")
    if soft_limit_neg is not None:
        v = _parse_axis_number(soft_limit_neg, "--soft-limit-neg")
        _set("NexAxisNegativeSoftwareLimit", _format_compact_number(v), f"soft_limit_neg -> {_format_compact_number(v)}")

    if homing_mode is not None:
        hm = homing_mode.strip()
        opts = _get_axis_xml_options(text, "NexAxisHomingMode")
        if opts and hm not in opts and hm != "OriginPreset":
            raise Smc2Error(
                f"Invalid --homing-mode '{homing_mode}'. Valid options: {', '.join(opts)}."
            )
        _set("NexAxisHomingMode", hm, f"homing_mode -> {hm}")
    if homing_vel is not None:
        v = _parse_axis_number(homing_vel, "--homing-vel", require_positive=True)
        _set("NexAxisHomingVelocity", _format_compact_number(v), f"homing_vel -> {_format_compact_number(v)}")

    if count_mode is not None:
        cm_key = count_mode.strip().lower()
        if cm_key not in _AXIS_COUNT_MODE_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid --count-mode '{count_mode}'. Expected: {', '.join(_AXIS_COUNT_MODE_NAME_TO_ENUM)}."
            )
        cm_enum = _AXIS_COUNT_MODE_NAME_TO_ENUM[cm_key]
        _set("NexAxisCountMode", cm_enum, f"count_mode -> {cm_key} ({cm_enum})")

    if axis_type is not None:
        at_key = axis_type.strip().lower()
        if at_key not in _AXIS_TYPE_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid --axis-type '{axis_type}'. Expected: {', '.join(_AXIS_TYPE_NAME_TO_ENUM)}."
            )
        at_enum = _AXIS_TYPE_NAME_TO_ENUM[at_key]
        _set("NexAxisAxisType", at_enum, f"axis_type -> {at_key} ({at_enum})")

    if use_axis is not None:
        ua_key = use_axis.strip().lower()
        if ua_key not in _AXIS_USE_NAME_TO_ENUM:
            raise Smc2Error(
                f"Invalid --use-axis '{use_axis}'. Expected: {', '.join(_AXIS_USE_NAME_TO_ENUM)}."
            )
        ua_enum = _AXIS_USE_NAME_TO_ENUM[ua_key]
        _set("NexAxisUseAxis", ua_enum, f"use_axis -> {ua_key} ({ua_enum})")

    return text, log


def op_set_axis(
    proj: Project,
    axis_name: str,
    *,
    unit: str | None = None,
    pulses_per_rev: str | float | None = None,
    travel_per_rev: str | float | None = None,
    max_vel: str | float | None = None,
    max_jog_vel: str | float | None = None,
    max_accel: str | float | None = None,
    max_decel: str | float | None = None,
    max_torque_pos: str | float | None = None,
    max_torque_neg: str | float | None = None,
    soft_limit_mode: str | None = None,
    soft_limit_pos: str | float | None = None,
    soft_limit_neg: str | float | None = None,
    homing_mode: str | None = None,
    homing_vel: str | float | None = None,
    count_mode: str | None = None,
    axis_type: str | None = None,
    use_axis: str | None = None,
) -> list[str]:
    """Update one or more settings on an existing axis XML entry."""
    options = (
        unit,
        pulses_per_rev,
        travel_per_rev,
        max_vel,
        max_jog_vel,
        max_accel,
        max_decel,
        max_torque_pos,
        max_torque_neg,
        soft_limit_mode,
        soft_limit_pos,
        soft_limit_neg,
        homing_mode,
        homing_vel,
        count_mode,
        axis_type,
        use_axis,
    )
    if all(v is None for v in options):
        raise Smc2Error("Specify at least one setting flag for set-axis.")

    axes = proj.axes()
    target = next((a for a in axes if a.name.lower() == axis_name.strip().lower()), None)
    if target is None:
        avail = ", ".join(a.name for a in axes) if axes else "none"
        raise Smc2Error(f"Axis '{axis_name}' not found. Available: {avail}.")

    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(target.xml_entry)
    if raw is None:
        raise Smc2Error(f"Axis XML entry '{target.xml_entry}' not found in archive.")
    bom = raw.startswith(b"\xef\xbb\xbf")
    xml_text = raw.decode("utf-8-sig")

    updated, log = _apply_axis_xml_updates(
        xml_text,
        unit=unit,
        pulses_per_rev=pulses_per_rev,
        travel_per_rev=travel_per_rev,
        max_vel=max_vel,
        max_jog_vel=max_jog_vel,
        max_accel=max_accel,
        max_decel=max_decel,
        max_torque_pos=max_torque_pos,
        max_torque_neg=max_torque_neg,
        soft_limit_mode=soft_limit_mode,
        soft_limit_pos=soft_limit_pos,
        soft_limit_neg=soft_limit_neg,
        homing_mode=homing_mode,
        homing_vel=homing_vel,
        count_mode=count_mode,
        axis_type=axis_type,
        use_axis=use_axis,
    )
    out_bytes = (b"\xef\xbb\xbf" if bom else b"") + updated.encode("utf-8")
    try:
        _safe_xml_fromstring(out_bytes)
    except ET.ParseError as exc:
        raise Smc2Error(f"Refusing to write malformed axis XML ({target.xml_entry}): {exc}") from exc
    if target.xml_entry in proj.added:
        proj.added[target.xml_entry] = out_bytes
    else:
        proj.edited[target.xml_entry] = out_bytes
    return [f"axis {target.name}: {line}" for line in (log or ["no values changed"])]


def op_add_axis(
    proj: Project,
    axis_name: str,
    *,
    axis_number: int | None = None,
    from_axis: str | None = None,
    axis_type: str = "virtual-servo",
    output_device: str | None = None,
    unit: str | None = None,
    pulses_per_rev: str | float | None = None,
    travel_per_rev: str | float | None = None,
    max_vel: str | float | None = None,
    max_jog_vel: str | float | None = None,
    soft_limit_mode: str | None = None,
    soft_limit_pos: str | float | None = None,
    soft_limit_neg: str | float | None = None,
    homing_mode: str | None = None,
    count_mode: str | None = None,
) -> list[str]:
    """Create a new virtual (or cloned) axis across ``.oem``, axis XML, VariablesData, and ``VAR_GLOBAL``."""
    try:
        from tools.smc2_tool import (
            _attr,
            _collect_all_guids,
            _find_entity_span,
            _fresh_uuid,
            _insert_into_child_entities,
            _insert_xml_var_into_group,
            _is_valid_ident,
            _store_oem,
        )
    except ImportError:
        from smc2_tool import (
            _attr,
            _collect_all_guids,
            _find_entity_span,
            _fresh_uuid,
            _insert_into_child_entities,
            _insert_xml_var_into_group,
            _is_valid_ident,
            _store_oem,
        )

    if not _is_valid_ident(axis_name):
        raise Smc2Error(f"Invalid axis name '{axis_name}'.")
    at_key = axis_type.strip().lower()
    if at_key not in _AXIS_TYPE_NAME_TO_ENUM:
        raise Smc2Error(
            f"Invalid --axis-type '{axis_type}'. Expected: {', '.join(_AXIS_TYPE_NAME_TO_ENUM)}."
        )
    if at_key in ("servo", "encoder") and not output_device:
        raise Smc2Error(
            f"Creating a physical '{at_key}' axis requires --output-device <uuid>. "
            "Physical EtherCAT slave binding must be done in Sysmac Studio."
        )

    existing_axes = proj.axes()
    if any(a.name.lower() == axis_name.lower() for a in existing_axes):
        raise Smc2Error(f"Axis '{axis_name}' already exists in .oem.")

    if not any(t.is_global for t in proj.tables()):
        raise Smc2Error("XML VAR_GLOBAL table is required for add-axis ([SLWD] global tables are not supported).")
    gtable = proj.global_table()
    if any(v.name.lower() == axis_name.lower() for v in gtable.vars):
        raise Smc2Error(f"Global variable '{axis_name}' already exists in VAR_GLOBAL.")

    oem_path, oem_raw = proj._oem_entry()
    oem_bom = oem_raw.startswith(b"\xef\xbb\xbf")
    oem_text = oem_raw.decode("utf-8-sig")
    oem_dir = oem_path.rsplit("/", 1)[0] if "/" in oem_path else ""

    axes_root_span = _find_entity_span(oem_text, "AxesRootEntity")
    if axes_root_span is None:
        raise Smc2Error('No <Entity type="AxesRootEntity"> found in .oem.')
    if not existing_axes:
        raise Smc2Error("No template axis found in AxesRootEntity to clone.")

    root_id_m = re.search(r'\bid="([^"]+)"', oem_text[axes_root_span[0]: axes_root_span[1]])
    if not root_id_m:
        raise Smc2Error("AxesRootEntity in .oem is missing an id attribute.")
    axes_root_id = root_id_m.group(1)

    if from_axis:
        tpl_axis = next((a for a in existing_axes if a.name.lower() == from_axis.strip().lower()), None)
        if tpl_axis is None:
            avail = ", ".join(a.name for a in existing_axes)
            raise Smc2Error(f"Template axis '{from_axis}' not found. Available: {avail}.")
    else:
        tpl_axis = existing_axes[0]

    used_numbers = {a.axis_number for a in existing_axes}
    if axis_number is None:
        chosen_num = next((n for n in range(64) if n not in used_numbers), None)
        if chosen_num is None:
            raise Smc2Error("All axis numbers 0..63 are already in use.")
    else:
        if not (0 <= axis_number <= 63):
            raise Smc2Error(f"--axis-number must be between 0 and 63 (got {axis_number}).")
        if axis_number in used_numbers:
            raise Smc2Error(f"Axis number {axis_number} is already in use.")
        chosen_num = axis_number

    all_entries = dict(proj._iter_entries())
    tpl_raw = all_entries.get(tpl_axis.xml_entry)
    if tpl_raw is None:
        raise Smc2Error(f"Template axis XML '{tpl_axis.xml_entry}' not found in archive.")
    tpl_bom = tpl_raw.startswith(b"\xef\xbb\xbf")
    cloned_xml = tpl_raw.decode("utf-8-sig")

    # Apply identity, type, and output-device bindings
    cloned_xml, _ = _set_axis_xml_field(cloned_xml, "NexAxisAxisNumber", current_value=str(chosen_num))
    cloned_xml, _ = _set_axis_xml_field(
        cloned_xml, "NexAxisAxisType", current_value=_AXIS_TYPE_NAME_TO_ENUM[at_key]
    )
    if at_key in ("virtual-servo", "virtual-encoder"):
        cloned_xml, _ = _set_axis_xml_field(cloned_xml, "NexAxisOutputDevice1", current_value="")
        cloned_xml, _ = _set_axis_xml_field(cloned_xml, "UsedPDONumber", current_value="0")
    elif output_device:
        cloned_xml, _ = _set_axis_xml_field(cloned_xml, "NexAxisOutputDevice1", current_value=output_device)

    cloned_xml, override_log = _apply_axis_xml_updates(
        cloned_xml,
        unit=unit,
        pulses_per_rev=pulses_per_rev,
        travel_per_rev=travel_per_rev,
        max_vel=max_vel,
        max_jog_vel=max_jog_vel,
        soft_limit_mode=soft_limit_mode,
        soft_limit_pos=soft_limit_pos,
        soft_limit_neg=soft_limit_neg,
        homing_mode=homing_mode,
        count_mode=count_mode,
    )

    used_ids = _collect_all_guids(proj)
    new_axis_id = _fresh_uuid(used_ids)
    new_track_id = _fresh_uuid(used_ids)
    new_var_id = _fresh_uuid(used_ids)
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")

    # 1) Add new axis XML entry
    new_axis_entry = f"{oem_dir}/{new_axis_id}.xml" if oem_dir else f"{new_axis_id}.xml"
    new_axis_bytes = (b"\xef\xbb\xbf" if tpl_bom else b"") + cloned_xml.encode("utf-8")
    try:
        _safe_xml_fromstring(new_axis_bytes)
    except ET.ParseError as exc:
        raise Smc2Error(f"Generated malformed axis XML: {exc}") from exc
    proj.added[new_axis_entry] = new_axis_bytes

    # 2) Append AxisSettingEntity under AxesRootEntity/ChildEntities in .oem
    ax_entity_xml = (
        f'<Entity type="AxisSettingEntity" subtype="" id="{new_axis_id}" name="{_attr(axis_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" '
        f'trackingId="{new_track_id}" DN="{_attr(axis_name)} ({chosen_num})">\n'
        f"  <AccessInfos />\n"
        f"  <ChildEntities />\n"
        f"</Entity>"
    )
    oem_text = _insert_into_child_entities(oem_text, axes_root_span, ax_entity_xml)
    _store_oem(proj, oem_path, oem_text, oem_bom)

    # 3) Append <Entity EntityName=... VariableId=... /> to <VariablesData> in {axes_root_id}.xml
    vdata_entry = f"{oem_dir}/{axes_root_id}.xml" if oem_dir else f"{axes_root_id}.xml"
    vdata_raw = all_entries.get(vdata_entry)
    if vdata_raw is None:
        if not gtable.is_slwd:
            raise Smc2Error(f"AxesRootEntity VariablesData entry '{vdata_entry}' not found in archive.")
    else:
        vdata_bom = vdata_raw.startswith(b"\xef\xbb\xbf")
        vdata_text = vdata_raw.decode("utf-8-sig")
        vdata_nl = "\r\n" if "\r\n" in vdata_text else "\n"
        vdata_close = vdata_text.rfind("</VariablesData>")
        if vdata_close == -1:
            raise Smc2Error(f"Malformed VariablesData XML (missing </VariablesData>) in {vdata_entry}.")
        vdata_line = f'  <Entity EntityName="{_attr(axis_name)}" VariableId="{new_var_id}" />{vdata_nl}'
        vdata_updated = vdata_text[:vdata_close] + vdata_line + vdata_text[vdata_close:]
        vdata_bytes = (b"\xef\xbb\xbf" if vdata_bom else b"") + vdata_updated.encode("utf-8")
        try:
            _safe_xml_fromstring(vdata_bytes)
        except ET.ParseError as exc:
            raise Smc2Error(f"Generated malformed VariablesData XML ({vdata_entry}): {exc}") from exc
        proj.edited[vdata_entry] = vdata_bytes

    # 4) Insert _sAXIS_REF global variable into VAR_GLOBAL (XML or [SLWD])
    if gtable.is_slwd:
        axis_row = {
            "Name": axis_name,
            "Data Type": "_sAXIS_REF",
            "Address": f"MC://_MC_AX[{chosen_num}]",
            "ReadOnly": True,
            "Constant": True,
            "Network Publish": "NoPublication",
        }
        patched_g = patch_slwd_variables(gtable.text, "VAR_GLOBAL", [axis_row])
        proj._store(gtable, patched_g)
    else:
        var_elem = (
            f'<Variable DataTypeName="_sAXIS_REF" Name="{_attr(axis_name)}" '
            f'Address="MC://_MC_AX[{chosen_num}]" Length="" Retained="false" InitialValue="" '
            f'Comment="" NetworkPublication="NoPublication" IsReadOnlyNetwork="false" Edge="NoEdge" '
            f'Id="{new_var_id}" Order="" IsControllerVariable="false" IsReadOnly="true" '
            f'IsConstant="true" Group="VAR_GLOBAL" IsAddedInOnlineEdit="false" '
            f'InitialValueArrayLength="" />'
        )
        gtext = _insert_xml_var_into_group(gtable.text, "VAR_GLOBAL", var_elem, gtable.vars, gtable.entry)
        proj._store(gtable, gtext)

    log = [
        f"added axis {axis_name} (num={chosen_num}, type={at_key}, cloned={tpl_axis.name}, xml={new_axis_id}.xml)",
        f"added VAR_GLOBAL {axis_name} (_sAXIS_REF, Address=MC://_MC_AX[{chosen_num}])",
    ]
    log.extend(f"  {line}" for line in override_log)
    return log


SHARED_STATION_GLOBAL_NAMES: frozenset[str] = frozenset(
    {
        "HMI_Heartbeat",
        "HMI_Sts_PLCRun",
        "HMI_Sts_ECATOk",
        "HMI_Sts_WdTrip",
        "HMI_Sts_EStop",
        "HMI_Cmd_MCEnable",
        "HMI_Cmd_StartPg",
        "HMI_Sts_Lock1",
        "mc_en",
        "startpg",
        "Lock1",
    }
)


def _prefix_axis_tag(name: str, axis_idx: int) -> str:
    if axis_idx <= 0 or name in SHARED_STATION_GLOBAL_NAMES:
        return name
    pfx = f"Ax{axis_idx}_"
    if name.startswith("HMI_"):
        return f"HMI_{pfx}{name[4:]}"
    return f"{pfx}{name}"


def generate_multiaxis_tsv(
    num_axes: int = 3,
    profile: str = "Standard (HMI_*)",
    *,
    include_sdo: bool = True,
) -> str:
    """Generate a deduplicated Sysmac Global Variable TSV for ``num_axes`` servo axes."""
    if num_axes < 1:
        raise Smc2Error(f"num_axes must be >= 1 (got {num_axes}).")

    sysmac_dir = Path(__file__).resolve().parent.parent.parent / "sysmac_plc"
    if profile == "Standard (HMI_*)":
        base_path = sysmac_dir / "GlobalVariables_Sysmac.tsv"
    elif profile == "Test Ladder (Section0)":
        base_path = sysmac_dir / "TestLadder_GlobalVariables.tsv"
    else:
        raise Smc2Error(f"Unknown profile '{profile}'. Expected 'Standard (HMI_*)' or 'Test Ladder (Section0)'.")

    lines = [ln for ln in base_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        raise Smc2Error(f"Base TSV is empty: {base_path}")
    header = lines[0]
    base_rows = [ln.split("\t") for ln in lines[1:]]

    out_lines: list[str] = [header]
    seen_lower: set[str] = set()

    for cols in base_rows:
        name = cols[0].strip()
        if not name or name.lower() in seen_lower:
            continue
        seen_lower.add(name.lower())
        out_lines.append("\t".join(cols))

    for axis_idx in range(1, num_axes):
        axis_tag = f"MC_Axis{axis_idx:03d}"
        for cols in base_rows:
            name = cols[0].strip()
            if not name or name in SHARED_STATION_GLOBAL_NAMES:
                continue
            new_name = _prefix_axis_tag(name, axis_idx)
            if new_name.lower() in seen_lower:
                continue
            seen_lower.add(new_name.lower())
            row_copy = list(cols)
            row_copy[0] = new_name
            if len(row_copy) >= 8 and "MC_Axis000" in row_copy[7]:
                row_copy[7] = row_copy[7].replace("MC_Axis000", axis_tag)
            elif len(row_copy) >= 8:
                row_copy[7] = f"{row_copy[7]} ({axis_tag})".strip()
            out_lines.append("\t".join(row_copy))

    if include_sdo:
        sdo_path = sysmac_dir / "SDO_Mailbox_GlobalVariables.tsv"
        if sdo_path.exists():
            for ln in sdo_path.read_text(encoding="utf-8").splitlines()[1:]:
                if not ln.strip():
                    continue
                cols = ln.split("\t")
                name = cols[0].strip()
                if name and name.lower() not in seen_lower:
                    seen_lower.add(name.lower())
                    out_lines.append(ln)

    return "\n".join(out_lines) + "\n"
