"""Command-line interface handlers, parser builder, and ``main`` entry point."""

from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path

from .audit import (
    audit_project,
    catalog_smc2_directory,
    diff_archives,
    verify_archive,
)
from .axes import generate_multiaxis_tsv, op_add_axis, op_set_axis
from .contract import _load_tag_profiles, check_contract, format_contract_report
from .diff import format_semantic_diff, semantic_diff
from .hardware import format_hardware_report, inspect_hardware
from .ld_ops import (
    _format_ld_export_text,
    _load_ld_spec,
    op_add_ld_pou,
    op_export_ld,
    op_sync_ld,
)
from .ld_templates import op_build_ladder
from .models import (
    _AXIS_COUNT_MODE_NAME_TO_ENUM,
    _AXIS_TYPE_NAME_TO_ENUM,
    _AXIS_UNIT_NAME_TO_ENUM,
    _AXIS_USE_NAME_TO_ENUM,
    DEFAULT_PUBLISH_VALUE,
    Project,
    Smc2Error,
)
from .pous import (
    _pou_short_type,
    op_add_st_pou,
    op_export_code,
    op_export_ld_svg,
    op_export_st,
    op_set_task,
    op_sync_st,
)
from .sim3d import format_sim3d_report, inspect_sim3d
from .vars import (
    op_add_var,
    op_fix_section0,
    op_publish,
    op_remove_var,
    op_sync,
    op_unpublish,
    read_tsv,
)


