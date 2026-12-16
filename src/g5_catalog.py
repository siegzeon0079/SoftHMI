"""Omron Accurax G5 (R88D-KN*-ECT) EtherCAT drive catalog, CoE objects, and version decoder.

Pure Python (no Qt dependencies) derived from Omron i576 Accurax G5 EtherCAT User's Manual.
"""

from __future__ import annotations

from dataclasses import dataclass

G5_VENDOR_ID = 0x00000083


@dataclass(frozen=True)
class G5DriveModelSpec:
    """Hardware specification and compatible motors for a G5 EtherCAT Servo Drive."""

    product_code: int
    model: str
    voltage_spec: str
    rated_watts: int
    compatible_motors: tuple[str, ...]


G5_PRODUCT_CODES: dict[int, G5DriveModelSpec] = {
    0x00000001: G5DriveModelSpec(0x00000001, "R88D-KNA5L-ECT", "100 VAC 1ph", 50, ("R88M-K05030H", "R88M-K05030T")),
    0x00000002: G5DriveModelSpec(0x00000002, "R88D-KN01L-ECT", "100 VAC 1ph", 100, ("R88M-K10030L", "R88M-K10030S")),
    0x00000003: G5DriveModelSpec(0x00000003, "R88D-KN02L-ECT", "100 VAC 1ph", 200, ("R88M-K20030L", "R88M-K20030S")),
    0x00000004: G5DriveModelSpec(0x00000004, "R88D-KN04L-ECT", "100 VAC 1ph", 400, ("R88M-K40030L", "R88M-K40030S")),
    0x00000005: G5DriveModelSpec(0x00000005, "R88D-KN01H-ECT", "200 VAC 1ph/3ph", 100, ("R88M-K05030H", "R88M-K05030T", "R88M-K10030H", "R88M-K10030T")),
    0x00000006: G5DriveModelSpec(0x00000006, "R88D-KN02H-ECT", "200 VAC 1ph/3ph", 200, ("R88M-K20030H", "R88M-K20030T")),
    0x00000007: G5DriveModelSpec(0x00000007, "R88D-KN04H-ECT", "200 VAC 1ph/3ph", 400, ("R88M-K40030H", "R88M-K40030T")),
    0x00000008: G5DriveModelSpec(0x00000008, "R88D-KN08H-ECT", "200 VAC 1ph/3ph", 750, ("R88M-K75030H", "R88M-K75030T")),
    0x00000009: G5DriveModelSpec(0x00000009, "R88D-KN10H-ECT", "200 VAC 1ph/3ph", 1000, ("R88M-K1K020H", "R88M-K1K020T")),
    0x0000000A: G5DriveModelSpec(
        0x0000000A,
        "R88D-KN15H-ECT",
        "200 VAC 1ph/3ph",
        1500,
        (
            "R88M-K1K030H", "R88M-K1K030T",
            "R88M-K1K530H", "R88M-K1K530T",
            "R88M-K1K520H", "R88M-K1K520T",
            "R88M-K90010H", "R88M-K90010T",
        ),
    ),
    0x00000056: G5DriveModelSpec(0x00000056, "R88D-KN20H-ECT", "200 VAC 3ph", 2000, ("R88M-K2K030H", "R88M-K2K030T", "R88M-K2K020H", "R88M-K2K020T")),
    0x00000057: G5DriveModelSpec(0x00000057, "R88D-KN30H-ECT", "200 VAC 3ph", 3000, ("R88M-K3K030H", "R88M-K3K030T", "R88M-K3K020H", "R88M-K3K020T")),
    0x00000058: G5DriveModelSpec(
        0x00000058,
        "R88D-KN50H-ECT",
        "200 VAC 3ph",
        5000,
        (
            "R88M-K4K030H", "R88M-K4K030T",
            "R88M-K5K030H", "R88M-K5K030T",
            "R88M-K4K020H", "R88M-K4K020T",
            "R88M-K5K020H", "R88M-K5K020T",
        ),
    ),
    0x00000059: G5DriveModelSpec(0x00000059, "R88D-KN75H-ECT", "200 VAC 3ph", 7500, ("R88M-K7K515T",)),
    0x0000005A: G5DriveModelSpec(0x0000005A, "R88D-KN150H-ECT", "200 VAC 3ph", 15000, ("R88M-K11K015T", "R88M-K15K015T")),
    0x0000000B: G5DriveModelSpec(0x0000000B, "R88D-KN06F-ECT", "400 VAC 3ph", 600, ("R88M-K40020F", "R88M-K40020C", "R88M-K60020F", "R88M-K60020C")),
    0x0000000C: G5DriveModelSpec(0x0000000C, "R88D-KN10F-ECT", "400 VAC 3ph", 1000, ("R88M-K75030F", "R88M-K75030C", "R88M-K1K020F", "R88M-K1K020C")),
    0x0000000D: G5DriveModelSpec(
        0x0000000D,
        "R88D-KN15F-ECT",
        "400 VAC 3ph",
        1500,
        (
            "R88M-K1K030F", "R88M-K1K030C",
            "R88M-K1K530F", "R88M-K1K530C",
            "R88M-K1K520F", "R88M-K1K520C",
        ),
    ),
    0x0000005B: G5DriveModelSpec(0x0000005B, "R88D-KN20F-ECT", "400 VAC 3ph", 2000, ("R88M-K2K030F", "R88M-K2K030C", "R88M-K2K020F", "R88M-K2K020C")),
    0x0000005C: G5DriveModelSpec(0x0000005C, "R88D-KN30F-ECT", "400 VAC 3ph", 3000, ("R88M-K3K030F", "R88M-K3K030C", "R88M-K3K020F", "R88M-K3K020C")),
    0x0000005D: G5DriveModelSpec(
        0x0000005D,
        "R88D-KN50F-ECT",
        "400 VAC 3ph",
        5000,
        (
            "R88M-K4K030F", "R88M-K4K030C",
            "R88M-K5K030F", "R88M-K5K030C",
            "R88M-K4K020F", "R88M-K4K020C",
            "R88M-K5K020F", "R88M-K5K020C",
        ),
    ),
    0x0000005E: G5DriveModelSpec(0x0000005E, "R88D-KN75F-ECT", "400 VAC 3ph", 7500, ("R88M-K7K515C",)),
    0x0000005F: G5DriveModelSpec(0x0000005F, "R88D-KN150F-ECT", "400 VAC 3ph", 15000, ("R88M-K11K015C", "R88M-K15K015C")),
}


