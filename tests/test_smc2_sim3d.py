"""Offline unit and CLI tests for ``tools.smc2.sim3d`` using synthetic archives."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from tools import smc2_tool
from tools.smc2.cli import main
from tools.smc2.models import Project
from tools.smc2.sim3d import format_sim3d_report, inspect_sim3d


def _write_synthetic_smc2(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, raw in entries.items():
            zf.writestr(name, raw)
    return path


def _non_3d_entries() -> dict[str, bytes]:
    oem = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b"<Project>"
        b'  <Entity type="Device" name="new_Controller_0" id="dev-1" />'
        b'  <Entity type="Program" name="Main" id="prog-1">'
        b'    <Entity type="Variables" name="Vars" id="vars-1" />'
        b"  </Entity>"
        b"</Project>"
    )
    global_vars = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<VariableGroup Name="VAR_GLOBAL">'
        b'  <Variable Name="StartBtn" DataTypeName="BOOL" NetworkPublication="NoPublication" />'
        b"</VariableGroup>"
    )
    return {
        "project.oem": oem,
        "vars-global.xml": global_vars,
    }


def _single_axis_entries() -> tuple[dict[str, bytes], int]:
    eid = "11111111-2222-3333-4444-555555555555"
    oem = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<Project>"
        '  <Entity type="Device" name="Ctrl_Sim" id="dev-1" />'
        f'  <Entity type="PhrEquipmentObject" subtype="PhrEquipmentObjectCad" name="LinearStage" id="{eid}" comment="Y stage" />'
        "</Project>"
    ).encode()
    # Include UTF-8 BOM and nested DependingData/MechanicalData layout.
    model_xml = b"\xef\xbb\xbf" + (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b"<ModelData>"
        b"  <DependingData>"
        b"    <LocalPosition><X>1.5</X><Y>0</Y><Z>2.0</Z></LocalPosition>"
        b"    <WorldPosition><X>10</X><Y>20</Y><Z>30</Z></WorldPosition>"
        b"    <ToolCenterPoint><X>0</X><Y>0</Y><Z>5</Z></ToolCenterPoint>"
        b"    <IsUseMultipleHullsList>true</IsUseMultipleHullsList>"
        b"    <VariableList>"
        b"      <Variable>"
        b"        <VariableName>MC_AxisY</VariableName>"
        b"        <ValueType>_sAXIS_REF</ValueType>"
        b"        <IsRotate>false</IsRotate>"
        b"        <AxisTrackingId>axis-y</AxisTrackingId>"
        b"        <ConvertCoefficient>1</ConvertCoefficient>"
        b"        <Description>Y axis link</Description>"
        b"      </Variable>"
        b"    </VariableList>"
        b"  </DependingData>"
        b"  <MechanicalData>"
        b"    <MechaType>SingleAxis</MechaType>"
        b"    <FileVersion>2.1</FileVersion>"
        b"    <MoveDirection>"
        b"      <Value>"
        b"        <Key>MC_AxisY</Key>"
        b"        <X>0</X><Y>1</Y><Z>0</Z>"
        b"        <SelectedArrowType>PlusY</SelectedArrowType>"
        b"      </Value>"
        b"    </MoveDirection>"
        b"    <PropertyList>"
        b"      <Property><Description>Stroke</Description><Value>200</Value></Property>"
        b"      <Property><Description>EmptyProp</Description><Value></Value></Property>"
        b"    </PropertyList>"
        b"  </MechanicalData>"
        b"</ModelData>"
    )
    base_obj = b"v 0 0 0\n" * 10
    table_obj = b"v 1 0 0\n" * 20
    base_hul = b"HULL_BINARY_PLACEHOLDER"
    cad_total = len(base_obj) + len(table_obj) + len(base_hul)
    entries = {
        "project.oem": oem,
        f"model/{eid}.xml": model_xml,
        f"CAD/{eid}/Base.obj": base_obj,
        f"CAD/{eid}/Table.obj": table_obj,
        f"CAD/{eid}/Base.hulobj": base_hul,
    }
    return entries, cad_total


def _air_cylinder_entries() -> dict[str, bytes]:
    eid = "aaaa1111-bbbb-2222-cccc-333333333333"
    oem = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<Project>"
        f'  <Entity type="PhrEquipmentObject" subtype="PhrEquipmentObjectCad" name="ClampCyl" id="{eid}" />'
        '  <Entity type="AppMgr3D" subtype="ShapeScript" name="WorkpieceScript" id="ss-1" />'
        '  <Entity type="AppMgr3D" subtype="ShapeScriptSequence" name="MainSeq" id="seq-1" />'
        '  <Entity type="AppMgr3D" subtype="Cylinder" name="GuidePin" id="prim-1" />'
        "</Project>"
    ).encode()
    model_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b"<ModelData>"
        b"  <DependingData>"
        b"    <VariableList>"
        b"      <Variable>"
        b"        <VariableName>Push</VariableName>"
        b"        <ValueType>BOOL</ValueType>"
        b"        <IsRotate>false</IsRotate>"
        b"        <AxisTrackingId />"
        b"        <ConvertCoefficient>1</ConvertCoefficient>"
        b"        <Description>Extend solenoid</Description>"
        b"      </Variable>"
        b"      <Variable>"
        b"        <VariableName>Pull</VariableName>"
        b"        <ValueType>BOOL</ValueType>"
        b"        <IsRotate>false</IsRotate>"
        b"        <AxisTrackingId />"
        b"        <ConvertCoefficient>1</ConvertCoefficient>"
        b"        <Description>Retract solenoid</Description>"
        b"      </Variable>"
        b"      <Variable>"
        b"        <VariableName>ForwardEnd</VariableName>"
        b"        <ValueType>BOOL</ValueType>"
        b"        <IsRotate>false</IsRotate>"
        b"        <AxisTrackingId />"
        b"        <ConvertCoefficient>1</ConvertCoefficient>"
        b"        <Description>Forward limit</Description>"
        b"      </Variable>"
        b"    </VariableList>"
        b"  </DependingData>"
        b"  <MechanicalData>"
        b"    <MechaType>AirCylinder_DoubleSolenoidType</MechaType>"
        b"    <FileVersion>1.0</FileVersion>"
        b"    <RotateAxis>"
        b"      <Axis>"
        b"        <Key>Rotate Axis</Key>"
        b"        <Value><X>211.5</X><Y>2</Y><Z>3</Z><Yaw>0</Yaw><Pitch>90</Pitch><Roll>0</Roll></Value>"
        b"      </Axis>"
        b"    </RotateAxis>"
        b"  </MechanicalData>"
        b"</ModelData>"
    )
    return {
        "project.oem": oem,
        f"model/{eid}.xml": model_xml,
        f"CAD/{eid}/Body.obj": b"v 0 0 0\n",
        f"CAD/{eid}/Rod.obj": b"v 0 1 0\n",
    }


def test_non_3d_archive_has_no_sim3d(tmp_path: Path, capsys) -> None:
    archive = _write_synthetic_smc2(tmp_path / "plain.smc2", _non_3d_entries())
    proj = Project(archive)
    summary = inspect_sim3d(proj)

    assert summary["project"] == "plain.smc2"
    assert summary["has_sim3d"] is False
    assert summary["cad_entry_count"] == 0
    assert summary["cad_uncompressed_bytes"] == 0
    assert summary["has_hulobj"] is False
    assert summary["models"] == []
    assert summary["primitives"] == []
    assert summary["shape_scripts"] == []
    assert summary["shape_script_sequences"] == []
    assert format_sim3d_report(summary) == "No embedded 3D simulation data found."

    rc_sim3d = main(["sim3d", str(archive)])
    assert rc_sim3d == 0
    assert capsys.readouterr().out.strip() == "No embedded 3D simulation data found."

    rc_info = main(["info", str(archive)])
    assert rc_info == 0
    info_out = capsys.readouterr().out
    assert "3D Sim:" not in info_out


def test_single_axis_metadata_and_cad_stats(tmp_path: Path) -> None:
    entries, expected_cad_bytes = _single_axis_entries()
    archive = _write_synthetic_smc2(tmp_path / "single_axis.smc2", entries)
    summary = inspect_sim3d(Project(archive))

    assert summary["has_sim3d"] is True
    assert summary["cad_entry_count"] == 3
    assert summary["cad_uncompressed_bytes"] == expected_cad_bytes
    assert summary["has_hulobj"] is True
    assert len(summary["models"]) == 1

    model = summary["models"][0]
    assert model["entity_type"] == "PhrEquipmentObjectCad"
    assert model["name"] == "LinearStage"
    assert model["comment"] == "Y stage"
    assert model["mecha_type"] == "SingleAxis"
    assert model["file_version"] == "2.1"
    assert model["local_position"] == {"X": 1.5, "Y": 0.0, "Z": 2.0}
    assert model["world_position"] == {"X": 10.0, "Y": 20.0, "Z": 30.0}
    assert model["tcp"] == {"X": 0.0, "Y": 0.0, "Z": 5.0}
    assert model["has_multiple_hulls"] is True
    assert model["cad_parts"] == ["Base", "Table"]
    assert model["properties"] == {"Stroke": "200"}

    assert len(model["variables"]) == 1
    var = model["variables"][0]
    assert var == {
        "name": "MC_AxisY",
        "value_type": "_sAXIS_REF",
        "is_rotate": False,
        "axis_tracking_id": "axis-y",
        "convert_coefficient": "1",
        "description": "Y axis link",
    }

    assert model["move_directions"] == [
        {"key": "MC_AxisY", "direction": [0.0, 1.0, 0.0], "arrow_type": "PlusY"}
    ]

    report = format_sim3d_report(summary)
    assert "LinearStage" in report
    assert "SingleAxis" in report
    assert "MC_AxisY" in report
    assert "[has .hulobj]" in report


def test_air_cylinder_and_appmgr3d_entities(tmp_path: Path) -> None:
    archive = _write_synthetic_smc2(tmp_path / "cylinder.smc2", _air_cylinder_entries())
    summary = inspect_sim3d(Project(archive))

    assert summary["has_sim3d"] is True
    assert summary["has_hulobj"] is False
    assert summary["primitives"] == [{"type": "Cylinder", "name": "GuidePin", "entity_id": "prim-1"}]
    assert summary["shape_scripts"] == [{"name": "WorkpieceScript", "entity_id": "ss-1"}]
    assert summary["shape_script_sequences"] == [{"name": "MainSeq", "entity_id": "seq-1"}]

    model = summary["models"][0]
    assert model["mecha_type"] == "AirCylinder_DoubleSolenoidType"
    assert [v["name"] for v in model["variables"]] == ["Push", "Pull", "ForwardEnd"]
    assert all(v["value_type"] == "BOOL" for v in model["variables"])
    assert model["rotate_axes"] == [
        {"key": "Rotate Axis", "X": 211.5, "Y": 2.0, "Z": 3.0, "Yaw": 0.0, "Pitch": 90.0, "Roll": 0.0}
    ]
    assert model["cad_parts"] == ["Body", "Rod"]


def test_cli_json_and_info_summary(tmp_path: Path, capsys) -> None:
    entries, _ = _single_axis_entries()
    archive = _write_synthetic_smc2(tmp_path / "cli_3d.smc2", entries)

    rc_json = main(["sim3d", str(archive), "--json"])
    assert rc_json == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["has_sim3d"] is True
    assert payload["models"][0]["mecha_type"] == "SingleAxis"

    rc_info = main(["info", str(archive)])
    assert rc_info == 0
    info_out = capsys.readouterr().out
    assert "3D Sim: 1 model (SingleAxis: MC_AxisY), 2 CAD parts" in info_out
    assert "0 ShapeScripts" in info_out


def test_smc2_tool_reexports() -> None:
    assert callable(smc2_tool.inspect_sim3d)
    assert callable(smc2_tool.format_sim3d_report)
    assert callable(smc2_tool._cmd_sim3d)
