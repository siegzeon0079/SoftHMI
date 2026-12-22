# WinUSB Setup Guide for Windows Core Isolation (HVCI)

On Windows 11 systems with **Memory Integrity / Core Isolation (HVCI)** enabled, legacy Omron kernel-mode USB drivers (`PTUsbDrvS7.sys` / `PTUDS7`, `NSX_CUSB.sys`) fail to load with **Device Manager Code 39** (`CM_PROB_DRIVER_FAILED_LOAD`) or **Code 52** (driver signature enforcement).

SoftHMI avoids disabling Core Isolation by using Microsoft's inbox **`WinUSB.sys`** driver together with the userspace `PyUsbBulkTransport` (`pyusb` + `libusb-1.0`).

> **Note:** Hardware writes remain gated (`allow_hardware_writes=False`) until Gate B live read-only verification and trace checks pass on your bench.

For the standalone USB bench app (`SoftHMI-USB.exe`), install optional USB dependencies with:

```powershell
.venv\Scripts\pip.exe install -r requirements-usb.txt
```

SoftHMI also includes a built-in, non-elevated-by-default WinUSB helper (`src_usb/winusb_installer.py`) that invokes an elevated `wdi-simple.exe` (`pbatard/libwdi` `v1.5.1`, GNU LGPL-3.0-or-later, upstream source: <https://github.com/pbatard/libwdi/releases/tag/v1.5.1>) out-of-process. `WDI_SIMPLE_SHA256` is pinned in `src_usb/winusb_installer.py` for the local `pbatard/libwdi` `v1.5.1` (`Release|x64`, WinUSB-only) build staged via `scripts/fetch_libwdi.py --local-file`; `scripts/fetch_libwdi.py` still fails closed on any unverified or mismatched binary, and **Zadig** remains supported as the manual fallback. Automated bundling in `.github/workflows/release.yml` remains gated on a verified non-empty `WDI_SIMPLE_SHA256` pin.

---

## 1. Zero-Driver Alternative for NJ301 PLC

If you are connecting to an **Omron NJ301-1100**, you do **not** need USB drivers at all:
- Connect an Ethernet cable to the NJ301 Built-in EtherNet/IP Port (default `192.168.250.1`).
- In SoftHMI, select **`EtherNet/IP (Native)`** (`NativeCipTransport`).
- This works with Windows Core Isolation enabled and requires zero driver installation.

---

## 2. Binding `WinUSB` with Zadig (Accurax G5 `CN7` & NJ301 USB)

1. Download **Zadig** from [zadig.akeo.ie](https://zadig.akeo.ie/) (no installer required).
2. Connect your Omron device via USB and power it on:
   - **Accurax G5 Servo (`CN7`):** `VID_0590&PID_0085`
   - **SYSMAC PLC / NJ301 USB:** `VID_0590&PID_005B`
3. Run `zadig.exe` as Administrator.
4. Open **Options -> List All Devices** (and uncheck *Ignore Hubs or Composite Parents* if the device does not appear).
5. Select your Omron device in the dropdown and verify the **USB ID** matches:
   - `0590` `0085` for Accurax G5 (`CN7`)
   - `0590` `005B` for SYSMAC PLC
6. In the target driver box (to the right of the green arrow), select **`WinUSB`** (the default inbox Microsoft driver).
7. Click **Replace Driver** (or **Install Driver**) and wait for completion.
8. Verify in SoftHMI (`tools/usb_direct_tool.py scan` or the **USB Direct** dialog): the device should report `Driver='WinUSB'` and `Ready=True`.

---

## 3. Reverting to Omron Drivers (for CX-Drive / Sysmac Studio)

Omron's CX-Drive and Sysmac Studio expect the proprietary Omron kernel drivers (`PTUDS7` / `NSX_CUSB`) when Core Isolation is disabled. To revert a `WinUSB`-bound device:

1. Open **Device Manager** (`devmgmt.msc`).
2. Locate the device under **Universal Serial Bus devices** (where Zadig places `WinUSB` devices).
3. Right-click the device -> **Uninstall device**.
4. Check **Attempt to remove the driver for this device** (or *Delete the driver software for this device*) and click **Uninstall**.
5. Unplug and reconnect the USB cable, or click **Action -> Scan for hardware changes**.
6. Windows will re-bind the previously installed Omron driver (or prompt to install it).