def _norm_model_key(model: str) -> str:
    return "".join(ch for ch in str(model).upper() if ch.isalnum())


_MODELS_BY_NORM: dict[str, G5DriveModelSpec] = {
    _norm_model_key(spec.model): spec for spec in G5_PRODUCT_CODES.values()
}


def lookup_drive_by_product_code(product_code: int) -> G5DriveModelSpec | None:
    """Return the ``G5DriveModelSpec`` for a CoE ``1018:02`` product code, or ``None``."""
    try:
        return G5_PRODUCT_CODES.get(int(product_code))
    except (TypeError, ValueError):
        return None


def lookup_drive_by_model(model: str) -> G5DriveModelSpec | None:
    """Return the ``G5DriveModelSpec`` for a model string (ignores hyphens/spaces/case)."""
    if not model:
        return None
    return _MODELS_BY_NORM.get(_norm_model_key(model))


def validate_motor_drive_pairing(drive_model: str, motor_model: str) -> tuple[bool, str]:
    """Validate whether ``motor_model`` is listed for ``drive_model`` in i576 Section 2-3-3."""
    spec = lookup_drive_by_model(drive_model)
    if spec is None:
        return False, f"Unknown drive model: {drive_model}"
    motor_norm = _norm_model_key(motor_model)
    if not motor_norm:
        return False, "Empty motor model"
    for allowed in spec.compatible_motors:
        if motor_norm.startswith(_norm_model_key(allowed)):
            return True, f"{motor_model} is compatible with {spec.model} ({spec.rated_watts} W, {spec.voltage_spec})."
    allowed_str = ", ".join(spec.compatible_motors)
    return False, f"{motor_model} is not listed for {spec.model} (expected: {allowed_str})."


@dataclass(frozen=True)
class G5ObjectSpec:
    """CoE Object Dictionary entry metadata for Accurax G5 EtherCAT Servo Drives."""

    index: int
    subindex: int
    name: str
    data_type: str
    access: str
    attribute: str
    unit: str = ""
    min_val: int | None = None
    max_val: int | None = None
    category: str = ""


