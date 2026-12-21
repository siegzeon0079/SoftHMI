# Sysmac Studio v1.30 — `Section0` Ladder Edit Guide (Offline Prep)

**Target Hardware:** Omron NJ301-1100 · Sysmac Studio v1.30 · Accurax G5 EtherCAT (`R88D-KN02H-ECT`) · `R88M-K20030H-BS2` Motor (**3,000 RPM max**)  
**SoftHMI Tag Profile:** `Test Ladder (Section0)` (default)

Use this guide to update your existing `Section0` Ladder POU **offline** in Sysmac Studio so it works seamlessly with SoftHMI over EtherNet/IP CIP (`NativeCipTransport` or optional `aphyt`).

> **HMI-First Note:** SoftHMI connects to the NJ301-1100 as-is for live tag monitoring, `Tag Audit`, and `MC ENABLE`. Only apply the ladder rungs below for the motion/feedback functions you want to drive from the HMI.

> **Option A (Recommended if keeping Ladder):** Follow Steps 1–4 below to update `Section0`.  
> **Option B (Structured Text alternative):** Create a new ST POU from [HMI_Interface.st](HMI_Interface.st) instead of editing `Section0`.

---

## Step 1 — Promote Variables to Global Variables (`Publish Only`)

> **Using a pre-synced `.smc2` project?** All **63** `Publish Only` globals (49 Section0 + `HMI_Sts_EStop` + `HMI_Act_FollowErr` + 13 CoE SDO Mailbox tags) are pre-staged. **Skip Step 1** and go straight to **Step 2 (Rungs 1–5)** and **Step 3 (Rungs 6–9)**.

In your current `Section0` POU, `mc_en`, `startpg`, `Lock1`, `pwr_Status`, `Hm_D`, `mv_D`, etc. are declared in **Internals**. EtherNet/IP CIP (`NativeCipTransport` / optional `aphyt`) can **only** read/write **Global Variables** whose **Network Publish** is set to **`Publish Only`**.

1. Open **Programming → Data → Global Variables** in Sysmac Studio.
2. Import or paste all **50 variables** from [TestLadder_GlobalVariables.tsv](TestLadder_GlobalVariables.tsv) (tab-separated, ready to paste into the Global Variables grid).
3. Verify **Network Publish = `Publish Only`** on every row (all 50 variables).
4. Open `Section0` → **Internals** tab and **delete** the 19 promoted variables from **Internals** so they do not shadow the Global Variables:
   - `mc_en`, `startpg`, `Lock1`
   - `pwr_Status`, `Pwr_Bsy`, `Pwr_Err`, `Pwr_ErrID`, `pwr_homed`
   - `Hm_D`, `Hm_bsy`, `Hm_Ca`, `Hm_Err`, `Hm_ErrID`
   - `mv_D`, `mv_Actv`, `mv_Bsy`, `mv_Ca`, `mv_Err`, `mv_ErrID`
5. Keep only FB instances in **Internals** (`pwr1` : `MC_Power`, `HM` : `MC_Home`, `mvr` : `MC_MoveRelative`, plus the new `fbReset` : `MC_Reset`, `fbStop` : `MC_Stop`, `fbJog` : `MC_MoveJog`, `fbMoveAbs` : `MC_MoveAbsolute`).

---

## Step 2 — Rung-by-Rung Edits to Existing `Section0` (Rungs 0–5)

### Rung 0 (`MC`) & Rung 3 (`MCR`)
- Keep as-is (`mc_en` driving `MC` with `MCNo := 0`, and `MCR` with `MCNo := 0`).
- Because `mc_en` is now a Global Variable (`Publish Only`, Initial Value `TRUE`), SoftHMI's **MC ENABLE (`mc_en`)** button can toggle it directly.

### Rung 1 (`Lock1`)
- Add a parallel **OR** branch with `HMI_Cmd_ServoOn` (NO contact) alongside `startpg` (NO contact), still in series with `MC_Axis000.DrvStatus.Ready` → coil `Lock1`:
  ```text
  |---[ startpg ]---+---[ MC_Axis000.DrvStatus.Ready ]---( Lock1 )---|
  |                 |
  |---[ HMI_Cmd_ServoOn ]---|
  ```

