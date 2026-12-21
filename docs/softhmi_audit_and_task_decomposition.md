# SoftHMI Codebase Audit & Remediation Task Decomposition

**Repository:** `https://github.com/siegzeon0079/SoftHMI`  
**Audited Commit:** `2587f0e` (`Add single-axis calibration PLC layout`)  
**Planning Commit:** `03b599b` (`docs: add remediation waves and subtasks`)
**Audit Date:** 2026-12-20  
**Scope:** SoftHMI desktop HMI, PLC Structured Text/layouts, Native CIP transport, USB bench packaging, CI/CD, and documentation. *(Frozen audit baseline — live remediation tracking is maintained in [`docs/TODO.md`](TODO.md). SoftHMI Playground is currently on hold and excluded from this plan. Planning-only: no implementation or live-hardware changes have been made.)*

## Baseline & Verified Strengths

- **Codebase Footprint:** 116 Python files, ~49.7k lines across Python/ST/Markdown, 229 tests across 43 test files.
- **Security & Safety Hygiene:** Zero bare `except:` blocks, zero `subprocess(..., shell=True)`, zero `zipfile.extractall()`, `defusedxml` for `.smc2` XML parsing, PBKDF2-HMAC-SHA256 (`600,000` iterations + `hmac.compare_digest`) in `src/user_roles.py`, atomic JSON writes (`mkstemp` + `fsync` + `os.replace`) in `src/config_manager.py`, safety-priority command queue (`_PRIORITY_SAFETY = 0`) with motion-flush in `src/plc_worker.py`, `allow_hardware_writes=False` enforcement across `src_usb/g5_usb_direct.py`, and SHA-pinned GitHub Actions in both Windows and Linux CI workflows.
- **Documentation Parity:** Bilingual `README.md` / `README.es.md` stay structurally aligned, and `docs/TODO.md` separates simulated verification from live hardware gates.

## Approved Decisions & Remaining Engineering Sign-Offs

Do **not** infer hardware limits from simulation behavior. No further implementation decisions are required before the pre-hardware Wave 1 patches.

### Approved (Ready for Implementation)

| Decision | Approved Policy / Value | Applies To |
| :--- | :--- | :--- |
| **Calibration drift threshold** | Unit-aware: `max(0.5, 0.001 * pulses_per_rev)` native axis units | T1 |
| **Completed calibration review on `servo_on`** | **Preserve** completed read-only review; abort only active or in-flight captures (`(self._readings or self._pending_stage) and self._result is None`) | T1 |
| **Invalid `HMI_Param_*` policy** | **Refuse motion command** (`paramOk := FALSE`) when `NaN`, `±Inf`, or out of approved bounds (using Omron `CheckReal` before `MIN/MAX` or arithmetic) | T2 |
| **CIP soak & timeout criteria** | Warning: p95 `150 ms`, max `300 ms`; Failure: max `500 ms`; steady-state `poll_timeout = 1.5 s` (keeping `5.0 s` for connect/discovery) | T3 & Gate C |
| **USB release policy (`wdi-simple.exe`)** | **Conditionally approved** — `pbatard/libwdi` `wdi-simple.exe` is **GNU LGPL-3.0-or-later**, which permits unmodified out-of-process redistribution alongside MIT SoftHMI when accompanied by the LGPLv3/GPLv3 license texts and upstream source pointer (`v1.5.1`). **Blocker before enabling in `release.yml`:** `WDI_SIMPLE_SHA256 = ""` in `src_usb/winusb_installer.py:56` is currently unpinned and must be pinned first (otherwise runtime raises `WinUsbIntegrityError`) | T4a |

### Remaining Hardware Sign-Offs (Before Live Hardware / T2 Numeric Constants)

