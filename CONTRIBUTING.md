# Contributing to SoftHMI

Thank you for contributing to SoftHMI! Most development and automated testing can be done **100% offline in Simulation Mode** without an Omron NJ301 PLC or Accurax G5 drive.

## Development Setup

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

Run the desktop application locally (defaults to Simulation Mode):
```powershell
python main.py
```

## Code Quality & Testing

Before opening a pull request, verify both linting and the full offline test suite pass:

```powershell
.venv\Scripts\ruff.exe check .
$env:QT_QPA_PLATFORM='offscreen'
.venv\Scripts\python.exe -m pytest -q
```

- Keep internal application modules in `src/`, standalone CLIs in `tools/`, packaging scripts in `scripts/`, and tests in `tests/`.
- Never commit proprietary vendor drivers (`Drivers/`, `*.sys`, `*.cat`, `*.inf`), vendor PDF manuals (`*.pdf`), or site-specific `.smc2` project archives.
- Preserve compact `1024×720` layout clearance and English/Spanish (`src/i18n.py`) parity for UI additions.

## Industrial Safety Expectations

- Any changes touching motion commands, interlocks, role gates, or SDO/USB writes must preserve Servo-OFF / E-Stop safety guards and include unit tests.
- Hardware USB write paths (`src/g5_usb_direct.py`) must remain gated behind `allow_hardware_writes=False` until live trace verification is completed.
