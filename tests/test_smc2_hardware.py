"""Unit tests for clean-room SMC2 hardware, PLC task, and axis settings inspection."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools.smc2 import (
    HardwareSummary,
    PlcTaskInfo,
    ServoDriveInfo,
    format_hardware_report,
    inspect_hardware,
)
from tools.smc2.cli import main as smc2_main
from tools.smc2.hardware import (
    RackUnitInfo,
    hardware_summary_to_json,
    hardware_summary_to_markdown,
)
from tools.smc2.models import Project

_PROJ_DIR = "11111111-1111-1111-1111-111111111111"
_CTRL_ID = "22222222-2222-2222-2222-222222222222"
_DRV_ID = "33333333-3333-3333-3333-333333333333"
_NO_DRV_ID = "44444444-4444-4444-4444-444444444444"
_TASK_ID = "55555555-5555-5555-5555-555555555555"
_AXIS_ID = "66666666-6666-6666-6666-666666666666"


def _write_synthetic_smc2(
    path: Path,
    *,
    drive_xml: str | None = None,
    task_xml: str | None = None,
    include_axis: bool = True,
) -> Path:
    oem = f"""<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" id="{_PROJ_DIR}" name="SyntheticBench">
    <ChildEntities>
      <Entity type="Device" subtype="NJ501" id="{_CTRL_ID}" name="new_Controller_0" />
      <Entity type="Device" subtype="Drive_R88D-1SN-ECT_1_DOT_2x" id="{_DRV_ID}" name="E001" />
      <Entity type="Device" subtype="AppMgr" id="{_NO_DRV_ID}" name="ApplicationManager0" />
      <Entity type="NexTask" subtype="" id="{_TASK_ID}" name="PrimaryTask" />
      <Entity type="AxesRootEntity" subtype="" id="77777777-7777-7777-7777-777777777777" name="Axes">
        <ChildEntities>
          {f'<Entity type="AxisSettingEntity" subtype="" id="{_AXIS_ID}" name="MC_AxisY" />' if include_axis else ''}
        </ChildEntities>
      </Entity>
    </ChildEntities>
  </Entity>
</sysmac>
"""
    ctrl_xml = """<?xml version="1.0" encoding="utf-8"?>
<Controller>
  <ModelName>NJ501</ModelName>
  <ModelDetail>1300</ModelDetail>
  <MajorVersion>1</MajorVersion>
  <MinorVersion>40</MinorVersion>
  <Revision>0</Revision>
</Controller>
"""
    axis_xml = """<?xml version="1.0" encoding="utf-8"?>
<AxisSettings>
  <NexAxisAxisNumber><CurrentValue>0</CurrentValue></NexAxisAxisNumber>
  <NexAxisAxisType><CurrentValue>NexAxisServoType</CurrentValue></NexAxisAxisType>
  <NexAxisUseAxis><CurrentValue>NexAxisUsingAxis</CurrentValue></NexAxisUseAxis>
  <NexAxisOutputDevice1><CurrentValue>node-e001</CurrentValue></NexAxisOutputDevice1>
  <NexAxisUnitsConversion><CurrentValue>EnumElement2</CurrentValue></NexAxisUnitsConversion>
  <NexAxisUnitsNumerator><CurrentValue>8388608</CurrentValue></NexAxisUnitsNumerator>
  <NexAxisUnitsDenominator><CurrentValue>10</CurrentValue></NexAxisUnitsDenominator>
  <NexAxisMaxVelocity><CurrentValue>1000</CurrentValue></NexAxisMaxVelocity>
  <NexAxisMaxJogVelocity><CurrentValue>100</CurrentValue></NexAxisMaxJogVelocity>
  <NexAxisMaxAcceleration><CurrentValue>5000</CurrentValue></NexAxisMaxAcceleration>
  <NexAxisMaxDeceleration><CurrentValue>4000</CurrentValue></NexAxisMaxDeceleration>
  <NexAxisMaxPositiveTorqueLimit><CurrentValue>300.0</CurrentValue></NexAxisMaxPositiveTorqueLimit>
  <NexAxisMaxNegativeTorqueLimit><CurrentValue>250.0</CurrentValue></NexAxisMaxNegativeTorqueLimit>
  <NexAxisSoftwareLimitMode><CurrentValue>NexAxisValidForFeedbackValueImmediateStop</CurrentValue></NexAxisSoftwareLimitMode>
  <NexAxisPositiveSoftwareLimit><CurrentValue>295</CurrentValue></NexAxisPositiveSoftwareLimit>
  <NexAxisNegativeSoftwareLimit><CurrentValue>-19</CurrentValue></NexAxisNegativeSoftwareLimit>
  <NexAxisHomingMode><CurrentValue>OriginPreset</CurrentValue></NexAxisHomingMode>
  <NexAxisHomingVelocity><CurrentValue>10000</CurrentValue></NexAxisHomingVelocity>
  <NexAxisCountMode><CurrentValue>EnumElement1</CurrentValue></NexAxisCountMode>
  <NexAxisEncoderTypes><CurrentValue>NexAxisInc</CurrentValue></NexAxisEncoderTypes>