#### 1. `MAX_ACCEL` / `MAX_DECEL` (Approve only after live axis units are confirmed — T2 & Gate A4)
- **MAX_ACCEL:** `PENDING_GATE_A2` — approved starting rule: at most `2 × MAX_VEL` per second, requiring at least `0.5 s` to ramp to maximum speed.
- **MAX_DECEL:** `PENDING_GATE_A2` — approved starting rule: at most `2 × MAX_VEL` per second for normal stop; use a higher value only if separately confirmed for `MC_Stop`.
- **Units:** `PENDING_GATE_A2` — confirm whether Sysmac uses raw pulses/s², user units/s², or rev/s².
- **Maximum jog distance:** `0.25 rev` — convert to confirmed axis units after Gate A2.

#### 2. Live Scaling (Confirm live hardware readouts — T2 numeric constants & Gate A2/A3)
- **0x6064:** `PENDING_LIVE_READOUT`
- **0x6091:01:** `PENDING_LIVE_READOUT`
- **0x6091:02:** `PENDING_LIVE_READOUT`
- **Sysmac pulses/revolution:** `PENDING_LIVE_READOUT` *(20-bit physical = `1,048,576` counts/rev = $262{,}144 \times 4$; W508 §2-1-2 distinguishes axis command units from raw encoder counts)*
- **Sysmac axis units/revolution:** `PENDING_LIVE_READOUT`

#### 3. Mechanical Travel Limits (T2 numeric constants & Gate A4)
- **Maximum safe position:** `PENDING_GATE_A2` — unloaded bench starting default: `+10 rev` in confirmed axis units.
- **Minimum safe position:** `PENDING_GATE_A2` — unloaded bench starting default: `-10 rev` in confirmed axis units.
- **Maximum velocity:** `PENDING_GATE_A2` — cap at `60 RPM` for initial commissioning; do not set full `3,000 RPM` until after Gate A4.
- **End-stop margin:** `N/A (unloaded bench motor)` or at least `10% of stroke` / `10 mm` if coupled to a mechanical stage.

#### 4. Physical Safety Owner (Gate A4 & Gate B1)
- **E-Stop/STO polarity:** `Commissioning Engineer (human role)` — verify `HMI_Sts_EStop = TRUE` when E-Stop is pressed, i.e. `NOT Safety_EStop_OK`.
- **Watchdog behavior:** `Commissioning Engineer (human role)`
- **SDO write / EEPROM save:** `Commissioning Engineer (human role)`
- **USB hardware writes:** `Commissioning Engineer (human role)`

#### 5. A3 Directional Calibration (Gate A3)
- **Metric:** Relative difference between positive- and negative-rotation pulses/rev:
  `abs(ppr_positive - ppr_negative) / max(ppr_positive, ppr_negative) × 100%`
- **Maximum allowed difference:** `1.0%`

#### 6. Three-Servo Commissioning
- **RPM:** `60 RPM` (`1 rev/s`)
- **Ramped in by:** `0.5 s` linear ramp (`120 RPM/s`)
- **Commissioning order:** single-axis unloaded first before the multi-axis sequence.

#### 7. Digital-Twin Acceptance (If calibrated)
- **Position error:** `≤ 0.5%` of commanded move or `≤ 0.01 rev` steady-state.
- **Velocity error:** `≤ 2.0%` of commanded speed in steady-state.
- **Torque error:** `≤ 10.0%` of rated torque in steady-state.
- **Time-step/settling criterion:** `Δt ≤ 10 ms`; settling time within `±10%` or `±50 ms` of hardware response to a `±2%` band.

## Audit Findings Summary