### Rung 2 (`pwr1` — `MC_Power`)
- Add Normally Closed (NC) fault, watchdog, and E-Stop interlocks in series with `Lock1` feeding `pwr1.Enable`:
  ```text
  |---[ Lock1 ]---[/ MC_Axis000.MFaultLvl.Active ]---[/ MC_Axis000.DrvStatus.DrvAlarm ]---[/ wd_trip ]---[/ HMI_Sts_EStop ]---[ pwr1 (MC_Power) ]---|
  ```
- Keep outputs `Status => pwr_Status`, `Busy => Pwr_Bsy`, `Error => Pwr_Err`, `ErrorID => Pwr_ErrID`.

### Rung 4 (`HM` — `MC_Home`)
- Currently `pwr_Status AND NOT pwr_homed` triggers `MC_Home` immediately on servo power-on (and prevents re-homing once `pwr_homed` is TRUE).
- Remove `[/ pwr_homed]` and add `HMI_Cmd_Home` (NO), `HMI_Cmd_Stop` (NC), `/wd_trip` (NC), and `/HMI_Sts_EStop` (NC) in series so homing only runs when commanded from SoftHMI and re-homing is allowed:
  ```text
  |---[ pwr_Status ]---[ HMI_Cmd_Home ]---[/ HMI_Cmd_Stop ]---[/ wd_trip ]---[/ HMI_Sts_EStop ]---[ HM (MC_Home) ]---|
  ```
- Keep outputs `Done => Hm_D`, `Busy => Hm_bsy`, `CommandAborted => Hm_Ca`, `Error => Hm_Err`, `ErrorID => Hm_ErrID`.
  > **Important:** Keep the `Done` output coil as **`Hm_D`**. Never wire `HM.Done` to `HMI_Cmd_MoveRel` — doing so overwrites SoftHMI's move button every scan and auto-triggers Rung 5 as soon as homing finishes.

### Rung 5 (`mvr` — `MC_MoveRelative`)
1. **Trigger (`Execute`):** use `HMI_Cmd_MoveRel` **only**, in series with `pwr_Status`, `/HMI_Cmd_Stop` and `/wd_trip`:
   ```text
   |---[ HMI_Cmd_MoveRel ]---[ pwr_Status ]---[/ HMI_Cmd_Stop ]---[/ wd_trip ]---[ mvr (MC_MoveRelative) ]---|
   ```
   > **Do not use `Hm_D` as the trigger.** `Hm_D` (MC_Home `Done`) stays TRUE after homing, so `mvr.Execute := Hm_D` starts a relative move by itself as soon as homing finishes. Your starter `Section0` ladder may do this (`Hm_D` -> `mvr.Execute`) with large hard-coded `Distance` / `Velocity` literals. Replace it as described here before powering the servo.
2. **Replace hardcoded literals with plain `HMI_Param_*` variable names:**
   - `Distance` → `HMI_Param_TargetPos` *(replaces `LREAL#500000.0`)*
   - `Velocity` → `HMI_Param_TargetVel` *(replaces `LREAL#1000000.0`)*
   - `Acceleration` → `HMI_Param_Accel` *(replaces `LREAL#500.0`)*
   - `Deceleration` → `HMI_Param_Decel` *(replaces `LREAL#500.0`)*
   - `Jerk` → `HMI_Param_Jerk` *(replaces `0`)*
   - `BufferMode` → `_eMC_BUFFER_MODE#_mcAborting`
   > **Sysmac Ladder Pin Rule:** Ladder FB input pins only accept a **single variable name or literal** — do **not** type inline expressions like `MIN(500000.0, ABS(...))` directly onto an FB pin (Sysmac Studio flags them as *"variable not registered"* build errors).
   >
   > **Optional PLC-side 3,000 RPM Clamp:** If you want PLC-side clamping in addition to SoftHMI's limit, add an **Inline ST** box *before* Rung 5 writing to local `LREAL` variables (`cmd_vel`, `cmd_acc`, `cmd_dec`, `cmd_jerk`) and wire those to `mvr`:
   > ```iecst
   > cmd_vel  := LIMIT(1.0, ABS(HMI_Param_TargetVel), 500000.0);
   > cmd_acc  := MAX(1.0, ABS(HMI_Param_Accel));
   > cmd_dec  := MAX(1.0, ABS(HMI_Param_Decel));
   > cmd_jerk := MAX(0.0, HMI_Param_Jerk);
   > ```
   > **Speed Cap Warning (`R88M-K20030H-BS2` = 3,000 RPM max):** Your original literal `LREAL#1000000.0` pls/s equals **6,000 RPM** at `10,000 pls/rev`! Keep commanded velocity ≤ `500,000.0 pls/s` (adjust to `3000.0 * pls_per_rev / 60.0` if your electronic gear ratio differs).
