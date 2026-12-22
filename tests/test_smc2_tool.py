"""Tests for tools/smc2_tool.py using a synthetic .smc2 (and the real project if present)."""

from __future__ import annotations

import json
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


def test_catalog_prefers_highest_version_and_edit(tmp_path: Path) -> None:
    for name in (
        "Omron_3Servo_SeqStart_CW_CCW_LD_v4.smc2",
        "Omron_3Servo_SeqStart_CW_CCW_LD_v5.smc2",
        "pruebaplc_synced_1.smc2",
        "pruebaplc_synced_5.smc2",
        "Application Note - Test_V1.1.0.smc2",
        "unversioned sample.smc2",
    ):
        (tmp_path / name).write_bytes(b"catalog fixture")

    catalog = st.catalog_smc2_directory(tmp_path)
    latest = {entry["base"]: entry["path"].name for entry in catalog if entry["latest"]}
    assert latest["Omron_3Servo_SeqStart_CW_CCW_LD"] == "Omron_3Servo_SeqStart_CW_CCW_LD_v5.smc2"
    assert latest["pruebaplc_synced"] == "pruebaplc_synced_5.smc2"
    assert latest["Application Note - Test"] == "Application Note - Test_V1.1.0.smc2"
    assert latest["unversioned sample"] == "unversioned sample.smc2"


@pytest.mark.parametrize(
    ("filename", "base", "version"),
    (
        ("Sample_v2.smc2", "Sample", "v2"),
        ("Sample-V1_00.smc2", "Sample", "v1_00"),
        ("Sample v2.smc2", "Sample", "v2"),
        ("v2.smc2", "", "v2"),
        ("Rev2.smc2", "Rev2", ""),
        ("Dev1.smc2", "Dev1", ""),
        ("SampleV2.smc2", "SampleV2", ""),
    ),
)
def test_parse_smc2_explicit_version_boundaries(filename: str, base: str, version: str) -> None:
    parsed_base, parsed_version, _ = st.parse_smc2_sample_name(Path(filename))
    assert (parsed_base, parsed_version) == (base, version)


def test_catalog_command_latest_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "Sample_v2.smc2").write_bytes(b"x")
    (tmp_path / "Sample_v7.smc2").write_bytes(b"x")
    assert st.main(["catalog", str(tmp_path), "--latest-only"]) == 0
    output = capsys.readouterr().out
    assert "Sample_v7.smc2" in output
    assert "Sample_v2.smc2" not in output
    assert "not proof" in output