| Severity | Area | Finding | Affected Files |
| :--- | :--- | :--- | :--- |
| **High** | Calibration UI | (1) Anonymous target `QLabel` (line 68) never updates in `set_target()`; (2) `update_telemetry()` (line 155) only checks `self._readings`, missing servo-on during an in-flight baseline read (`self._pending_stage`); (3) `on_sdo_read_completed()` (lines 204–211) appends the 3rd reading and sets `_stage_index = 3` *before* `calculate_position_calibration()`, breaking atomic retry on final-sample rejection; (4) hard-coded `0.5` drift threshold is too tight for raw 20-bit pulses | `src/position_calibration_dialog.py` |
| **High** | PLC Motion & Stop Safety (W508) | `MC_Stop` cannot execute while `MC_Axis000.Status.ErrorStop` is `TRUE` (W508 §3-139–§3-147); `HMI_Interface.st` lacks `MC_ImmediateStop` (W508 §3-148–§3-152) for `ErrorStop` override; `fbCoEWrite` lacks `cmdOk`/`NOT pwr_Status`/`NOT wd_trip`/`NOT HMI_Sts_EStop` interlocks; `HMI_SDO_WriteReq` is not cleared on trip; `cmdAccel`/`cmdDecel` lack upper bounds and `CheckReal` (`NaN`/`+/-Inf`) guards | `sysmac_plc/HMI_Interface.st` |
| **High** | Encoder Scaling (W508) | `262,144` (A/B quadrature cycles/rev) is conflated with 20-bit counts (`1,048,576` pls/rev = $4 \times 262{,}144$; `3,000 RPM = 52,428,800 pls/s`; $\pm 500$ rev = $\pm 524{,}288{,}000$ pls), while sample `.smc2` projects use `10,000` pls/rev; W508 §2-1-2 separates axis command units from raw encoder counts | `sysmac_plc/HMI_Interface.st`, `sysmac_plc/HMI_Interface_Internals.tsv`, `sysmac_plc/SoftHMI_3Wire_Servo_Layout.json`, `docs/HARDWARE_RESEARCH.md` |
| **Medium** | CIP Protocol | `_transact_eip()` discards `sender_context` and does not verify `reply_cmd == command`; single `reply_timeout=5.0 s` stalls $5\times$ longer than the `1 s` PLC watchdog | `src/native_cip.py` |
| **Medium** | CI / Packaging | `WDI_SIMPLE_SHA256 = ""` in `src_usb/winusb_installer.py:56` is unpinned and `release.yml` omits `scripts/fetch_libwdi.py`; `ci.yml` skips `requirements-usb.txt`; `build_exe.ps1` leaks mutated env vars into the caller shell | `src_usb/winusb_installer.py`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `scripts/build_exe.ps1` |
| **Low** | Docs & Lint | Two broken relative Markdown links (`baseline for working Servocontrol.smc2` in `docs/TODO.md`, `SoftHMI_NJ301_G5_SingleAxis_ST_SDO.smc2` in `sysmac_plc/README.md`); `pyproject.toml` Ruff only enables `["E", "F", "W"]` | `docs/TODO.md`, `sysmac_plc/README.md`, `pyproject.toml` |
| **Low** | Maintainability | 38 silent `except ...: pass` blocks in non-test code; three large runtime monoliths (`usb_direct_dialog.py`, `plc_worker.py`, `main.py`) | `src/`, `src_usb/`, `main.py` |

## Task Decomposition & Execution Map

Structured per the **Working rules** and **Verification order (A -> B -> C)** in `docs/TODO.md`:
- Keep each task self-contained with explicit files, one bounded outcome, acceptance criteria, and validation commands.
- Use `60 s` timeouts for targeted tests/builds and `120–180 s` for full `pytest` runs; inspect and terminate if a test runner stalls during teardown after printing its summary.
- Reserve higher-capability review for safety-critical and architectural tasks; use standard models for routine hygiene tasks.

