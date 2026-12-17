"""Tests for v1.1.0 Multi-Axis Support."""

from __future__ import annotations

import json
import sys
import time
import types
import zipfile
from pathlib import Path

from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from axis_dialog import AxesConfigDialog  # noqa: E402
from axis_manager import default_axis_config, normalize_tag_prefix, resolve_axis_tags  # noqa: E402
from config_manager import ConfigManager  # noqa: E402
from main import SoftHMIController  # noqa: E402
from plc_worker import TAG_PROFILES, MultiAxisSimulator, PlcWorker  # noqa: E402
from smc2_reader import read_smc2  # noqa: E402
from tag_audit_dialog import run_tag_audit  # noqa: E402
from user_roles import ROLE_ENGINEER, ROLE_INSTRUCTOR, ROLE_OPERATOR  # noqa: E402


def _pump(app: QApplication, secs: float = 0.05) -> None:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _wait_until(app: QApplication, pred, timeout_s: float = 3.0, desc: str = "cond") -> None:
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        app.processEvents()
        if pred():
            return
        time.sleep(0.015)
    raise AssertionError(f"Timeout waiting for {desc}")


def _build_two_axis_smc2(path: Path) -> Path:
    sol_xml = """<?xml version="1.0" encoding="utf-8"?>
<Solution><SolutionModel><Project>TwoAxisCell</Project></SolutionModel></Solution>"""
    topo_xml = """<?xml version="1.0" encoding="utf-8"?>
<TopologyInformation>
  <KeyValueOfstringstring><Key>EtherCAT.NodeAddress</Key><Value>2</Value></KeyValueOfstringstring>
  <KeyValueOfstringstring><Key>EtherCAT.NodeAddress</Key><Value>3</Value></KeyValueOfstringstring>
</TopologyInformation>"""
    vars0 = '<VariablesData><Entity EntityName="MC_Axis000" /></VariablesData>'
    vars1 = '<VariablesData><Entity EntityName="MC_Axis001" /></VariablesData>'
    ax0_xml = """<?xml version="1.0" encoding="utf-8"?>
<Axis>
  <NexAxisGeneralSetting>
    <NexAxisAxisNumber><CurrentValue>0</CurrentValue></NexAxisAxisNumber>
    <NexAxisUnitsNumerator><CurrentValue>10000</CurrentValue></NexAxisUnitsNumerator>
    <NexAxisUnitsDenominator><CurrentValue>100</CurrentValue></NexAxisUnitsDenominator>
    <NexAxisUnitsDenominatorValue2><CurrentValue>mm</CurrentValue></NexAxisUnitsDenominatorValue2>
    <NexAxisSoftwareLimitMode><CurrentValue>NexAxisEnabled</CurrentValue></NexAxisSoftwareLimitMode>
    <NexAxisPositiveSoftwareLimit><CurrentValue>250</CurrentValue></NexAxisPositiveSoftwareLimit>
    <NexAxisNegativeSoftwareLimit><CurrentValue>-250</CurrentValue></NexAxisNegativeSoftwareLimit>
  </NexAxisGeneralSetting>
</Axis>"""
    ax1_xml = """<?xml version="1.0" encoding="utf-8"?>
<Axis>
  <NexAxisGeneralSetting>
    <NexAxisAxisNumber><CurrentValue>1</CurrentValue></NexAxisAxisNumber>
    <NexAxisUnitsNumerator><CurrentValue>10000</CurrentValue></NexAxisUnitsNumerator>
    <NexAxisUnitsDenominator><CurrentValue>360</CurrentValue></NexAxisUnitsDenominator>
    <NexAxisUnitsDenominatorValue2><CurrentValue>deg</CurrentValue></NexAxisUnitsDenominatorValue2>
    <NexAxisSoftwareLimitMode><CurrentValue>NexAxisInvalid</CurrentValue></NexAxisSoftwareLimitMode>
  </NexAxisGeneralSetting>
</Axis>"""
    drv0_xml = """<?xml version="1.0" encoding="utf-8"?>
<Servo>
  <Model>R88D-KN02H-ECT</Model>
  <Firmware>2.1x</Firmware>
  <DeviceName>E001</DeviceName>
  <Address Value="2" />
  <ParameterCollection>
    <Parameter Index="Pn000" Value="0" />
    <Parameter Index="Pn100" Value="45" />
  </ParameterCollection>
</Servo>"""
    drv1_xml = """<?xml version="1.0" encoding="utf-8"?>
<Servo>
  <Model>R88D-KN04H-ECT</Model>
  <Firmware>2.2x</Firmware>
  <DeviceName>E002</DeviceName>
  <Address Value="3" />
  <ParameterCollection>
    <Parameter Index="Pn000" Value="1" />
    <Parameter Index="Pn100" Value="80" />
  </ParameterCollection>
</Servo>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Solution.xml", sol_xml)
        zf.writestr("Topology.xml", topo_xml)
        zf.writestr("Axis0_Vars.xml", vars0)
        zf.writestr("Axis1_Vars.xml", vars1)
        zf.writestr("Axis0.xml", ax0_xml)
        zf.writestr("Axis1.xml", ax1_xml)
        zf.writestr("Servo0.xml", drv0_xml)
        zf.writestr("Servo1.xml", drv1_xml)
    return path


def test_resolve_axis_tags_and_prefix_normalization() -> None:
    base = TAG_PROFILES["Test Ladder (Section0)"]
    assert normalize_tag_prefix(" Ax1 ") == "Ax1_"
    assert normalize_tag_prefix("Ax2_") == "Ax2_"
    assert normalize_tag_prefix("") == ""

    ax0 = resolve_axis_tags(base, "")
    assert ax0 == base
    assert len(ax0) == 48

    ax1 = resolve_axis_tags(base, "Ax1")
    assert ax1["cmd_servo_on"] == "HMI_Ax1_Cmd_ServoOn"
    assert ax1["act_pos"] == "HMI_Ax1_Act_Pos"
    assert ax1["sts_servo_on"] == "Ax1_pwr_Status"
    assert ax1["fb_mv_done"] == "Ax1_mv_D"
    # Shared station tags remain unprefixed
    for shared_key in ("heartbeat", "sts_ecat_ok", "sts_wd_trip", "cmd_mc_en", "cmd_start_pg"):
        assert ax1[shared_key] == base[shared_key]


def test_config_manager_legacy_migration_and_multi_axis_roundtrip(tmp_path: Path) -> None:
    cfg_path = tmp_path / "legacy_cfg.json"
    cfg_path.write_text(
        json.dumps(
            {
                "display_unit": "mm",
                "scales_by_unit": {"pls": 1.0, "mm": 100.0, "deg": 27.7778, "rev": 10000.0},
                "pulses_per_rev": 20000.0,
                "distance": 12345.0,
                "operator_lock": {"enabled": True, "pin": "9876"},
            }
        ),
        encoding="utf-8",
    )
    from user_roles import is_pin_hashed, verify_pin

    mgr = ConfigManager(cfg_path)
    loaded = mgr.load()
    assert loaded["operator_lock"]["enabled"] is True
    assert set(loaded["operator_lock"]) == {"enabled", "pin"}
    assert is_pin_hashed(loaded["operator_lock"]["pin"])
    assert verify_pin("9876", loaded["operator_lock"]["pin"])
    assert loaded["active_axis_id"] == "MC_Axis000"
    assert len(loaded["axes"]) == 1
    assert loaded["axes"][0]["display_unit"] == "mm"
    assert loaded["axes"][0]["pulses_per_rev"] == 20000.0
    assert loaded["axes"][0]["distance"] == 12345.0

    ax1 = default_axis_config(1).to_dict()
    ax1["display_unit"] = "deg"
    loaded["axes"].append(ax1)
    loaded["active_axis_id"] = "MC_Axis001"
    mgr.save(loaded)

    reloaded = mgr.load()
    assert len(reloaded["axes"]) == 2
    assert reloaded["active_axis_id"] == "MC_Axis001"
    assert reloaded["axes"][1]["tag_prefix"] == "Ax1_"
    assert reloaded["axes"][1]["display_unit"] == "deg"


def test_multi_axis_simulator_independent_motion_and_shared_estop() -> None:
    base = TAG_PROFILES["Test Ladder (Section0)"]
    sim = MultiAxisSimulator(
        {
            "MC_Axis000": resolve_axis_tags(base, ""),
            "MC_Axis001": resolve_axis_tags(base, "Ax1_"),
        },
        active_axis_id="MC_Axis000",
    )
    # Servo on & start move on Axis 0
    sim.write(sim.t["cmd_servo_on"], True)
    sim.write(sim.t["param_accel"], 200_000.0)
    sim.write(sim.t["param_decel"], 200_000.0)
    sim.write(sim.t["param_target_pos"], 100_000.0)
    sim.write(sim.t["param_target_vel"], 200_000.0)
    sim.write(sim.t["cmd_move_rel"], True)
    sim.step(0.1)

    # Switch to Axis 1, servo on & move in opposite direction while Axis 0 keeps moving
    assert sim.select_axis("MC_Axis001")
    sim.write(sim.t["cmd_servo_on"], True)
    sim.write(sim.t["param_accel"], 200_000.0)
    sim.write(sim.t["param_decel"], 200_000.0)
    sim.write(sim.t["param_target_pos"], -50_000.0)
    sim.write(sim.t["param_target_vel"], 100_000.0)
    sim.write(sim.t["cmd_move_rel"], True)
    for _ in range(10):
        sim.step(0.1)

    summary = sim.read_all_axes_summary()
    assert summary["MC_Axis000"]["pos"] > 10_000.0
    assert summary["MC_Axis001"]["pos"] < -10_000.0

    # Fault on Axis 1 must not fault Axis 0
    sim.inject_fault(0x5430, drive_fault=False)
    sim.step(0.05)
    summary2 = sim.read_all_axes_summary()
    assert summary2["MC_Axis001"]["fault"] is True
    assert summary2["MC_Axis000"]["fault"] is False

    # Shared E-Stop affects all axes
    sim.set_estop(True)
    sim.step(0.05)
    summary3 = sim.read_all_axes_summary()
    assert summary3["MC_Axis000"]["fault"] is True
    assert summary3["MC_Axis001"]["fault"] is True


def test_plc_worker_mocked_aphyt_axis_switch_fifo_and_tag_audit(monkeypatch) -> None:
    writes: list[tuple[str, object]] = []
    reads: list[str] = []

    class FakeEip:
        def __init__(self) -> None:
            self.vars: dict[str, object] = {}
            for pfx in ("", "Ax1_"):
                for k, v in resolve_axis_tags(TAG_PROFILES["Test Ladder (Section0)"], pfx).items():
                    self.vars[v] = False if "cmd_" in k or "sts_" in k or "fb_" in k else 0.0
            self.vars["HMI_Act_Pos"] = 111.0
            self.vars["HMI_Ax1_Act_Pos"] = 222.0

        def connect_explicit(self, ip: str, connection_timeout: float = 3.0) -> None:
            pass

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def user_variable_list(self) -> list[str]:
            return list(self.vars.keys())

        def read_variable(self, name: str):
            reads.append(name)
            return self.vars[name]

        def write_variable(self, name: str, value: object) -> None:
            writes.append((name, value))
            self.vars[name] = value

        def close_explicit(self) -> None:
            pass

    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeEip
    fake_aphyt = types.ModuleType("aphyt")
    fake_aphyt.omron = fake_omron
    monkeypatch.setitem(sys.modules, "aphyt", fake_aphyt)
    monkeypatch.setitem(sys.modules, "aphyt.omron", fake_omron)

    app = QApplication.instance() or QApplication(sys.argv)
    ax0 = default_axis_config(0).to_dict()
    ax1 = default_axis_config(1).to_dict()
    worker = PlcWorker(
        "192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        axes=[ax0, ax1],
        active_axis_id="MC_Axis000",
        connection_backend="aphyt",
    )
    snaps = []
    worker.telemetry_updated.connect(snaps.append)
    worker.start()

    _wait_until(app, lambda: len(snaps) >= 1, timeout_s=2.0, desc="initial MC_Axis000 telemetry")
    assert snaps[-1].axis_id == "MC_Axis000"

    # Immediately switch axis and write cmd_servo_on -> must route to HMI_Ax1_Cmd_ServoOn
    worker.select_axis("MC_Axis001")
    worker.enqueue_write("cmd_servo_on", True)

    _wait_until(
        app,
        lambda: any(s.axis_id == "MC_Axis001" for s in snaps),
        timeout_s=2.0,
        desc="switched MC_Axis001 telemetry",
    )

    worker.stop_worker()
    worker.wait(2000)

    assert ("HMI_Ax1_Cmd_ServoOn", True) in writes
    ax1_snaps = [s for s in snaps if s.axis_id == "MC_Axis001"]
    assert ax1_snaps and ax1_snaps[-1].actual_pos == 222.0

    audit = run_tag_audit(
        "192.168.250.1",
        "Test Ladder (Section0)",
        sim_mode=False,
        tag_prefix="Ax1_",
        connection_backend="aphyt",
    )
    assert audit["ok"] is True
    assert len(audit["present"]) == 48


def test_controller_two_axis_smc2_import_switch_and_dialog(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    smc2_path = _build_two_axis_smc2(tmp_path / "two_axis.smc2")
    summary = read_smc2(smc2_path)
    assert len(summary.axes) == 2
    assert summary.axes[0].axis_name == "MC_Axis000"
    assert summary.axes[1].axis_name == "MC_Axis001"
    assert summary.axes[0].ecat_node == 2
    assert summary.axes[1].ecat_node == 3

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        _wait_until(app, lambda: ctrl.lbl_conn_status.property("status") == "sim", desc="sim connect")

        ctrl.load_smc2_project(smc2_path)
        assert ctrl.cbo_active_axis.count() == 2
        assert ctrl.cbo_display_unit.currentText() == "mm"
        assert abs(ctrl.spin_pulses_per_unit.value() - 100.0) < 1e-3

        # Switch to Axis 1 (deg)
        ctrl.select_axis("MC_Axis001", persist=False)
        _pump(app, 0.25)
        assert ctrl._active_axis_id == "MC_Axis001"
        assert ctrl.cbo_display_unit.currentText() == "deg"
        drv, _ = ctrl._current_drive_info()
        assert drv is not None and drv.node_address == 3 and drv.model == "R88D-KN04H-ECT"

        # Role gating: Operator & Instructor cannot edit axes; Engineer can
        ctrl.set_user_role(ROLE_OPERATOR, persist=False)
        assert not ctrl.btn_manage_axes.isEnabled()
        assert ctrl.cbo_active_axis.isEnabled()
        ctrl.set_user_role(ROLE_INSTRUCTOR, persist=False)
        assert not ctrl.btn_manage_axes.isEnabled()
        ctrl.set_user_role(ROLE_ENGINEER, persist=False)
        assert ctrl.btn_manage_axes.isEnabled()

        # Layout check at 1024x720 with frame_axis_bar visible
        ctrl.window.resize(1024, 720)
        ctrl.show()
        _pump(app, 0.1)
        axis_bar = ctrl.frame_axis_bar
        assert ctrl.btn_manage_axes.x() + ctrl.btn_manage_axes.width() <= axis_bar.width()

        # AxesConfigDialog add/remove round-trip
        dlg = AxesConfigDialog(ctrl._get_axes_list(), ctrl._active_axis_id, parent=ctrl.window)
        assert dlg.tbl_axes.rowCount() == 2
        dlg.btn_add_axis.click()
        assert dlg.tbl_axes.rowCount() == 3
        dlg.btn_remove_axis.click()
        assert dlg.tbl_axes.rowCount() == 2
        dlg._on_accept()
        assert len(dlg.result_axes()) == 2
    finally:
        ctrl.shutdown()


def test_smc2_primary_axis_nonzero_number_remains_unprefixed() -> None:
    from types import SimpleNamespace
    from axis_manager import axis_configs_from_smc2

    ax = SimpleNamespace(
        axis_name="MC_Axis000",
        axis_number=2,
        ecat_node=2,
        unit_label="mm",
        pulses_per_rev=10000.0,
        pulses_per_unit=1.0,
        soft_limit_enabled=False,
        soft_limit_pos=0.0,
        soft_limit_neg=0.0,
    )
    summary = SimpleNamespace(axes=[ax], drives=[])
    configs = axis_configs_from_smc2(summary)
    assert len(configs) == 1
    assert configs[0].axis_id == "MC_Axis000"
    assert configs[0].tag_prefix == ""
