"""Role-based access policy for SoftHMI (Operator / Instructor / Engineer)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from typing import Any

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
PIN_HASH_PREFIX = "pbkdf2_sha256$"
PIN_PBKDF2_ITERATIONS = 600_000
MIN_PIN_PBKDF2_ITERATIONS = 10_000
MAX_PIN_PBKDF2_ITERATIONS = 2_000_000


def is_pin_hashed(value: Any) -> bool:
    """Return True if ``value`` is a formatted ``pbkdf2_sha256$iter$salt$digest`` string."""
    if not isinstance(value, str) or not value.startswith(PIN_HASH_PREFIX):
        return False
    parts = value.split("$")
    if len(parts) != 4:
        return False
    _, iter_str, salt_hex, digest_hex = parts
    if not iter_str.isdigit() or int(iter_str) <= 0:
        return False
    if not salt_hex or not digest_hex:
        return False
    try:
        bytes.fromhex(salt_hex)
        bytes.fromhex(digest_hex)
    except ValueError:
        return False
    return True


def hash_pin(
    pin: str,
    *,
    salt_hex: str | None = None,
    iterations: int = PIN_PBKDF2_ITERATIONS,
) -> str:
    """Hash ``pin`` with PBKDF2-HMAC-SHA256 and a random salt (idempotent if already hashed)."""
    if is_pin_hashed(pin):
        return pin
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    iters = max(1, int(iterations))
    dk = hashlib.pbkdf2_hmac("sha256", str(pin).encode("utf-8"), salt, iters)
    return f"{PIN_HASH_PREFIX}{iters}${salt.hex()}${dk.hex()}"


def verify_pin(entered_pin: str, stored_pin: str) -> bool:
    """Verify ``entered_pin`` against a PBKDF2 hash or legacy plain-text PIN in constant time."""
    if is_pin_hashed(stored_pin):
        _, iter_str, salt_hex, expected_hex = stored_pin.split("$")
        try:
            salt = bytes.fromhex(salt_hex)
            iters = int(iter_str)
            if iters < MIN_PIN_PBKDF2_ITERATIONS or iters > MAX_PIN_PBKDF2_ITERATIONS:
                return False
            computed_hex = hashlib.pbkdf2_hmac(
                "sha256", str(entered_pin).encode("utf-8"), salt, iters
            ).hex()
        except (ValueError, TypeError):
            return False
        return hmac.compare_digest(computed_hex, expected_hex)
    return hmac.compare_digest(str(entered_pin), str(stored_pin))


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
        if verify_pin(entered, inst) or verify_pin(entered, eng):
            return True, ""
        return False, "Incorrect Instructor/Engineer PIN."

    if tgt == ROLE_ENGINEER:
        if verify_pin(entered, eng):
            return True, ""
        return False, "Incorrect Engineer PIN."

    return False, "Unsupported role transition."