| Task | Scope | Wave / Parallelism | Review Tier | Status |
| :--- | :--- | :--- | :--- | :--- |
| **T1** | Calibration dialog target sync, servo-on state guards, unit-aware drift, atomic final retry & tests | Wave 1 (parallel) | Safety-critical (higher-capability) | **Ready** |
| **T2** | `HMI_Interface.st` two-path stop (`MC_Stop` + `MC_ImmediateStop`), `CheckReal`, SDO interlocks & scaling cleanup | Wave 1 (parallel) | Safety-critical (higher-capability) | **Structural safety ready; numeric limits pending sign-off** |
| **T3** | `NativeCipTransport` context/cmd validation, session invalidation & `1.5 s` poll timeout | Wave 1 (parallel) | Safety-critical (higher-capability) | **Ready** |
| **T4a** | `build_exe.ps1` env restore, CI USB parity, `WDI_SIMPLE_SHA256` pin + LGPLv3 notice + release bundling, broken links & link-check test | Wave 1 (parallel) | Routine (standard) | **Ready (pin `WDI_SIMPLE_SHA256` first)** |
| **T4b** | Incremental Ruff rule expansion (`I` -> `B` -> `UP`, separate commits) | Wave 2 (optional) | Routine (standard) | Deferred to Wave 2 |
| **T5** | Replace silent `except ...: pass` with `log.debug` in transport/config layers | Wave 2 (after T3) | Routine (standard) | Deferred to Wave 2 |
| **T6** | Modularize `usb_direct_dialog.py`, `plc_worker.py`, and `main.py` hotspots | Wave 2 (after T1/T3) | Architecture (higher-capability) | Deferred to Wave 2 |

## Wave 1 — Pre-Hardware Remediation (Run in Parallel)

### T1 — Calibration Dialog Retargeting, Safety Guards, Unit-Aware Drift & Atomic Retry

- **Review Tier:** Safety-critical (higher-capability)
- **Relevant Files:**
  - `src/position_calibration_dialog.py`
  - `src/position_calibration.py`
  - `tests/test_position_calibration.py`
  - `tests/test_commissioning_and_profile.py`
- **Bounded Outcome:** Keep `PositionCalibrationDialog` synchronized with its active axis/node across retargeting, enforce approved servo-on state rules (preserve completed read-only review; abort active/in-flight captures), apply the approved unit-aware drift threshold `max(0.5, 0.001 * pulses_per_rev)`, make final-sample retry atomic, and cover all edge cases in tests.
- **Tasks:**
  - [ ] Store the header `QLabel` at `src/position_calibration_dialog.py:68` as `self.lbl_target` and update its text inside `set_target()` alongside `setWindowTitle()`.
  - [ ] Update `update_telemetry()` (`src/position_calibration_dialog.py:155`) to guard with `if (self._readings or self._pending_stage) and self._result is None and bool(getattr(snapshot, "servo_on", False)):` so active and in-flight baseline/mid-run captures abort cleanly while idle state is not spammed and completed reviews are preserved.
  - [ ] Replace the hard-coded `0.5` drift check at `src/position_calibration_dialog.py:187` with `max(0.5, 0.001 * self._current_pulses_per_rev)`.
  - [ ] Fix `on_sdo_read_completed()` (`src/position_calibration_dialog.py:203–215`) so `calculate_position_calibration(self._readings[0], self._readings[1], reading, ...)` runs *before* mutating `self._readings` and `self._stage_index = 3`, keeping final-sample retry atomic on rejection.
  - [ ] Add focused tests covering: `set_target()` on an open dialog (label update + sample reset), servo-on in all 4 states (idle, baseline in flight, mid-run, post-completion preserved), unit-aware axis drift rejection, SDO timeout, final-sample error recovery + retry, negative-first rotation, and boolean drive-position inputs.
- **Acceptance Criteria:**
  - All new and existing calibration and commissioning tests pass under `QT_QPA_PLATFORM=offscreen`.
  - No hardware writes or simulation bypasses are introduced.
- **Validation (`60 s` timeout):**
  ```bash
  QT_QPA_PLATFORM=offscreen pytest -q tests/test_position_calibration.py tests/test_commissioning_and_profile.py
  ruff check src/position_calibration_dialog.py src/position_calibration.py tests/test_position_calibration.py tests/test_commissioning_and_profile.py
  ```

### T2 — PLC Motion/Stop Safety (`W508`), SDO Interlocks & Scaling Cleanup