</AxisSettings>
"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(f"{_PROJ_DIR}/{_PROJ_DIR}.oem", oem)
        zf.writestr(f"{_PROJ_DIR}/{_CTRL_ID}.xml", ctrl_xml)
        if drive_xml is not None:
            zf.writestr(f"{_PROJ_DIR}/{_DRV_ID}.drive", drive_xml)
        if task_xml is not None:
            zf.writestr(f"{_PROJ_DIR}/{_TASK_ID}.xml", task_xml)
        if include_axis:
            zf.writestr(f"{_PROJ_DIR}/{_AXIS_ID}.xml", axis_xml)
        # Dummy CAD payload to verify skip_cad_payloads=True leaves it untouched.
        zf.writestr(f"{_PROJ_DIR}/CAD/mesh.obj", "v 0 0 0\n")
    return path


_FULL_DRIVE_XML = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<driveInformation driveType="Servo" family="R88D-1SN" subfamily="R88D-1SN-ECT" '
    'model="R88D-1SN01L-ECT" firmware="1.2x" />'
)

_FULL_TASK_XML = """<?xml version="1.0" encoding="utf-8"?>
<data>
  <GeneralSettingsData TaskExecutionCondition="1000" ExecutionPriority="4" CycleTimeOverDetection="Warning" TimeOutValue="5000" VariableAccessTimeRatio="3" />
  <Programs>
    <AssociatedProgramData ProgramName="SecondProg" InstanceName="SecondProg" StartupSetting="FALSE" SequenceNumber="2" />
    <AssociatedProgramData ProgramName="FirstProg" InstanceName="FirstProg" StartupSetting="TRUE" SequenceNumber="1" />
  </Programs>
</data>
"""


