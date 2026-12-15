"""Unit and headless UI tests for drive_scanner, PlcWorker drive scan, and DriveScannerDialog."""

from __future__ import annotations

import csv
import os
import sys
import time
import types
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication, QTabWidget

from drive_scanner import build_scan_result, export_scan_results_csv, parse_node_range
from g5_catalog import G5_VENDOR_ID
from main import SoftHMIController
from plc_worker import PlcWorker


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_parse_node_range_and_export(tmp_path: Path) -> None:
    assert parse_node_range("1-4, 10, 2") == [1, 2, 3, 4, 10]
    assert parse_node_range("0, 120") == [1, 99]
    with pytest.raises(ValueError):
        parse_node_range("")
    with pytest.raises(ValueError):
        parse_node_range("abc")

    # DINT-only fallback (empty device_name resolves via 1018:02 product code)
    res_v21 = build_scan_result(
        node_adr=1,
        vendor_id=G5_VENDOR_ID,
        product_code=0x00000006,
        revision=0x00020001,
        serial_number=0x11223344,
        device_name="",
        sw_version="",
        esm_state="OP",
        expected_serial=0x99887766,
    )
    assert res_v21.device_name == "R88D-KN02H-ECT"
    assert res_v21.is_omron_g5 is True
    assert res_v21.serial_mismatch is True
    assert "SERIAL MISMATCH" in res_v21.status_note

    res_v20 = build_scan_result(
        node_adr=2,
        vendor_id=G5_VENDOR_ID,
        product_code=0x00000007,
        revision=0x00020000,
        serial_number=0,
        device_name="R88D-KN04H-ECT",
        sw_version="V2.00",
        esm_state="OP",
    )
    assert res_v20.version_info is not None
    assert res_v20.version_info.unit_version == "2.0"
    assert "No pp/Sysmac" in res_v20.status_note

    res_other = build_scan_result(
        node_adr=5,
        vendor_id=0x00000002,
        product_code=0x00001234,
        revision=0x00010000,
        serial_number=42,
        esm_state="OP",
    )
    assert res_other.is_omron_g5 is False
    assert "Non-G5 Slave" in res_other.status_note

    csv_path = tmp_path / "scan.csv"
    export_scan_results_csv(csv_path, [res_v21, res_v20, res_other])
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0][0] == "Node"
    assert len(rows) == 4
    assert rows[1][1] == "R88D-KN02H-ECT"
    assert rows[1][10] == "Yes"


def test_plc_worker_sim_drive_scan() -> None:
    app = _get_app()
    worker = PlcWorker("192.168.250.1", sim_mode=True)
    assert worker._simulator is not None
    worker._simulator.set_sim_drive_nodes(
        {
            1: {
                "sdo": {
                    (0x1018, 1): G5_VENDOR_ID,
                    (0x1018, 2): 0x00000006,
                    (0x1018, 3): 0x00020001,
                    (0x1018, 4): 0x20260001,
                    (0x1008, 0): "R88D-KN02H-ECT",
                    (0x100A, 0): "V2.10",
                },
                "esm": "OP",
            },
            2: {
                "sdo": {
                    (0x1018, 1): G5_VENDOR_ID,
                    (0x1018, 2): 0x00000007,
                    (0x1018, 3): 0x00020000,
                    (0x1018, 4): 0,
                },
                "esm": "OP",
            },
        }
    )

    progress_events: list[tuple[int, int, int]] = []
    finished_results: list[list] = []
    worker.drive_scan_progress.connect(lambda d, t, n: progress_events.append((d, t, n)))
    worker.drive_scan_finished.connect(lambda res: finished_results.append(res))

    worker.start()
    try:
        worker.enqueue_drive_scan([1, 2, 3])
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and not finished_results:
            app.processEvents()
            time.sleep(0.05)
    finally:
        worker.stop_worker()
        worker.wait(2000)

    assert len(finished_results) == 1
    found = finished_results[0]
    assert [r.node_adr for r in found] == [1, 2]
    assert found[0].device_name == "R88D-KN02H-ECT"
    assert found[0].version_info is not None and found[0].version_info.unit_version == "2.1"
    assert found[1].device_name == "R88D-KN04H-ECT"
    assert found[1].version_info is not None and found[1].version_info.unit_version == "2.0"
    assert progress_events[-1][:2] == (3, 3)


