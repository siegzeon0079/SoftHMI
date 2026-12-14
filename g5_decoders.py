"""Pure-Python decoders for Accurax G5 CiA 402 Statusword, Statusword 1, Digital I/O, and Diagnosis History."""

from __future__ import annotations

from dataclasses import dataclass

from error_codes import decode_g5_sub_error, decode_g5_warning


@dataclass(frozen=True)
class CiA402Status:
    """Decoded CiA 402 Statusword (``6041 hex``)."""

    raw: int
    state_name: str
    ready_to_switch_on: bool
    switched_on: bool
    operation_enabled: bool
    fault: bool
    voltage_enabled: bool
    quick_stop: bool
    switch_on_disabled: bool
    warning: bool
    remote: bool
    target_reached: bool
    internal_limit_active: bool
    op_mode_specific_12: bool
    following_error: bool


def decode_cia402_statusword(val: int) -> CiA402Status:
    """Decode ``6041 hex`` into CiA 402 state machine name and individual status bits."""
    raw = int(val) & 0xFFFF
    if (raw & 0x004F) == 0x0000:
        state = "Not Ready to Switch ON"
    elif (raw & 0x004F) == 0x0040:
        state = "Switch ON Disabled"
    elif (raw & 0x006F) == 0x0021:
        state = "Ready to Switch ON"
    elif (raw & 0x006F) == 0x0023:
        state = "Switched ON"
    elif (raw & 0x006F) == 0x0027:
        state = "Operation Enabled"
    elif (raw & 0x006F) == 0x0007:
        state = "Quick Stop Active"
    elif (raw & 0x004F) == 0x000F:
        state = "Fault Reaction Active"
    elif (raw & 0x004F) == 0x0008:
        state = "Fault"
    else:
        state = f"Unknown (0x{raw:04X})"

    return CiA402Status(
        raw=raw,
        state_name=state,
        ready_to_switch_on=bool(raw & (1 << 0)),
        switched_on=bool(raw & (1 << 1)),
        operation_enabled=bool(raw & (1 << 2)),
        fault=bool(raw & (1 << 3)),
        voltage_enabled=bool(raw & (1 << 4)),
        quick_stop=bool(raw & (1 << 5)),
        switch_on_disabled=bool(raw & (1 << 6)),
        warning=bool(raw & (1 << 7)),
        remote=bool(raw & (1 << 9)),
        target_reached=bool(raw & (1 << 10)),
        internal_limit_active=bool(raw & (1 << 11)),
        op_mode_specific_12=bool(raw & (1 << 12)),
        following_error=bool(raw & (1 << 13)),
    )


@dataclass(frozen=True)
class G5Statusword1:
    """Decoded G5 Manufacturer Statusword 1 (``4000 hex``)."""

    raw: int
    zpoint: bool
    den: bool
    zsp: bool
    tlimt: bool
    vlimt: bool
    psot: bool
    nsot: bool
    vcmp: bool
    inp2: bool
    cmdrdy: bool

    def active_flags(self) -> list[str]:
        flags: list[str] = []
        for name, val in (
            ("ZPOINT", self.zpoint),
            ("DEN", self.den),
            ("ZSP", self.zsp),
            ("TLIMT", self.tlimt),
            ("VLIMT", self.vlimt),
            ("PSOT", self.psot),
            ("NSOT", self.nsot),
            ("VCMP", self.vcmp),
            ("INP2", self.inp2),
            ("CMDRDY", self.cmdrdy),
        ):
            if val:
                flags.append(name)
        return flags


def decode_g5_statusword1(val: int) -> G5Statusword1:
    """Decode G5 ``4000 hex`` Manufacturer Statusword 1."""
    raw = int(val) & 0xFFFF
    return G5Statusword1(
        raw=raw,
        zpoint=bool(raw & (1 << 0)),
        den=bool(raw & (1 << 1)),
        zsp=bool(raw & (1 << 2)),
        tlimt=bool(raw & (1 << 3)),
        vlimt=bool(raw & (1 << 4)),
        psot=bool(raw & (1 << 5)),
        nsot=bool(raw & (1 << 6)),
        vcmp=bool(raw & (1 << 7)),
        inp2=bool(raw & (1 << 8)),
        cmdrdy=bool(raw & (1 << 9)),
    )


