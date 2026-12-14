"""Unit tests for g5_catalog.py (Accurax G5 models, CoE objects, and Unit Version decoder)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from g5_catalog import (
    G5_PRODUCT_CODES,
    G5_VENDOR_ID,
    decode_unit_version,
    lookup_coe_object,
    lookup_drive_by_model,
    lookup_drive_by_product_code,
    validate_motor_drive_pairing,
)


def test_product_code_and_model_lookups() -> None:
    assert G5_VENDOR_ID == 0x00000083
    assert len(G5_PRODUCT_CODES) == 23

    kn02h = lookup_drive_by_product_code(0x00000006)
    assert kn02h is not None
    assert kn02h.model == "R88D-KN02H-ECT"
    assert kn02h.rated_watts == 200
    assert "200 VAC" in kn02h.voltage_spec

    # 100 V and 400 V spot checks
    assert lookup_drive_by_product_code(0x00000001).model == "R88D-KNA5L-ECT"
    assert lookup_drive_by_product_code(0x0000005F).model == "R88D-KN150F-ECT"
    assert lookup_drive_by_product_code(0xDEADBEEF) is None

    # Model string normalization (hyphen-insensitive, case-insensitive)
    assert lookup_drive_by_model("R88DKN02HECT") == kn02h
    assert lookup_drive_by_model("r88d-kn02h-ect") == kn02h
    assert lookup_drive_by_model("unknown-drive") is None


def test_motor_drive_pairing_validation() -> None:
    ok, msg = validate_motor_drive_pairing("R88D-KN02H-ECT", "R88M-K20030H-BS2")
    assert ok is True
    assert "200 W" in msg

    ok_abs, _ = validate_motor_drive_pairing("R88DKN02HECT", "R88M-K20030T-S2")
    assert ok_abs is True

    bad, err_msg = validate_motor_drive_pairing("R88D-KN02H-ECT", "R88M-K40030H-BS2")
    assert bad is False
    assert "R88M-K20030H" in err_msg


def test_coe_object_dictionary_metadata() -> None:
    pid = lookup_coe_object(0x1018, 2)
    assert pid is not None and pid.data_type == "U32" and pid.access == "RO"

    store = lookup_coe_object(0x1010, 1)
    assert store is not None and store.attribute == "A" and store.access == "RW"

    cfg = lookup_coe_object(0x4100, 0)
    assert cfg is not None and cfg.category == "Control"

    sw = lookup_coe_object(0x6041, 0)
    assert sw is not None and sw.category == "CiA-402"

    rig = lookup_coe_object(0x3003, 0)
    assert rig is not None and rig.min_val == 0 and rig.max_val == 31 and rig.attribute == "A"


def test_decode_unit_version_capabilities() -> None:
    v1 = decode_unit_version(0x00010000, serial_u32=0, sw_version="V1.00")
    assert v1.unit_version == "1.0"
    assert v1.is_sysmac_device is False
    assert v1.capabilities.supports_csp is True
    assert v1.capabilities.supports_csv_cst_hm is False
    assert v1.capabilities.supports_pp is False

    v20 = decode_unit_version(0x00020000, serial_u32=0, sw_version="V2.00")
    assert v20.unit_version == "2.0"
    assert v20.is_sysmac_device is False
    assert v20.capabilities.supports_csv_cst_hm is True
    assert v20.capabilities.supports_pp is False
    assert v20.capabilities.supports_variable_pdo is False
    assert v20.capabilities.supports_serial_check is False

    v21 = decode_unit_version(0x00020001, serial_u32=0x12345678, sw_version="V2.10")
    assert v21.unit_version == "2.1"
    assert v21.is_sysmac_device is True
    assert v21.capabilities.supports_pp is True
    assert v21.capabilities.supports_variable_pdo is True
    assert v21.capabilities.supports_sysmac_device is True
    assert v21.capabilities.supports_serial_check is True

    inferred = decode_unit_version(0x00000000, serial_u32=0x00ABCDEF)
    assert inferred.unit_version == "2.1+"
    assert inferred.is_sysmac_device is True
