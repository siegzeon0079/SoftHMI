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

### `feat/smc2-svg-export` (`S7`)

- **Guardrails:** Do not modify any `.smc2` fixture under `SMC2 samples/`, do not add third-party dependencies to `tools/smc2_svg.py` (stdlib only), and leave `src/`, `src_usb/`, and safety/hardware limits untouched. *(Commands below use bash syntax.)*

#### S7a — Branch setup and v2 patch application (`tools/smc2_svg.py`, `tools/smc2_tool.py`, `tests/test_smc2_svg.py`)

- [x] **S7a.1 — Create branch:** Run `git checkout main && git pull && git checkout -B feat/smc2-svg-export`.
- [x] **S7a.2 — Dry-run check:** Run `git apply --check feat-smc2-svg-export-v2.patch`. Stop immediately if exit code != 0.
- [x] **S7a.3 — Apply patch:** Run `git apply feat-smc2-svg-export-v2.patch` (do not use `git am`).
- [x] **S7a.4 — Verify file list:** Run `git status --short` and confirm output is exactly `M tools/smc2_tool.py`, `?? tools/smc2_svg.py`, `?? tests/test_smc2_svg.py`. *(Also `M docs/TODO.md` from pending TODO edits.)*

**S7a acceptance:** exit code 0 on all 4 commands; exact 3-file working tree.

#### S7b — Lint and automated test verification (`tools/smc2_svg.py`, `tools/smc2_tool.py`, `tests/test_smc2_svg.py`)

- [x] **S7b.1 — Run Ruff on changed files:** Run `ruff check tools/smc2_svg.py tools/smc2_tool.py tests/test_smc2_svg.py`.
- [x] **S7b.2 — Fix Ruff findings (if any):** Apply minimal lint/import fixes only on reported lines, then re-run `S7b.1` until 0 errors. *(Fixed `UP012` in `tests/test_smc2_svg.py:262-263` and `B905` in `tools/smc2_svg.py:591`; 0 errors.)*
- [x] **S7b.3 — Run new SVG tests (`60 s` timeout):** Run `QT_QPA_PLATFORM=offscreen pytest -q tests/test_smc2_svg.py` and confirm `7 passed`.
- [x] **S7b.4 — Run existing `smc2_tool` tests (`60 s` timeout):** Run `QT_QPA_PLATFORM=offscreen pytest -q tests/test_smc2_tool.py` and confirm 0 failures. *(`45 passed, 1 skipped in 38.23s` prior to `S7c.4`.)*

**S7b acceptance:** `ruff check` = 0 errors; `tests/test_smc2_svg.py` (`7 passed`) and `tests/test_smc2_tool.py` green under `QT_QPA_PLATFORM=offscreen`.

#### S7c — CLI smoke test, `QSvgWidget`, and visual SVG check (`tools/smc2_svg.py`)

- [x] **S7c.1 — Generate sample SVGs & project dump** *(run `S7c.1` and `S7c.2` in the same shell so `/tmp/svg_check` resolves identically; on Windows PowerShell/CMD prefer `$env:TEMP\svg_check` / `%TEMP%\svg_check`)*:
  ```bash
  python tools/smc2_tool.py export-ld "SMC2 samples/F7_Val_Parallel_Cases.smc2" ParallelLD --format svg -o /tmp/svg_check/ParallelLD.svg --force
  python tools/smc2_tool.py export-ld "SMC2 samples/parallel sample.smc2" Program0 --format svg -o /tmp/svg_check/parallel_sample.svg --force
  python tools/smc2_tool.py export-code "SMC2 samples/F7_Val_Mixed_ST_LD.smc2" -o /tmp/svg_check/mixed --st-ext .txt --force
  ```
- [x] **S7c.2 — Run automated `QSvgRenderer` check (`60 s` timeout):** Run a one-liner under `QT_QPA_PLATFORM=offscreen` loading `/tmp/svg_check/ParallelLD.svg` and `/tmp/svg_check/parallel_sample.svg` into `PySide6.QtSvg.QSvgRenderer` and asserting `r.isValid() and not r.defaultSize().isEmpty()` with zero QtSvg warnings. *(`ParallelLD.svg` `750x902`, `parallel_sample.svg` `1030x1326`, 0 warnings.)*
- [x] **S7c.3 — Visual inspection:** Open `ParallelLD.svg`, `parallel_sample.svg`, and `/tmp/svg_check/mixed/` and verify:
  - [x] 3-branch OR, seal-in with `post_contacts`, and unequal-length (2/1/2) vertical merge bars in `ParallelLD.svg`.
  - [x] `MC` (Rung 0), `MC_Power` with parallel contacts (Rung 2 — merge bus clears `MC_Axis000` pin label), `MCR` (Rung 3), and `MC_MoveRelative` pins (Rung 5) in `parallel_sample.svg`.
  - [x] No text clipping/overlap on long names (`MC_Axis000.DrvStatus.Ready`).
