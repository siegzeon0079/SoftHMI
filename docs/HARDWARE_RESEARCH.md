# Hardware Research: Omron Accurax G5 (`R88D-KN02H-ECT` + `R88M-K20030H-BS2`)

Reference: Omron *i576 Accurax G5 EtherCAT User's Manual* (Omron Cat. No. I576, not redistributed in this repository)  
Target PLC: **Omron NJ301-1100** (Sysmac Studio v1.30)

---

## 1. Target Hardware Overview

### Servo Drive: `R88D-KN02H-ECT`
- **Supply Voltage:** Single-phase or 3-phase 200–240 VAC (170–264 V), 50/60 Hz (control circuit: single-phase 200–240 VAC)
- **Rated Capacity / Current:** 200 W | 1.6 A rms continuous output
- **CoE Identity (`1018 hex`):**
  - `1018:01` Vendor ID: `0x00000083` (OMRON)
  - `1018:02` Product Code: `0x00000006` (`R88D-KN02H-ECT`)
  - `1018:03` Revision Number: Bits `16–31` = Major Unit Version, Bits `0–15` = Minor Unit Version (`Ver. 1.0`, `Ver. 2.0`, `Ver. 2.1+`)
  - `1018:04` Serial Number: `0x00000000` on Unit Version `2.0` or earlier; non-zero OMRON serial on Unit Version `2.1+` (Sysmac Device)
  - `100A hex` Manufacturer Software Version: `"V*.**"` string (`1009 hex` Hardware Version is unused on G5)

### Servomotor: `R88M-K20030H-BS2`
- **Pairing:** Exact 200 W / 200 VAC match for `R88D-KN02H-ECT` (Section 2-3-3, p. 2-15)
- **Ratings (Section 3-3-2, p. 3-38):** 200 W, 200 VAC, **3,000 r/min rated** (6,000 r/min max), `0.64 N·m` rated / `1.91 N·m` peak torque, `1.5 A` rms rated current
- **Encoder (`H`):** **20-bit Incremental Optical Encoder** (`1,048,576` counts/rev = `262,144` A/B quadrature cycles/rev × 4, 1 Z-pulse/rev)
  - **No backup battery required** (no `R88A-BAT01G` on CN1 pins 14–15, and no `4102 hex` absolute-encoder setup needed).
  - Position is cleared on power cycle — **`MC_Home` is required** after powering up.
  - Supports the drive's **Encoder Overheating Warning** (enabled only on 20-bit incremental encoders, Section 12-2-2, p. 12-6).
- **Holding Brake (`B`):** `24 VDC ± 5%`, `0.36 A` (`9 W` at 20 °C), `1.27 N·m` static friction torque, `15 ms` max release time, `50 ms` max attraction time
- **Shaft (`S2`):** Straight shaft with key and tap (no oil seal)

---

## 2. Operating Without a CN1 Cable (Bench Commissioning)

Per **Section 3-1-6 (p. 3-18)**, unused CN1 input pins do not need to be wired. When running without a CN1 cable, configure the **default Normally-Closed (NC) inputs** so the drive does not fault or inhibit motion (Section 7-1-1, p. 7-2 & Section 9-6, p. 9-41):

1. **`3504.00` (`Pn504` — Drive Prohibition Input Selection, INT16, Attr `C`) = `1`:** Disables `POT` (`IN2`) and `NOT` (`IN3`) so leaving them open does not trip **Error `38.0`** (*Drive Prohibition Input Error*).
2. **`3400.00`–`3407.00` (`Pn400.0`–`Pn407.2` — Input Signal Selection 1–8, U32, Attr `C`) = `0x00000000`:** Sets all 8 CN1 inputs (`SI1`–`SI8`, Position/Speed/Torque modes) to `0: Disabled - Contact NO` (defaults: `3400=94h` `STOP`, `3401=81h`, `3402=82h`, `3403=22h`, `3404=28h`, `3405=21h`, `3406=20h`, `3407=2Eh`).
3. **`3410.00` (`Pn410.0`–`Pn410.2` — Output Signal Selection 1, U32, Attr `C`, default `03h` = `BKIR`) = `0x00000000`:** Sets CN1 Output 1 to `0: Disabled - Contact NO` when no CN1 brake relay is wired (leave `3411.00` / `Pn411` `READY` intact).
4. **Optional Bench Setting — `6065.00` (`Pn739` — Following Error Window, U32, Attr `A`, default `100000`) = `2097152`:** Widens following error threshold to `2 × 1,048,576 counts/rev` (**2 motor revolutions** on the 20-bit incremental encoder; `8 × 262,144` A/B cycles) to avoid nuisance Error `24.0` trips during bench testing.
5. **Apply Attribute C changes:** `3400`–`3410` and `3504` have **Attribute C** — save to EEPROM (`1010:01` = `0x65766173`) and cycle control power (or execute `4100 hex` Config = `0x666E6F63` then power-cycle) for changes to take effect.
6. **`CN8` (STO Safety) is separate from CN1:** Keep the factory **CN8 jumper plug** installed (or wire a 24 VDC safety relay to `SF1`/`SF2`), otherwise Safe Torque Off remains active.

---

## 3. Holding Brake Wiring & Temporary Direct-Power Precautions

### Why the Brake Cannot Wire Directly to CN1
The CN1 output transistor (`OUTM1` / `BKIR`) is rated for **max 30 VDC / 50 mA**, whereas the `R88M-K20030H-BS2` holding brake draws **24 VDC / 0.36 A (9 W)**. Connecting the brake directly to CN1 will damage the drive output.