def test_plc_worker_mocked_live_dint_only_drive_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    app = _get_app()

    class _FakeEip:
        def __init__(self) -> None:
            self.tags: dict[str, object] = {
                "mc_en": True,
                "startpg": False,
                "Lock1": False,
                "pwr_Status": False,
                "pwr_homed": False,
                "Pwr_Bsy": False,
                "Pwr_Err": False,
                "Pwr_ErrID": 0,
                "Hm_D": False,
                "Hm_Bsy": False,
                "Hm_Err": False,
                "Hm_ErrID": 0,
                "mv_D": False,
                "mv_Bsy": False,
                "mv_Err": False,
                "mv_ErrID": 0,
                "HMI_Act_Pos": 0.0,
                "HMI_Act_Vel": 0.0,
                "HMI_Act_Torque": 0.0,
                "HMI_Sts_Homed": False,
                "HMI_Sts_Busy": False,
                "HMI_Sts_AxisError": False,
                "HMI_Sts_DriveFault": False,
                "HMI_Sts_ErrorID": 0,
                "HMI_Sts_PLCRun": True,
                "HMI_Sts_ECATOk": True,
                "HMI_Sts_DrvMainPwr": True,
                "HMI_Sts_DrvReady": True,
                "HMI_Sts_DrvPOT": False,
                "HMI_Sts_DrvNOT": False,
                "HMI_Sts_EStop": False,
                "HMI_Sts_WdTrip": False,
                "HMI_Sts_TravelBlocked": False,
                "HMI_SDO_NodeAdr": 1,
                "HMI_SDO_Index": 0,
                "HMI_SDO_SubIndex": 0,
                "HMI_SDO_ReadReq": False,
                "HMI_SDO_Done": False,
                "HMI_SDO_Err": False,
                "HMI_SDO_Data": 0,
            }

        def connect_explicit(self, _ip: str) -> None:
            return None

        def register_session(self) -> None:
            return None

        def update_variable_dictionary(self) -> None:
            return None

        def close_explicit(self) -> None:
            return None

        def read_variable(self, name: str):
            if name not in self.tags:
                raise KeyError(f"Unknown tag {name}")
            return self.tags[name]

        def write_variable(self, name: str, value) -> None:
            self.tags[name] = value
            if name == "HMI_SDO_ReadReq" and value:
                node = int(self.tags["HMI_SDO_NodeAdr"])
                idx = int(self.tags["HMI_SDO_Index"])
                sub = int(self.tags["HMI_SDO_SubIndex"])
                if node == 1 and idx == 0x1018 and sub in (1, 2, 3, 4):
                    vals = {1: G5_VENDOR_ID, 2: 0x00000006, 3: 0x00020001, 4: 0x20260001}
                    self.tags["HMI_SDO_Data"] = vals[sub]
                    self.tags["HMI_SDO_Done"] = True
                    self.tags["HMI_SDO_Err"] = False
                elif node == 1 and idx in (0x1008, 0x100A):
                    # String tag HMI_SDO_StrData is absent, so Done=True triggers fallback cleanly
                    self.tags["HMI_SDO_Done"] = True
                    self.tags["HMI_SDO_Err"] = False
                else:
                    self.tags["HMI_SDO_Done"] = False
                    self.tags["HMI_SDO_Err"] = True
            elif name == "HMI_SDO_ReadReq" and not value:
                self.tags["HMI_SDO_Done"] = False
                self.tags["HMI_SDO_Err"] = False

    fake_eip = _FakeEip()
    fake_mod = types.ModuleType("aphyt")
    fake_eip_mod = types.ModuleType("aphyt.eip")
    fake_omron_mod = types.ModuleType("aphyt.omron")
    fake_omron_mod.n_series = types.SimpleNamespace(NSeries=_FakeEip)
    monkeypatch.setitem(sys.modules, "aphyt", fake_mod)
    monkeypatch.setitem(sys.modules, "aphyt.eip", fake_eip_mod)
    monkeypatch.setitem(sys.modules, "aphyt.omron", fake_omron_mod)
    monkeypatch.setattr("plc_worker.PlcWorker._connect_live", lambda self: setattr(self, "_eip", fake_eip) or True)

    worker = PlcWorker("192.168.250.1", sim_mode=False, connection_backend="aphyt")
    finished_results: list[list] = []
    worker.drive_scan_finished.connect(lambda res: finished_results.append(res))

    worker.start()
    try:
        worker.enqueue_drive_scan([1, 2])
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline and not finished_results:
            app.processEvents()
            time.sleep(0.05)
    finally:
        worker.stop_worker()
        worker.wait(2000)

    assert len(finished_results) == 1
    found = finished_results[0]
    assert len(found) == 1
    assert found[0].node_adr == 1
    assert found[0].device_name == "R88D-KN02H-ECT"
    assert found[0].version_info is not None and found[0].version_info.unit_version == "2.1"