def _cmd_info(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    print(f"{proj.path.name}: {len(proj.infos)} entries")
    meta = proj.project_metadata()
    summary_parts: list[str] = []
    if meta["controller"]:
        ctrl_str = f"{meta['controller']} {meta['version']}".strip()
        summary_parts.append(f"Controller: {ctrl_str}")
    if meta["var_formats"]:
        summary_parts.append(f"Vars: {'/'.join(meta['var_formats'])}")
    if meta["ladder_formats"]:
        summary_parts.append(f"Ladder: {'/'.join(meta['ladder_formats'])}")
    if summary_parts:
        print(f"  {' | '.join(summary_parts)}")
    for t in proj.tables():
        user = [v for v in t.vars if not v.is_system]
        kind = "GLOBAL" if t.is_global else "POU-LOCAL"
        pub = sum(1 for v in t.vars if v.publication != "NoPublication")
        fmt_tag = "[SLWD]" if t.is_slwd else "[XML]"
        print(f"  [{kind}]{fmt_tag} {t.entry.split('/')[-1]}: {len(t.vars)} vars ({len(user)} user), {pub} published")
    sim3d = inspect_sim3d(proj)
    if sim3d["has_sim3d"]:
        models = sim3d["models"]
        if models:
            m0 = models[0]
            label = m0.get("mecha_type") or m0.get("entity_type") or "Model"
            vars_0 = m0.get("variables") or []
            if vars_0 and vars_0[0].get("name"):
                label = f"{label}: {vars_0[0]['name']}"
            elif m0.get("name"):
                label = f"{label}: {m0['name']}"
            model_str = f"{len(models)} model{'s' if len(models) != 1 else ''} ({label})"
        else:
            model_str = "0 models"
        cad_parts = sum(len(m.get("cad_parts") or []) for m in models)
        cad_mb = sim3d["cad_uncompressed_bytes"] / (1024 * 1024)
        scripts_n = len(sim3d["shape_scripts"])
        print(
            f"  3D Sim: {model_str}, {cad_parts} CAD part{'s' if cad_parts != 1 else ''} "
            f"({cad_mb:.1f} MB uncomp), {scripts_n} ShapeScript{'s' if scripts_n != 1 else ''}"
        )
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    if getattr(args, "pou", None):
        if args.scope == "global":
            raise Smc2Error("--pou cannot be combined with --scope global.")
        tables = [proj.pou_var_table(args.pou)]
    else:
        tables = proj.tables()
    for t in tables:
        if args.scope and (args.scope == "global") != t.is_global:
            continue
        for v in t.vars:
            if v.is_system and not args.all:
                continue
            if args.published and v.publication == "NoPublication":
                continue
            scope = "global" if t.is_global else "local "
            print(f"{scope}  {v.name:<28} {v.data_type:<18} {v.publication}")
    return 0


def _finish(proj: Project, args: argparse.Namespace, log: list[str]) -> int:
    for line in log:
        print("  " + line)
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0
    out = Path(args.output)
    proj.save(out, force=args.force)
    print(f"Wrote {out}")
    changed = diff_archives(Project(Path(args.project)), Project(out))
    print("Changed entries: " + (", ".join(c[2:].split("/")[-1] for c in changed) or "none"))
    print("Next: open the output in Sysmac Studio, rebuild (F7), and compare before transferring.")
    return 0


def _cmd_add_var(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(
        proj,
        args,
        op_add_var(
            proj,
            args.name,
            args.dtype,
            scope=args.scope,
            pou=args.pou,
            initial=args.initial,
            comment=args.comment,
            publish=args.publish,
            publish_value=args.publish_value,
            update=args.update,
        ),
    )


def _cmd_remove_var(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(
        proj,
        args,
        op_remove_var(
            proj,
            args.names,
            scope=args.scope,
            pou=args.pou,
            allow_referenced=args.allow_referenced,
        ),
    )


def _cmd_list_axes(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    axes = proj.axes()
    if args.json:
        payload = [
            {
                "name": a.name,
                "axis_number": a.axis_number,
                "entity_id": a.entity_id,
                "xml_entry": a.xml_entry,
                "axis_type": a.axis_type,
                "use_axis": a.use_axis,
                "output_device": a.output_device,
                "unit": a.unit,
                "pulses_per_rev": a.pulses_per_rev,
                "travel_per_rev": a.travel_per_rev,
                "max_velocity": a.max_velocity,
                "max_jog_velocity": a.max_jog_velocity,
                "max_accel": a.max_accel,
                "max_decel": a.max_decel,
                "max_torque_pos": a.max_torque_pos,
                "max_torque_neg": a.max_torque_neg,
                "soft_limit_mode": a.soft_limit_mode,
                "soft_limit_pos": a.soft_limit_pos,
                "soft_limit_neg": a.soft_limit_neg,
                "homing_mode": a.homing_mode,
                "homing_velocity": a.homing_velocity,
                "count_mode": a.count_mode,
                "encoder_type": a.encoder_type,
            }
            for a in axes
        ]
        print(json.dumps(payload, indent=2))
        return 0
    if not axes:
        print("No axes found.")
        return 0
    print(
        f"{'#':<3} {'Name':<14} {'Type':<16} {'Use':<7} {'Unit':<6} "
        f"{'Pls/Rev':<10} {'Trv/Rev':<10} {'MaxVel':<12} {'MaxJogVel':<11} "
        f"{'SoftLimits':<12} {'Homing':<14} {'Count':<7} {'OutputDevice'}"
    )
    for a in axes:
        print(
            f"{a.axis_number:<3} {a.name:<14} {a.axis_type:<16} {a.use_axis:<7} {a.unit:<6} "
            f"{a.pulses_per_rev:<10} {a.travel_per_rev:<10} {a.max_velocity:<12} {a.max_jog_velocity:<11} "
            f"{a.soft_limit_mode:<12} {a.homing_mode:<14} {a.count_mode:<7} {a.output_device}"
        )
        if getattr(args, "verbose", False):
            unit_sfx = f" {a.unit}" if a.unit else ""
            print(
                f"    SoftLimits: {a.soft_limit_mode or 'n/a'} "
                f"({a.soft_limit_neg or 'n/a'}..{a.soft_limit_pos or 'n/a'}{unit_sfx}) | "
                f"Accel/Decel: {a.max_accel or 'n/a'}/{a.max_decel or 'n/a'} | "
                f"Torque+/−: {a.max_torque_pos or 'n/a'}/{a.max_torque_neg or 'n/a'}"
            )
            print(
                f"    Homing: {a.homing_mode or 'n/a'} @ {a.homing_velocity or 'n/a'} | "
                f"Count: {a.count_mode or 'n/a'} | Encoder: {a.encoder_type or 'n/a'}"
            )
    return 0


def _cmd_hardware(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    summary = inspect_hardware(proj)
    if args.json:
        print(json.dumps(summary.to_dict(), indent=2))
    else:
        print(format_hardware_report(summary))
    return 0


def _cmd_set_axis(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_set_axis(
        proj,
        args.axis_name,
        unit=args.unit,
        pulses_per_rev=args.pulses_per_rev,
        travel_per_rev=args.travel_per_rev,
        max_vel=args.max_vel,
        max_jog_vel=args.max_jog_vel,
        max_accel=args.max_accel,
        max_decel=args.max_decel,
        max_torque_pos=args.max_torque_pos,
        max_torque_neg=args.max_torque_neg,
        soft_limit_mode=args.soft_limit_mode,
        soft_limit_pos=args.soft_limit_pos,
        soft_limit_neg=args.soft_limit_neg,
        homing_mode=args.homing_mode,
        homing_vel=args.homing_vel,
        count_mode=args.count_mode,
        axis_type=args.axis_type,
        use_axis=args.use_axis,
    )
    return _finish(proj, args, log)


def _cmd_add_axis(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_add_axis(
        proj,
        args.axis_name,
        axis_number=args.axis_number,
        from_axis=args.from_axis,
        axis_type=args.axis_type,
        output_device=args.output_device,
        unit=args.unit,
        pulses_per_rev=args.pulses_per_rev,
        travel_per_rev=args.travel_per_rev,
        max_vel=args.max_vel,
        max_jog_vel=args.max_jog_vel,
        soft_limit_mode=args.soft_limit_mode,
        soft_limit_pos=args.soft_limit_pos,
        soft_limit_neg=args.soft_limit_neg,
        homing_mode=args.homing_mode,
        count_mode=args.count_mode,
    )
    return _finish(proj, args, log)


def _cmd_list_pous(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    pous = proj.pous()
    if args.json:
        payload = [
            {
                "name": p.name,
                "subtype": p.subtype,
                "type": _pou_short_type(p.subtype),
                "program_id": p.program_id,
                "var_table_id": p.var_table_id,
                "body_entries": [
                    {"entry": e, "subtype": s, "name": n} for e, s, n in p.body_entries
                ],
                "tasks": p.tasks,
            }
            for p in pous
        ]
        print(json.dumps(payload, indent=2))
        return 0
    if not pous:
        print("No Program POUs found.")
        return 0
    print(f"{'POU':<20} {'Type':<6} {'Var Table GUID':<38} {'Bodies':<24} {'Tasks'}")
    for p in pous:
        bodies = f"{len(p.body_entries)}: " + ", ".join(n or s for _e, s, n in p.body_entries)
        tasks = ", ".join(p.tasks) if p.tasks else "unassigned"
        print(f"{p.name:<20} {_pou_short_type(p.subtype):<6} {p.var_table_id:<38} {bodies:<24} {tasks}")
    return 0


def _cmd_export_st(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    _pou, body = op_export_st(proj, args.pou)
    if args.output:
        out = Path(args.output)
        if out.exists() and not args.force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(body, encoding="utf-8", newline="\n")
        print(f"Exported ST source for '{args.pou}' to {out}")
    else:
        print(body, end="")
    return 0


def _cmd_add_st_pou(args: argparse.Namespace) -> int:
    st_path = Path(args.st)
    if not st_path.is_file():
        raise Smc2Error(f"ST file not found: {st_path}")
    st_source = st_path.read_text(encoding="utf-8-sig")
    proj = Project(Path(args.project))
    log = op_add_st_pou(
        proj,
        args.pou,
        st_source,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        task=args.task,
        unassign_pou=args.unassign_pou,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_set_task(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_set_task(proj, args.task, assign=args.assign, unassign=args.unassign)
    return _finish(proj, args, log)


def _cmd_export_ld(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    if args.format == "svg":
        pou_name, sec_name, rendered = op_export_ld_svg(proj, args.pou_name, section=args.section)
    else:
        data = op_export_ld(proj, args.pou_name, section=args.section)
        pou_name, sec_name = data["pou"], data["section"]
        rendered = json.dumps(data, indent=2) + "\n" if args.format == "json" else _format_ld_export_text(data)
    if args.output:
        out = Path(args.output)
        if out.exists() and not args.force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"Exported LD section '{sec_name}' of '{pou_name}' to {out}")
    else:
        print(rendered, end="")
    return 0


def _cmd_export_code(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    result = op_export_code(proj, Path(args.output), st_ext=args.st_ext, force=args.force)
    print(
        f"Exported {len(result['st_files'])} ST POU(s) and {len(result['ld_files'])} LD section(s) "
        f"to {result['out_dir']} (index: {result['index']})"
    )
    return 0


def _cmd_sync_ld(args: argparse.Namespace) -> int:
    spec = _load_ld_spec(Path(args.ld))
    proj = Project(Path(args.project))
    log = op_sync_ld(
        proj,
        args.pou,
        spec,
        section=args.section,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_add_ld_pou(args: argparse.Namespace) -> int:
    spec = _load_ld_spec(Path(args.ld)) if args.ld else None
    proj = Project(Path(args.project))
    log = op_add_ld_pou(
        proj,
        args.pou,
        ld_spec=spec,
        preset=args.preset,
        section_name=args.section,
        axis_name=args.axis,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        task=args.task,
        unassign_pou=args.unassign_pou,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_sync_st(args: argparse.Namespace) -> int:
    st_path = Path(args.st)
    if not st_path.is_file():
        raise Smc2Error(f"ST file not found: {st_path}")
    st_source = st_path.read_text(encoding="utf-8-sig")
    proj = Project(Path(args.project))
    log = op_sync_st(
        proj,
        args.pou,
        st_source,
        globals_tsv=Path(args.globals_tsv) if args.globals_tsv else None,
        externals_tsv=Path(args.externals_tsv) if args.externals_tsv else None,
        internals_tsv=Path(args.internals_tsv) if args.internals_tsv else None,
        publish_value=args.publish_value,
    )
    return _finish(proj, args, log)


def _cmd_publish(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_publish(proj, args.names, args.publish_value))


def _cmd_unpublish(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_unpublish(proj, args.names))


def _cmd_sync(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    rows = read_tsv(Path(args.tsv))
    return _finish(proj, args, op_sync(proj, rows, args.publish_value, scope=args.scope, pou=args.pou))


def _cmd_fix_section0(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    return _finish(proj, args, op_fix_section0(proj))


def _cmd_build_ladder(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project))
    log = op_build_ladder(
        proj,
        template=args.template,
        publish_value=args.publish_value,
        axis_name=args.axis,
        backend=args.backend,
        parallel_latch=args.parallel_latch,
        max_rpm=args.max_rpm,
        pulses_per_rev=args.pulses_per_rev,
        ramp_seconds=args.ramp_seconds,
    )
    rc = _finish(proj, args, log)
    if rc == 0 and not args.dry_run:
        root_dir = Path(__file__).resolve().parent.parent.parent
        src_dir = root_dir / "src"
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from smc2_reader import read_smc2

        out = Path(args.output)
        summary = read_smc2(out)
        print(
            f"Validated with read_smc2(): {summary.global_var_count} globals "
            f"({len(summary.published_global_names)} published), "
            f"{len(summary.axes)} axes, {len(summary.drives)} drives, "
            f"profile={summary.recommended_profile!r}."
        )
    return rc


def _cmd_verify(args: argparse.Namespace) -> int:
    problems = verify_archive(Path(args.project))
    if args.other:
        a, b = Project(Path(args.project)), Project(Path(args.other))
        for line in diff_archives(a, b):
            print(line)
    for p in problems:
        print("PROBLEM: " + p)
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def _cmd_catalog(args: argparse.Namespace) -> int:
    catalog = catalog_smc2_directory(Path(args.directory))
    entries = [entry for entry in catalog if not args.latest_only or entry["latest"]]
    if args.json:
        payload = []
        for entry in entries:
            item = {
                "base": entry["base"],
                "file": entry["path"].name,
                "version": entry["version"],
                "latest": entry["latest"],
            }
            if args.verify:
                problems = verify_archive(entry["path"])
                item["archive"] = "OK" if not problems else "ERROR"
            if args.audit:
                try:
                    rows = audit_project(entry["path"], profile="auto")
                    item["audit"] = "PASS" if not any(row["status"] == "FAIL" for row in rows) else "FAIL"
                    item["audit_warnings"] = sum(row["status"] == "WARN" for row in rows)
                except (Smc2Error, zipfile.BadZipFile):
                    item["audit"] = "ERROR"
            payload.append(item)
        print(json.dumps(payload, indent=2))
        return 0

    for entry in entries:
        marker = "  LATEST CANDIDATE" if entry["latest"] else ""
        version = entry["version"] or "unversioned"
        status = ""
        if args.verify:
            problems = verify_archive(entry["path"])
            status = "  archive=OK" if not problems else "  archive=ERROR"
        if args.audit:
            try:
                rows = audit_project(entry["path"], profile="auto")
                failed = any(row["status"] == "FAIL" for row in rows)
                warnings = sum(row["status"] == "WARN" for row in rows)
                status += "  audit=" + ("FAIL" if failed else ("WARN" if warnings else "PASS"))
            except (Smc2Error, zipfile.BadZipFile):
                status += "  audit=ERROR"
        print(f"{entry['path'].name}  |  {entry['base']}  |  {version}{marker}{status}")

    if catalog:
        print("\nHighest version/edit number is used only as a preference for the next Sysmac Studio test.")
        print("It is not proof that the project builds, compiles, or transfers to a PLC.")
    return 0


def _cmd_audit(args: argparse.Namespace) -> int:
    rows = audit_project(Path(args.project), motor_model=args.motor, profile=args.profile)
    has_fail = False
    for r in rows:
        print(f"[{r['status']}] {r['check']}: {r['detail']}")
        if r["status"] == "FAIL":
            has_fail = True
    return 1 if has_fail else 0


def _cmd_check_contract(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    report = check_contract(
        proj,
        profile=args.profile,
        config_path=Path(args.config) if args.config else None,
    )
    if args.export_contract:
        out = Path(args.export_contract)
        if out.exists() and not args.force:
            raise Smc2Error(f"{out} already exists; pass --force to overwrite it.")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_contract_report(report))
    return 0 if report["ok"] else 1


def _cmd_diff(args: argparse.Namespace) -> int:
    skip_cad = not args.raw
    proj_a = Project(Path(args.old_project), skip_cad_payloads=skip_cad)
    proj_b = Project(Path(args.new_project), skip_cad_payloads=skip_cad)
    if args.raw:
        raw_lines = diff_archives(proj_a, proj_b)
        for line in raw_lines:
            print(line)
        return 1 if (args.exit_code and raw_lines) else 0
    diff = semantic_diff(proj_a, proj_b)
    if args.json:
        print(json.dumps(diff, indent=2))
    else:
        print(format_semantic_diff(diff))
    return 1 if (args.exit_code and diff["has_changes"]) else 0


def _cmd_sim3d(args: argparse.Namespace) -> int:
    proj = Project(Path(args.project), skip_cad_payloads=True)
    summary = inspect_sim3d(proj)
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        print(format_sim3d_report(summary))
    return 0


def _cmd_gen_multiaxis(args: argparse.Namespace) -> int:
    tsv_text = generate_multiaxis_tsv(
        num_axes=int(args.axes),
        profile=args.profile,
        include_sdo=not args.no_sdo,
    )
    if args.output:
        out_path = Path(args.output)
        if out_path.exists() and not args.force:
            raise Smc2Error(f"Output already exists: {out_path} (pass --force to overwrite)")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(tsv_text, encoding="utf-8")
        print(f"Wrote multi-axis Sysmac TSV ({args.axes} axes) to {out_path}")
    else:
        print(tsv_text, end="")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add_edit_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("-o", "--output", help="new .smc2 to write (required unless --dry-run)")
        p.add_argument("--force", action="store_true", help="overwrite the output file if it exists")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--publish-value", default=DEFAULT_PUBLISH_VALUE,
                       help=f"XML value for 'Publish Only' (default {DEFAULT_PUBLISH_VALUE})")

    p = sub.add_parser("info")
    p.add_argument("project")
    p.set_defaults(fn=_cmd_info)

    p = sub.add_parser("list")
    p.add_argument("project")
    p.add_argument("--scope", choices=["global", "local"])
    p.add_argument("--pou", default=None, help="filter local variables to a specific Program (from .oem)")
    p.add_argument("--published", action="store_true")
    p.add_argument("--all", action="store_true", help="include system variables")
    p.set_defaults(fn=_cmd_list)

    p = sub.add_parser("publish")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_publish)

    p = sub.add_parser("unpublish")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_unpublish)

    p = sub.add_parser("add-var")
    p.add_argument("project")
    p.add_argument("name")
    p.add_argument("dtype")
    p.add_argument("--scope", choices=["global", "external", "local"], default="global")
    p.add_argument("--pou", default=None, help="target Program name (resolved from .oem)")
    p.add_argument("--initial", default="", help="initial value")
    p.add_argument("--comment", default="", help="variable comment")
    p.add_argument("--publish", action="store_true", help="publish global variable (global scope only)")
    p.add_argument("--update", action="store_true", help="update existing variable if present")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_var)

    p = sub.add_parser("remove-var")
    p.add_argument("project")
    p.add_argument("names", nargs="+")
    p.add_argument("--scope", choices=["global", "external", "local"], default="global")
    p.add_argument("--pou", default=None, help="target Program name (resolved from .oem)")
    p.add_argument("--allow-referenced", action="store_true", help="allow removing variables referenced in LD/ST")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_remove_var)

    p = sub.add_parser("sync")
    p.add_argument("project")
    p.add_argument("--tsv", required=True)
    p.add_argument(
        "--scope",
        choices=["global", "external", "all"],
        default="global",
        help="sync target: global (default), external (POU VAR_EXTERNAL), or all",
    )
    p.add_argument("--pou", default=None, help="target Program name for external/all sync (from .oem)")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync)

    p = sub.add_parser("verify")
    p.add_argument("project")
    p.add_argument("other", nargs="?")
    p.set_defaults(fn=_cmd_verify)

    p = sub.add_parser("catalog")
    p.add_argument("directory", nargs="?", default="SMC2 samples",
                   help="directory containing .smc2 samples (default: SMC2 samples)")
    p.add_argument("--latest-only", action="store_true", help="show only the highest version/edit in each family")
    p.add_argument("--verify", action="store_true", help="run offline ZIP/XML archive verification")
    p.add_argument("--audit", action="store_true", help="run the offline pre-transfer audit for each candidate")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.set_defaults(fn=_cmd_catalog)

    p = sub.add_parser("audit")
    p.add_argument("project")
    p.add_argument("--motor", default="R88M-K20030H-BS2")
    p.add_argument(
        "--profile",
        choices=["auto", "Standard (HMI_*)", "Test Ladder (Section0)", "3-Servo Sequence"],
        default="auto",
        help="SoftHMI tag profile to audit against (default: auto)",
    )
    p.set_defaults(fn=_cmd_audit)

    tag_profiles, default_profile = _load_tag_profiles()
    profile_list = ", ".join(repr(name) for name in sorted(tag_profiles))
    p = sub.add_parser("check-contract")
    p.add_argument("project")
    p.add_argument(
        "--profile",
        default=None,
        help=(
            f"SoftHMI tag profile to check (default: config tag_profile or {default_profile!r}; "
            f"available: {profile_list})"
        ),
    )
    p.add_argument(
        "--config",
        default=None,
        help="optional SoftHMI JSON config (e.g. softhmi_config.json) for profile/tag overrides",
    )
    p.add_argument("--json", action="store_true", help="print JSON report to stdout")
    p.add_argument(
        "--export-contract",
        default=None,
        help="write JSON contract report to file (refuses overwrite unless --force)",
    )
    p.add_argument("--force", action="store_true", help="allow overwriting --export-contract target")
    p.set_defaults(fn=_cmd_check_contract)

    p = sub.add_parser("diff")
    p.add_argument("old_project")
    p.add_argument("new_project")
    p.add_argument("--json", action="store_true", help="print semantic diff JSON to stdout")
    p.add_argument("--raw", action="store_true", help="print raw ZIP-member diff_archives() lines")
    p.add_argument(
        "--exit-code",
        action="store_true",
        help="return exit code 1 when differences exist, 0 when identical",
    )
    p.set_defaults(fn=_cmd_diff)

    p = sub.add_parser("sim3d", help="inspect embedded 3D simulation metadata (read-only)")
    p.add_argument("project")
    p.add_argument("--json", action="store_true", help="print 3D simulation metadata JSON to stdout")
    p.set_defaults(fn=_cmd_sim3d)

    p = sub.add_parser("hardware", help="inspect controller, PLC tasks, servo drives, and axis settings (read-only)")
    p.add_argument("project")
    p.add_argument("--json", action="store_true", help="print hardware summary JSON to stdout")
    p.set_defaults(fn=_cmd_hardware)

    p = sub.add_parser("fix-section0")
    p.add_argument("project")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_fix_section0)

    p = sub.add_parser("build-ladder")
    p.add_argument("project", help="baseline .smc2 archive (e.g. pruebaplc.smc2)")
    p.add_argument(
        "--template",
        choices=["3wire", "servo", "3wire-servo", "3servo-sequence"],
        default="3wire-servo",
        help="pure-ladder template to generate (default: 3wire-servo)",
    )
    p.add_argument("--axis", default="MC_Axis000", help="target axis name (default: MC_Axis000)")
    p.add_argument("--max-rpm", type=float, default=3000.0, help="three-servo maximum speed in RPM")
    p.add_argument(
        "--pulses-per-rev",
        type=float,
        default=1_048_576.0,
        help="axis pulses per revolution for 3servo-sequence (default 1048576)",
    )
    p.add_argument(
        "--ramp-seconds",
        type=float,
        default=10.0,
        help="seconds from zero to max RPM; also used for controlled stop/reversal ramps",
    )
    p.add_argument(
        "--backend",
        choices=["auto", "xml", "ndjson"],
        default="auto",
        help="ladder serialization backend: auto (default), xml (v1.30), or ndjson (v1.40+)",
    )
    p.add_argument(
        "--parallel-latch",
        action="store_true",
        help="use parallel OR seal-in branch instead of Set/Reset coils (recommended with --backend ndjson)",
    )
    add_edit_args(p)
    p.set_defaults(fn=_cmd_build_ladder)

    p = sub.add_parser("list-axes")
    p.add_argument("project")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.add_argument("-v", "--verbose", action="store_true", help="show soft limits, dynamics, torque, homing, and encoder details")
    p.set_defaults(fn=_cmd_list_axes)

    p = sub.add_parser("set-axis")
    p.add_argument("project")
    p.add_argument("axis_name")
    p.add_argument("--unit", choices=list(_AXIS_UNIT_NAME_TO_ENUM), default=None)
    p.add_argument("--pulses-per-rev", default=None, help="NexAxisUnitsNumerator")
    p.add_argument("--travel-per-rev", default=None, help="NexAxisUnitsDenominator")
    p.add_argument("--max-vel", default=None, help="NexAxisMaxVelocity")
    p.add_argument("--max-jog-vel", default=None, help="NexAxisMaxJogVelocity")
    p.add_argument("--max-accel", default=None, help="NexAxisMaxAcceleration")
    p.add_argument("--max-decel", default=None, help="NexAxisMaxDeceleration")
    p.add_argument("--max-torque-pos", default=None, help="NexAxisMaxPositiveTorqueLimit")
    p.add_argument("--max-torque-neg", default=None, help="NexAxisMaxNegativeTorqueLimit")
    p.add_argument(
        "--soft-limit-mode",
        default=None,
        help="invalid, cmd-decel, cmd-imm, fb-decel, fb-imm, or raw Sysmac enum",
    )
    p.add_argument("--soft-limit-pos", default=None, help="NexAxisPositiveSoftwareLimit")
    p.add_argument("--soft-limit-neg", default=None, help="NexAxisNegativeSoftwareLimit")
    p.add_argument("--homing-mode", default=None, help="NexAxisHomingMode")
    p.add_argument("--homing-vel", default=None, help="NexAxisHomingVelocity")
    p.add_argument("--count-mode", choices=list(_AXIS_COUNT_MODE_NAME_TO_ENUM), default=None)
    p.add_argument("--axis-type", choices=list(_AXIS_TYPE_NAME_TO_ENUM), default=None)
    p.add_argument("--use-axis", choices=list(_AXIS_USE_NAME_TO_ENUM), default=None)
    add_edit_args(p)
    p.set_defaults(fn=_cmd_set_axis)

    p = sub.add_parser("add-axis")
    p.add_argument("project")
    p.add_argument("axis_name")
    p.add_argument("--axis-number", type=int, default=None, help="axis number 0..63 (default: lowest unused)")
    p.add_argument("--from-axis", default=None, help="existing axis name to clone (default: first axis)")
    p.add_argument(
        "--axis-type",
        choices=["virtual-servo", "virtual-encoder", "servo", "encoder"],
        default="virtual-servo",
    )
    p.add_argument("--output-device", default=None, help="EtherCAT slave device UUID (required for physical servo/encoder)")
    p.add_argument("--unit", choices=list(_AXIS_UNIT_NAME_TO_ENUM), default=None)
    p.add_argument("--pulses-per-rev", default=None, help="NexAxisUnitsNumerator")
    p.add_argument("--travel-per-rev", default=None, help="NexAxisUnitsDenominator")
    p.add_argument("--max-vel", default=None, help="NexAxisMaxVelocity")
    p.add_argument("--max-jog-vel", default=None, help="NexAxisMaxJogVelocity")
    p.add_argument(
        "--soft-limit-mode",
        default=None,
        help="invalid, cmd-decel, cmd-imm, fb-decel, fb-imm, or raw Sysmac enum",
    )
    p.add_argument("--soft-limit-pos", default=None, help="NexAxisPositiveSoftwareLimit")
    p.add_argument("--soft-limit-neg", default=None, help="NexAxisNegativeSoftwareLimit")
    p.add_argument("--homing-mode", default=None, help="NexAxisHomingMode")
    p.add_argument("--count-mode", choices=list(_AXIS_COUNT_MODE_NAME_TO_ENUM), default=None)
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_axis)

    p = sub.add_parser("list-pous")
    p.add_argument("project")
    p.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    p.set_defaults(fn=_cmd_list_pous)

    p = sub.add_parser("export-st")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="target ST Program name (resolved from .oem)")
    p.add_argument("-o", "--output", help="write ST source to file (default: stdout)")
    p.add_argument("--force", action="store_true", help="overwrite output file if it exists")
    p.set_defaults(fn=_cmd_export_st)

    p = sub.add_parser("add-st-pou")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="new ST Program POU name")
    p.add_argument("--st", required=True, help="path to UTF-8 .st source file")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    p.add_argument("--task", default=None, help="optional NexTask name to assign the new POU to")
    p.add_argument("--unassign-pou", default=None, help="optional existing POU to unassign from --task")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_st_pou)

    p = sub.add_parser("set-task")
    p.add_argument("project")
    p.add_argument("--task", required=True, help="target NexTask name in .oem")
    p.add_argument("--assign", nargs="+", default=None, help="POU name(s) to assign to the task")
    p.add_argument("--unassign", nargs="+", default=None, help="POU name(s) to unassign from the task")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_set_task)

    p = sub.add_parser("export-ld")
    p.add_argument("project")
    p.add_argument("pou_name")
    p.add_argument("--section", default=None, help="Ladder section name (required if >1 section)")
    p.add_argument("--format", choices=["text", "json", "svg"], default="text")
    p.add_argument("-o", "--output", default=None, help="write exported output to file (default: stdout)")
    p.add_argument("--force", action="store_true", help="overwrite output file if it exists")
    p.set_defaults(fn=_cmd_export_ld)

    p = sub.add_parser("export-code")
    p.add_argument("project")
    p.add_argument("-o", "--output", required=True, help="output directory for exported ST and LD SVG files")
    p.add_argument(
        "--st-ext",
        choices=[".st", ".txt"],
        default=".st",
        help="file extension for exported ST POUs (default: .st)",
    )
    p.add_argument("--force", action="store_true", help="overwrite existing files in output directory")
    p.set_defaults(fn=_cmd_export_code)

    p = sub.add_parser("sync-ld")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="target LD Program name (resolved from .oem)")
    p.add_argument("--ld", required=True, help="path to declarative JSON Ladder rung spec")
    p.add_argument("--section", default=None, help="Ladder section name (required if >1 section)")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync_ld)

    p = sub.add_parser("add-ld-pou")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="new MultipartLadder Program POU name")
    ld_src = p.add_mutually_exclusive_group(required=True)
    ld_src.add_argument("--ld", default=None, help="path to declarative JSON Ladder rung spec")
    ld_src.add_argument(
        "--preset",
        choices=["3wire", "servo", "3wire-servo", "3servo-sequence"],
        default=None,
        help="built-in pure-ladder preset",
    )
    p.add_argument("--section", default="Section0", help="Ladder section name (default: Section0)")
    p.add_argument("--axis", default="MC_Axis000", help="target axis name for presets (default: MC_Axis000)")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    p.add_argument("--task", default=None, help="optional NexTask name to assign the new POU to")
    p.add_argument("--unassign-pou", default=None, help="optional existing POU to unassign from --task")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_add_ld_pou)

    p = sub.add_parser("sync-st")
    p.add_argument("project")
    p.add_argument("--pou", required=True, help="target ST Program name (resolved from .oem)")
    p.add_argument("--st", required=True, help="path to UTF-8 .st source file")
    p.add_argument("--globals-tsv", default=None, help="optional TSV to sync into VAR_GLOBAL")
    p.add_argument("--externals-tsv", default=None, help="optional TSV to sync into POU VAR_EXTERNAL")
    p.add_argument("--internals-tsv", default=None, help="optional TSV to sync into POU local VAR")
    add_edit_args(p)
    p.set_defaults(fn=_cmd_sync_st)

    p = sub.add_parser("gen-multiaxis")
    p.add_argument("--axes", type=int, default=3, help="Number of servo axes (default: 3)")
    p.add_argument(
        "--profile",
        choices=["Standard (HMI_*)", "Test Ladder (Section0)"],
        default="Standard (HMI_*)",
    )
    p.add_argument("--no-sdo", action="store_true", help="Omit shared HMI_SDO_* mailbox tags")
    p.add_argument("-o", "--output", help="Write TSV to file (default: stdout)")
    p.add_argument("--force", action="store_true", help="Overwrite existing output file")
    p.set_defaults(fn=_cmd_gen_multiaxis)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if (
        getattr(args, "output", None) is None
        and args.cmd in (
            "publish",
            "unpublish",
            "sync",
            "fix-section0",
            "build-ladder",
            "add-var",
            "remove-var",
            "sync-st",
            "add-st-pou",
            "set-task",
            "set-axis",
            "add-axis",
            "sync-ld",
            "add-ld-pou",
        )
        and not args.dry_run
    ):
        print("error: -o/--output is required (the source file is never modified)", file=sys.stderr)
        return 2
    try:
        return args.fn(args)
    except Smc2Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