def test_catalog_command_latest_only_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "Sample_v2.smc2").write_bytes(b"x")
    (tmp_path / "Sample_v7.smc2").write_bytes(b"x")
    assert st.main(["catalog", str(tmp_path), "--latest-only", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [item["file"] for item in payload] == ["Sample_v7.smc2"]


def test_standard_generator_includes_safety_and_follow_error_extras() -> None:
    rows = st._standard_hmi_global_rows()
    names = {row["Name"] for row in rows}
    assert "HMI_Sts_EStop" in names
    assert "HMI_Act_FollowErr" in names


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


@pytest.fixture()
def ladder_project(tmp_path: Path) -> Path:
    path = tmp_path / "ladder_base.smc2"
    glob = _xml(
        "VAR_GLOBAL",
        [
            _var("MC_Axis000", "_sAXIS_REF", "VAR_GLOBAL", const="true"),
            (
                '    <Variable DataTypeName="BOOL" Name="_EC_PDActive" Address="" Length="" Retained="false" '
                'InitialValue="" Comment="" NetworkPublication="NoPublication" IsReadOnlyNetwork="false" '
                'Edge="NoEdge" Id="00000000-0000-0000-0000-000000000099" Order="" '
                'IsControllerVariable="true" IsReadOnly="true" IsConstant="false" Group="VAR_GLOBAL" '
                'IsAddedInOnlineEdit="false" InitialValueArrayLength="" />'
            ),
        ],
    )
    loc = _xml(
        "VAR",
        [
            _var("pwr1", "MC_Power", "VAR"),
            _var("MC_Axis000", "_sAXIS_REF", "VAR_EXTERNAL", const="true"),
        ],
    )
    section = (
        '\ufeff<?xml version="1.0" encoding="utf-8"?>'
        '<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:z="http://schemas.microsoft.com/2003/10/Serialization/">'
        "<ConsecutiveLastId>4cf346b7-0d54-4783-8f41-8d8300000002</ConsecutiveLastId>"
        '<Elements z:Size="0" /><ReduceSizeFormat /></LadderDiagram>'
    )
    meta = '<?xml version="1.0" encoding="utf-8"?><data><SectionUsingMCOrMcr>true</SectionUsingMCOrMcr></data>'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("sol/globals.xml", glob.encode("utf-8"))
        zf.writestr("sol/prog.xml", loc.encode("utf-8"))
        zf.writestr("sol/section.xml", section.encode("utf-8"))
        zf.writestr("sol/meta.xml", meta.encode("utf-8"))
    return path


@pytest.fixture()
def three_axis_ladder_project(tmp_path: Path) -> Path:
    path = tmp_path / "three_axis_base.smc2"

    def axis_var(name: str, group: str, serial: int) -> str:
        elem = _var(name, "_sAXIS_REF", group, const="true")
        old_id = f'Id="00000000-0000-0000-0000-0000000000{len(name):02d}"'
        return elem.replace(old_id, f'Id="00000000-0000-0000-0000-{serial:012d}"')

    axes = [f"MC_Axis{idx:03d}" for idx in range(3)]
    glob = _xml(
        "VAR_GLOBAL",
        [axis_var(name, "VAR_GLOBAL", 100 + idx) for idx, name in enumerate(axes)],
    )
    loc_vars = [_var("fixture", "BOOL", "VAR", init="FALSE")]
    loc_vars.extend(axis_var(name, "VAR_EXTERNAL", 200 + idx) for idx, name in enumerate(axes))
    loc = _xml("VAR", loc_vars)
    section = (
        '\ufeff<?xml version="1.0" encoding="utf-8"?>'
        '<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance" '
        'xmlns:z="http://schemas.microsoft.com/2003/10/Serialization/">'
        "<ConsecutiveLastId>4cf346b7-0d54-4783-8f41-8d8300000002</ConsecutiveLastId>"
        '<Elements z:Size="0" /><ReduceSizeFormat /></LadderDiagram>'
    )
    meta = '<?xml version="1.0" encoding="utf-8"?><data><SectionUsingMCOrMcr>true</SectionUsingMCOrMcr></data>'
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("sol/globals.xml", glob.encode("utf-8"))
        zf.writestr("sol/prog.xml", loc.encode("utf-8"))
        zf.writestr("sol/section.xml", section.encode("utf-8"))
        zf.writestr("sol/meta.xml", meta.encode("utf-8"))
    return path


def test_sync_var_external_mirrors_globals_and_excludes_ec_system(ladder_project: Path, tmp_path: Path) -> None:
    tsv_path = tmp_path / "ext_vars.tsv"
    tsv_path.write_text(
        "Name\tData Type\tInitial Value\tAT\tRetain\tConstant\tNetwork Publish\tComment\n"
        "HMI_Btn_Start\tBOOL\tFALSE\t\tFALSE\tFALSE\tPublish Only\tstart\n"
        "HMI_Sts_Run\tBOOL\tFALSE\t\tFALSE\tFALSE\tPublish Only\trun\n",
        encoding="utf-8",
    )
    out = tmp_path / "ext_out.smc2"
    assert st.main(["sync", str(ladder_project), "--tsv", str(tsv_path), "--scope", "all", "-o", str(out)]) == 0
    assert st.verify_archive(out) == []

    after = st.Project(out)
    ext_vars = {v.name: v for v in after.local_tables()[0].vars if v.group == "VAR_EXTERNAL"}
    assert "HMI_Btn_Start" in ext_vars
    assert "HMI_Sts_Run" in ext_vars
    assert ext_vars["HMI_Btn_Start"].publication == "NoPublication"
    assert "_EC_PDActive" not in ext_vars


def test_ladder_builder_invariants() -> None:
    import xml.etree.ElementTree as ET

    lb = st.LadderBuilder()
    lb.add_series_rung(
        "Start Latch",
        [("HMI_Btn_Start", False), ("HMI_Btn_Stop", True)],
        "HMI_Sts_Run",
        set_coil=True,
    )
    lb.add_fb_rung(
        "Reset",
        [("HMI_Cmd_Reset", False, True)],
        "MC_Reset",
        "fbReset",
        in_pins=[("Axis", "_sAXIS_REF", "MC_Axis000")],
        out_pins=[
            ("Axis", "_sAXIS_REF", "MC_Axis000"),
            ("Busy", "BOOL", "rst_Busy"),
            ("Error", "BOOL", "rst_Err"),
            ("ErrorID", "WORD", "rst_ErrID"),
        ],
        out_coil_var="rst_Done",
        in_power_pin="Execute",
        out_power_pin="Done",
    )
    lb.add_move_rung("Pos Telemetry", "MC_Axis000.Act.Pos", "HMI_Act_Pos", "LREAL")

    xml_str = lb.to_xml()
    root = ET.fromstring(xml_str)
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    z_ns = "{http://schemas.microsoft.com/2003/10/Serialization/}"

    assert root.find("ReduceSizeFormat") is not None

    # The first empty Comment in serialized document order must define z:Id="3".
    empty_comments = [
        c for c in root.iter("Comment")
        if f"{z_ns}Id" in c.attrib or f"{z_ns}Ref" in c.attrib
    ]
    id3 = [c for c in empty_comments if c.attrib.get(f"{z_ns}Id") == "3"]
    assert len(id3) == 1
    assert empty_comments[0] is id3[0]
    assert (id3[0].text or "") == ""
    assert all(
        c.attrib.get(f"{z_ns}Ref") == "3"
        for c in empty_comments[1:]
    )

    # Check z:Size = N_elements + N_edges and sequential GUIDs < ConsecutiveLastId
    last_id = root.findtext("ConsecutiveLastId") or ""
    rungs = [el for el in root.find("Elements") if el.attrib.get(xsi) == "Rung"]
    assert len(rungs) == 3
    for rung in rungs:
        rung_id = rung.findtext("Id") or ""
        assert rung_id < last_id
        els = rung.find("Elements")
        n_elements = len(list(els))
        n_edges = sum(
            1
            for e in els.iter("ConnectionPointEdge")
            if e.attrib.get("{http://www.w3.org/2001/XMLSchema-instance}nil") != "true"
        )
        assert int(els.attrib[f"{z_ns}Size"]) == n_elements + n_edges


@pytest.mark.parametrize(
    ("template", "expected_rungs", "expected_pub"),
    [
        ("3wire", 4, 5),
        ("servo", 23, 50),
        ("3wire-servo", 28, 55),
    ],
)
def test_build_ladder_templates_and_section_mc_mcr(
    ladder_project: Path,
    tmp_path: Path,
    template: str,
    expected_rungs: int,
    expected_pub: int,
) -> None:
    import xml.etree.ElementTree as ET

    out = tmp_path / f"out_{template}.smc2"
    rc = st.main(["build-ladder", str(ladder_project), "-o", str(out), "--template", template])
    assert rc == 0
    assert st.verify_archive(out) == []

    proj = st.Project(out)
    pub_vars = [v for v in proj.global_table().vars if v.publication != "NoPublication"]
    assert len(pub_vars) == expected_pub

    meta_txt = proj.data["sol/meta.xml"].decode("utf-8-sig")
    assert "<SectionUsingMCOrMcr>false</SectionUsingMCOrMcr>" in meta_txt

    raw_sec = proj.data["sol/section.xml"]
    assert raw_sec.startswith(b"\xef\xbb\xbf")
    root = ET.fromstring(raw_sec.decode("utf-8-sig"))
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    rungs = [el for el in root.find("Elements") if el.attrib.get(xsi) == "Rung"]
    assert len(rungs) == expected_rungs

    ext_names = {v.name for v in proj.local_tables()[0].vars if v.group == "VAR_EXTERNAL"}
    assert "_EC_PDActive" not in ext_names

    if template in ("servo", "3wire-servo"):
        audit_rows = st.audit_project(out, profile="auto")
        pub_row = next(r for r in audit_rows if r["check"].startswith("SoftHMI Published Globals"))
        assert pub_row["status"] == "PASS"
        assert "48/48 tags published" in pub_row["detail"]


def test_build_three_servo_sequence_template(
    three_axis_ladder_project: Path,
    tmp_path: Path,
) -> None:
    import xml.etree.ElementTree as ET

    original = three_axis_ladder_project.read_bytes()
    out = tmp_path / "three_servo_sequence.smc2"
    assert st.main(
        [
            "build-ladder",
            str(three_axis_ladder_project),
            "-o",
            str(out),
            "--template",
            "3servo-sequence",
        ]
    ) == 0
    assert three_axis_ladder_project.read_bytes() == original
    assert st.verify_archive(out) == []

    proj = st.Project(out)
    globals_by_name = {v.name: v for v in proj.global_table().vars}
    published = {
        name for name, var in globals_by_name.items()
        if var.publication == "PublicationOnly"
    }
    assert {row[0] for row in st.THREE_SERVO_SEQUENCE_GLOBALS} <= published
    external = {v.name for v in proj.local_tables()[0].vars if v.group == "VAR_EXTERNAL"}
    assert {"MC_Axis000", "MC_Axis001", "MC_Axis002"} <= external

    root = ET.fromstring(proj.data["sol/section.xml"].decode("utf-8-sig"))
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    rungs = [e for e in root.find("Elements") if e.attrib.get(xsi) == "Rung"]
    assert len(rungs) == 90
    definitions = [
        e.findtext("Definition")
        for rung in rungs
        for e in rung.find("Elements")
        if e.attrib.get(xsi) == "FunctionBlockElement"
    ]
    assert definitions.count("MC_Power") == 3
    assert definitions.count("MC_MoveVelocity") == 6
    assert definitions.count("MC_Stop") == 3
    assert definitions.count("MC_Reset") == 3
    section_text = proj.data["sol/section.xml"].decode("utf-8-sig")
    assert "LREAL#52428800.0" in section_text  # 3000 RPM at 1,048,576 pulses/rev
    assert "LREAL#5242880.0" in section_text  # 10-second acceleration/deceleration
    assert "_mcPositiveDirection" in section_text
    assert "_mcNegativeDirection" in section_text
    assert "Start CW sequence M2" in section_text and "M1_AtMax_CW" in section_text
    assert "Start CW sequence M3" in section_text and "M2_AtMax_CW" in section_text
    assert "Reverse CCW simultaneously M1" in section_text
    audit = {row["check"]: row for row in st.audit_project(out)}
    assert audit["SoftHMI Published Globals (3-Servo Sequence)"]["status"] == "PASS"
    assert audit["Program Tag Wiring Coverage"]["status"] == "PASS"


def test_three_servo_sequence_rejects_bad_axis_baseline_and_motion_values(
    ladder_project: Path,
    three_axis_ladder_project: Path,
    tmp_path: Path,
) -> None:
    missing_axes_out = tmp_path / "missing_axes.smc2"
    assert st.main(
        [
            "build-ladder",
            str(ladder_project),
            "-o",
            str(missing_axes_out),
            "--template",
            "3servo-sequence",
        ]
    ) == 1
    assert not missing_axes_out.exists()

    bad_values_out = tmp_path / "bad_values.smc2"
    assert st.main(
        [
            "build-ladder",
            str(three_axis_ladder_project),
            "-o",
            str(bad_values_out),
            "--template",
            "3servo-sequence",
            "--max-rpm",
            "0",
        ]
    ) == 1
    assert not bad_values_out.exists()


def test_ndjson_ladder_builder_and_parallel_or_vls() -> None:
    nb = st.NdjsonLadderBuilder()
    nb.add_parallel_or_rung(
        "3-Wire Seal-In",
        [[("HMI_Btn_Start", False)], [("HMI_Sts_Run", False)]],
        "HMI_Sts_Run",
        post_contacts=[("HMI_Btn_Stop", True), ("HMI_Sts_Fault", True)],
    )
    nb.add_fb_rung(
        "Power",
        [("HMI_Sts_Lock1", False)],
        "MC_Power",
        "pwr1",
        in_pins=[("Axis", "_sAXIS_REF", "MC_Axis000")],
        out_pins=[("Axis", "_sAXIS_REF", "MC_Axis000")],
        out_coil_var="HMI_Sts_ServoOn",
        in_power_pin="Enable",
        out_power_pin="Status",
    )
    nb.add_move_rung("Pos", "MC_Axis000.Act.Pos", "HMI_Act_Pos", "LREAL")

    rungs = st.NdjsonLadderBuilder.parse_ndjson(nb.to_ndjson())
    assert len(rungs) == 3
    r0 = rungs[0]
    assert r0["VLs"] == [{"X": 0, "Y1": 0, "Y2": 1}, {"X": 1, "Y1": 0, "Y2": 1}]
    assert r0["LRI"]["H"] == 2
    coords = {(c["V"], c["X"], c["Y"]) for c in r0["CLs"]}
    assert ("HMI_Btn_Start", 0, 0) in coords
    assert ("HMI_Sts_Run", 0, 1) in coords
    assert ("HMI_Btn_Stop", 1, 0) in coords
    assert ("HMI_Sts_Fault", 2, 0) in coords
    assert ("HMI_Sts_Run", 3, 0) in coords


def test_v130_xml_parallel_or_connection_invariants() -> None:
    import xml.etree.ElementTree as ET

    lb = st.LadderBuilder()
    lb.add_parallel_or_rung(
        "Parallel OR Test",
        [[("HMI_Btn_Start", False)], [("HMI_Sts_Run", False)]],
        "HMI_Sts_Run",
        post_contacts=[("HMI_Btn_Stop", True)],
    )
    root = ET.fromstring(lb.to_xml())
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    z_ns = "{http://schemas.microsoft.com/2003/10/Serialization/}"
    rungs = [el for el in root.find("Elements") if el.attrib.get(xsi) == "Rung"]
    assert len(rungs) == 1
    els = rungs[0].find("Elements")
    assert any(c.attrib.get(xsi) == "Connection" for c in els)
    n_elements = len(list(els))
    n_edges = sum(
        1
        for e in els.iter("ConnectionPointEdge")
        if e.attrib.get("{http://www.w3.org/2001/XMLSchema-instance}nil") != "true"
    )
    assert int(els.attrib[f"{z_ns}Size"]) == n_elements + n_edges


def test_slwd_patching_and_ndjson_build_ladder(tmp_path: Path) -> None:
    slwd_path = tmp_path / "v150_slwd.smc2"
    slwd_globals = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "+GN=VAR_GLOBAL\n"
        "MC_Axis000\t_sAXIS_REF\t\t\tFALSE\tTRUE\tNoPublication\t\n"
    )
    slwd_locals = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "+GN=VAR\n"
        "pwr1\tMC_Power\t\t\tFALSE\tFALSE\tNoPublication\t\n"
        "+GN=VAR_EXTERNAL\n"
        "MC_Axis000\t_sAXIS_REF\t\t\tFALSE\tTRUE\tNoPublication\t\n"
    )
    init_ndjson = '{"CMT":"","LRI":{"X":0,"Y":0,"H":1},"RRI":{"X":1,"Y":0,"H":1},"CLs":[],"VLs":[]}\n'
    with zipfile.ZipFile(slwd_path, "w") as zf:
        zf.writestr("sol/globals.slwd", slwd_globals.encode("utf-8"))
        zf.writestr("sol/prog.slwd", slwd_locals.encode("utf-8"))
        zf.writestr("sol/section.xml", init_ndjson.encode("utf-8"))

    out = tmp_path / "v150_out.smc2"
    rc = st.main(
        [
            "build-ladder",
            str(slwd_path),
            "-o",
            str(out),
            "--template",
            "3wire-servo",
            "--parallel-latch",
        ]
    )
    assert rc == 0
    assert st.verify_archive(out) == []

    after = st.Project(out)
    rungs = st.NdjsonLadderBuilder.parse_ndjson(after.data["sol/section.xml"].decode("utf-8"))
    assert len(rungs) == 26  # 2 parallel-latch 3-wire rungs + 24 servo rungs (incl. E-Stop unlatch)
    assert rungs[0]["VLs"] == [{"X": 0, "Y1": 0, "Y2": 1}, {"X": 1, "Y1": 0, "Y2": 1}]

    gvars = st.parse_slwd_variables(after.data["sol/globals.slwd"].decode("utf-8"))
    gnames = {v["Name"] for v in gvars}
    assert {"HMI_Btn_Start", "HMI_Cmd_ServoOn", "HMI_Act_Pos"} <= gnames

    lvars = st.parse_slwd_variables(after.data["sol/prog.slwd"].decode("utf-8"))
    ext_names = {v["Name"] for v in lvars if v["Group"] == "VAR_EXTERNAL"}
    assert {"HMI_Btn_Start", "HMI_Cmd_ServoOn", "MC_Axis000"} <= ext_names