_OBJ_SPECS: tuple[G5ObjectSpec, ...] = (
    # Communication Area (1000–1FFF)
    G5ObjectSpec(0x1000, 0, "Device Type", "U32", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1001, 0, "Error Register", "U8", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1008, 0, "Manufacturer Device Name", "VS", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1009, 0, "Manufacturer Hardware Version (Unused on G5)", "VS", "RO", "-", category="Communication"),
    G5ObjectSpec(0x100A, 0, "Manufacturer Software Version", "VS", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1010, 1, "Store Parameters (0x65766173 = 'save')", "U32", "RW", "A", category="Communication"),
    G5ObjectSpec(0x1011, 1, "Restore Default Parameters (0x64616F6C = 'load')", "U32", "RW", "B", category="Communication"),
    G5ObjectSpec(0x1018, 1, "Identity: Vendor ID", "U32", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1018, 2, "Identity: Product Code", "U32", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1018, 3, "Identity: Revision Number", "U32", "RO", "-", category="Communication"),
    G5ObjectSpec(0x1018, 4, "Identity: Serial Number", "U32", "RO", "-", category="Communication"),
    G5ObjectSpec(0x10F0, 1, "Backup Parameter Checksum", "U32", "RO", "-", category="Communication"),
    G5ObjectSpec(0x10F0, 2, "Backup Parameter Changed", "BOOL", "RW", "A", min_val=0, max_val=1, category="Communication"),
    G5ObjectSpec(0x10F3, 1, "Diagnosis History: Maximum Messages", "U8", "RO", "-", category="Diagnostics"),
    G5ObjectSpec(0x10F3, 2, "Diagnosis History: Newest Message", "U8", "RO", "-", category="Diagnostics"),
    G5ObjectSpec(0x10F3, 3, "Diagnosis History: Newest Acknowledged", "U8", "RW", "A", category="Diagnostics"),
    G5ObjectSpec(0x10F3, 4, "Diagnosis History: New Messages Available", "BOOL", "RO", "-", category="Diagnostics"),
    G5ObjectSpec(0x10F3, 5, "Diagnosis History: Flags (Emergency Enable)", "U16", "RW", "A", category="Diagnostics"),
    # Manufacturer Specific Area 1 (2000–2FFF)
    G5ObjectSpec(0x2002, 1, "Sysmac Error Status", "U32", "RO", "-", category="Diagnostics"),
    G5ObjectSpec(0x2100, 0, "Error History Clear (0x6C636861)", "U32", "RW", "A", category="Diagnostics"),
    G5ObjectSpec(0x2200, 0, "Communications Error Setting", "U8", "RW", "C", unit="times", min_val=0, max_val=15, category="Communication"),
    # Manufacturer Specific Area 2 / Servo Parameters (3000–5FFF)
    G5ObjectSpec(0x3000, 0, "Pn000 Rotation Direction Selection", "INT16", "RW", "C", min_val=0, max_val=1, category="Basic"),
    G5ObjectSpec(0x3001, 0, "Pn001 Control Mode Selection", "INT16", "RW", "C", min_val=0, max_val=6, category="Basic"),
    G5ObjectSpec(0x3002, 0, "Pn002 Real-Time Auto-Tuning Mode", "INT16", "RW", "A", min_val=0, max_val=6, category="Tuning"),
    G5ObjectSpec(0x3003, 0, "Pn003 Real-Time Auto-Tuning Machine Rigidity", "INT16", "RW", "A", min_val=0, max_val=31, category="Tuning"),
    G5ObjectSpec(0x3004, 0, "Pn004 Inertia Ratio", "INT16", "RW", "A", unit="%", min_val=0, max_val=10000, category="Tuning"),
    G5ObjectSpec(0x3013, 0, "Pn013 External Torque Limit 1", "INT16", "RW", "A", unit="%", min_val=0, max_val=500, category="Torque"),
    G5ObjectSpec(0x3014, 0, "Pn014 Over-Travel Sequence", "INT16", "RW", "C", min_val=0, max_val=2, category="I/O"),
    G5ObjectSpec(0x3100, 0, "Pn100 Position Loop Gain 1", "INT16", "RW", "A", unit="0.1/s", min_val=0, max_val=30000, category="Gain"),
    G5ObjectSpec(0x3101, 0, "Pn101 Speed Loop Gain 1", "INT16", "RW", "A", unit="0.1 Hz", min_val=10, max_val=32767, category="Gain"),
    G5ObjectSpec(0x3102, 0, "Pn102 Speed Loop Integration Time 1", "INT16", "RW", "A", unit="0.1 ms", min_val=1, max_val=10000, category="Gain"),
    G5ObjectSpec(0x3110, 0, "Pn110 Position Command Filter", "INT16", "RW", "A", unit="0.1 ms", min_val=0, max_val=10000, category="Gain"),
    G5ObjectSpec(0x3312, 0, "Pn312 Soft Start Acceleration Time", "INT16", "RW", "A", unit="ms", min_val=0, max_val=10000, category="Basic"),
    G5ObjectSpec(0x3200, 0, "Adaptive Filter Selection", "INT16", "RW", "B", min_val=0, max_val=4, category="Tuning"),
    G5ObjectSpec(0x3201, 0, "Notch 1 Frequency Setting", "INT16", "RW", "B", unit="Hz", min_val=50, max_val=5000, category="Tuning"),
    G5ObjectSpec(0x3202, 0, "Notch 1 Width Setting", "INT16", "RW", "B", min_val=0, max_val=20, category="Tuning"),
    G5ObjectSpec(0x3203, 0, "Notch 1 Depth Setting", "INT16", "RW", "B", min_val=0, max_val=99, category="Tuning"),
    G5ObjectSpec(0x3204, 0, "Notch 2 Frequency Setting", "INT16", "RW", "B", unit="Hz", min_val=50, max_val=5000, category="Tuning"),
    G5ObjectSpec(0x3205, 0, "Notch 2 Width Setting", "INT16", "RW", "B", min_val=0, max_val=20, category="Tuning"),
    G5ObjectSpec(0x3206, 0, "Notch 2 Depth Setting", "INT16", "RW", "B", min_val=0, max_val=99, category="Tuning"),
    G5ObjectSpec(0x3214, 0, "Damping Frequency 1", "INT16", "RW", "B", unit="0.1 Hz", min_val=0, max_val=2000, category="Tuning"),
    G5ObjectSpec(0x3215, 0, "Damping Filter 1 Setting", "INT16", "RW", "B", unit="0.1 Hz", min_val=0, max_val=1000, category="Tuning"),
    G5ObjectSpec(0x3216, 0, "Damping Frequency 2", "INT16", "RW", "B", unit="0.1 Hz", min_val=0, max_val=2000, category="Tuning"),
    G5ObjectSpec(0x3217, 0, "Damping Filter 2 Setting", "INT16", "RW", "B", unit="0.1 Hz", min_val=0, max_val=1000, category="Tuning"),
    G5ObjectSpec(0x3400, 0, "Input Signal Selection 1 (CN1 SI1-SI8)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3401, 0, "Pn401 Input Signal Selection 2 (CN1 SI2)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3402, 0, "Pn402 Input Signal Selection 3 (CN1 SI3)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3403, 0, "Pn403 Input Signal Selection 4 (CN1 SI4)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3404, 0, "Pn404 Input Signal Selection 5 (CN1 SI5)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3405, 0, "Pn405 Input Signal Selection 6 (CN1 SI6)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3406, 0, "Pn406 Input Signal Selection 7 (CN1 SI7)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3407, 0, "Pn407 Input Signal Selection 8 (CN1 SI8)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3410, 0, "Pn410 Output Signal Selection 1 (CN1 OUTM1/BKIR)", "U32", "RW", "C", category="I/O"),
    G5ObjectSpec(0x3504, 0, "Drive Prohibition Input Selection (POT/NOT)", "INT16", "RW", "C", min_val=0, max_val=2, category="I/O"),
    G5ObjectSpec(0x3521, 0, "Torque Limit Selection", "INT16", "RW", "B", min_val=0, max_val=7, category="Torque"),
    G5ObjectSpec(0x3522, 0, "External Torque Limit 2", "INT16", "RW", "A", unit="%", min_val=0, max_val=500, category="Torque"),
    G5ObjectSpec(0x3525, 0, "Forward External Torque Limit", "INT16", "RW", "A", unit="%", min_val=0, max_val=500, category="Torque"),
    G5ObjectSpec(0x3526, 0, "Reverse External Torque Limit", "INT16", "RW", "A", unit="%", min_val=0, max_val=500, category="Torque"),
    G5ObjectSpec(0x3607, 0, "Torque Command Value Offset", "INT16", "RW", "A", unit="%", min_val=-100, max_val=100, category="Tuning"),
    G5ObjectSpec(0x3608, 0, "Forward Direction Torque Offset", "INT16", "RW", "A", unit="%", min_val=-100, max_val=100, category="Tuning"),
    G5ObjectSpec(0x3609, 0, "Reverse Direction Torque Offset", "INT16", "RW", "A", unit="%", min_val=-100, max_val=100, category="Tuning"),
    G5ObjectSpec(0x3623, 0, "Disturbance Torque Compensation Gain", "INT16", "RW", "A", unit="%", min_val=0, max_val=100, category="Tuning"),
    G5ObjectSpec(0x3624, 0, "Disturbance Observer Filter Setting", "INT16", "RW", "A", unit="0.01 ms", min_val=10, max_val=2500, category="Tuning"),
    G5ObjectSpec(0x3704, 0, "Backlash Compensation Selection", "INT16", "RW", "C", min_val=0, max_val=2, category="Applied"),
    G5ObjectSpec(0x3705, 0, "Backlash Compensation Amount", "INT16", "RW", "B", unit="command units", min_val=-32768, max_val=32767, category="Applied"),
    G5ObjectSpec(0x3706, 0, "Backlash Compensation Time Constant", "INT16", "RW", "B", unit="0.01 ms", min_val=0, max_val=6400, category="Applied"),
    G5ObjectSpec(0x3758, 0, "Touch Probe Trigger Selection", "INT16", "RW", "B", min_val=0, max_val=1, category="Applied"),
    G5ObjectSpec(0x3759, 0, "Warning Hold Selection", "INT16", "RW", "C", min_val=0, max_val=1, category="Diagnostics"),
    G5ObjectSpec(0x3800, 0, "Communications Control", "U16", "RW", "A", category="Communication"),
    G5ObjectSpec(0x3801, 0, "Software Position Limit Function", "INT16", "RW", "A", min_val=0, max_val=3, category="Limits"),
    G5ObjectSpec(0x4000, 0, "Statusword 1 (Manufacturer)", "U16", "RO", "-", category="Status"),
    G5ObjectSpec(0x4001, 0, "Sub Error Code", "U16", "RO", "-", category="Diagnostics"),
    G5ObjectSpec(0x4100, 0, "Config (0x666E6F63 = 'conf')", "U32", "RW", "A", category="Control"),
    G5ObjectSpec(0x4102, 0, "Absolute Encoder Setup (0x6A646165)", "U32", "RW", "B", category="Maintenance"),
    G5ObjectSpec(0x4107, 0, "Error Reset (0x74737274 = 'trst')", "U32", "RW", "A", category="Diagnostics"),
    # CiA 402 Device Profile Area (6000–9FFF)
    G5ObjectSpec(0x603F, 0, "Error Code", "U16", "RO", "-", category="Diagnostics"),
    G5ObjectSpec(0x6040, 0, "Controlword", "U16", "RW", "A", category="CiA-402"),
    G5ObjectSpec(0x6041, 0, "Statusword", "U16", "RO", "-", category="CiA-402"),
    G5ObjectSpec(0x6060, 0, "Modes of Operation", "INT8", "RW", "A", category="CiA-402"),
    G5ObjectSpec(0x6061, 0, "Modes of Operation Display", "INT8", "RO", "-", category="CiA-402"),
    G5ObjectSpec(0x6064, 0, "Position Actual Value", "INT32", "RO", "-", unit="command units", category="CiA-402"),
    G5ObjectSpec(0x6065, 0, "Pn739 Following Error Window", "U32", "RW", "A", unit="command units", min_val=0, max_val=4294967295, category="Tuning"),
    G5ObjectSpec(0x606C, 0, "Velocity Actual Value", "INT32", "RO", "-", unit="command units/s", category="CiA-402"),
    G5ObjectSpec(0x6072, 0, "Max Torque", "U16", "RW", "A", unit="0.1%", min_val=0, max_val=5000, category="Torque"),
    G5ObjectSpec(0x6077, 0, "Torque Actual Value", "INT16", "RO", "-", unit="0.1%", category="CiA-402"),
    G5ObjectSpec(0x607A, 0, "Target Position", "INT32", "RW", "A", unit="command units", category="CiA-402"),
    G5ObjectSpec(0x607D, 1, "Software Position Limit: Min", "INT32", "RW", "B", unit="command units", category="Limits"),
    G5ObjectSpec(0x607D, 2, "Software Position Limit: Max", "INT32", "RW", "B", unit="command units", category="Limits"),
    G5ObjectSpec(0x6098, 0, "Homing Method", "INT8", "RW", "B", min_val=-128, max_val=127, category="Homing"),
    G5ObjectSpec(0x6099, 1, "Homing Speeds: Switch Search", "U32", "RW", "B", unit="command units/s", category="Homing"),
    G5ObjectSpec(0x6099, 2, "Homing Speeds: Zero Search", "U32", "RW", "B", unit="command units/s", category="Homing"),
    G5ObjectSpec(0x60B8, 0, "Touch Probe Function", "U16", "RW", "A", category="Applied"),
    G5ObjectSpec(0x60B9, 0, "Touch Probe Status", "U16", "RO", "-", category="Applied"),
    G5ObjectSpec(0x60BA, 0, "Touch Probe 1 Positive Value", "INT32", "RO", "-", unit="command units", category="Applied"),
    G5ObjectSpec(0x60BB, 0, "Touch Probe 1 Negative Value", "INT32", "RO", "-", unit="command units", category="Applied"),
    G5ObjectSpec(0x60BC, 0, "Touch Probe 2 Positive Value", "INT32", "RO", "-", unit="command units", category="Applied"),
    G5ObjectSpec(0x60BD, 0, "Touch Probe 2 Negative Value", "INT32", "RO", "-", unit="command units", category="Applied"),
    G5ObjectSpec(0x60E0, 0, "Positive Torque Limit Value", "U16", "RW", "A", unit="0.1%", min_val=0, max_val=5000, category="Torque"),
    G5ObjectSpec(0x60E1, 0, "Negative Torque Limit Value", "U16", "RW", "A", unit="0.1%", min_val=0, max_val=5000, category="Torque"),
    G5ObjectSpec(0x60F4, 0, "Following Error Actual Value", "INT32", "RO", "-", unit="command units", category="Tuning"),
    G5ObjectSpec(0x60FD, 0, "Digital Inputs", "U32", "RO", "-", category="Status"),
    G5ObjectSpec(0x60FE, 1, "Digital Outputs: Physical Outputs", "U32", "RW", "A", category="Status"),
    G5ObjectSpec(0x60FE, 2, "Digital Outputs: Bit Mask", "U32", "RW", "A", category="Status"),
    G5ObjectSpec(0x60FF, 0, "Target Velocity", "INT32", "RW", "A", unit="command units/s", category="CiA-402"),
)

