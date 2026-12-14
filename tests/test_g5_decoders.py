"""Unit and widget tests for g5_decoders.py, HardwareTopologyWidget STO, and 1024x720 Tab 3 layout."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication, QTabWidget

from g5_decoders import (
    decode_cia402_statusword,
    decode_g5_digital_inputs,
    decode_g5_statusword1,
)
from hmi_widgets import HardwareTopologyWidget
from main import SoftHMIController


def _get_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_decode_cia402_statusword_all_states() -> None:
    assert decode_cia402_statusword(0x0000).state_name == "Not Ready to Switch ON"
    assert decode_cia402_statusword(0x0040).state_name == "Switch ON Disabled"
    assert decode_cia402_statusword(0x0021).state_name == "Ready to Switch ON"
    assert decode_cia402_statusword(0x0023).state_name == "Switched ON"
    op = decode_cia402_statusword(0x06A7)
    assert op.state_name == "Operation Enabled"
    assert op.operation_enabled is True
    assert op.warning is True
    assert op.target_reached is True
    assert op.remote is True

    assert decode_cia402_statusword(0x0007).state_name == "Quick Stop Active"
    assert decode_cia402_statusword(0x000F).state_name == "Fault Reaction Active"
    flt = decode_cia402_statusword(0x0008)
    assert flt.state_name == "Fault"
    assert flt.fault is True


def test_decode_g5_statusword1_and_digital_inputs() -> None:
    sw1 = decode_g5_statusword1(0x020F)  # ZPOINT, DEN, ZSP, TLIMT, CMDRDY
    assert sw1.zpoint is True
    assert sw1.den is True
    assert sw1.zsp is True
    assert sw1.tlimt is True
    assert sw1.cmdrdy is True
    assert sw1.vlimt is False
    assert sw1.active_flags() == ["ZPOINT", "DEN", "ZSP", "TLIMT", "CMDRDY"]

    # Safe (SF1=1, SF2=1, BKIR=0 released)
    din_safe = decode_g5_digital_inputs((1 << 27) | (1 << 28) | (1 << 1))
    assert din_safe.pot_in is True
    assert din_safe.not_in is False
    assert din_safe.bkir is False
    assert din_safe.sf1 is True and din_safe.sf2 is True
    assert din_safe.sto_active is False

    # STO Active (SF1=0, SF2=0, EDM=1, BKIR=1 locked)
    din_sto = decode_g5_digital_inputs((1 << 26) | (1 << 29))
    assert din_sto.bkir is True
    assert din_sto.edm is True
    assert din_sto.sto_active is True


def test_hardware_topology_sto_and_1024_diag_bar(tmp_path: Path) -> None:
    app = _get_app()
    topo = HardwareTopologyWidget()
    topo.resize(800, 120)
    topo.update_state(
        conn_state="sim",
        ip_address="192.168.250.1",
        poll_ms=5.0,
        plc_run=True,
        ecat_ok=True,
        drv_main_pwr=True,
        drv_ready=True,
        servo_on=False,
        drive_fault=False,
        axis_error=False,
        error_id=0,
        drv_pot=False,
        drv_not=False,
        busy=False,
        homed=False,
        torque=0.0,
        estop_active=False,
        sto_active=True,
    )
    assert topo._sto_active is True
    topo.grab()

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        tab_main = ctrl.window.findChild(QTabWidget, "tab_main")
        assert tab_main is not None
        tab_main.setCurrentIndex(2)
        app.processEvents()
        assert ctrl.btn_drive_history.width() > 30
        assert ctrl.btn_drive_history.x() + ctrl.btn_drive_history.width() <= ctrl.window.width()
        assert ctrl.lbl_g5_sto_pill.width() > 10
    finally:
        ctrl.shutdown()