def test_t2b_3servo_sequence_start_pulse_and_fault_stop_completion() -> None:
    lb = st.LadderBuilder()
    st._add_three_servo_sequence_rungs(lb, max_rpm=60.0, pulses_per_rev=10_000.0, ramp_seconds=0.5)
    local_names = {n for n, _ in st._three_servo_sequence_local_vars()}
    assert {"StartPulse", "M1_StoppedOk", "M2_StoppedOk", "M3_StoppedOk"} <= local_names

    xml_str = lb.to_xml()
    root = st._safe_xml_fromstring(xml_str.encode("utf-8"))
    xsi_type = "{http://www.w3.org/2001/XMLSchema-instance}type"
    rungs = [el for el in root.find("Elements") if el.attrib.get(xsi_type) == "Rung"]

    # Rung 0 drives StartPulse coil; Rungs 1-4 are driven by StartPulse (no self-blocking)
    r0_coils = [
        (el.findtext("Variable") or "").strip()
        for el in rungs[0].find("Elements")
        if el.attrib.get(xsi_type) == "Coil"
    ]
    assert r0_coils == ["StartPulse"]
    for idx in (1, 2, 3, 4):
        contacts = [
            (el.findtext("Variable") or "").strip()
            for el in rungs[idx].find("Elements")
            if el.attrib.get(xsi_type) == "Contact"
        ]
        assert contacts == ["StartPulse"]

    # MC_Stop rungs gate out ErrorStop and Disabled; M1..3_StoppedOk complete stop without deadlock
    assert "MC_Axis000.Status.ErrorStop" in xml_str
    assert "MC_Axis000.Status.Disabled" in xml_str
    assert "M1_StoppedOk" in xml_str and "M2_StoppedOk" in xml_str and "M3_StoppedOk" in xml_str


def test_t2b_servo_rungs_single_busy_coil_jog_mutex_and_estop() -> None:
    assert ("jog_Busy", "BOOL") in st.SERVO_LOCAL_VARS
    lb = st.LadderBuilder()
    st._add_servo_rungs(lb, "MC_Axis000", include_3wire=True)
    xml_str = lb.to_xml()
    root = st._safe_xml_fromstring(xml_str.encode("utf-8"))
    xsi_type = "{http://www.w3.org/2001/XMLSchema-instance}type"
    rungs = [el for el in root.find("Elements") if el.attrib.get(xsi_type) == "Rung"]

    # HMI_Sts_Busy must have exactly one Coil owner
    busy_coils = 0
    lock1_contacts: list[tuple[str, bool]] = []
    jog_fwd_contacts: list[tuple[str, bool]] = []
    jog_rev_contacts: list[tuple[str, bool]] = []
    estop_unlatch_seen = False
    for r in rungs:
        els = list(r.find("Elements"))
        coils = [e for e in els if e.attrib.get(xsi_type) == "Coil"]
        contacts = [
            ((e.findtext("Variable") or "").strip(), (e.findtext("NormallyClosed") or "").lower() == "true")
            for e in els
            if e.attrib.get(xsi_type) == "Contact"
        ]
        for c in coils:
            v = (c.findtext("Variable") or "").strip()
            if v == "HMI_Sts_Busy":
                busy_coils += 1
            elif v == "HMI_Sts_Lock1":
                lock1_contacts = contacts
            elif v == "jog_Busy":
                jog_fwd_contacts = contacts
            elif v == "jog_RevPerm":
                jog_rev_contacts = contacts
            elif v == "HMI_Sts_Run" and (c.findtext("Reset") or "").lower() == "true":
                if ("HMI_Sts_EStop", False) in contacts:
                    estop_unlatch_seen = True

    assert busy_coils == 1
    assert ("HMI_Sts_EStop", True) in lock1_contacts
    assert estop_unlatch_seen is True
    assert ("HMI_Cmd_JogRev", True) in jog_fwd_contacts
    assert ("HMI_Cmd_Stop", True) in jog_fwd_contacts
    assert ("HMI_Sts_EStop", True) in jog_fwd_contacts
    assert ("HMI_Cmd_JogFwd", True) in jog_rev_contacts
    assert ("HMI_Cmd_Stop", True) in jog_rev_contacts
    assert ("HMI_Sts_EStop", True) in jog_rev_contacts