### Proper Drive-Controlled Wiring (Section 4-2-2, p. 4-14)
Use an external **24 VDC relay** (OMRON recommends **MY2 24 VDC**):
1. **Drive → Relay Coil:** Wire an external 24 VDC supply + relay coil across **CN1 Pin 1 (`OUTM1` / default `BKIR`)** and **CN1 Pin 2 (`OUTM1COM`)**, with a flyback diode across the relay coil.
2. **Relay NO Contact → Motor Brake:** Switch **24 VDC** through the relay's NO contact to the motor brake cable's two wires (**Pin 1 = Black**, **Pin 2 = Brown** — **non-polarized**), with a surge suppressor/diode across the brake coil to protect the relay contacts.
3. **Timing Objects:** Once wired, the drive automatically controls the brake on Servo ON/OFF and faults (`3437 hex` *Brake Timing when Stopped*, `3438 hex` *Brake Timing During Operation*).

### Precautions While Powering the Brake Directly on the Bench
- **Horizontal / unloaded bench testing only:** Never hard-wire the brake energized on a vertical or gravity-loaded axis (the load will free-fall on E-Stop, Servo OFF, or drive fault).
- **Voltage tolerance:** Keep supply within **24 VDC ± 5% (22.8–25.2 V)** at ≥ 0.5 A; undervoltage causes brake drag and overheating.
- **Thermal & holding-only rule:** Turn the 24 V brake supply off when idle (the 9 W coil warms the motor/encoder), and ensure the motor is stopped before cutting brake power (holding brake only, not for dynamic stops).

---

## 4. Required Cables, Connectors & Peripherals (`R88D-KN02H-ECT` + `R88M-K20030H-BS2`)

*Source: Section 2-3-5 (p. 2-21–2-28) & Section 3-5 (p. 3-76–3-91).*  
For 50–750 W 3,000 r/min G5 motors with a brake, motor power and brake use **separate connectors**.

### Motor ↔ Servo Drive Cables (3 Separate Cables)

| Connection | Standard Cable (`003`=3 m, `005`=5 m, `010`=10 m…) | Flexible / Robot Cable | Bare Connector Kit (DIY) | Pinout / Notes |
|---|---|---|---|---|
| **Motor Power** (`CNB` U/V/W/FG ↔ Motor) | `R88A-CAKA003S` *(003/005/010/015/020/030/040/050)* | `R88A-CAKA003SR` | `R88A-CNK11A` (motor side) | 4-pin (`JN8FT04SJ1`): `1`=U (Red), `2`=V (White), `3`=W (Blue), `4`=FG (Green/Yellow) |
| **Motor Brake** (External 24 V relay ↔ Motor) | `R88A-CAKA003B` *(003/005/010…050)* | `R88A-CAKA003BR` | `R88A-CNK11B` (motor side) | 2-pin (`JN4FT02SJM-R`): `1`=Black, `2`=Brown (non-polarized, 24 VDC 0.36 A) |
| **Encoder** (`CN2` ↔ Motor) | `R88A-CRKA003C` *(003/005/010…050)* | `R88A-CRKA003CR` | `R88A-CNW01R` (drive CN2) + `R88A-CNK02R` (motor) | For 20-bit incremental encoder |

### Control I/O (`CN1`), Brake Interlock & Safety (`CN8`)

| Purpose | Recommended Omron Part(s) | Notes |
|---|---|---|
| **CN1 Control I/O Breakout** (`BKIR`, `/ALM`, limits) | **Plug-and-play:** Cable `XW2Z-100J-B34` (1 m) or `XW2Z-200J-B34` (2 m) + Terminal Block `XW2B-20G4` (M3), `XW2B-20G5` (M3.5), or `XW2D-20G6` (M3)<br>**DIY:** `R88A-CNW01C` (CN1 connector kit) | Exposes CN1 Pin 1 (`OUTM1`/`BKIR`) & Pin 2 (`OUTM1COM`) for automatic brake relay control |
| **External Brake Relay** | **OMRON MY2 (24 VDC)** relay + 24 VDC PSU + flyback/surge diodes | Driven by CN1 `OUTM1`/`OUTM1COM`; switches 24 VDC to `R88A-CAKAB` |
| **CN8 Safety (STO)** | Factory **CN8 jumper plug** (included with drive), or `R88A-CNK81S` connector | Required for `SF1`/`SF2` even when CN1 is omitted |

### Communications & Power

| Connection | Recommended Cable / Parts | Notes |
|---|---|---|
| **EtherCAT (`ECAT IN` / `ECAT OUT`)** | Cat5e+ double-shielded (foil + braid) twisted pair (`NETSTAR-C5E SAB`, `KETH-SB`, `FAE-5004`, `KETH-PSB-OMR`) | RJ45 shielded, max 100 m per hop (NJ301 ↔ `ECAT IN`) |
| **USB (`CN7` ↔ PC for CX-Drive)** *(optional)* | Commercial shielded **USB 2.0 Mini-B** cable with ferrite core | Direct drive configuration/monitoring in CX-Drive (Section 3-1-14, p. 3-32) |
| **Main & Control AC Power** (`CNA`) | Local 200–240 VAC single-phase or 3-phase wiring + breaker/contactor/EMC filter | `CNA` (`L1`/`L3` or `L1`/`L2`/`L3`, `L1C`/`L2C`) |

> **Not needed for `R88M-K20030H-BS2`:** Absolute Encoder Battery Cable (`R88A-CRGD0R3C`) and Backup Battery (`R88A-BAT01G`) are **not** required because the `H` suffix specifies an incremental encoder.