G5_OBJECT_DICTIONARY: dict[tuple[int, int], G5ObjectSpec] = {
    (spec.index, spec.subindex): spec for spec in _OBJ_SPECS
}


def lookup_coe_object(index: int, subindex: int = 0) -> G5ObjectSpec | None:
    """Return ``G5ObjectSpec`` for ``(index, subindex)`` if present in the catalog."""
    try:
        return G5_OBJECT_DICTIONARY.get((int(index), int(subindex)))
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class G5Capabilities:
    """Feature capabilities gated by G5 Unit Version (i576 Section 1-6 & Appendix A-5)."""

    supports_csp: bool
    supports_csv_cst_hm: bool
    supports_pp: bool
    supports_variable_pdo: bool
    supports_sysmac_device: bool
    supports_serial_check: bool
    supports_node_addr_save: bool


@dataclass(frozen=True)
class G5VersionInfo:
    """Decoded G5 Unit Version, software version, and feature capability matrix."""

    major: int
    minor: int
    unit_version: str
    sw_version: str
    is_sysmac_device: bool
    capabilities: G5Capabilities
    notes: str = ""


def decode_unit_version(
    revision_u32: int,
    serial_u32: int = 0,
    sw_version: str = "",
) -> G5VersionInfo:
    """Decode G5 Unit Version & capabilities from ``1018:03``, ``1018:04``, and ``100A``."""
    rev = int(revision_u32) & 0xFFFFFFFF
    serial = int(serial_u32) & 0xFFFFFFFF
    major = (rev >> 16) & 0xFFFF
    minor = rev & 0xFFFF
    sw = str(sw_version or "").strip()

    if (major, minor) >= (2, 1):
        return G5VersionInfo(
            major=major,
            minor=minor,
            unit_version=f"{major}.{minor}",
            sw_version=sw,
            is_sysmac_device=True,
            capabilities=G5Capabilities(
                supports_csp=True,
                supports_csv_cst_hm=True,
                supports_pp=True,
                supports_variable_pdo=True,
                supports_sysmac_device=True,
                supports_serial_check=True,
                supports_node_addr_save=True,
            ),
            notes="Sysmac Device (full CiA 402 + variable PDO + serial check)",
        )

    if (major, minor) == (2, 0):
        return G5VersionInfo(
            major=major,
            minor=minor,
            unit_version="2.0",
            sw_version=sw,
            is_sysmac_device=False,
            capabilities=G5Capabilities(
                supports_csp=True,
                supports_csv_cst_hm=True,
                supports_pp=False,
                supports_variable_pdo=False,
                supports_sysmac_device=False,
                supports_serial_check=False,
                supports_node_addr_save=False,
            ),
            notes="Pre-Sysmac G5 (no pp mode, variable PDO, or serial check)",
        )

    if major == 1:
        return G5VersionInfo(
            major=major,
            minor=minor,
            unit_version=f"{major}.{minor}",
            sw_version=sw,
            is_sysmac_device=False,
            capabilities=G5Capabilities(
                supports_csp=True,
                supports_csv_cst_hm=False,
                supports_pp=False,
                supports_variable_pdo=False,
                supports_sysmac_device=False,
                supports_serial_check=False,
                supports_node_addr_save=False,
            ),
            notes="Ver. 1.x (csp mode only)",
        )

    if rev == 0 and serial != 0:
        return G5VersionInfo(
            major=2,
            minor=1,
            unit_version="2.1+",
            sw_version=sw,
            is_sysmac_device=True,
            capabilities=G5Capabilities(
                supports_csp=True,
                supports_csv_cst_hm=True,
                supports_pp=True,
                supports_variable_pdo=True,
                supports_sysmac_device=True,
                supports_serial_check=True,
                supports_node_addr_save=True,
            ),
            notes="Inferred Ver. 2.1+ from non-zero serial number",
        )

    return G5VersionInfo(
        major=major,
        minor=minor,
        unit_version="Unknown",
        sw_version=sw,
        is_sysmac_device=False,
        capabilities=G5Capabilities(
            supports_csp=True,
            supports_csv_cst_hm=False,
            supports_pp=False,
            supports_variable_pdo=False,
            supports_sysmac_device=False,
            supports_serial_check=False,
            supports_node_addr_save=False,
        ),
        notes="Revision unavailable",
    )