- **Review Tier:** Safety-critical (higher-capability)
- **Relevant Files:**
  - `sysmac_plc/HMI_Interface.st`
  - `sysmac_plc/HMI_Interface_Internals.tsv`
  - `sysmac_plc/SoftHMI_3Wire_Servo_Layout.json`
  - `docs/HARDWARE_RESEARCH.md`
- **Bounded Outcome:** Close PLC-side stop, `NaN`/range, and SDO interlock gaps in `HMI_Interface.st` per Omron W508/W502, and reconcile 20-bit encoder terminology without changing live numeric limits until Gate A2/A3 sign-off.
- **Manual References:** W508 §1-2-3 (task priority), §1-2-6 (PROGRAM mode stop policy), pp. 1-14–1-16 (`LREAL` `NaN`/`+/-Inf`), §2-1-2 (axis command units vs. encoder counts), §3-139–§3-147 (`MC_Stop`), §3-148–§3-152 (`MC_ImmediateStop`), Appendix A (axis state transitions); W502 (`CheckReal`).
- **Tasks:**
  - [ ] Implement two-path watchdog/E-Stop stop logic: (1) immediately clear motion and `HMI_SDO_WriteReq` on `wd_trip OR HMI_Sts_EStop`; (2) execute `fbStop` (`MC_Stop`) for normal deceleration when `NOT MC_Axis000.Status.ErrorStop`; (3) execute `fbImmStop` (`MC_ImmediateStop`) when `MC_Axis000.Status.ErrorStop` is `TRUE`.
  - [ ] Interlock `fbCoEWrite.Execute` with `HMI_SDO_WriteReq AND cmdOk AND NOT pwr_Status AND NOT HMI_SDO_ReadReq AND NOT fbCoERead.Busy AND NOT wd_trip AND NOT HMI_Sts_EStop`.
  - [ ] Run Omron `CheckReal` on `HMI_Param_TargetVel`, `Accel`, `Decel`, `Jerk`, and `TargetPos` *before* any `MIN/MAX` or arithmetic, and **refuse the motion command** (`paramOk := FALSE` gating `Execute`) whenever any parameter is `NaN`, `+/-Inf`, or outside approved `MAX_VEL`/`MAX_ACCEL`/`MAX_DECEL`/`TRAVEL_LIMIT` bounds.
  - [ ] Clarify in `docs/HARDWARE_RESEARCH.md`, `HMI_Interface.st`, `HMI_Interface_Internals.tsv`, and `SoftHMI_3Wire_Servo_Layout.json` that 20-bit encoder resolution is `1,048,576` pls/rev ($262{,}144$ A/B cycles $\times 4$; `3,000 RPM = 52,428,800 pls/s`; $\pm 500$ rev = $\pm 524{,}288{,}000$ pls), while keeping live numeric `MAX_VEL`/`TRAVEL_LIMIT`/`MAX_ACCEL`/`MAX_DECEL` updates gated on Gate A2/A3 and owner sign-off.
- **Acceptance Criteria:**
  - Approved `MAX_ACCEL`/`MAX_DECEL` and live pulses/rev confirmed before modifying numeric constants.
  - Offline Sysmac Studio `Build Controller (F7)` passes with **0 errors and 0 ST warnings**.
  - Live hardware commissioning and SDO/EEPROM writes remain blocked until named safety-owner approval.
- **Validation (`60 s` timeout):**
  ```bash
  pytest -q tests/test_wave1_safety.py tests/test_wave4_safety.py
  ```
  *(Plus mandatory offline Sysmac Studio `Build Controller (F7)` verification.)*

### T3 — `NativeCipTransport` Frame Validation & `1.5 s` Poll Timeout

- **Review Tier:** Safety-critical (higher-capability)
- **Relevant Files:**
  - `src/native_cip.py`
  - `tests/test_native_cip.py`
  - `docs/TODO.md`