def test_t2b_verify_archive_bom_ndjson_and_backend_discovery(tmp_path: Path) -> None:
    ndjson = st.NdjsonLadderBuilder()
    ndjson.add_series_rung("Test", [("P_On", False)], "OutBit")
    ndjson_bom = ("\ufeff" + ndjson.to_ndjson()).encode("utf-8")

    # Archive containing BOM-prefixed NDJSON ladder
    arc = tmp_path / "bom_ndjson.smc2"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("sol/ladder.xml", ndjson_bom)
    assert st.verify_archive(arc) == []

    # Archive with XML ladder FIRST and NDJSON ladder SECOND: --backend ndjson must still find NDJSON
    xml_lb = st.LadderBuilder()
    xml_lb.add_series_rung("Test", [("P_On", False)], "OutBit")
    dual_arc = tmp_path / "dual_backend.smc2"
    with zipfile.ZipFile(dual_arc, "w") as zf:
        zf.writestr("sol/a_xml.xml", xml_lb.to_xml().encode("utf-8-sig"))
        zf.writestr("sol/b_ndjson.xml", ndjson_bom)

    out_ndjson = tmp_path / "out_ndjson.smc2"
    proj = st.Project(dual_arc)
    log = st.op_build_ladder(proj, template="3wire", backend="ndjson")
    proj.save(out_ndjson)
    assert any("NDJSON rungs" in line for line in log)
    assert st.verify_archive(out_ndjson) == []


def test_t2b_audit_project_multi_drive_pairing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arc = tmp_path / "multi_drv.smc2"
    g_xml = (
        '<Root><VariableGroup Name="VAR_GLOBAL">'
        '<Variable DataTypeName="BOOL" Name="mc_en" NetworkPublication="PublicationOnly" Group="VAR_GLOBAL" />'
        "</VariableGroup></Root>"
    )
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("globals.xml", g_xml)

    from types import SimpleNamespace

    import smc2_reader

    fake_summary = SimpleNamespace(
        drives=[
            SimpleNamespace(model="R88D-KN02H-ECT"),
            SimpleNamespace(model="R88D-KN99H-UNKNOWN"),
        ]
    )
    monkeypatch.setattr(smc2_reader, "read_smc2", lambda p: fake_summary)
    rows = {r["check"]: r for r in st.audit_project(arc, motor_model="R88M-K20030H-BS2")}
    assert rows["Motor-Drive Pairing"]["status"] == "WARN"
    assert "R88D-KN02H-ECT" in rows["Motor-Drive Pairing"]["detail"]
    assert "R88D-KN99H-UNKNOWN" in rows["Motor-Drive Pairing"]["detail"]


def test_s1_oem_pou_resolution_and_scoping(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2 not present")

    proj = st.Project(sample)
    ltables = proj.local_tables()
    pou_names = {t.pou_name for t in ltables}
    assert {"Program0", "Program1"} <= pou_names

    t_p0 = proj.pou_var_table("Program0")
    t_p1 = proj.pou_var_table("program1")
    assert t_p0.pou_name == "Program0"
    assert t_p1.pou_name == "Program1"
    assert t_p0.entry != t_p1.entry

    # Missing --pou raises when >1 POU table exists
    with pytest.raises(st.Smc2Error, match="--pou is required"):
        st.op_add_var(proj, "S1_TestVar", "BOOL", scope="local")

    # list --scope local --pou filters to the requested Program only
    rc = st.main(["list", str(sample), "--scope", "local", "--pou", "Program1"])
    assert rc == 0
    out_p1 = capsys.readouterr().out
    assert "fbImmStop" in out_p1
    assert "sdoWrArmed" in out_p1

    rc0 = st.main(["list", str(sample), "--scope", "local", "--pou", "Program0"])
    assert rc0 == 0
    out_p0 = capsys.readouterr().out
    assert "fbImmStop" not in out_p0
    assert "sdoWrArmed" not in out_p0

    # sync --scope external --pou Program1 targets Program1
    tsv = tmp_path / "sync_ext.tsv"
    tsv.write_text(
        "Name\tData Type\tInitial Value\tNetwork Publish\tComment\n"
        "S1_SyncGlobal\tBOOL\tFALSE\tPublish Only\tsync test\n",
        encoding="utf-8",
    )
    out_add = tmp_path / "with_global.smc2"
    assert st.main(["add-var", str(sample), "S1_SyncGlobal", "BOOL", "--publish", "-o", str(out_add)]) == 0
    out_sync = tmp_path / "synced_p1.smc2"
    assert (
        st.main(["sync", str(out_add), "--tsv", str(tsv), "--scope", "external", "--pou", "Program1", "-o", str(out_sync)])
        == 0
    )
    p_synced = st.Project(out_sync)
    p1_ext = {v.name for v in p_synced.pou_var_table("Program1").vars if v.group == "VAR_EXTERNAL"}
    assert "S1_SyncGlobal" in p1_ext


def test_s1_add_remove_unpublish_xml_round_trip(tmp_path: Path) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2 not present")

    # 1. add-var global (+ --publish), local (FB type), external
    out1 = tmp_path / "step1.smc2"
    assert (
        st.main(
            [
                "add-var",
                str(sample),
                "S1_NewGlob",
                "DINT",
                "--initial",
                "42",
                "--comment",
                "added global",
                "--publish",
                "-o",
                str(out1),
            ]
        )
        == 0
    )
    # Duplicate without --update fails
    with pytest.raises(st.Smc2Error, match="already exists"):
        st.op_add_var(st.Project(out1), "S1_NewGlob", "DINT", scope="global")

    # --update modifies existing global
    out2 = tmp_path / "step2.smc2"
    assert (
        st.main(
            [
                "add-var",
                str(out1),
                "S1_NewGlob",
                "DINT",
                "--initial",
                "99",
                "--comment",
                "updated global",
                "--publish",
                "--update",
                "-o",
                str(out2),
            ]
        )
        == 0
    )
    gvar = next(v for v in st.Project(out2).global_table().vars if v.name == "S1_NewGlob")
    assert gvar.initial == "99"
    assert gvar.comment == "updated global"
    assert gvar.publication == st.DEFAULT_PUBLISH_VALUE

    # unpublish sets NoPublication and refuses system vars
    out3 = tmp_path / "step3.smc2"
    assert st.main(["unpublish", str(out2), "S1_NewGlob", "-o", str(out3)]) == 0
    gvar3 = next(v for v in st.Project(out3).global_table().vars if v.name == "S1_NewGlob")
    assert gvar3.publication == "NoPublication"
    with pytest.raises(st.Smc2Error, match="system variable"):
        st.op_unpublish(st.Project(out3), ["_EC_ErrSta"])

    # add-var local (FB type) & external in Program1
    out4 = tmp_path / "step4.smc2"
    assert (
        st.main(
            [
                "add-var",
                str(out3),
                "S1_LocalTon",
                "TON",
                "--scope",
                "local",
                "--pou",
                "Program1",
                "-o",
                str(out4),
            ]
        )
        == 0
    )
    out5 = tmp_path / "step5.smc2"
    assert (
        st.main(
            [
                "add-var",
                str(out4),
                "S1_NewGlob",
                "DINT",
                "--scope",
                "external",
                "--pou",
                "Program1",
                "-o",
                str(out5),
            ]
        )
        == 0
    )
    p5 = st.Project(out5)
    p1_vars = {(v.name, v.group, v.data_type) for v in p5.pou_var_table("Program1").vars}
    assert ("S1_LocalTon", "VAR", "TON") in p1_vars
    assert ("S1_NewGlob", "VAR_EXTERNAL", "DINT") in p1_vars

    # remove-var refuses system vars and referenced LD/ST vars unless --allow-referenced
    with pytest.raises(st.Smc2Error, match="system variable"):
        st.op_remove_var(p5, ["_EC_ErrSta"], scope="global")
    with pytest.raises(st.Smc2Error, match="referenced"):
        st.op_remove_var(p5, ["HMI_Cmd_ServoOn"], scope="global")
    with pytest.raises(st.Smc2Error, match="referenced"):
        st.op_remove_var(p5, ["HMI_Act_Pos"], scope="global")

    out_forced = tmp_path / "forced_remove.smc2"
    assert (
        st.main(
            ["remove-var", str(out5), "HMI_Cmd_ServoOn", "--allow-referenced", "-o", str(out_forced)]
        )
        == 0
    )
    assert all(v.name != "HMI_Cmd_ServoOn" for v in st.Project(out_forced).global_table().vars)

    # remove-var across external, local, global on unreferenced variables
    out6 = tmp_path / "step6.smc2"
    assert (
        st.main(["remove-var", str(out5), "S1_NewGlob", "--scope", "external", "--pou", "Program1", "-o", str(out6)])
        == 0
    )
    out7 = tmp_path / "step7.smc2"
    assert (
        st.main(["remove-var", str(out6), "S1_LocalTon", "--scope", "local", "--pou", "Program1", "-o", str(out7)])
        == 0
    )
    out8 = tmp_path / "step8.smc2"
    assert st.main(["remove-var", str(out7), "S1_NewGlob", "-o", str(out8)]) == 0
    assert st.verify_archive(out8) == []


def test_s1_slwd_add_remove_and_unpublish_round_trip(tmp_path: Path) -> None:
    arc = tmp_path / "slwd_s1.smc2"
    g_slwd = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "+GN=VAR_GLOBAL\n"
        "G_Exist\tBOOL\tFALSE\t\tFALSE\tFALSE\tPublicationOnly\texisting\n"
    )
    p_slwd = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "+GN=VAR\n"
        "L_Exist\tBOOL\tFALSE\t\tFALSE\tFALSE\tNoPublication\tloc\n"
        "+GN=VAR_EXTERNAL\n"
    )
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("sol/globals.slwd", g_slwd.encode("utf-8"))
        zf.writestr("sol/prog.slwd", p_slwd.encode("utf-8"))

    out1 = tmp_path / "slwd_out1.smc2"
    assert (
        st.main(
            [
                "add-var",
                str(arc),
                "G_Added",
                "DINT",
                "--initial",
                "7",
                "--publish",
                "-o",
                str(out1),
            ]
        )
        == 0
    )
    out2 = tmp_path / "slwd_out2.smc2"
    assert st.main(["add-var", str(out1), "L_Ton", "TON", "--scope", "local", "-o", str(out2)]) == 0
    out3 = tmp_path / "slwd_out3.smc2"
    assert st.main(["unpublish", str(out2), "G_Added", "-o", str(out3)]) == 0
    g_rows = st.parse_slwd_variables(st.Project(out3).data["sol/globals.slwd"].decode("utf-8"))
    added_row = next(r for r in g_rows if r["Name"] == "G_Added")
    assert added_row["Network Publish"] == "NoPublication"

    out4 = tmp_path / "slwd_out4.smc2"
    assert st.main(["remove-var", str(out3), "G_Added", "-o", str(out4)]) == 0
    out5 = tmp_path / "slwd_out5.smc2"
    assert st.main(["remove-var", str(out4), "L_Ton", "--scope", "local", "-o", str(out5)]) == 0
    g_names = {r["Name"] for r in st.parse_slwd_variables(st.Project(out5).data["sol/globals.slwd"].decode("utf-8"))}
    l_names = {r["Name"] for r in st.parse_slwd_variables(st.Project(out5).data["sol/prog.slwd"].decode("utf-8"))}
    assert "G_Added" not in g_names and "G_Exist" in g_names
    assert "L_Ton" not in l_names and "L_Exist" in l_names