G5_MAGIC_SAVE_EEPROM = 0x65766173       # 1010:01 "save"
G5_MAGIC_RESTORE_DEFAULTS = 0x64616F6C  # 1011:01 "load"
G5_MAGIC_CONFIG_APPLY = 0x666E6F63      # 4100:00 "conf"
G5_MAGIC_CLEAR_HISTORY = 0x6C636861     # 2100:00
G5_MAGIC_ERROR_RESET = 0x74737274       # 4107:00 "trst"
G5_MAGIC_ABS_ENC_SETUP = 0x6A646165     # 4102:00

_MAGIC_COMMAND_VALUES: dict[tuple[int, int], tuple[int, str]] = {
    (0x1010, 1): (G5_MAGIC_SAVE_EEPROM, "0x65766173 ('save')"),
    (0x1011, 1): (G5_MAGIC_RESTORE_DEFAULTS, "0x64616F6C ('load')"),
    (0x4100, 0): (G5_MAGIC_CONFIG_APPLY, "0x666E6F63 ('conf')"),
    (0x2100, 0): (G5_MAGIC_CLEAR_HISTORY, "0x6C636861"),
    (0x4107, 0): (G5_MAGIC_ERROR_RESET, "0x74737274 ('trst')"),
    (0x4102, 0): (G5_MAGIC_ABS_ENC_SETUP, "0x6A646165"),
}


