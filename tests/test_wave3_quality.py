"""Tests for Phase 10 Wave 3: CI/packaging, PLC parity, i18n persistence, CIP staggering, and refactoring."""

from __future__ import annotations

import logging
import os
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QMessageBox, QWidget

import aphyt_patch
import drive_params_dialog
import motion_simulator
import plc_worker
import sdo_mailbox
import smc2_dialog
import tag_profiles
import ui_customization
import ui_smc2_drives
import ui_units
from drive_diag_dialog import DriveDiagDialog
from g5_decoders import decode_diag_history_entry
from i18n import set_language, t
from main import SoftHMIController
from tag_profiles import (
    CORE_READ_KEYS,
    CRITICAL_OPTIONAL_READ_KEYS,
    DEFAULT_TAG_PROFILE,
    OPTIONAL_READ_KEYS,
    SLOW_TAGS_PER_TICK,
    TAG_PROFILES,
)
from tools import smc2_tool as st
from ui_admin import RoleSwitchDialog


def test_conftest_qapp_and_wait_until_fixtures(qapp: Any, wait_until: Any) -> None:
    """Shared qapp and wait_until fixtures pump Qt events cleanly."""
    assert qapp is not None
    counter = {"n": 0}

    def _step() -> bool:
        counter["n"] += 1
        return counter["n"] >= 3

    assert wait_until(_step, timeout_s=1.0, step_s=0.005) is True