def test_s2_list_pous_and_export_sync_st_round_trip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2 not present")

    # list-pous text
    assert st.main(["list-pous", str(sample)]) == 0
    txt_out = capsys.readouterr().out
    assert "Program0" in txt_out and "PrimaryTask" in txt_out
    assert "Program1" in txt_out and "unassigned" in txt_out

    # list-pous --json
    assert st.main(["list-pous", str(sample), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    by_name = {item["name"]: item for item in payload}
    assert by_name["Program0"]["type"] == "LD"
    assert by_name["Program0"]["tasks"] == ["PrimaryTask"]
    assert by_name["Program1"]["type"] == "ST"
    assert by_name["Program1"]["tasks"] == []

    # export-st on LD-only POU fails cleanly
    with pytest.raises(st.Smc2Error, match="no StructuredText body"):
        st.op_export_st(st.Project(sample), "Program0")

    # export-st -> modify slightly -> sync-st -> export-st round-trip
    st_file = tmp_path / "Program1.st"
    assert st.main(["export-st", str(sample), "--pou", "Program1", "-o", str(st_file)]) == 0
    orig_st = st_file.read_text(encoding="utf-8")
    assert "\r" not in orig_st
    assert "CheckReal(" in orig_st

    updated_st = orig_st.rstrip("\n") + "\n(* S2 round-trip marker <ok> & verified *)\n"
    st_file.write_text(updated_st, encoding="utf-8", newline="\n")

    out_smc2 = tmp_path / "s2_roundtrip.smc2"
    assert (
        st.main(["sync-st", str(sample), "--pou", "Program1", "--st", str(st_file), "-o", str(out_smc2)])
        == 0
    )
    assert st.verify_archive(out_smc2) == []

    p_out = st.Project(out_smc2)
    _pou, round_st = st.op_export_st(p_out, "Program1")
    assert round_st == updated_st
    # Program0 LD body preserved byte-for-byte
    p_orig = st.Project(sample)
    p0_body = next(p for p in p_orig.pous() if p.name == "Program0").body_entries[0][0]
    assert p_out.data[p0_body] == p_orig.data[p0_body]


def test_s2_audit_pou_task_and_checkreal_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2"
    if sample.is_file():
        rows = {r["check"]: r for r in st.audit_project(sample)}
        assert rows["POU Task Assignment"]["status"] == "WARN"
        assert "Program1" in rows["POU Task Assignment"]["detail"]
        assert rows["ST W502 CheckReal Syntax"]["status"] == "PASS"

    # Synthetic dual-POU same-task MC_Axis000 overlap + legacy 1-arg CheckReal vs 4-arg CheckReal
    from types import SimpleNamespace

    import smc2_reader

    monkeypatch.setattr(smc2_reader, "read_smc2", lambda _p: SimpleNamespace(drives=[]))

    def _make_archive(arc_path: Path, st_body: str, *, same_task_overlap: bool) -> None:
        oem = (
            '<Oem>'
            '<Entity type="Program" subtype="MultipartLadder" id="p0" name="ProgA">'
            '<Entity type="Variables" subtype="Ladder" id="v0" name="Variables" />'
            '<Entity type="PouBody" subtype="Ladder" id="b0" name="Section0" />'
            '</Entity>'
            '<Entity type="Program" subtype="StructuredText" id="p1" name="ProgB">'
            '<Entity type="Variables" subtype="StructuredText" id="v1" name="Variables" />'
            '<Entity type="PouBody" subtype="StructuredText" id="b1" name="Body" />'
            '</Entity>'
            '<Entity type="NexTask" subtype="Base" id="t0" name="PrimaryTask">'
            '<Entity type="NexAssociatedProgram" id="a0" name="ProgA" />'
            '<Entity type="NexAssociatedProgram" id="a1" name="ProgB" />'
            '</Entity>'
            '</Oem>'
        )
        g_xml = (
            '<Root><VariableGroup Name="VAR_GLOBAL">'
            '<Variable DataTypeName="BOOL" Name="mc_en" NetworkPublication="PublicationOnly" Group="VAR_GLOBAL" />'
            '</VariableGroup></Root>'
        )
        v0_xml = '<Root><VariableGroup Name="VAR" /></Root>'
        v1_xml = '<Root><VariableGroup Name="VAR" /></Root>'
        ld_axis = "MC_Axis000.Act.Pos" if same_task_overlap else "MC_Axis001.Act.Pos"
        b0_xml = f'<LadderDiagram><Variable>{ld_axis}</Variable></LadderDiagram>'
        b1_xml = (
            '<StructuredTextModel xmlns="http://schemas.datacontract.org/2004/07/Omron.Cxap.Modules.StructuredText.Core">'
            f'<Text>{st._xml_text(st_body)}</Text></StructuredTextModel>'
        )
        with zipfile.ZipFile(arc_path, "w") as zf:
            zf.writestr("proj/proj.oem", oem)
            zf.writestr("proj/globals.xml", g_xml)
            zf.writestr("proj/v0.xml", v0_xml)
            zf.writestr("proj/v1.xml", v1_xml)
            zf.writestr("proj/b0.xml", b0_xml)
            zf.writestr("proj/b1.xml", b1_xml)

    bad_arc = tmp_path / "bad_s2_audit.smc2"
    _make_archive(
        bad_arc,
        "MC_Axis000.Status.Ready;\nIF CheckReal(HMI_Param_TargetVel) THEN\n  x := 1;\nEND_IF;\n",
        same_task_overlap=True,
    )
    bad_rows = {r["check"]: r for r in st.audit_project(bad_arc)}
    assert bad_rows["POU Task Assignment"]["status"] == "WARN"
    assert "MC_Axis000" in bad_rows["POU Task Assignment"]["detail"]
    assert "ProgA" in bad_rows["POU Task Assignment"]["detail"]
    assert "ProgB" in bad_rows["POU Task Assignment"]["detail"]
    assert bad_rows["ST W502 CheckReal Syntax"]["status"] == "WARN"
    assert "Nan" in bad_rows["ST W502 CheckReal Syntax"]["detail"]

    good_arc = tmp_path / "good_s2_audit.smc2"
    _make_archive(
        good_arc,
        "MC_Axis000.Status.Ready;\nCheckReal(In := x, Nan => a, PosInfinite => b, NegInfinite => c);\n",
        same_task_overlap=False,
    )
    good_rows = {r["check"]: r for r in st.audit_project(good_arc)}
    assert good_rows["POU Task Assignment"]["status"] == "PASS"
    assert good_rows["ST W502 CheckReal Syntax"]["status"] == "PASS"


def test_s3_add_st_pou_mixed_project_and_externals(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = Path(__file__).resolve().parent.parent
    sample = repo / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    st_src = repo / "sysmac_plc" / "HMI_Interface.st"
    g_tsv = repo / "sysmac_plc" / "TestLadder_GlobalVariables.tsv"
    ext_tsv = repo / "sysmac_plc" / "HMI_Interface_Externals.tsv"
    int_tsv = repo / "sysmac_plc" / "HMI_Interface_Internals.tsv"
    if not sample.is_file():
        pytest.skip("SoftHMI_3Wire_Servo_F7_Test.smc2 not present")

    out = tmp_path / "mixed_s3.smc2"
    rc = st.main(
        [
            "add-st-pou",
            str(sample),
            "--pou",
            "HMI_Interface",
            "--st",
            str(st_src),
            "--globals-tsv",
            str(g_tsv),
            "--externals-tsv",
            str(ext_tsv),
            "--internals-tsv",
            str(int_tsv),
            "--task",
            "PrimaryTask",
            "--unassign-pou",
            "Program0",
            "-o",
            str(out),
        ]
    )
    assert rc == 0
    assert st.verify_archive(out) == []

    # list-pous shows HMI_Interface assigned to PrimaryTask and Program0 unassigned
    capsys.readouterr()
    assert st.main(["list-pous", str(out), "--json"]) == 0
    pous = {p["name"]: p for p in json.loads(capsys.readouterr().out)}
    assert pous["HMI_Interface"]["type"] == "ST"
    assert pous["HMI_Interface"]["tasks"] == ["PrimaryTask"]
    assert pous["Program0"]["tasks"] == []

    # MC_Axis000 : _sAXIS_REF present in HMI_Interface VAR_EXTERNAL
    p_out = st.Project(out)
    ext_vars = {
        v.name: v.data_type
        for v in p_out.pou_var_table("HMI_Interface").vars
        if v.group == "VAR_EXTERNAL"
    }
    assert ext_vars.get("MC_Axis000") == "_sAXIS_REF"

    # export-st round-trips cleanly
    _pou, exported = st.op_export_st(p_out, "HMI_Interface")
    assert exported == st_src.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")

    # audit reports 0 dual-owner axis conflicts and 0 CheckReal warnings
    audit_rows = {r["check"]: r for r in st.audit_project(out)}
    assert audit_rows["ST W502 CheckReal Syntax"]["status"] == "PASS"
    assert "MC_Axis000" not in audit_rows["POU Task Assignment"]["detail"]

    # Duplicate POU name is refused
    with pytest.raises(st.Smc2Error, match="already exists"):
        st.op_add_st_pou(p_out, "HMI_Interface", "x := 1;\n")


def test_s3_set_task_swap_and_error_guards(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2 not present")

    out = tmp_path / "task_swapped.smc2"
    rc = st.main(
        [
            "set-task",
            str(sample),
            "--task",
            "PrimaryTask",
            "--assign",
            "Program1",
            "--unassign",
            "Program0",
            "-o",
            str(out),
        ]
    )
    assert rc == 0
    assert st.verify_archive(out) == []

    capsys.readouterr()
    assert st.main(["list-pous", str(out), "--json"]) == 0
    pous = {p["name"]: p for p in json.loads(capsys.readouterr().out)}
    assert pous["Program1"]["tasks"] == ["PrimaryTask"]
    assert pous["Program0"]["tasks"] == []

    # Missing task and missing POU are refused cleanly
    p_out = st.Project(out)
    with pytest.raises(st.Smc2Error, match="Task 'NoSuchTask' not found"):
        st.op_set_task(p_out, "NoSuchTask", assign=["Program1"])
    with pytest.raises(st.Smc2Error, match="POU 'NoSuchPou' not found"):
        st.op_set_task(p_out, "PrimaryTask", assign=["NoSuchPou"])


def test_s4_list_and_set_axis(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_3Wire_Servo_F7_Test.smc2 not present")

    # list-axes text + --json
    assert st.main(["list-axes", str(sample)]) == 0
    txt_out = capsys.readouterr().out
    assert "MC_Axis000" in txt_out

    assert st.main(["list-axes", str(sample), "--json"]) == 0
    axes_json = json.loads(capsys.readouterr().out)
    assert len(axes_json) == 1
    ax0 = axes_json[0]
    assert ax0["name"] == "MC_Axis000"
    assert ax0["axis_number"] == 2
    assert ax0["unit"] == "mm"
    assert ax0["axis_type"] == "servo"

    # set-axis with unit=deg, scaling, soft limits, homing, and rotary count mode
    out = tmp_path / "axis_deg.smc2"
    rc = st.main(
        [
            "set-axis",
            str(sample),
            "MC_Axis000",
            "--unit",
            "deg",
            "--pulses-per-rev",
            "1048576",
            "--travel-per-rev",
            "360",
            "--max-vel",
            "720",
            "--max-jog-vel",
            "90",
            "--soft-limit-mode",
            "cmd-decel",
            "--soft-limit-pos",
            "180",
            "--soft-limit-neg",
            "-180",
            "--homing-mode",
            "OriginPreset",
            "--count-mode",
            "rotary",
            "-o",
            str(out),
        ]
    )
    assert rc == 0
    assert st.verify_archive(out) == []

    capsys.readouterr()
    assert st.main(["list-axes", str(out), "--json"]) == 0
    updated = json.loads(capsys.readouterr().out)[0]
    assert updated["unit"] == "deg"
    assert updated["pulses_per_rev"] == "1048576"
    assert updated["travel_per_rev"] == "360"
    assert updated["max_velocity"] == "720"
    assert updated["max_jog_velocity"] == "90"
    assert updated["soft_limit_mode"] == "cmd-decel"
    assert updated["soft_limit_pos"] == "180"
    assert updated["soft_limit_neg"] == "-180"
    assert updated["homing_mode"] == "OriginPreset"
    assert updated["count_mode"] == "rotary"

    # Verify *Value2 unit labels and NexAxisPositiveSoftwareLimit/IsEnabled == "true"
    p_out = st.Project(out)
    ax_xml = p_out.data[updated["xml_entry"]].decode("utf-8-sig")
    ax_root = st._safe_xml_fromstring(ax_xml.encode("utf-8"))
    by_tag = {el.tag.rsplit("}", 1)[-1]: el for el in ax_root.iter()}
    assert by_tag["NexAxisUnitsDenominatorValue2"].findtext("CurrentValue") == "deg/rev"
    assert by_tag["NexAxisMaxVelocityValue2"].findtext("CurrentValue") == "deg/s"
    assert by_tag["NexAxisMaxAccelerationValue2"].findtext("CurrentValue") == "deg/s^2"
    assert by_tag["NexAxisPositiveSoftwareLimitValue2"].findtext("CurrentValue") == "deg"
    assert by_tag["NexAxisPositiveSoftwareLimit"].findtext("IsEnabled") == "true"
    assert by_tag["NexAxisNegativeSoftwareLimit"].findtext("IsEnabled") == "true"

    # Invalid inputs raise Smc2Error / non-zero CLI exit
    with pytest.raises(st.Smc2Error, match="not found"):
        st.op_set_axis(p_out, "MC_Axis999", max_vel=100)
    with pytest.raises(st.Smc2Error, match="> 0"):
        st.op_set_axis(p_out, "MC_Axis000", max_vel=0)
    with pytest.raises(st.Smc2Error, match="at least one"):
        st.op_set_axis(p_out, "MC_Axis000")
    assert st.main(["set-axis", str(sample), "MC_Axis000", "--max-vel", "0", "-o", str(tmp_path / "bad.smc2")]) == 1


def test_s4_add_axis_virtual_and_guards(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_3Wire_Servo_F7_Test.smc2 not present")

    out = tmp_path / "with_axis1.smc2"
    rc = st.main(
        [
            "add-axis",
            str(sample),
            "MC_Axis001",
            "--unit",
            "mm",
            "--pulses-per-rev",
            "1048576",
            "--travel-per-rev",
            "5",
            "-o",
            str(out),
        ]
    )
    assert rc == 0
    assert st.verify_archive(out) == []

    capsys.readouterr()
    assert st.main(["list-axes", str(out), "--json"]) == 0
    axes = {a["name"]: a for a in json.loads(capsys.readouterr().out)}
    assert {"MC_Axis000", "MC_Axis001"} <= set(axes)
    ax1 = axes["MC_Axis001"]
    assert ax1["axis_type"] == "virtual-servo"
    assert ax1["output_device"] == ""
    assert ax1["axis_number"] == 0
    assert ax1["unit"] == "mm"
    assert ax1["pulses_per_rev"] == "1048576"
    assert ax1["travel_per_rev"] == "5"

    p_out = st.Project(out)
    # Appears in AxesRootEntity VariablesData XML
    oem_name = next(n for n in p_out.data if n.lower().endswith(".oem"))
    oem_dir = oem_name.rsplit("/", 1)[0]
    oem_root = st._safe_xml_fromstring(p_out.data[oem_name])
    axes_root_id = next(
        e.attrib["id"] for e in oem_root.iter("Entity") if e.attrib.get("type") == "AxesRootEntity"
    )
    vdata_txt = p_out.data[f"{oem_dir}/{axes_root_id}.xml"].decode("utf-8-sig")
    assert 'EntityName="MC_Axis001"' in vdata_txt

    # Appears in VAR_GLOBAL with _sAXIS_REF and Address="MC://_MC_AX[0]"
    g_ax1 = next(v for v in p_out.global_table().vars if v.name == "MC_Axis001")
    assert g_ax1.data_type == "_sAXIS_REF"
    assert g_ax1.attrs.get("Address") == "MC://_MC_AX[0]"

    # Guards: duplicate name, duplicate axis number, physical servo without --output-device
    with pytest.raises(st.Smc2Error, match="already exists"):
        st.op_add_axis(p_out, "MC_Axis001")
    with pytest.raises(st.Smc2Error, match="already in use"):
        st.op_add_axis(p_out, "MC_Axis002", axis_number=2)
    with pytest.raises(st.Smc2Error, match="EtherCAT slave binding"):
        st.op_add_axis(p_out, "MC_Axis002", axis_type="servo")


def test_s5_export_ld_xml_and_guards(capsys: pytest.CaptureFixture[str]) -> None:
    repo = Path(__file__).resolve().parent.parent
    ld_sample = repo / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    st_sample = repo / "SMC2 samples" / "SoftHMI_NJ301_G5_ST_SDO_F7_Test_v2.smc2"
    if not ld_sample.is_file() or not st_sample.is_file():
        pytest.skip("F7 test samples not present")

    assert st.main(["export-ld", str(ld_sample), "Program0", "--format", "text"]) == 0
    txt = capsys.readouterr().out
    assert "POU: Program0" in txt and "Section0" in txt

    assert st.main(["export-ld", str(ld_sample), "Program0", "--format", "json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pou"] == "Program0"
    assert data["format"] == "xml"
    assert data["rung_count"] > 0
    assert any(r["contacts"] and r["coils"] for r in data["rungs"])
    assert any(r["fbs"] for r in data["rungs"])

    with pytest.raises(st.Smc2Error, match="no Ladder body"):
        st.op_export_ld(st.Project(st_sample), "Program1")


def test_s5_add_ld_pou_and_sync_ld_round_trip(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_3Wire_Servo_F7_Test.smc2 not present")

    spec1 = {
        "rungs": [
            {"kind": "series", "comment": "Start", "contacts": ["HMI_Btn_Start", "!HMI_Btn_Stop"], "coil": {"var": "HMI_Sts_Run", "set": True}},
            {"kind": "parallel_or", "comment": "OR", "branches": [["HMI_Sts_Run"], ["HMI_Sts_Ready"]], "coil": "HMI_Sts_PLCRun"},
            {"kind": "move", "comment": "Copy", "enable_contacts": ["P_On"], "src": "HMI_Param_TargetPos", "dst": "HMI_Act_Pos"},
            {
                "kind": "fb",
                "comment": "Timer",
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
    spec1_path = tmp_path / "spec1.json"
    spec1_path.write_text(json.dumps(spec1), encoding="utf-8")

    out_add = tmp_path / "added_ld.smc2"
    rc = st.main(
        [
            "add-ld-pou",
            str(sample),
            "--pou",
            "CustomLD",
            "--ld",
            str(spec1_path),
            "--task",
            "PrimaryTask",
            "--unassign-pou",
            "Program0",
            "-o",
            str(out_add),
        ]
    )
    assert rc == 0
    assert st.verify_archive(out_add) == []

    capsys.readouterr()
    assert st.main(["list-pous", str(out_add), "--json"]) == 0
    pous = {p["name"]: p for p in json.loads(capsys.readouterr().out)}
    assert pous["CustomLD"]["type"] == "LD"
    assert pous["CustomLD"]["tasks"] == ["PrimaryTask"]
    assert pous["Program0"]["tasks"] == []

    assert st.main(["export-ld", str(out_add), "CustomLD", "--format", "json"]) == 0
    exp1 = json.loads(capsys.readouterr().out)
    assert exp1["rung_count"] == 4

    spec2 = {
        "rungs": [
            {"kind": "series", "comment": "Rung 0", "contacts": ["P_On"], "coil": "HMI_Sts_PLCRun"},
            {"kind": "series", "comment": "Rung 1", "contacts": ["HMI_Btn_Start"], "coil": "HMI_Sts_Run"},
        ]
    }
    spec2_path = tmp_path / "spec2.json"
    spec2_path.write_text(json.dumps(spec2), encoding="utf-8")
    out_sync = tmp_path / "synced_ld.smc2"
    assert st.main(["sync-ld", str(out_add), "--pou", "CustomLD", "--ld", str(spec2_path), "-o", str(out_sync)]) == 0
    assert st.verify_archive(out_sync) == []

    capsys.readouterr()
    assert st.main(["export-ld", str(out_sync), "CustomLD", "--format", "json"]) == 0
    exp2 = json.loads(capsys.readouterr().out)
    assert exp2["rung_count"] == 2

    # Guards: duplicate POU, invalid rung kind, neither/both --ld and --preset
    p_add = st.Project(out_add)
    with pytest.raises(st.Smc2Error, match="already exists"):
        st.op_add_ld_pou(p_add, "CustomLD", ld_spec=spec2)
    with pytest.raises(st.Smc2Error, match="unsupported kind"):
        st._compile_ld_spec({"rungs": [{"kind": "bogus"}]})
    with pytest.raises(st.Smc2Error, match="exactly one"):
        st.op_add_ld_pou(p_add, "AnotherLD")
    with pytest.raises(st.Smc2Error, match="exactly one"):
        st.op_add_ld_pou(p_add, "AnotherLD", ld_spec=spec2, preset="3wire")


def test_s5_f7_validation_generator_ld_st_mixed(tmp_path: Path) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_3Wire_Servo_F7_Test.smc2 not present")

    from tools import gen_f7_validation_samples as gen

    out_dir = tmp_path / "f7_val"
    assert gen.main(["--out-dir", str(out_dir), "--base", str(sample)]) == 0

    expected = {
        "F7_Val_LD_Only.smc2": ({"CustomLD"}, {"MC_Axis000", "MC_Axis001"}),
        "F7_Val_ST_Only.smc2": ({"HMI_Interface"}, {"MC_Axis000", "MC_Axis001"}),
        "F7_Val_Mixed_ST_LD.smc2": ({"HMI_Interface", "AuxLogicLD"}, {"MC_Axis000", "MC_Axis001"}),
    }
    for fname, (exp_primary, exp_axes) in expected.items():
        arc = out_dir / fname
        assert arc.is_file()
        assert st.verify_archive(arc) == []
        proj = st.Project(arc)
        primary = {p.name for p in proj.pous() if "PrimaryTask" in p.tasks}
        assert exp_primary <= primary
        assert exp_axes <= {a.name for a in proj.axes()}
        audit = {r["check"]: r for r in st.audit_project(arc)}
        assert "referenced by" not in audit["POU Task Assignment"]["detail"]
        if "ST W502 CheckReal Syntax" in audit:
            assert audit["ST W502 CheckReal Syntax"]["status"] == "PASS"


def test_s6_slwd_info_list_audit_and_add_axis(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sample = Path(__file__).resolve().parent.parent / "SMC2 samples" / "SoftHMI_3Wire_Servo_F7_Test.smc2"
    if not sample.is_file():
        pytest.skip("SoftHMI_3Wire_Servo_F7_Test.smc2 not present")

    p_base = st.Project(sample)
    gtable = p_base.global_table()
    slwd_lines = [
        "[SLWD version=1.0]",
        "_EN=Variables",
        "+GN=VAR_GLOBAL\tGVT=GlobalNamespace",
    ]
    for v in gtable.vars:
        parts = [f"++D={v.data_type}", f"N={v.name}"]
        addr = v.attrs.get("Address", "")
        if addr:
            parts.append(f"AT={addr}")
        if v.initial:
            parts.append(f"IV={v.initial}")
        if v.attrs.get("IsReadOnly", "").lower() == "true":
            parts.append("RO=1")
        if v.attrs.get("IsConstant", "").lower() == "true":
            parts.append("Const=1")
        if v.publication and v.publication != "NoPublication":
            parts.append(f"NP={v.publication}")
        if v.comment:
            parts.append(f"Com={v.comment}")
        parts.append("G=VAR_GLOBAL")
        slwd_lines.append("\t".join(parts))
    slwd_text = "\n".join(slwd_lines) + "\n"

    slwd_arc = tmp_path / "slwd_3wire_servo.smc2"
    with zipfile.ZipFile(sample, "r") as zin, zipfile.ZipFile(slwd_arc, "w", compression=zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            payload = slwd_text.encode("utf-8") if info.filename == gtable.entry else zin.read(info.filename)
            zout.writestr(info, payload)

    p_slwd = st.Project(slwd_arc)
    slwd_tables = [t for t in p_slwd.tables() if t.is_global]
    assert len(slwd_tables) == 1
    assert slwd_tables[0].is_slwd is True
    ax0 = next(v for v in slwd_tables[0].vars if v.name == "MC_Axis000")
    assert ax0.data_type == "_sAXIS_REF"
    assert ax0.attrs.get("Address") == "MC://_MC_AX[2]"

    capsys.readouterr()
    assert st.main(["info", str(slwd_arc)]) == 0
    info_out = capsys.readouterr().out
    assert "[GLOBAL][SLWD]" in info_out

    assert st.main(["list", str(slwd_arc)]) == 0
    list_out = capsys.readouterr().out
    assert "MC_Axis000" in list_out
    assert "HMI_Btn_Start" in list_out
    assert "PublicationOnly" in list_out

    assert st.main(["audit", str(slwd_arc)]) == 0
    audit_out = capsys.readouterr().out
    assert "PASS" in audit_out

    out_arc = tmp_path / "slwd_with_axis1.smc2"
    assert st.main(["add-axis", str(slwd_arc), "MC_Axis001", "-o", str(out_arc)]) == 0
    assert st.verify_archive(out_arc) == []

    capsys.readouterr()
    assert st.main(["list-axes", str(out_arc), "--json"]) == 0
    axes = {a["name"]: a for a in json.loads(capsys.readouterr().out)}
    assert {"MC_Axis000", "MC_Axis001"} <= set(axes)
    assert axes["MC_Axis001"]["axis_type"] == "virtual-servo"

    capsys.readouterr()
    assert st.main(["list", str(out_arc), "--scope", "global"]) == 0
    list_after_out = capsys.readouterr().out
    assert "MC_Axis001" in list_after_out
    assert "_sAXIS_REF" in list_after_out

    p_out = st.Project(out_arc)
    out_gtable = p_out.global_table()
    assert out_gtable.is_slwd is True
    g_ax1 = next(v for v in out_gtable.vars if v.name == "MC_Axis001")
    assert g_ax1.data_type == "_sAXIS_REF"
    assert g_ax1.attrs.get("Address") == "MC://_MC_AX[0]"





def test_s7i_native_ndjson_export_ld_and_info_metadata(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Verify op_export_ld on real Sysmac __type NDJSON and info metadata summary."""
    import json
    import zipfile

    oem_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<Solution id="sol1" name="Synth">'
        '<Entities>'
        '<Entity type="Device" subtype="NJ501" id="dev-1" name="ctrl0" />'
        '<Entity type="Program" subtype="MultipartLadder" id="pou-1" name="Program0">'
        '<ChildEntities>'
        '<Entity type="Variables" id="var-1" name="Variables" />'
        '<Entity type="PouBody" subtype="Ladder" id="body-1" name="Section0" />'
        '</ChildEntities>'
        '</Entity>'
        '<Entity type="NexTask" id="tsk-1" name="PrimaryTask">'
        '<ChildEntities>'
        '<Entity type="NexAssociatedProgram" id="ap-1" name="Program0" />'
        '</ChildEntities>'
        '</Entity>'
        '</Entities>'
        '</Solution>'
    )
    device_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<data>'
        '<ModelName>NJ501</ModelName>'
        '<ModelDetail>1500</ModelDetail>'
        '<MajorVersion>1</MajorVersion>'
        '<MinorVersion>40</MinorVersion>'
        '<Revision>0</Revision>'
        '</data>'
    )
    slwd_vars = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "_GN=VAR_GLOBAL\n"
        "+GN=VAR_GLOBAL\tGVT=GlobalNamespaceGroup\n"
        "++D=BOOL\tN=RunFlag\tG=VAR_GLOBAL\tNP=PublicationOnly\n"
    )
    native_rung = {
        "CMT": "Native rung",
        "CLs": [
            {"__type": "LD", "Up": True, "Var": "StartBtn"},
            {
                "__type": "FB",
                "Name": "MC_Power",
                "Var": "pwr0",
                "In": [{"__type": "PF", "Arg": "Enable"}],
                "Out": [{"__type": "PF", "Arg": "Status"}],
            },
            {
                "__type": "FUN",
                "Name": "MOVE",
                "In": [{"__type": "PF", "Arg": "EN"}],
                "Out": [{"__type": "PF", "Arg": "ENO"}],
            },
            {"__type": "ST", "Set": True, "Var": "RunFlag"},
        ],
        "VLs": [],
    }
    smc2_path = tmp_path / "synth_native_ndjson.smc2"
    with zipfile.ZipFile(smc2_path, "w") as zf:
        zf.writestr("proj.oem", oem_xml)
        zf.writestr("sol1/dev-1.xml", device_xml)
        zf.writestr("sol1/var-1.xml", slwd_vars)
        zf.writestr("sol1/body-1.xml", json.dumps(native_rung) + "\n")

    proj = st.Project(smc2_path)
    meta = proj.project_metadata()
    assert meta["controller"] == "NJ501-1500"
    assert meta["version"] == "v1.40.0"
    assert meta["var_formats"] == ["SLWD"]
    assert meta["ladder_formats"] == ["NDJSON"]

    exported = st.op_export_ld(proj, "Program0")
    assert exported["format"] == "ndjson"
    rung0 = exported["rungs"][0]
    assert rung0["contacts"] == [{"var": "StartBtn", "nc": False, "pos_edge": True}]
    assert rung0["coils"] == [{"var": "RunFlag", "set": True, "reset": False, "negated": False}]
    assert rung0["fbs"][0]["definition"] == "MC_Power"
    assert rung0["fbs"][0]["instance"] == "pwr0"
    assert rung0["functions"][0]["name"] == "MOVE"

    assert st.main(["info", str(smc2_path)]) == 0
    out = capsys.readouterr().out
    assert "Controller: NJ501-1500 v1.40.0 | Vars: SLWD | Ladder: NDJSON" in out