- [x] **S7c.4 — Tune layout constants (skip if `S7c.3` is clean):** Adjust `_CHAR_W`, `_CONTACT_W`, or `_FB_MIN_W` in `tools/smc2_svg.py` only if clipping/overlap was observed, then re-run `S7b.1`–`S7b.3`. *(`_CHAR_W`/`_MONO_CHAR_W` `7.6`, contact/coil `+32`/`360.0`, FB/FN `+60`, unquoted font names; `S7b.1`–`S7b.3` re-verified.)*

**S7c acceptance:** `QSvgRenderer.isValid()` passes with zero warnings and visual check confirms clean topology and legible labels.

#### S7d — Documentation sync (`docs/SMC2_TOOL.md`, `tools/README.md`)

- [x] **S7d.1 — Capture exact CLI help:** Run `python tools/smc2_tool.py export-ld --help` and `python tools/smc2_tool.py export-code --help`.
- [x] **S7d.2 — Update `docs/SMC2_TOOL.md`:** Add `--format svg` under `export-ld` and document `export-code` (`-o <dir>`, `--st-ext {.st,.txt}`, `--force`, filename collision deduplication, atomic pre-flight, and `index.md`) matching `--help` verbatim.
- [x] **S7d.3 — Check `tools/README.md`:** Add `tools/smc2_svg.py` and the new CLI options only if `tools/README.md` already lists `tools/` modules or `smc2_tool.py` subcommands.
- [x] **S7d.4 — Run doc link test (`60 s` timeout):** Run `pytest -q tests/test_docs_links.py` and confirm 0 broken links.

**S7d acceptance:** CLI `--help` matches docs verbatim and `tests/test_docs_links.py` passes.

#### S7e — Final verification and PR (`feat/smc2-svg-export`)

- [x] **S7e.1 — Full lint:** Run `ruff check .` (0 errors).
- [x] **S7e.2 — Full test suite (`180 s` timeout):** Run `QT_QPA_PLATFORM=offscreen pytest -q` and record exact passed/skipped counts. *(`320 passed, 8 skipped in 123.13s`.)*
- [x] **S7e.3 — Diff & guardrail audit:** Run `git status --short` and `git diff --stat` — confirm no temp files, no `.smc2` changes, and no edits under `src/` or `src_usb/`.
- [x] **S7e.4 — Commit & push:** Stage `tools/smc2_svg.py`, `tools/smc2_tool.py`, `tests/test_smc2_svg.py`, and updated docs; commit with `git commit -m "feat(smc2): add Ladder SVG renderer and project-wide code export"`, push `feat/smc2-svg-export`, and open the PR.

### Remediation follow-ups (remaining)

- [ ] **T0 follow-up (non-blocking):** No periodic background `io` SDO poll feeds the `60FDh` cache, so live `sto_active` from `60FDh` only updates when a Drive I/O read is requested; revisit with the Gate C soak, and keep `HMI_Sts_EStop` as the primary live STO indicator until then.
- [ ] **T2a (gated on A2/A3):** Record live encoder/axis conversion and clarify `262,144` cycles/rev versus `1,048,576` counts/rev without changing numeric limits before Gate A2/A3.
- [ ] **T2a (gated on A2/A3):** Keep numeric motion limits unchanged until live scaling is verified and approved.
- [ ] **T2a `[Post-Gate A2]`:** Record approved `MAX_ACCEL`, `MAX_DECEL`, jog distance, position bounds, and velocity bounds after Gate A2.
- [ ] **T2a `[Post-Gate A2]`:** Apply initial software planning limits (`0.25 rev` max jog distance, `60 RPM` max velocity) until Gate A4.
- [ ] **T4a (pending SHA pin):** Pin and verify `WDI_SIMPLE_SHA256` for `pbatard/libwdi` v1.5.1 `wdi-simple.exe` *(2026-12-21: upstream release only publishes `zadig-2.9.exe`, so `DEFAULT_URL` returns `HTTP 404`; supply a source-built `wdi-simple.exe` via `--local-file ... --print-sha256` or keep `SoftHMI-USB.exe` relying on Zadig)*. `scripts/fetch_libwdi.py` fails closed and `.github/workflows/release.yml` stays gated on a non-empty pin.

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
| T4a | [ ] Pending SHA pin | Code/CI/docs/`INT16`/`[SLWD]`/link checks done; `WDI_SIMPLE_SHA256` pin pending. |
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
- **Build iteration speed:** Opt-in `-Dev` onedir builds benchmarked and documented; default onefile remains release/CI path.
- **Calibration wizard & servo plant core:** Read-only calibration wizard implemented; generic mechanics core added in `src/servo_plant.py` (hardware calibration pending).
