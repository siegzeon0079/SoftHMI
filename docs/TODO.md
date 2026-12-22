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

### `fix/smc2-ndjson-svg` (`S7i`)

#### S7i — Real Sysmac NDJSON Parsing (`smc2_svg.py` / `export-ld`) & Project Metadata in `smc2_tool.py info`

- **Scope:** Allowed edits: `tools/smc2_svg.py`, `tools/smc2_tool.py`, `tests/test_smc2_svg.py`, `tests/test_smc2_tool.py`, `docs/SMC2_TOOL.md`, `CHANGELOG.md`. Read-only: `src/`, `src_usb/`, `SMC2 samples/`, `sysmac_plc/`, `scripts/`. Do NOT add or commit any 3D-simulation `.smc2` archive into the repo (use synthetic fixture-free unit tests in `tests/`).
- [x] **S7i.1 — Sync `main` & branch:** Run `git checkout main && git pull --ff-only origin main && git checkout -B fix/smc2-ndjson-svg` (confirm `HEAD` at `fd89592`).
- [x] **S7i.2 — Support real Sysmac v1.40–v1.60 NDJSON in `tools/smc2_svg.py` (`_extract_ndjson_rung`):** Keep synthetic `"T": "C"|"O"|"FB"|"FN"` intact; add native `"__type"` support (`LD` → `contact`, `ST` → `coil`, `FB` → `fb` with `PF`/`PRM` pins, `FUN`/`FN` → `fn`); fix `VLs` vertical bus parsing for per-row segments (`{"Ix": ..., "X": vx, "Y": vy}` defaulting `Y` to `0`, merged into `VerticalBus(col_boundary=vx, row_top=run_start, row_bottom=run_end + 1)`) while preserving legacy `Y1`/`Y2`/`H`.
- [x] **S7i.3 — Update `op_export_ld` (`--format text`) & `smc2_tool.py info` in `tools/smc2_tool.py`:** Handle real Sysmac NDJSON `"__type"` cells (`LD`, `ST`, `FB`, `FUN`) alongside synthetic `"T"` cells in `op_export_ld`; add `Project.project_metadata()` reading controller `<ModelName>`, `<ModelDetail>`, `<MajorVersion>`, `<MinorVersion>`, `<Revision>` from `.oem` `<Entity type="Device">` plus unique var-table (`XML`/`SLWD`) and Ladder (`XML`/`NDJSON`) formats; print summary line below entry count in `smc2_tool.py info`.
- [x] **S7i.4 — Add fixture-free unit tests:** Add tests in `tests/test_smc2_svg.py` (real `__type` NDJSON + per-row `VLs` fan-out, zero `unk-box`, `VerticalBus(col_boundary=1, row_top=0, row_bottom=3)`, SVG/`QSvgRenderer`) and `tests/test_smc2_tool.py` (`op_export_ld --format text` on `__type` NDJSON and `info` controller/format summary).
- [x] **S7i.5 — Update docs (`docs/SMC2_TOOL.md`, `CHANGELOG.md`):** Document the `info` controller/format summary line and real Sysmac NDJSON (`__type` + per-row `VLs`) support.
- [x] **S7i.6 — Lint & test (`60 s` timeout each):** Run `.venv\Scripts\ruff.exe check tools/smc2_svg.py tools/smc2_tool.py tests/test_smc2_svg.py tests/test_smc2_tool.py` (0 errors) and `$env:QT_QPA_PLATFORM='offscreen'; .venv\Scripts\pytest.exe -q tests/test_smc2_svg.py tests/test_smc2_tool.py tests/test_docs_links.py` (0 failures). *(`55 passed, 1 skipped in 52.13s`.)*
- [x] **S7i.7 — Commit & push:** Audit `git status --short` / `git diff --stat`, commit with `fix(smc2): parse Sysmac NDJSON __type/VLs in SVG/export-ld and show project format in info`, and push `fix/smc2-ndjson-svg`.

**S7i acceptance:** Real Sysmac NDJSON (`__type` `LD`/`ST`/`FB`/`FUN` + per-row `VLs`) renders with zero `unk-box` fallbacks, `smc2_tool.py info` reports controller model/version + var/ladder formats, `ruff` and `pytest` pass, and the branch is pushed.

### Remediation follow-ups (remaining)