- **Bounded Outcome:** Close and invalidate the EtherNet/IP session on any frame desynchronization, apply the approved `1.5 s` steady-state `poll_timeout`, and record the approved soak latency thresholds (`p95 150 ms / max 300 ms warn`, `500 ms max fail`) in `docs/TODO.md`.
- **Tasks:**
  - [ ] In `_transact_eip()` (`src/native_cip.py:454–483`), store `sent_context`, unpack `reply_context`, and if `reply_cmd != command` or `reply_context != sent_context`, call `self._close_socket_only()` (invalidating `_sock` and `_session_handle`) and raise `TransportError`.
  - [ ] Keep `reply_timeout=5.0 s` for connect/discovery and switch the socket to `poll_timeout=1.5 s` (configurable parameter) after `refresh_variables()` completes.
  - [ ] Add unit tests in `tests/test_native_cip.py` verifying: mismatched `reply_cmd` closes socket & clears session, mismatched `sender_context` closes socket & clears session, and `poll_timeout=1.5 s` is applied post-connect.
  - [ ] Record the approved CIP soak thresholds (warn `p95 150 ms` / `max 300 ms`; fail `max 500 ms`; `poll_timeout = 1.5 s`) in `docs/TODO.md`.
- **Acceptance Criteria:**
  - `test_native_cip.py` and `test_plc_transport.py` pass with zero regressions.
  - Public `PlcTransport` method signatures remain backwards-compatible.
- **Validation (`60 s` timeout):**
  ```bash
  pytest -q tests/test_native_cip.py tests/test_plc_transport.py
  ruff check src/native_cip.py tests/test_native_cip.py
  ```

### T4a — Build Script Env Restore, CI/Release USB Parity, `wdi-simple.exe` Pin & Automated Link Check

- **Review Tier:** Routine (standard)
- **Relevant Files:**
  - `scripts/build_exe.ps1`
  - `src_usb/winusb_installer.py`
  - `.github/workflows/ci.yml`
  - `.github/workflows/release.yml`
  - `THIRD_PARTY_NOTICES.md`
  - `sysmac_plc/README.md`
  - `docs/TODO.md`
  - `docs/WINUSB_SETUP.md`
  - `tests/test_wave3_quality.py` (or dedicated `tests/test_docs_links.py`)
- **Bounded Outcome:** Make local/CI builds side-effect-free, close USB CI/packaging gaps with verified SHA-256 pinning and LGPLv3 compliance for `wdi-simple.exe`, fix broken links, and add an automated Markdown link check.
- **Tasks:**
  - [ ] Wrap `scripts/build_exe.ps1` in `try { ... } finally { ... }` saving and restoring prior values (including unset state via `Remove-Item Env:...`) for `SOFTHMI_LITE`, `SOFTHMI_ONEDIR`, and `QT_QPA_PLATFORM` on both success and failure.
  - [ ] Update `.github/workflows/ci.yml` to install `requirements-usb.txt` in at least one test job (or a dedicated USB verification step) so `pyusb`/`libusb_package` import paths run in CI.
  - [ ] Pin the verified SHA-256 digest of `pbatard/libwdi` `v1.5.1` `wdi-simple.exe` in `src_usb/winusb_installer.py` (`WDI_SIMPLE_SHA256`), then run `scripts/fetch_libwdi.py` in `.github/workflows/release.yml` before building `SoftHMI-USB.exe`, ship LGPLv3/GPLv3 license texts + upstream `v1.5.1` source reference in the USB release archive (`THIRD_PARTY_NOTICES.md` + `docs/WINUSB_SETUP.md`).
  - [ ] In `sysmac_plc/README.md`, document that `SoftHMI_ThreeServo_Sequence_Layout.json` uses simulation EtherCAT node placeholders (`1`, `2`, `3`) and fix the broken link to `../SMC2%20samples/SoftHMI_NJ301_G5_SingleAxis_ST_SDO.smc2`. Fix the broken link to `../SMC2 samples/baseline for working Servocontrol.smc2` in `docs/TODO.md:66`.
  - [ ] Add an automated test verifying all relative Markdown links across `README*.md`, `docs/*.md`, and `sysmac_plc/*.md` resolve to existing files (properly handling `<...>` angle brackets and `%20`-encoded spaces).
