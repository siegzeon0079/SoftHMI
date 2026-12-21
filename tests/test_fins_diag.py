"""Loopback UDP mock server and unit tests for fins_diag.py and tools/fins_diag_tool.py."""

from __future__ import annotations

import os
import socketserver
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fins_diag import (
    FINS_AREA_CODES,
    FinsDiagnosticClient,
    FinsError,
    pack_fins_header,
    unpack_fins_header,
)
from tools.fins_diag_tool import main as fins_cli_main


def _int_to_bcd(val: int) -> int:
    return (((val // 10) % 10) << 4) | (val % 10)


class _MockFinsUdpHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        data, sock = self.request
        srv: MockOmronFinsUdpServer = self.server  # type: ignore[assignment]
        if srv.drop_next_packet:
            srv.drop_next_packet = False
            return
        if len(data) < 12:
            return
        hdr = unpack_fins_header(data[:10])
        mrc, src = data[10], data[11]
        params = data[12:]

        rep_hdr = pack_fins_header(
            dest_node=hdr["src_node"],
            src_node=hdr["dest_node"],
            sid=hdr["sid"],
            icf=0xC0,
        )

        if srv.inject_end_code is not None:
            mres, sres = srv.inject_end_code
            srv.inject_end_code = None
            sock.sendto(rep_hdr + bytes((mrc, src, mres, sres)), self.client_address)
            return

        payload = b""
        if (mrc, src) == (0x06, 0x01):
            payload = struct.pack(">BBHHBBH", srv.status_code, srv.mode_code, srv.fatal_flags, srv.non_fatal_flags, 0, 0, 0)
        elif (mrc, src) == (0x07, 0x01):
            payload = bytes((
                _int_to_bcd(26),
                _int_to_bcd(12),
                _int_to_bcd(15),
                _int_to_bcd(9),
                _int_to_bcd(58),
                _int_to_bcd(30),
                _int_to_bcd(2),
            ))
        elif (mrc, src) == (0x21, 0x02):
            start_rec, count = struct.unpack_from(">HH", params, 0)
            recs = srv.error_records[start_rec : start_rec + count]
            buf = bytearray(struct.pack(">HHH", len(srv.error_records), start_rec, len(recs)))
            for err_code, detail in recs:
                buf.extend(struct.pack(">HH", err_code, detail))
                buf.extend(bytes((
                    _int_to_bcd(15),
                    _int_to_bcd(42),
                    _int_to_bcd(15),
                    _int_to_bcd(9),
                    _int_to_bcd(26),
                    _int_to_bcd(12),
                )))
            payload = bytes(buf)
        elif (mrc, src) == (0x01, 0x01):
            area_code, addr, _bit, count = struct.unpack_from(">BHBH", params, 0)
            words = [srv.memory.get((area_code, addr + i), 0) for i in range(count)]
            payload = struct.pack(f">{count}H", *words)
        else:
            sock.sendto(rep_hdr + bytes((mrc, src, 0x04, 0x01)), self.client_address)
            return

        sock.sendto(rep_hdr + bytes((mrc, src, 0x00, 0x00)) + payload, self.client_address)


class MockOmronFinsUdpServer(socketserver.ThreadingUDPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        self.status_code = 0x01  # RUN
        self.mode_code = 0x04  # RUN
        self.fatal_flags = 0x0000
        self.non_fatal_flags = 0x0010
        self.error_records: list[tuple[int, int]] = [(0x8001, 0x0002), (0x009B, 0x0000)]
        self.memory: dict[tuple[int, int], int] = {
            (FINS_AREA_CODES["DM"], 100): 0x1234,
            (FINS_AREA_CODES["DM"], 101): 0x5678,
            (FINS_AREA_CODES["DM"], 102): 42,
            (FINS_AREA_CODES["CIO"], 0): 0x00FF,
            (FINS_AREA_CODES["WR"], 10): 0x0A0B,
            (FINS_AREA_CODES["HR"], 5): 999,
        }
        self.drop_next_packet = False
        self.inject_end_code: tuple[int, int] | None = None
        super().__init__(("127.0.0.1", 0), _MockFinsUdpHandler)
        self.port: int = int(self.server_address[1])
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def __enter__(self) -> MockOmronFinsUdpServer:
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.shutdown()
        self.server_close()


def test_fins_diagnostic_client_status_clock_errors_and_memory() -> None:
    with MockOmronFinsUdpServer() as srv:
        with FinsDiagnosticClient(f"127.0.0.1:{srv.port}", timeout=0.5) as client:
            st = client.read_cpu_status()
            assert st.status_name == "RUN"
            assert st.mode_name == "RUN"
            assert st.fatal_error_flags == 0
            assert st.non_fatal_error_flags == 0x0010

            clk = client.read_clock()
            assert clk.iso_string() == "2026-12-15 09:58:30"

            errs = client.read_error_log(0, 10)
            assert len(errs) == 2
            assert errs[0].error_code == 0x8001
            assert errs[0].detail == 0x0002

            assert client.read_memory_words("DM", 100, 3) == [0x1234, 0x5678, 42]
            assert client.read_memory_words("CIO", 0, 1) == [0x00FF]
            assert client.read_memory_words("WR", 10, 1) == [0x0A0B]
            assert client.read_memory_words("HR", 5, 1) == [999]

            with pytest.raises(ValueError, match="Unsupported FINS memory area"):
                client.read_memory_words("BAD", 0, 1)

            srv.inject_end_code = (0x11, 0x01)
            with pytest.raises(FinsError, match="0x1101"):
                client.read_cpu_status()

            srv.drop_next_packet = True
            with pytest.raises(FinsError, match="timed out"):
                client.read_clock()


def test_fins_diag_cli_and_packaging_hooks(capsys: pytest.CaptureFixture[str]) -> None:
    with MockOmronFinsUdpServer() as srv:
        rc = fins_cli_main([
            "--ip", f"127.0.0.1:{srv.port}",
            "--status", "--clock", "--errors", "--read", "DM:100:3",
        ])
        assert rc == 0
        out = capsys.readouterr().out
        assert "Mode: RUN" in out
        assert "2026-12-15 09:58:30" in out
        assert "0x1234" in out

    assert fins_cli_main(["--read", "INVALID_SPEC"]) == 2

    spec_text = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    assert '"fins_diag"' in spec_text
    assert '"fins_diag_dialog"' in spec_text
    ps1_text = (ROOT_DIR / "scripts" / "package_release.ps1").read_text(encoding="utf-8")
    assert '"fins_diag.py"' in ps1_text
    assert '"fins_diag_tool.py"' in ps1_text


def test_fins_diag_dialog_sim_live_and_1024x720(qapp: Any, tmp_path: Path) -> None:
    from fins_diag_dialog import FinsDiagDialog
    from main import SoftHMIController

    # 1. Simulation Mode
    dlg_sim = FinsDiagDialog("192.168.250.1", sim_mode=True)
    assert "RUN" in dlg_sim.lbl_mode_pill.text()
    dlg_sim.run_query(read_memory=True)
    assert dlg_sim.tbl_memory.rowCount() == 8
    dlg_sim.close()

    # 2. Live loopback FINS server via QThread
    with MockOmronFinsUdpServer() as srv:
        dlg_live = FinsDiagDialog("127.0.0.1", sim_mode=False, port=srv.port)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and "RUN | RUN" not in dlg_live.lbl_mode_pill.text():
            qapp.processEvents()
            time.sleep(0.02)
        assert "RUN | RUN" in dlg_live.lbl_mode_pill.text()
        assert dlg_live.tbl_errors.rowCount() >= 1
        dlg_live.spin_addr.setValue(100)
        dlg_live.spin_count.setValue(3)
        dlg_live.run_query(read_memory=True)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and dlg_live.tbl_memory.rowCount() < 3:
            qapp.processEvents()
            time.sleep(0.02)
        assert dlg_live.tbl_memory.rowCount() == 3
        assert dlg_live.tbl_memory.item(0, 1).text() == "0x1234"
        dlg_live.close()

    # 3. Tab 3 launcher visibility at 1024x720 EN & ES
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.show()
        tab_main = ctrl.window.findChild(type(ctrl.window.tab_main), "tab_main")
        if tab_main is not None:
            tab_main.setCurrentIndex(2)
        for lang in ("en", "es"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.btn_fins_diag.isVisible() is True
            assert ctrl.btn_fins_diag.geometry().width() > 0
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()


def test_fins_diag_dialog_direct_usb_transport(qapp: Any, wait_until: Any) -> None:
    from usb_transport import MockUsbBench

    from fins_diag_dialog import FinsDiagDialog

    bench = MockUsbBench()

    # 1. Transport selector toggles line_ip / spin_port and Sim USB mode exercises FINS-over-USB
    dlg_sim = FinsDiagDialog("192.168.250.1", sim_mode=True)
    try:
        idx_usb = dlg_sim.cbo_transport.findData("usb")
        idx_udp = dlg_sim.cbo_transport.findData("udp")
        assert idx_usb >= 0 and idx_udp >= 0

        dlg_sim.cbo_transport.setCurrentIndex(idx_usb)
        assert dlg_sim.line_ip.isEnabled() is False
        assert dlg_sim.spin_port.isEnabled() is False
        dlg_sim.run_query(read_memory=True)
        assert "RUN | RUN" in dlg_sim.lbl_mode_pill.text()
        assert "[SIM USB]" in dlg_sim.lbl_clock_status.text()
        assert dlg_sim.tbl_memory.rowCount() == 8

        dlg_sim.cbo_transport.setCurrentIndex(idx_udp)
        assert dlg_sim.line_ip.isEnabled() is True
        assert dlg_sim.spin_port.isEnabled() is True
    finally:
        dlg_sim.close()

    # 2. Live Direct USB (NSX_CUSB) via background _FinsQueryThread
    dlg_usb = FinsDiagDialog(
        "192.168.250.1",
        sim_mode=False,
        transport_mode="usb",
        usb_enumerator=bench.devices,
        usb_transport_factory=bench.create_transport,
    )
    try:
        assert wait_until(lambda: "RUN | RUN" in dlg_usb.lbl_mode_pill.text() and dlg_usb.cbo_transport.isEnabled())
        assert "[USB]" in dlg_usb.lbl_clock_status.text()
        dlg_usb.spin_addr.setValue(100)
        dlg_usb.spin_count.setValue(3)
        dlg_usb.run_query(read_memory=True)
        assert wait_until(lambda: dlg_usb.tbl_memory.rowCount() == 3 and dlg_usb.cbo_transport.isEnabled())
        assert dlg_usb.tbl_memory.item(0, 0).text() == "DM100"
        assert dlg_usb.tbl_memory.item(0, 1).text() == "0x044C"
    finally:
        dlg_usb.close()

    # 3. Missing PLC USB device reports MODE: ERROR cleanly
    dlg_err = FinsDiagDialog(
        "192.168.250.1",
        sim_mode=False,
        transport_mode="usb",
        usb_enumerator=lambda: [],
        usb_transport_factory=bench.create_transport,
    )
    try:
        assert wait_until(lambda: "MODE: ERROR" in dlg_err.lbl_mode_pill.text() and dlg_err.cbo_transport.isEnabled())
        assert "NSX_CUSB" in dlg_err.lbl_status.text()
    finally:
        dlg_err.close()


def test_wave_c_fins_usb_error_log_malformed_packet_and_retranslate(qapp: Any, wait_until: Any) -> None:
    from plc_usb_direct import PlcUsbDirectClient
    from usb_transport import MockUsbBench, MockUsbTransport

    from fins_diag import FinsError
    from fins_diag_dialog import FinsDiagDialog

    # 1. PlcUsbDirectClient.read_error_log() over MockUsbBench
    bench = MockUsbBench()
    tr = bench.create_transport()
    tr.open(bench.devices()[1].interface_path)
    plc = PlcUsbDirectClient(tr)
    errs = plc.read_error_log()
    assert isinstance(errs, list)
    tr.close()

    # 2. Malformed FINS/USB response raises UsbTransportError
    tr_bad = MockUsbTransport(on_transact=lambda _tx: b"\x00\x01")
    tr_bad.open("mock://bad")
    plc_bad = PlcUsbDirectClient(tr_bad)
    with pytest.raises(FinsError):
        plc_bad.read_cpu_status()
    tr_bad.close()

    # 3. FinsDiagDialog reject() lifecycle, retranslate(), and 1024x720 geometry
    dlg = FinsDiagDialog("192.168.250.1", sim_mode=True)
    try:
        dlg.resize(900, 600)
        dlg.show()
        qapp.processEvents()
        dlg.retranslate("es")
        qapp.processEvents()
        assert "Transporte" in dlg.lbl_transport.text()
        assert dlg.btn_refresh.width() > 0 and dlg.btn_read_mem.width() > 0
        dlg.reject()
        assert not dlg.isVisible()
    finally:
        dlg.close()


def test_fins_diag_dialog_udp_only_when_usb_absent(
    qapp: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fins_diag_dialog

    monkeypatch.setattr(fins_diag_dialog, "_HAS_USB_DIRECT", False)
    dlg = fins_diag_dialog.FinsDiagDialog("192.168.250.1", sim_mode=True, transport_mode="usb")
    try:
        assert dlg.cbo_transport.count() == 1
        assert dlg.cbo_transport.currentData() == "udp"
        dlg.retranslate("es")
        assert dlg.cbo_transport.count() == 1
        assert "Ethernet" in dlg.cbo_transport.itemText(0)
    finally:
        dlg.close()
