"""Ladder spec compiler, export/sync ops, and ``op_add_ld_pou``."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405

from .ld_builders import (
    LadderBuilder,
    NdjsonLadderBuilder,
    _normalize_contact,
    _normalize_pin,
)
from .ld_templates import (
    SERVO_LOCAL_VARS,
    THREE_WIRE_GLOBALS,
    _add_3wire_rungs,
    _add_servo_rungs,
    _add_three_servo_sequence_rungs,
    _standard_hmi_global_rows,
    _three_servo_sequence_global_rows,
    _three_servo_sequence_local_vars,
)
from .models import (
    DEFAULT_PUBLISH_VALUE,
    PouInfo,
    Project,
    Smc2Error,
    _safe_xml_fromstring,
)
from .pous import (
    _BOOKMARK_GROUP_XML,
    _collect_all_guids,
    _find_entity_span,
    _insert_into_child_entities,
    _pou_short_type,
    _store_oem,
    _sync_pou_tsvs,
    op_set_task,
)
from .vars import (
    _attr,
    _fresh_uuid,
    _is_valid_ident,
    _op_sync_global,
    _set_attrs,
    op_add_var,
)


def _spec_parse_contact(item: Any, rung_idx: int) -> tuple[str, bool, bool]:
    if isinstance(item, str):
        s = item.strip()
        if not s:
            raise Smc2Error(f"Rung {rung_idx}: empty contact name.")
        if s.startswith("!"):
            return s[1:].strip(), True, False
        return s, False, False
    if isinstance(item, dict):
        var = str(item.get("var", "")).strip()
        if not var:
            raise Smc2Error(f"Rung {rung_idx}: contact dict missing 'var'.")
        return var, bool(item.get("nc", False)), bool(item.get("pos_edge", False))
    if isinstance(item, (list, tuple)):
        return _normalize_contact(tuple(item))
    raise Smc2Error(f"Rung {rung_idx}: invalid contact spec {item!r}.")


def _spec_parse_coil(item: Any, rung_idx: int) -> tuple[str, bool, bool, bool]:
    if isinstance(item, str):
        var = item.strip()
        if not var:
            raise Smc2Error(f"Rung {rung_idx}: empty coil name.")
        return var, False, False, False
    if isinstance(item, dict):
        var = str(item.get("var", "")).strip()
        if not var:
            raise Smc2Error(f"Rung {rung_idx}: coil dict missing 'var'.")
        return (
            var,
            bool(item.get("set", False)),
            bool(item.get("reset", False)),
            bool(item.get("negated", False)),
        )
    raise Smc2Error(f"Rung {rung_idx}: invalid coil spec {item!r}.")


def _spec_parse_pin(item: Any, rung_idx: int) -> tuple[str, ...]:
    if isinstance(item, dict):
        pname = str(item.get("name", "")).strip()
        dtype = str(item.get("type", "")).strip()
        var = str(item.get("var", "")).strip()
        if not pname or not dtype:
            raise Smc2Error(f"Rung {rung_idx}: FB pin dict requires 'name' and 'type'.")
        if "inout" in item:
            return (pname, dtype, var, bool(item["inout"]))
        return (pname, dtype, var)
    if isinstance(item, (list, tuple)):
        return _normalize_pin(tuple(item))
    raise Smc2Error(f"Rung {rung_idx}: invalid FB pin spec {item!r}.")


def _compile_ld_spec(spec: dict[str, Any] | list[dict[str, Any]], *, ndjson: bool = False) -> str:
    """Compile a declarative JSON Ladder rung spec into v1.30 XML or v1.40+ NDJSON."""
    if isinstance(spec, dict):
        if "rungs" not in spec or not isinstance(spec["rungs"], list):
            raise Smc2Error('Ladder spec object must contain a "rungs" list.')
        rungs = spec["rungs"]
    elif isinstance(spec, list):
        rungs = spec
    else:
        raise Smc2Error("Ladder spec must be a JSON object with 'rungs' or a list of rung dicts.")

    if not rungs:
        raise Smc2Error("Ladder spec 'rungs' list cannot be empty.")

    lb: LadderBuilder | NdjsonLadderBuilder = NdjsonLadderBuilder() if ndjson else LadderBuilder()
    for idx, rung in enumerate(rungs):
        if not isinstance(rung, dict):
            raise Smc2Error(f"Rung {idx}: expected dict, got {type(rung).__name__}.")
        kind = str(rung.get("kind", "")).strip().lower()
        comment = str(rung.get("comment", ""))

        if kind == "series":
            raw_contacts = rung.get("contacts")
            if not isinstance(raw_contacts, list) or not raw_contacts:
                raise Smc2Error(f"Rung {idx} (series): missing non-empty 'contacts' list.")
            if "coil" not in rung:
                raise Smc2Error(f"Rung {idx} (series): missing required 'coil'.")
            contacts = [_spec_parse_contact(c, idx) for c in raw_contacts]
            coil_var, set_c, rst_c, neg_c = _spec_parse_coil(rung["coil"], idx)
            lb.add_series_rung(
                comment,
                contacts,
                coil_var,
                set_coil=set_c,
                reset_coil=rst_c,
                negated_coil=neg_c,
            )
        elif kind == "parallel_or":
            raw_branches = rung.get("branches")
            if not isinstance(raw_branches, list) or len(raw_branches) < 2:
                raise Smc2Error(f"Rung {idx} (parallel_or): 'branches' must have >= 2 branch lists.")
            if "coil" not in rung:
                raise Smc2Error(f"Rung {idx} (parallel_or): missing required 'coil'.")
            branches = [[_spec_parse_contact(c, idx) for c in b] for b in raw_branches]
            raw_post = rung.get("post_contacts") or []
            post_contacts = [_spec_parse_contact(c, idx) for c in raw_post]
            coil_var, set_c, rst_c, neg_c = _spec_parse_coil(rung["coil"], idx)
            lb.add_parallel_or_rung(
                comment,
                branches,
                coil_var,
                post_contacts=post_contacts,
                set_coil=set_c,
                reset_coil=rst_c,
                negated_coil=neg_c,
            )
        elif kind == "fb":
            fb_type = str(rung.get("fb_type") or rung.get("definition") or "").strip()
            instance = str(rung.get("instance", "")).strip()
            if not fb_type or not instance:
                raise Smc2Error(f"Rung {idx} (fb): requires 'fb_type' and 'instance'.")
            if "inputs" not in rung or "outputs" not in rung:
                raise Smc2Error(f"Rung {idx} (fb): requires 'inputs' and 'outputs' lists.")
            raw_en = rung.get("enable_contacts")
            contacts = (
                [_spec_parse_contact(c, idx) for c in raw_en]
                if isinstance(raw_en, list) and raw_en
                else [("P_On", False, False)]
            )
            in_pins = [_spec_parse_pin(p, idx) for p in rung["inputs"]]
            out_pins = [_spec_parse_pin(p, idx) for p in rung["outputs"]]
            out_coil = str(rung.get("out_coil", "")).strip() or f"{instance}_Done"
            in_power_pin = str(rung.get("in_power_pin", "Enable")).strip() or "Enable"
            out_power_pin = str(rung.get("out_power_pin", "Done")).strip() or "Done"
            lb.add_fb_rung(
                comment,
                contacts,
                fb_type,
                instance,
                in_pins,
                out_pins,
                out_coil,
                in_power_pin=in_power_pin,
                out_power_pin=out_power_pin,
            )
        elif kind == "move":
            src = str(rung.get("src") if "src" in rung else rung.get("in", "")).strip()
            dst = str(rung.get("dst") if "dst" in rung else rung.get("out", "")).strip()
            if not src or not dst:
                raise Smc2Error(f"Rung {idx} (move): requires 'src' and 'dst'.")
            dtype = str(rung.get("data_type", "LREAL")).strip() or "LREAL"
            raw_en = rung.get("enable_contacts")
            if isinstance(raw_en, list) and raw_en:
                c_var, c_nc, _c_pe = _spec_parse_contact(raw_en[0], idx)
            else:
                c_var, c_nc = "P_On", False
            lb.add_move_rung(comment, src, dst, data_type=dtype, contact_var=c_var, contact_nc=c_nc)
        else:
            raise Smc2Error(
                f"Rung {idx}: unsupported kind '{kind}' (expected series, parallel_or, fb, or move)."
            )

    return lb.to_ndjson() if isinstance(lb, NdjsonLadderBuilder) else lb.to_xml()


def _resolve_ld_section(
    proj: Project,
    pou_name: str,
    section: str | None = None,
) -> tuple[PouInfo, str, str]:
    pous = proj.pous()
    if not pous:
        raise Smc2Error("No Program POUs found (missing or empty .oem metadata).")
    target = pou_name.strip().lower()
    pou = next((p for p in pous if p.name.lower() == target), None)
    if pou is None:
        available = ", ".join(p.name for p in pous)
        raise Smc2Error(f"POU '{pou_name}' not found. Available: {available}.")
    ld_entries = [
        (entry_path, bname or "Section0")
        for entry_path, subtype, bname in pou.body_entries
        if subtype == "Ladder" and entry_path
    ]
    if not ld_entries:
        raise Smc2Error(
            f"POU '{pou.name}' ({_pou_short_type(pou.subtype)}) has no Ladder body entry."
        )
    if section:
        sec_l = section.strip().lower()
        match = next(((ep, bn) for ep, bn in ld_entries if bn.lower() == sec_l), None)
        if match is None:
            avail = ", ".join(bn for _ep, bn in ld_entries)
            raise Smc2Error(f"Ladder section '{section}' not found in '{pou.name}'. Available: {avail}.")
        return pou, match[0], match[1]
    if len(ld_entries) == 1:
        return pou, ld_entries[0][0], ld_entries[0][1]
    avail = ", ".join(bn for _ep, bn in ld_entries)
    raise Smc2Error(
        f"--section is required when POU '{pou.name}' has multiple Ladder sections. Available: {avail}."
    )


def op_export_ld(
    proj: Project,
    pou_name: str,
    *,
    section: str | None = None,
) -> dict[str, Any]:
    """Parse an XML or NDJSON Ladder section into a structured dict."""
    pou, entry_path, sec_name = _resolve_ld_section(proj, pou_name, section=section)
    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(entry_path)
    if raw is None:
        raise Smc2Error(f"Ladder entry '{entry_path}' not found in archive.")
    txt = raw.decode("utf-8-sig", errors="ignore")
    stripped = txt.lstrip()

    rungs_out: list[dict[str, Any]] = []
    if stripped.startswith("{"):
        fmt = "ndjson"
        for idx, r in enumerate(NdjsonLadderBuilder.parse_ndjson(txt)):
            contacts = []
            coils = []
            fbs = []
            functions = []
            for cl in r.get("CLs", []):
                t = cl.get("T")
                native_type = cl.get("__type")
                if t == "C":
                    contacts.append(
                        {"var": cl.get("V", ""), "nc": bool(cl.get("NC")), "pos_edge": bool(cl.get("PE"))}
                    )
                elif native_type == "LD":
                    contacts.append(
                        {
                            "var": cl.get("Var", ""),
                            "nc": bool(cl.get("Not") or cl.get("Neg")),
                            "pos_edge": bool(cl.get("Up")),
                        }
                    )
                elif t == "O":
                    coils.append(
                        {
                            "var": cl.get("V", ""),
                            "set": bool(cl.get("S")),
                            "reset": bool(cl.get("R")),
                            "negated": bool(cl.get("N")),
                        }
                    )
                elif native_type == "ST":
                    coils.append(
                        {
                            "var": cl.get("Var", ""),
                            "set": bool(cl.get("Set") or cl.get("S")),
                            "reset": bool(cl.get("Rst") or cl.get("Reset") or cl.get("R")),
                            "negated": bool(cl.get("Not") or cl.get("Neg")),
                        }
                    )
                elif t == "FB" or native_type == "FB":
                    if native_type == "FB":
                        fbs.append(
                            {
                                "definition": cl.get("Name", "") or cl.get("D", ""),
                                "instance": cl.get("Var", "") or cl.get("I", ""),
                                "inputs": cl.get("In", []),
                                "outputs": cl.get("Out", []),
                            }
                        )
                    else:
                        fbs.append(
                            {
                                "definition": cl.get("D", ""),
                                "instance": cl.get("I", ""),
                                "inputs": cl.get("IN", []),
                                "outputs": cl.get("OUT", []),
                            }
                        )
                elif t == "FN" or native_type in ("FUN", "FN"):
                    functions.append(
                        {
                            "name": cl.get("Name", "") or cl.get("D", ""),
                            "data_type": cl.get("DT", ""),
                            "in": cl.get("In", cl.get("IN", "")),
                            "out": cl.get("Out", cl.get("OUT", "")),
                        }
                    )
            rungs_out.append(
                {
                    "index": idx,
                    "comment": r.get("CMT", ""),
                    "contacts": contacts,
                    "coils": coils,
                    "fbs": fbs,
                    "functions": functions,
                    "inline_st": [],
                }
            )
    else:
        fmt = "xml"
        try:
            root = _safe_xml_fromstring(raw)
        except ET.ParseError as exc:
            raise Smc2Error(f"Malformed Ladder XML in {entry_path}: {exc}") from exc
        xsi_type = "{http://www.w3.org/2001/XMLSchema-instance}type"
        elements = root.find("Elements")
        rung_els = [el for el in (elements if elements is not None else []) if el.attrib.get(xsi_type) == "Rung"]
        for idx, rel in enumerate(rung_els):
            comment = (rel.findtext("Comment") or "").strip()
            contacts = []
            coils = []
            fbs = []
            functions = []
            inline_st = []
            children = rel.find("Elements")
            for c in (children if children is not None else []):
                ctype = c.attrib.get(xsi_type, "")
                if ctype == "Contact":
                    contacts.append(
                        {
                            "var": (c.findtext("Variable") or "").strip(),
                            "nc": (c.findtext("NormallyClosed") or "").lower() == "true",
                            "pos_edge": (c.findtext("PositiveTransitionSensing") or "").lower() == "true",
                        }
                    )
                elif ctype == "Coil":
                    coils.append(
                        {
                            "var": (c.findtext("Variable") or "").strip(),
                            "set": (c.findtext("Set") or "").lower() == "true",
                            "reset": (c.findtext("Reset") or "").lower() == "true",
                            "negated": (c.findtext("Negated") or "").lower() == "true",
                        }
                    )
                elif ctype == "FunctionBlockElement":
                    fbs.append(
                        {
                            "definition": (c.findtext("Definition") or "").strip(),
                            "instance": (c.findtext("Name") or "").strip(),
                        }
                    )
                elif ctype == "FunctionElement":
                    functions.append({"name": (c.findtext("Name") or "").strip()})
                elif ctype == "InlineST":
                    inline_st.append((c.findtext("Text") or c.findtext("Program") or "").strip())
            rungs_out.append(
                {
                    "index": idx,
                    "comment": comment,
                    "contacts": contacts,
                    "coils": coils,
                    "fbs": fbs,
                    "functions": functions,
                    "inline_st": inline_st,
                }
            )

    return {
        "pou": pou.name,
        "section": sec_name,
        "format": fmt,
        "rung_count": len(rungs_out),
        "rungs": rungs_out,
    }


def _format_ld_export_text(data: dict[str, Any]) -> str:
    lines = [
        f"POU: {data['pou']}  Section: {data['section']}  Format: {data['format']}  Rungs: {data['rung_count']}"
    ]
    for r in data["rungs"]:
        hdr = f"  [{r['index']:02d}]" + (f" {r['comment']}" if r["comment"] else "")
        lines.append(hdr)
        parts: list[str] = []
        if r["contacts"]:
            c_txt = " & ".join(
                ("!" if c["nc"] else "") + c["var"] + ("(P)" if c["pos_edge"] else "")
                for c in r["contacts"]
            )
            parts.append(f"IF {c_txt}")
        if r["fbs"]:
            parts.append("FB(" + ", ".join(f"{f['definition']}:{f['instance']}" for f in r["fbs"]) + ")")
        if r["functions"]:
            parts.append("FN(" + ", ".join(f["name"] for f in r["functions"]) + ")")
        if r["coils"]:
            o_txt = ", ".join(
                f"{o['var']}"
                + ("(S)" if o["set"] else "(R)" if o["reset"] else "(/)" if o["negated"] else "")
                for o in r["coils"]
            )
            parts.append(f"-> {o_txt}")
        if r["inline_st"]:
            parts.append(f"InlineST({len(r['inline_st'])})")
        if parts:
            lines.append("       " + "  ".join(parts))
    return "\n".join(lines) + "\n"


def _project_uses_ndjson_ld(proj: Project) -> bool:
    for name, raw in proj._iter_entries():
        if not name.lower().endswith((".xml", ".txt", ".ld", ".json")):
            continue
        txt = raw.decode("utf-8-sig", errors="ignore")
        stripped = txt.lstrip()
        if stripped.startswith(('{"CMT"', '{"CLs"')):
            return True
    return False


def op_sync_ld(
    proj: Project,
    pou_name: str,
    ld_spec: dict[str, Any] | list[dict[str, Any]],
    *,
    section: str | None = None,
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Replace an existing Ladder section with a compiled declarative JSON spec."""
    pou, entry_path, sec_name = _resolve_ld_section(proj, pou_name, section=section)
    all_entries = dict(proj._iter_entries())
    raw = all_entries.get(entry_path)
    if raw is None:
        raise Smc2Error(f"Ladder entry '{entry_path}' not found in archive.")
    is_ndjson = raw.decode("utf-8-sig", errors="ignore").lstrip().startswith(('{"CMT"', '{"CLs"'))

    compiled = _compile_ld_spec(ld_spec, ndjson=is_ndjson)
    if is_ndjson:
        NdjsonLadderBuilder.parse_ndjson(compiled)
        out_bytes = compiled.encode("utf-8")
        rung_count = len(compiled.splitlines())
    else:
        out_bytes = compiled.encode("utf-8-sig")
        _safe_xml_fromstring(compiled.encode("utf-8"))
        rung_count = len(ld_spec["rungs"] if isinstance(ld_spec, dict) else ld_spec)

    if entry_path in proj.added:
        proj.added[entry_path] = out_bytes
    else:
        proj.edited[entry_path] = out_bytes

    fmt = "ndjson" if is_ndjson else "xml"
    log = [f"updated LD section {sec_name} in {pou.name} ({fmt}, {rung_count} rungs)"]
    log.extend(
        _sync_pou_tsvs(
            proj,
            pou.name,
            globals_tsv=globals_tsv,
            externals_tsv=externals_tsv,
            internals_tsv=internals_tsv,
            publish_value=publish_value,
        )
    )
    return log


