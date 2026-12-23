"""Tests for tools/smc2_svg.py and smc2_tool export-ld --format svg / export-code."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import smc2_svg  # noqa: E402
import smc2_tool as st  # noqa: E402

SAMPLES_DIR = REPO_ROOT / "SMC2 samples"


def test_ndjson_series_parallel_fb_move_svg():
    builder = st.NdjsonLadderBuilder()
    builder.add_series_rung(
        "Start permissive",
        [("HMI_Btn_Start", False, True), ("HMI_Btn_Stop", True, False)],
        "HMI_Sts_Run",
        set_coil=True,
    )
    builder.add_parallel_or_rung(
        "Seal-in OR",
        [[("HMI_Btn_Start", False)], [("HMI_Sts_Run", False)]],
        "parSealIn",
        post_contacts=[("HMI_Btn_Stop", True)],
    )
    builder.add_fb_rung(
        "Servo power",
        [("HMI_Sts_Run", False)],
        "MC_Power",
        "pwr1",
        [("Axis", "_sAXIS_REF", "MC_Axis000")],
        [("Axis", "_sAXIS_REF", "MC_Axis000"), ("Busy", "BOOL", "pwr_Busy")],
        "pwr_Status",
        in_power_pin="Enable",
        out_power_pin="Status",
    )
    builder.add_move_rung("Telemetry", "MC_Axis000.Act.Pos", "HMI_Act_Pos")

    ndjson_text = builder.to_ndjson()
    fmt, rungs = smc2_svg.parse_ladder_rungs(ndjson_text)
    assert fmt == "ndjson"
    assert len(rungs) == 4
    assert rungs[1].num_rows == 2
    assert len(rungs[1].v_buses) == 2

    svg = smc2_svg.render_ladder_svg(ndjson_text, pou_name="TestLD", section_name="Section0")
    root = ET.fromstring(svg.encode("utf-8"))
    assert root.tag.endswith("svg")
    assert "TestLD / Section0" in svg
    assert "HMI_Btn_Start" in svg
    assert "MC_Power" in svg
    assert "pwr1" in svg
    assert "MC_Axis000.Act.Pos" in svg
    assert "MOVE" in svg
    # QtSvg 1.1 compatibility: no CSS rx: or font: shorthand; XML rx attrs present
    style_el = root.find(".//{http://www.w3.org/2000/svg}style")
    assert style_el is not None and style_el.text is not None
    assert "rx:" not in style_el.text
    assert "font:" not in style_el.text
    assert 'rx="6"' in svg
    assert 'rx="3"' in svg


def test_ndjson_any_key_order_and_multirow_parallel_coils():
    # Key order does not start with CMT or CLs, and row 1 has an independent coil
    rung_obj = {
        "VLs": [{"X": 0, "Y1": 0, "Y2": 1}],
        "CMT": "Parallel coils",
        "CLs": [
            {"T": "C", "X": 0, "Y": 0, "V": "EnA", "NC": False, "PE": False},
            {"T": "O", "X": 1, "Y": 0, "V": "OutA", "S": False, "R": False, "N": False},
            {"T": "C", "X": 0, "Y": 1, "V": "EnB", "NC": False, "PE": False},
            {"T": "O", "X": 1, "Y": 1, "V": "OutB", "S": False, "R": False, "N": False},
        ],
    }
    raw = "  " + json.dumps(rung_obj) + "\n"
    fmt, rungs = smc2_svg.parse_ladder_rungs(raw)
    assert fmt == "ndjson"
    assert len(rungs) == 1
    rrail_sources = {s for s, t in rungs[0].edges if t == "__RRAIL__"}
    assert len(rrail_sources) == 2

    svg = smc2_svg.render_ladder_svg(raw, pou_name="MultiCoil", section_name="Sec0")
    ET.fromstring(svg.encode("utf-8"))
    assert "OutA" in svg and "OutB" in svg


def test_synthetic_xml_parallel_and_mismatched_fb_power_pin():
    # Fixture-free XML test: parallel OR feeding an FB whose input PowerPin is index 0
    # and output PowerPin is index 2, verifying out_y alignment and XML graph parsing.
    xml_doc = """<?xml version="1.0" encoding="utf-8"?>