- [ ] **T0 follow-up (non-blocking):** No periodic background `io` SDO poll feeds the `60FDh` cache, so live `sto_active` from `60FDh` only updates when a Drive I/O read is requested; revisit with the Gate C soak, and keep `HMI_Sts_EStop` as the primary live STO indicator until then.
- [ ] **T2a (gated on A2/A3):** Record live encoder/axis conversion and clarify `262,144` cycles/rev versus `1,048,576` counts/rev without changing numeric limits before Gate A2/A3.
- [ ] **T2a (gated on A2/A3):** Keep numeric motion limits unchanged until live scaling is verified and approved.
- [ ] **T2a `[Post-Gate A2]`:** Record approved `MAX_ACCEL`, `MAX_DECEL`, jog distance, position bounds, and velocity bounds after Gate A2.
- [ ] **T2a `[Post-Gate A2]`:** Apply initial software planning limits (`0.25 rev` max jog distance, `60 RPM` max velocity) until Gate A4.
- [x] **T4a (SHA pinned):** Pinned and verified `WDI_SIMPLE_SHA256` (`64a0266e0c81e5baa58c6782aae7d12dcd142c93f801f8331af11275ebfb47a8`) for a local `pbatard/libwdi` `v1.5.1` (`Release|x64`, WinUSB-only, MSVC `v145`) build of `wdi-simple.exe`. `third_party/` is gitignored and `scripts/fetch_libwdi.py` verifies the pinned hash.

#### T4a — Build `wdi-simple.exe` (`libwdi` `v1.5.1`, WinUSB-only x64) & Pin `WDI_SIMPLE_SHA256`

- **Scope:** Allowed edits: `src_usb/winusb_installer.py`, `.gitignore`, `THIRD_PARTY_NOTICES.md`, `docs/TODO.md`. Local untracked build artifact: `third_party/libwdi/wdi-simple.exe` (must be gitignored — never commit `.exe` binaries). External scratch dir: `$env:TEMP\libwdi_v151`. Read-only: `src/`, `tools/`, `SMC2 samples/`, `sysmac_plc/`, `scripts/SoftHMI-USB.spec`, `scripts/fetch_libwdi.py`.
- [x] **T4a.1 — Sync `main` & branch:** Run `git checkout main && git pull --ff-only origin main && git checkout -B chore/t4a-wdi-simple-pin` (confirm clean working tree on latest `origin/main`).
- [x] **T4a.2 — Fetch `pbatard/libwdi` `v1.5.1` source & inspect build config:** Clone `https://github.com/pbatard/libwdi.git` at tag `v1.5.1` (`--depth 1`) into `$env:TEMP\libwdi_v151`; inspect `msvc/config.h` and `.github/workflows/` to confirm WinUSB-only `x64` flags (`LIBUSB0_DIR`, `LIBUSBK_DIR`, and `USER_DIR` disabled/commented out).
- [x] **T4a.3 — Compile `wdi-simple.exe` (`Release|x64`, `180 s` timeout):** Locate `MSBuild.exe` via `vswhere.exe` (Visual Studio Build Tools 2026); build `wdi-simple` (`Release|x64`) from `$env:TEMP\libwdi_v151\libwdi.sln` (pass `/p:PlatformToolset=<installed_toolset>` if needed); verify `wdi-simple.exe --help` runs cleanly (do not install any driver on host). *(Built with MSVC `v145`, `OPT_ARM` disabled and `installer_arm64.vcxproj` ref removed in scratch copy.)*
- [x] **T4a.4 — Stage & hash via `scripts/fetch_libwdi.py`:** Run `.venv\Scripts\python.exe scripts\fetch_libwdi.py --local-file <built_wdi_simple.exe> --print-sha256`, capture the 64-char lowercase SHA-256 digest, and confirm `third_party\libwdi\wdi-simple.exe` exists.
- [x] **T4a.5 — Pin SHA-256, ignore `third_party/`, and update docs:** Add `third_party/` to `.gitignore`; set `WDI_SIMPLE_SHA256 = "<captured_sha256>"` in `src_usb/winusb_installer.py`; re-run `scripts\fetch_libwdi.py --local-file <built_wdi_simple.exe>` (without `--print-sha256`) and confirm exit code `0`; update `THIRD_PARTY_NOTICES.md` (`v1.5.1` x64 WinUSB-only local build + LGPL-3.0-or-later) and mark `T4a` complete in `docs/TODO.md` (checklist + Gate table).
- [x] **T4a.6 — Lint, test & guardrail audit (`60 s` timeout each):** Run `.venv\Scripts\ruff.exe check src_usb/winusb_installer.py scripts/fetch_libwdi.py` (0 errors); run `$env:QT_QPA_PLATFORM='offscreen'; .venv\Scripts\pytest.exe -q tests/test_winusb_installer.py tests/test_usb_bench_app.py tests/test_docs_links.py` (0 failures); verify `git status --short` shows only the 4 allowed files and no `.exe` or `third_party/` files.
- [x] **T4a.7 — Commit & push:** Stage the 4 allowed files, commit with `chore(usb): pin WDI_SIMPLE_SHA256 for libwdi v1.5.1 and gitignore third_party`, and push `chore/t4a-wdi-simple-pin`.
- [x] **T4a.8 — Sync `docs/WINUSB_SETUP.md` and `CHANGELOG.md`:** Updated `docs/WINUSB_SETUP.md` (`L15`) for the pinned `WDI_SIMPLE_SHA256` local `v1.5.1` (`Release|x64`, WinUSB-only) build + Zadig fallback, added the `T4a` SHA pin bullet to `CHANGELOG.md`, and verified `tests/test_docs_links.py`.

