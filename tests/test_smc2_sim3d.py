"""Offline unit and CLI tests for ``tools.smc2.sim3d`` using synthetic archives."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from tools import smc2_tool
from tools.smc2.cli import main
from tools.smc2.models import Project
from tools.smc2.sim3d import (
    format_sim3d_report,
    get_rotate_sign,
    inspect_sim3d,
    matches_part_name,
    parse_stroke_property,
)


def test_bilingual_mechanics_property_helpers() -> None:
    assert parse_stroke_property({"Stroke": "200 mm"}) == 200
    assert parse_stroke_property({"開閉ストローク幅": "125.5 mm"}) == 125.5
    assert parse_stroke_property({"時間": "300"}) is None
    assert parse_stroke_property({"Stroke Time": "300"}) is None
    assert parse_stroke_property({"Cylinder Length": "-20"}) is None

    assert get_rotate_sign({"Rotate Direction": "Cw", "回転方向": "ccw"}) == -1
    assert get_rotate_sign({"Rotate Direction": "Ccw", "回転方向": "cw"}) == 1
    assert get_rotate_sign({"回転方向": "Cw"}) == -1
    assert matches_part_name("finger1", "r") is False
    assert matches_part_name("arm_r", "r") is True
    assert matches_part_name("r", "r") is True


def test_parent_child_and_bilingual_stroke_report() -> None:
    summary = {
        "has_sim3d": True,
        "project": "synthetic",
        "cad_entry_count": 0,
        "cad_uncompressed_bytes": 0,
        "models": [
            {
                "name": "Cylinder",
                "entity_type": "PhrEquipmentObject",
                "mecha_type": "AirCylinder",
                "stroke_mm": 200,
                "joints": [
                    {"joint_type": "ParentChild", "target1": "CylinderBody", "target2": "CylinderRod"}
                ],
            },
            {
                "name": "Tool",
                "entity_type": "PhrEquipmentObject",
                "mecha_type": "RobotTool",
                "stroke_mm": 75,
            },
        ],
    }
    report = format_sim3d_report(summary)
    assert "ParentChild: CylinderBody <-> CylinderRod" in report
    assert "Stroke: 200 mm" in report
    assert "Stroke: 75 mm" in report


def test_custom_mechanics_parent_child_joint(tmp_path: Path) -> None:
    oem = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b"<Project><Entity type=\"CustomMechanics\" name=\"Synthetic\" id=\"cm-1\" /></Project>"
    )
    cm = (
        b"<?xml version=\"1.0\" encoding=\"utf-8\"?>"
        b"<Envelope><CustomMechanics>"
        b"<MechanicsJointItem0>"
        b"<Target1_SelectedParts>ParentArm</Target1_SelectedParts>"
        b"<Target2_SelectedParts>ChildTool</Target2_SelectedParts>"
        b"<JointSettingModel><JointType>ParentChild</JointType></JointSettingModel>"
        b"</MechanicsJointItem0>"
        b"</CustomMechanics></Envelope>"
    )
    archive = _write_synthetic_smc2(
        tmp_path / "parent-child.smc2",
        {"project.oem": oem, "model/cm-1.xml": cm},
    )
    summary = inspect_sim3d(Project(archive, skip_cad_payloads=True))
    assert summary["has_sim3d"] is True
    joints = summary["models"][0]["joints"]
    assert joints == [
        {
            "joint_type": "ParentChild",
            "target1": "ParentArm",
            "target2": "ChildTool",
        }
    ]
    assert "ParentChild: ParentArm <-> ChildTool" in format_sim3d_report(summary)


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


def test_custom_mechanics_filedetails_and_report(tmp_path: Path) -> None:
    eid = "cccc1111-dddd-2222-eeee-333333333333"
    oem = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<Project>"
        f'  <Entity type="CustomMechanics" subtype="Mechanics" name="Custom Gripper" id="{eid}" />'
        "</Project>"
    ).encode()
    cm_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/">'
        b"  <SOAP-ENV:Body>"
        b'    <a1:CustomMechanics id="ref-1" xmlns:a1="urn:cm">'
        b"      <CustomMechanicsItemCount>3</CustomMechanicsItemCount>"
        b'      <CustomMechanicsItem0 href="#ref-7" />'
        b'      <CustomMechanicsItem1 href="#ref-8" />'
        b'      <CustomMechanicsItem2 href="#ref-9" />'
        b"      <MechanicsJointItemCount>2</MechanicsJointItemCount>"
        b'      <MovableMotionPart0 href="#ref-11" />'
        b'      <MovableMotionPart1 href="#ref-12" />'
        b'      <MechanicsMovableDirectionItem0 href="#ref-17" />'
        b'      <MechanicsMovableDirectionItem1 href="#ref-18" />'
        b"    </a1:CustomMechanics>"
        b'    <a1:CustomMechanicsItem id="ref-7" xmlns:a1="urn:cm">'
        b'      <WavefrontFileName id="f0">aaa00001.obj</WavefrontFileName>'
        b'      <ItemKey id="k0">Base.STEP</ItemKey>'
        b"    </a1:CustomMechanicsItem>"
        b'    <a1:CustomMechanicsItem id="ref-8" xmlns:a1="urn:cm">'
        b'      <WavefrontFileName id="f1">bbb00002.obj</WavefrontFileName>'
        b'      <ItemKey id="k1">Finger1.stp</ItemKey>'
        b"    </a1:CustomMechanicsItem>"
        b'    <a1:CustomMechanicsItem id="ref-9" xmlns:a1="urn:cm">'
        b'      <WavefrontFileName id="f2">ccc00003.obj</WavefrontFileName>'
        b'      <ItemKey id="k2">ArmRot.STEP</ItemKey>'
        b"    </a1:CustomMechanicsItem>"
        b'    <MechanicsMovableMotionPart id="ref-11">'
        b'      <ItemKey href="#k1" />'
        b'      <StartIoName id="s_start">Grip_Start</StartIoName>'
        b"      <CurrentLinearPositionIoName>Finger1_Pos</CurrentLinearPositionIoName>"
        b"      <CurrentRotatePositionIoName></CurrentRotatePositionIoName>"
        b"    </MechanicsMovableMotionPart>"
        b'    <MechanicsMovableMotionPart id="ref-12">'
        b'      <ItemKey href="#k2" />'
        b'      <StartIoName href="#s_start" />'
        b"      <CurrentLinearPositionIoName></CurrentLinearPositionIoName>"
        b"      <CurrentRotatePositionIoName>ArmRot_Pos</CurrentRotatePositionIoName>"
        b"    </MechanicsMovableMotionPart>"
        b'    <MechanicsMovableDirectionItem id="ref-17">'
        b'      <MechanicsMovableDirectionModel href="#ref-27" />'
        b"    </MechanicsMovableDirectionItem>"
        b'    <MechanicsMovableDirectionModel id="ref-27">'
        b'      <ItemKey href="#k1" />'
        b"      <MechanicsType>LinearAxis</MechanicsType>"
        b"      <DirectionVector><X>0</X><Y>0</Y><Z>1</Z></DirectionVector>"
        b"      <ArrowIndex>ZPlus</ArrowIndex>"
        b"    </MechanicsMovableDirectionModel>"
        b'    <MechanicsMovableDirectionItem id="ref-18">'
        b'      <MechanicsMovableDirectionModel href="#ref-28" />'
        b"    </MechanicsMovableDirectionItem>"
        b'    <MechanicsMovableDirectionModel id="ref-28">'
        b'      <ItemKey href="#k2" />'
        b"      <MechanicsType>RotationAxis</MechanicsType>"
        b"      <DirectionVector><X>1</X><Y>0</Y><Z>0</Z></DirectionVector>"
        b"    </MechanicsMovableDirectionModel>"
        b"  </SOAP-ENV:Body>"
        b"</SOAP-ENV:Envelope>"
    )
    obj_a = b"v 0 0 0\n" * 4
    obj_b = b"v 1 0 0\n" * 4
    hul_a = b"HULL_A"
    entries = {
        "sol/project.oem": oem,
        f"sol/{eid}.xml": cm_xml,
        f"sol/{eid}.FileDetails/aaa00001.obj": obj_a,
        f"sol/{eid}.FileDetails/bbb00002.obj": obj_b,
        f"sol/{eid}.FileDetails/aaa00001.hulobj": hul_a,
    }
    archive = _write_synthetic_smc2(tmp_path / "cm_gripper.smc2", entries)
    summary = inspect_sim3d(Project(archive))

    assert summary["has_sim3d"] is True
    assert summary["cad_entry_count"] == 3
    assert summary["cad_uncompressed_bytes"] == len(obj_a) + len(obj_b) + len(hul_a)
    assert summary["has_hulobj"] is True
    assert len(summary["models"]) == 1

    model = summary["models"][0]
    assert model["entity_type"] == "CustomMechanics"
    assert model["mecha_type"] == "CustomMechanics"
    assert model["cad_parts"] == ["Base", "Finger1", "ArmRot"]
    assert model["properties"] == {"JointCount": "2"}
    assert model["move_directions"] == [
        {"key": "Finger1", "direction": [0.0, 0.0, 1.0], "arrow_type": "ZPlus"}
    ]
    assert model["rotate_axes"] == [
        {"key": "ArmRot", "direction": [1.0, 0.0, 0.0]}
    ]
    assert model["variables"] == [
        {"name": "Finger1_Pos", "value_type": "", "is_rotate": False},
        {"name": "ArmRot_Pos", "value_type": "", "is_rotate": True},
    ]

    report = format_sim3d_report(summary)
    assert "Custom Gripper" in report
    assert "MechaType=CustomMechanics" in report
    assert "[has .hulobj]" in report
    assert "Base, Finger1, ArmRot" in report
    assert "Finger1_Pos" in report
    assert "ArmRot_Pos" in report
    assert "JointCount=2" in report


def test_custom_mechanics_rotation_zaxis_pivot_and_hinge_joints(tmp_path: Path) -> None:
    eid = "dddd1111-eeee-2222-ffff-444444444444"
    oem = (
        '<?xml version="1.0" encoding="utf-8"?>'
        "<Project>"
        f'  <Entity type="CustomMechanics" subtype="Mechanics" name="DualJaw" id="{eid}" />'
        "</Project>"
    ).encode()
    cm_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/">'
        b"  <SOAP-ENV:Body>"
        b'    <a1:CustomMechanics id="ref-1" xmlns:a1="urn:cm">'
        b"      <MechanicsJointItemCount>1</MechanicsJointItemCount>"
        b'      <MechanicsJointItem0 href="#ref-j0" />'
        b'      <MechanicsMovableDirectionItem0 href="#ref-d0" />'
        b'      <MechanicsMovableDirectionItem1 href="#ref-d1" />'
        b'      <MechanicsMovableDirectionItem2 href="#ref-d2" />'
        b"    </a1:CustomMechanics>"
        b'    <ItemKey id="k_arm1">Grip1_OutsideArm.STEP</ItemKey>'
        b'    <ItemKey id="k_arm2">Grip2_OutsideArm.stp</ItemKey>'
        b'    <ItemKey id="k_arm3">FallbackArm.STEP</ItemKey>'
        b'    <ItemKey id="k_f1">Grip1_Finger.STEP</ItemKey>'
        b'    <MechanicsMovableDirectionItem id="ref-d0">'
        b'      <MechanicsMovableDirectionModel href="#ref-m0" />'
        b"    </MechanicsMovableDirectionItem>"
        b'    <MechanicsMovableDirectionModel id="ref-m0">'
        b'      <ItemKey href="#k_arm1" />'
        b"      <MechanicsType>RotationAxis</MechanicsType>"
        b"      <DirectionVector><X>1</X><Y>0</Y><Z>0</Z></DirectionVector>"
        b'      <RotateCenterPosition href="#ref-rc0" />'
        b"    </MechanicsMovableDirectionModel>"
        b'    <Transform3D id="ref-rc0">'
        b"      <Offset><X>-15.0</X><Y>17.25</Y><Z>8.6</Z></Offset>"
        b"      <XAxis><X>1</X><Y>0</Y><Z>0</Z></XAxis>"
        b"      <YAxis><X>0</X><Y>1</Y><Z>0</Z></YAxis>"
        b"    </Transform3D>"
        b'    <MechanicsMovableDirectionItem id="ref-d1">'
        b'      <MechanicsMovableDirectionModel href="#ref-m1" />'
        b"    </MechanicsMovableDirectionItem>"
        b'    <MechanicsMovableDirectionModel id="ref-m1">'
        b'      <ItemKey href="#k_arm2" />'
        b"      <MechanicsType>RotationAxis</MechanicsType>"
        b"      <DirectionVector><X>1</X><Y>0</Y><Z>0</Z></DirectionVector>"
        b'      <RotateCenterPosition href="#ref-rc1" />'
        b"    </MechanicsMovableDirectionModel>"
        b'    <Transform3D id="ref-rc1">'
        b"      <Offset><X>-14.5</X><Y>-17.25</Y><Z>8.6</Z></Offset>"
        b"      <XAxis><X>-1</X><Y>0</Y><Z>-1.2246063538223773E-16</Z></XAxis>"
        b"      <YAxis><X>0</X><Y>1</Y><Z>0</Z></YAxis>"
        b"    </Transform3D>"
        b'    <MechanicsMovableDirectionItem id="ref-d2">'
        b'      <MechanicsMovableDirectionModel href="#ref-m2" />'
        b"    </MechanicsMovableDirectionItem>"
        b'    <MechanicsMovableDirectionModel id="ref-m2">'
        b'      <ItemKey href="#k_arm3" />'
        b"      <MechanicsType>RotationAxis</MechanicsType>"
        b"      <DirectionVector><X>0</X><Y>1</Y><Z>0</Z></DirectionVector>"
        b"    </MechanicsMovableDirectionModel>"
        b'    <MechanicsJointItem id="ref-j0">'
        b'      <Target1_SelectedParts href="#k_arm1" />'
        b'      <Target2_SelectedParts href="#k_f1" />'
        b'      <JointSettingModel href="#ref-js0" />'
        b"    </MechanicsJointItem>"
        b'    <JointSettingModel id="ref-js0">'
        b"      <JointType>Hinge</JointType>"
        b'      <JointPoint href="#ref-jp0" />'
        b"      <MinimumAngle>-50</MinimumAngle>"
        b"      <MaximumAngle>50</MaximumAngle>"
        b"    </JointSettingModel>"
        b'    <DxTransform id="ref-jp0">'
        b"      <Offset><X>93.241</X><Y>-31.307</Y><Z>0</Z></Offset>"
        b"      <XAxis><X>0</X><Y>0</Y><Z>1</Z></XAxis>"
        b"      <YAxis><X>0</X><Y>1</Y><Z>0</Z></YAxis>"
        b"    </DxTransform>"
        b"  </SOAP-ENV:Body>"
        b"</SOAP-ENV:Envelope>"
    )
    archive = _write_synthetic_smc2(
        tmp_path / "dual_jaw.smc2",
        {
            "sol/project.oem": oem,
            f"sol/{eid}.xml": cm_xml,
        },
    )
    summary = inspect_sim3d(Project(archive))
    model = summary["models"][0]

    assert model["rotate_axes"] == [
        {
            "key": "Grip1_OutsideArm",
            "direction": [0.0, 0.0, 1.0],
            "pivot_offset": [-15.0, 17.25, 8.6],
            "pivot_relative_to_bbox_center": True,
        },
        {
            "key": "Grip2_OutsideArm",
            "direction": [0.0, 0.0, -1.0],
            "pivot_offset": [-14.5, -17.25, 8.6],
            "pivot_relative_to_bbox_center": True,
        },
        {
            "key": "FallbackArm",
            "direction": [0.0, 1.0, 0.0],
        },
    ]
    assert model["joints"] == [
        {
            "joint_type": "Hinge",
            "target1": "Grip1_OutsideArm",
            "target2": "Grip1_Finger",
            "point": [93.241, -31.307, 0.0],
            "axis": [-1.0, 0.0, 0.0],
            "min_angle": -50.0,
            "max_angle": 50.0,
        }
    ]

    report = format_sim3d_report(summary)
    assert "Joints (1):" in report
    assert "Hinge: Grip1_OutsideArm <-> Grip1_Finger" in report
    assert "[-50.0..50.0 deg]" in report


def test_cli_readonly_commands_use_skip_cad_payloads(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    """Read-only CLI commands pass skip_cad_payloads=True; mutating commands do not."""
    import tools.smc2.cli as cli_mod

    archive = _write_synthetic_smc2(tmp_path / "sample.smc2", _non_3d_entries())
    calls: list[bool] = []
    real_project = cli_mod.Project

    def _spy_project(*args, **kwargs):
        calls.append(bool(kwargs.get("skip_cad_payloads", False)))
        return real_project(*args, **kwargs)

    monkeypatch.setattr(cli_mod, "Project", _spy_project)

    assert main(["sim3d", str(archive)]) == 0
    assert main(["info", str(archive)]) == 0
    assert main(["diff", str(archive), str(archive)]) == 0
    assert main(["diff", str(archive), str(archive), "--raw"]) == 0
    capsys.readouterr()

    assert calls == [True, True, True, True, False, False]
