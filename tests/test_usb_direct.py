"""Offline unit tests for Phase 13 USB Direct discovery, transport, protocols, CLI, and dialog."""

from __future__ import annotations

import os
import sys
from pathlib import Path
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

    # SYSMAC PLC (NSX_CUSB & NJ/NX USB CDC) & NS HMI
    plc = build_omron_device_from_record(r"USB\VID_0590&PID_005B\002", driver_service="NSX_CUSB")
    assert plc is not None and plc.device_kind == "sysmac_plc" and plc.ready is True

    nj_cdc = build_omron_device_from_record(
        r"USB\VID_0590&PID_0088\5&361D03EF&0&11",
        friendly_name="Dispositivo serie USB (COM9)",
        driver_service="usbser",
    )
    assert nj_cdc is not None and nj_cdc.device_kind == "sysmac_plc" and nj_cdc.ready is True
    assert nj_cdc.interface_path == r"\\.\COM9"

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

    from g5_usb_direct import (
        G5_USB_CMD_ALARM_HISTORY,
        G5_USB_CMD_DRIVE_INFO,
        G5_USB_CMD_READ_PARAM,
        G5UsbDirectClient,
        pack_g5_frame,
        unpack_g5_frame,
    )

    from drive_snapshots import load_drive_snapshot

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
    with pytest.raises(UsbTransportError, match="Gate B"):
        client.write_parameter("Pn003", 15, servo_on=False)

    # Even when unlocked, Servo-ON attribute B/C/D interlock still blocks
    client_unlocked = G5UsbDirectClient(tr, allow_hardware_writes=True)
    with pytest.raises(UsbTransportError, match="Servo OFF"):
        client_unlocked.write_parameter("Pn000", 1, servo_on=True)


def test_plc_usb_direct_fins_over_usb_and_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import struct

    from plc_usb_direct import PlcUsbDirectClient, probe_usb_device

    from fins_diag import pack_fins_header, unpack_fins_header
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


def test_usb_direct_dialog_role_gating_1024x720_and_packaging(
    qapp: Any, wait_until: Any, tmp_path: Path
) -> None:
    from PySide6.QtWidgets import QTabWidget
    from usb_direct_dialog import UsbDirectDialog

    from main import SoftHMIController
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
    assert wait_until(lambda: "handle_opened: True" in dlg.txt_output.toPlainText())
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
        assert not hasattr(ctrl, "btn_usb_direct")
        assert not hasattr(ctrl, "_usb_direct_dialog")

        ctrl.set_user_role(ROLE_ENGINEER, persist=False)
        assert ctrl.btn_fins_diag.isEnabled() is True

        for lang in ("en", "es"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.btn_fins_diag.isVisible() is True
            assert ctrl.btn_fins_diag.geometry().width() > 0
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()

    usb_spec_text = (ROOT_DIR / "scripts" / "SoftHMI-USB.spec").read_text(encoding="utf-8")
    assert "src_usb" in usb_spec_text
    for mod in ("usb_discovery", "usb_transport", "g5_usb_direct", "plc_usb_direct", "usb_direct_dialog"):
        assert f'"{mod}"' in usb_spec_text
        assert (ROOT_DIR / "src_usb" / f"{mod}.py").is_file()
        assert not (ROOT_DIR / "src" / f"{mod}.py").exists()
    main_spec_text = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    for mod in ("usb_discovery", "usb_transport", "g5_usb_direct", "plc_usb_direct", "usb_direct_dialog"):
        assert f'"{mod}"' not in main_spec_text

    ps1_text = (ROOT_DIR / "scripts" / "package_release.ps1").read_text(encoding="utf-8")
    assert '"usb_direct_tool.py"' in ps1_text
    assert '"usb_discovery.py"' in ps1_text
    assert "$UsbBench" in ps1_text
    assert "Drivers" not in ps1_text


def test_g5_usb_disable_cn1_preset_backup_guards_restore_and_cli(tmp_path: Path, qapp: Any) -> None:
    import struct

    from g5_usb_direct import (
        G5_USB_CMD_DRIVE_INFO,
        G5_USB_CMD_READ_PARAM,
        G5_USB_CMD_WRITE_PARAM,
        G5UsbDirectClient,
        pack_g5_frame,
        unpack_g5_frame,
    )
    from usb_direct_dialog import UsbDirectDialog

    from g5_catalog import lookup_coe_object, validate_sdo_write
    from tools.usb_direct_tool import run_cli

    # 1. Catalog entries 3401h-3407h, 3410h, 6065h & Servo-ON attribute C blocking
    for idx in (0x3401, 0x3407, 0x3410, 0x6065):
        assert lookup_coe_object(idx, 0) is not None
    ok_on, _ = validate_sdo_write(0x3401, 0, 0, servo_on=True)
    assert ok_on is False
    ok_off, _ = validate_sdo_write(0x3410, 0, 0, servo_on=False)
    assert ok_off is True

    mem: dict[tuple[int, int], int] = {
        (0x3504, 0): 0,
        (0x3400, 0): 0x94,
        (0x3401, 0): 0x81,
        (0x3402, 0): 0x82,
        (0x3403, 0): 0x22,
        (0x3404, 0): 0x28,
        (0x3405, 0): 0x21,
        (0x3406, 0): 0x20,
        (0x3407, 0): 0x2E,
        (0x3410, 0): 0x03,
        (0x6065, 0): 100_000,
    }
    writes_log: list[tuple[int, int, int]] = []
    sim_statusword = 0x0250  # Servo OFF

    def _on_tx(req: bytes) -> bytes:
        node_id, mode, cmd, data = unpack_g5_frame(req)
        if cmd == G5_USB_CMD_DRIVE_INFO:
            payload = struct.pack("<IIIHH", 0x00000006, 0x00020001, 0x12345678, sim_statusword, 0) + b"V2.10\x00"
            return pack_g5_frame(node_id, mode, cmd, payload)
        if cmd == G5_USB_CMD_READ_PARAM:
            idx, sub = struct.unpack_from("<HB", data, 0)
            return pack_g5_frame(node_id, mode, cmd, struct.pack("<i", mem.get((idx, sub), 0)))
        if cmd == G5_USB_CMD_WRITE_PARAM:
            idx, sub, val = struct.unpack_from("<HBI", data, 0)
            mem[(idx, sub)] = val
            writes_log.append((idx, sub, val))
            return pack_g5_frame(node_id, mode, cmd, b"\x00")
        return pack_g5_frame(node_id, mode, cmd, b"")

    tr = MockUsbTransport(on_transact=_on_tx)
    tr.open("mock://g5")

    # 2. Dry-run creates backup JSON without issuing writes
    backup_file = tmp_path / "cn1_backup.json"
    locked_client = G5UsbDirectClient(tr, allow_hardware_writes=False)
    dry_res = locked_client.apply_no_cn1_preset(widen_following_error=True, backup_path=backup_file, dry_run=True)
    assert dry_res["applied"] is False and dry_res["dry_run"] is True
    assert backup_file.is_file()
    assert len(writes_log) == 0
    assert len(dry_res["planned_writes"]) == 13

    # 3. Refused when allow_hardware_writes=False or Servo ON
    with pytest.raises(UsbTransportError, match="Gate B"):
        locked_client.apply_no_cn1_preset(dry_run=False)

    unlocked_client = G5UsbDirectClient(tr, allow_hardware_writes=True)
    sim_statusword = 0x0237  # bit 2 = Operation Enabled (Servo ON)
    with pytest.raises(UsbTransportError, match="Servo OFF"):
        unlocked_client.apply_no_cn1_preset(dry_run=False)
    sim_statusword = 0x0250

    # 4. Unlocked Servo-OFF write applies all 13 entries and restore_snapshot restores originals
    res = unlocked_client.apply_no_cn1_preset(widen_following_error=True, backup_path=backup_file, dry_run=False)
    assert res["applied"] is True and len(res["written"]) == 13
    assert mem[(0x3504, 0)] == 1
    assert mem[(0x3400, 0)] == 0 and mem[(0x3407, 0)] == 0 and mem[(0x3410, 0)] == 0
    assert mem[(0x6065, 0)] == 2_097_152

    restored = unlocked_client.restore_snapshot(res["backup_snapshot"], save_eeprom=True)
    assert "3400:00" in restored
    assert mem[(0x3400, 0)] == 0x94 and mem[(0x3410, 0)] == 0x03 and mem[(0x6065, 0)] == 100_000

    # 5. CLI dry-run + --apply-writes + --unlock-hardware-writes
    g5_dev = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001",
        driver_service="PTUDS7",
        interface_path=r"\\?\usb#vid_0590&pid_0085",
    )
    assert g5_dev is not None
    cli_backup = tmp_path / "cli_backup.json"
    assert (
        run_cli(
            [
                "g5-disable-cn1",
                "--backend",
                "mock",
                "--widen-following-error",
                "--backup",
                str(cli_backup),
                "--apply-writes",
                "--unlock-hardware-writes",
            ],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: MockUsbTransport(on_transact=_on_tx),
        )
        == 0
    )
    assert cli_backup.is_file()

    # 5b. CLI g5-restore dry-run + --apply-writes + --unlock-hardware-writes
    assert (
        run_cli(
            [
                "g5-restore",
                "--backend",
                "mock",
                "--input",
                str(cli_backup),
            ],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: MockUsbTransport(on_transact=_on_tx),
        )
        == 0
    )
    assert (
        run_cli(
            [
                "g5-restore",
                "--backend",
                "mock",
                "--input",
                str(cli_backup),
                "--apply-writes",
                "--unlock-hardware-writes",
            ],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: MockUsbTransport(on_transact=_on_tx),
        )
        == 0
    )

    # 6. Dialog widgets + release workflow presence
    dlg = UsbDirectDialog(enumerator=lambda: [g5_dev], transport_factory=lambda _b: MockUsbTransport(on_transact=_on_tx))
    assert dlg.btn_disable_cn1 is not None
    assert dlg.btn_restore_snapshot is not None
    assert dlg.chk_widen_fe is not None
    dlg.close()
    assert (ROOT_DIR / ".github" / "workflows" / "release.yml").is_file()


