"""Offline unit & mocked-aphyt integration test suite (no PLC hardware required).

Run with:
    QT_QPA_PLATFORM=offscreen .venv/Scripts/python.exe tests/test_offline_suite.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import types
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from config_manager import DEFAULT_PRESETS, ConfigManager
from error_codes import decode_error_id, format_fault_banner
from plc_worker import TAG_PROFILES, PlcWorker, TelemetrySnapshot
from tools.plc_tag_checker import audit_tag_dictionary
from unit_scaler import MAX_MOTOR_RPM, UnitScaler


def test_error_codes() -> None:
    nj_info = decode_error_id(0x5430)
    assert nj_info is not None and "Software Limit" in nj_info.name
    g5_info = decode_error_id(0x1600)
    assert g5_info is not None and "Overload" in g5_info.name
    assert decode_error_id(0) is None
    assert decode_error_id(0x9999) is None

    assert format_fault_banner(False, False, 0) == "SYSTEM NORMAL — NO ACTIVE FAULTS"
    banner_known = format_fault_banner(True, False, 0x5430)
    assert "0x5430" in banner_known and "Software Limit" in banner_known
    banner_unknown = format_fault_banner(True, True, 0xABCD)
    assert "0xABCD" in banner_unknown and "G5 DRIVE FAULT" in banner_unknown
    print("[PASS] 1. ErrorID decoder & fault banner formatting")


def test_config_manager() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "softhmi_config.json"
        mgr = ConfigManager(cfg_path)
        defaults = mgr.load()
        assert defaults["plc_ip"] == "192.168.250.1"
        assert defaults["tag_profile"] == "Test Ladder (Section0)"
        assert set(DEFAULT_PRESETS.keys()).issubset(set(defaults["presets"].keys()))

        defaults["plc_ip"] = "192.168.250.99"
        defaults["display_unit"] = "mm"
        defaults["scales_by_unit"]["mm"] = 1000.0
        defaults["pulses_per_rev"] = 20_000.0
        defaults["presets"]["Lab Custom"] = {
            "distance": 12345.0,
            "velocity": 6789.0,
            "accel": 400.0,
            "decel": 400.0,
            "jerk": 0.0,
        }
        mgr.save(defaults)

        reloaded = mgr.load()
        assert reloaded["plc_ip"] == "192.168.250.99"
        assert reloaded["display_unit"] == "mm"
        assert reloaded["scales_by_unit"]["mm"] == 1000.0
        assert reloaded["pulses_per_rev"] == 20_000.0
        assert reloaded["presets"]["Lab Custom"]["distance"] == 12345.0

    # UnitScaler conversions & 3,000 RPM cap
    s_pls = UnitScaler("pls", 999.0, 10_000.0)
    assert s_pls.effective_scale == 1.0
    assert s_pls.to_display(500.0) == 500.0
    assert MAX_MOTOR_RPM == 3_000.0
    assert s_pls.max_vel_pls_s() == 500_000.0
    assert s_pls.to_rpm(500_000.0) == 3_000.0
    assert s_pls.clamp_vel_pls_s(999_999.0) == 500_000.0
    s_mm = UnitScaler("mm", 1000.0)
    assert s_mm.to_display(500_000.0) == 500.0
    assert s_mm.to_plc(4.5) == 4500.0
    s_rev = UnitScaler("rev", 10_000.0)
    assert s_rev.to_display(25_000.0) == 2.5
    assert s_rev.pos_decimals() == 3
    print("[PASS] 2. ConfigManager, UnitScaler, & 3,000 RPM cap")


def test_tag_auditor() -> None:
    expected = TAG_PROFILES["Test Ladder (Section0)"]
    present, missing = audit_tag_dictionary(set(expected.values()), expected)
    assert len(present) == len(expected) and len(missing) == 0

    subset = {"mc_en", "Lock1", "pwr_Status"}
    present2, missing2 = audit_tag_dictionary(subset, expected)
    assert len(present2) == 3
    assert len(missing2) == len(expected) - 3
    print("[PASS] 3. PLC tag dictionary auditor")


def test_mocked_live_plc_worker() -> None:
    """Exercise PlcWorker(sim_mode=False) against an in-memory mocked aphyt.omron."""
    events: dict[str, object] = {
        "connected_ip": None,
        "timeout": None,
        "updated_dict": False,
        "closed": False,
        "writes": [],
    }
    plc_mem: dict[str, object] = {
        "HMI_Act_Pos": 12345.0,
        "HMI_Act_Vel": 500.0,
        "HMI_Act_Torque": 18.5,
        "pwr_Status": True,
        "pwr_homed": True,
        "HMI_Sts_Busy": True,
        "HMI_Sts_AxisError": False,
        "HMI_Sts_DriveFault": False,
        "HMI_Sts_ErrorID": 0,
        "mc_en": True,
        "Lock1": True,
        "Pwr_Bsy": True,
        "Hm_D": True,
        "mv_D": False,
        # Intentionally omit optional tag 'mv_Ca' to verify graceful handling
    }

    class FakeNSeries:
        def connect_explicit(self, host: str, connection_timeout: float | None = None) -> None:
            events["connected_ip"] = host
            events["timeout"] = connection_timeout

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            events["updated_dict"] = True

        def read_variable(self, name: str):
            if name not in plc_mem:
                raise KeyError(f"Tag not published: {name}")
            return plc_mem[name]

        def write_variable(self, name: str, value) -> None:
            events["writes"].append((name, value))
            plc_mem[name] = value

        def close_explicit(self) -> None:
            events["closed"] = True

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeNSeries
    fake_aphyt.omron = fake_omron

    orig_aphyt = sys.modules.get("aphyt")
    orig_omron = sys.modules.get("aphyt.omron")
    sys.modules["aphyt"] = fake_aphyt
    sys.modules["aphyt.omron"] = fake_omron

    app = QApplication.instance() or QApplication(sys.argv)
    snapshots: list[TelemetrySnapshot] = []
    statuses: list[tuple[str, str]] = []

    worker = PlcWorker(
        ip_address="192.168.250.10",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.telemetry_updated.connect(snapshots.append)
    worker.connection_changed.connect(lambda k, t: statuses.append((k, t)))

    try:
        worker.start()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and len(snapshots) < 2:
            app.processEvents()
            time.sleep(0.02)

        assert len(snapshots) >= 2, "Expected telemetry snapshots from mocked live PLC"
        snap = snapshots[-1]
        assert snap.actual_pos == 12345.0
        assert snap.actual_vel == 500.0
        assert snap.servo_on is True
        assert snap.lock1 is True
        assert snap.pwr_busy is True

        worker.enqueue_move_relative(500_000.0, 1_000_000.0, 500.0, 500.0, 0.0)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            app.processEvents()
            if plc_mem.get("HMI_Param_TargetPos") == 500_000.0 and plc_mem.get("HMI_Cmd_MoveRel") is True:
                break
            time.sleep(0.02)

        assert plc_mem.get("HMI_Param_TargetPos") == 500_000.0
        assert plc_mem.get("HMI_Param_TargetVel") == 500_000.0  # clamped to 3,000 RPM max
        assert plc_mem.get("HMI_Param_Accel") == 500.0
        assert plc_mem.get("HMI_Param_Decel") == 500.0
        assert plc_mem.get("HMI_Param_Jerk") == 0.0
        assert plc_mem.get("HMI_Cmd_MoveRel") is True

        worker.stop_worker()
        worker.wait(2000)

        assert events["connected_ip"] == "192.168.250.10"
        assert events["timeout"] == 3.0
        assert events["updated_dict"] is True
        assert events["closed"] is True
        assert plc_mem.get("HMI_Cmd_JogFwd") is False
        assert plc_mem.get("HMI_Cmd_JogRev") is False
        assert ("connected", "● CONNECTED (192.168.250.10)") in statuses
        print("[PASS] 4. Mocked aphyt live PlcWorker lifecycle, reads, writes, & teardown")
    finally:
        if worker.isRunning():
            worker.stop_worker()
            worker.wait(2000)
        if orig_aphyt is not None:
            sys.modules["aphyt"] = orig_aphyt
        else:
            sys.modules.pop("aphyt", None)
        if orig_omron is not None:
            sys.modules["aphyt.omron"] = orig_omron
        else:
            sys.modules.pop("aphyt.omron", None)


def test_worker_reconnects_after_link_loss() -> None:
    """A dropped link triggers reconnect with backoff and discards stale queued writes."""
    state = {"fail_reads": False, "connects": 0, "writes": []}
    plc_mem: dict[str, object] = {
        "HMI_Act_Pos": 1.0, "HMI_Act_Vel": 0.0, "HMI_Act_Torque": 0.0, "pwr_Status": True,
        "pwr_homed": True, "HMI_Sts_Busy": False, "HMI_Sts_AxisError": False,
        "HMI_Sts_DriveFault": False, "HMI_Sts_ErrorID": 0, "mc_en": True, "Lock1": True,
        "Pwr_Bsy": False, "Hm_D": True, "mv_D": False,
    }

    class FakeNSeries:
        def connect_explicit(self, host: str, connection_timeout: float | None = None) -> None:
            state["connects"] += 1
            state["fail_reads"] = False

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def read_variable(self, name: str):
            if state["fail_reads"]:
                raise ConnectionError("link down")
            if name not in plc_mem:
                raise KeyError(name)
            return plc_mem[name]

        def write_variable(self, name: str, value) -> None:
            state["writes"].append((name, value))

        def close_explicit(self) -> None:
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeNSeries
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron

    app = QApplication.instance() or QApplication(sys.argv)
    statuses: list[str] = []
    worker = PlcWorker(
        ip_address="192.168.250.10",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.RECONNECT_INITIAL_S = 0.05
    worker.connection_changed.connect(lambda k, t: statuses.append(k))
    try:
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and "connected" not in statuses:
            app.processEvents()
            time.sleep(0.02)
        assert state["connects"] == 1

        state["fail_reads"] = True
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline and state["connects"] < 2:
            app.processEvents()
            time.sleep(0.02)
        assert state["connects"] >= 2, "Worker did not reconnect"
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and statuses.count("connected") < 2:
            app.processEvents()
            time.sleep(0.02)
        assert "error" in statuses
        assert statuses.count("connected") >= 2, statuses
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)
    print("[PASS] 4b. PlcWorker auto-reconnect after link loss")


def test_simulator_watchdog_trip_and_recovery() -> None:
    """Stale heartbeat stops the axis and clears jog commands; resumed heartbeat recovers."""
    from plc_worker import MotionSimulator

    sim = MotionSimulator(TAG_PROFILES["Test Ladder (Section0)"])
    t = sim.t
    sim.write(t["cmd_servo_on"], True)
    sim.write(t["param_target_vel"], 1000.0)
    sim.write(t["heartbeat"], 1)
    sim.step(0.1)
    sim.write(t["cmd_jog_fwd"], True)
    for _ in range(5):
        sim.write(t["heartbeat"], sim.tags[t["heartbeat"]] + 1)
        sim.step(0.1)
    assert sim.tags[t["act_vel"]] > 0.0 and not sim.tags[t["sts_wd_trip"]]

    # Heartbeat stops (PC lost) while jog is still commanded
    for _ in range(15):
        sim.step(0.1)
    assert sim.tags[t["sts_wd_trip"]] is True
    assert sim.tags[t["cmd_jog_fwd"]] is False, "PLC must drop the stale jog command"
    for _ in range(20):
        sim.step(0.1)
    assert abs(sim.tags[t["act_vel"]]) < 0.5, "axis must be stopped after watchdog trip"

    # Heartbeat resumes: trip clears, but the axis must not restart by itself
    sim.write(t["heartbeat"], sim.tags[t["heartbeat"]] + 1)
    sim.step(0.1)
    assert sim.tags[t["sts_wd_trip"]] is False
    for _ in range(5):
        sim.write(t["heartbeat"], sim.tags[t["heartbeat"]] + 1)
        sim.step(0.1)
    assert abs(sim.tags[t["act_vel"]]) < 0.5
    print("[PASS] 4c. Simulator watchdog trip & safe recovery")


def test_worker_writes_heartbeat_and_clears_commands_on_connect() -> None:
    """Live worker increments HMI_Heartbeat and forces motion commands FALSE on connect."""
    mem: dict[str, object] = {
        "HMI_Act_Pos": 0.0, "HMI_Act_Vel": 0.0, "HMI_Act_Torque": 0.0, "pwr_Status": False,
        "pwr_homed": False, "HMI_Sts_Busy": False, "HMI_Sts_AxisError": False,
        "HMI_Sts_DriveFault": False, "HMI_Sts_ErrorID": 0,
        "HMI_Cmd_JogFwd": True,  # stale value left in the PLC
    }

    class Fake:
        def connect_explicit(self, host, connection_timeout=None):
            pass

        def register_session(self):
            pass

        def update_variable_dictionary(self):
            pass

        def read_variable(self, name):
            return mem[name]

        def write_variable(self, name, value):
            mem[name] = value

        def close_explicit(self):
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = Fake
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron
    app = QApplication.instance() or QApplication(sys.argv)
    worker = PlcWorker(
        ip_address="192.168.250.10",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    try:
        worker.start()
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline and int(mem.get("HMI_Heartbeat", 0) or 0) < 3:
            app.processEvents()
            time.sleep(0.02)
        assert int(mem.get("HMI_Heartbeat", 0)) >= 3, "heartbeat must increment every poll"
        assert mem["HMI_Cmd_JogFwd"] is False, "stale jog command must be cleared on connect"
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)
    print("[PASS] 4d. Live heartbeat write & stale-command clear on connect")


def test_designer_and_topology_widget() -> None:
    from PySide6.QtWidgets import QApplication

    from designer_launcher import ensure_editable_ui_files, find_designer_executable
    from hmi_widgets import HardwareTopologyWidget

    designer_exe = find_designer_executable()
    assert designer_exe is not None and designer_exe.exists(), (
        f"Expected PySide6 designer.exe to exist: {designer_exe}"
    )

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        target_ui = ensure_editable_ui_files(
            tmp_dir,
            ROOT_DIR / "main_window.ui",
            ROOT_DIR / "styles.qss",
        )
        assert target_ui.exists()
        assert (tmp_dir / "styles.qss").exists()

    app = QApplication.instance() or QApplication(sys.argv)
    del app
    topo = HardwareTopologyWidget()
    topo.resize(900, 120)
    topo.update_state(
        conn_state="sim",
        ip_address="192.168.250.1",
        poll_ms=2.4,
        plc_run=True,
        ecat_ok=True,
        drv_main_pwr=True,
        drv_ready=True,
        servo_on=True,
        drive_fault=False,
        axis_error=False,
        error_id=0,
        drv_pot=False,
        drv_not=False,
        busy=True,
        homed=True,
        torque=14.5,
    )
    pix = topo.grab()
    assert not pix.isNull()
    print("[PASS] 5. Qt Designer locator, editable UI helper, & HardwareTopologyWidget render")


def test_hmi_designer_studio() -> None:
    from config_manager import DEFAULT_UI_CUSTOMIZATION
    from hmi_designer import HMI_THEMES, HmiDesignerDialog, generate_theme_qss

    base_qss = (ROOT_DIR / "styles.qss").read_text(encoding="utf-8")
    for theme_name in HMI_THEMES:
        qss = generate_theme_qss(base_qss, theme_name, font_size=15, touch_mode=True)
        assert "QMainWindow" in qss
        assert "min-height: 46px" in qss

    app = QApplication.instance() or QApplication(sys.argv)
    del app
    dlg = HmiDesignerDialog(DEFAULT_UI_CUSTOMIZATION, {"btn_home": "HOME AXIS"})
    collected = dlg.collect_config()
    assert collected["theme"] == "Dark Slate (Default)"
    assert len(collected["card_order"]) == 4

    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "softhmi_config.json"
        mgr = ConfigManager(cfg_path)
        data = mgr.load()
        data["ui_customization"]["theme"] = "Omron NA-Soft Blue"
        data["ui_customization"]["touch_mode"] = True
        mgr.save(data)
        reloaded = mgr.load()
        assert reloaded["ui_customization"]["theme"] == "Omron NA-Soft Blue"
        assert reloaded["ui_customization"]["touch_mode"] is True

    print("[PASS] 6. HMI Designer Studio themes, dialog, & ui_customization persistence")


def test_sequence_runner_and_recipes() -> None:
    from sequence_runner import (
        SequenceRunner,
        SequenceStep,
        load_sequence_json,
        save_sequence_json,
    )

    steps = [
        SequenceStep("Home"),
        SequenceStep("MoveRelative", distance_pls=5_000.0, velocity_pls=10_000.0),
        SequenceStep("Dwell", dwell_s=0.25),
    ]
    runner = SequenceRunner()
    runner.start(steps, loop=True, now=0.0)

    def _snap(
        *,
        servo_on: bool = True,
        homed: bool = False,
        busy: bool = False,
        home_done: bool = False,
        move_done: bool = False,
        axis_error: bool = False,
        error_id: int = 0,
    ) -> TelemetrySnapshot:
        return TelemetrySnapshot(
            timestamp=0.0,
            actual_pos=0.0,
            actual_vel=0.0,
            actual_torque=0.0,
            servo_on=servo_on,
            homed=homed,
            busy=busy,
            axis_error=axis_error,
            drive_fault=False,
            error_id=error_id,
            fault_message="",
            poll_ms=100.0,
            home_done=home_done,
            move_done=move_done,
        )

    snap_ready = _snap(servo_on=True, homed=False, busy=False)
    cmd1 = runner.tick(snap_ready, now=0.05)
    assert cmd1 == {"action": "home"}
    runner.tick(_snap(servo_on=True, busy=True), now=0.10)
    cmd2 = runner.tick(_snap(servo_on=True, homed=True, home_done=True, busy=False), now=0.20)
    # Step advanced to MoveRelative; next tick dispatches move_rel
    assert cmd2 is None
    cmd2_exec = runner.tick(_snap(servo_on=True, homed=True, busy=False), now=0.25)
    assert cmd2_exec is not None and cmd2_exec["action"] == "move_rel"
    runner.tick(_snap(servo_on=True, homed=True, busy=True), now=0.30)
    runner.tick(_snap(servo_on=True, homed=True, move_done=True, busy=False), now=0.40)
    # Dwell 0.25s -> should wrap back to step 0 (cycle_count == 1)
    assert runner.tick(_snap(servo_on=True, homed=True, busy=False), now=0.50) is None
    assert runner.current_index == 2
    runner.tick(_snap(servo_on=True, homed=True, busy=False), now=0.70)
    assert runner.cycle_count == 1 and runner.current_index == 0

    # Fault abort
    runner.tick(_snap(servo_on=True, axis_error=True, error_id=0x5430), now=0.75)
    assert runner.state == "FAULTED"

    with tempfile.TemporaryDirectory() as tmp:
        recipe_path = Path(tmp) / "recipe.json"
        save_sequence_json(recipe_path, steps)
        loaded = load_sequence_json(recipe_path)
        assert len(loaded) == 3 and loaded[1].distance_pls == 5_000.0

    print("[PASS] 7. SequenceRunner state machine, loop wrap, fault abort, & JSON recipes")


def test_config_bundle_and_lock() -> None:
    import json

    from user_roles import is_pin_hashed, verify_pin

    with tempfile.TemporaryDirectory() as tmp:
        mgr = ConfigManager(Path(tmp) / "softhmi_config.json")
        cfg = mgr.load()
        cfg["operator_lock"] = {"enabled": True, "pin": "9876"}
        cfg["ui_customization"]["theme"] = "Control Room Amber"
        bundle_path = Path(tmp) / "classroom_bundle.json"
        mgr.export_bundle(bundle_path, cfg)
        raw_stripped = json.loads(bundle_path.read_text(encoding="utf-8"))
        assert "pin" not in raw_stripped.get("operator_lock", {})
        assert "instructor_pin" not in raw_stripped.get("user_roles", {})
        assert "engineer_pin" not in raw_stripped.get("user_roles", {})

        mgr.export_bundle(bundle_path, cfg, include_pins=True)
        imported = mgr.import_bundle(bundle_path)
        assert imported["operator_lock"]["enabled"] is True
        assert is_pin_hashed(imported["operator_lock"]["pin"])
        assert verify_pin("9876", imported["operator_lock"]["pin"])
        assert imported["ui_customization"]["theme"] == "Control Room Amber"
    print("[PASS] 8. ConfigManager setup bundle export/import & operator_lock persistence")


def test_tag_audit_and_travel_bar() -> None:
    from hmi_widgets import AxisTravelBarWidget
    from tag_audit_dialog import TagAuditDialog, run_tag_audit

    expected = TAG_PROFILES["Test Ladder (Section0)"]
    res = run_tag_audit("192.168.250.1", "Test Ladder (Section0)", sim_mode=True)
    assert res["ok"] is True
    assert len(res["present"]) == len(expected) and len(res["missing"]) == 0

    app = QApplication.instance() or QApplication(sys.argv)
    del app
    dlg = TagAuditDialog("192.168.250.1", "Test Ladder (Section0)", sim_mode=True)
    assert dlg.tbl_tags.rowCount() == len(expected)

    bar = AxisTravelBarWidget()
    bar.resize(400, 42)
    bar.update_state(pos_pls=125_000.0, limit_pls=5_000_000.0, display_scale=1000.0, unit="mm", homed=True)
    assert not bar.grab().isNull()
    print("[PASS] 9. In-app TagAuditDialog & AxisTravelBarWidget")


def test_cip_word_bytes_and_case_insensitive_tag_resolution() -> None:
    """Verify aphyt WORD bytes decoding and case-insensitive NJ301 tag resolution."""
    from plc_worker import _cip_to_int
    from tools.plc_tag_checker import audit_tag_dictionary

    assert _cip_to_int(b"\x00\x00") == 0
    assert _cip_to_int(b"\x30\x54") == 0x5430

    expected = TAG_PROFILES["Test Ladder (Section0)"]
    plc_vars = {tag for tag in expected.values()}
    plc_vars.discard("mc_en")
    plc_vars.discard("Pwr_Bsy")
    plc_vars.discard("Pwr_Err")
    plc_vars.discard("Pwr_ErrID")
    plc_vars.update({"MC_en", "pwr_Bsy", "pwr_Err", "pwr_ErrID"})
    present, missing = audit_tag_dictionary(plc_vars, expected)
    assert len(missing) == 0
    assert len(present) == len(expected)

    plc_mem: dict[str, object] = {
        "HMI_Act_Pos": 123.0,
        "HMI_Act_Vel": 0.0,
        "HMI_Act_Torque": 0.0,
        "pwr_Status": False,
        "pwr_homed": False,
        "HMI_Sts_Busy": False,
        "HMI_Sts_AxisError": True,
        "HMI_Sts_DriveFault": False,
        "HMI_Sts_ErrorID": b"\x30\x54",
        "MC_en": False,
        "pwr_Bsy": True,
        "pwr_Err": False,
        "pwr_ErrID": b"\x00\x00",
    }

    class FakeCaseNSeries:
        def connect_explicit(self, host: str, connection_timeout: float | None = None) -> None:
            pass

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def user_variable_list(self) -> list[str]:
            return list(plc_mem.keys())

        def read_variable(self, name: str):
            return plc_mem[name]

        def write_variable(self, name: str, value) -> None:
            plc_mem[name] = value

        def close_explicit(self) -> None:
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeCaseNSeries
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron

    app = QApplication.instance() or QApplication(sys.argv)
    snaps: list[TelemetrySnapshot] = []
    worker = PlcWorker(
        ip_address="192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.telemetry_updated.connect(snaps.append)
    try:
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not snaps:
            app.processEvents()
            time.sleep(0.02)
        assert snaps, "PlcWorker should emit TelemetrySnapshot even with bytes WORD & differing tag case"
        assert snaps[0].error_id == 0x5430
        assert snaps[0].mc_en is False
        assert snaps[0].pwr_busy is True
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)
    print("[PASS] 10. CIP WORD bytes & case-insensitive tag resolution")


def test_aphyt_patch_per_loop_lock_and_reply_timeout() -> None:
    import asyncio
    pytest.importorskip("aphyt")
    from aphyt.eip import eip as eip_mod

    from aphyt_patch import patch_aphyt_eip

    assert patch_aphyt_eip(connect_timeout=0.5, reply_timeout=0.15) is True

    class _DummyWriter:
        def write(self, _data: bytes) -> None:
            pass

        async def drain(self) -> None:
            pass

    class _StalledReader:
        async def readexactly(self, n: int) -> bytes:
            await asyncio.sleep(5.0)
            return b"\x00" * n

    class _DummyMsg:
        def context_integer(self) -> int:
            return 123

        def bytes(self) -> bytes:
            return b"\x00" * 24

    async def _attempt() -> None:
        disp = eip_mod.AsyncEIPConnectedCommandMixin()
        disp.stream_writer = _DummyWriter()
        disp.stream_reader = _StalledReader()
        await disp.get_response(_DummyMsg())

    for _ in range(2):
        t0 = time.monotonic()
        try:
            asyncio.run(_attempt())
            raise AssertionError("Expected TimeoutError on stalled CIP reply")
        except TimeoutError:
            assert (time.monotonic() - t0) < 1.0
    print("[PASS] 11. aphyt_patch per-loop Lock and CIP reply timeout")


def test_toggle_holdoff_prevents_stale_snapback_and_warns_on_rejection(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from main import SoftHMIController
    from plc_worker import TelemetrySnapshot

    app = QApplication.instance() or QApplication(sys.argv)
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    writes: list[tuple[str, object]] = []

    class _DummyWorker:
        def enqueue_write(self, key: str, value: object) -> None:
            writes.append((key, value))

        def stop_worker(self) -> None:
            pass

        def wait(self, _ms: int = 0) -> bool:
            return True

    def _snap(**kw: object) -> TelemetrySnapshot:
        base: dict[str, object] = {
            "timestamp": 1.0,
            "actual_pos": 0.0,
            "actual_vel": 0.0,
            "actual_torque": 0.0,
            "servo_on": False,
            "homed": False,
            "busy": False,
            "axis_error": False,
            "drive_fault": False,
            "error_id": 0,
            "fault_message": "",
            "poll_ms": 5.0,
            "mc_en": True,
            "startpg": False,
        }
        base.update(kw)
        return TelemetrySnapshot(**base)  # type: ignore[arg-type]

    try:
        ctrl.worker = _DummyWorker()  # type: ignore[assignment]
        ctrl._set_motion_controls_enabled(True)
        ctrl.btn_mc_enable.setChecked(True)

        # User clicks MC ENABLE -> unchecked (False), enqueues False write
        ctrl.btn_mc_enable.click()
        app.processEvents()
        assert writes[-1] == ("cmd_mc_en", False)
        assert ctrl.btn_mc_enable.isChecked() is False

        # Stale in-flight telemetry still reports mc_en=True -> holdoff keeps False
        ctrl._on_telemetry_updated(_snap(mc_en=True))
        assert ctrl.btn_mc_enable.isChecked() is False

        # Confirming telemetry arrives -> clears pending holdoff
        ctrl._on_telemetry_updated(_snap(mc_en=False))
        assert "mc_en" not in ctrl._pending_toggle_writes
        assert ctrl.btn_mc_enable.isChecked() is False

        # Expired pending toggle -> reverts button and logs WARN alarm
        ctrl._pending_toggle_writes["mc_en"] = (True, time.monotonic() - 0.1)
        ctrl._on_telemetry_updated(_snap(mc_en=False))
        assert ctrl.btn_mc_enable.isChecked() is False
        assert any(
            row.level == "WARN" and "MC ENABLE did not stick" in row.message
            for row in ctrl._alarm_mgr.records
        )
    finally:
        ctrl.worker = None
        ctrl.shutdown()
    print("[PASS] 12. Toggle button holdoff & PLC rejection warning")


def test_toggle_write_readback_warning() -> None:
    import types

    from PySide6.QtWidgets import QApplication

    from plc_worker import PlcWorker

    mem: dict[str, object] = {
        "HMI_Act_Pos": 0.0, "HMI_Act_Vel": 0.0, "HMI_Act_Torque": 0.0,
        "pwr_Status": False, "pwr_homed": False, "HMI_Sts_Busy": False,
        "HMI_Sts_AxisError": False, "HMI_Sts_DriveFault": False, "HMI_Sts_ErrorID": b"\x00\x00",
        "HMI_Heartbeat": 0, "HMI_Cmd_JogFwd": False, "HMI_Cmd_JogRev": False,
        "HMI_Cmd_MoveRel": False, "HMI_Cmd_MoveAbs": False, "HMI_Cmd_Home": False,
        "MC_en": False, "startpg": False,
    }

    class FakeForcedNSeries:
        def connect_explicit(self, host: str, connection_timeout: float | None = None) -> None:
            pass

        def register_session(self) -> None:
            pass

        def update_variable_dictionary(self) -> None:
            pass

        def user_variable_list(self) -> list[str]:
            return list(mem.keys())

        def read_variable(self, name: str) -> object:
            return mem[name]

        def write_variable(self, name: str, value: object) -> None:
            if name == "MC_en":
                return  # Simulate forced/overwritten tag staying False on PLC
            mem[name] = value

        def close_explicit(self) -> None:
            pass

    fake_aphyt = types.ModuleType("aphyt")
    fake_omron = types.ModuleType("aphyt.omron")
    fake_omron.NSeries = FakeForcedNSeries
    fake_aphyt.omron = fake_omron
    orig = (sys.modules.get("aphyt"), sys.modules.get("aphyt.omron"))
    sys.modules["aphyt"], sys.modules["aphyt.omron"] = fake_aphyt, fake_omron

    app = QApplication.instance() or QApplication(sys.argv)
    logs: list[str] = []
    snaps: list[TelemetrySnapshot] = []
    worker = PlcWorker(
        ip_address="192.168.250.1",
        sim_mode=False,
        tag_profile="Test Ladder (Section0)",
        connection_backend="aphyt",
    )
    worker.log_message.connect(logs.append)
    worker.telemetry_updated.connect(snaps.append)
    try:
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not snaps:
            app.processEvents()
            time.sleep(0.02)
        worker.enqueue_write("cmd_mc_en", True)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not any("Toggle write did not stick (MC_en)" in m for m in logs):
            app.processEvents()
            time.sleep(0.02)
        assert any("Toggle write did not stick (MC_en)" in m for m in logs), f"Got logs: {logs}"
    finally:
        worker.stop_worker()
        worker.wait(2000)
        for name, mod in zip(("aphyt", "aphyt.omron"), orig, strict=True):
            if mod is not None:
                sys.modules[name] = mod
            else:
                sys.modules.pop(name, None)
    print("[PASS] 13. Toggle write readback verification warning")


def main() -> int:
    test_error_codes()
    test_config_manager()
    test_tag_auditor()
    test_mocked_live_plc_worker()
    test_worker_reconnects_after_link_loss()
    test_simulator_watchdog_trip_and_recovery()
    test_worker_writes_heartbeat_and_clears_commands_on_connect()
    test_designer_and_topology_widget()
    test_hmi_designer_studio()
    test_sequence_runner_and_recipes()
    test_config_bundle_and_lock()
    test_tag_audit_and_travel_bar()
    print("\nAll offline unit & mocked-PLC tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
