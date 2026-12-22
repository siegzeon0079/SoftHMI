"""Archive verification, diffing, project audit, and sample catalog helpers."""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as ET
except ImportError:
    import xml.etree.ElementTree as ET  # noqa: S405

from .ld_builders import NdjsonLadderBuilder
from .models import (
    MAX_SMC2_TOTAL_BYTES,
    MAX_SMC2_XML_ENTRY_BYTES,
    Project,
    Smc2Error,
    _read_zip_member_bounded,
    _safe_xml_fromstring,
)


def verify_archive(path: Path) -> list[str]:
    problems: list[str] = []
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad:
                problems.append(f"corrupt entry: {bad}")
            total_xml_bytes = 0
            for info in zf.infolist():
                if info.filename.lower().endswith(".xml"):
                    try:
                        raw = _read_zip_member_bounded(
                            zf,
                            info,
                            max_entry_bytes=MAX_SMC2_XML_ENTRY_BYTES,
                            remaining_total_bytes=MAX_SMC2_TOTAL_BYTES - total_xml_bytes,
                        )
                    except Smc2Error as exc:
                        return [str(exc)]
                    total_xml_bytes += len(raw)
                    # Sysmac Studio v1.60 stores ProjectShortcut entities as plain-text [SLWD ...]
                    raw_text = raw.decode("utf-8-sig", errors="ignore")
                    raw_stripped = raw_text.lstrip()
                    if not raw_stripped or raw_stripped.startswith("[SLWD "):
                        continue
                    if raw_stripped.startswith('{"CMT"') or raw_stripped.startswith('{"CLs"'):
                        try:
                            NdjsonLadderBuilder.parse_ndjson(raw_text)
                        except (Smc2Error, ValueError, UnicodeDecodeError) as exc:
                            problems.append(f"malformed NDJSON ladder in {info.filename}: {exc}")
                        continue
                    try:
                        _safe_xml_fromstring(raw)
                    except ET.ParseError as exc:
                        problems.append(f"malformed XML in {info.filename}: {exc}")
    except zipfile.BadZipFile as exc:
        return [f"not a zip archive: {exc}"]
    proj = Project(path)
    seen: dict[str, str] = {}
    for t in proj.tables():
        for v in t.vars:
            key = v.name.lower()
            if t.is_global:
                if key in seen:
                    problems.append(f"duplicate global variable name: {v.name}")
                seen[key] = "global"
    for t in proj.local_tables():
        for v in t.vars:
            if v.group == "VAR_EXTERNAL":
                continue
            if seen.get(v.name.lower()) == "global" and not v.is_system:
                problems.append(f"local {v.name} shadows a global of the same name ({t.entry[-40:]})")
    return problems


def diff_archives(a: Project, b: Project) -> list[str]:
    out = []
    names = sorted(set(a.data) | set(b.data))
    for n in names:
        if n not in a.data:
            out.append(f"+ {n}")
        elif n not in b.data:
            out.append(f"- {n}")
        elif a.data[n] != b.data[n]:
            out.append(f"~ {n}")
    return out


