# SoftHMI TODO

Current work only. Completed phase details, Wave 1/2 checklists, and original planning notes are preserved in the [full historical roadmap](TODO-full-history.md). User-facing release history is in the [changelog](../CHANGELOG.md).

## Release policy

Do not claim production hardware readiness until the physical safety and commissioning gates below have documented results. Keep simulated/loopback verification distinct from hardware verification.

Keep motion-control and simulation work on a non-release feature branch until the hardware verification gates pass; do not merge it to a release branch based on simulator results alone.

- [ ] Clarify whether `main` is the pre-release integration branch; keep production release builds and tags gated on the hardware verification gates below.

## Working rules

- **Background tests and tasks:** Set reasonable timeouts (`120`–`180` s for full `pytest` runs, `~60` s for targeted tests or builds). If a runner prints its summary but stalls on teardown, inspect its task log and stop the hung process.
- **Task decomposition and model selection:** Break substantial work into small, independently verifiable tasks when helpful. Choose models based on the task and available tools; escalate to a higher tier only if a non-trivial failure or layout bug appears.
- **Implementation prompts:** Keep prompts self-contained with relevant files, one bounded outcome, and acceptance criteria.
- **Evidence and validation:** Prefer local tests and verified vendor/hardware data over assumptions.

### ID convention

| Prefix | Domain | Examples |
| :--- | :--- | :--- |
| **`T`** | Core HMI / runtime / safety / build remediation | `T0`, `T2a`, `T4a` |
| **`S`** | `smc2_tool.py` / `.smc2` / SVG tooling | `S7a`, `S7b` |
| **`Gate`** | Hardware & commissioning release gates | `Gate A2/A3`, `Gate A4`, `Gate B1`, `Gate C` |
| **`DT`** | Servo digital twin (post-release R&D) | `DT1`, `DT2`, `DT3` |
| **`M`** | Omron manual verification | `M1` (W501/W502/W507/W508), `M2` (W503/W504/W506) |

Heading levels: `##` major sections → `###` epics/branches → `####` individual tasks. New `.smc2` work uses `S*` (`Phase 20` is kept only as a legacy reference).

## Project context

- **Target system:** Omron NJ301-1100 (Sysmac Studio v1.30), Accurax G5 EtherCAT Servo Drive (`R88D-KN02H-ECT`), and `R88M-K20030H-BS2` motor.
- **Protocol:** EtherNet/IP CIP symbolic tag read/write (`NativeCipTransport` `0x0A` batch default, optional `aphyt` via `requirements-aphyt.txt`); optional read-only FINS/UDP (`9600/UDP`) and USB Direct diagnostics.
- **HMI stack:** PySide6, Qt Designer (`main_window.ui`), PyQtGraph, and QThread with a 100 ms poll.
- **HMI-first focus:** Connect to NJ301-1100 controllers exposing published global CIP variables (`Publish Only`). Keep PLC-side ladder/ST changes minimal and optional.

## Open software work

### Remediation follow-ups (remaining)

- [ ] **T0 follow-up (non-blocking):** No periodic background `io` SDO poll feeds the `60FDh` cache, so live `sto_active` from `60FDh` only updates when a Drive I/O read is requested; revisit with the Gate C soak, and keep `HMI_Sts_EStop` as the primary live STO indicator until then.
- [ ] **T2a (gated on A2/A3):** Record live encoder/axis conversion and clarify `262,144` cycles/rev versus `1,048,576` counts/rev without changing numeric limits before Gate A2/A3.
- [ ] **T2a (gated on A2/A3):** Keep numeric motion limits unchanged until live scaling is verified and approved.
- [ ] **T2a `[Post-Gate A2]`:** Record approved `MAX_ACCEL`, `MAX_DECEL`, jog distance, position bounds, and velocity bounds after Gate A2.
- [ ] **T2a `[Post-Gate A2]`:** Apply initial software planning limits (`0.25 rev` max jog distance, `60 RPM` max velocity) until Gate A4.
- [x] **T4a (SHA pinned):** Pinned and verified `WDI_SIMPLE_SHA256` (`64a0266e0c81e5baa58c6782aae7d12dcd142c93f801f8331af11275ebfb47a8`) for a local `pbatard/libwdi` `v1.5.1` (`Release|x64`, WinUSB-only, MSVC `v145`) build of `wdi-simple.exe`. `third_party/` is gitignored and `scripts/fetch_libwdi.py` verifies the pinned hash.