def test_usb_direct_dialog_async_progress_and_cancel(
    qapp: Any, wait_until: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import struct
    import threading

    from g5_usb_direct import (
        G5_USB_CMD_DRIVE_INFO,
        G5_USB_CMD_READ_PARAM,
        pack_g5_frame,
        unpack_g5_frame,
    )
    from PySide6.QtWidgets import QFileDialog
    from usb_direct_dialog import UsbDirectDialog

    from i18n import t

    dev_g5 = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001", driver_service="PTUDS7", interface_path=r"\\?\usb#g5"
    )
    assert dev_g5 is not None

    first_read_started = threading.Event()
    release_reads = threading.Event()

    def _fast_tx(req: bytes) -> bytes:
        node, mode, cmd, data = unpack_g5_frame(req)
        if cmd == G5_USB_CMD_DRIVE_INFO:
            payload = struct.pack("<IIIHH", 0x00000006, 0x00020001, 0x20260001, 0x0250, 0) + b"V2.10\x00"
            return pack_g5_frame(node, mode, cmd, payload)
        if cmd == G5_USB_CMD_READ_PARAM:
            idx, _sub = struct.unpack_from("<HB", data, 0)
            return pack_g5_frame(node, mode, cmd, struct.pack("<i", idx & 0xFF))
        return pack_g5_frame(node, mode, cmd, b"\x00")

    def _slow_tx(req: bytes) -> bytes:
        node, mode, cmd, data = unpack_g5_frame(req)
        if cmd == G5_USB_CMD_READ_PARAM:
            first_read_started.set()
            release_reads.wait(timeout=1.5)
        return _fast_tx(req)

    # 1. Async G5 dump emits g5_snapshot_captured and updates txt_output
    saved_file = tmp_path / "async_dump.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(saved_file), "JSON"))
    dlg = UsbDirectDialog(
        enumerator=lambda: [dev_g5],
        transport_factory=lambda _b: MockUsbTransport(on_transact=_fast_tx),
    )
    captured: list[Any] = []
    dlg.g5_snapshot_captured.connect(captured.append)
    dlg._on_g5_dump_clicked()
    assert wait_until(lambda: len(captured) == 1 and dlg._worker is None)
    assert saved_file.is_file()
    assert "Captured" in dlg.txt_output.toPlainText()
    assert dlg.btn_cancel_op.isEnabled() is False
    dlg.close()

    # 2. Slow G5 dump can be cancelled cleanly via btn_cancel_op
    dlg2 = UsbDirectDialog(
        enumerator=lambda: [dev_g5],
        transport_factory=lambda _b: MockUsbTransport(on_transact=_slow_tx),
    )
    dlg2._on_g5_dump_clicked()
    assert dlg2.btn_cancel_op.isEnabled() is True
    assert wait_until(first_read_started.is_set)
    dlg2.btn_cancel_op.click()
    release_reads.set()
    assert wait_until(lambda: dlg2._worker is None)
    assert t("dlg.usb_direct.op_cancelled") in dlg2.txt_output.toPlainText()
    dlg2.close()


def test_usb_direct_dialog_hotplug_auto_refresh(qapp: Any, wait_until: Any) -> None:
    from usb_direct_dialog import UsbDirectDialog

    dev_g5 = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001", driver_service="PTUDS7", interface_path=r"\\?\usb#g5"
    )
    dev_plc = build_omron_device_from_record(
        r"USB\VID_0590&PID_005B\002", driver_service="NSX_CUSB", interface_path=r"\\?\usb#plc"
    )
    assert dev_g5 is not None and dev_plc is not None

    attached: list[Any] = []
    dlg = UsbDirectDialog(
        enumerator=lambda: list(attached),
        transport_factory=lambda _b: MockUsbTransport(),
        hotplug_interval_ms=30,
    )
    try:
        dlg.show()
        assert dlg.tbl_devices.rowCount() == 0

        # Plugging G5 device updates table automatically
        attached.append(dev_g5)
        assert wait_until(lambda: dlg.tbl_devices.rowCount() == 1)
        assert "1 detected" in dlg.lbl_op_status.text()

        # Plugging second device & selecting row 1 preserves selection and custom txt_output on unchanged ticks
        attached.append(dev_plc)
        assert wait_until(lambda: dlg.tbl_devices.rowCount() == 2)
        dlg.tbl_devices.selectRow(1)
        dlg.txt_output.setPlainText("keep-existing-probe-output")
        qapp.processEvents()
        dlg._on_hotplug_tick()
        assert dlg.tbl_devices.currentRow() == 1
        assert dlg.txt_output.toPlainText() == "keep-existing-probe-output"

        # Disabling auto-refresh stops hot-plug updates
        dlg.chk_auto_refresh.setChecked(False)
        attached.clear()
        for _ in range(4):
            qapp.processEvents()
        assert dlg.tbl_devices.rowCount() == 2

        # Manual refresh still picks up unplugged state
        dlg.refresh_devices()
        assert dlg.tbl_devices.rowCount() == 0
    finally:
        dlg.close()