def op_add_ld_pou(
    proj: Project,
    pou_name: str,
    *,
    ld_spec: dict[str, Any] | list[dict[str, Any]] | None = None,
    preset: str | None = None,
    section_name: str = "Section0",
    axis_name: str = "MC_Axis000",
    globals_tsv: Path | None = None,
    externals_tsv: Path | None = None,
    internals_tsv: Path | None = None,
    task: str | None = None,
    unassign_pou: str | None = None,
    publish_value: str = DEFAULT_PUBLISH_VALUE,
) -> list[str]:
    """Create a new ``MultipartLadder`` Program POU in ``.oem`` with optional TSVs and task."""
    if not _is_valid_ident(pou_name):
        raise Smc2Error(f"Invalid POU name '{pou_name}'.")
    if (ld_spec is None) == (preset is None):
        raise Smc2Error("Specify exactly one of --ld <spec.json> or --preset <preset>.")
    if unassign_pou and not task:
        raise Smc2Error("--unassign-pou requires --task.")
    if any(p.name.lower() == pou_name.lower() for p in proj.pous()):
        raise Smc2Error(f"POU '{pou_name}' already exists in archive (use sync-ld to update it).")

    use_ndjson = _project_uses_ndjson_ld(proj)
    preset_globals: list[dict[str, str]] = []
    preset_locals: list[tuple[str, str]] = []
    if ld_spec is not None:
        compiled = _compile_ld_spec(ld_spec, ndjson=use_ndjson)
        rung_count = len(ld_spec["rungs"] if isinstance(ld_spec, dict) else ld_spec)
    else:
        assert preset is not None
        valid_presets = ("3wire", "servo", "3wire-servo", "3servo-sequence")
        if preset not in valid_presets:
            raise Smc2Error(f"Unknown preset '{preset}' (expected {', '.join(valid_presets)}).")
        lb: LadderBuilder | NdjsonLadderBuilder = NdjsonLadderBuilder() if use_ndjson else LadderBuilder()
        if preset in ("3wire", "3wire-servo"):
            _add_3wire_rungs(lb, parallel_latch=use_ndjson)
            for name, dtype, init, comment in THREE_WIRE_GLOBALS:
                preset_globals.append(
                    {"Name": name, "Data Type": dtype, "Initial Value": init, "Network Publish": "Publish Only", "Comment": comment}
                )
        if preset in ("servo", "3wire-servo"):
            _add_servo_rungs(lb, axis_name, include_3wire=(preset == "3wire-servo"))
            preset_globals.extend(_standard_hmi_global_rows())
            preset_locals.extend(SERVO_LOCAL_VARS)
        if preset == "3servo-sequence":
            _add_three_servo_sequence_rungs(lb, max_rpm=3000.0, pulses_per_rev=1_048_576.0, ramp_seconds=10.0)
            preset_globals.extend(_three_servo_sequence_global_rows())
            preset_locals.extend(_three_servo_sequence_local_vars())
        compiled = lb.to_ndjson() if isinstance(lb, NdjsonLadderBuilder) else lb.to_xml()
        rung_count = len(lb._rungs)

    oem_path, oem_raw = proj._oem_entry()
    bom = oem_raw.startswith(b"\xef\xbb\xbf")
    oem_text = oem_raw.decode("utf-8-sig")
    oem_dir = oem_path.rsplit("/", 1)[0] if "/" in oem_path else ""

    iec_span = _find_entity_span(oem_text, "Group", subtype="IecPrograms")
    if iec_span is None:
        iec_span = _find_entity_span(oem_text, "Group", subtype="IecPous")
    if iec_span is None:
        raise Smc2Error('No <Entity type="Group" subtype="IecPrograms"> found in .oem.')

    used_ids = _collect_all_guids(proj)
    now_str = datetime.now().strftime("%m/%d/%Y %H:%M:%S")
    prog_id = _fresh_uuid(used_ids)
    prog_track = _fresh_uuid(used_ids)
    dbg_id = _fresh_uuid(used_ids)
    dbg_track = _fresh_uuid(used_ids)
    var_id = _fresh_uuid(used_ids)
    var_track = _fresh_uuid(used_ids)
    var_src_id = _fresh_uuid(used_ids)
    var_src_track = _fresh_uuid(used_ids)
    body_id = _fresh_uuid(used_ids)
    body_track = _fresh_uuid(used_ids)
    body_src_id = _fresh_uuid(used_ids)
    body_src_track = _fresh_uuid(used_ids)
    pbsh_id = _fresh_uuid(used_ids)
    pbsh_track = _fresh_uuid(used_ids)

    prog_xml = (
        f'<Entity type="Program" subtype="MultipartLadder" id="{prog_id}" name="{_attr(pou_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" author="Admin" '
        f'trackingId="{prog_track}" DN="{_attr(pou_name)}">\n'
        f"  <AccessInfos />\n"
        f"  <ChildEntities>\n"
        f'    <Entity type="DebugProgramSetting" subtype="" id="{dbg_id}" '
        f'name="DebugProgramSetting0.00" version="0" dateCreated="{now_str}" '
        f'dateLastModified="{now_str}" trackingId="{dbg_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities />\n"
        f"    </Entity>\n"
        f'    <Entity type="Variables" subtype="Ladder" id="{var_id}" name="Variables" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{var_track}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities>\n"
        f'        <Entity type="SourceHolder" subtype="" id="{var_src_id}" name="Source" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{var_src_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f"      </ChildEntities>\n"
        f"    </Entity>\n"
        f'    <Entity type="PouBody" subtype="Ladder" id="{body_id}" name="{_attr(section_name)}" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{body_track}" '
        f'DN="{_attr(section_name)}">\n'
        f"      <AccessInfos />\n"
        f"      <ChildEntities>\n"
        f'        <Entity type="SourceHolder" subtype="" id="{body_src_id}" name="Source" '
        f'version="0" dateCreated="{now_str}" dateLastModified="{now_str}" trackingId="{body_src_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f'        <Entity type="PouBodySourceHolder" subtype="" id="{pbsh_id}" '
        f'name="PouBodySourceHolder" version="0" dateCreated="{now_str}" '
        f'dateLastModified="{now_str}" trackingId="{pbsh_track}">\n'
        f"          <AccessInfos />\n"
        f"          <ChildEntities />\n"
        f"        </Entity>\n"
        f"      </ChildEntities>\n"
        f"    </Entity>\n"
        f"  </ChildEntities>\n"
        f"</Entity>"
    )
    oem_text = _insert_into_child_entities(oem_text, iec_span, prog_xml)
    _store_oem(proj, oem_path, oem_text, bom)

    def _p(name: str) -> str:
        return f"{oem_dir}/{name}" if oem_dir else name

    # DebugProgramSetting XML
    dbg_xml = '<?xml version="1.0" encoding="utf-8"?>\r\n<data>\r\n  <DebugProgramSetting Flag="False" />\r\n</data>'
    proj.added[_p(f"{dbg_id}.xml")] = dbg_xml.encode("utf-8")

    # Variables XML (clone system vars if an existing local table exists)
    ltables = proj.local_tables()
    sys_elems: list[str] = []
    if ltables:
        src_lt = ltables[0]
        for v in src_lt.vars:
            if v.group == "VAR" and v.is_system:
                elem = src_lt.text[v.span[0]: v.span[1]]
                sys_elems.append(_set_attrs(elem, Id=_fresh_uuid(used_ids)))
    var_body = "\r\n".join(f"    {e}" for e in sys_elems)
    if var_body:
        var_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n<data>\r\n'
            '  <VariableGroup Name="VAR" Attribute="" ViewType="DefaultGroup">\r\n'
            f"{var_body}\r\n  </VariableGroup>\r\n"
            '  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">\r\n'
            "  </VariableGroup>\r\n</data>\r\n"
        )
    else:
        var_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n<data>\r\n'
            '  <VariableGroup Name="VAR" Attribute="" ViewType="DefaultGroup">\r\n'
            "  </VariableGroup>\r\n"
            '  <VariableGroup Name="VAR_EXTERNAL" Attribute="External" ViewType="ExternalGroup">\r\n'
            "  </VariableGroup>\r\n</data>\r\n"
        )
    var_bytes = var_xml.encode("utf-8")
    _safe_xml_fromstring(var_bytes)
    proj.added[_p(f"{var_id}.xml")] = var_bytes

    # Ladder body + BookmarkGroup + PouBodySourceHolder
    if use_ndjson:
        NdjsonLadderBuilder.parse_ndjson(compiled)
        proj.added[_p(f"{body_id}.xml")] = compiled.encode("utf-8")
    else:
        _safe_xml_fromstring(compiled.encode("utf-8"))
        proj.added[_p(f"{body_id}.xml")] = compiled.encode("utf-8-sig")
    proj.added[_p(f"{body_id}.BookmarkGroup")] = _BOOKMARK_GROUP_XML.encode("utf-8")
    pbsh_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<data><SectionUsingMCOrMcr>false</SectionUsingMCOrMcr>'
        f'<CxilVariableGroup POUTrackingId="{prog_track}" /></data>'
    )
    proj.added[_p(f"{pbsh_id}.xml")] = pbsh_xml.encode("utf-8")

    fmt = "ndjson" if use_ndjson else "xml"
    log = [
        f"added LD POU {pou_name} (section={section_name}, fmt={fmt}, {rung_count} rungs, vars={var_id}.xml, body={body_id}.xml)"
    ]

    if preset_globals and any(t.is_global and not t.is_slwd for t in proj.tables()):
        log.extend(_op_sync_global(proj, preset_globals, publish_value))
        if preset_locals:
            for lname, ltype in preset_locals:
                log.extend(op_add_var(proj, lname, ltype, scope="local", pou=pou_name, update=True))
    log.extend(
        _sync_pou_tsvs(
            proj,
            pou_name,
            globals_tsv=globals_tsv,
            externals_tsv=externals_tsv,
            internals_tsv=internals_tsv,
            publish_value=publish_value,
        )
    )
    if task:
        log.extend(
            op_set_task(
                proj,
                task,
                assign=[pou_name],
                unassign=[unassign_pou] if unassign_pou else None,
            )
        )
    return log


def _load_ld_spec(path: Path) -> dict[str, Any] | list[dict[str, Any]]:
    if not path.is_file():
        raise Smc2Error(f"Ladder spec file not found: {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise Smc2Error(f"Invalid JSON in ladder spec '{path}': {exc}") from exc
