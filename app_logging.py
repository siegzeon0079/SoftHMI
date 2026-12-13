"""Rotating file logging for SoftHMI (``logs/softhmi.log``)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app_paths import writable_app_dir

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def setup_logging(log_dir: Path | None = None, level: int = logging.INFO) -> Path | None:
    """Attach a rotating file handler to the ``softhmi`` logger. Returns the log path.

    Safe to call more than once; a second call does not add duplicate handlers.
    Returns ``None`` if the log directory is not writable.
    """
    logger = logging.getLogger("softhmi")
    logger.setLevel(level)
    target_dir = log_dir or (writable_app_dir() / "logs")
    log_path = target_dir / "softhmi.log"
    for handler in logger.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == log_path.resolve():
            return log_path
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    except OSError:
        return None
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.addHandler(handler)
    return log_path
