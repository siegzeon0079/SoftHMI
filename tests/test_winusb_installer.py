"""Offline mocked unit tests for Phase 19 F.6 WinUSB binder & revert helper."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sys
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (ROOT_DIR / "src_usb", ROOT_DIR / "src", ROOT_DIR):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from usb_discovery import (
    OMRON_VID,
    PID_G5_SERVO,
    PID_NJ_PLC_CDC,
    PID_NS_HMI,
    PID_SYSMAC_PLC,
    OmronUsbDevice,
    build_omron_device_from_record,
)
from usb_transport import PyUsbBulkTransport, close_open_pyusb_transports
from winusb_installer import (
    ERROR_CANCELLED,
    WinUsbAllowlistError,
    WinUsbInstallerNotFoundError,
    WinUsbIntegrityError,
    bind_winusb,
    can_revert_driver,
    is_hvci_blocked,
    needs_winusb,
    revert_driver,
    validate_allowlist,
    validate_instance_id,
    verify_wdi_sha256,
)


def _make_dev(
    pid: int = PID_G5_SERVO,
    *,
    vid: int = OMRON_VID,
    driver_service: str = "PTUDS7",
    problem_code: int = 0,
    instance_id: str | None = None,
    friendly_name: str = "OMRON Servo",
) -> OmronUsbDevice:
    if instance_id is None:
        instance_id = rf"USB\VID_{vid:04X}&PID_{pid:04X}\6&1A2B3C&0&1"
    built = build_omron_device_from_record(
        instance_id,
        friendly_name=friendly_name,
        driver_service=driver_service,
        problem_code=problem_code,
    )
    if built is not None:
        return built
    return OmronUsbDevice(
        vid=vid,
        pid=pid,
        device_kind="other",
        friendly_name=friendly_name,
        instance_id=instance_id,
        driver_service=driver_service,
        driver_version="",
        problem_code=problem_code,
        interface_path="",
        ready=False,
        health_note="non-Omron test device",
    )


def test_allowlist_and_instance_id_validation() -> None:
    # Allowed PIDs pass
    for pid in (PID_G5_SERVO, PID_SYSMAC_PLC, PID_NS_HMI):
        dev = _make_dev(pid=pid)
        validate_allowlist(dev)
        assert validate_instance_id(dev.instance_id) == dev.instance_id

    # CDC usbser PID 0x0088 is explicitly excluded
    cdc = _make_dev(pid=PID_NJ_PLC_CDC, driver_service="usbser")
    with pytest.raises(WinUsbAllowlistError, match="0x0088"):
        validate_allowlist(cdc)

    # Non-Omron VID rejected
    foreign = _make_dev(vid=0x1234, pid=PID_G5_SERVO)
    with pytest.raises(WinUsbAllowlistError):
        validate_allowlist(foreign)

    # Unknown Omron PID rejected
    unk = _make_dev(pid=0x0099, driver_service="")
    with pytest.raises(WinUsbAllowlistError):
        validate_allowlist(unk)

    # Injection / malformed instance IDs rejected
    for bad in (
        r"USB\VID_0590&PID_0088\12345",
        r"USB\VID_0590&PID_0085\1234 & calc.exe",
        r"USB\VID_1234&PID_0085\1234",
        "",
    ):
        with pytest.raises(WinUsbAllowlistError):
            validate_instance_id(bad)


def test_needs_winusb_and_revert_logic() -> None:
    # Code 39 / 52 -> needs WinUSB & HVCI-highlighted
    for code in (39, 52):
        d = _make_dev(pid=PID_G5_SERVO, driver_service="PTUDS7", problem_code=code)
        assert needs_winusb(d) is True
        assert is_hvci_blocked(d) is True
        assert can_revert_driver(d) is False

    # Missing driver on allowlisted device -> needs WinUSB, not HVCI-blocked
    d_missing = _make_dev(pid=PID_SYSMAC_PLC, driver_service="", problem_code=0)
    assert needs_winusb(d_missing) is True
    assert is_hvci_blocked(d_missing) is False

    # Already bound to WinUSB -> does not need WinUSB, CAN revert
    d_winusb = _make_dev(pid=PID_G5_SERVO, driver_service="WinUSB", problem_code=0)
    assert needs_winusb(d_winusb) is False
    assert is_hvci_blocked(d_winusb) is False
    assert can_revert_driver(d_winusb) is True

    # Healthy libusbK -> does not need WinUSB, revert disabled (only WINUSB)
    d_libusbk = _make_dev(pid=PID_G5_SERVO, driver_service="libusbK", problem_code=0)
    assert needs_winusb(d_libusbk) is False
    assert can_revert_driver(d_libusbk) is False

    # Healthy PTUDS7 / NSX_CUSB -> does not need WinUSB, cannot revert
    d_ptuds = _make_dev(pid=PID_G5_SERVO, driver_service="PTUDS7", problem_code=0)
    assert needs_winusb(d_ptuds) is False
    assert can_revert_driver(d_ptuds) is False

    # NJ CDC usbser (0x0088) -> NEVER offered WinUSB or revert even with Code 39
    d_cdc = _make_dev(pid=PID_NJ_PLC_CDC, driver_service="usbser", problem_code=39)
    assert needs_winusb(d_cdc) is False
    assert is_hvci_blocked(d_cdc) is False
    assert can_revert_driver(d_cdc) is False


def test_verify_wdi_sha256_checks(tmp_path: Path) -> None:
    fake_exe = tmp_path / "wdi-simple.exe"
    payload = b"MZ-mock-wdi-simple-binary"
    fake_exe.write_bytes(payload)
    good_sha = hashlib.sha256(payload).hexdigest()

    assert verify_wdi_sha256(fake_exe, expected_sha256=good_sha) == good_sha
    assert verify_wdi_sha256(fake_exe, expected_sha256=good_sha.upper()) == good_sha

    with pytest.raises(WinUsbIntegrityError, match="missing or invalid"):
        verify_wdi_sha256(fake_exe, expected_sha256="")

    with pytest.raises(WinUsbIntegrityError, match="SHA-256 mismatch"):
        verify_wdi_sha256(fake_exe, expected_sha256="0" * 64)

    with pytest.raises(WinUsbInstallerNotFoundError):
        verify_wdi_sha256(tmp_path / "nonexistent.exe", expected_sha256=good_sha)


def test_bind_winusb_flows_and_handle_cleanup(tmp_path: Path) -> None:
    fake_exe = tmp_path / "wdi-simple.exe"
    payload = b"MZ-test-wdi"
    fake_exe.write_bytes(payload)
    sha = hashlib.sha256(payload).hexdigest()
    log_path = tmp_path / "winusb_install.log"
    dev = _make_dev(pid=PID_G5_SERVO, driver_service="PTUDS7", problem_code=39)

    closed = {"count": 0}
    calls: list[tuple[str, list[str], float]] = []

    def _ok_runner(exe: str, args: list[str], timeout_s: float) -> tuple[int, bool, bool]:
        calls.append((exe, args, timeout_s))
        return 0, False, False

    def _close_cb() -> int:
        closed["count"] += 1
        return 1

    res = bind_winusb(
        dev,
        wdi_path=fake_exe,
        expected_sha256=sha,
        log_path=log_path,
        runner=_ok_runner,
        close_handles_cb=_close_cb,
    )
    assert res.ok is True
    assert res.cancelled is False
    assert res.exit_code == 0
    assert closed["count"] == 1
    assert len(calls) == 1
    assert calls[0][0] == str(fake_exe)
    assert "0x0590" in calls[0][1]
    assert "0x0085" in calls[0][1]
    assert "-t" in calls[0][1] and "0" in calls[0][1]
    log_txt = log_path.read_text(encoding="utf-8")
    assert "START bind_winusb" in log_txt
    assert "SUCCESS bind_winusb" in log_txt

    # UAC cancel (ERROR_CANCELLED = 1223)
    res_cancel = bind_winusb(
        dev,
        wdi_path=fake_exe,
        expected_sha256=sha,
        log_path=log_path,
        runner=lambda _e, _a, _t: (ERROR_CANCELLED, True, False),
        close_handles_cb=_close_cb,
    )
    assert res_cancel.ok is False
    assert res_cancel.cancelled is True
    assert res_cancel.exit_code == ERROR_CANCELLED

    # Timeout
    res_to = bind_winusb(
        dev,
        wdi_path=fake_exe,
        expected_sha256=sha,
        log_path=log_path,
        timeout_s=5.0,
        runner=lambda _e, _a, _t: (0x102, False, True),
        close_handles_cb=_close_cb,
    )
    assert res_to.ok is False
    assert res_to.timed_out is True
    assert "timed out" in res_to.message

    # Non-zero exit code
    res_err = bind_winusb(
        dev,
        wdi_path=fake_exe,
        expected_sha256=sha,
        log_path=log_path,
        runner=lambda _e, _a, _t: (5, False, False),
        close_handles_cb=_close_cb,
    )
    assert res_err.ok is False
    assert res_err.exit_code == 5


def test_close_open_pyusb_transports_registry() -> None:
    tr = PyUsbBulkTransport()
    tr._dev = object()
    tr._ep_out = object()
    tr._ep_in = object()
    tr._opened_vid = OMRON_VID
    tr._opened_pid = PID_G5_SERVO
    assert tr.is_open() is True
    assert close_open_pyusb_transports(vid=OMRON_VID, pid=PID_SYSMAC_PLC) == 0
    assert tr.is_open() is True
    assert close_open_pyusb_transports(vid=OMRON_VID, pid=PID_G5_SERVO) == 1
    assert tr.is_open() is False


def test_revert_driver_flows(tmp_path: Path) -> None:
    log_path = tmp_path / "winusb_install.log"
    dev = _make_dev(pid=PID_G5_SERVO, driver_service="WinUSB", problem_code=0)
    calls: list[tuple[str, list[str]]] = []

    def _ok_runner(exe: str, args: list[str], _t: float) -> tuple[int, bool, bool]:
        calls.append((exe, args))
        return 0, False, False

    res = revert_driver(dev, log_path=log_path, runner=_ok_runner)
    assert res.ok is True
    assert len(calls) == 1
    assert calls[0][0] == "powershell.exe"
    assert calls[0][1][:3] == ["-NoProfile", "-NonInteractive", "-Command"]
    assert f"'{dev.instance_id}'" in calls[0][1][3]
    assert "/remove-device" in calls[0][1][3] and "/scan-devices" in calls[0][1][3]

    # Single-UAC cancel
    calls.clear()

    def _cancel_runner(exe: str, args: list[str], _t: float) -> tuple[int, bool, bool]:
        calls.append((exe, args))
        return ERROR_CANCELLED, True, False

    res_cancel = revert_driver(dev, log_path=log_path, runner=_cancel_runner)
    assert res_cancel.ok is False
    assert res_cancel.cancelled is True
    assert len(calls) == 1

    # Timeout
    res_to = revert_driver(
        dev,
        log_path=log_path,
        timeout_s=3.0,
        runner=lambda _e, _a, _t: (0x102, False, True),
    )
    assert res_to.ok is False
    assert res_to.timed_out is True

    # Non-zero exit code
    res_err = revert_driver(
        dev,
        log_path=log_path,
        runner=lambda _e, _a, _t: (5, False, False),
    )
    assert res_err.ok is False
    assert res_err.exit_code == 5


def test_cli_bind_and_revert_subcommands(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    tools_dir = ROOT_DIR / "tools"
    if str(tools_dir) not in sys.path:
        sys.path.insert(0, str(tools_dir))
    import usb_direct_tool
    from winusb_installer import WinUsbInstallResult

    g5_blocked = _make_dev(pid=PID_G5_SERVO, driver_service="PTUDS7", problem_code=39)
    g5_winusb = _make_dev(pid=PID_G5_SERVO, driver_service="WinUSB", problem_code=0)
    log_p = tmp_path / "winusb_install.log"

    monkeypatch.setattr(
        usb_direct_tool,
        "bind_winusb",
        lambda *_a, **_kw: WinUsbInstallResult(True, "bind_winusb", 0, False, False, log_p, "OK"),
    )
    rc = usb_direct_tool.run_cli(["bind-winusb"], enumerator=lambda: [g5_blocked])
    assert rc == 0

    monkeypatch.setattr(
        usb_direct_tool,
        "bind_winusb",
        lambda *_a, **_kw: WinUsbInstallResult(False, "bind_winusb", ERROR_CANCELLED, True, False, log_p, "Cancelled"),
    )
    rc_cancel = usb_direct_tool.run_cli(["bind-winusb"], enumerator=lambda: [g5_blocked])
    assert rc_cancel == 2

    monkeypatch.setattr(
        usb_direct_tool,
        "revert_driver",
        lambda *_a, **_kw: WinUsbInstallResult(True, "revert_driver", 0, False, False, log_p, "Reverted"),
    )
    rc_rev = usb_direct_tool.run_cli(["revert-driver"], enumerator=lambda: [g5_winusb])
    assert rc_rev == 0


def test_usb_direct_dialog_winusb_button_states_and_i18n(qapp: Any) -> None:
    from usb_direct_dialog import UsbDirectDialog

    d_code39 = _make_dev(pid=PID_G5_SERVO, driver_service="PTUDS7", problem_code=39)
    d_winusb = _make_dev(pid=PID_SYSMAC_PLC, driver_service="WinUSB", problem_code=0)
    d_cdc = _make_dev(pid=PID_NJ_PLC_CDC, driver_service="usbser", problem_code=39)
    d_healthy = _make_dev(pid=PID_NS_HMI, driver_service="NSX_CUSB", problem_code=0)

    dlg = UsbDirectDialog(
        enumerator=lambda: [d_code39, d_winusb, d_cdc, d_healthy],
        mock_bench=False,
    )
    try:
        # Row 0: Code 39 -> bind enabled & highlighted, revert disabled
        dlg.tbl_devices.selectRow(0)
        qapp.processEvents()
        assert dlg.btn_bind_winusb.isEnabled() is True
        assert "f59e0b" in dlg.btn_bind_winusb.styleSheet()
        assert dlg.btn_revert_driver.isEnabled() is False

        # Row 1: WinUSB -> bind disabled & unhighlighted, revert enabled
        dlg.tbl_devices.selectRow(1)
        qapp.processEvents()
        assert dlg.btn_bind_winusb.isEnabled() is False
        assert dlg.btn_bind_winusb.styleSheet() == ""
        assert dlg.btn_revert_driver.isEnabled() is True

        # Row 2: CDC 0x0088 with Code 39 -> both disabled
        dlg.tbl_devices.selectRow(2)
        qapp.processEvents()
        assert dlg.btn_bind_winusb.isEnabled() is False
        assert dlg.btn_revert_driver.isEnabled() is False

        # Row 3: Healthy NSX_CUSB -> both disabled
        dlg.tbl_devices.selectRow(3)
        qapp.processEvents()
        assert dlg.btn_bind_winusb.isEnabled() is False
        assert dlg.btn_revert_driver.isEnabled() is False

        # Mock bench disables both
        dlg.tbl_devices.selectRow(0)
        dlg.chk_mock_bench.setChecked(True)
        qapp.processEvents()
        assert dlg.btn_bind_winusb.isEnabled() is False
        assert dlg.btn_revert_driver.isEnabled() is False

        # EN/ES live retranslation
        dlg.retranslate("es")
        assert "WinUSB" in dlg.btn_bind_winusb.text()
        assert "Omron" in dlg.btn_revert_driver.text()
    finally:
        dlg.close()


def test_packaging_and_notices_keep_main_exe_usb_free() -> None:
    usb_spec = (ROOT_DIR / "scripts" / "SoftHMI-USB.spec").read_text(encoding="utf-8")
    main_spec = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    notices = (ROOT_DIR / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")

    assert "winusb_installer" in usb_spec
    assert "wdi-simple.exe" in usb_spec
    assert "winusb_installer" not in main_spec
    assert "wdi-simple" not in main_spec
    assert "libwdi" in notices and "LGPLv3" in notices