def test_drive_scanner_dialog_bind_and_1024_layout(tmp_path: Path) -> None:
    app = _get_app()
    cfg_path = tmp_path / "cfg.json"
    alarm_path = tmp_path / "alarms.json"
    ctrl = SoftHMIController(save_on_exit=True, config_path=cfg_path, alarm_history_path=alarm_path)
    ctrl.window.resize(1024, 720)
    ctrl.window.show()
    app.processEvents()

    try:
        # Layout check at 1024x720 in Tab 3 Diagnostics
        tab_main = ctrl.window.findChild(QTabWidget, "tab_main")
        assert tab_main is not None
        tab_main.setCurrentIndex(2)
        app.processEvents()
        assert ctrl.btn_scan_drives.width() > 20
        assert ctrl.btn_scan_drives.x() + ctrl.btn_scan_drives.width() <= ctrl.window.width()

        # Connect in simulation mode
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and ctrl._conn_state != "sim":
            app.processEvents()
            time.sleep(0.03)
        assert ctrl._conn_state == "sim"

        # Seed two drives (Node 1 and Node 4)
        assert ctrl.worker is not None and ctrl.worker._simulator is not None
        ctrl.worker._simulator.set_sim_drive_nodes(
            {
                4: {
                    "sdo": {
                        (0x1018, 1): G5_VENDOR_ID,
                        (0x1018, 2): 0x00000006,
                        (0x1018, 3): 0x00020001,
                        (0x1018, 4): 0x20260004,
                        (0x1008, 0): "R88D-KN02H-ECT",
                        (0x100A, 0): "V2.10",
                    },
                    "esm": "OP",
                }
            }
        )

        # Open DriveScannerDialog via button
        ctrl.btn_scan_drives.click()
        app.processEvents()
        dlg = ctrl._drive_scanner_dialog
        assert dlg is not None
        dlg.line_node_range.setText("1-5")
        dlg.btn_start_scan.click()

        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and dlg.tbl_drives.rowCount() == 0:
            app.processEvents()
            time.sleep(0.05)

        assert dlg.tbl_drives.rowCount() == 1
        assert dlg.tbl_drives.item(0, 0).text() == "4"
        assert dlg.tbl_drives.item(0, 1).text() == "R88D-KN02H-ECT"

        # Operator cannot bind; Engineer can bind
        ctrl.set_user_role("operator", persist=False)
        app.processEvents()
        assert dlg.btn_bind_axis.isEnabled() is False
        ctrl.set_user_role("engineer", persist=False)
        app.processEvents()
        assert dlg.btn_bind_axis.isEnabled() is True

        dlg.tbl_drives.selectRow(0)
        dlg.btn_bind_axis.click()
        app.processEvents()

        ax = ctrl._get_active_axis_dict()
        assert ax["ecat_node"] == 4
        assert ax["drive_model"] == "R88D-KN02H-ECT"
        assert "Node 4" in ctrl.lbl_axis_summary.text()

        dlg.close()
    finally:
        ctrl.shutdown()
