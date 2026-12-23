# USB Direct Bench Utility (`SoftHMI-USB`)

Standalone Windows USB Direct & FINS-over-USB (`NSX_CUSB`) diagnostic bench for Omron NJ301-1100 PLCs and Accurax G5 (`R88D-KN02H-ECT`) servo drives. Kept completely decoupled from the main `SoftHMI.exe` runtime (zero `pyqtgraph`, `numpy`, or EtherNet/IP CIP imports).

Back to [SoftHMI README](../README.md) · Driver setup: [WINUSB_SETUP.md](WINUSB_SETUP.md)

## Screenshot (Mock USB Bench)

![SoftHMI-USB — Mock USB Bench Mode](../assets/screenshots/usb_bench_mock.png)

---

## 1. Launching the Utility

### Standalone Executable
Run **`dist\SoftHMI-USB.exe`** directly (built via `.\scripts\build_exe.ps1 -UsbBench` or `-UsbBench -Dev`).

### Python Environment
```powershell
.venv\Scripts\python.exe usb_bench_main.py
.venv\Scripts\python.exe usb_bench_main.py --smoke-test
.venv\Scripts\python.exe usb_bench_main.py --trace
```

- `--smoke-test`: Exercises startup and UI initialization offline (`QT_QPA_PLATFORM=offscreen` compatible).
- `--trace`: Enables hex/IOCTL trace logging for USB transport troubleshooting.

---

## 2. Safety Defaults & Capabilities

- **Read-only by default (`allow_hardware_writes=False`):** Hardware write operations remain disabled unless explicitly unlocked after read-only verification and engineering approval.
- **Device & Driver Discovery:** Windows SetupAPI/CfgMgr32 scan (`VID_0590`), driver health checks (`PTUDS7`, `NSX_CUSB`, `WinUSB`), and hot-plug auto-refresh.
- **Mock USB Bench:** Built-in offline simulation mode for testing workflows without physical USB hardware.
- **G5 CN7 & PLC USB Diagnostics:** Searchable `Pn*` parameter viewer/diff preview, CN7 status & alarm history, CN1-disable / 30% torque-cap bench presets, 3-drive clone workflow, and PLC EtherNet/IP IP recovery + USB FINS (`NSX_CUSB`) diagnostics.
- **Proprietary Driver Policy:** Omron USB drivers are installed separately by the user and are never bundled. For WinUSB/Zadig driver setup, see [WINUSB_SETUP.md](WINUSB_SETUP.md).

---

## 3. CLI Companion (`tools/usb_direct_tool.py`)

For headless Windows USB discovery and driver health checks:

```powershell
.venv\Scripts\python.exe tools\usb_direct_tool.py scan
.venv\Scripts\python.exe tools\usb_direct_tool.py driver-check
```
