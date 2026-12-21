"""Focused T4c tests for MotionSimulator SDO/watchdog fixes and smc2_reader catalog/pairing."""

from __future__ import annotations

import zipfile
from pathlib import Path

from motion_simulator import MotionSimulator
from smc2_reader import G5_PARAM_CATALOG, read_smc2
from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES


def test_motion_simulator_hex_sdo_keys_and_wd_trip_clears_latch() -> None:
    sim = MotionSimulator(tags=TAG_PROFILES[DEFAULT_TAG_PROFILE])
    assert (0x3730, 0) in sim._sdo_store
    assert (0x3731, 0) in sim._sdo_store
    assert (0x3739, 0) in sim._sdo_store
    assert (0x371E, 0) not in sim._sdo_store
    assert (0x371F, 0) not in sim._sdo_store
    assert (0x3727, 0) not in sim._sdo_store

    # Arm watchdog with a heartbeat change, enable servo + start_pg, then expire watchdog
    sim.write(sim.t["heartbeat"], 1)
    sim.write(sim.t["cmd_servo_on"], True)
    sim.write(sim.t["cmd_start_pg"], True)
    for _ in range(25):
        sim.step(0.1)

    assert sim.tags[sim.t["sts_wd_trip"]] is True
    assert sim.tags[sim.t["cmd_servo_on"]] is False
    assert sim.tags[sim.t["cmd_start_pg"]] is False


def test_smc2_reader_pn739_label_and_zip_order_axis_pairing(tmp_path: Path) -> None:
    assert "Following error" in G5_PARAM_CATALOG["Pn739"][0]

    def _ax_xml(num: int) -> str:
        return (
            "<Root><NexAxisGeneralSetting>"
            f"<NexAxisAxisNumber><CurrentValue>{num}</CurrentValue></NexAxisAxisNumber>"
            "</NexAxisGeneralSetting></Root>"
        )

    def _ent_xml(name: str) -> str:
        return f'<VariablesData><Entity EntityName="{name}" EntityType="Axis" /></VariablesData>'

    # Put axis 2 BEFORE axis 0 and entity names in opposite order to verify numeric pairing
    arc = tmp_path / "out_of_order_axes.smc2"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("a_ax2.xml", _ax_xml(2))
        zf.writestr("b_ax0.xml", _ax_xml(0))
        zf.writestr("c_ent0.xml", _ent_xml("MC_Axis000"))
        zf.writestr("d_ent2.xml", _ent_xml("MC_Axis002"))
    summary = read_smc2(arc)
    assert [(a.axis_number, a.axis_name) for a in summary.axes] == [
        (0, "MC_Axis000"),
        (2, "MC_Axis002"),
    ]


def test_smc2_reader_parses_slwd_variable_tables(tmp_path: Path) -> None:
    slwd_globals = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "+GN=VAR_GLOBAL\tG=VAR_GLOBAL\n"
        "HMI_Cmd_ServoOn\tBOOL\tFALSE\t\tFALSE\tFALSE\tPublicationOnly\t\n"
        "InternalFlag\tBOOL\tFALSE\t\tFALSE\tFALSE\tNoPublication\t\n"
        "_EC_PDActive\tBOOL\tFALSE\t\tFALSE\tFALSE\tNoPublication\t\n"
    )
    slwd_local = (
        "[SLWD version=1.0]\n"
        "_EN=Variables\n"
        "+GN=VAR\tG=VAR\n"
        "LocalFb\tMC_Power\t\t\tFALSE\tFALSE\tNoPublication\t\n"
        "+GN=VAR_EXTERNAL\tG=VAR_EXTERNAL\n"
        "HMI_Cmd_ServoOn\tBOOL\t\t\tFALSE\tFALSE\tNoPublication\t\n"
    )
    arc = tmp_path / "slwd_vars.smc2"
    with zipfile.ZipFile(arc, "w") as zf:
        zf.writestr("sol/globals.slwd", slwd_globals)
        zf.writestr("sol/prog.slwd", slwd_local)

    summary = read_smc2(arc)
    assert "HMI_Cmd_ServoOn" in summary.published_global_names
    assert "InternalFlag" not in summary.published_global_names
    assert "LocalFb" in summary.local_var_names
    assert "HMI_Cmd_ServoOn" not in summary.local_var_names
