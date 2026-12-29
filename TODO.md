# SoftHMI Roadmap & TODO

> Standalone PySide6 + PyQtGraph desktop HMI for Omron NJ301-1100 & Accurax G5 EtherCAT Servo Drive (`R88D-KN02H-ECT` / `R88M-K20030H-BS2`).
> Use **`T*`** roadmap IDs only (or **`S*`** for `.smc2`/SVG tooling, **`Gate`** for hardware commissioning, **`DT`** for digital twin R&D, **`M`** for Omron manual verification). Never use legacy `Phase N` numbering for new tasks.
> Historical phase logs are archived in [docs/TODO-full-history.md](docs/TODO-full-history.md). User-facing release history is in [CHANGELOG.md](CHANGELOG.md).

---

## Completed Milestones (`T0`–`T10`)

- **`T0`–`T6` (Wave 1 & Wave 2 Hardening):** Worker safety, SDO mutex, fail-safe snapshot defaults, sequence guards (`T0`/`T0b`), calibration retargeting & unit-aware drift (`T1`), Sysmac `F7` `0 Errors` offline verification (`T2a`/`T2b`), CIP frame validation & `1.5 s` poll timeout (`T3`), `libwdi` `v1.5.1` SHA-256 pinning (`T4a`), Ruff `I`/`B`/`UP` + logging breadcrumbs (`T4b`/`T5`), and `usb_direct_dialog.py` / `plc_worker.py` / `main.py` decompositions (`T6`).
- **`T7`–`T8e` (Offline Tooling & Simulator Polish):** Sim-mode-only named fault injector & UI (`T8a`/`T8a.2`), opt-in local 3D telemetry bridge for `smc2-3d-viewer` (`T8b`), and offline simulator/UI polish through `T8e`.
- **`T9`–`T9.6` (`v1.9.0` @ `7aacd00`, `main` @ `43f385e`):** Completed `T9`–`T9.6` runtime, diagnostics, and release-readiness deliverables.
- **`S1a`–`S11c` & `DOC1` (`.smc2` Tooling, Utility GUI & Docs):** `tools/smc2/` modularization (`S8`), Ladder SVG renderer & `export-code` (`S7`), tag-contract checker & semantic diff (`S9`), read-only `sim3d` metadata inspector (`S10`), standalone `SMC2 Utility` GUI (`S11a`/`S11b`), Hardware & Rack Topology inspector (`v1.8.0` / `S11c`), and README/tool-guide cleanup (`DOC1`).
- **`T10` (Runtime Safety & Security Hardening — Complete, `T10d` deferred):** Completed `T10a`–`T10c`, `T10e`, `T10f` (`0d2392c`), `T10g` (`76fe0cd`), `T10h` (`622ecec`), `T10i` (`2ceec88`), and `T10j` (`7ff673e`).

---

## Completed Milestone — `T10` (Runtime Safety & Security Hardening)

- [x] **T10a** — Read-only runtime safety & security verification audit (`43f385e`).
- [x] **T10b (P0)** — Sequence fault-to-stop (`stop_all_axes()`) & complete stop/jog queue flush (`f18bf7b`; `src/plc_worker.py`, `src/ui_sequence.py`, `src/ui_motion.py`, `src/ui_axis.py`, `main.py`).
- [x] **T10b.1 (P0)** — Drain pending `MC_Stop` during `PlcWorker` shutdown before `_safe_shutdown_outputs()` + stop all axes on `_disconnect()` (`3d86ab4`; `src/plc_worker.py`, `main.py`, `tests/test_t10b_motion_stop_flush.py`).
- [x] **T10c (P1)** — Tri-state `60FDh`/STO & drive-diag freshness (`4f72faf`; `src/tag_profiles.py`, `src/plc_worker.py`, `src/sdo_mailbox.py`, telemetry/diag UI).
- [-] **T10d (P1)** — Role security: fail-closed role merge, Operator fresh-install default & default-PIN warning *(intentionally skipped/deferred per project scope)*.
- [x] **T10e (P2)** — CIP disconnect/busy-retry edge cases & bounded single-writer preemption latency (`d63e6b1`; `src/native_cip.py`, `src/plc_worker.py`, `main.py`).
- [x] **T10f (P3)** — Resolve full-suite `pytest` interpreter exit hang (`0d2392c`).
- [x] **T10g (P3)** — Stabilize telemetry concurrent-stop burst and E-stop waits (`76fe0cd`).
- [x] **T10h (P2)** — Bind queued STOP and jog-release commands to the requested axis under queue lock (`622ecec`).
- [x] **T10i (P3)** — Discrete-time deceleration ramp on simulator homing approach (`2ceec88`).
- [x] **T10j (P3)** — Discrete-time deceleration ramp and arrival velocity gate on simulator standard moves in `src/motion_simulator.py` (`7ff673e`; `main.py` `eventFilter` window guard complete in `622ecec`).
- [x] **T11** — Parallel `pytest-xdist` execution (~124s serial → ~31–37s parallel across 16 cores, `470 passed`, zero serial groups needed), deterministic polling in slow tests, and CI xdist pin cleanup (`a52c0de`, `c55104a`).
- [x] **T12** — Abort running sequence on connection loss (never auto-resuming on reconnect) and preserve outage `STOP` / `stop_all_axes` commands across `_clear_transient_queues()` so they dispatch first on reconnect (`1e338a6`).
- [x] **T13b** — Fix `T12` outage-`STOP` test race under 16-core `xdist` contention and cancel watchdog timers in `pytest_unconfigure()` (`71d167a`).

