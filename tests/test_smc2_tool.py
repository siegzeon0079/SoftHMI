"""Tests for tools/smc2_tool.py using a synthetic .smc2 (and the real project if present)."""

from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from tools import smc2_tool as st

NL = "\r\r\n"  # Sysmac Studio really writes this


def _var(name, dtype, group, pub="NoPublication", init="", const="false"):
    return (
        f'    <Variable DataTypeName="{dtype}" Name="{name}" Address="" Length="" Retained="false" '
        f'InitialValue="{init}" Comment="" NetworkPublication="{pub}" IsReadOnlyNetwork="false" '
        f'Edge="NoEdge" Id="00000000-0000-0000-0000-0000000000{len(name):02d}" Order="" '
        f'IsControllerVariable="false" IsReadOnly="false" IsConstant="{const}" Group="{group}" '
        f'IsAddedInOnlineEdit="false" InitialValueArrayLength="" />'
    )


def _xml(group, vars_):
    body = NL.join(vars_)
    return (
        f'\ufeff<?xml version="1.0" encoding="utf-8"?>{NL}<data>{NL}'
        f'  <VariableGroup Name="{group}" Attribute="" ViewType="DefaultGroup">{NL}{body}{NL}'
        f"  </VariableGroup>{NL}</data>"
    )


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    path = tmp_path / "demo.smc2"
    glob = _xml("VAR_GLOBAL", [_var("MC_Axis000", "_sAXIS_REF", "VAR_GLOBAL", const="true")])
    loc = _xml(
        "VAR",
        [
            _var("mc_en", "BOOL", "VAR", init="TRUE"),
            _var("pwr1", "MC_Power", "VAR"),
            _var("MC_Axis000", "_sAXIS_REF", "VAR_EXTERNAL", const="true"),
        ],
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("sol/globals.xml", glob.encode("utf-8"))
        zf.writestr("sol/prog.xml", loc.encode("utf-8"))
        zf.writestr("sol/other.bin", b"\x00\x01binary")
    return path


@pytest.fixture()
def tsv(tmp_path: Path) -> Path:
    p = tmp_path / "vars.tsv"
    p.write_text(
        "Name\tData Type\tInitial Value\tAT\tRetain\tConstant\tNetwork Publish\tComment\n"
        "mc_en\tBOOL\tTRUE\t\tFALSE\tFALSE\tPublish Only\tmaster control\n"
        "HMI_Heartbeat\tUDINT\t0\t\tFALSE\tFALSE\tPublish Only\tbeat & <test>\n",
        encoding="utf-8",
    )
    return p


def test_sync_promotes_adds_and_preserves_everything_else(project: Path, tsv: Path, tmp_path: Path) -> None:
    out = tmp_path / "out.smc2"
    assert st.main(["sync", str(project), "--tsv", str(tsv), "-o", str(out)]) == 0

    before, after = st.Project(project), st.Project(out)
    assert before.data["sol/other.bin"] == after.data["sol/other.bin"]
    assert [i.filename for i in before.infos] == [i.filename for i in after.infos]

    g = {v.name: v for v in after.global_table().vars}
    assert g["mc_en"].publication == st.DEFAULT_PUBLISH_VALUE
    assert g["mc_en"].initial == "TRUE"
    assert g["HMI_Heartbeat"].data_type == "UDINT"
    assert g["HMI_Heartbeat"].comment == "beat & <test>"  # escaped and round-tripped

    loc = {v.name: v for v in after.local_tables()[0].vars}
    assert loc["mc_en"].group == "VAR_EXTERNAL", "promoted local must become an External reference"
    assert loc["pwr1"].group == "VAR", "function block instances stay local"
    # Sysmac's odd line endings and BOM survive
    raw = after.data["sol/globals.xml"]
    assert raw.startswith(b"\xef\xbb\xbf") and b"\r\r\n" in raw
    assert st.verify_archive(out) == []


def test_source_is_never_modified_or_overwritten(project: Path, tsv: Path, tmp_path: Path) -> None:
    original = project.read_bytes()
    assert st.main(["sync", str(project), "--tsv", str(tsv), "-o", str(project)]) == 1
    out = tmp_path / "out.smc2"
    out.write_bytes(b"keep me")
    assert st.main(["sync", str(project), "--tsv", str(tsv), "-o", str(out)]) == 1
    assert out.read_bytes() == b"keep me"
    assert st.main(["sync", str(project), "--tsv", str(tsv), "-o", str(out), "--force"]) == 0
    assert project.read_bytes() == original
    assert st.main(["sync", str(project), "--tsv", str(tsv)]) == 2  # -o required


def test_type_mismatch_and_system_variable_are_rejected(project: Path, tmp_path: Path) -> None:
    bad = tmp_path / "bad.tsv"
    bad.write_text(
        "Name\tData Type\tInitial Value\tAT\tRetain\tConstant\tNetwork Publish\tComment\n"
        "mc_en\tWORD\t0\t\tFALSE\tFALSE\tPublish Only\t\n",
        encoding="utf-8",
    )
    assert st.main(["sync", str(project), "--tsv", str(bad), "-o", str(tmp_path / "o.smc2")]) == 1
    assert not (tmp_path / "o.smc2").exists()


def test_publish_command_and_missing_name(project: Path, tmp_path: Path) -> None:
    out = tmp_path / "p.smc2"
    assert st.main(["publish", str(project), "MC_Axis000", "-o", str(out), "--publish-value", "Custom"]) == 0
    g = {v.name: v for v in st.Project(out).global_table().vars}
    assert g["MC_Axis000"].publication == "Custom"
    assert st.main(["publish", str(project), "nope", "-o", str(tmp_path / "q.smc2")]) == 1


def test_verify_detects_duplicates(project: Path, tmp_path: Path) -> None:
    dup = tmp_path / "dup.smc2"
    glob = _xml(
        "VAR_GLOBAL",
        [_var("A", "BOOL", "VAR_GLOBAL"), _var("a", "BOOL", "VAR_GLOBAL")],
    )
    with zipfile.ZipFile(dup, "w") as zf:
        zf.writestr("g.xml", glob.encode("utf-8"))
    assert any("duplicate" in p for p in st.verify_archive(dup))


_REAL_SMC2 = os.environ.get("SOFTHMI_REAL_SMC2", "").strip()


@pytest.mark.skipif(not _REAL_SMC2 or not Path(_REAL_SMC2).is_file(), reason="SOFTHMI_REAL_SMC2 not set")
def test_real_project_sync_roundtrip(tmp_path: Path) -> None:
    src = Path(_REAL_SMC2)
    original = src.read_bytes()
    out = tmp_path / "project_synced.smc2"
    tsv = ROOT_DIR / "sysmac_plc" / "TestLadder_GlobalVariables.tsv"
    assert st.main(["sync", str(src), "--tsv", str(tsv), "-o", str(out)]) == 0
    assert src.read_bytes() == original
    assert st.verify_archive(out) == []
    published = [v for v in st.Project(out).global_table().vars if v.publication != "NoPublication"]
    assert len(published) == len(st.read_tsv(tsv))
    changed = st.diff_archives(st.Project(src), st.Project(out))
    assert len(changed) == 2, changed  # only the globals table and the POU table



def test_gen_multiaxis_tsv_and_sync_into_smc2(project: Path, tmp_path: Path) -> None:
    out_tsv = tmp_path / "multiaxis_3.tsv"
    assert st.main(["gen-multiaxis", "--axes", "3", "-o", str(out_tsv)]) == 0
    rows = st.read_tsv(out_tsv)
    names = [r["Name"] for r in rows]
    assert len(names) == len({n.lower() for n in names})

    for expected in (
        "HMI_Act_Pos",
        "HMI_Ax1_Act_Pos",
        "HMI_Ax2_Act_Pos",
        "HMI_Ax2_Act_FollowErr",
        "HMI_SDO_NodeAdr",
    ):
        assert expected in names

    # Shared station globals appear once
    assert names.count("HMI_Heartbeat") == 1
    assert names.count("HMI_Sts_EStop") == 1

    # Sync generated 3-axis TSV into a synthetic .smc2 archive cleanly
    synced = tmp_path / "synced_3axis.smc2"
    assert st.main(["sync", str(project), "--tsv", str(out_tsv), "-o", str(synced)]) == 0
    assert st.verify_archive(synced) == []
    published = [v for v in st.Project(synced).global_table().vars if v.publication != "NoPublication"]
    assert len(published) >= len(names)


def test_smc2_tool_rejects_oversized_xml_members(tmp_path: Path) -> None:
    """C.5: Project() and verify_archive() reject >25 MB entry and >100 MB cumulative XML."""
    import zipfile

    # 1. Single XML entry > 25 MB
    big_entry = tmp_path / "oversized_entry.smc2"
    with zipfile.ZipFile(big_entry, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.xml", b"<root>" + (b"A" * (26 * 1024 * 1024)) + b"</root>")
    with pytest.raises(st.Smc2Error, match="25 MB"):
        st.Project(big_entry)
    problems = st.verify_archive(big_entry)
    assert len(problems) == 1 and "25 MB" in problems[0]

    # 2. Cumulative XML total > 100 MB
    big_total = tmp_path / "oversized_total.smc2"
    chunk = b"<root>" + (b"B" * (21 * 1024 * 1024)) + b"</root>"
    with zipfile.ZipFile(big_total, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx in range(5):
            zf.writestr(f"part_{idx}.xml", chunk)
    with pytest.raises(st.Smc2Error, match="100 MB"):
        st.Project(big_total)
    problems_total = st.verify_archive(big_total)
    assert len(problems_total) == 1 and "100 MB" in problems_total[0]