def audit_project(
    path: Path,
    motor_model: str = "R88M-K20030H-BS2",
    profile: str = "auto",
) -> list[dict[str, str]]:
    """Run an offline pre-transfer safety & readiness audit on an ``.smc2`` archive."""
    root_dir = Path(__file__).resolve().parent.parent.parent
    for _p in (root_dir / "src", root_dir):
        if _p.is_dir() and str(_p) not in sys.path:
            sys.path.insert(0, str(_p))
    from g5_catalog import validate_motor_drive_pairing
    from smc2_reader import read_smc2
    from tag_profiles import TAG_PROFILES

    src = Path(path)
    results: list[dict[str, str]] = []

    # 1. Archive & XML integrity
    problems = verify_archive(src)
    results.append(
        {
            "check": "Archive & XML Integrity",
            "status": "PASS" if not problems else "FAIL",
            "detail": "Valid zip/XML and no duplicate/shadowed globals." if not problems else "; ".join(problems),
        }
    )
    if problems:
        return results

    proj = Project(src)
    pub_names = {v.name.lower() for v in proj.global_table().vars if v.publication != "NoPublication"}

    try:
        from tools.smc2_tool import THREE_SERVO_SEQUENCE_GLOBALS, read_tsv
    except ImportError:
        from smc2_tool import THREE_SERVO_SEQUENCE_GLOBALS, read_tsv

    # 2. Profile resolution & SoftHMI Published Globals coverage
    tsv_main = root_dir / "sysmac_plc" / "TestLadder_GlobalVariables.tsv"
    test_tags = [r["Name"] for r in read_tsv(tsv_main)] if tsv_main.is_file() else []
    std_tags = list(TAG_PROFILES["Standard (HMI_*)"].values())
    sequence_tags = [name for name, _dtype, _initial, _comment in THREE_SERVO_SEQUENCE_GLOBALS]

    resolved_profile = profile
    if resolved_profile == "auto":
        std_hits = sum(1 for n in std_tags if n.lower() in pub_names)
        test_hits = sum(1 for n in test_tags if n.lower() in pub_names)
        sequence_hits = sum(1 for n in sequence_tags if n.lower() in pub_names)
        if sequence_hits > max(std_hits, test_hits):
            resolved_profile = "3-Servo Sequence"
        else:
            resolved_profile = "Standard (HMI_*)" if std_hits >= test_hits and std_hits > 0 else "Test Ladder (Section0)"

    if resolved_profile == "Standard (HMI_*)":
        expected_main = std_tags
    elif resolved_profile == "Test Ladder (Section0)":
        expected_main = test_tags
    elif resolved_profile == "3-Servo Sequence":
        expected_main = sequence_tags
    else:
        raise Smc2Error(f"Unknown audit profile '{profile}'.")

    if expected_main:
        missing_main = [n for n in expected_main if n.lower() not in pub_names]
        matched = len(expected_main) - len(missing_main)
        results.append(
            {
                "check": f"SoftHMI Published Globals ({resolved_profile})",
                "status": "PASS" if not missing_main else "FAIL",
                "detail": f"{matched}/{len(expected_main)} tags published"
                + ("" if not missing_main else f" (missing: {', '.join(missing_main[:5])})"),
            }
        )

    # 3. Optional SDO Mailbox coverage
    tsv_sdo = root_dir / "sysmac_plc" / "SDO_Mailbox_GlobalVariables.tsv"
    if tsv_sdo.is_file():
        expected_sdo = [r["Name"] for r in read_tsv(tsv_sdo)]
        matched_sdo = sum(1 for n in expected_sdo if n.lower() in pub_names)
        results.append(
            {
                "check": "CoE SDO Mailbox Globals",
                "status": "PASS" if matched_sdo == len(expected_sdo) else "WARN",
                "detail": f"{matched_sdo}/{len(expected_sdo)} SDO mailbox tags published (optional for G5 tools).",
            }
        )

    # 4. Unsafe Section0 ladder literal & Rung-level safety scan + program tag wiring collection
    unsafe_hits: list[str] = []
    wired_names: set[str] = set()
    xsi_type = "{http://www.w3.org/2001/XMLSchema-instance}type"
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw_bytes = proj.data[info.filename]
        raw_txt = raw_bytes.decode("utf-8-sig", errors="ignore")
        is_program_entry = (
            "<LadderDiagram" in raw_txt
            or "<StructuredText" in raw_txt
            or "<Text>" in raw_txt
            or (raw_txt.lstrip().startswith("{") and '"CLs"' in raw_txt.lstrip()[:120])
        )
        if is_program_entry and re.search(r"(?<![0-9.])(?:100000000\.0|10000000\.0)(?![0-9])", raw_txt):
            unsafe_hits.append("hard-coded 10M/100M motion literal found")
        if "<LadderDiagram" in raw_txt:
            try:
                root = _safe_xml_fromstring(raw_bytes)
            except ET.ParseError:
                continue
            for v_el in root.findall(".//Variable"):
                v_name = (v_el.text or "").strip().lower()
                if v_name:
                    wired_names.add(v_name)
            elements = root.find("Elements")
            if elements is None:
                continue
            rungs = [el for el in elements if el.attrib.get(xsi_type) == "Rung"]
            for r_idx, rung in enumerate(rungs):
                rung_els = rung.find("Elements")
                if rung_els is None:
                    continue
                children = list(rung_els)
                for child in children:
                    if child.attrib.get(xsi_type) == "Coil":
                        var = (child.findtext("Variable") or "").strip()
                        if var.lower().startswith("hmi_cmd_"):
                            unsafe_hits.append(
                                f"Rung {r_idx}: PLC coil overwrites HMI command tag '{var}' "
                                "(should not drive HMI_Cmd_* from a coil)"
                            )
                has_move_rel = any(
                    c.attrib.get(xsi_type) == "FunctionBlockElement"
                    and (c.findtext("Definition") or "").strip() == "MC_MoveRelative"
                    for c in children
                )
                if has_move_rel:
                    for c in children:
                        ctype = c.attrib.get(xsi_type)
                        if ctype == "Contact" and (c.findtext("Variable") or "").strip().lower() == "hm_d":
                            unsafe_hits.append(
                                f"Rung {r_idx}: Hm_D directly triggers MC_MoveRelative "
                                "(use HMI_Cmd_MoveRel instead)"
                            )
                        elif ctype == "VariableElement":
                            var_l = (c.findtext("Variable") or "").strip().lower()
                            for edge in c.findall(".//ConnectionPointEdge"):
                                for end in ("Source", "Target"):
                                    node = edge.find(end)
                                    if node is None:
                                        continue
                                    pname = (node.findtext("Name") or "").strip()
                                    if (var_l == "mv_actv" and pname == "Busy") or (
                                        var_l == "mv_bsy" and pname == "Active"
                                    ):
                                        unsafe_hits.append(
                                            f"Rung {r_idx}: MC_MoveRelative Busy/Active pins swapped "
                                            "(mv_Actv <-> mv_Bsy)"
                                        )
        elif "<StructuredText" in raw_txt or "<Text>" in raw_txt:
            for tok in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", raw_txt):
                wired_names.add(tok.lower())
        elif "<VariableGroup" not in raw_txt and "Hm_D" in raw_txt and "MC_MoveRelative" in raw_txt:
            unsafe_hits.append("Hm_D present alongside MC_MoveRelative (verify Section0_Ladder_Guide.md Rung 5)")
    unique_hits = list(dict.fromkeys(unsafe_hits))
    results.append(
        {
            "check": "Section0 Ladder Safety Scan",
            "status": "PASS" if not unique_hits else "WARN",
            "detail": "No unsafe 10M/100M literals or Hm_D->mvr patterns detected."
            if not unique_hits
            else "; ".join(unique_hits),
        }
    )

    if expected_main:
        wired = [n for n in expected_main if n.lower() in wired_names]
        unwired = [n for n in expected_main if n.lower() not in wired_names]
        results.append(
            {
                "check": "Program Tag Wiring Coverage",
                "status": "PASS" if not unwired else "WARN",
                "detail": f"{len(wired)}/{len(expected_main)} profile tags wired in PLC program"
                + ("" if not unwired else f" ({len(unwired)} published-only, e.g. {', '.join(unwired[:6])})"),
            }
        )

    # 5. Motor-Drive pairing check (all detected drives)
    summary = read_smc2(src)
    if summary.drives:
        pairing_msgs: list[str] = []
        all_ok = True
        for drv in summary.drives:
            ok_p, msg_p = validate_motor_drive_pairing(drv.model, motor_model)
            if not ok_p:
                all_ok = False
            pairing_msgs.append(f"{drv.model}: {msg_p}")
        results.append(
            {
                "check": "Motor-Drive Pairing",
                "status": "PASS" if all_ok else "WARN",
                "detail": "; ".join(pairing_msgs),
            }
        )
    else:
        results.append(
            {
                "check": "Motor-Drive Pairing",
                "status": "WARN",
                "detail": "No EtherCAT servo drive detected in .smc2.",
            }
        )

    # 6. POU Task Assignment & same-task MC_Axis* overlap (F7 Warning 64 / dual-owner check)
    pous = proj.pous()
    if pous:
        unassigned_pous = [p.name for p in pous if not p.tasks]
        task_axis_owners: dict[str, dict[str, list[str]]] = {}
        for p in pous:
            if not p.tasks:
                continue
            axes_used: set[str] = set()
            for entry_path, _bsub, _bname in p.body_entries:
                if not entry_path or entry_path not in proj.data:
                    continue
                raw_b = proj.data[entry_path]
                txt_b = raw_b.decode("utf-8-sig", errors="ignore")
                if "<LadderDiagram" in txt_b:
                    try:
                        b_root = _safe_xml_fromstring(raw_b)
                    except ET.ParseError:
                        continue
                    for el in b_root.findall(".//Variable"):
                        val = (el.text or "").strip()
                        if val:
                            base = val.split(".", 1)[0].split("[", 1)[0].strip()
                            if re.fullmatch(r"MC_Axis\w*", base):
                                axes_used.add(base)
                elif "<StructuredText" in txt_b or "<Text>" in txt_b:
                    st_txt = ""
                    try:
                        b_root = _safe_xml_fromstring(raw_b)
                        st_txt = "\n".join(
                            el.text for el in b_root.iter() if el.tag.rsplit("}", 1)[-1] == "Text" and el.text
                        )
                    except ET.ParseError:
                        st_txt = txt_b
                    cleaned_st = re.sub(r"\(\*.*?\*\)", " ", st_txt, flags=re.DOTALL)
                    cleaned_st = re.sub(r"//.*", " ", cleaned_st)
                    axes_used.update(re.findall(r"\bMC_Axis\w*\b", cleaned_st))
                elif txt_b.lstrip().startswith(('{"CMT"', '{"CLs"')):
                    axes_used.update(re.findall(r"\bMC_Axis\w*\b", txt_b))
            for tname in p.tasks:
                by_axis = task_axis_owners.setdefault(tname, {})
                for ax in axes_used:
                    owners = by_axis.setdefault(ax, [])
                    if p.name not in owners:
                        owners.append(p.name)

        axis_conflicts = [
            f"task '{tname}': {ax} referenced by {', '.join(owners)}"
            for tname, by_axis in sorted(task_axis_owners.items())
            for ax, owners in sorted(by_axis.items())
            if len(owners) > 1
        ]
        task_issues: list[str] = []
        if unassigned_pous:
            task_issues.append(f"unassigned POU(s): {', '.join(unassigned_pous)} (Sysmac F7 Warning 64)")
        task_issues.extend(axis_conflicts)
        results.append(
            {
                "check": "POU Task Assignment",
                "status": "PASS" if not task_issues else "WARN",
                "detail": "All Program POUs assigned to tasks without same-task MC_Axis* overlap."
                if not task_issues
                else "; ".join(task_issues),
            }
        )

    # 7. ST W502 4-parameter CheckReal syntax check
    st_scanned = 0
    bad_checkreal: list[str] = []
    for info in proj.infos:
        if not info.filename.lower().endswith(".xml"):
            continue
        raw_b = proj.data[info.filename]
        txt_b = raw_b.decode("utf-8-sig", errors="ignore")
        if "<StructuredText" not in txt_b and "<Text>" not in txt_b:
            continue
        st_bodies: list[str] = []
        try:
            st_root = _safe_xml_fromstring(raw_b)
            for el in st_root.iter():
                if el.tag.rsplit("}", 1)[-1] == "Text" and el.text:
                    st_bodies.append(el.text)
        except ET.ParseError:
            continue
        if not st_bodies:
            continue
        st_scanned += 1
        short_name = Path(info.filename).name
        for body in st_bodies:
            cleaned = re.sub(r"\(\*.*?\*\)", " ", body, flags=re.DOTALL)
            cleaned = re.sub(r"//.*", " ", cleaned)
            for m in re.finditer(r"\bCheckReal\s*\(", cleaned, re.IGNORECASE):
                depth = 1
                pos = m.end()
                while pos < len(cleaned) and depth > 0:
                    ch = cleaned[pos]
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                    pos += 1
                args_text = cleaned[m.end(): pos - 1]
                missing_pins = [
                    pin
                    for pin in ("Nan", "PosInfinite", "NegInfinite")
                    if not re.search(rf"\b{pin}\s*=>", args_text, re.IGNORECASE)
                ]
                if missing_pins:
                    bad_checkreal.append(
                        f"{short_name}: CheckReal(...) missing {', '.join(missing_pins)}"
                    )
                    break

    if st_scanned > 0:
        results.append(
            {
                "check": "ST W502 CheckReal Syntax",
                "status": "PASS" if not bad_checkreal else "WARN",
                "detail": "All CheckReal(...) calls use Omron W502 4-parameter syntax."
                if not bad_checkreal
                else "; ".join(bad_checkreal)
                + " (use Omron W502 4-parameter syntax: CheckReal(In := ..., Nan => ..., PosInfinite => ..., NegInfinite => ...))",
            }
        )
    return results