---

## Hardware Commissioning Gates (Hardware-Pending — Unchanged)

> Do not claim production hardware readiness until the physical safety and commissioning gates below have documented results. Keep simulated/loopback verification distinct from hardware verification, and keep numeric motion limits unchanged until live scaling is verified and approved.

### Gate Order & Status

- **A — Before routine energized motion:** A1 calibration fixes complete → verify live EtherCAT topology, axis mapping, and scaling with torque disabled (A2) → read-only position calibration (A3, `<= 1.0%` consistency) → verify E-Stop/STO, watchdog, and travel/velocity limits (A4). First energized jog `<= 60 RPM`; three-servo commissioning starts at `60 RPM` with `0.5 s` ramp (`120 RPM/s`) after unloaded single-axis commissioning.
- **B — Before hardware writes:** Live EtherCAT SDO write only after A2 and A4 (benign parameter, authorized engineer). WinUSB read-only comparison needs verified node mapping and torque disabled. USB writes stay disabled (`allow_hardware_writes=False`) until read-only verification + signed approval (not a prerequisite for Ethernet/CIP release).
- **C — Before production release:** Resolve `main`/release-branch policy, pass clean onefile builds + smoke tests, and complete the 5-minute CIP soak after A4 and B1. Servo digital twin is post-release, non-blocking R&D.

| Gate | Status | Notes |
| :--- | :--- | :--- |
| **A2 / A3** | [ ] Hardware pending | Live `0x6064`, `0x6091:01/:02`, unit conversion, `<= 1.0%` calibration consistency (`T2a` gated). |
| **A4** | [ ] Hardware pending | E-Stop/STO polarity, watchdog behavior, approved travel/velocity/jog limits (`T2a` `[Post-Gate A2]`). |
| **B1** | [ ] Hardware pending | One benign SDO write + `1010:01` EEPROM save + power-cycle evidence. |
| **C** | [ ] Hardware pending | 5-minute CIP soak + cable-pull reconnect test (`>= 300 s`, zero unhandled exceptions; warn `p95 150 ms` / `max 300 ms`, fail `500 ms`). |

- **Approved starting limits:** calibration drift `max(0.5, 0.001 * pulses_per_rev)` native units; invalid HMI params refuse motion; steady-state CIP timeout `1.5 s`; A3 `<= 1.0%` directional diff; initial three-servo commissioning `60 RPM` / `0.5 s` ramp.
- **Safety owner:** Commissioning Engineer (human role) for E-Stop/STO polarity, watchdog behavior, SDO/EEPROM writes, and USB hardware writes.

Commissioning procedures: [sysmac_plc/Commissioning_Checklist.md](sysmac_plc/Commissioning_Checklist.md) and [docs/WINUSB_SETUP.md](docs/WINUSB_SETUP.md).

### Hardware-Pending Follow-Ups & Post-Release R&D

- [ ] **T2a (gated on A2/A3):** Record live encoder/axis conversion and clarify `262,144` cycles/rev versus `1,048,576` counts/rev without changing numeric limits before Gate A2/A3; apply initial software planning limits (`0.25 rev` max jog distance, `60 RPM` max velocity) after Gate A2 until Gate A4.
- [ ] **M1 / M2 (Omron manual verification):** Confirm W501/W502/W507/W508 and W503/W504/W506 applicability against Sysmac Studio v1.30 / NJ301-1100.
- [ ] **DT1–DT3 (Servo digital twin, post-release R&D):** Bind verified motor/load parameters (`src/servo_plant.py` / `tests/test_servo_plant.py`), calibrate single-axis (`<= 0.5%` pos, `<= 2.0%` vel, `<= 10.0%` torque, `<= 10 ms` step), then extend to multi-axis.
