"""Tests for pytest watchdog timeout configuration and build/release script timers."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import conftest as softhmi_conftest


def test_conftest_timeout_defaults_and_options(request: Any) -> None:
    """Verify default watchdog constants and registered pytest CLI options."""
    assert softhmi_conftest.DEFAULT_TEST_TIMEOUT_SEC == 30.0
    assert softhmi_conftest.DEFAULT_SUITE_TIMEOUT_SEC == 180.0
    expected_test = float(os.environ.get("SOFTHMI_TEST_TIMEOUT", softhmi_conftest.DEFAULT_TEST_TIMEOUT_SEC))
    expected_suite = float(os.environ.get("SOFTHMI_SUITE_TIMEOUT", softhmi_conftest.DEFAULT_SUITE_TIMEOUT_SEC))
    assert float(request.config.getoption("--test-timeout")) == expected_test
    assert float(request.config.getoption("--suite-timeout")) == expected_suite


def test_build_and_release_scripts_have_timeout_guards() -> None:
    """Verify build_exe.ps1 and package_release.ps1 declare timeout parameters and WaitForExit."""
    build_ps1 = (ROOT_DIR / "scripts" / "build_exe.ps1").read_text(encoding="utf-8")
    pkg_ps1 = (ROOT_DIR / "scripts" / "package_release.ps1").read_text(encoding="utf-8")

    assert "BuildTimeoutSec" in build_ps1
    assert "SmokeTimeoutSec" in build_ps1
    assert "WaitForExit" in build_ps1
    assert "FileShare]::None" in build_ps1

    assert "TestTimeoutSec" in pkg_ps1
    assert "SmokeTimeoutSec" in pkg_ps1
    assert "WaitForExit" in pkg_ps1