_SMC2_EXPLICIT_VERSION_RE = re.compile(r"(?i)(?:^|[\s_-])v(\d+(?:[._-]\d+)*)$")
_SMC2_BARE_EDIT_RE = re.compile(r"[_-](\d+)$")


def parse_smc2_sample_name(path: Path) -> tuple[str, str, tuple[int, ...]]:
    """Return (base name, displayed version, sortable version) for an SMC2 filename."""
    stem = path.stem

    match = _SMC2_EXPLICIT_VERSION_RE.search(stem)
    if match:
        base = stem[: match.start()].rstrip(" _-")
        version_text = match.group(1)
        version = tuple(int(part) for part in re.split(r"[._-]", version_text))
        return base, "v" + version_text, version

    match = _SMC2_BARE_EDIT_RE.search(stem)
    if match:
        base = stem[: match.start()].rstrip(" _-")
        version_text = match.group(1)
        return base, "edit " + version_text, (int(version_text),)

    return stem, "", (0,)


def catalog_smc2_directory(directory: Path) -> list[dict[str, Any]]:
    if not directory.is_dir():
        raise Smc2Error(f"Directory not found: {directory}")

    grouped: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(directory.glob("*.smc2"), key=lambda item: item.name.lower()):
        base, version_text, version_rank = parse_smc2_sample_name(path)
        entry = {
            "path": path,
            "base": base,
            "version": version_text,
            "rank": version_rank,
        }
        grouped.setdefault(base, []).append(entry)

    catalog: list[dict[str, Any]] = []
    for _base, entries in sorted(grouped.items(), key=lambda item: item[0].lower()):
        latest = max(entries, key=lambda entry: entry["rank"])
        for entry in entries:
            entry["latest"] = entry["path"] == latest["path"]
            catalog.append(entry)
    return catalog