3. **Fix swapped `Busy` / `Active` output pins** (from your original `Section0` screenshot):
   - Wire `Busy => mv_Bsy` (was `mv_Actv`)
   - Wire `Active => mv_Actv` (was `mv_Bsy`)
   - Keep `Done => mv_D`, `CommandAborted => mv_Ca`, `Error => mv_Err`, `ErrorID => mv_ErrID`.

---

## Step 3 — Add Rungs 6–9 for Full HMI Control & Hardware Status Mimic

### Rung 6 — `fbReset` (`MC_Reset`)
- Input `Execute := HMI_Cmd_Reset`, `Axis := MC_Axis000`.

### Rung 7 — `fbStop` (`MC_Stop`)
- `Execute`: parallel **OR** branch of `HMI_Cmd_Stop` (NO), `wd_trip` (NO), and `HMI_Sts_EStop` (NO).
- `Axis := MC_Axis000`, `Deceleration := HMI_Param_Decel` *(or `cmd_dec` if using the Inline ST clamp)*, `Jerk := 0.0`, `BufferMode := _eMC_BUFFER_MODE#_mcAborting` *(per W508 §3-141, `MC_Stop` does not execute while `Status.ErrorStop` is `TRUE`)*.

### Rung 8 — `fbJog` (`MC_MoveJog`)
- `Axis := MC_Axis000`
- `PositiveEnable`: ladder contacts `HMI_Cmd_JogFwd` (NO) — `/HMI_Cmd_JogRev` (NC) — `pwr_Status` (NO) — `/HMI_Cmd_Stop` (NC) — `/wd_trip` (NC) *(optionally gated by Inline ST `jog_pos_ok` checking `MC_Axis000.Act.Pos < 5000000.0`)*
- `NegativeEnable`: ladder contacts `HMI_Cmd_JogRev` (NO) — `/HMI_Cmd_JogFwd` (NC) — `pwr_Status` (NO) — `/HMI_Cmd_Stop` (NC) — `/wd_trip` (NC) *(optionally gated by Inline ST `jog_neg_ok` checking `MC_Axis000.Act.Pos > -5000000.0`)*
- `Velocity := HMI_Param_TargetVel` *(or `cmd_vel`)*
- `Acceleration := HMI_Param_Accel` *(or `cmd_acc`)*
- `Deceleration := HMI_Param_Decel` *(or `cmd_dec`)*

### Rung 8b — `fbMoveAbs` (`MC_MoveAbsolute`)
- `Axis := MC_Axis000`
- `Execute`: `rtMoveAbs.Q AND pwr_Status AND cmdOk AND (ABS(HMI_Param_TargetPos) <= 5000000.0)`
- `Position := HMI_Param_TargetPos`, `Velocity := cmd_vel`, `Acceleration := cmd_acc`, `Deceleration := cmd_dec`, `Jerk := cmd_jerk`
- `Direction := _eMC_DIRECTION#_mcNoDirection`, `BufferMode := _eMC_BUFFER_MODE#_mcAborting`
- Diagnostic outputs: combine `mvr` and `fbMoveAbs` scratchpad outputs (`mvr_D OR mva_D => mv_D`, `mvr_Bsy OR mva_Bsy => mv_Bsy`, `mvr_Actv OR mva_Actv => mv_Actv`, `mvr_Ca OR mva_Ca => mv_Ca`, `mvr_Err OR mva_Err => mv_Err`, and `mva_ErrID`/`mvr_ErrID => mv_ErrID`) as shown in [HMI_Interface.st](HMI_Interface.st).

### Rung 9 — Telemetry & Hardware Status Feedback (Inline ST Box)
Insert an **Inline ST** box on Rung 9 (or equivalent `MOV` rungs) and paste:

