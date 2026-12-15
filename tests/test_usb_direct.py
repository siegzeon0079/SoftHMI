"""Offline unit tests for Phase 13 USB Direct discovery, transport, protocols, CLI, and dialog."""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from usb_discovery import (
    OMRON_VID,
    PID_G5_SERVO,
    PID_NS_HMI,
    PID_SYSMAC_PLC,
    build_omron_device_from_record,
    evaluate_driver_health,
    parse_vid_pid,
)
from usb_transport import (
    MockUsbTransport,
    UsbDirectTransport,
    UsbTimeoutError,
    UsbTransportError,
    create_usb_transport,
)


def test_parse_vid_pid_and_omron_device_classification() -> None:
    assert parse_vid_pid(r"USB\VID_0590&PID_0085\6&1A2B3C&0&1") == (OMRON_VID, PID_G5_SERVO)
    assert parse_vid_pid("invalid_id") is None

    # Non-Omron VID is ignored
    assert build_omron_device_from_record(r"USB\VID_1234&PID_0001\1") is None

    # Accurax G5 Servo (PTUDS7)
    g5 = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001",
        friendly_name="OMRON Servo",
        driver_service="PTUDS7",
        problem_code=0,
    )
    assert g5 is not None
    assert g5.device_kind == "g5_servo"
    assert g5.ready is True

    # SYSMAC PLC (NSX_CUSB) & NS HMI
    plc = build_omron_device_from_record(r"USB\VID_0590&PID_005B\002", driver_service="NSX_CUSB")
    assert plc is not None and plc.device_kind == "sysmac_plc" and plc.ready is True

    hmi = build_omron_device_from_record(r"USB\VID_0590&PID_004E\003", driver_service="NSX_CUSB")
    assert hmi is not None and hmi.pid == PID_NS_HMI and hmi.device_kind == "ns_hmi" and hmi.ready is True

    # Unknown NJ301 PID still classified safely
    unk = build_omron_device_from_record(r"USB\VID_0590&PID_0099\004", driver_service="WinUSB")
    assert unk is not None and unk.device_kind == "omron_usb_unknown" and unk.ready is True

    # Missing or errored driver guidance
    ready_missing, note_missing = evaluate_driver_health(PID_G5_SERVO, "", 0)
    assert ready_missing is False and "CX-Drive G5 USB driver" in note_missing
    ready_err, note_err = evaluate_driver_health(PID_SYSMAC_PLC, "NSX_CUSB", 28)
    assert ready_err is False and "problem code 28" in note_err


def test_usb_transport_factory_and_mock_operations() -> None:
    tr = create_usb_transport("mock", on_transact=lambda req: b"ACK:" + req)
    assert isinstance(tr, MockUsbTransport)
    assert isinstance(tr, UsbDirectTransport)
    assert not tr.is_open()

    with pytest.raises(UsbTransportError):
        tr.write(b"\x01\x02")

    tr.open(r"\\?\usb#vid_0590&pid_0085", timeout=1.5)
    assert tr.is_open()
    assert tr.write(b"\xAA\xBB") == 2
    assert tr.transact(b"PING") == b"ACK:PING"

    tr.inject_timeout = True
    with pytest.raises(UsbTimeoutError):
        tr.read(64)

    tr.close()
    assert not tr.is_open()

    with pytest.raises(ValueError, match="Unknown USB transport backend"):
        create_usb_transport("bad_backend")


