# Security & Industrial Safety Policy

## Industrial & Motion-Control Safety Notice

**SoftHMI is an educational and bench commissioning desktop HMI — it is NOT a safety-rated controller (SIL / PL).**

- Always rely on **hardwired safety circuits** (CN8 Safe Torque Off `SF1`/`SF2`, physical E-Stop buttons, and hardware overtravel limits) independent of this software.
- Never run servo motors unattended or without physical guarding and safe torque limits (`60E0h` / `60E1h`).
- Direct USB hardware writes in [`src_usb/g5_usb_direct.py`](src_usb/g5_usb_direct.py) are gated behind `allow_hardware_writes=False` until live hardware trace verification is completed.

## Reporting Security or Safety Vulnerabilities

If you discover a security vulnerability (for example, in CIP/FINS/USB packet parsing, role/PIN enforcement, or `.smc2` XML handling) or a software safety bug:

1. **Do not** disclose sensitive exploit details in public issues if an active lab deployment could be impacted.
2. Use **GitHub Security Advisories** ("Report a vulnerability" in the Security tab) or open a minimal issue requesting a private channel.
3. Include reproduction steps, SoftHMI version/commit, and whether the issue occurs in Simulation Mode or against physical hardware.