### Phase 20 — Pure-ladder `.smc2` generator *(legacy ID; new `.smc2` work uses `S*`)*

- [ ] Review motor scaling/direction and perform controlled commissioning before any live run; retain the Sysmac Studio version, build output (`0 Errors` and warning count), and a reduced-speed bench log with the shaft decoupled confirming M1 → M2 → M3 ramp order, early direction reversal blocked, reversal permitted only when all three axes report `InVelocity`, and `MC_Stop` halting all axes cleanly.
- **Standing boundary:** Keep 3D-simulation and Nanotec/NX1P2 application samples excluded under the [Omron 3D-simulation reference boundary](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary). See the [ladder generator specification](SMC2_LADDER_SPEC.md).

### Motor pulses-per-revolution calibration wizard

- [ ] Verify live G5 `0x6064` and Sysmac position readings with servo torque disabled and brake disengaged; confirm displayed units against actual Sysmac conversion fields before using candidates on hardware.
  - Record the wizard readout and a screenshot from the live NJ301/G5 over at least one full turn out-and-back.
  - Compare positive- and negative-rotation `pulses_per_rev`; accept only relative difference `<= 1.0%`.
  - Cross-check each axis/node against Sysmac Studio Unit Conversion Settings and EtherCAT `0x6091:01`/`0x6091:02`.

### Servo digital twin (`DT`, post-release R&D)

- [ ] **DT1:** Bind verified motor/load parameters and integrate the mechanics core ([servo_plant.py](../src/servo_plant.py) / [test_servo_plant.py](../tests/test_servo_plant.py)) with the simulator only after parameters and command mapping are confirmed.
- [ ] **DT2:** Calibrate and compare against safely collected single-axis measurements before claiming fidelity:
  - [ ] Position error `<= 0.5%` of commanded move or `<= 0.01 rev` steady-state.
  - [ ] Velocity error `<= 2.0%` of commanded speed steady-state.
  - [ ] Torque error `<= 10.0%` of rated torque steady-state.
  - [ ] Time step `<= 10 ms`; settling time within `±10%` or `±50 ms` of hardware response to a `±2%` band.
- [ ] **DT3:** Extend to multiple axes only after single-axis acceptance criteria pass.

## Hardware verification gates

- [ ] Verify physical E-Stop/STO feedback, PLC watchdog trip behavior, and configured travel/velocity limits on the NJ301 (dated bench log required).
- [ ] Confirm unique EtherCAT node addresses, axis-to-drive mapping, exact pulses-per-revolution values, and axis scaling.
- [ ] Complete a 5-minute Native CIP soak during jog/move/SDO activity, including disconnect and reconnect after an Ethernet cable pull (`>= 300 s` log/CSV, zero unhandled exceptions; warning p95 `150 ms` / max `300 ms`, failure max `500 ms`).
- [ ] Verify live G5 SDO writes and `1010:01` EEPROM save on a technician-approved benign parameter (readback before, after write, after `1010:01`, and after power cycle; zero drive alarms).
- [ ] Verify read-only G5 USB access over WinUSB; compare `0x1018`, `0x6064`, `0x6091`, `0x3504`, and `0x3400` against `.smc2` and live EtherCAT SDO reads with zero unexplained mismatches.
- [ ] Keep USB hardware writes disabled (`allow_hardware_writes=False`) until read-only verification and trace checks pass.

## Verification order and unresolved acceptance limits

### M1 — Omron manual-derived ST and motion validation (W501/W502/W507/W508)

