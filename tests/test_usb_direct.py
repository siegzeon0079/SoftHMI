"""Offline unit tests for Phase 13 USB Direct discovery, transport, protocols, CLI, and dialog."""

from __future__ import annotations

import os
from pathlib import Path
import sys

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
    assert ready_missing is False and "Drivers/G5-Series" in note_missing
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
