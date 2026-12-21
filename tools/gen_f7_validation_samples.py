"""Generate reproducible Sysmac Studio F7 validation ``.smc2`` archives (LD, ST, Mixed ST+LD).

Usage::

    python tools/gen_f7_validation_samples.py --out-dir build/f7_samples
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

_TOOLS_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TOOLS_DIR.parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import smc2_tool as st  # noqa: E402

DEFAULT_BASE = _REPO_ROOT / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"


def _build_ld_only(base_path: Path, out_path: Path) -> None:
    proj = st.Project(base_path)
    ld_spec = {
        "rungs": [
            {
                "kind": "series",
                "comment": "Latch Run on Start and not Stop",
                "contacts": ["HMI_Btn_Start", "!HMI_Btn_Stop"],
                "coil": {"var": "HMI_Sts_Run", "set": True},
            },
            {
                "kind": "parallel_or",
                "comment": "PLC Run indicator OR branch",
                "branches": [["HMI_Sts_Run"], ["HMI_Sts_Ready"]],
                "coil": "HMI_Sts_PLCRun",
            },
            {
                "kind": "move",
                "comment": "Copy TargetPos to ActPos",
                "enable_contacts": ["P_On"],
                "src": "HMI_Param_TargetPos",
                "dst": "HMI_Act_Pos",
                "data_type": "LREAL",
            },
            {
                "kind": "fb",
                "comment": "Run dwell TON timer",
                "fb_type": "TON",
                "instance": "ldTon",
                "enable_contacts": ["HMI_Sts_Run"],
                "in_power_pin": "In",
                "out_power_pin": "Q",
                "out_coil": "ldTonQ",
                "inputs": [{"name": "PT", "type": "TIME", "var": "T#500ms"}],
                "outputs": [{"name": "ET", "type": "TIME", "var": "ldTonET"}],
            },
        ]
    }
    st.op_add_ld_pou(
        proj,
        "CustomLD",
        ld_spec=ld_spec,
        section_name="Section0",
        task="PrimaryTask",
        unassign_pou="Program0",
    )
    for gname, gtype in (
        ("HMI_Btn_Start", "BOOL"),
        ("HMI_Btn_Stop", "BOOL"),
        ("HMI_Sts_Run", "BOOL"),
        ("HMI_Sts_Ready", "BOOL"),
        ("HMI_Sts_PLCRun", "BOOL"),
        ("HMI_Param_TargetPos", "LREAL"),
        ("HMI_Act_Pos", "LREAL"),
    ):
        st.op_add_var(proj, gname, gtype, scope="external", pou="CustomLD", update=True)
    for lname, ltype in (("ldTon", "TON"), ("ldTonQ", "BOOL"), ("ldTonET", "TIME")):
        st.op_add_var(proj, lname, ltype, scope="local", pou="CustomLD", update=True)
    st.op_add_axis(proj, "MC_Axis001", axis_type="virtual-servo")
    proj.save(out_path, force=True)


def _build_st_only(base_path: Path, out_path: Path) -> None:
    proj = st.Project(base_path)
    sdo_tsv = _REPO_ROOT / "sysmac_plc" / "SDO_Mailbox_GlobalVariables.tsv"
    st._op_sync_global(proj, st.read_tsv(sdo_tsv), st.DEFAULT_PUBLISH_VALUE)
    st_src = (_REPO_ROOT / "sysmac_plc" / "HMI_Interface.st").read_text(encoding="utf-8-sig")
    st.op_add_st_pou(
        proj,
        "HMI_Interface",
        st_src,
        globals_tsv=_REPO_ROOT / "sysmac_plc" / "TestLadder_GlobalVariables.tsv",
        externals_tsv=_REPO_ROOT / "sysmac_plc" / "HMI_Interface_Externals.tsv",
        internals_tsv=_REPO_ROOT / "sysmac_plc" / "HMI_Interface_Internals.tsv",
        task="PrimaryTask",
        unassign_pou="Program0",
    )
    st.op_add_axis(proj, "MC_Axis001", axis_type="virtual-servo")
    proj.save(out_path, force=True)


def _build_mixed_st_ld(base_path: Path, out_path: Path) -> None:
    proj = st.Project(base_path)
    sdo_tsv = _REPO_ROOT / "sysmac_plc" / "SDO_Mailbox_GlobalVariables.tsv"
    st._op_sync_global(proj, st.read_tsv(sdo_tsv), st.DEFAULT_PUBLISH_VALUE)
    st_src = (_REPO_ROOT / "sysmac_plc" / "HMI_Interface.st").read_text(encoding="utf-8-sig")
    st.op_add_st_pou(
        proj,
        "HMI_Interface",
        st_src,
        globals_tsv=_REPO_ROOT / "sysmac_plc" / "TestLadder_GlobalVariables.tsv",
        externals_tsv=_REPO_ROOT / "sysmac_plc" / "HMI_Interface_Externals.tsv",
        internals_tsv=_REPO_ROOT / "sysmac_plc" / "HMI_Interface_Internals.tsv",
        task="PrimaryTask",
        unassign_pou="Program0",
    )
    aux_spec = {
        "rungs": [
            {
                "kind": "series",
                "comment": "Mirror PLC Run to auxFlag",
                "contacts": ["HMI_Sts_PLCRun"],
                "coil": "auxFlag",
            },
            {
                "kind": "fb",
                "comment": "Aux heartbeat TON timer",
                "fb_type": "TON",
                "instance": "auxTon",
                "enable_contacts": ["auxFlag"],
                "in_power_pin": "In",
                "out_power_pin": "Q",
                "out_coil": "auxTonQ",
                "inputs": [{"name": "PT", "type": "TIME", "var": "T#500ms"}],
                "outputs": [{"name": "ET", "type": "TIME", "var": "auxTonET"}],
            },
        ]
    }
    st.op_add_ld_pou(
        proj,
        "AuxLogicLD",
        ld_spec=aux_spec,
        section_name="Section0",
        task="PrimaryTask",
    )
    st.op_add_var(proj, "HMI_Sts_PLCRun", "BOOL", scope="external", pou="AuxLogicLD", update=True)
    for lname, ltype in (
        ("auxFlag", "BOOL"),
        ("auxTon", "TON"),
        ("auxTonQ", "BOOL"),
        ("auxTonET", "TIME"),
    ):
        st.op_add_var(proj, lname, ltype, scope="local", pou="AuxLogicLD", update=True)
    st.op_add_axis(proj, "MC_Axis001", axis_type="virtual-servo")
    st.op_set_axis(proj, "MC_Axis001", unit="mm", pulses_per_rev=1048576, travel_per_rev=5)
    proj.save(out_path, force=True)


def generate_all(out_dir: Path, base_path: Path = DEFAULT_BASE) -> list[dict[str, str]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    targets = [
        ("F7_Val_LD_Only.smc2", _build_ld_only),
        ("F7_Val_ST_Only.smc2", _build_st_only),
        ("F7_Val_Mixed_ST_LD.smc2", _build_mixed_st_ld),
    ]
    rows: list[dict[str, str]] = []
    for fname, builder in targets:
        out_path = out_dir / fname
        builder(base_path, out_path)
        probs = st.verify_archive(out_path)
        audit = st.audit_project(out_path)
        proj = st.Project(out_path)
        primary_pous = [p.name for p in proj.pous() if "PrimaryTask" in p.tasks]
        axes = [f"{a.name}#{a.axis_number}" for a in proj.axes()]
        fails = [r for r in audit if r["status"] == "FAIL"]
        warns = [r for r in audit if r["status"] == "WARN"]
        by_check = {r["check"]: r for r in audit}
        task_detail = by_check.get("POU Task Assignment", {}).get("detail", "")
        has_axis_conflict = "referenced by" in task_detail
        checkreal_bad = by_check.get("ST W502 CheckReal Syntax", {}).get("status") == "WARN"
        ok = not probs and not fails and not has_axis_conflict and not checkreal_bad
        rows.append(
            {
                "archive": fname,
                "primary_pous": ", ".join(primary_pous),
                "axes": ", ".join(axes),
                "verify": "OK" if not probs else f"ERR({len(probs)})",
                "audit": f"{len(fails)}F/{len(warns)}W",
                "ok": "PASS" if ok else "FAIL",
            }
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out-dir", required=True, help="Directory to write the 3 F7 validation .smc2 archives")
    ap.add_argument("--base", default=str(DEFAULT_BASE), help=f"Baseline .smc2 (default: {DEFAULT_BASE.name})")
    args = ap.parse_args(argv)

    rows = generate_all(Path(args.out_dir), Path(args.base))
    print(f"{'Archive':<26} {'PrimaryTask POUs':<26} {'Axes':<28} {'Verify':<8} {'Audit':<8} {'Gate'}")
    for r in rows:
        print(
            f"{r['archive']:<26} {r['primary_pous']:<26} {r['axes']:<28} "
            f"{r['verify']:<8} {r['audit']:<8} {r['ok']}"
        )
    return 0 if all(r["ok"] == "PASS" for r in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
