"""Tests for .smc2 auto-import (smc2_reader), DriveParamsDialog, and CoE SDO readback."""

from __future__ import annotations

import csv
import os
import sys
import time
import types
import zipfile
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from main import SoftHMIController
from plc_worker import PlcWorker
from smc2_reader import lookup_g5_param, pn_to_coe, read_smc2


def _make_synthetic_smc2(path: Path) -> Path:
    sol_xml = '<?xml version="1.0" encoding="utf-8"?><data><SolutionModel><Project>DemoProj</Project></SolutionModel></data>'
    ctrl_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data>'
        "<ControllerId>1111</ControllerId><MajorVersion>1</MajorVersion><MinorVersion>10</MinorVersion>"
        "<Revision>0</Revision><ModelName>NJ301</ModelName><ModelDetail>1200</ModelDetail></data>"
    )
    ip_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><NexCpuEipTcpIp>'
        "<NexCpuEipTcpIpIPAddressSettingIPAddress><CurrentValue>192.168.250.55</CurrentValue></NexCpuEipTcpIpIPAddressSettingIPAddress>"
        "<NexCpuEipTcpIpIPAddressSettingSubnetMask><CurrentValue>255.255.255.0</CurrentValue></NexCpuEipTcpIpIPAddressSettingSubnetMask>"
        "</NexCpuEipTcpIp></data>"
    )
    axis_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><NexAxisGeneralSetting>'
        "<NexAxisAxisNumber><CurrentValue>0</CurrentValue></NexAxisAxisNumber>"
        "<NexAxisUnitsNumerator><CurrentValue>20000</CurrentValue></NexAxisUnitsNumerator>"
        "<NexAxisUnitsDenominator><CurrentValue>5</CurrentValue></NexAxisUnitsDenominator>"
        "<NexAxisUnitsDenominatorValue2><CurrentValue>mm/rev</CurrentValue></NexAxisUnitsDenominatorValue2>"
        "<NexAxisSoftwareLimitMode><CurrentValue>NexAxisValid</CurrentValue></NexAxisSoftwareLimitMode>"
        "<NexAxisPositiveSoftwareLimit><CurrentValue>1000</CurrentValue></NexAxisPositiveSoftwareLimit>"
        "<NexAxisNegativeSoftwareLimit><CurrentValue>-1000</CurrentValue></NexAxisNegativeSoftwareLimit>"
        "<NexAxisHomingMode><CurrentValue>OriginPreset</CurrentValue></NexAxisHomingMode>"
        "</NexAxisGeneralSetting></data>"
    )
    servo_xml = (
        "<Servo><Model>R88D-KN04H-ECT</Model><Family>R88D-KN</Family><Firmware>2.2x</Firmware>"
        '<DeviceName>E002</DeviceName><Address Value="3" />'
        "<ParameterCollection>"
        '<Parameter Index="Pn100" Value="45" />'
        '<Parameter Index="Pn730" Value="250" />'
        "</ParameterCollection></Servo>"
    )
    topo_xml = (
        '<TopologyInformation xmlns:a="http://schemas.microsoft.com/2003/10/Serialization/Arrays">'
        "<KeyValuePairs><a:KeyValueOfstringstring><a:Key>EtherCAT.NodeAddress</a:Key><a:Value>3</a:Value></a:KeyValueOfstringstring></KeyValuePairs>"
        "</TopologyInformation>"
    )
    vars_xml = (
        '<?xml version="1.0" encoding="utf-8"?><data><VariableGroup Name="VAR_GLOBAL">'
        '<Variable DataTypeName="BOOL" Name="mc_en" NetworkPublication="PublicationOnly" IsControllerVariable="false" Group="VAR_GLOBAL" />'
        '<Variable DataTypeName="BOOL" Name="HMI_Cmd_ServoOn" NetworkPublication="PublicationOnly" IsControllerVariable="false" Group="VAR_GLOBAL" />'
        "</VariableGroup></data>"
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("sol/sol.xml", sol_xml)
        zf.writestr("sol/ctrl.xml", ctrl_xml)
        zf.writestr("sol/ip.xml", ip_xml)
        zf.writestr("sol/axis.xml", axis_xml)
        zf.writestr("sol/servo.xml", servo_xml)
        zf.writestr("sol/topo.xml", topo_xml)
        zf.writestr("sol/vars.xml", vars_xml)
    return path


def test_pn_to_coe_and_catalog() -> None:
    assert pn_to_coe("Pn000") == (0x3000, 0)
    assert pn_to_coe("Pn100") == (0x3100, 0)
    assert pn_to_coe("Pn400.2") == (0x3400, 2)
    assert pn_to_coe("Pn014") == (0x3014, 0)
    assert pn_to_coe("Pn312") == (0x3312, 0)
    assert pn_to_coe("Pn410") == (0x3410, 0)
    assert pn_to_coe("Pn739") == (0x3739, 0)
    assert pn_to_coe("invalid") is None
    desc, unit, cat = lookup_g5_param("Pn100")
    assert "Position" in desc and cat == "Gain"
    desc_sub, _, _ = lookup_g5_param("Pn400.2")
    assert "sub 2" in desc_sub


_REAL_SMC2 = os.environ.get("SOFTHMI_REAL_SMC2", "").strip()
_REAL_SYNCED_SMC2 = os.environ.get("SOFTHMI_REAL_SYNCED_SMC2", "").strip()


@pytest.mark.skipif(not _REAL_SMC2 or not Path(_REAL_SMC2).is_file(), reason="SOFTHMI_REAL_SMC2 not set")
def test_read_real_smc2_if_present() -> None:
    s = read_smc2(Path(_REAL_SMC2))
    assert s.controller.model == "NJ301-1100"
    assert s.controller.ip_address == "192.168.250.1"
    assert len(s.drives) == 1
    assert s.drives[0].model == "R88D-KN02H-ECT"
    assert s.drives[0].node_address == 2
    assert len(s.drives[0].parameters) == 44
    assert len(s.axes) == 1
    assert s.axes[0].pulses_per_rev == 10_000.0
    assert s.axes[0].pulses_per_unit == 1.0
    assert s.profile_matches["Test Ladder (Section0)"].published_matched == 0

    if _REAL_SYNCED_SMC2 and Path(_REAL_SYNCED_SMC2).is_file():
        s2 = read_smc2(Path(_REAL_SYNCED_SMC2))
        m = s2.profile_matches["Test Ladder (Section0)"]
        assert m.published_matched == m.total == 48


def test_read_synthetic_smc2_and_apply_to_controller(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    del app
    smc2_path = _make_synthetic_smc2(tmp_path / "demo.smc2")
    cfg_path = tmp_path / "cfg.json"
    ctrl = SoftHMIController(save_on_exit=False, config_path=cfg_path)
    try:
        summary = ctrl.load_smc2_project(smc2_path)
        assert summary.controller.ip_address == "192.168.250.55"
        assert ctrl.line_plc_ip.text() == "192.168.250.55"
        assert ctrl._scaler.unit == "mm"
        assert ctrl._scaler.pulses_per_rev == 20_000.0
        assert ctrl._scaler.effective_scale == 4_000.0
        assert ctrl._travel_limit_pls == 4_000_000.0
        assert "NJ301-1200" in ctrl.hw_topology._plc_label
        assert "R88D-KN04H-ECT" in ctrl.hw_topology._drive_label
        assert ctrl._config["smc2_project"]["pn_params"]["Pn100"] == "45"
    finally:
        ctrl.shutdown()


def test_drive_params_dialog_live_read_match_and_mismatch_in_sim(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    smc2_path = _make_synthetic_smc2(tmp_path / "demo.smc2")
    ctrl = SoftHMIController(save_on_exit=False, config_path=tmp_path / "cfg.json")
    try:
        ctrl.load_smc2_project(smc2_path)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and ctrl._conn_state != "sim":
            app.processEvents()
            time.sleep(0.02)
        assert ctrl._conn_state == "sim"

        ctrl._on_drive_params_clicked()
        dlg = ctrl._drive_params_dialog
        assert dlg is not None
        dlg.read_live_requested()

        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and dlg._live_done < dlg._live_total:
            app.processEvents()
            time.sleep(0.02)
        assert dlg._live_done == dlg._live_total
        assert dlg._live_mismatches == 0

        # Mutate simulated Pn100 (0x3100:0) so it mismatches Project=45
        ctrl.worker.seed_sim_sdo({(0x3100, 0): 99})
        dlg.read_live_requested()
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and dlg._live_done < dlg._live_total:
            app.processEvents()
            time.sleep(0.02)

        assert dlg._live_mismatches == 1
        r_100 = dlg._row_by_key["Pn100"]
        r_730 = dlg._row_by_key["Pn730"]
        assert dlg.tbl_params.item(r_100, dlg.COL_STATUS).text() == "MISMATCH"
        assert dlg.tbl_params.item(r_730, dlg.COL_STATUS).text() == "MATCH"

        csv_out = tmp_path / "params.csv"
        dlg.export_csv(csv_out)
        with csv_out.open("r", encoding="utf-8") as fh:
            rows = list(csv.reader(fh))
        assert any(r[0] == "Pn100" and r[6] == "MISMATCH" for r in rows)
        assert any(r[0] == "Pn730" and r[6] == "MATCH" for r in rows)
    finally:
        ctrl.shutdown()


def test_live_sdo_mailbox_with_mocked_aphyt() -> None:
    plc_mem: dict[str, object] = {
        "HMI_Act_Pos": 0.0,
        "HMI_Act_Vel": 0.0,
        "HMI_Act_Torque": 0.0,
        "pwr_Status": False,
        "pwr_homed": False,
        "HMI_Sts_Busy": False,
        "HMI_Sts_AxisError": False,
        "HMI_Sts_DriveFault": False,
        "HMI_Sts_ErrorID": 0,
        "HMI_SDO_NodeAdr": 1,
        "HMI_SDO_Index": 0,
        "HMI_SDO_SubIndex": 0,
        "HMI_SDO_ReadReq": False,
        "HMI_SDO_Done": False,
        "HMI_SDO_Err": False,
        "HMI_SDO_Data": 0,
    }
    state = {"drop_sdo": False}

    class FakeNSeries:
        def connect_explicit(self, host: str, connection_timeout: float | None = None) -> None:
            pass

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def read_variable(self, name: str):
            return plc_mem[name]

        def write_variable(self, name: str, value) -> None:
            if state["drop_sdo"] and name.startswith("HMI_SDO_"):
                raise KeyError(f"Missing {name}")
            plc_mem[name] = value
            if name == "HMI_SDO_ReadReq" and value is True:
                plc_mem["HMI_SDO_Done"] = True
                plc_mem["HMI_SDO_Err"] = False
                plc_mem["HMI_SDO_Data"] = 42
            elif name == "HMI_SDO_ReadReq" and value is False:
                plc_mem["HMI_SDO_Done"] = False

        def close_explicit(self) -> None:
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeNSeries
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron

    app = QApplication.instance() or QApplication(sys.argv)
    results: list[dict] = []
    worker = PlcWorker(
        ip_address="192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.sdo_read_completed.connect(results.append)
    try:
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and worker._eip is None:
            app.processEvents()
            time.sleep(0.02)

        worker.enqueue_sdo_reads(2, [{"key": "Pn100", "index": 0x3100, "subindex": 0}])
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not results:
            app.processEvents()
            time.sleep(0.02)
        assert len(results) == 1
        assert results[0]["ok"] is True
        assert results[0]["value"] == 42

        # Missing SDO tags fail gracefully
        results.clear()
        state["drop_sdo"] = True
        worker.enqueue_sdo_reads(2, [{"key": "Pn101", "index": 0x3101, "subindex": 0}])
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and not results:
            app.processEvents()
            time.sleep(0.02)
        assert len(results) == 1
        assert results[0]["ok"] is False
        assert "HMI_SDO_*" in results[0]["error"]
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)


def test_read_smc2_rejects_oversized_entry_and_cumulative_total(tmp_path: Path) -> None:
    """C.5: Enforce 25 MB per-entry and 100 MB cumulative uncompressed XML caps."""
    import zipfile

    from smc2_reader import Smc2ReadError, read_smc2

    # 1. Single XML entry > 25 MB
    big_entry = tmp_path / "oversized_entry.smc2"
    with zipfile.ZipFile(big_entry, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("huge.xml", b"<root>" + (b"A" * (26 * 1024 * 1024)) + b"</root>")
    with pytest.raises(Smc2ReadError, match="25 MB"):
        read_smc2(big_entry)

    # 2. Cumulative XML total > 100 MB (each entry < 25 MB)
    big_total = tmp_path / "oversized_total.smc2"
    chunk = b"<root>" + (b"B" * (21 * 1024 * 1024)) + b"</root>"
    with zipfile.ZipFile(big_total, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx in range(5):
            zf.writestr(f"part_{idx}.xml", chunk)
    with pytest.raises(Smc2ReadError, match="100 MB"):
        read_smc2(big_total)
