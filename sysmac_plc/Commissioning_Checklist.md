# SoftHMI — First-Connection Commissioning Checklist

**Station:** Omron NJ301-1100 (Sysmac Studio v1.30 / v1.60) + Accurax G5 (`R88D-KN02H-ECT`) + `R88M-K20030H-BS2` (max **3,000 RPM**)  
**HMI:** `dist\SoftHMI.exe` (or `.venv\Scripts\python.exe main.py`)

---

## 1. Pre-Power Safety & Mechanical Checks
- [ ] Hardwired **E-Stop** mushroom button tested and functional (cuts servo main power / STO).
- [ ] Motor shaft uncoupled or linear stage travel path is completely clear of obstructions.
- [ ] Positive/Negative overtravel limits (`P_OT` / `N_OT`) and home sensor wired or safely configured.
- [ ] Accurax G5 control power (24 V / L1C-L2C) and main power (L1-L2-L3) verified.

## 2. Ethernet & Subnet Setup
- [ ] Connect PC Ethernet directly (or via switch) to NJ301-1100 **Built-in EtherNet/IP Port** (Port 1, default `192.168.250.1`).
- [ ] Set PC NIC IPv4 to static `192.168.250.10`, subnet mask `255.255.255.0`.
- [ ] Verify link reachability:
  ```powershell
  ping 192.168.250.1
  ```

## 3. Sysmac Studio Transfer & EtherCAT Verification
- [ ] Build Controller (`F7`) → **0 Errors** (using updated `Section0` per [Section0_Ladder_Guide.md](Section0_Ladder_Guide.md) or [HMI_Interface.st](HMI_Interface.st)).
- [ ] Go Online → **Transfer to Controller** (include Global Variables & Axis Settings).
- [ ] Switch NJ301-1100 to **RUN** mode (`RUN` LED solid green).
- [ ] Open **EtherCAT** diagnostics in Sysmac Studio: confirm master and `R88D-KN02H-ECT` slave are **`OP` (Operational)**.
- [ ] Check G5 7-segment display: shows **`bb`** (baseblock / ready) or **`00`**, with **no `E.xx`** alarm code.

## 4. Read-Only CIP Tag Pre-Flight Check
Run the tag auditor before opening SoftHMI:
```powershell
.venv\Scripts\python.exe tools\plc_tag_checker.py --ip 192.168.250.1 --profile "Test Ladder (Section0)"
```
- [ ] Confirm **`Matched SoftHMI tags: 48/48`** and **`All SoftHMI tags verified on PLC!`**.

## 5. First Live Connection in SoftHMI
- [ ] Launch `dist\SoftHMI.exe` (or `python main.py`).
- [ ] Confirm **Tag Profile** = `Test Ladder (Section0)` and **PLC IP** = `192.168.250.1`.
- [ ] Select **`EtherNet/IP (Native)`** (or `EtherNet/IP (aphyt)` if installed) in the top-bar **Connection Mode** dropdown (`cbo_conn_mode`), then click **`Connect`**.
- [ ] Verify header status badge turns green (**`● CONNECTED`**) and fault banner reads **`SYSTEM NORMAL — NO ACTIVE FAULTS`**.
- [ ] Verify **Hardware Status Mimic** (`frame_hw_status`):
  - NJ301: `PWR`, `RUN`, `EIP` green; `ERR` off
  - EtherCAT: `ECAT OP` green
  - Accurax G5: `MAIN` + `RDY` lit, 7-segment showing `bb`
- [ ] Confirm **Motor `pls/rev`** (`spin_pulses_per_rev`, default `10000`) matches `MC_Axis000` Unit Conversion Settings so RPM readouts are accurate.
- [ ] Optional manual position-scaling check: with servo torque disabled, brake disengaged, load secured, and the shaft safe to turn, use **Commissioning Wizard → Calibrate Position Scaling**. Capture the marked-shaft baseline, turn by the selected half/full revolution in one direction, then return by the same amount and capture again. The wizard reads CoE `6064` in drive command units and `MC_Axis.Act.Pos` in the current Sysmac axis units; it does not command motion or write settings. Confirm the units expected by the specific Sysmac conversion field and SoftHMI native axis values before using either candidate. Simulation is not valid for this hardware check.