def test_inspect_hardware_full_archive(tmp_path: Path) -> None:
    archive = _write_synthetic_smc2(
        tmp_path / "bench.smc2",
        drive_xml=_FULL_DRIVE_XML,
        task_xml=_FULL_TASK_XML,
    )
    proj = Project(archive, skip_cad_payloads=True)
    summary = inspect_hardware(proj)

    assert isinstance(summary, HardwareSummary)
    assert summary.project_name == "bench.smc2"
    assert summary.controller == "NJ501-1300"
    assert summary.version == "v1.40.0"

    assert len(summary.tasks) == 1
    task = summary.tasks[0]
    assert isinstance(task, PlcTaskInfo)
    assert task.name == "PrimaryTask"
    assert task.period_us == 1000
    assert task.period_ms == 1.0
    assert task.priority == 4
    assert task.cycle_time_over_detection == "Warning"
    assert task.timeout_us == 5000
    assert task.timeout_ms == 5.0
    assert task.variable_access_time_ratio == "3"
    assert [p["program_name"] for p in task.programs] == ["FirstProg", "SecondProg"]

    assert len(summary.drives) == 3
    by_name = {d.name: d for d in summary.drives}
    e001 = by_name["E001"]
    assert isinstance(e001, ServoDriveInfo)
    assert e001.has_drive_xml is True
    assert e001.drive_type == "Servo"
    assert e001.family == "R88D-1SN"
    assert e001.subfamily == "R88D-1SN-ECT"
    assert e001.model == "R88D-1SN01L-ECT"
    assert e001.firmware == "1.2x"
    assert e001.motor_model is None

    app_mgr = by_name["ApplicationManager0"]
    assert app_mgr.has_drive_xml is False
    assert app_mgr.subtype == "AppMgr"

    assert len(summary.axes) == 1
    ax = summary.axes[0]
    assert ax.name == "MC_AxisY"
    assert ax.soft_limit_neg == "-19"
    assert ax.soft_limit_pos == "295"
    assert ax.encoder_type == "NexAxisInc"

    data = summary.to_dict()
    assert data["controller"] == "NJ501-1300"
    assert data["tasks"][0]["period_ms"] == 1.0
    assert data["drives"][1]["model"] == "R88D-1SN01L-ECT"
    assert data["axes"][0]["name"] == "MC_AxisY"

    report = format_hardware_report(summary)
    assert "PrimaryTask" in report
    assert "1 ms" in report
    assert "R88D-1SN01L-ECT" in report
    assert "MC_AxisY" in report
    assert "-19..295 mm" in report


def test_inspect_hardware_absent_and_malformed_xml(tmp_path: Path) -> None:
    archive_missing = _write_synthetic_smc2(
        tmp_path / "missing.smc2",
        drive_xml=None,
        task_xml=None,
        include_axis=False,
    )
    summary_missing = inspect_hardware(Project(archive_missing, skip_cad_payloads=True))
    assert len(summary_missing.tasks) == 1
    assert summary_missing.tasks[0].period_ms is None
    assert summary_missing.tasks[0].programs == []
    assert len(summary_missing.drives) == 3
    assert all(not d.has_drive_xml for d in summary_missing.drives)
    assert summary_missing.axes == []

    archive_bad = _write_synthetic_smc2(
        tmp_path / "malformed.smc2",
        drive_xml="<driveInformation broken=",
        task_xml="<data><GeneralSettingsData broken=",
    )
    summary_bad = inspect_hardware(Project(archive_bad, skip_cad_payloads=True))
    assert len(summary_bad.tasks) == 1
    assert summary_bad.tasks[0].period_ms is None
    assert len(summary_bad.drives) == 3
    assert all(not d.has_drive_xml for d in summary_bad.drives)