def test_g5_usb_direct_protocol_snapshot_and_safety_locks(tmp_path: Path) -> None:
    import struct
    from drive_snapshots import load_drive_snapshot
    from g5_usb_direct import (
        G5_USB_CMD_ALARM_HISTORY,
        G5_USB_CMD_DRIVE_INFO,
        G5_USB_CMD_READ_PARAM,
        G5UsbDirectClient,
        pack_g5_frame,
        unpack_g5_frame,
    )

    frame = pack_g5_frame(0, 0, G5_USB_CMD_DRIVE_INFO, b"\x01\x02")
    assert unpack_g5_frame(frame) == (0, 0, G5_USB_CMD_DRIVE_INFO, b"\x01\x02")
    corrupt = frame[:-1] + bytes((frame[-1] ^ 0xFF,))
    with pytest.raises(UsbTransportError, match="checksum"):
        unpack_g5_frame(corrupt)

    param_store = {
        0x3000: 1,
        0x3002: 2,
        0x3003: 12,
        0x3004: 250,
    }

    def _on_g5_transact(req: bytes) -> bytes:
        node, mode, cmd, data = unpack_g5_frame(req)
        if cmd == G5_USB_CMD_DRIVE_INFO:
            payload = struct.pack("<IIIHH", 0x00000006, 0x00020001, 0x20260001, 0x0237, 0x2707) + b"V2.10\x00"
            return pack_g5_frame(node, mode, cmd, payload)
        if cmd == G5_USB_CMD_READ_PARAM:
            idx, _sub = struct.unpack_from("<HB", data, 0)
            val = param_store.get(idx, 100)
            return pack_g5_frame(node, mode, cmd, struct.pack("<i", val))
        if cmd == G5_USB_CMD_ALARM_HISTORY:
            return pack_g5_frame(node, mode, cmd, struct.pack("<BHH", 2, 0x2707, 0x1600))
        raise AssertionError(f"Unexpected cmd 0x{cmd:02X}")

    tr = MockUsbTransport(on_transact=_on_g5_transact)
    tr.open("mock://g5")
    client = G5UsbDirectClient(tr)

    info = client.read_drive_info()
    assert info.model == "R88D-KN02H-ECT"
    assert info.unit_version == "2.1"
    assert info.active_alarm_code == 0x2707

    snap = client.dump_parameters(["Pn000", "Pn002", "Pn003", "Pn004"])
    assert snap.source == "usb_direct"
    assert snap.parameters["Pn003"] == "12"
    snap_file = tmp_path / "g5_usb.json"
    from drive_snapshots import save_drive_snapshot
    save_drive_snapshot(snap, snap_file)
    reloaded = load_drive_snapshot(snap_file)
    assert reloaded.parameters["Pn004"] == "250"

    hist = client.read_alarm_history()
    assert len(hist) == 2 and hist[0]["code"] == 0x2707

    # Hardware write lock active by default
    with pytest.raises(UsbTransportError, match="Phase 13.6"):
        client.write_parameter("Pn003", 15, servo_on=False)

    # Even when unlocked, Servo-ON attribute B/C/D interlock still blocks
    client_unlocked = G5UsbDirectClient(tr, allow_hardware_writes=True)
    with pytest.raises(UsbTransportError, match="Servo OFF"):
        client_unlocked.write_parameter("Pn000", 1, servo_on=True)