- **Acceptance Criteria:**
  - Automated Markdown link test passes with 0 broken links.
  - `WDI_SIMPLE_SHA256` is a verified 64-hex-char digest matching `pbatard/libwdi` `v1.5.1` `wdi-simple.exe` and `scripts/fetch_libwdi.py` enforces it cleanly.
  - `build_exe.ps1` leaves caller environment variables unchanged after normal and failing runs.
  - `ruff check .` and full `pytest -q` pass cleanly.
- **Validation (`60 s` targeted / `180 s` full suite):**
  ```bash
  ruff check .
  QT_QPA_PLATFORM=offscreen pytest -q
  ```

## Wave 2 — Optional Hygiene & Maintainability (Separate Commits)

### T4b — Incremental Ruff Rule Expansion

- **Review Tier:** Routine (standard)
- **Relevant Files:** `pyproject.toml` (plus affected source/test files per stage)
- **Bounded Outcome:** Expand Ruff lint rules incrementally in separate, reviewable commits so formatting/modernization diffs never mix with packaging or safety changes:
  1. Commit 1: Enable `I` (import sorting).
  2. Commit 2: Enable `B` (flake8-bugbear) and fix real findings.
  3. Commit 3: Enable `UP` (pyupgrade) after confirming modernization diffs are accepted.
- **Acceptance Criteria:** Each commit passes `ruff check .` and `QT_QPA_PLATFORM=offscreen pytest -q` (`180 s` timeout) independently.

### T5 — Replace Silent `except ...: pass` in Transport & Config Layers

- **Review Tier:** Routine (standard)
- **Relevant Files:** `src/native_cip.py`, `src/plc_transport.py`, `src/plc_worker.py`, `src/config_manager.py`, `src/axis_manager.py`, `src_usb/usb_transport.py`, `src_usb/usb_direct_dialog.py`
- **Bounded Outcome:** Replace silent exception swallowing in runtime transport, USB, and config code with `log.debug(...)` breadcrumbs so bench commissioning never loses root-cause errors.
- **Acceptance Criteria:** Zero `except ...: pass` blocks in the target files outside documented socket-close cleanup; full `pytest` suite passes (`180 s` timeout).

### T6 — Targeted Monolith Decomposition

- **Review Tier:** Architecture (higher-capability)
- **Relevant Files:** `src_usb/usb_direct_dialog.py` (2,098 lines), `src/plc_worker.py` (1,821 lines), `main.py` (1,641 lines)
- **Bounded Outcome:** Behavior-preserving decomposition of the three largest runtime hotspots without changing external Qt signals or public APIs:
  - `src_usb/usb_direct_dialog.py`: split tabs/panels out of the 352-line `__init__()` into dedicated tab widget classes.
  - `src/plc_worker.py`: extract the 346-line `_drain_write_queue()` into focused command-dispatch handlers.
  - `main.py`: extract `_bind_widgets()` (272 lines) and `_on_telemetry_updated()` (254 lines) into UI helper modules so `main.py` stays a thin composition root.
- **Acceptance Criteria:** Zero behavioral regressions; `ruff check .` and full offscreen `pytest -q` (`180 s` timeout) pass cleanly.

## Final Verification Gate (After Wave 1)

Run once after **T1–T4a** land (set a `180 s` timeout; if teardown stalls after printing the summary, inspect the task log and terminate):

```bash
ruff check .
QT_QPA_PLATFORM=offscreen pytest -q
```

Once Wave 1 passes and engineering sign-offs are recorded, proceed to live hardware commissioning in `docs/TODO.md` order: **A2** (EtherCAT topology & scaling, torque OFF) -> **A3** (read-only calibration wizard) -> **A4** (E-Stop/STO, watchdog, travel/velocity limits) -> **B1** (benign SDO write + `1010:01` EEPROM persistence) -> **C** (5-minute Native CIP soak + Ethernet cable-pull reconnect).