- [ ] Confirm [W501 E1-49](https://files.omron.eu/downloads/latest/manual/en/w501_nj_nx-series_cpu_unit_software_users_manual_en.pdf), [W502 E1-45](https://files.omron.eu/downloads/latest/manual/en/w502_nj_nx-series_instructions_reference_manual_en.pdf), [W507 E1-29](https://files.omron.eu/downloads/latest/manual/en/w507_nj_nx-series_cpu_unit_motion_control_users_manual_en.pdf), and [W508 E1-28](https://files.omron.eu/downloads/latest/manual/en/w508_nj_nx-series_motion_control_instructions_reference_manual_en.pdf) revision applicability to Sysmac Studio v1.30 / NJ301-1100.
- [ ] Reconcile `HMI_Interface.st`, `FB_HMI_Axis.st`, and `HMI_MultiAxis_3Axes_Example.st` with W501/W502 (syntax, scopes, instruction pins, and Sysmac `F7` build results).
- [ ] Reconcile motion logic and commissioning assumptions with W507/W508 (axis members, command FBs, stop/immediate-stop, live unit conversion/limits, and bench-verified stop/error-stop behavior).
- [ ] Keep W508 E1-20 only as a historical comparison revision unless compatibility requires it.

### M2 — Additional Omron manual-derived items to test (W503/W504/W506)

- [ ] Confirm [W503 E1-43](https://files.omron.eu/downloads/latest/manual/en/w503_nj_nx-series_troubleshooting_manual_users_manual_en.pdf) applicability (map relevant error codes, verify recovery only under approved commissioning procedure).
- [ ] Confirm [W504 E1-53](https://files.omron.eu/downloads/latest/manual/en/w504_sysmac_studio_operation_manual_en.pdf) applicability (verify build, transfer, online monitoring, and simulation steps in installed Sysmac Studio).
- [ ] Confirm [W506 E1-37](https://files.omron.eu/downloads/latest/manual/en/w506_nj_nx-series_cpu_unit_built-in_ethernet_ip_port_users_manual_en.pdf) applicability (compare built-in EtherNet/IP/CIP setup and timeouts against live network settings).
- [ ] Treat W503/W504/W506 items as review/test candidates until matched to live controller/network evidence.

### Gate order & status

- **A — Before routine energized motion:** A1 calibration fixes complete → verify live EtherCAT topology, axis mapping, and scaling with torque disabled (A2) → read-only position calibration (A3, `<= 1.0%` consistency) → verify E-Stop/STO, watchdog, and travel/velocity limits (A4). First energized jog `<= 60 RPM`; three-servo commissioning starts at `60 RPM` with `0.5 s` ramp (`120 RPM/s`) after unloaded single-axis commissioning.
- **B — Before hardware writes:** Live EtherCAT SDO write only after A2 and A4 (benign parameter, authorized engineer). WinUSB read-only comparison needs verified node mapping and torque disabled. USB writes stay disabled until read-only verification + signed approval (not a prerequisite for Ethernet/CIP release).
- **C — Before production release:** Resolve `main`/release-branch policy, pass clean onefile builds + smoke tests, and complete the 5-minute CIP soak after A4 and B1. Servo digital twin is post-release, non-blocking R&D.

| Gate | Status | Notes |
| :--- | :--- | :--- |
| T0 | [x] Complete | Worker safety, SDO mutex, fail-safe snapshot defaults, sequence guards (`T0` + `T0b`). |
| T1 | [x] Complete | Calibration retargeting, state guards, unit-aware drift, atomic final-sample retry. |
| T2a / T2b | [x] Offline complete | Sysmac `F7` `0 Errors` on 2026-12-21; numeric limits gated on A2/A3. |
| T3 | [x] Complete | CIP frame validation, `1.5 s` poll timeout, tag checker exit codes. |
| T4a | [x] Complete | Code/CI/docs/`INT16`/`[SLWD]`/link checks done; `WDI_SIMPLE_SHA256` pinned for `libwdi` `v1.5.1` (`Release|x64` WinUSB-only, MSVC `v145`). |
| Wave 2 (`T4b`/`T5`/`T6`) | [x] Complete | Ruff `I`/`B`/`UP`, silent-except logging, monolith decompositions. |
| A2/A3 | [ ] Hardware pending | Live `0x6064`, `0x6091:01/:02`, unit conversion, `<= 1.0%` calibration consistency. |
| A4 | [ ] Hardware pending | E-Stop/STO polarity, watchdog behavior, approved travel/velocity/jog limits. |
| B1 | [ ] Hardware pending | One benign SDO write + `1010:01` EEPROM save + power-cycle evidence. |
| C | [ ] Hardware pending | 5-minute CIP soak + cable-pull reconnect test. |

- **Approved starting limits:** calibration drift `max(0.5, 0.001 * pulses_per_rev)` native units; invalid HMI params refuse motion; steady-state CIP timeout `1.5 s`; A3 `<= 1.0%` directional diff; initial three-servo commissioning `60 RPM` / `0.5 s` ramp.
- **Safety owner:** Commissioning Engineer (human role) for E-Stop/STO polarity, watchdog behavior, SDO/EEPROM writes, and USB hardware writes.

Commissioning procedures: [hardware checklist](../sysmac_plc/Commissioning_Checklist.md) and [WinUSB setup guide](WINUSB_SETUP.md).

## V1 — Standalone `.smc2` 3D Viewer MVP (Clean-Room)

- [ ] **V1a — Repo bootstrap & clean-room hygiene**
  - Scope: Initialize `smc2-3d-viewer` with `LICENSE` (MIT), `README.md`, `THIRD_PARTY_NOTICES.md` (Three.js + fflate MIT notices; vendor `.smc2`/`.STEP`/CAD exclusion notice), `.gitignore` (`*.smc2`, `*.zip`, `*.step`, `*.stp`, `*.obj`, `*.mtl`, `*.extobj`, `*.hulobj`, `*.pdf`, `dist/`, `node_modules/`), `package.json` (Vite + `vite-plugin-singlefile` + Vitest + ESLint), and `TODO.md`.
  - Gate: `git status --short` clean; `npm ci` succeeds (< 60 s).

- [ ] **V1b.1 — Apply parser & kinematics patch (`src/smc2_parser.js`, `src/obj_scanner.js`, `src/kinematics.js`)**
  - Scope: Port the validated prototype logic into modular ES files:
    1. `src/smc2_parser.js`: `.smc2` + 1-level `.zip` unwrapping via `fflate`, `.oem` / `<ModelData>` / SOAP primitive XML parsing, English-first property lookup (`Stage:Length`, `Rotate Direction`) with Japanese fallback only when English is absent.
    2. `src/obj_scanner.js`: Zero-string-allocation `Uint8Array` `.obj`/`.mtl` scanner returning `Float32Array` position/normal buffers per material group (Web Worker-ready).
    3. `src/kinematics.js`: `W618-E1-10` right-handed Z-up (mm), intrinsic `Z-Y-Z` Euler (`Rz(yaw)·Ry(pitch)·Rz(roll)`), `SelectedArrowType` (`0..5`), `Cw`/`Ccw` rotation sign, and `Box`/`Cylinder` bottom-face `+Z` origin helpers.
  - Gate: `npx eslint src/` exits 0 (< 60 s).

- [ ] **V1b.2 — Apply viewport & single-file build (`index.html`, `src/viewer.js`, `vite.config.js`)**
  - Scope: Wire Three.js Z-up viewport, CAD orbit/pan/zoom controller, Axes & I/O sliders, Scene tree, Z-Y-Z Euler Lab, synthetic default demo scene, and `vite-plugin-singlefile` build producing portable `dist/index.html` (no `localhost` calls in offline mode; non-safety-rated visual/educational disclaimer).
  - Gate: `npx eslint src/` exits 0 and `npm run build` outputs single-file `dist/index.html` (< 60 s).

- [ ] **V1c — Synthetic unit tests & check suite (`tests/`)**
  - Scope: Add 100% synthetic Vitest suites (zero vendor files):
    - `tests/kinematics.test.js`: `Z-Y-Z` Euler identity, `+90° X` (`-90, 90, 90`), `SelectedArrowType` `0..5`, `Cw` vs `Ccw` sign, and English-first / Japanese-fallback property resolution.
    - `tests/obj_scanner.test.js`: Unindexed triangles (`v//vn`), indexed quads, multi-`usemtl` `.mtl` diffuse/opacity parsing.
    - `tests/smc2_parser.test.js`: Synthetic `.smc2` ZIP + outer `.zip` wrapper unwrapping, `XYStage` / `XYZStage` / `XYTheta` / `XYZUpwardRotation` / `AirCylinder` metadata.
  - Gate: `npx vitest run` all green (< 60 s) and `npx eslint src/ tests/` exits 0.

- [ ] **V1d — Local browser smoke check & PR verification**
  - Scope: Run `npm run preview` (or open `dist/index.html`) locally and drop representative `.smc2` / `.zip` samples (English-first: Samples `10`, `17`, `19`, plus `01`, `15`, `29`, `CKD`; spot-check `21` for `-Z` Y-axis & 58 MB load time). Confirm orientation, `Cw` rotation sign, slider ranges, and zero console errors. Mark `V1a`–`V1d` done in `TODO.md`, commit, and open PR.
  - Gate: `npm run lint && npx vitest run && npm run build` all pass (< 180 s); `git status` confirms zero vendor CAD/archive files tracked.

## Standing boundaries & parked roadmap

- **Omron manual/3D boundaries:** Prefer English manuals over Japanese duplicates. Do not import 3D models, CAD geometry, shape scripts, or 3D-simulation project assets (`W618-E1-10` is reference-only; `StageVisualizerDialog` stays 2D and 3D-mesh-free; keep `MAX_SMC2_TOTAL_BYTES = 100 MB`). See [Omron 3D-simulation reference boundary](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary).
- **`.smc2` layout & simulation:** Dual XML/`[SLWD]` support in `tools/smc2_tool.py` (`SMC2_LADDER_SPEC.md` §8 records the 6 verified v1.30 `F7` rules). Three-servo layout EtherCAT nodes (`1`, `2`, `3`) are simulation placeholders (`sysmac_plc/README.md`).
- **Parked post-gates:** Monorepo entry-point split (`SoftHMI` runtime, `USB Direct Service`, `SMC2 Utility` GUI retiring `src/smc2_reader.py`) and long-term `HMI-to-SMC2` → `Python-to-SMC2 DSL` → `Natural Language` trajectory.

## Completed milestones (archived)

Details for all completed items are archived in [TODO-full-history.md](TODO-full-history.md) and [CHANGELOG.md](../CHANGELOG.md):

- **Wave 1 (`T0`, `T1`, `T2a`/`T2b` offline, `T3`, `T4a` except SHA pin):** Verified (`ruff check .` clean, `302 passed, 6 skipped`, CI `#111` green).
- **Wave 2 (`T4b`, `T5`, `T6`):** Ruff `I`/`B`/`UP`, `log.debug(...)` breadcrumbs, and `usb_direct_dialog.py` / `plc_worker.py` / `main.py` decompositions.
- **`smc2_tool.py` (`S1a`–`S6b`, merged `b6ab66f`):** Variable CRUD, POU/ST/LD sync & generation, axis management, `[SLWD]` support, and 4/4 Sysmac `F7` (`0 Errors`) validation samples.
- **Ladder SVG renderer & `export-code` (`S7` / `S7i`, merged `47892a1` / `45b7b4f`):** Pure-stdlib XML/NDJSON SVG renderer (`tools/smc2_svg.py`, QtSvg 1.1 compatible, including native Sysmac v1.40–v1.60 `__type` and per-row `VLs` parsing), `export-ld --format svg`, `export-code` (ST + SVG + `index.md`, collision deduplication, atomic pre-flight), `smc2_tool.py info` controller/format summary, and `tests/test_smc2_svg.py`.
- **`tools/smc2/` package split (`S8`, merged `9cebc2e`):** Extracted `tools/smc2_tool.py` (`7,202 → 37` line backward-compatible shim) into 10 focused modules under `tools/smc2/` with zero behavior or test changes.
- **Offline HMI tag-contract checker & semantic diff (`S9`, `feat/smc2-hmi-bridge`):** Added `tools/smc2/contract.py` (`check-contract`) and `tools/smc2/diff.py` (`diff`) with XML/`[SLWD]` support, JSON/CLI outputs, and unit/CLI tests (`tests/test_smc2_contract.py`, `tests/test_smc2_diff.py`).
- **Read-only 3D simulation metadata inspector (`S10`, `feat/smc2-sim3d-metadata`):** Added `tools/smc2/sim3d.py` (`sim3d` subcommand, `info` 1-line `3D Sim:` summary), clean-room CAD `.gitignore` / `THIRD_PARTY_NOTICES.md` exclusions, and synthetic unit/CLI tests (`tests/test_smc2_sim3d.py`).
- **Build iteration speed:** Opt-in `-Dev` onedir builds benchmarked and documented; default onefile remains release/CI path.
- **Calibration wizard & servo plant core:** Read-only calibration wizard implemented; generic mechanics core added in `src/servo_plant.py` (hardware calibration pending).