## 6. Safety Logic Verification (Run BEFORE Any Energized Motion)
Do these with the servo **disabled / motor uncoupled** (and **Commissioning Engineer** sign-off for E-Stop/STO polarity and watchdog behavior) before any real motion:
- [ ] Confirm `mvr.Execute` is driven by `HMI_Cmd_MoveRel` only: finish homing and verify **no relative move starts by itself** (`Hm_D` must not trigger `mvr`).
- [ ] Confirm `Distance`, `Velocity`, `Acceleration`, `Deceleration` come from `HMI_Param_*` (no hard-coded `100000000.0` / `10000000.0` literals).
- [ ] Watchdog: connect SoftHMI, confirm `HMI_Heartbeat` increments in Sysmac Studio watch. Hold jog, then unplug the Ethernet cable: the axis must stop within ~1 s and `HMI_Sts_WdTrip` must go TRUE; `HMI_Cmd_JogFwd` and `startpg` must read FALSE after the PLC trips.
- [ ] Reconnect: after the cable is back, confirm the axis does **not** resume jogging and SoftHMI logs `PLC watchdog recovered`.
- [ ] Travel clamp: command a relative move that would exceed the `TRAVEL_LIMIT` constant; confirm it is refused and `HMI_Sts_TravelBlocked` is TRUE.
- [ ] Confirm `MAX_VEL` / `TRAVEL_LIMIT` constants match `MC_Axis000` unit conversion and software limits (signed off by **Commissioning Engineer**).

## 7. Low-Speed Motion Verification Sequence
1. **Servo Enable:** Enable **`MC ENABLE (mc_en)`** → click **`SERVO ON (MC_Power)`** (or **`START PG`**). Confirm G5 7-segment changes `bb` → `run`, `SVON` lamp lights, and `pwr_Status` turns green.
2. **Low-Speed Jog (`<= 60 RPM`):** Set Target Velocity to **`10000 pls/s`** (`60 RPM` @ `10,000 pls/rev`), Accel/Decel = `20000 pls/s²`.
   - Hold **`JOG +`** briefly → confirm positive `Act.Pos` / `Act.Vel` and motor rotation; release → confirm immediate stop.
   - Hold **`JOG -`** briefly → confirm negative motion; release → confirm immediate stop.
3. **Fail-Safe Tests:**
   - While jogging, press **`Esc`** → confirm `MC_Stop` halts motion immediately.
   - While holding Jog, `Alt+Tab` to another window → confirm `WindowDeactivate` releases Jog automatically.
4. **Homing (`MC_Home`):** Click **`HOME AXIS`** → confirm axis homes cleanly and `HOMED` (`pwr_homed`) turns green.
5. **Small Relative Move (`MC_MoveRelative`):** Command a small distance (e.g. `10000 pls` = 1 rev @ `10000 pls/s`) → click **`EXECUTE MOVE REL`**. Confirm `mv_D` (`Done`) lights and Tab 2 live trend + **Record CSV** work.

---

## 8. Quick Troubleshooting

| Symptom | Likely Cause | Fix |
|---|---|---|
| `Connect` times out / `DISCONNECTED` | Wrong PC subnet or cable in Port 2 | Set PC NIC to `192.168.250.x / 255.255.255.0` and use NJ301 Built-in EIP Port. |
| `plc_tag_checker.py` reports `[MISSING]` tags | Variables still in POU `Internals` or `Network Publish` is `Do not publish` | Move all 48 tags to **Global Variables** with `Publish Only`, delete from `Internals`, rebuild & transfer. |
| `DrvReady = FALSE` / G5 shows `nrd` | Main power off, STO open, or EtherCAT not `OP` | Check L1/L2/L3 main power, STO jumper/safety relay, and EtherCAT ring status. |
| `lbl_fault_banner` shows `0xXXXX` / G5 `E.xx` | Overtravel (`0x5430`), following error, or drive alarm | Check Tab 3 **Diagnostics & Alarm Log** for decoded cause, clear physical condition, click **`RESET FAULT`**. |
| RPM readout doesn't match actual shaft speed | `spin_pulses_per_rev` != Sysmac `pls/rev` | Match SoftHMI `Motor pls/rev` to `MC_Axis000` Unit Conversion Settings. |