def coe_byte_size(index: int, subindex: int = 0) -> int:
    """Return the CoE SDO byte length (1, 2, or 4) for ``(index, subindex)``."""
    idx = int(index)
    sub = int(subindex)
    spec = lookup_coe_object(idx, sub)
    if spec is not None:
        dt = spec.data_type.upper()
        if dt in ("BOOL", "U8", "INT8"):
            return 1
        if dt in ("U16", "INT16"):
            return 2
        return 4
    if (idx, sub) in _MAGIC_COMMAND_VALUES:
        return 4
    if 0x3000 <= idx <= 0x3FFF:
        return 2
    return 4


def validate_sdo_write(
    index: int,
    subindex: int,
    value: int,
    *,
    servo_on: bool = False,
    uv_error: bool = False,
    esm_state: str = "OP",
) -> tuple[bool, str]:
    """Validate an Accurax G5 CoE SDO write against access, range, and attribute rules."""
    idx = int(index)
    sub = int(subindex)
    val = int(value)
    spec = lookup_coe_object(idx, sub)

    if spec is not None and spec.access.upper() == "RO":
        return (False, f"0x{idx:04X}:{sub:02X} ({spec.name}) is read-only.")

    if (idx, sub) in _MAGIC_COMMAND_VALUES:
        expected, label = _MAGIC_COMMAND_VALUES[(idx, sub)]
        if val != expected:
            return (False, f"0x{idx:04X}:{sub:02X} requires magic value {label}.")

    if (idx, sub) in ((0x1010, 1), (0x1011, 1), (0x4100, 0), (0x2100, 0)) and uv_error:
        return (False, "Cannot write EEPROM / config during Control Power UV Error (11.0).")

    if (idx, sub) == (0x1011, 1) and servo_on:
        return (False, "Turn Servo OFF before restoring default parameters (1011:01).")

    if (idx, sub) == (0x4102, 0) and servo_on:
        return (False, "Turn Servo OFF before Absolute Encoder Setup (4102:00).")

    if spec is not None:
        if spec.min_val is not None and val < spec.min_val:
            return (False, f"Value {val} below minimum {spec.min_val} for 0x{idx:04X}:{sub:02X}.")
        if spec.max_val is not None and val > spec.max_val:
            return (False, f"Value {val} above maximum {spec.max_val} for 0x{idx:04X}:{sub:02X}.")

        attr = spec.attribute.upper()
        if attr in ("B", "C", "R") and servo_on and (idx, sub) != (0x4100, 0):
            return (
                False,
                f"0x{idx:04X}:{sub:02X} has attribute '{attr}' — turn Servo OFF before writing.",
            )
        if attr == "D" and str(esm_state or "").upper() != "PRE-OP":
            return (
                False,
                f"0x{idx:04X}:{sub:02X} has attribute 'D' — EtherCAT must be in Pre-Op.",
            )

    return (True, "")


