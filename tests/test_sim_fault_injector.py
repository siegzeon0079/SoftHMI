import pytest

from motion_simulator import MotionSimulator
from tag_profiles import DEFAULT_TAG_PROFILE, ESTOP_STATUS_TAG, TAG_PROFILES


@pytest.fixture
def sim() -> MotionSimulator:
    return MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])


@pytest.mark.parametrize(
    ("kind", "drive_fault"),
    [
        ("overcurrent", True),
        ("following_error", False),
        ("positive_limit", False),
        ("negative_limit", False),
    ],
)
def test_named_axis_faults_halt_and_flag(sim: MotionSimulator, kind: str, drive_fault: bool) -> None:
    sim.inject_fault(kind)

    assert kind in sim.active_injected_faults
    assert sim.tags[sim.t["sts_axis_error"]] is True
    assert sim.tags[sim.t["sts_drive_fault"]] is drive_fault
    assert sim.tags[sim.t["sts_servo_on"]] is False
    assert sim.tags[sim.t["act_vel"]] == 0.0
    assert sim.tags[sim.t["sts_busy"]] is False

    if kind == "positive_limit":
        assert sim.tags[sim.t["sts_drv_pot"]] is True
    if kind == "negative_limit":
        assert sim.tags[sim.t["sts_drv_not"]] is True
    if kind == "following_error":
        assert sim._follow_err > 0


def test_estop_halts_all_and_requires_clear(sim: MotionSimulator) -> None:
    sim.inject_fault("estop")

    assert "estop" in sim.active_injected_faults
    assert sim.tags[ESTOP_STATUS_TAG] is True

    sim.write(sim.t["cmd_reset"], True)
    sim.step(0.1)
    assert sim.tags[ESTOP_STATUS_TAG] is True
    assert "estop" in sim.active_injected_faults

    sim.clear_injected_faults()
    assert sim.tags[ESTOP_STATUS_TAG] is False
    assert sim.active_injected_faults == frozenset()


def test_clear_and_reset_clear_injected_faults(sim: MotionSimulator) -> None:
    sim.inject_fault("overcurrent")
    sim.clear_injected_faults()
    assert sim.active_injected_faults == frozenset()
    assert sim.tags[sim.t["sts_drive_fault"]] is False
    assert sim.tags[sim.t["sts_axis_error"]] is False

    sim.inject_fault("following_error")
    sim.write(sim.t["cmd_reset"], True)
    sim.step(0.1)
    assert sim.active_injected_faults == frozenset()
    assert sim.tags[sim.t["sts_axis_error"]] is False


def test_alarm_reset_clears_injected_fault_but_not_estop(sim: MotionSimulator) -> None:
    sim.inject_fault("overcurrent")
    sim.write_sdo(0x4107, 0, 0x74737274)
    assert sim.active_injected_faults == frozenset()

    sim.inject_fault("estop")
    sim.write_sdo(0x4107, 0, 0x74737274)
    assert sim.tags[ESTOP_STATUS_TAG] is True
    assert "estop" in sim.active_injected_faults


def test_unknown_fault_kind_is_rejected(sim: MotionSimulator) -> None:
    with pytest.raises(ValueError):
        sim.inject_fault("not_a_fault")
