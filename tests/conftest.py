"""Pytest session and per-test watchdog timers plus clean Qt teardown."""

from __future__ import annotations

import faulthandler
import gc
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_ROOT_DIR = Path(__file__).resolve().parent.parent
for _p in (_ROOT_DIR / "src_usb", _ROOT_DIR / "src", _ROOT_DIR):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

DEFAULT_TEST_TIMEOUT_SEC = 30.0
DEFAULT_SUITE_TIMEOUT_SEC = 180.0

_SUITE_TIMER: threading.Timer | None = None
_TEST_TIMER: threading.Timer | None = None
_SUITE_START: float = 0.0


def _env_timeout(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def pytest_addoption(parser: Any) -> None:
    """Register ``--test-timeout`` and ``--suite-timeout`` CLI options."""
    group = parser.getgroup("softhmi-timeouts", "SoftHMI watchdog timers")
    group.addoption(
        "--test-timeout",
        action="store",
        type=float,
        default=_env_timeout("SOFTHMI_TEST_TIMEOUT", DEFAULT_TEST_TIMEOUT_SEC),
        help="Per-test timeout in seconds (0 disables; default 30.0).",
    )
    group.addoption(
        "--suite-timeout",
        action="store",
        type=float,
        default=_env_timeout("SOFTHMI_SUITE_TIMEOUT", DEFAULT_SUITE_TIMEOUT_SEC),
        help="Full test-suite timeout in seconds (0 disables; default 180.0).",
    )


def _start_watchdog(seconds: float, label: str) -> threading.Timer | None:
    """Start a daemon watchdog timer that dumps tracebacks and aborts on timeout."""
    if seconds <= 0:
        return None

    def _abort() -> None:
        sys.stderr.write(f"\n[SoftHMI watchdog] {label} timed out after {seconds:.1f}s\n")
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        sys.stderr.flush()
        sys.stdout.flush()
        os._exit(2)

    timer = threading.Timer(seconds, _abort)
    timer.daemon = True
    timer.start()
    return timer


def pytest_sessionstart(session: Any) -> None:
    """Start the overall suite watchdog timer."""
    global _SUITE_TIMER, _SUITE_START
    _SUITE_START = time.monotonic()
    suite_sec = float(session.config.getoption("--suite-timeout"))
    _SUITE_TIMER = _start_watchdog(suite_sec, "Full pytest suite")


def pytest_runtest_setup(item: Any) -> None:
    """Start a per-test watchdog timer before each test item."""
    global _TEST_TIMER
    if _TEST_TIMER is not None:
        _TEST_TIMER.cancel()
    test_sec = float(item.config.getoption("--test-timeout"))
    _TEST_TIMER = _start_watchdog(test_sec, f"Test {item.nodeid}")


def pytest_runtest_teardown(item: Any, nextitem: Any) -> None:
    """Cancel the per-test watchdog timer after each test item."""
    global _TEST_TIMER
    if _TEST_TIMER is not None:
        _TEST_TIMER.cancel()
        _TEST_TIMER = None


def _cancel_watchdog_timers() -> None:
    """Cancel any armed suite or per-test watchdog timers."""
    global _SUITE_TIMER, _TEST_TIMER
    if _TEST_TIMER is not None:
        _TEST_TIMER.cancel()
        _TEST_TIMER = None
    if _SUITE_TIMER is not None:
        _SUITE_TIMER.cancel()
        _SUITE_TIMER = None


def pytest_unconfigure(config: Any) -> None:
    """Cancel watchdog timers on abnormal or xdist worker teardown."""
    _cancel_watchdog_timers()


def pytest_sessionfinish(session: Any, exitstatus: int) -> None:
    """Cancel active timers and deterministically stop servers, threads, timers, and Qt widgets before Py_FinalizeEx."""
    _cancel_watchdog_timers()

    for obj in list(gc.get_objects()):
        cls_name = type(obj).__name__
        if cls_name == "LocalTelemetryServer":
            try:
                obj.stop()
            except Exception:
                pass
        elif cls_name == "SoftHMIController":
            try:
                obj.shutdown()
            except Exception:
                pass

    try:
        import shiboken6
        from PySide6.QtCore import QThread, QTimer
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None and shiboken6.isValid(app):
            for widget in list(app.topLevelWidgets()):
                if shiboken6.isValid(widget):
                    try:
                        widget.close()
                    except Exception:
                        pass

            for obj in list(gc.get_objects()):
                if isinstance(obj, QTimer) and shiboken6.isValid(obj):
                    try:
                        if obj.isActive():
                            obj.stop()
                    except Exception:
                        pass
                elif isinstance(obj, QThread) and shiboken6.isValid(obj):
                    try:
                        if obj.isRunning():
                            if hasattr(obj, "stop_worker"):
                                obj.stop_worker()
                            elif hasattr(obj, "request_cancel"):
                                obj.request_cancel()
                            obj.quit()
                            obj.wait(2500)
                    except Exception:
                        pass

            app.processEvents()
            gc.collect()
            app.processEvents()
    except Exception:
        pass


@pytest.fixture(scope="session")
def qapp() -> Any:
    """Provide a shared offscreen QApplication instance for Qt tests."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication(sys.argv)


@pytest.fixture()
def wait_until(qapp: Any) -> Callable[..., bool]:
    """Return a helper ``wait_until(predicate, timeout_s=3.0, step_s=0.02)`` that pumps Qt events."""

    def _wait(predicate: Callable[[], Any], timeout_s: float = 3.0, step_s: float = 0.02) -> bool:
        deadline = time.monotonic() + float(timeout_s)
        while time.monotonic() < deadline:
            qapp.processEvents()
            if predicate():
                return True
            time.sleep(float(step_s))
        qapp.processEvents()
        return bool(predicate())

    return _wait