**T4a acceptance:** `wdi-simple.exe` builds cleanly (`Release|x64`), `scripts/fetch_libwdi.py` verifies the pinned SHA-256 with exit code `0`, `ruff` and targeted `pytest` pass, no binary is tracked in git, and the branch is pushed.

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

## Standing boundaries & parked roadmap

- **Omron manual/3D boundaries:** Prefer English manuals over Japanese duplicates. Do not import 3D models, CAD geometry, shape scripts, or 3D-simulation project assets (`W618-E1-10` is reference-only; `StageVisualizerDialog` stays 2D and 3D-mesh-free; keep `MAX_SMC2_TOTAL_BYTES = 100 MB`). See [Omron 3D-simulation reference boundary](SMC2_ST_AGENT_GUIDE.md#omron-3d-simulation-reference-boundary).
- **`.smc2` layout & simulation:** Dual XML/`[SLWD]` support in `tools/smc2_tool.py` (`SMC2_LADDER_SPEC.md` §8 records the 6 verified v1.30 `F7` rules). Three-servo layout EtherCAT nodes (`1`, `2`, `3`) are simulation placeholders (`sysmac_plc/README.md`).
- **Parked post-gates:** Monorepo entry-point split (`SoftHMI` runtime, `USB Direct Service`, `SMC2 Utility` GUI retiring `src/smc2_reader.py`) and long-term `HMI-to-SMC2` → `Python-to-SMC2 DSL` → `Natural Language` trajectory.

## Completed milestones (archived)

Details for all completed items are archived in [TODO-full-history.md](TODO-full-history.md) and [CHANGELOG.md](../CHANGELOG.md):

- **Wave 1 (`T0`, `T1`, `T2a`/`T2b` offline, `T3`, `T4a` except SHA pin):** Verified (`ruff check .` clean, `302 passed, 6 skipped`, CI `#111` green).
- **Wave 2 (`T4b`, `T5`, `T6`):** Ruff `I`/`B`/`UP`, `log.debug(...)` breadcrumbs, and `usb_direct_dialog.py` / `plc_worker.py` / `main.py` decompositions.
- **`smc2_tool.py` (`S1a`–`S6b`, merged `b6ab66f`):** Variable CRUD, POU/ST/LD sync & generation, axis management, `[SLWD]` support, and 4/4 Sysmac `F7` (`0 Errors`) validation samples.
- **Ladder SVG renderer & `export-code` (`S7`, merged `47892a1`):** Pure-stdlib XML/NDJSON SVG renderer (`tools/smc2_svg.py`, QtSvg 1.1 compatible), `export-ld --format svg`, `export-code` (ST + SVG + `index.md`, collision deduplication, atomic pre-flight), and `tests/test_smc2_svg.py`.
- **`tools/smc2/` package split (`S8`, `refactor/smc2-tool-split`):** Extracted `tools/smc2_tool.py` (`7,202 → 37` line backward-compatible shim) into 10 focused modules under `tools/smc2/` with zero behavior or test changes.
- **Build iteration speed:** Opt-in `-Dev` onedir builds benchmarked and documented; default onefile remains release/CI path.
- **Calibration wizard & servo plant core:** Read-only calibration wizard implemented; generic mechanics core added in `src/servo_plant.py` (hardware calibration pending).
