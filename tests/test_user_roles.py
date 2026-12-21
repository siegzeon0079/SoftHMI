"""Tests for Operator / Instructor / Engineer user roles and PIN verification."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from PySide6.QtWidgets import QApplication

from main import SoftHMIController
from user_roles import (
    ROLE_ENGINEER,
    ROLE_INSTRUCTOR,
    ROLE_OPERATOR,
    get_permissions,
    verify_role_switch,
)


def test_role_permissions_and_pin_verification() -> None:
    p_op = get_permissions(ROLE_OPERATOR)
    p_inst = get_permissions(ROLE_INSTRUCTOR)
    p_eng = get_permissions(ROLE_ENGINEER)

    assert not p_op.can_edit_recipes and not p_op.can_use_designer and not p_op.can_load_smc2 and not p_op.can_write_drive_sdo
    assert p_inst.can_edit_recipes and p_inst.can_edit_scaling and p_inst.can_edit_ack_policy
    assert not p_inst.can_use_designer and not p_inst.can_load_smc2 and not p_inst.can_edit_tag_profile and not p_inst.can_write_drive_sdo
    assert p_eng.can_use_designer and p_eng.can_load_smc2 and p_eng.can_edit_tag_profile and p_eng.can_write_drive_sdo

    # Downgrades succeed without PIN
    assert verify_role_switch(ROLE_ENGINEER, ROLE_OPERATOR, "")[0] is True
    assert verify_role_switch(ROLE_ENGINEER, ROLE_INSTRUCTOR, "")[0] is True

    # Elevations require matching PINs
    assert verify_role_switch(ROLE_OPERATOR, ROLE_INSTRUCTOR, "bad")[0] is False
    assert verify_role_switch(ROLE_OPERATOR, ROLE_INSTRUCTOR, "1234")[0] is True
    assert verify_role_switch(ROLE_OPERATOR, ROLE_INSTRUCTOR, "0000")[0] is True
    assert verify_role_switch(ROLE_INSTRUCTOR, ROLE_ENGINEER, "1234")[0] is False
    assert verify_role_switch(ROLE_INSTRUCTOR, ROLE_ENGINEER, "0000")[0] is True


def test_user_roles_controller_and_persistence(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    del app
    cfg_path = tmp_path / "cfg.json"
    alarm_path = tmp_path / "alarms.json"

    ctrl = SoftHMIController(
        save_on_exit=False,
        config_path=cfg_path,
        alarm_history_path=alarm_path,
    )
    try:
        assert ctrl._active_role == ROLE_ENGINEER
        assert ctrl.btn_operator_lock.text() == "Eng"

        # Drop to Operator (no PIN required)
        ok, _ = ctrl.switch_user_role(ROLE_OPERATOR, persist=True)
        assert ok is True
        assert ctrl._active_role == ROLE_OPERATOR
        assert ctrl.btn_operator_lock.text() == "Oper"
        assert not ctrl.btn_save_preset.isEnabled()
        assert not ctrl.btn_seq_add.isEnabled()
        assert not ctrl.chk_require_ack.isEnabled()
        assert not ctrl.btn_open_designer.isEnabled()
        assert not ctrl.btn_load_smc2.isEnabled()

        # Wrong PIN fails to elevate
        ok, err = ctrl.switch_user_role(ROLE_INSTRUCTOR, pin="9999", persist=True)
        assert ok is False and "PIN" in err
        assert ctrl._active_role == ROLE_OPERATOR

        # Elevate to Instructor with default Instructor PIN ("1234")
        ok, _ = ctrl.switch_user_role(ROLE_INSTRUCTOR, pin="1234", persist=True)
        assert ok is True
        assert ctrl._active_role == ROLE_INSTRUCTOR
        assert ctrl.btn_operator_lock.text() == "Inst"
        assert ctrl.btn_save_preset.isEnabled()
        assert ctrl.btn_seq_add.isEnabled()
        assert ctrl.chk_require_ack.isEnabled()
        assert ctrl.chk_sim_mode.isEnabled()
        assert not ctrl.btn_open_designer.isEnabled()
        assert not ctrl.btn_reload_ui.isEnabled()
        assert not ctrl.cbo_tag_profile.isEnabled()
        assert not ctrl.btn_load_smc2.isEnabled()

        # Instructor PIN cannot elevate to Engineer; Engineer PIN ("0000") succeeds
        ok, _ = ctrl.switch_user_role(ROLE_ENGINEER, pin="1234", persist=True)
        assert ok is False
        assert ctrl._active_role == ROLE_INSTRUCTOR

        ok, _ = ctrl.switch_user_role(ROLE_ENGINEER, pin="0000", persist=True)
        assert ok is True
        assert ctrl.btn_open_designer.isEnabled()
        assert ctrl.btn_load_smc2.isEnabled()
        assert ctrl.cbo_tag_profile.isEnabled()

        # Persist Instructor role for reload check
        assert ctrl.switch_user_role(ROLE_INSTRUCTOR, persist=True)[0] is True
    finally:
        ctrl.shutdown()

    ctrl2 = SoftHMIController(
        save_on_exit=False,
        config_path=cfg_path,
        alarm_history_path=alarm_path,
    )
    try:
        assert ctrl2._active_role == ROLE_INSTRUCTOR
        assert ctrl2.btn_operator_lock.text() == "Inst"
        assert ctrl2.btn_seq_add.isEnabled()
        assert not ctrl2.btn_open_designer.isEnabled()
    finally:
        ctrl2.shutdown()


def test_pbkdf2_iteration_cap_and_600k_default() -> None:
    import hashlib

    from user_roles import (
        PIN_PBKDF2_ITERATIONS,
        hash_pin,
        verify_pin,
    )

    assert PIN_PBKDF2_ITERATIONS == 600_000
    h_new = hash_pin("5678")
    assert h_new.startswith("pbkdf2_sha256$600000$")
    assert verify_pin("5678", h_new) is True
    assert verify_pin("0000", h_new) is False

    # Legacy 100,000-iteration hash remains valid
    salt = b"0123456789abcdef"
    dk_100k = hashlib.pbkdf2_hmac("sha256", b"4321", salt, 100_000).hex()
    h_100k = f"pbkdf2_sha256$100000${salt.hex()}${dk_100k}"
    assert verify_pin("4321", h_100k) is True

    # Out-of-bounds iteration counts (< 10,000 or > 2,000,000) are rejected immediately
    dk_low = hashlib.pbkdf2_hmac("sha256", b"4321", salt, 9_999).hex()
    assert verify_pin("4321", f"pbkdf2_sha256$9999${salt.hex()}${dk_low}") is False
    assert verify_pin("4321", f"pbkdf2_sha256$2000001${salt.hex()}${dk_100k}") is False
    assert verify_pin("4321", f"pbkdf2_sha256$999999999${salt.hex()}${dk_100k}") is False
