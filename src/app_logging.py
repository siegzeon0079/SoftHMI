"""Rotating file logging, startup diagnostics, and crash hooks for SoftHMI (``logs/softhmi.log``)."""

from __future__ import annotations

import logging
import os
import platform
import sys
import threading
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from app_paths import writable_app_dir

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

_ACTIVE_LOG_PATH: Path | None = None
_HOOKS_INSTALLED = False
_PREV_SYS_HOOK: Any = None
_PREV_THREAD_HOOK: Any = None
_VALID_LOG_LEVELS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


def _resolve_log_level(level: int | None) -> int:
    if level is not None:
        return int(level)
    raw = os.environ.get("SOFTHMI_LOG_LEVEL", "INFO").strip().upper()
    return _VALID_LOG_LEVELS.get(raw, logging.INFO)


def get_log_file_path() -> Path | None:
    """Return the active rotating log file path, if configured."""
    return _ACTIVE_LOG_PATH


def setup_logging(log_dir: Path | None = None, level: int | None = None) -> Path | None:
    """Attach a rotating file handler to the ``softhmi`` logger. Returns the log path.

    Honors ``SOFTHMI_LOG_LEVEL`` (``DEBUG``/``INFO``/``WARNING``/``ERROR``) when
    ``level`` is ``None`` and ``SOFTHMI_LOG_CONSOLE=1`` for optional stderr mirroring.
    Safe to call more than once; a second call does not add duplicate handlers.
    Returns ``None`` if the log directory is not writable.
    """
    global _ACTIVE_LOG_PATH
    eff_level = _resolve_log_level(level)
    logger = logging.getLogger("softhmi")
    logger.setLevel(eff_level)
    logger.propagate = False

    target_dir = log_dir or (writable_app_dir() / "logs")
    log_path = target_dir / "softhmi.log"

    has_console = any(type(h) is logging.StreamHandler for h in logger.handlers)
    if os.environ.get("SOFTHMI_LOG_CONSOLE", "").strip().lower() in ("1", "true", "yes") and not has_console:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(logging.Formatter(LOG_FORMAT))
        logger.addHandler(console)

    resolved_target = log_path.resolve()
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == resolved_target:
            _ACTIVE_LOG_PATH = log_path
            return log_path

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    except OSError:
        return None
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    for existing in list(logger.handlers):
        if isinstance(existing, RotatingFileHandler):
            logger.removeHandler(existing)
            try:
                existing.close()
            except Exception:
                pass
    logger.addHandler(handler)
    _ACTIVE_LOG_PATH = log_path
    return log_path


def read_recent_log_lines(max_lines: int = 200, log_path: Path | None = None) -> list[str]:
    """Return up to the last ``max_lines`` lines from the SoftHMI log file."""
    target = log_path or _ACTIVE_LOG_PATH or (writable_app_dir() / "logs" / "softhmi.log")
    if not target.exists():
        return []
    try:
        with target.open("r", encoding="utf-8", errors="replace") as fh:
            return list(deque((line.rstrip("\r\n") for line in fh), maxlen=max(1, int(max_lines))))
    except OSError:
        return []


def log_session_banner(log_path: Path | None, frozen: bool = False) -> None:
    """Write an informative startup session banner to ``softhmi.app``."""
    try:
        import PySide6

        qt_ver = getattr(PySide6, "__version__", "unknown")
    except Exception:
        qt_ver = "unavailable"
    app_log = logging.getLogger("softhmi.app")
    app_log.info(
        "=== SoftHMI session start | mode=%s | pid=%d | Python=%s | PySide6=%s | OS=%s | log=%s ===",
        "frozen-exe" if frozen else "source",
        os.getpid(),
        platform.python_version(),
        qt_ver,
        platform.platform(),
        str(log_path) if log_path is not None else "<disabled>",
    )


def install_exception_hooks() -> None:
    """Install idempotent ``sys.excepthook`` and ``threading.excepthook`` logging handlers."""
    global _HOOKS_INSTALLED, _PREV_SYS_HOOK, _PREV_THREAD_HOOK
    if _HOOKS_INSTALLED:
        return
    crash_log = logging.getLogger("softhmi.crash")
    _PREV_SYS_HOOK = sys.excepthook
    _PREV_THREAD_HOOK = getattr(threading, "excepthook", None)

    def _sys_hook(exc_type: Any, exc_value: Any, exc_tb: Any) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            if _PREV_SYS_HOOK is not None:
                _PREV_SYS_HOOK(exc_type, exc_value, exc_tb)
            return
        crash_log.critical("Uncaught exception in main thread", exc_info=(exc_type, exc_value, exc_tb))
        if _PREV_SYS_HOOK is not None and _PREV_SYS_HOOK is not _sys_hook:
            _PREV_SYS_HOOK(exc_type, exc_value, exc_tb)

    def _thread_hook(args: Any) -> None:
        crash_log.critical(
            "Uncaught exception in thread %s",
            getattr(getattr(args, "thread", None), "name", "<unknown>"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )
        if _PREV_THREAD_HOOK is not None and _PREV_THREAD_HOOK is not _thread_hook:
            _PREV_THREAD_HOOK(args)

    sys.excepthook = _sys_hook
    if hasattr(threading, "excepthook"):
        threading.excepthook = _thread_hook
    _HOOKS_INSTALLED = True