def test_usb_direct_mock_bench_toggle_and_safety(
    qapp: Any, wait_until: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from g5_usb_direct import G5UsbDirectClient
    from PySide6.QtWidgets import QFileDialog, QMessageBox
    from usb_direct_dialog import UsbDirectDialog

    from drive_snapshots import DriveSnapshot, save_drive_snapshot

    # Real enumerator returns empty, real transport stays write-locked
    dlg = UsbDirectDialog(
        enumerator=lambda: [],
        transport_factory=lambda _b: MockUsbTransport(),
        allow_hardware_writes=False,
    )
    try:
        assert dlg.tbl_devices.rowCount() == 0

        # Toggling Mock USB Bench loads synthetic G5 + NJ301 devices
        dlg.chk_mock_bench.setChecked(True)
        assert dlg.tbl_devices.rowCount() == 2
        assert "Mock USB Bench active" in dlg.lbl_op_status.text()

        # Probe G5 (row 0)
        dlg.tbl_devices.selectRow(0)
        dlg._on_probe_clicked()
        assert wait_until(lambda: "handle_opened: True" in dlg.txt_output.toPlainText() and dlg._worker is None)

        # G5 Dump on Mock Bench
        dump_file = tmp_path / "mock_bench_dump.json"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(dump_file), "JSON"))
        dlg._on_g5_dump_clicked()
        assert wait_until(lambda: dump_file.is_file() and dlg._worker is None)
        assert "Captured" in dlg.txt_output.toPlainText()

        # PLC Status on Mock Bench (row 1)
        dlg.tbl_devices.selectRow(1)
        dlg._on_plc_status_clicked()
        assert wait_until(lambda: "PLC Status: RUN" in dlg.txt_output.toPlainText() and dlg._worker is None)

        # CN1 disable on Mock Bench runs dry-run + creates backup JSON without hardware writes
        monkeypatch.setattr("usb_direct_dialog.writable_app_dir", lambda: tmp_path)
        monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
        dlg.tbl_devices.selectRow(0)
        dlg._on_disable_cn1_clicked()
        assert wait_until(lambda: "[MOCK BENCH DRY-RUN]" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert list((tmp_path / "logs").glob("g5_cn1_pre_backup_*.json"))
        assert dlg._mock_bench.g5_params[(0x3504, 0)] == 0  # unchanged by dry-run

        # Snapshot restore on Mock Bench opens diff preview & updates synthetic G5 params when confirmed
        restore_file = tmp_path / "restore_target.json"
        save_drive_snapshot(DriveSnapshot(parameters={"Pn003": "18"}), restore_file)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(restore_file), "JSON"))
        diff_calls: list[bool] = []
        monkeypatch.setattr(
            dlg,
            "_show_diff_dialog",
            lambda _cur, _tgt, **_kw: diff_calls.append(True) or True,
        )
        dlg._on_restore_snapshot_clicked()
        assert wait_until(lambda: "Restored 1 G5 parameters" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert len(diff_calls) == 1
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 18

        # Turning Mock USB Bench OFF restores real enumerator & preserves allow_hardware_writes=False
        dlg.chk_mock_bench.setChecked(False)
        assert dlg.tbl_devices.rowCount() == 0
        non_mock_tr = dlg._transport_factory("mock")
        non_mock_tr.open("real://g5")
        with pytest.raises(UsbTransportError, match="Gate B"):
            G5UsbDirectClient(non_mock_tr, allow_hardware_writes=dlg._allow_hardware_writes).write_parameter(
                "Pn003", 10, servo_on=False
            )
    finally:
        dlg.close()


def test_usb_snapshot_diff_preview_and_smc2_compare(
    qapp: Any, wait_until: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import zipfile

    from PySide6.QtWidgets import QDialog, QFileDialog
    from usb_direct_dialog import UsbDirectDialog, UsbSnapshotDiffDialog

    from drive_snapshots import (
        DriveSnapshot,
        diff_drive_snapshots,
        save_drive_snapshot,
        summarize_snapshot_diff,
    )

    cur = DriveSnapshot(parameters={"Pn003": "12", "Pn100": "480", "Pn504": "0"})
    tgt = DriveSnapshot(parameters={"Pn003": "20", "Pn100": "480", "Pn101": "270"})
    rows = diff_drive_snapshots(cur, tgt)
    summary = summarize_snapshot_diff(rows)
    assert summary == {"total": 4, "changed": 1, "added": 1, "removed": 1, "match": 1}

    # 1. Visual UsbSnapshotDiffDialog filtering, colors, export, and confirm/cancel buttons
    diff_dlg = UsbSnapshotDiffDialog(cur, tgt, target_label="backup.json", confirm_restore=True)
    try:
        assert diff_dlg.tbl_diff.rowCount() == 4
        assert "Changed: 1" in diff_dlg.lbl_summary.text()

        # Find CHANGED row and verify foreground color
        statuses = [diff_dlg.tbl_diff.item(r, 5).text() for r in range(diff_dlg.tbl_diff.rowCount())]
        changed_idx = statuses.index("CHANGED")
        assert diff_dlg.tbl_diff.item(changed_idx, 5).foreground().color().name() == "#fde68a"

        # Changes-only filter hides MATCH row
        diff_dlg.chk_changes_only.setChecked(True)
        assert diff_dlg.tbl_diff.rowCount() == 3

        md_out = tmp_path / "usb_diff.md"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args, **_kwargs: (str(md_out), "Markdown"))
        diff_dlg.btn_export_diff.click()
        assert md_out.is_file()
        assert "Pn003" in md_out.read_text(encoding="utf-8")

        diff_dlg.btn_confirm_restore.click()
        assert diff_dlg.result() == QDialog.DialogCode.Accepted
    finally:
        diff_dlg.close()

    # 2. End-to-end .smc2 compare & pre-restore reject/accept on Mock USB Bench
    smc2_path = tmp_path / "bench_ref.smc2"
    servo_xml = (
        "<Servo><Model>R88D-KN02H-ECT</Model><Family>R88D-KN</Family><Firmware>2.10</Firmware>"
        '<DeviceName>E001</DeviceName><Address Value="1" />'
        "<ParameterCollection>"
        '<Parameter Index="Pn003" Value="20" />'
        '<Parameter Index="Pn100" Value="480" />'
        "</ParameterCollection></Servo>"
    )
    with zipfile.ZipFile(smc2_path, "w") as zf:
        zf.writestr("sol/servo.xml", servo_xml)

    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        assert dlg.tbl_devices.rowCount() == 2
        dlg.tbl_devices.selectRow(0)

        shown_dialogs: list[tuple[bool, dict[str, int]]] = []

        def _fake_show(
            current_snap: DriveSnapshot,
            target_snap: DriveSnapshot,
            *,
            target_label: str,
            confirm_restore: bool,
        ) -> bool:
            del target_label
            s = summarize_snapshot_diff(diff_drive_snapshots(current_snap, target_snap))
            shown_dialogs.append((confirm_restore, s))
            return False

        monkeypatch.setattr(dlg, "_show_diff_dialog", _fake_show)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(smc2_path), "SMC2"))

        dlg._on_compare_smc2_clicked()
        assert wait_until(lambda: len(shown_dialogs) == 1 and dlg._worker is None)
        assert shown_dialogs[0] == (False, {"total": 2, "changed": 1, "added": 0, "removed": 0, "match": 1})
        assert "Changed: 1" in dlg.txt_output.toPlainText()

        # Pre-restore cancelled at diff preview -> G5 Pn003 remains 12
        restore_json = tmp_path / "restore_diff.json"
        save_drive_snapshot(DriveSnapshot(parameters={"Pn003": "25"}), restore_json)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(restore_json), "JSON"))
        dlg._on_restore_snapshot_clicked()
        assert wait_until(lambda: len(shown_dialogs) == 2 and dlg._worker is None)
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 12

        # Pre-restore confirmed -> G5 Pn003 updated to 25
        monkeypatch.setattr(
            dlg,
            "_show_diff_dialog",
            lambda _cur, _tgt, **_kw: shown_dialogs.append((True, {})) or True,
        )
        dlg._on_restore_snapshot_clicked()
        assert wait_until(lambda: "Restored 1 G5 parameters" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 25
    finally:
        dlg.close()


def test_g5_usb_pn_editor_eeprom_config_and_factory_restore(
    qapp: Any, wait_until: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from g5_usb_direct import G5UsbDirectClient
    from PySide6.QtWidgets import QMessageBox
    from usb_direct_dialog import UsbDirectDialog
    from usb_transport import MockUsbBench

    from g5_catalog import list_writable_g5_usb_params

    entries = list_writable_g5_usb_params()
    codes = [c for c, _ in entries]
    assert "Pn000" in codes and "Pn003" in codes and "Pn100" in codes and "Pn504" in codes
    assert "60E0:00" in codes and "60E1:00" in codes
    # RO and magic commands must not appear in editor list
    assert "1010:01" not in codes and "1011:01" not in codes and "6041:00" not in codes

    # Client safety gates (hardware write lock + Servo ON)
    bench = MockUsbBench()
    tr = bench.create_transport()
    tr.open("mock://usb/g5_kn02h")
    locked = G5UsbDirectClient(tr, allow_hardware_writes=False)
    with pytest.raises(UsbTransportError, match="Gate B"):
        locked.write_parameters({"Pn003": 15})
    with pytest.raises(UsbTransportError, match="Gate B"):
        locked.save_eeprom()
    with pytest.raises(UsbTransportError, match="Gate B"):
        locked.apply_config()
    with pytest.raises(UsbTransportError, match="Gate B"):
        locked.restore_factory_defaults()

    unlocked = G5UsbDirectClient(tr, allow_hardware_writes=True)
    bench.statusword = 0x0237  # Servo ON
    with pytest.raises(UsbTransportError, match="Servo OFF"):
        unlocked.restore_factory_defaults()
    bench.statusword = 0x0250  # Servo OFF

    # Dialog Tab 1 search/filter, read all, edit Pn003, write, EEPROM/config, and factory restore
    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        assert dlg.tab_usb.count() >= 2
        dlg.tbl_devices.selectRow(0)

        dlg.line_pn_filter.setText("Pn003")
        visible = [
            dlg.tbl_pn_editor.item(r, 0).text()
            for r in range(dlg.tbl_pn_editor.rowCount())
            if not dlg.tbl_pn_editor.isRowHidden(r)
        ]
        assert visible == ["Pn003"]
        dlg.line_pn_filter.clear()

        dlg._on_pn_read_all_clicked()
        assert wait_until(lambda: "Read " in dlg.txt_output.toPlainText() and dlg._worker is None)

        pn003_row = next(
            r for r in range(dlg.tbl_pn_editor.rowCount()) if dlg.tbl_pn_editor.item(r, 0).text() == "Pn003"
        )
        assert dlg.tbl_pn_editor.item(pn003_row, 4).text() == "12"
        dlg.tbl_pn_editor.item(pn003_row, 5).setText("21")
        monkeypatch.setattr(QMessageBox, "question", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
        dlg._on_pn_write_edited_clicked()
        assert wait_until(lambda: "Wrote 1 G5 parameter(s)" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 21
        assert dlg.tbl_pn_editor.item(pn003_row, 4).text() == "21"

        dlg._on_pn_save_eeprom_clicked()
        assert wait_until(lambda: "EEPROM" in dlg.txt_output.toPlainText() and dlg._worker is None)

        dlg._on_pn_apply_config_clicked()
        assert wait_until(lambda: "4100:00" in dlg.txt_output.toPlainText() and dlg._worker is None)

        from PySide6.QtWidgets import QInputDialog

        monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
        monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("RESTORE", True))
        dlg._on_pn_factory_restore_clicked()
        assert wait_until(lambda: "Factory defaults restored" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 12
    finally:
        dlg.close()


def test_g5_usb_torque_cap_and_factory_cn1_presets_and_cli(
    qapp: Any, wait_until: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from g5_usb_direct import G5UsbDirectClient
    from PySide6.QtWidgets import QMessageBox
    from usb_direct_dialog import UsbDirectDialog
    from usb_transport import MockUsbBench

    from tools.usb_direct_tool import run_cli

    bench = MockUsbBench()
    # Set CN1 disabled first so factory CN1 restore makes real changes
    bench.g5_params[(0x3504, 0)] = 1
    bench.g5_params[(0x3400, 0)] = 0
    bench.g5_params[(0x3410, 0)] = 0

    g5_dev = bench.devices()[0]
    tr = bench.create_transport()
    tr.open(g5_dev.interface_path)

    # Dry-run creates backup without writing
    locked = G5UsbDirectClient(tr, allow_hardware_writes=False)
    t_backup = tmp_path / "torque_dry.json"
    dry_t = locked.apply_torque_cap_preset(limit_percent=30.0, backup_path=t_backup, dry_run=True)
    assert dry_t["dry_run"] is True and t_backup.is_file()
    assert bench.g5_params[(0x60E0, 0)] == 1000

    with pytest.raises(UsbTransportError, match="Gate B"):
        locked.apply_torque_cap_preset(dry_run=False)
    with pytest.raises(UsbTransportError, match="Gate B"):
        locked.apply_factory_cn1_preset(dry_run=False)

    unlocked = G5UsbDirectClient(tr, allow_hardware_writes=True)
    # Servo ON blocks Attr C factory CN1 restore
    bench.statusword = 0x0237
    with pytest.raises(UsbTransportError, match="Servo OFF"):
        unlocked.apply_factory_cn1_preset(dry_run=False)
    bench.statusword = 0x0250

    res_t = unlocked.apply_torque_cap_preset(limit_percent=30.0, backup_path=tmp_path / "t_pre.json", dry_run=False)
    assert res_t["applied"] is True
    assert bench.g5_params[(0x60E0, 0)] == 300 and bench.g5_params[(0x60E1, 0)] == 300

    res_cn1 = unlocked.apply_factory_cn1_preset(backup_path=tmp_path / "cn1_pre.json", dry_run=False)
    assert res_cn1["applied"] is True
    assert bench.g5_params[(0x3504, 0)] == 0
    assert bench.g5_params[(0x3400, 0)] == 0x94
    assert bench.g5_params[(0x3407, 0)] == 0x2E
    assert bench.g5_params[(0x3410, 0)] == 0x03

    # CLI subcommands (dry-run & apply)
    assert (
        run_cli(
            ["g5-torque-cap", "--backend", "mock", "--percent", "25", "--apply-writes", "--unlock-hardware-writes"],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: bench.create_transport(),
        )
        == 0
    )
    assert bench.g5_params[(0x60E0, 0)] == 250
    assert (
        run_cli(
            ["g5-restore-cn1-defaults", "--backend", "mock"],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: bench.create_transport(),
        )
        == 0
    )
    assert "[DRY-RUN]" in capsys.readouterr().out

    # Dialog preset buttons on Mock USB Bench
    monkeypatch.setattr("usb_direct_dialog.writable_app_dir", lambda: tmp_path)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: QMessageBox.StandardButton.Yes)
    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        dlg.tbl_devices.selectRow(0)
        dlg._on_torque_cap_30_clicked()
        assert wait_until(lambda: "[MOCK BENCH DRY-RUN]" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert list((tmp_path / "logs").glob("g5_torque_cap_pre_backup_*.json"))

        dlg._on_restore_cn1_defaults_clicked()
        assert wait_until(lambda: "[MOCK BENCH DRY-RUN]" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert list((tmp_path / "logs").glob("g5_factory_cn1_pre_backup_*.json"))
    finally:
        dlg.close()


def test_g5_usb_live_status_and_alarm_history_tab(qapp: Any, wait_until: Any) -> None:
    from g5_usb_direct import G5UsbDirectClient
    from usb_direct_dialog import UsbDirectDialog
    from usb_transport import MockUsbBench

    from error_codes import format_g5_alarm_code
    from i18n import set_language

    assert format_g5_alarm_code(0) == "Normal"
    assert format_g5_alarm_code(0xF727) == "E.27.7"
    assert format_g5_alarm_code(0xF016) == "E.16.0"
    assert format_g5_alarm_code(0x2707) == "0x2707"

    bench = MockUsbBench()
    bench.active_alarm = 0xF727
    bench.g5_params[(0x60FD, 0)] = 0  # SF1/SF2 open -> STO ACTIVE
    tr = bench.create_transport()
    tr.open("mock://usb/g5_kn02h")
    client = G5UsbDirectClient(tr)

    try:
        set_language("en")
        st_en = client.read_live_status()
        assert st_en.active_alarm_code_str == "E.27.7"
        assert "Error 27.7" in st_en.active_alarm_name
        assert st_en.active_alarm_action != ""
        assert st_en.digital_inputs.sto_active is True
        assert st_en.alarm_history[0]["code_str"] == "E.27.7"

        set_language("es")
        st_es = client.read_live_status()
        assert "Error G5 27.7" in st_es.active_alarm_name
        assert "alimentación" in st_es.active_alarm_action
    finally:
        set_language("en")

    # Dialog Tab 2 refresh populates identity, fault banner, CiA 402, STO I/O, and alarm history
    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        dlg._mock_bench.active_alarm = 0xF016
        dlg._mock_bench.g5_params[(0x60FD, 0)] = (1 << 27) | (1 << 28)  # STO OK
        dlg.tbl_devices.selectRow(0)
        dlg._on_status_refresh_clicked()
        assert wait_until(lambda: dlg.tbl_alarm_history.rowCount() == 2 and dlg._worker is None)
        assert "E.16.0" in dlg.lbl_g5_fault_banner.text()
        assert "STO OK" in dlg.lbl_g5_sto_io.text()
        assert "Switch ON Disabled" in dlg.lbl_g5_cia402.text()
        assert dlg.tbl_alarm_history.item(0, 1).text() == "E.27.7"
    finally:
        dlg.close()


def test_g5_usb_three_drive_clone_workflow_and_cli(
    qapp: Any, wait_until: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from g5_usb_direct import G5UsbDirectClient, sanitize_snapshot_for_clone
    from PySide6.QtWidgets import QFileDialog
    from usb_direct_dialog import UsbDirectDialog
    from usb_transport import MockUsbBench

    from drive_snapshots import DriveSnapshot, save_drive_snapshot
    from tools.usb_direct_tool import run_cli

    src = DriveSnapshot(
        drive_model="R88D-KN02H-ECT",
        node_address=1,
        parameters={
            "1018:04": "999999",
            "4000:00": "516",
            "6041:00": "592",
            "Pn003": "19",
            "Pn100": "550",
            "3504:00": "1",
        },
    )
    sanitized, stripped = sanitize_snapshot_for_clone(src, target_node_address=2)
    assert set(stripped) == {"1018:04", "4000:00", "6041:00"}
    assert set(sanitized.parameters) == {"Pn003", "Pn100", "3504:00"}
    assert sanitized.node_address == 2

    bench = MockUsbBench()
    g5_dev = bench.devices()[0]
    tr = bench.create_transport()
    tr.open(g5_dev.interface_path)
    unlocked = G5UsbDirectClient(tr, allow_hardware_writes=True)

    # Model mismatch refused unless allow_model_mismatch=True
    mismatch_src = DriveSnapshot(drive_model="R88D-KN04H-ECT", parameters={"Pn003": "19"})
    with pytest.raises(UsbTransportError, match="mismatch"):
        unlocked.clone_from_snapshot(mismatch_src)

    # Clone applies sanitized params & auto-backs up target drive
    tgt_backup = tmp_path / "target_backup.json"
    res = unlocked.clone_from_snapshot(src, target_backup_path=tgt_backup, dry_run=False)
    assert res["applied"] is True
    assert tgt_backup.is_file()
    assert bench.g5_params[(0x3003, 0)] == 19
    assert bench.g5_params[(0x3100, 0)] == 550
    assert bench.g5_params[(0x3504, 0)] == 1

    # CLI g5-clone dry-run & apply
    src_file = tmp_path / "drive1_src.json"
    save_drive_snapshot(DriveSnapshot(drive_model="R88D-KN02H-ECT", parameters={"Pn003": "22", "1018:04": "111"}), src_file)
    assert (
        run_cli(
            ["g5-clone", "--source", str(src_file), "--backend", "mock"],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: bench.create_transport(),
        )
        == 0
    )
    assert "[DRY-RUN]" in capsys.readouterr().out
    assert (
        run_cli(
            [
                "g5-clone",
                "--source",
                str(src_file),
                "--backend",
                "mock",
                "--backup",
                str(tmp_path / "cli_clone_bak.json"),
                "--apply-writes",
                "--unlock-hardware-writes",
            ],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: bench.create_transport(),
        )
        == 0
    )
    assert bench.g5_params[(0x3003, 0)] == 22

    # Dialog clone flow on Mock USB Bench
    monkeypatch.setattr("usb_direct_dialog.writable_app_dir", lambda: tmp_path)
    dlg_src = tmp_path / "dlg_drive1.json"
    save_drive_snapshot(
        DriveSnapshot(drive_model="R88D-KN02H-ECT", parameters={"Pn003": "24", "6041:00": "592"}),
        dlg_src,
    )
    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        dlg.tbl_devices.selectRow(0)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(dlg_src), "JSON"))
        monkeypatch.setattr(dlg, "_show_diff_dialog", lambda _cur, _tgt, **_kw: True)
        dlg._on_clone_drive_clicked()
        assert wait_until(lambda: "[MOCK BENCH DRY-RUN]" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 12
        assert list((tmp_path / "logs").glob("g5_clone_target_backup_*.json"))
    finally:
        dlg.close()

    dlg_rw = UsbDirectDialog(enumerator=lambda: [], mock_bench=True, allow_hardware_writes=True)
    try:
        dlg_rw.tbl_devices.selectRow(0)
        monkeypatch.setattr(dlg_rw, "_show_diff_dialog", lambda _cur, _tgt, **_kw: True)
        dlg_rw._on_clone_drive_clicked()
        assert wait_until(lambda: "Cloned 1 parameters" in dlg_rw.txt_output.toPlainText() and dlg_rw._worker is None)
        assert dlg_rw._mock_bench.g5_params[(0x3003, 0)] == 24
        assert len(list((tmp_path / "logs").glob("g5_clone_target_backup_*.json"))) >= 2
    finally:
        dlg_rw.close()


def test_g5_usb_bench_test_jog_safety_gates_and_mock_hold_to_run(qapp: Any, wait_until: Any) -> None:
    from g5_usb_direct import G5UsbDirectClient
    from usb_direct_dialog import UsbDirectDialog
    from usb_transport import MockUsbBench

    bench = MockUsbBench()
    tr = bench.create_transport()
    tr.open("mock://usb/g5_kn02h")

    # 1. Double-lock: requires both allow_hardware_writes=True and hardware_trace_verified=True
    with pytest.raises(UsbTransportError, match="Gate B"):
        G5UsbDirectClient(tr, allow_hardware_writes=False).bench_test_jog(1, hardware_trace_verified=True)
    with pytest.raises(UsbTransportError, match="trace verification"):
        G5UsbDirectClient(tr, allow_hardware_writes=True).bench_test_jog(1, hardware_trace_verified=False)

    client = G5UsbDirectClient(tr, allow_hardware_writes=True)
    # Bounds enforcement: <= 30% torque and <= 100 RPM
    with pytest.raises(ValueError, match="torque limit"):
        client.bench_test_jog(1, speed_rpm=30.0, torque_limit_pct=35.0, hardware_trace_verified=True)
    with pytest.raises(ValueError, match="speed"):
        client.bench_test_jog(1, speed_rpm=120.0, torque_limit_pct=20.0, hardware_trace_verified=True)

    res = client.bench_test_jog(-1, speed_rpm=45.0, torque_limit_pct=25.0, hardware_trace_verified=True)
    assert res["direction"] == -1 and res["torque_tenths"] == 250
    assert bench.g5_params[(0x60E0, 0)] == 250
    assert bench.g5_params[(0x60E1, 0)] == 250
    assert bench.bench_jog_state == (-1, 45, 250)

    client.bench_test_jog_stop(hardware_trace_verified=True)
    assert bench.bench_jog_state == (0, 0, 0)

    # 2. Dialog Tab 3 locked on real hardware by default, unlocked on Mock Bench with safety ack
    dlg_real = UsbDirectDialog(enumerator=lambda: bench.devices(), mock_bench=False)
    try:
        dlg_real.chk_usb_jog_safety_ack.setChecked(True)
        assert dlg_real.btn_usb_jog_fwd.isEnabled() is False
        assert dlg_real.btn_usb_jog_rev.isEnabled() is False
    finally:
        dlg_real.close()

    dlg_mock = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        assert dlg_mock.tab_usb.count() >= 4
        assert dlg_mock.btn_usb_jog_fwd.isEnabled() is False
        dlg_mock.chk_usb_jog_safety_ack.setChecked(True)
        assert dlg_mock.btn_usb_jog_fwd.isEnabled() is True

        dlg_mock.tbl_devices.selectRow(0)
        dlg_mock.spin_usb_jog_rpm.setValue(40.0)
        dlg_mock.spin_usb_jog_torque.setValue(15.0)
        dlg_mock.btn_usb_jog_fwd.pressed.emit()
        assert wait_until(lambda: dlg_mock._mock_bench.bench_jog_state == (1, 40, 150) and dlg_mock._worker is None)

        dlg_mock.btn_usb_jog_fwd.released.emit()
        assert wait_until(lambda: dlg_mock._mock_bench.bench_jog_state == (0, 0, 0) and dlg_mock._worker is None)
    finally:
        dlg_mock.close()


def test_plc_usb_ip_recovery_cli_and_copy_to_main_hmi(
    qapp: Any, wait_until: Any, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import ipaddress

    from plc_usb_direct import PlcUsbDirectClient
    from PySide6.QtWidgets import QApplication
    from usb_transport import MockUsbBench

    import usb_bench_main
    from fins_diag import FinsError, pack_fins_header, unpack_fins_header
    from tools.usb_direct_tool import run_cli

    # 1. Client read_ethernet_ip_config parses custom IPv4 triple and rejects 0.0.0.0
    bench = MockUsbBench()
    bench.plc_ip_address = "192.168.250.77"
    bench.plc_subnet_mask = "255.255.255.0"
    bench.plc_gateway = "192.168.250.254"
    tr = bench.create_transport()
    tr.open("mock://usb/nj301_plc")
    cfg = PlcUsbDirectClient(tr).read_ethernet_ip_config()
    assert cfg.ip_address == "192.168.250.77"
    assert cfg.subnet_mask == "255.255.255.0"
    assert cfg.gateway == "192.168.250.254"
    tr.close()

    def _zero_ip_tx(req: bytes) -> bytes:
        hdr = unpack_fins_header(req[:10])
        rep_hdr = pack_fins_header(hdr["src_node"], hdr["dest_node"], hdr["sid"], icf=0xC0)
        return rep_hdr + bytes((req[10], req[11], 0, 0)) + ipaddress.IPv4Address("0.0.0.0").packed * 3

    tr_zero = MockUsbTransport(on_transact=_zero_ip_tx)
    tr_zero.open("mock://zero")
    with pytest.raises(FinsError, match="0.0.0.0"):
        PlcUsbDirectClient(tr_zero).read_ethernet_ip_config()

    # 2. CLI plc-ip subcommand
    plc_dev = bench.devices()[1]
    assert (
        run_cli(
            ["plc-ip", "--backend", "mock"],
            enumerator=lambda: [plc_dev],
            transport_factory=lambda _b: bench.create_transport(),
        )
        == 0
    )
    assert "192.168.250.77" in capsys.readouterr().out

    # 3. Standalone UsbBenchWindow Recover PLC IP -> Copy IP to clipboard
    win = usb_bench_main.UsbBenchWindow(mock_bench=True)
    dlg = win.usb_dialog
    try:
        dlg._mock_bench.plc_ip_address = "192.168.250.88"
        assert dlg.btn_copy_ip_hmi.isEnabled() is False

        dlg.tbl_devices.selectRow(1)
        dlg._on_read_plc_ip_clicked()
        assert wait_until(lambda: dlg.btn_copy_ip_hmi.isEnabled() and dlg._worker is None)
        assert "192.168.250.88" in dlg.txt_output.toPlainText()

        dlg._on_copy_ip_hmi_clicked()
        cb = QApplication.clipboard()
        if cb is not None:
            assert cb.text() == "192.168.250.88"
        assert dlg._last_ip_copy_result is not None and dlg._last_ip_copy_result[0] is True
    finally:
        win.close()


def test_usb_hex_ioctl_trace_logger_cli_and_dialog(
    qapp: Any,
    wait_until: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from PySide6.QtWidgets import QFileDialog
    from usb_direct_dialog import UsbDirectDialog
    from usb_transport import (
        MockUsbBench,
        TracingUsbTransport,
        UsbTraceLogger,
        unwrap_usb_transport,
    )

    from drive_snapshots import DriveSnapshot, save_drive_snapshot
    from tools.usb_direct_tool import run_cli

    # 1. TracingUsbTransport logs OPEN, TX, RX, IOCTL_TX, IOCTL_RX, CLOSE, and ERR hex lines
    trace_file = tmp_path / "unit_trace.log"
    logger = UsbTraceLogger(trace_file)
    inner = MockUsbTransport(
        on_transact=lambda req: b"\xAA\xBB" + req,
        on_ioctl=lambda code, data: bytes((code & 0xFF,)) + data,
    )
    traced = create_usb_transport("mock", trace_logger=logger)
    assert isinstance(traced, TracingUsbTransport)
    assert isinstance(unwrap_usb_transport(traced), MockUsbTransport)

    wrapped = TracingUsbTransport(inner, logger)
    assert unwrap_usb_transport(wrapped) is inner
    wrapped.open("mock://usb/trace_test", timeout=1.5)
    assert wrapped.transact(b"\x01\x02\x03") == b"\xAA\xBB\x01\x02\x03"
    assert wrapped.ioctl(0x00222004, b"\xDE\xAD") == b"\x04\xDE\xAD"
    inner.inject_error = "mock fault"
    with pytest.raises(UsbTransportError, match="mock fault"):
        wrapped.read(16)
    wrapped.close()

    trace_text = trace_file.read_text(encoding="utf-8")
    for token in ("OPEN", "TX", "RX", "01 02 03", "AA BB 01 02 03", "IOCTL_TX", "0x00222004", "DE AD", "ERR", "CLOSE"):
        assert token in trace_text

    # 2. CLI --trace --trace-file writes G5 frames & prints [TRACE]
    bench = MockUsbBench()
    g5_dev = bench.devices()[0]
    cli_trace = tmp_path / "cli_usb.log"
    assert (
        run_cli(
            ["g5-info", "--backend", "mock", "--trace", "--trace-file", str(cli_trace)],
            enumerator=lambda: [g5_dev],
            transport_factory=lambda _b: bench.create_transport(),
        )
        == 0
    )
    assert "[TRACE]" in capsys.readouterr().out
    assert cli_trace.is_file() and "TX" in cli_trace.read_text(encoding="utf-8")

    # 3. Dialog chk_trace_log logs PLC status & Mock Bench restore without breaking Mock Bench detection
    monkeypatch.setattr("usb_direct_dialog.writable_app_dir", lambda: tmp_path)
    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        dlg.chk_trace_log.setChecked(True)
        assert dlg.trace_log_path is not None
        assert "usb_trace_" in dlg.trace_log_path.name

        dlg.tbl_devices.selectRow(1)
        dlg._on_plc_status_clicked()
        assert wait_until(lambda: "PLC Status: RUN" in dlg.txt_output.toPlainText() and dlg._worker is None)

        restore_file = tmp_path / "trace_restore.json"
        save_drive_snapshot(DriveSnapshot(parameters={"Pn003": "16"}), restore_file)
        monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_args, **_kwargs: (str(restore_file), "JSON"))
        monkeypatch.setattr(dlg, "_show_diff_dialog", lambda _cur, _tgt, **_kw: True)
        dlg.tbl_devices.selectRow(0)
        dlg._on_restore_snapshot_clicked()
        assert wait_until(lambda: "Restored 1 G5 parameters" in dlg.txt_output.toPlainText() and dlg._worker is None)
        assert dlg._mock_bench.g5_params[(0x3003, 0)] == 16

        dlg_trace = dlg.trace_log_path.read_text(encoding="utf-8")
        assert "TX" in dlg_trace and "RX" in dlg_trace and "CLOSE" in dlg_trace
    finally:
        dlg.close()


def test_wave_c_protocol_transport_snapshot_and_cli_hardening(tmp_path: Path, monkeypatch: Any) -> None:
    from g5_usb_direct import G5UsbDirectClient, pack_g5_frame, unpack_g5_frame
    from usb_transport import MockUsbTransport, PyUsbBulkTransport, UsbTransportError, Win32DeviceHandleTransport

    from drive_snapshots import DriveSnapshot, load_drive_snapshot, save_drive_snapshot
    from smc2_reader import pn_to_coe
    from tools.usb_direct_tool import run_cli

    # 1. PnXYZ <-> CoE 0x3XYZ hex indexing
    assert pn_to_coe("Pn410") == (0x3410, 0)
    assert pn_to_coe("Pn312") == (0x3312, 0)
    assert pn_to_coe("Pn014") == (0x3014, 0)
    assert pn_to_coe("Pn000") == (0x3000, 0)

    # 2. Malformed G5 frame / reply status guards
    with pytest.raises(ValueError):
        pack_g5_frame(0x01, 0x00, 0x10, b"x" * 256)
    with pytest.raises(UsbTransportError):
        unpack_g5_frame(b"\x01\x02")
    bad_chk = bytearray(pack_g5_frame(0x01, 0x00, 0x10, b"\x00\x01"))
    bad_chk[-1] ^= 0xFF
    with pytest.raises(UsbTransportError):
        unpack_g5_frame(bytes(bad_chk))

    # Mismatched node / non-zero status in reply
    tr_bad = MockUsbTransport(on_transact=lambda _tx: pack_g5_frame(0x09, 0x00, 0x10, b"\x00"))
    tr_bad.open("mock://g5")
    client_bad = G5UsbDirectClient(tr_bad)
    with pytest.raises(UsbTransportError):
        client_bad.read_drive_info()
    tr_bad.close()

    # 3. Win32 non-Windows guard & PyUSB cleanup on partial failure
    monkeypatch.setattr("usb_transport.sys.platform", "linux")
    tr_win = Win32DeviceHandleTransport()
    with pytest.raises(UsbTransportError):
        tr_win.open("\\\\.\\usb#test")

    class _FakeDev:
        def set_configuration(self) -> None:
            pass

        def get_active_configuration(self) -> dict[tuple[int, int], object]:
            return {(0, 0): object()}

    class _FakeUsbMod:
        class util:
            @staticmethod
            def find_descriptor(*_a: Any, **_kw: Any) -> None:
                return None

            @staticmethod
            def dispose_resources(_dev: Any) -> None:
                disposed.append(True)

        class core:
            @staticmethod
            def find(**_kw: Any) -> _FakeDev:
                return _FakeDev()

    disposed: list[bool] = []
    monkeypatch.setitem(__import__("sys").modules, "usb", _FakeUsbMod)
    monkeypatch.setitem(__import__("sys").modules, "usb.core", _FakeUsbMod.core)
    monkeypatch.setitem(__import__("sys").modules, "usb.util", _FakeUsbMod.util)
    tr_pyusb = PyUsbBulkTransport()
    with pytest.raises(UsbTransportError):
        tr_pyusb.open("0590:0069")
    assert disposed == [True]

    # 4. Atomic snapshot save leaves no .tmp artifacts
    snap_path = tmp_path / "atomic_snap.json"
    save_drive_snapshot(DriveSnapshot(drive_model="R88D-KN02H-ECT", parameters={"Pn003": "15"}), snap_path)
    assert snap_path.is_file()
    assert load_drive_snapshot(snap_path).parameters["Pn003"] == "15"
    assert not list(tmp_path.glob("*.tmp"))

    # 5. CLI error exit codes on missing device / missing file
    assert run_cli(["probe", "--backend", "mock"], enumerator=lambda: []) == 1
    assert (
        run_cli(
            ["g5-restore", "--input", str(tmp_path / "missing.json"), "--backend", "mock"],
            enumerator=lambda: [],
        )
        == 1
    )


def test_wave_c_dialog_lifecycle_guards_and_1024x720_layout(
    qapp: Any, tmp_path: Path, wait_until: Any, monkeypatch: Any
) -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QMessageBox, QWidget
    from usb_direct_dialog import UsbDirectDialog

    from main import SoftHMIController

    # 1. Dialog Esc / reject() stops active jog & closes cleanly; dead-man focus loss clears jog
    dlg = UsbDirectDialog(enumerator=lambda: [], mock_bench=True)
    try:
        dlg.show()
        qapp.processEvents()
        dlg.tbl_devices.selectRow(0)
        dlg.tab_usb.setCurrentIndex(3)
        dlg.chk_usb_jog_safety_ack.setChecked(True)
        dlg._jog_active = True
        dlg.eventFilter(dlg, QEvent(QEvent.Type.WindowDeactivate))
        assert wait_until(lambda: not dlg._jog_active and dlg._worker is None)
        dlg.reject()
        assert not dlg.isVisible()
    finally:
        dlg.close()

    # 2. MainWindow: FINS Info button & dialog work at 1024x720 EN/ES without btn_usb_direct
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.show()
        assert not hasattr(ctrl, "btn_usb_direct")

        tab_main = ctrl.window.findChild(QWidget, "tab_main")
        if hasattr(tab_main, "setCurrentIndex"):
            tab_main.setCurrentIndex(2)
        for lang in ("en", "es"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.btn_fins_diag.isVisible() and ctrl.btn_fins_diag.width() > 0

        # Silence unused import check
        assert QMessageBox is not None
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()


def test_win32_ioctl_negative_out_size_and_wait_overlapped_irp_drain(monkeypatch) -> None:
    import ctypes
    from unittest.mock import MagicMock

    import usb_transport
    from usb_transport import UsbTimeoutError, UsbTransportError, Win32DeviceHandleTransport

    tr = Win32DeviceHandleTransport()
    tr._handle = 1234

    fake_k32 = MagicMock()
    class _FakeOverlapped(ctypes.Structure):
        _fields_ = [("hEvent", ctypes.c_void_p)]

    monkeypatch.setattr(usb_transport, "_get_win32_kernel32", lambda: (fake_k32, _FakeOverlapped))

    with pytest.raises(ValueError, match="out_size"):
        tr.ioctl(0x1234, b"\x01\x02", out_size=-1)
    fake_k32.DeviceIoControl.assert_not_called()

    # Non-WAIT_OBJECT_0 (e.g. WAIT_FAILED=0xFFFFFFFF) must CancelIoEx + blocking GetOverlappedResult(..., True)
    fake_k32.WaitForSingleObject.return_value = 0xFFFFFFFF
    ov = _FakeOverlapped(hEvent=99)
    with pytest.raises(UsbTransportError, match="WaitForSingleObject"):
        tr._wait_overlapped(ov, 0.25)
    fake_k32.CancelIoEx.assert_called_once()
    assert fake_k32.GetOverlappedResult.call_args[0][3] is True

    # WAIT_TIMEOUT also drains and raises UsbTimeoutError
    fake_k32.reset_mock()
    fake_k32.WaitForSingleObject.return_value = 0x00000102
    with pytest.raises(UsbTimeoutError, match="timed out"):
        tr._wait_overlapped(ov, 0.25)
    fake_k32.CancelIoEx.assert_called_once()
    assert fake_k32.GetOverlappedResult.call_args[0][3] is True


def test_wave_f1_core_isolation_driver_health_and_guide() -> None:
    from usb_discovery import PID_G5_SERVO, PID_SYSMAC_PLC, evaluate_driver_health

    for code in (39, 52):
        ready, note = evaluate_driver_health(PID_G5_SERVO, "PTUDS7", code)
        assert ready is False
        assert f"code {code}" in note
        assert "WinUSB" in note and "Zadig" in note
        assert "Core Isolation" in note

    ready_52, note_52 = evaluate_driver_health(PID_SYSMAC_PLC, "NSX_CUSB", 52)
    assert ready_52 is False and "WinUSB" in note_52

    guide_path = ROOT_DIR / "docs" / "WINUSB_SETUP.md"
    assert guide_path.is_file()
    guide_text = guide_path.read_text(encoding="utf-8")
    assert "0085" in guide_text and "005B" in guide_text
    assert "Device Manager" in guide_text and "NativeCipTransport" in guide_text


def test_wave_f2_winusb_auto_routes_to_pyusb_and_not_win32() -> None:
    from usb_discovery import build_omron_device_from_record
    from usb_transport import MockUsbTransport, UsbDriverNotReadyError, resolve_usb_backend_and_target

    from tools import usb_direct_tool

    for svc in ("WinUSB", "WINUSB", "libusbK", "libusb0"):
        dev = build_omron_device_from_record(
            r"USB\VID_0590&PID_0085\001",
            driver_service=svc,
            interface_path=r"\\?\usb#vid_0590&pid_0085#001",
        )
        assert dev is not None and dev.ready is True
        backend, target = resolve_usb_backend_and_target(dev)
        assert backend == "pyusb"
        assert target == "0590:0085"
        # Even if win32 was requested, WINUSB/LIBUSBK/LIBUSB0 must route to pyusb
        backend_forced, target_forced = resolve_usb_backend_and_target(dev, "win32")
        assert backend_forced == "pyusb" and target_forced == "0590:0085"

    legacy = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001",
        driver_service="PTUDS7",
        interface_path=r"\\?\usb#vid_0590&pid_0085#001",
    )
    assert legacy is not None
    assert resolve_usb_backend_and_target(legacy) == ("win32", r"\\?\usb#vid_0590&pid_0085#001")

    # Empty Win32 interface_path (e.g., PID_005B NSX_CUSB) must fail clearly instead of passing 0590:005b
    no_if_dev = build_omron_device_from_record(
        r"USB\VID_0590&PID_005B\001",
        driver_service="NSX_CUSB",
        interface_path="",
    )
    assert no_if_dev is not None
    with pytest.raises(UsbDriverNotReadyError, match="pyusb"):
        resolve_usb_backend_and_target(no_if_dev, "win32")

    seen_calls: list[tuple[str, str]] = []

    def _factory(backend_name: str):
        class _RecordingMock(MockUsbTransport):
            def open(self, target: str, timeout: float = 2.0) -> None:
                seen_calls.append((backend_name, target))
                super().open(target, timeout=timeout)

        return _RecordingMock()

    winusb_dev = build_omron_device_from_record(
        r"USB\VID_0590&PID_0085\001",
        driver_service="WINUSB",
        interface_path=r"\\?\usb#vid_0590&pid_0085#001",
    )
    assert winusb_dev is not None
    rc = usb_direct_tool.run_cli(
        ["probe"],
        enumerator=lambda: [winusb_dev, legacy],
        transport_factory=_factory,
    )
    assert rc == 0
    assert seen_calls == [
        ("pyusb", "0590:0085"),
        ("win32", r"\\?\usb#vid_0590&pid_0085#001"),
    ]


def test_wave_f3_pyusb_hardening_meipass_endpoints_control_and_clear_halt(
    tmp_path: Path, monkeypatch
) -> None:
    import sys
    import types
    from unittest.mock import MagicMock

    from usb_transport import PyUsbBulkTransport, UsbDriverNotReadyError, _find_libusb_library

    # 1. _find_libusb_library checks sys._MEIPASS when frozen
    fake_dll = tmp_path / "libusb-1.0.dll"
    fake_dll.write_bytes(b"MZ")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert _find_libusb_library("libusb-1.0") == str(fake_dll)
    monkeypatch.setattr(sys, "frozen", False, raising=False)

    # 2. Mocked pyusb module tree
    ep_out = MagicMock()
    ep_out.bEndpointAddress = 0x02
    ep_out.bmAttributes = 0x02
    ep_out.wMaxPacketSize = 512
    ep_out.write.return_value = 4

    ep_in = MagicMock()
    ep_in.bEndpointAddress = 0x81
    ep_in.bmAttributes = 0x02
    ep_in.wMaxPacketSize = 512
    ep_in.read.return_value = bytearray(b"\x01\x02\x03")

    class _FakeIntf(list):
        bInterfaceNumber = 0
        bAlternateSetting = 0
        bInterfaceClass = 0xFF

    intf = _FakeIntf([ep_out, ep_in])

    class _FakeCfg(list):
        def __getitem__(self, key):
            if key == (0, 0):
                return intf
            return super().__getitem__(key)

    cfg = _FakeCfg([intf])

    fake_dev = MagicMock()
    fake_dev.get_active_configuration.return_value = cfg
    fake_dev.ctrl_transfer.return_value = bytearray(b"\xAA\xBB")

    fake_core = types.SimpleNamespace(find=MagicMock(return_value=fake_dev))
    fake_util = types.SimpleNamespace(
        ENDPOINT_OUT=0x00,
        ENDPOINT_IN=0x80,
        endpoint_direction=lambda addr: addr & 0x80,
        find_descriptor=lambda i, custom_match=None: next((e for e in i if custom_match(e)), None),
        dispose_resources=MagicMock(),
    )
    fake_libusb1 = types.SimpleNamespace(get_backend=MagicMock(return_value="mock_backend"))
    fake_backend = types.SimpleNamespace(libusb1=fake_libusb1)
    fake_usb = types.SimpleNamespace(core=fake_core, util=fake_util, backend=fake_backend)

    monkeypatch.setitem(sys.modules, "usb", fake_usb)
    monkeypatch.setitem(sys.modules, "usb.core", fake_core)
    monkeypatch.setitem(sys.modules, "usb.util", fake_util)
    monkeypatch.setitem(sys.modules, "usb.backend", fake_backend)
    monkeypatch.setitem(sys.modules, "usb.backend.libusb1", fake_libusb1)

    tr = PyUsbBulkTransport()
    with pytest.raises(UsbDriverNotReadyError):
        tr.open("not-a-target")

    tr.open("0590:0085@2:7", timeout=1.5)
    assert tr.is_open()
    fake_core.find.assert_called_once_with(
        idVendor=0x0590, idProduct=0x0085, bus=2, address=7, backend="mock_backend"
    )

    eps = tr.describe_endpoints()
    assert len(eps) == 2
    assert eps[0]["endpoint_address"] == "0x02" and eps[0]["direction"] == "OUT"
    assert eps[1]["endpoint_address"] == "0x81" and eps[1]["direction"] == "IN"

    assert tr.control_transfer(0xC0, 0x01, 0, 0, 2) == b"\xAA\xBB"
    assert tr.transact(b"PING") == b"\x01\x02\x03"

    tr.reset_pipes()
    fake_dev.reset.assert_not_called()
    fake_dev.clear_halt.assert_any_call(0x81)
    fake_dev.clear_halt.assert_any_call(0x02)

    tr.close()
    assert not tr.is_open()

    # NotImplementedError on set_configuration() is tolerated; other errors wrap as UsbDriverNotReadyError
    fake_dev.set_configuration.side_effect = NotImplementedError()
    tr.open("0590:0085", timeout=1.0)
    assert tr.is_open()
    tr.close()

    fake_dev.set_configuration.side_effect = RuntimeError("access denied")
    with pytest.raises(UsbDriverNotReadyError, match="access denied"):
        tr.open("0590:0085", timeout=1.0)


def test_wave_f4_usb_packaging_and_notices() -> None:
    req_usb = (ROOT_DIR / "requirements-usb.txt").read_text(encoding="utf-8")
    assert "pyusb==" in req_usb and "libusb-package==" in req_usb

    main_spec = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    assert '"usb"' in main_spec and '"libusb_package"' in main_spec

    usb_spec = (ROOT_DIR / "scripts" / "SoftHMI-USB.spec").read_text(encoding="utf-8")
    assert "libusb_package" in usb_spec and "libusb-1.0" in usb_spec

    notices = (ROOT_DIR / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "pyusb" in notices and "BSD-3-Clause" in notices
    assert "libusb-package" in notices and "LGPLv2.1" in notices


def test_t4a_g5_read_parameter_int16_int8_sign_extension(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from g5_usb_direct import G5UsbDirectClient
    from usb_transport import MockUsbTransport

    client = G5UsbDirectClient(MockUsbTransport())
    # Simulate zero-extended 16-bit -1 (0x0000FFFF) and 8-bit -2 (0x000000FE)
    monkeypatch.setattr(
        "g5_usb_direct.lookup_coe_object",
        lambda idx, sub: SimpleNamespace(data_type="INT16" if idx == 0x3000 else "INT8"),
    )
    monkeypatch.setattr(client, "_transact_cmd", lambda cmd, data: (0xFFFF).to_bytes(4, "little"))
    assert client.read_parameter("3000") == -1
    monkeypatch.setattr(client, "_transact_cmd", lambda cmd, data: (0xFE).to_bytes(4, "little"))
    assert client.read_parameter("3001") == -2


def test_t4a_fetch_libwdi_fails_closed_when_sha_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import winusb_installer

    from scripts import fetch_libwdi

    src_bin = tmp_path / "src_wdi.exe"
    src_bin.write_bytes(b"fake-wdi-binary")
    out_bin = tmp_path / "out_wdi.exe"

    monkeypatch.setattr(winusb_installer, "WDI_SIMPLE_SHA256", "")
    rc = fetch_libwdi.main(["--local-file", str(src_bin), "--output", str(out_bin)])
    assert rc == 1
    assert not out_bin.exists()

    rc_print = fetch_libwdi.main(
        ["--local-file", str(src_bin), "--output", str(out_bin), "--print-sha256"]
    )
    assert rc_print == 0
    assert out_bin.is_file()