def test_drive_diag_dialog_direct(qapp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Directly exercise DriveDiagDialog I/O badges, 10F3 history, touch probe, and callbacks."""
    calls: dict[str, list[Any]] = {
        "refresh": [],
        "reset": [],
        "clear": [],
        "merge": [],
        "arm_tp": [],
        "sim_latch": [],
        "read_tp": [],
    }
    dlg = DriveDiagDialog(
        node_adr=2,
        on_refresh=lambda n: calls["refresh"].append(n),
        on_error_reset=lambda n: calls["reset"].append(n),
        on_clear_history=lambda n: calls["clear"].append(n),
        on_merge_alarms=lambda entries: calls["merge"].append(len(entries)),
        on_arm_tp=lambda n: calls["arm_tp"].append(n),
        on_sim_latch=lambda: calls["sim_latch"].append(True),
        on_read_tp=lambda n: calls["read_tp"].append(n),
    )
    try:
        assert "Node 2" in dlg.lbl_node.text()
        dlg.set_node_adr(4)
        assert "Node 4" in dlg.lbl_node.text()

        # Offline -> all hardware buttons disabled
        dlg.set_permissions(can_write=True, is_online=False)
        assert not dlg.btn_refresh.isEnabled()
        assert not dlg.btn_error_reset.isEnabled()

        # Operator online -> refresh/read enabled, write buttons disabled
        dlg.set_permissions(can_write=False, is_online=True)
        assert dlg.btn_refresh.isEnabled()
        assert not dlg.btn_error_reset.isEnabled()
        assert not dlg.btn_arm_tp1.isEnabled()

        # Engineer online -> all action buttons enabled
        dlg.set_permissions(can_write=True, is_online=True)
        assert dlg.btn_error_reset.isEnabled()
        assert dlg.btn_clear_history.isEnabled()
        assert dlg.btn_arm_tp1.isEnabled()

        # Update I/O with STO active (SF1=0, SF2=0 -> bits 27,28 clear)
        dlg.update_drive_io(
            {
                "statusword": 0x0637,
                "statusword1": 0x0206,
                "digital_inputs": 0x00000003,
                "sysmac_error": 0,
            }
        )
        assert "Operation Enabled" in dlg.lbl_state_machine.text()
        assert "STO: ACTIVE" in dlg._io_labels["STO"].text()
        assert "POT: ON" in dlg._io_labels["POT"].text()
        assert "NOT: ON" in dlg._io_labels["NOT"].text()

        # Update I/O with STO safe (SF1=1, SF2=1 -> bits 27,28 set)
        dlg.update_drive_io(
            {
                "statusword": 0x0221,
                "statusword1": 0x0000,
                "digital_inputs": 0x18000000,
                "sysmac_error": 0,
            }
        )
        assert "STO: SAFE" in dlg._io_labels["STO"].text()

        # Touch Probe display + callbacks
        dlg.update_touch_probe({"status": 0x0002, "tp1_pos": 12345, "tp1_neg": -50, "tp2_pos": 0, "tp2_neg": 0})
        assert "0x0002" in dlg.lbl_tp_values.text()
        assert "12,345" in dlg.lbl_tp_values.text()
        dlg.btn_arm_tp1.click()
        dlg.btn_sim_latch.click()
        dlg.btn_read_tp.click()
        assert calls["arm_tp"] == [4]
        assert calls["sim_latch"] == [True]
        assert calls["read_tp"] == [4]

        # History table + merge + clear confirmation
        entry = decode_diag_history_entry(1, 0xF024)
        dlg.update_diag_history({"error_603f": 0, "sub_error_4001": 0xF024, "entries": [entry]})
        assert dlg.tbl_diag_history.rowCount() == 1
        assert dlg.btn_merge_alarms.isEnabled()
        dlg.btn_merge_alarms.click()
        assert calls["merge"] == [1]

        dlg.btn_refresh.click()
        dlg.btn_error_reset.click()
        assert calls["refresh"] == [4]
        assert calls["reset"] == [4]

        monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **kw: QMessageBox.StandardButton.Yes))
        dlg.btn_clear_history.click()
        assert calls["clear"] == [4]
    finally:
        dlg.close()


def test_spanish_labels_persist_across_telemetry_ticks_and_dialogs(
    tmp_path: Path, qapp: Any, wait_until: Any
) -> None:
    """Spanish status/warning/STO labels stay translated across 100 ms telemetry ticks and dialog bodies."""
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.apply_language("es", persist=False)
        ctrl.chk_sim_mode.setChecked(True)
        ctrl.btn_connect.click()

        assert wait_until(lambda: ctrl._last_snapshot is not None, timeout_s=3.0)
        assert ctrl.btn_connect.text() == t("btn.disconnect", lang="es")
        assert ctrl.lbl_sts_servo.text() == t("sts.disabled", lang="es")
        assert ctrl.lbl_sts_homed.text() == t("sts.not_homed", lang="es")
        assert ctrl.lbl_sts_busy.text() == t("sts.idle", lang="es")
        assert ctrl.lbl_g5_warn_banner.text() == t("g5.warn_none", lang="es")
        assert ctrl.lbl_g5_sto_pill.text() == t("g5.sto_safe", lang="es")

        # Turn Servo ON and verify Spanish ENABLED / button text persist across ticks
        ctrl.btn_servo_on.click()
        assert wait_until(
            lambda: ctrl._last_snapshot is not None and ctrl._last_snapshot.servo_on,
            timeout_s=3.0,
        )
        assert ctrl.lbl_sts_servo.text() == t("sts.enabled", lang="es")
        assert ctrl.btn_servo_on.text() == t("btn.servo_on", lang="es")

        # Dialog body controls render Spanish text when lang == 'es'
        diag = DriveDiagDialog(node_adr=1)
        role_dlg = RoleSwitchDialog("operator")
        try:
            assert diag.btn_refresh.text() == t("dlg.diag.refresh", lang="es")
            assert diag.btn_close.text() == t("dlg.common.close", lang="es")
            assert role_dlg.txt_pin.placeholderText() == t("dlg.role.pin_placeholder", lang="es")
        finally:
            diag.close()
            role_dlg.close()
    finally:
        set_language("en")
        ctrl.shutdown()


def test_smc2_tool_multi_pou_collision_and_schema_preservation(tmp_path: Path) -> None:
    """op_sync rejects multi-POU local collisions and preserves target Sysmac XML attributes & GUIDs."""
    nl = "\r\r\n"

    def _v160_var(name: str, dtype: str, group: str, vid: str, pub: str = "NoPublication") -> str:
        return (
            f'    <Variable Name="{name}" DataTypeName="{dtype}" Group="{group}" '
            f'NetworkPublication="{pub}" InitialValue="" Comment="" Retained="false" '
            f'IsConstant="false" CustomV160Attr="keep_me" Id="{vid}" />'
        )

    def _xml(group: str, items: list[str]) -> str:
        return (
            f'\ufeff<?xml version="1.0" encoding="utf-8"?>{nl}<data>{nl}'
            f'  <VariableGroup Name="{group}">{nl}{nl.join(items)}{nl}  </VariableGroup>{nl}</data>'
        )

    # 1) Multi-POU collision detection
    dup_proj = tmp_path / "multi_pou.smc2"
    with zipfile.ZipFile(dup_proj, "w") as zf:
        zf.writestr("g.xml", _xml("VAR_GLOBAL", [_v160_var("Axis0", "_sAXIS_REF", "VAR_GLOBAL", "11111111-1111-1111-1111-111111111111")]))
        zf.writestr("p1.xml", _xml("VAR", [_v160_var("mc_en", "BOOL", "VAR", "22222222-2222-2222-2222-222222222222")]))
        zf.writestr("p2.xml", _xml("VAR", [_v160_var("mc_en", "BOOL", "VAR", "33333333-3333-3333-3333-333333333333")]))
    tsv = tmp_path / "sync.tsv"
    tsv.write_text(
        "Name\tData Type\tInitial Value\tAT\tRetain\tConstant\tNetwork Publish\tComment\n"
        "mc_en\tBOOL\tTRUE\t\tFALSE\tFALSE\tPublish Only\t\n"
        "HMI_SDO_StrData\tSTRING[32]\t''\t\tFALSE\tFALSE\tPublish Only\tstr\n",
        encoding="utf-8",
    )
    with pytest.raises(st.Smc2Error, match="multiple POUs"):
        st.op_sync(st.Project(dup_proj), st.read_tsv(tsv), st.DEFAULT_PUBLISH_VALUE)

    # 2) Schema/attribute/GUID preservation + STRING[32] support
    ok_proj = tmp_path / "v160.smc2"
    orig_global_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    orig_local_id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    with zipfile.ZipFile(ok_proj, "w") as zf:
        zf.writestr("g.xml", _xml("VAR_GLOBAL", [_v160_var("Axis0", "_sAXIS_REF", "VAR_GLOBAL", orig_global_id)]))
        zf.writestr("p1.xml", _xml("VAR", [_v160_var("mc_en", "BOOL", "VAR", orig_local_id)]))

    out_proj = tmp_path / "v160_out.smc2"
    proj = st.Project(ok_proj)
    st.op_sync(proj, st.read_tsv(tsv), st.DEFAULT_PUBLISH_VALUE)
    proj.save(out_proj, force=True)

    after = st.Project(out_proj)
    g_raw = after.data["g.xml"].decode("utf-8-sig")
    assert 'CustomV160Attr="keep_me"' in g_raw
    assert orig_global_id in g_raw
    g_vars = {v.name: v for v in after.global_table().vars}
    assert g_vars["HMI_SDO_StrData"].data_type == "STRING[32]"
    assert g_vars["mc_en"].attrs["Id"] != orig_local_id
    loc_vars = {v.name: v for v in after.local_tables()[0].vars}
    assert loc_vars["mc_en"].group == "VAR_EXTERNAL"
    assert loc_vars["mc_en"].attrs["Id"] == orig_local_id


def test_st_and_tsv_parity_and_travel_blocked() -> None:
    """Verify HMI_Interface.st fbMoveAbs/FollowErr, TSV parity, and TelemetrySnapshot.travel_blocked."""
    st_txt = (ROOT_DIR / "sysmac_plc" / "HMI_Interface.st").read_text(encoding="utf-8")
    assert "mva_ErrID" in st_txt
    assert "mv_D    := mvr_D OR mva_D;" in st_txt
    assert "HMI_Act_FollowErr  := MC_Axis000.Cmd.Pos - MC_Axis000.Act.Pos;" in st_txt

    rows_main = st.read_tsv(ROOT_DIR / "sysmac_plc" / "TestLadder_GlobalVariables.tsv")
    names_main = {r["Name"] for r in rows_main}
    assert "HMI_Act_FollowErr" in names_main
    assert len(rows_main) == 50

    rows_sdo = st.read_tsv(ROOT_DIR / "sysmac_plc" / "SDO_Mailbox_GlobalVariables.tsv")
    names_sdo = {r["Name"] for r in rows_sdo}
    assert "HMI_SDO_StrData" in names_sdo
    assert len(rows_sdo) == 13

    rows_std = st.read_tsv(ROOT_DIR / "sysmac_plc" / "GlobalVariables_Sysmac.tsv")
    names_std = {r["Name"] for r in rows_std}
    expected_std = set(TAG_PROFILES["Standard (HMI_*)"].values()) | {"HMI_Sts_EStop", "HMI_Act_FollowErr"}
    assert expected_std <= names_std
    assert len(rows_std) == 50

    assert "sts_travel_blocked" in OPTIONAL_READ_KEYS
    worker = plc_worker.PlcWorker("192.168.250.1", sim_mode=False)
    raw = {TAG_PROFILES[DEFAULT_TAG_PROFILE]["sts_travel_blocked"]: True}
    snap = worker._build_snapshot(raw, 5.0)
    assert snap.travel_blocked is True


def test_aphyt_patch_version_warning(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    """aphyt_patch._check_aphyt_version() logs a warning for untested aphyt versions."""
    monkeypatch.setattr(aphyt_patch.importlib.metadata, "version", lambda _name: "9.9.9")
    with caplog.at_level(logging.WARNING, logger="softhmi.plc"):
        ver = aphyt_patch._check_aphyt_version()
    assert ver == "9.9.9"
    assert any("Untested aphyt version 9.9.9" in rec.message for rec in caplog.records)


def test_cip_poll_staggering_reduces_per_tick_reads() -> None:
    """Staggered CIP polling primes on tick 0 then reads at most SLOW_TAGS_PER_TICK slow tags per tick."""
    worker = plc_worker.PlcWorker("192.168.250.1", sim_mode=False)
    read_calls: list[str] = []

    class _FakeEip:
        def read_variable(self, name: str) -> Any:
            read_calls.append(name)
            return 0

    worker._eip = _FakeEip()
    worker._canonical_tags = {v.lower(): v for v in worker.tags.values()}

    # Tick 0: primes all tags
    raw0 = worker._read_live_tags()
    assert raw0 is not None
    tick0_reads = len(read_calls)

    # Ticks 1..4: read only core + critical optional + estop + <= SLOW_TAGS_PER_TICK staggered tags
    max_steady_reads = len(CORE_READ_KEYS) + len(CRITICAL_OPTIONAL_READ_KEYS) + 1 + SLOW_TAGS_PER_TICK
    for _ in range(4):
        read_calls.clear()
        raw_n = worker._read_live_tags()
        assert raw_n is not None
        assert len(read_calls) <= max_steady_reads
        assert len(read_calls) < tick0_reads
        # Cached slow tags still populate the returned dict
        assert worker.tags["fb_mv_done"] in raw_n
        assert worker.tags["sts_travel_blocked"] in raw_n

    # Safety-critical tag failure still returns None
    class _FailSafetyEip:
        def read_variable(self, name: str) -> Any:
            if name == worker.tags["sts_wd_trip"]:
                raise TimeoutError("timeout")
            return 0

    worker._eip = _FailSafetyEip()
    assert worker._read_live_tags() is None


def test_h20_split_modules_and_backwards_compatible_reexports() -> None:
    """H20 split modules are importable, backwards-compatible, and listed in SoftHMI.spec."""
    assert plc_worker.MotionSimulator is motion_simulator.MotionSimulator
    assert plc_worker.MultiAxisSimulator is motion_simulator.MultiAxisSimulator
    assert plc_worker.TelemetrySnapshot is tag_profiles.TelemetrySnapshot
    assert plc_worker.TAG_PROFILES is tag_profiles.TAG_PROFILES
    assert issubclass(plc_worker.PlcWorker, sdo_mailbox.SdoMailboxMixin)
    assert smc2_dialog.DriveParamsDialog is drive_params_dialog.DriveParamsDialog
    assert issubclass(SoftHMIController, ui_units.UnitsMixin)
    assert issubclass(SoftHMIController, ui_customization.CustomizationMixin)
    assert issubclass(SoftHMIController, ui_smc2_drives.Smc2DrivesMixin)

    spec_txt = (ROOT_DIR / "scripts" / "SoftHMI.spec").read_text(encoding="utf-8")
    for mod in (
        "aphyt_patch",
        "axis_dialog",
        "axis_manager",
        "drive_snapshots",
        "lab_report",
        "plc_worker",
        "tag_watch_dialog",
        "ui_axis",
        "tag_profiles",
        "motion_simulator",
        "sdo_mailbox",
        "ui_customization",
        "ui_units",
        "ui_smc2_drives",
        "drive_params_dialog",
    ):
        assert f'"{mod}"' in spec_txt, f"Missing {mod} in SoftHMI.spec hidden_imports"


def test_live_axis_status_updates_do_not_shift_layout_and_escape_groupbox_ampersands(
    qapp: Any,
    tmp_path: Path,
) -> None:
    """Changing live status text never shifts neighboring cards or motor gauge; '&' is escaped."""
    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        for size in ((1280, 800), (1024, 720)):
            ctrl.window.resize(*size)
            ctrl.show()
            qapp.processEvents()

            assert "&&" in ctrl.grp_axis_power.title()
            assert "&&" in ctrl.grp_motion_status.title()

            cards = [
                ctrl.window.findChild(QWidget, name)
                for name in ("grp_axis_power", "grp_jog_control", "grp_move_relative", "grp_motion_status")
            ] + [ctrl.frame_motor_visual]
            assert all(c is not None for c in cards)
            ctrl.lbl_sts_pos_quick.setText("0.0 pls")
            ctrl.lbl_sts_vel_quick.setText("0.0 pls/s (0.0 RPM)")
            qapp.processEvents()
            before = [c.geometry().getRect() for c in cards]

            ctrl.lbl_sts_pos_quick.setText("-4,447,753.18 mm")
            ctrl.lbl_sts_vel_quick.setText("-480,000.00 mm/s (-2,880.0 RPM)")
            qapp.processEvents()
            after = [c.geometry().getRect() for c in cards]

            assert after == before, f"Layout shifted at {size}: {before} -> {after}"
    finally:
        ctrl.shutdown()
        ctrl.window.close()


def test_connection_mode_selector_sync_roles_i18n_and_1024x720(qapp: Any, tmp_path: Path) -> None:
    """cbo_conn_mode syncs with chk_sim_mode, backend config, roles, i18n, and 1024x720 header."""
    from i18n import t
    from main import SoftHMIController
    from plc_transport import BACKEND_APHYT, BACKEND_NATIVE_CIP

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=tmp_path / "cfg.json",
        alarm_history_path=tmp_path / "alarms.json",
    )
    try:
        ctrl.window.resize(1024, 720)
        ctrl.show()
        qapp.processEvents()

        # 1. chk_sim_mode hidden; cbo_conn_mode visible with 3 options
        assert not ctrl.chk_sim_mode.isVisible()
        assert ctrl.cbo_conn_mode.isVisible()
        assert [ctrl.cbo_conn_mode.itemData(i) for i in range(ctrl.cbo_conn_mode.count())] == [
            "sim",
            BACKEND_NATIVE_CIP,
            BACKEND_APHYT,
        ]
        assert ctrl.cbo_conn_mode.currentData() == "sim"

        # 2. Selecting live backends updates chk_sim_mode, line_plc_ip, and connection_backend
        ctrl.set_user_role("engineer", persist=False)
        ctrl.cbo_conn_mode.setCurrentIndex(1)
        assert not ctrl.chk_sim_mode.isChecked()
        assert ctrl._config["connection_backend"] == BACKEND_NATIVE_CIP
        assert ctrl.line_plc_ip.isEnabled()

        ctrl.cbo_conn_mode.setCurrentIndex(2)
        assert not ctrl.chk_sim_mode.isChecked()
        assert ctrl._config["connection_backend"] == BACKEND_APHYT
        assert ctrl.line_plc_ip.isEnabled()

        ctrl.cbo_conn_mode.setCurrentIndex(0)
        assert ctrl.chk_sim_mode.isChecked()
        assert not ctrl.line_plc_ip.isEnabled()

        # 3. Programmatic chk_sim_mode toggles stay synced with cbo_conn_mode
        ctrl.chk_sim_mode.setChecked(False)
        assert ctrl.cbo_conn_mode.currentData() == BACKEND_APHYT
        ctrl.chk_sim_mode.setChecked(True)
        assert ctrl.cbo_conn_mode.currentData() == "sim"

        # 4. Role gating & connect/disconnect lock
        ctrl.set_user_role("operator", persist=False)
        assert not ctrl.cbo_conn_mode.isEnabled()
        ctrl.set_user_role("engineer", persist=False)
        assert ctrl.cbo_conn_mode.isEnabled()

        ctrl.btn_connect.click()
        qapp.processEvents()
        assert not ctrl.cbo_conn_mode.isEnabled()
        ctrl.btn_connect.click()
        qapp.processEvents()
        assert ctrl.cbo_conn_mode.isEnabled()

        # 5. Live EN/ES retranslation & 1024x720 top-bar clearance
        for lang in ("es", "en"):
            ctrl.apply_language(lang, persist=False)
            qapp.processEvents()
            assert ctrl.cbo_conn_mode.itemText(0) == t("conn_mode.sim", lang=lang)
            assert ctrl.cbo_conn_mode.itemText(1) == t("conn_mode.native_cip", lang=lang)
            assert ctrl.cbo_conn_mode.itemText(2) == t("conn_mode.aphyt", lang=lang)
            assert ctrl.cbo_conn_mode.width() > 0
            assert not ctrl.cbo_conn_mode.geometry().intersects(ctrl.line_plc_ip.geometry())
            assert not ctrl.cbo_conn_mode.geometry().intersects(ctrl.btn_connect.geometry())
    finally:
        ctrl.apply_language("en", persist=False)
        ctrl.shutdown()
        ctrl.window.close()