CIA402_MODES: dict[int, tuple[str, str]] = {
    1: ("PP", "Profile Position"),
    6: ("HM", "Homing"),
    8: ("CSP", "Cyclic Synchronous Position"),
    9: ("CSV", "Cyclic Synchronous Velocity"),
    10: ("CST", "Cyclic Synchronous Torque"),
}

G5_HOMING_METHODS: dict[int, str] = {
    8: "8: Origin Proximity + Z-Phase (Forward)",
    12: "12: Origin Proximity + Z-Phase (Reverse)",
    19: "19: Origin Proximity without Z-Phase (Forward)",
    20: "20: Origin Proximity without Z-Phase (Reverse)",
    33: "33: Z-Phase only (Reverse)",
    34: "34: Z-Phase only (Forward)",
    35: "35: Present Position as Home",
}


def validate_mode_for_version(mode: int, capabilities: G5Capabilities) -> tuple[bool, str]:
    """Validate whether CiA 402 ``mode`` (6060 hex) is supported by ``capabilities``."""
    m = int(mode)
    if m not in CIA402_MODES:
        return (False, f"Unsupported CiA 402 mode {m} (valid: 1=PP, 6=HM, 8=CSP, 9=CSV, 10=CST).")
    if m == 8:
        return (True, "")
    if m in (6, 9, 10) and not capabilities.supports_csv_cst_hm:
        return (False, f"Mode {CIA402_MODES[m][0]} ({m}) requires Unit Version 2.0 or higher.")
    if m == 1 and not capabilities.supports_pp:
        return (False, "Profile Position mode (PP=1) requires Unit Version 2.1+ (Sysmac Device).")
    return (True, "")