<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance">
  <Elements>
    <DiagramElement i:type="Rung">
      <Comment>Parallel OR into FB with offset out power pin</Comment>
      <Id>00000000-0000-0000-0000-000000000100</Id>
      <Elements>
        <DiagramElement i:type="Contact">
          <Id>00000000-0000-0000-0000-000000000101</Id>
          <NormallyClosed>false</NormallyClosed>
          <PositiveTransitionSensing>true</PositiveTransitionSensing>
          <Variable>StartA</Variable>
          <ConnectionPoints>
            <ConnectionPoint>
              <IsInputConnection>true</IsInputConnection>
              <Edges><ConnectionPointEdge><Source><Id>00000000-0000-0000-0000-000000000110</Id></Source></ConnectionPointEdge></Edges>
            </ConnectionPoint>
            <ConnectionPoint>
              <IsInputConnection>false</IsInputConnection>
              <Edges><ConnectionPointEdge><Target><Id>00000000-0000-0000-0000-000000000112</Id></Target></ConnectionPointEdge></Edges>
            </ConnectionPoint>
          </ConnectionPoints>
        </DiagramElement>
        <DiagramElement i:type="Contact">
          <Id>00000000-0000-0000-0000-000000000102</Id>
          <NormallyClosed>true</NormallyClosed>
          <PositiveTransitionSensing>false</PositiveTransitionSensing>
          <Variable>StartB</Variable>
          <ConnectionPoints>
            <ConnectionPoint>
              <IsInputConnection>true</IsInputConnection>
              <Edges><ConnectionPointEdge><Source><Id>00000000-0000-0000-0000-000000000110</Id></Source></ConnectionPointEdge></Edges>
            </ConnectionPoint>
            <ConnectionPoint>
              <IsInputConnection>false</IsInputConnection>
              <Edges><ConnectionPointEdge><Target><Id>00000000-0000-0000-0000-000000000112</Id></Target></ConnectionPointEdge></Edges>
            </ConnectionPoint>
          </ConnectionPoints>
        </DiagramElement>
        <DiagramElement i:type="VariableElement">
          <Id>00000000-0000-0000-0000-000000000104</Id>
          <Variable>OutVal1</Variable>
          <ConnectionPoints>
            <ConnectionPoint>
              <IsInputConnection>true</IsInputConnection>
              <Edges><ConnectionPointEdge><Source><Id>00000000-0000-0000-0000-000000000103</Id><Name>Out1</Name></Source></ConnectionPointEdge></Edges>
            </ConnectionPoint>
          </ConnectionPoints>
        </DiagramElement>
        <DiagramElement i:type="VariableElement">
          <Id>00000000-0000-0000-0000-000000000105</Id>
          <Variable>OutVal2</Variable>
          <ConnectionPoints>
            <ConnectionPoint>
              <IsInputConnection>true</IsInputConnection>
              <Edges><ConnectionPointEdge><Source><Id>00000000-0000-0000-0000-000000000103</Id><Name>Out2</Name></Source></ConnectionPointEdge></Edges>
            </ConnectionPoint>
          </ConnectionPoints>
        </DiagramElement>
        <DiagramElement i:type="Coil">
          <Id>00000000-0000-0000-0000-000000000106</Id>
          <Set>true</Set>
          <Variable>DoneLatched</Variable>
          <ConnectionPoints>
            <ConnectionPoint>
              <IsInputConnection>true</IsInputConnection>
              <Edges><ConnectionPointEdge><Source><Id>00000000-0000-0000-0000-000000000103</Id><Name>Done</Name><PowerPin>true</PowerPin></Source></ConnectionPointEdge></Edges>
            </ConnectionPoint>
            <ConnectionPoint>
              <IsInputConnection>false</IsInputConnection>
              <Edges><ConnectionPointEdge><Target><Id>00000000-0000-0000-0000-000000000111</Id></Target></ConnectionPointEdge></Edges>
            </ConnectionPoint>
          </ConnectionPoints>
        </DiagramElement>
        <DiagramElement i:type="FunctionBlockElement">
          <Id>00000000-0000-0000-0000-000000000103</Id>
          <Name>fbCustom</Name>
          <Definition>CustomFB</Definition>
          <ConnectionPoints>
            <ConnectionPoint>
              <IsInputConnection>true</IsInputConnection>
              <Name>Execute</Name>
              <PowerPin>true</PowerPin>
              <Edges><ConnectionPointEdge><Source><Id>00000000-0000-0000-0000-000000000112</Id></Source></ConnectionPointEdge></Edges>
            </ConnectionPoint>
            <ConnectionPoint i:nil="true"><Id>00000000-0000-0000-0000-000000000104</Id></ConnectionPoint>
            <ConnectionPoint i:nil="true"><Id>00000000-0000-0000-0000-000000000105</Id></ConnectionPoint>
            <ConnectionPoint i:nil="true"><Id>00000000-0000-0000-0000-000000000106</Id></ConnectionPoint>
          </ConnectionPoints>
        </DiagramElement>
        <DiagramElement i:type="LeftPowerRail">
          <Id>00000000-0000-0000-0000-000000000110</Id>
        </DiagramElement>
        <DiagramElement i:type="RightPowerRail">
          <Id>00000000-0000-0000-0000-000000000111</Id>
        </DiagramElement>
        <DiagramElement i:type="Connection">
          <Id>00000000-0000-0000-0000-000000000112</Id>
        </DiagramElement>
      </Elements>
    </DiagramElement>
  </Elements>