```iecst
HMI_Act_Pos        := MC_Axis000.Act.Pos;
HMI_Act_Vel        := MC_Axis000.Act.Vel;
HMI_Act_Torque     := MC_Axis000.Act.Trq;
HMI_Act_FollowErr  := MC_Axis000.Cmd.Pos - MC_Axis000.Act.Pos;
pwr_homed          := MC_Axis000.Details.Homed;
HMI_Sts_DrvReady   := MC_Axis000.DrvStatus.Ready;
HMI_Sts_Busy       := MC_Axis000.Status.Discrete OR MC_Axis000.Status.Continuous OR MC_Axis000.Details.Homing;
HMI_Sts_AxisError  := MC_Axis000.MFaultLvl.Active;
HMI_Sts_DriveFault := MC_Axis000.DrvStatus.DrvAlarm;
HMI_Sts_ErrorID    := MC_Axis000.MFaultLvl.Code;
HMI_Sts_TravelBlocked := (HMI_Cmd_MoveRel AND (ABS(MC_Axis000.Act.Pos + HMI_Param_TargetPos) > 5000000.0))
                          OR (HMI_Cmd_MoveAbs AND (ABS(HMI_Param_TargetPos) > 5000000.0));
HMI_Sts_PLCRun     := TRUE;
HMI_Sts_ECATOk     := _EC_PDActive AND (_EC_ErrSta = 16#0000);
HMI_Sts_DrvMainPwr := MC_Axis000.DrvStatus.MainPower;
HMI_Sts_DrvPOT     := MC_Axis000.DrvStatus.P_OT;
HMI_Sts_DrvNOT     := MC_Axis000.DrvStatus.N_OT;
// Optional: HMI_Sts_EStop := NOT Safety_EStop_OK;
```

---

## Step 3b — HMI Watchdog & Travel Clamp (UNVERIFIED ON HARDWARE)

SoftHMI writes `HMI_Heartbeat` (UDINT, incremented every 100 ms). If the PC or network dies while a jog is held, the PLC must stop on its own. Add the globals `HMI_Heartbeat`, `HMI_Sts_WdTrip`, `HMI_Sts_TravelBlocked` (already in the TSV files) and put this Inline ST box **first** in `Section0` (locals: `wdTon : TON`, `wd_last : UDINT`, `wd_changed`, `wd_armed`, `wd_trip : BOOL`):

```iecst
wd_changed := HMI_Heartbeat <> wd_last;
wd_last    := HMI_Heartbeat;
IF wd_changed THEN wd_armed := TRUE; END_IF;
wdTon(IN := wd_armed AND NOT wd_changed, PT := T#1s);
wd_trip := wd_armed AND wdTon.Q;
HMI_Sts_WdTrip := wd_trip;
IF wd_trip OR HMI_Sts_EStop THEN
    startpg := FALSE;
    HMI_Cmd_ServoOn := FALSE;
    HMI_Cmd_JogFwd := FALSE; HMI_Cmd_JogRev := FALSE;
    HMI_Cmd_MoveRel := FALSE; HMI_Cmd_MoveAbs := FALSE; HMI_Cmd_Home := FALSE;
END_IF;
```

Then use `NOT wd_trip AND NOT HMI_Sts_EStop` in the `Execute`/`Enable` conditions of `HM`, `mvr`, `fbMoveAbs`, `fbJog`, and `fbStop.Execute := HMI_Cmd_Stop OR wd_trip OR HMI_Sts_EStop`. For the travel clamp, add `ABS(MC_Axis000.Act.Pos + HMI_Param_TargetPos) <= 5000000.0` to `mvr.Execute` and `ABS(HMI_Param_TargetPos) <= 5000000.0` to `fbMoveAbs.Execute` (set `5000000.0` to your real software limit). The full version is in [HMI_Interface.st](HMI_Interface.st) sections 0 to 6.

The watchdog arms on the first heartbeat change, so it does not trip while no HMI has ever connected. It clears when the heartbeat resumes. SoftHMI also forces all momentary commands FALSE every time it (re)connects.

---

## Step 4 — Offline Axis Settings & Build Check

1. Open **Configurations and Setup → Motion Control Setup → Axis Settings → `MC_Axis000`**:
   - Check **Unit Conversion Settings** (`Command Pulse` / `pls/rev`). Set SoftHMI's **Motor pls/rev** spinbox (`10000` default) to match this value so SoftHMI's RPM readout is exact.
   - Confirm **Maximum Velocity** does not exceed **3,000 RPM** (`500,000 pls/s` at `10,000 pls/rev`) and verify **Software Limits** match your training station travel.
2. Press **`F7` (Build Controller)** and confirm **0 Errors, 0 Warnings** on `Section0` and Global Variables.
3. *(Optional offline test)* Use Sysmac Studio's **Simulation → Run** to verify `Lock1`, `pwr1`, `HM`, `mvr`, and Inline ST feedback rungs toggle cleanly before hardware commissioning.