def test_plc_usb_direct_fins_over_usb_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import struct
    from fins_diag import pack_fins_header, unpack_fins_header
    from plc_usb_direct import PlcUsbDirectClient, probe_usb_device
    from tools.usb_direct_tool import run_cli

    def _on_plc_transact(req: bytes) -> bytes:
        hdr = unpack_fins_header(req[:10])
        mrc, src = req[10], req[11]
        rep_hdr = pack_fins_header(hdr["src_node"], hdr["dest_node"], hdr["sid"], icf=0xC0)
        if (mrc, src) == (0x06, 0x01):
            return rep_hdr + bytes((mrc, src, 0, 0)) + struct.pack(">BBHHBBH", 0x01, 0x04, 0, 0, 0, 0, 0)
        if (mrc, src) == (0x07, 0x01):
            return rep_hdr + bytes((mrc, src, 0, 0)) + bytes((0x26, 0x12, 0x15, 0x11, 0x50, 0x00, 0x02))
        if (mrc, src) == (0x01, 0x01):
            return rep_hdr + bytes((mrc, src, 0, 0)) + struct.pack(">HH", 0x1234, 0x5678)
        return rep_hdr + bytes((mrc, src, 0x04, 0x01))

    tr = MockUsbTransport(on_transact=_on_plc_transact)
    tr.open("mock://plc")
    plc = PlcUsbDirectClient(tr)
    st = plc.read_cpu_status()
    assert st.status_name == "RUN" and st.mode_name == "RUN"
    clk = plc.read_clock()
    assert clk.iso_string() == "2026-12-15 11:50:00"
    assert plc.read_memory_words("DM", 100, 2) == [0x1234, 0x5678]

    dev_g5 = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001", driver_service="PTUDS7", interface_path=r"\\?\usb#g5"
    )
    dev_plc = build_omron_device_from_record(
        r"USB\VID_0590&PID_005B\002", driver_service="NSX_CUSB", interface_path=r"\\?\usb#plc"
    )
    assert dev_g5 is not None and dev_plc is not None

    probe_res = probe_usb_device(dev_plc, MockUsbTransport())
    assert probe_res["handle_opened"] is True

    fake_devs = [dev_g5, dev_plc]
    assert run_cli(["scan"], enumerator=lambda: fake_devs) == 0
    assert "g5_servo" in capsys.readouterr().out
    assert run_cli(["driver-check"], enumerator=lambda: fake_devs) == 0
    assert run_cli(["probe", "--backend", "mock"], enumerator=lambda: fake_devs) == 0
    assert (
        run_cli(
            ["plc-status", "--backend", "mock"],
            enumerator=lambda: fake_devs,
            transport_factory=lambda _b: MockUsbTransport(on_transact=_on_plc_transact),
        )
        == 0
    )
    assert "Mode: RUN" in capsys.readouterr().out


def test_usb_direct_dialog_role_gating_1024x720_and_packaging(qapp: Any, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QTabWidget
    from main import SoftHMIController
    from usb_direct_dialog import UsbDirectDialog
    from user_roles import ROLE_ENGINEER, ROLE_OPERATOR

    dev_g5 = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001", driver_service="PTUDS7", interface_path=r"\\?\usb#g5"
    )
    assert dev_g5 is not None
    dlg = UsbDirectDialog(
        enumerator=lambda: [dev_g5],
        transport_factory=lambda _b: MockUsbTransport(),
    )
    assert dlg.tbl_devices.rowCount() == 1
    dlg._on_probe_clicked()
    assert "handle_opened: True" in dlg.txt_output.toPlainText()
    dlg.close()

    # Role gating & 1024x720 Tab 3 toolbar clearance in EN & ES
    ctrl = SoftHMIController(config_path=tmp_path / "cfg.json", save_on_exit=False)
    try:
        ctrl.window.resize(1024, 720)
        ctrl.window.show()
        tab_main = ctrl.window.findChild(QTabWidget, "tab_main")
        if tab_main is not None:
            tab_main.setCurrentIndex(2)
        qapp.processEvents()

        ctrl.set_user_role(ROLE_OPERATOR, persist=False)
        assert ctrl.btn_usb_direct.isEnabled() is False

        ctrl.set_user_role(ROLE_ENGINEER, persist=False)
        assert ctrl.btn_usb_direct.isEnabled() is True

        for lang in ("en", "es"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.btn_usb_direct.isVisible() is True
            assert ctrl.btn_usb_direct.geometry().width() > 0
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()

    spec_text = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    for mod in ("usb_discovery", "usb_transport", "g5_usb_direct", "plc_usb_direct", "usb_direct_dialog"):
        assert f'"{mod}"' in spec_text

    ps1_text = (ROOT_DIR / "scripts" / "package_release.ps1").read_text(encoding="utf-8")
    assert '"usb_direct_tool.py"' in ps1_text
    assert '"usb_discovery.py"' in ps1_text
    assert "Drivers" not in ps1_text