</LadderDiagram>
"""
    fmt, rungs = smc2_svg.parse_ladder_rungs(xml_doc)
    assert fmt == "xml"
    assert len(rungs) == 1
    assert rungs[0].num_rows == 2
    fb_node = next(n for n in rungs[0].nodes if n.kind == "fb")
    # Input power pin at index 0, output power pin at index 2
    assert fb_node.in_pins[0].is_power
    assert fb_node.out_pins[2].is_power

    svg = smc2_svg.render_ladder_svg(xml_doc, pou_name="Synth", section_name="Sec0")
    ET.fromstring(svg.encode("utf-8"))
    assert "StartA" in svg and "StartB" in svg
    assert "CustomFB" in svg and "DoneLatched" in svg
    # Outgoing wire from FB must dog-leg because out_y != y (2 pin rows offset = 44px)
    assert "<polyline" in svg


def test_xml_inline_st_and_unknown_fallback():
    xml_doc = """<?xml version="1.0" encoding="utf-8"?>
<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance">
  <Elements>
    <DiagramElement i:type="Rung">
      <Comment>Mixed special elements</Comment>
      <Id>00000000-0000-0000-0000-000000000001</Id>
      <Elements>
        <DiagramElement i:type="InlineST">
          <Id>00000000-0000-0000-0000-000000000002</Id>
          <Text>x := x + 1;</Text>
        </DiagramElement>
        <DiagramElement i:type="Jump">
          <Id>00000000-0000-0000-0000-000000000003</Id>
          <Name>LBL_END</Name>
        </DiagramElement>
        <DiagramElement i:type="LeftPowerRail">
          <Id>00000000-0000-0000-0000-000000000004</Id>
        </DiagramElement>
        <DiagramElement i:type="RightPowerRail">
          <Id>00000000-0000-0000-0000-000000000005</Id>
        </DiagramElement>
      </Elements>
    </DiagramElement>
  </Elements>