@dataclass(frozen=True)
class G5DigitalInputs:
    """Decoded CiA 402 Digital Inputs (``60FD hex``) with CN1 & CN8 STO signals."""

    raw: int
    not_in: bool
    pot_in: bool
    home_dec: bool
    phase_z: bool
    ext1: bool
    ext2: bool
    ext3: bool
    mon0: bool
    mon1: bool
    mon2: bool
    pcl: bool
    ncl: bool
    stop_in: bool
    bkir: bool
    sf1: bool
    sf2: bool
    edm: bool

    @property
    def sto_active(self) -> bool:
        """True when either CN8 Safety Input (SF1/SF2) is OFF."""
        return not (self.sf1 and self.sf2)


def decode_g5_digital_inputs(val: int) -> G5DigitalInputs:
    """Decode ``60FD hex`` (U32) into CN1/CN8 digital I/O flags."""
    raw = int(val) & 0xFFFFFFFF
    return G5DigitalInputs(
        raw=raw,
        not_in=bool(raw & (1 << 0)),
        pot_in=bool(raw & (1 << 1)),
        home_dec=bool(raw & (1 << 2)),
        phase_z=bool(raw & (1 << 16)),
        ext1=bool(raw & (1 << 17)),
        ext2=bool(raw & (1 << 18)),
        ext3=bool(raw & (1 << 19)),
        mon0=bool(raw & (1 << 20)),
        mon1=bool(raw & (1 << 21)),
        mon2=bool(raw & (1 << 22)),
        pcl=bool(raw & (1 << 23)),
        ncl=bool(raw & (1 << 24)),
        stop_in=bool(raw & (1 << 25)),
        bkir=bool(raw & (1 << 26)),
        sf1=bool(raw & (1 << 27)),
        sf2=bool(raw & (1 << 28)),
        edm=bool(raw & (1 << 29)),
    )


@dataclass(frozen=True)
class DiagHistoryEntry:
    """Decoded entry from CoE ``10F3:06..13`` Diagnosis History."""

    slot: int
    raw: int
    code_hex: str
    severity: str
    title: str
    action: str


def decode_diag_history_entry(slot: int, raw: int) -> DiagHistoryEntry:
    """Decode a ``10F3`` diagnosis history entry into human-readable fault/warning metadata."""
    val = int(raw) & 0xFFFFFFFF
    if val == 0:
        return DiagHistoryEntry(slot=slot, raw=0, code_hex="0x0000", severity="EMPTY", title="—", action="")

    low16 = val & 0xFFFF
    warn = decode_g5_warning(low16)
    if warn is not None:
        return DiagHistoryEntry(
            slot=slot,
            raw=val,
            code_hex=f"0x{low16:04X}",
            severity="WARN",
            title=warn.name,
            action=warn.action,
        )

    if 0xF000 <= low16 <= 0xF999:
        sub_err = decode_g5_sub_error(low16)
        if sub_err is not None:
            return DiagHistoryEntry(
                slot=slot,
                raw=val,
                code_hex=f"0x{low16:04X}",
                severity="FAULT",
                title=sub_err.name,
                action=sub_err.action,
            )

    if 0xFF01 <= low16 <= 0xFF99:
        sub_err = decode_g5_sub_error(0xF000 | (low16 & 0xFF))
        if sub_err is not None:
            return DiagHistoryEntry(
                slot=slot,
                raw=val,
                code_hex=f"0x{low16:04X}",
                severity="FAULT",
                title=sub_err.name,
                action=sub_err.action,
            )

    return DiagHistoryEntry(
        slot=slot,
        raw=val,
        code_hex=f"0x{val:08X}",
        severity="FAULT",
        title=f"Drive Event 0x{val:08X}",
        action="Inspect drive alarm code in i576 Section 12-3.",
    )