def validate_homing_method(method: int) -> tuple[bool, str]:
    """Validate ``6098 hex`` Homing Method against G5 supported methods (i576 p. 628)."""
    m = int(method)
    if m in G5_HOMING_METHODS:
        return (True, "")
    return (
        False,
        f"Unsupported homing method {m} (G5 Error 91.1); valid: 8, 12, 19, 20, 33, 34, 35.",
    )


_USB_EDITOR_EXCLUDED_INDICES: frozenset[int] = frozenset({0x10F0, 0x10F3, 0x6040, 0x607A, 0x60FF})


def list_writable_g5_usb_params() -> list[tuple[str, G5ObjectSpec]]:
    """Return sorted writable G5 CoE/Pn* parameters suitable for the CN7 USB editor."""
    items: list[tuple[str, G5ObjectSpec]] = []
    for (idx, sub), spec in sorted(G5_OBJECT_DICTIONARY.items()):
        if spec.access.upper() != "RW":
            continue
        if (idx, sub) in _MAGIC_COMMAND_VALUES or idx in _USB_EDITOR_EXCLUDED_INDICES:
            continue
        offset = idx - 0x3000
        if (
            0x3000 <= idx <= 0x3999
            and sub == 0
            and ((offset >> 8) & 0xF) <= 9
            and ((offset >> 4) & 0xF) <= 9
            and (offset & 0xF) <= 9
        ):
            code = f"Pn{offset:03X}"
        else:
            code = f"{idx:04X}:{sub:02X}"
        items.append((code, spec))
    return items
