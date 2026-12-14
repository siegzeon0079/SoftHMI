"""Role-based access policy for SoftHMI (Operator / Instructor / Engineer)."""

from __future__ import annotations

from dataclasses import dataclass

from i18n import t

ROLE_OPERATOR = "operator"
ROLE_INSTRUCTOR = "instructor"
ROLE_ENGINEER = "engineer"

VALID_ROLES = (ROLE_OPERATOR, ROLE_INSTRUCTOR, ROLE_ENGINEER)
ROLE_RANK = {
    ROLE_OPERATOR: 0,
    ROLE_INSTRUCTOR: 1,
    ROLE_ENGINEER: 2,
}
ROLE_LABELS = {
    ROLE_OPERATOR: "Operator",
    ROLE_INSTRUCTOR: "Instructor",
    ROLE_ENGINEER: "Engineer",
}
ROLE_SHORT_LABELS = {
    ROLE_OPERATOR: "Oper",
    ROLE_INSTRUCTOR: "Inst",
    ROLE_ENGINEER: "Eng",
}

DEFAULT_INSTRUCTOR_PIN = "1234"
DEFAULT_ENGINEER_PIN = "0000"


@dataclass(frozen=True)
class RolePermissions:
    """UI capabilities granted to an active SoftHMI user role."""

    can_edit_recipes: bool
    can_edit_scaling: bool
    can_edit_presets: bool
    can_edit_ack_policy: bool
    can_edit_connection: bool
    can_edit_tag_profile: bool
    can_load_smc2: bool
    can_write_drive_sdo: bool
    can_use_designer: bool


_PERMISSIONS: dict[str, RolePermissions] = {
    ROLE_OPERATOR: RolePermissions(
        can_edit_recipes=False,
        can_edit_scaling=False,
        can_edit_presets=False,
        can_edit_ack_policy=False,
        can_edit_connection=False,
        can_edit_tag_profile=False,
        can_load_smc2=False,
        can_write_drive_sdo=False,
        can_use_designer=False,
    ),
    ROLE_INSTRUCTOR: RolePermissions(
        can_edit_recipes=True,
        can_edit_scaling=True,
        can_edit_presets=True,
        can_edit_ack_policy=True,
        can_edit_connection=True,
        can_edit_tag_profile=False,
        can_load_smc2=False,
        can_write_drive_sdo=False,
        can_use_designer=False,
    ),
    ROLE_ENGINEER: RolePermissions(
        can_edit_recipes=True,
        can_edit_scaling=True,
        can_edit_presets=True,
        can_edit_ack_policy=True,
        can_edit_connection=True,
        can_edit_tag_profile=True,
        can_load_smc2=True,
        can_write_drive_sdo=True,
        can_use_designer=True,
    ),
}


def get_permissions(role: str) -> RolePermissions:
    """Return the ``RolePermissions`` for ``role`` (defaults to Operator if unknown)."""
    return _PERMISSIONS.get(str(role).lower(), _PERMISSIONS[ROLE_OPERATOR])


def get_role_label(role: str, lang: str | None = None) -> str:
    """Return localized display label for ``role``."""
    clean = str(role).lower()
    if clean in VALID_ROLES:
        return t(f"role.{clean}", lang=lang)
    return ROLE_LABELS.get(clean, role)


def get_role_short_label(role: str, lang: str | None = None) -> str:
    """Return localized compact button label for ``role``."""
    clean = str(role).lower()
    if clean in VALID_ROLES:
        return t(f"role.short.{clean}", lang=lang)
    return ROLE_SHORT_LABELS.get(clean, role)


def verify_role_switch(
    current_role: str,
    target_role: str,
    pin: str,
    instructor_pin: str = DEFAULT_INSTRUCTOR_PIN,
    engineer_pin: str = DEFAULT_ENGINEER_PIN,
) -> tuple[bool, str]:
    """Validate switching from ``current_role`` to ``target_role`` with ``pin``.

    Downgrading (or staying at the same rank) requires no PIN. Elevating to
    Instructor accepts either ``instructor_pin`` or ``engineer_pin``; elevating
    to Engineer requires ``engineer_pin``.
    """
    cur = str(current_role).lower()
    tgt = str(target_role).lower()
    if tgt not in VALID_ROLES:
        return False, f"Unknown role: {target_role}"

    cur_rank = ROLE_RANK.get(cur, 0)
    tgt_rank = ROLE_RANK[tgt]
    if tgt_rank <= cur_rank or tgt == ROLE_OPERATOR:
        return True, ""

    entered = str(pin)
    inst = str(instructor_pin or DEFAULT_INSTRUCTOR_PIN)
    eng = str(engineer_pin or DEFAULT_ENGINEER_PIN)

    if tgt == ROLE_INSTRUCTOR:
        if entered in (inst, eng):
            return True, ""
        return False, "Incorrect Instructor/Engineer PIN."

    if tgt == ROLE_ENGINEER:
        if entered == eng:
            return True, ""
        return False, "Incorrect Engineer PIN."

    return False, "Unsupported role transition."