</LadderDiagram>
"""
    svg = smc2_svg.render_ladder_svg(xml_doc, pou_name="Special", section_name="Sec1")
    ET.fromstring(svg.encode("utf-8"))
    assert "Inline ST" in svg
    assert "x := x + 1;" in svg
    assert "Jump: LBL_END" in svg


def test_export_code_deduplication_and_atomic_preflight(tmp_path: Path):
    # Fixture-free test for op_export_code covering filename collisions and zero partial writes
    nd = st.NdjsonLadderBuilder()
    nd.add_series_rung("R0", [("In1", False)], "Out1")
    ld_bytes = nd.to_ndjson().encode("utf-8")

    st_body_1 = b"<data><StructuredText>a := 1;</StructuredText></data>"
    st_body_2 = b"<data><StructuredText>b := 2;</StructuredText></data>"

    fake_pous = [
        SimpleNamespace(
            name="Foo-Bar",
            subtype="StructuredText",
            body_entries=[("st1.xml", "StructuredText", "Program Body")],
            tasks=["PrimaryTask"],
        ),
        SimpleNamespace(
            name="Foo_Bar",
            subtype="StructuredText",
            body_entries=[("st2.xml", "StructuredText", "Program Body")],
            tasks=["PrimaryTask"],
        ),
        SimpleNamespace(
            name="MainLD",
            subtype="MultipartLadder",
            body_entries=[
                ("ld1.json", "Ladder", ""),
                ("ld2.json", "Ladder", ""),
            ],
            tasks=["PrimaryTask"],
        ),
    ]

    class FakeProject:
        def __init__(self) -> None:
            self.path = Path("Synthetic.smc2")
            self._entries = [("st1.xml", st_body_1), ("st2.xml", st_body_2), ("ld1.json", ld_bytes), ("ld2.json", ld_bytes)]

        def pous(self):
            return fake_pous

        def _iter_entries(self):
            return list(self._entries)

    orig_export_st = st.op_export_st

    def _fake_export_st(proj, pou_name):
        return None, f"// ST for {pou_name}\n"

    st.op_export_st = _fake_export_st
    try:
        proj = FakeProject()
        # 1. Atomic pre-flight: pre-existing index.md blocks ALL writes (no partial files)
        blocked_dir = tmp_path / "blocked"
        blocked_dir.mkdir()
        (blocked_dir / "index.md").write_text("existing", encoding="utf-8")
        try:
            st.op_export_code(proj, blocked_dir, st_ext=".st", force=False)
            raise AssertionError("Expected Smc2Error on existing index.md")
        except st.Smc2Error:
            pass
        assert [p.name for p in blocked_dir.iterdir()] == ["index.md"]

        # 2. Clean directory: colliding names are deduplicated without overwriting
        out_dir = tmp_path / "clean"
        res = st.op_export_code(proj, out_dir, st_ext=".st", force=False)
        st_fnames = [x["file"] for x in res["st_files"]]
        ld_fnames = [x["file"] for x in res["ld_files"]]
        assert len(set(st_fnames)) == 2
        assert len(set(ld_fnames)) == 2
        assert "MainLD__Section0.svg" in ld_fnames
        assert "MainLD__Section0_2.svg" in ld_fnames
        for fn in st_fnames + ld_fnames + ["index.md"]:
            assert (out_dir / fn).is_file()
    finally:
        st.op_export_st = orig_export_st


@pytest.mark.skipif(
    not (SAMPLES_DIR / "F7_Val_Parallel_Cases.smc2").is_file(),
    reason="SMC2 sample fixture not present",
)
def test_cli_export_ld_svg_parallel_sample(tmp_path: Path):
    out_svg = tmp_path / "ParallelLD.svg"
    rc = st.main(
        [
            "export-ld",
            str(SAMPLES_DIR / "F7_Val_Parallel_Cases.smc2"),
            "ParallelLD",
            "--format",
            "svg",
            "-o",
            str(out_svg),
        ]
    )
    assert rc == 0
    svg_text = out_svg.read_text(encoding="utf-8")
    ET.fromstring(svg_text.encode("utf-8"))
    assert "3-branch OR" in svg_text
    assert "parSealIn" in svg_text
    assert "parUnequal" in svg_text
    assert "polyline" in svg_text

    rc_dup = st.main(
        [
            "export-ld",
            str(SAMPLES_DIR / "F7_Val_Parallel_Cases.smc2"),
            "ParallelLD",
            "--format",
            "svg",
            "-o",
            str(out_svg),
        ]
    )
    assert rc_dup == 1


@pytest.mark.skipif(
    not (SAMPLES_DIR / "F7_Val_Mixed_ST_LD.smc2").is_file(),
    reason="SMC2 sample fixture not present",
)
def test_cli_export_code_mixed_project(tmp_path: Path):
    out_dir = tmp_path / "mixed_export"
    rc = st.main(
        [
            "export-code",
            str(SAMPLES_DIR / "F7_Val_Mixed_ST_LD.smc2"),
            "-o",
            str(out_dir),
            "--st-ext",
            ".txt",
        ]
    )
    assert rc == 0
    assert (out_dir / "HMI_Interface.txt").is_file()
    assert (out_dir / "AuxLogicLD__Section0.svg").is_file()
    assert (out_dir / "Program0__Section0.svg").is_file()
    assert (out_dir / "index.md").is_file()

    for svg_file in out_dir.glob("*.svg"):
        ET.fromstring(svg_file.read_text(encoding="utf-8").encode("utf-8"))

    st_txt = (out_dir / "HMI_Interface.txt").read_text(encoding="utf-8")
    assert len(st_txt.strip()) > 100


def test_sysmac_native_ndjson_types_and_per_row_vls():
    """Verify real Sysmac v1.40-v1.60 NDJSON (__type LD/ST/FB/FUN + per-row VLs)."""
    rungs_raw = [
        {
            "CMT": "Native FB fan-out",
            "CLs": [
                {"__type": "LD", "Up": True, "Var": "Position2"},
                {
                    "__type": "FB",
                    "Name": "MC_MoveAbsolute",
                    "Var": "mv_X",
                    "X": 1,
                    "In": [
                        {"__type": "PRM", "Arg": "Axis", "Var": "MC_AxisX"},
                        {"__type": "PF", "Arg": "Execute"},
                    ],
                    "Out": [
                        {"__type": "PRM", "Arg": "Axis", "Var": "MC_AxisX"},
                        {"__type": "PF", "Arg": "Done"},
                    ],
                },
                {
                    "__type": "FB",
                    "Name": "MC_MoveAbsolute",
                    "Var": "mv_Y",
                    "X": 1,
                    "Y": 1,
                    "In": [{"__type": "PF", "Arg": "Execute"}],
                    "Out": [{"__type": "PF", "Arg": "Done"}],
                },
                {
                    "__type": "FB",
                    "Name": "MC_MoveAbsolute",
                    "Var": "mv_Z",
                    "X": 1,
                    "Y": 2,
                    "In": [{"__type": "PF", "Arg": "Execute"}],
                    "Out": [{"__type": "PF", "Arg": "Done"}],
                },
                {
                    "__type": "FB",
                    "Name": "MC_MoveAbsolute",
                    "Var": "mv_R",
                    "X": 1,
                    "Y": 3,
                    "In": [{"__type": "PF", "Arg": "Execute"}],
                    "Out": [{"__type": "PF", "Arg": "Done"}],
                },
                {"__type": "ST", "Set": True, "Var": "DoneFlag", "X": 2},
            ],
            "VLs": [
                {"Ix": 63, "X": 1},
                {"Ix": 63, "X": 1, "Y": 1},
                {"Ix": 63, "X": 1, "Y": 2},
            ],
        },
        {
            "CLs": [
                {"__type": "LD", "Not": True, "Var": "Inhibit"},
                {
                    "__type": "FUN",
                    "Name": "MOVE",
                    "X": 1,
                    "In": [
                        {"__type": "PF", "Arg": "EN"},
                        {"__type": "PRM", "Arg": "In", "Var": "SrcVal"},
                    ],
                    "Out": [
                        {"__type": "PF", "Arg": "ENO"},
                        {"__type": "PRM", "Arg": "Out", "Var": "DstVal"},
                    ],
                },
            ],
            "VLs": [],
        },
    ]
    ndjson_text = "\n".join(json.dumps(r) for r in rungs_raw) + "\n"
    fmt, rungs = smc2_svg.parse_ladder_rungs(ndjson_text)
    assert fmt == "ndjson"
    assert len(rungs) == 2
    assert rungs[0].v_buses == [smc2_svg.VerticalBus(col_boundary=1, row_top=0, row_bottom=3)]
    assert all(n.kind != "unknown" for r in rungs for n in r.nodes)
    ld_node = rungs[0].nodes[0]
    assert ld_node.kind == "contact" and ld_node.pos_edge and ld_node.label == "Position2"
    st_node = next(n for n in rungs[0].nodes if n.kind == "coil")
    assert st_node.set_coil and st_node.label == "DoneFlag"
    fn_node = next(n for n in rungs[1].nodes if n.kind == "fn")
    assert fn_node.definition == "MOVE"
    assert any(p.pin_name == "In" and p.var_name == "SrcVal" for p in fn_node.in_pins)

    svg = smc2_svg.render_ladder_svg(ndjson_text, pou_name="NativeLD", section_name="Section0")
    ET.fromstring(svg.encode("utf-8"))
    assert "class=\"unk-box\"" not in svg
    assert "MC_MoveAbsolute" in svg
    assert "MC_AxisX" in svg
    assert "Position2" in svg
    assert "DoneFlag" in svg
    assert "SrcVal" in svg and "DstVal" in svg


def test_ndjson_f_hl_and_st_rs_reset_coil():
    rungs_raw = [
        {
            "CLs": [
                {"__type": "LD", "Up": True, "Var": "Trigger", "X": 0, "Y": 0},
                {
                    "__type": "F",
                    "Name": "MOVE",
                    "X": 1,
                    "Y": 0,
                    "In": [
                        {"__type": "PF", "Arg": "EN"},
                        {"__type": "PRM", "Arg": "In", "Var": "UDINT#1"},
                    ],
                    "Out": [
                        {"__type": "PF", "Arg": "ENO"},
                        {"__type": "PRM", "Arg": "Out", "Var": "Movement_Index"},
                    ],
                },
                {"__type": "ST", "RS": True, "Var": "BusyFlag", "X": 2, "Y": 0},
            ],
            "VLs": [],
        },
        {
            "CLs": [
                {"__type": "LD", "Var": "Demo_Push", "X": 0, "Y": 0},
                {"__type": "HL", "X": 1, "Y": 0},
                {"__type": "LD", "Var": "Manual_Push", "X": 0, "Y": 1},
                {"__type": "LD", "Not": True, "Var": "Manual_Pull", "X": 1, "Y": 1},
                {"__type": "ST", "Var": "Push", "X": 2, "Y": 0},
            ],
            "VLs": [{"Ix": 9, "X": 2}],
        },
    ]
    ndjson_text = "\n".join(json.dumps(r) for r in rungs_raw) + "\n"
    fmt, rungs = smc2_svg.parse_ladder_rungs(ndjson_text)
    assert fmt == "ndjson"
    assert len(rungs) == 2
    assert all(n.kind != "unknown" for r in rungs for n in r.nodes)

    ld_node = next(n for n in rungs[0].nodes if n.kind == "contact")
    assert ld_node.pos_edge is True
    assert ld_node.label == "Trigger"

    fn_node = next(n for n in rungs[0].nodes if n.kind == "fn")
    assert fn_node.definition == "MOVE"
    assert any(p.is_power and p.pin_name == "EN" for p in fn_node.in_pins)
    assert any(p.is_power and p.pin_name == "ENO" for p in fn_node.out_pins)
    assert any(p.pin_name == "In" and p.var_name == "UDINT#1" for p in fn_node.in_pins)
    assert any(p.pin_name == "Out" and p.var_name == "Movement_Index" for p in fn_node.out_pins)

    rst_node = next(n for n in rungs[0].nodes if n.kind == "coil")
    assert rst_node.reset_coil is True
    assert rst_node.label == "BusyFlag"

    hl_node = next(n for n in rungs[1].nodes if n.kind == "hline")
    assert hl_node.col == 1 and hl_node.row == 0

    svg = smc2_svg.render_ladder_svg(ndjson_text, pou_name="S7jTest", section_name="Section0")
    ET.fromstring(svg.encode("utf-8"))
    assert 'class="unk-box"' not in svg
    assert ">MOVE<" in svg
    assert ">EN<" in svg and ">ENO<" in svg
    assert ">R<" in svg
    assert ">P<" in svg
    assert '<line class="wire"' in svg