def test_cli_hardware_and_list_axes_verbose(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    archive = _write_synthetic_smc2(
        tmp_path / "cli.smc2",
        drive_xml=_FULL_DRIVE_XML,
        task_xml=_FULL_TASK_XML,
    )

    rc = smc2_main(["hardware", str(archive)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "R88D-1SN01L-ECT" in out
    assert "PrimaryTask" in out
    assert "MC_AxisY" in out

    rc_json = smc2_main(["hardware", str(archive), "--json"])
    assert rc_json == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["controller"] == "NJ501-1300"
    assert parsed["tasks"][0]["period_ms"] == 1.0
    assert any(d["model"] == "R88D-1SN01L-ECT" for d in parsed["drives"])

    rc_axes = smc2_main(["list-axes", str(archive), "--verbose"])
    assert rc_axes == 0
    axes_out = capsys.readouterr().out
    assert "MC_AxisY" in axes_out
    assert "SoftLimits: fb-imm (-19..295 mm)" in axes_out
    assert "Accel/Decel: 5000/4000" in axes_out
    assert "Torque+/−: 300.0/250.0" in axes_out
    assert "Homing: OriginPreset @ 10000" in axes_out
    assert "Count: linear | Encoder: NexAxisInc" in axes_out


def test_inspect_hardware_accurax_g5_controller_ip_and_rack(tmp_path: Path) -> None:
    servo_id = "88888888-8888-8888-8888-888888888888"
    rack_id = "99999999-9999-9999-9999-999999999999"

    oem = f"""<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" id="{_PROJ_DIR}" name="G5Bench">
    <ChildEntities>
      <Entity type="Device" subtype="NJ501" id="{_CTRL_ID}" name="new_Controller_0" />
      <Entity type="Servo" subtype="NexECAT" id="{servo_id}" name="E001_fallback" />
      <Entity type="NexPC21Configuration" subtype="PC21ConfigurationSubstance" id="{rack_id}" name="CPU_Rack" />
    </ChildEntities>
  </Entity>
</sysmac>
"""
    ctrl_xml = """<?xml version="1.0" encoding="utf-8"?>
<Controller>
  <ModelName>NJ301</ModelName>
  <ModelDetail>1100</ModelDetail>
  <MajorVersion>1</MajorVersion>
  <MinorVersion>9</MinorVersion>
  <Revision>0</Revision>
  <CommsRemortIPAddress>192.168.250.1</CommsRemortIPAddress>
</Controller>
"""
    servo_xml = """<?xml version="1.0" encoding="utf-8"?>
<Servo>
  <DeviceName>E001</DeviceName>
  <Model>R88D-KN02H-ECT</Model>
  <Family>R88D-KN</Family>
  <Firmware>2.1x</Firmware>
  <Address Value="1" />
  <Drive>
    <Type Name="Servo" />
  </Drive>
  <ParameterCollection>
    <Parameter Index="0x3000" Value="1" />
    <Parameter Index="0x3001" Value="2" />
    <Parameter Index="0x3002" Value="3" />
  </ParameterCollection>
</Servo>
"""
    rack_xml = """<?xml version="1.0" encoding="utf-8"?>
<Configuration>
  <UnitList>
    <Rack No="0">
      <Slot No="0" UnitType="PowerSupply" MdlNm="NJ-Px3001" />
      <Slot No="1" UnitType="CPU" MdlNm="NJ301-1100" />
      <Slot No="2" UnitType="EndCover" MdlNm="CJ1W-TER01" />
    </Rack>
  </UnitList>
</Configuration>
"""
    archive = tmp_path / "g5_bench.smc2"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(f"{_PROJ_DIR}/{_PROJ_DIR}.oem", oem)
        zf.writestr(f"{_PROJ_DIR}/{_CTRL_ID}.xml", ctrl_xml)
        zf.writestr(f"{_PROJ_DIR}/{servo_id}.xml", servo_xml)
        zf.writestr(f"{_PROJ_DIR}/{rack_id}.xml", rack_xml)
        zf.writestr(f"{_PROJ_DIR}/CAD/mesh.obj", "v 0 0 0\n")

    summary = inspect_hardware(Project(archive, skip_cad_payloads=True))
    assert summary.controller == "NJ301-1100"
    assert summary.version == "v1.9.0"

    by_name = {d.name: d for d in summary.drives}
    assert "new_Controller_0" in by_name
    ctrl = by_name["new_Controller_0"]
    assert ctrl.drive_type == "Controller"
    assert ctrl.model == "NJ301-1100"
    assert ctrl.family == "NJ501"
    assert ctrl.firmware == "v1.9.0"
    assert ctrl.ip_address == "192.168.250.1"
    assert ctrl.has_drive_xml is False

    assert "E001" in by_name
    drv = by_name["E001"]
    assert drv.has_drive_xml is True
    assert drv.drive_type == "Servo"
    assert drv.subtype == "NexECAT"
    assert drv.model == "R88D-KN02H-ECT"
    assert drv.family == "R88D-KN"
    assert drv.firmware == "2.1x"
    assert drv.node_address == "1"
    assert drv.param_count == 3

    assert len(summary.rack_units) == 3
    assert [(u.rack_index, u.slot_index, u.model, u.unit_type) for u in summary.rack_units] == [
        (0, 0, "NJ-Px3001", "PowerSupply"),
        (0, 1, "NJ301-1100", "CPU"),
        (0, 2, "CJ1W-TER01", "EndCover"),
    ]

    data = summary.to_dict()
    assert len(data["rack_units"]) == 3
    assert data["drives"][0]["ip_address"] == "192.168.250.1"
    assert data["drives"][1]["node_address"] == "1"
    assert data["drives"][1]["param_count"] == 3

    report = format_hardware_report(summary)
    assert "R88D-KN02H-ECT" in report
    assert "addr=1" in report
    assert "params=3" in report
    assert "NJ301-1100" in report
    assert "ip=192.168.250.1" in report
    assert "NJ-Px3001" in report
    assert "CJ1W-TER01" in report


def test_deterministic_topology_exports() -> None:
    axis = SimpleNamespace(
        name="Axis 1",
        axis_number=1,
        axis_type="Servo",
        output_device="Servo 1",
        unit="pulse",
        max_velocity="100",
        max_jog_velocity="50",
        max_accel="10",
        max_decel="10",
        soft_limit_neg="-100",
        soft_limit_pos="100",
        homing_mode="Limit",
        count_mode="Linear",
        encoder_type="Incremental",
    )
    summary = HardwareSummary(
        project_name=r"C:\private\demo.smc2",
        controller="NJ301-1100",
        version="1.63",
        var_formats=[],
        ladder_formats=[],
        tasks=[],
        drives=[
            ServoDriveInfo(
                name="Servo 1",
                subtype="NexECAT",
                entity_id="private-id",
                drive_type="Servo",
                family="Accurax G5",
                model="R88D-KN08H-ECT",
                firmware="1.2",
                motor_model="R88M-K75030H-S2",
                node_address="1",
                param_count=42,
            )
        ],
        axes=[axis],
        rack_units=[
            RackUnitInfo(unit_type="End Cover", model="CJ1W-TER01", rack_index=0, slot_index=2),
            RackUnitInfo(unit_type="CPU", model="NJ301-1100", rack_index=0, slot_index=0),
        ],
    )

    json_text = hardware_summary_to_json(summary)
    data = json.loads(json_text)
    assert data["schema_version"] == "1.0"
    assert [unit["slot_index"] for unit in data["rack_units"]] == [0, 2]
    assert data["project_name"] == "demo"
    assert r"C:\private" not in json_text
    assert "private-id" not in json_text

    markdown = hardware_summary_to_markdown(summary)
    assert "# Hardware & Rack Topology" in markdown
    assert "## CPU Rack Units" in markdown
    assert "NJ301-1100" in markdown
    assert "R88D-KN08H-ECT" in markdown
    assert "## Axes" in markdown


def test_empty_topology_markdown() -> None:
    summary = HardwareSummary(
        project_name="empty",
        controller="",
        version="",
        var_formats=[],
        ladder_formats=[],
        tasks=[],
        drives=[],
        axes=[],
        rack_units=[],
    )
    markdown = hardware_summary_to_markdown(summary)
    assert "None" in markdown
    assert "| —" in markdown


def test_controller_fallback_without_xml(tmp_path: Path) -> None:
    oem = f"""<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" id="{_PROJ_DIR}" name="FallbackBench">
    <ChildEntities>
      <Entity type="Device" subtype="NJ501" id="{_CTRL_ID}" name="Controller_0" />
    </ChildEntities>
  </Entity>
</sysmac>
"""
    archive = tmp_path / "no_ctrl_xml.smc2"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(f"{_PROJ_DIR}/{_PROJ_DIR}.oem", oem)

    summary = inspect_hardware(Project(archive, skip_cad_payloads=True))
    assert len(summary.drives) == 1
    ctrl = summary.drives[0]
    assert ctrl.name == "Controller_0"
    assert ctrl.subtype == "NJ501"
    assert ctrl.has_drive_xml is False
    assert ctrl.ip_address == ""
