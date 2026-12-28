"""In-app read-only EtherNet/IP CIP tag pre-flight audit dialog for SoftHMI."""

from __future__ import annotations

from typing import Any

import shiboken6
from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtGui import QCloseEvent, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from axis_manager import resolve_axis_tags
from i18n import t
from plc_transport import DEFAULT_BACKEND, create_transport
from plc_worker import DEFAULT_TAG_PROFILE, TAG_PROFILES, MotionSimulator


def run_tag_audit(
    ip: str,
    profile: str = DEFAULT_TAG_PROFILE,
    *,
    sim_mode: bool = False,
    sim_tags: dict[str, Any] | None = None,
    tag_prefix: str = "",
    connection_backend: str = DEFAULT_BACKEND,
) -> dict[str, Any]:
    """Audit published PLC variables against SoftHMI's expected tag profile.

    In ``sim_mode``, audits against ``sim_tags`` (or a fresh ``MotionSimulator``)
    so the pre-flight workflow can be verified offline without an NJ301.
    """
    if profile not in TAG_PROFILES:
        return {
            "ok": False,
            "error": f"Unknown tag profile '{profile}'.",
            "mode": "ERROR",
            "published_count": 0,
            "present": [],
            "missing": [],
        }

    expected = resolve_axis_tags(TAG_PROFILES[profile], tag_prefix)
    if sim_mode:
        source_tags = dict(sim_tags) if sim_tags is not None else MotionSimulator(expected).read_all()
        present: list[tuple[str, str, Any]] = []
        missing: list[tuple[str, str]] = []
        for key, tag in expected.items():
            if tag in source_tags:
                present.append((key, tag, source_tags[tag]))
            else:
                missing.append((key, tag))
        return {
            "ok": len(missing) == 0,
            "error": "",
            "mode": "SIMULATION",
            "published_count": len(source_tags),
            "present": present,
            "missing": missing,
        }

    try:
        transport = create_transport(connection_backend)
    except Exception as exc:
        return {
            "ok": False,
            "error": f"PLC transport '{connection_backend}' unavailable: {exc}",
            "mode": "LIVE",
            "backend": connection_backend,
            "published_count": 0,
            "present": [],
            "missing": list(expected.items()),
        }

    try:
        transport.connect(ip, connect_timeout=3.0, reply_timeout=5.0)
        published = set(transport.list_user_variables())

        lower_map = {v.lower(): v for v in published}
        present_pairs: list[tuple[str, str]] = []
        missing = []
        for key, tag in expected.items():
            canonical = lower_map.get(tag.lower())
            if canonical is not None:
                present_pairs.append((key, canonical))
            else:
                missing.append((key, tag))

        batch_vals: dict[str, Any] = {}
        if present_pairs and getattr(transport, "supports_batch_read", False):
            try:
                batch_vals = transport.read_tags([canon for _, canon in present_pairs])
            except Exception:
                batch_vals = {}

        present = []
        for key, canonical in present_pairs:
            if canonical in batch_vals:
                val = batch_vals[canonical]
            else:
                try:
                    val = transport.read_tag(canonical)
                except Exception as exc:
                    val = f"<read error: {exc}>"
            present.append((key, canonical, val))

        return {
            "ok": len(missing) == 0,
            "error": "",
            "mode": "LIVE",
            "backend": transport.backend_name,
            "published_count": len(published),
            "present": present,
            "missing": missing,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "mode": "LIVE",
            "backend": transport.backend_name,
            "published_count": 0,
            "present": [],
            "missing": list(expected.items()),
        }
    finally:
        transport.close()


class _TagAuditThread(QThread):
    """Background thread running live CIP tag audit without blocking the GUI."""

    audit_finished = Signal(dict)

    def __init__(
        self,
        ip: str,
        profile: str,
        tag_prefix: str,
        connection_backend: str = DEFAULT_BACKEND,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ip = ip
        self._profile = profile
        self._tag_prefix = tag_prefix
        self._connection_backend = connection_backend

    def run(self) -> None:
        res = run_tag_audit(
            self._ip,
            self._profile,
            sim_mode=False,
            tag_prefix=self._tag_prefix,
            connection_backend=self._connection_backend,
        )
        self.audit_finished.emit(res)


class TagAuditDialog(QDialog):
    """Modal dialog displaying read-only CIP tag pre-flight results."""

    def __init__(
        self,
        ip_address: str,
        profile: str,
        *,
        sim_mode: bool = False,
        sim_tags: dict[str, Any] | None = None,
        tag_prefix: str = "",
        axis_label: str = "",
        connection_backend: str = DEFAULT_BACKEND,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        title_suffix = f" ({axis_label})" if axis_label else ""
        self.setWindowTitle(f"{t('dlg.tag_audit.title')}{title_suffix}")
        self.setMinimumSize(760, 520)
        self._ip = ip_address.strip()
        self._profile = profile
        self._sim_mode = sim_mode
        self._sim_tags = sim_tags
        self._tag_prefix = tag_prefix
        self._axis_label = axis_label
        self._connection_backend = connection_backend
        self._last_result: dict[str, Any] = {}
        self._audit_thread: _TagAuditThread | None = None
        self._finishing_threads: list[_TagAuditThread] = []
        self._detached_threads: list[_TagAuditThread] = []
        self._closing: bool = False

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.lbl_summary = QLabel("Running CIP tag audit...")
        self.lbl_summary.setWordWrap(True)
        root.addWidget(self.lbl_summary)

        self.tbl_tags = QTableWidget(0, 4)
        self.tbl_tags.setHorizontalHeaderLabels(["Status", "Logical Key", "PLC Global Tag", "Live Value / Note"])
        self.tbl_tags.setAlternatingRowColors(True)
        self.tbl_tags.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_tags.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.tbl_tags.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tbl_tags, 1)

        footer = QHBoxLayout()
        self.btn_rerun = QPushButton(t("dlg.audit.rerun"))
        self.btn_copy_missing = QPushButton("Copy Missing Tags")
        self.btn_close = QPushButton(t("dlg.common.close"))
        footer.addWidget(self.btn_rerun)
        footer.addWidget(self.btn_copy_missing)
        footer.addStretch(1)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.btn_rerun.clicked.connect(self.run_audit)
        self.btn_copy_missing.clicked.connect(self._on_copy_missing)
        self.btn_close.clicked.connect(self.accept)

        self.run_audit()

    @Slot()
    def run_audit(self) -> None:
        """Execute tag audit (synchronously in sim mode, asynchronously in live mode)."""
        if self._sim_mode:
            res = run_tag_audit(
                self._ip,
                self._profile,
                sim_mode=True,
                sim_tags=self._sim_tags,
                tag_prefix=self._tag_prefix,
            )
            self._apply_audit_result(res)
            return

        if self._audit_thread is not None and self._audit_thread.isRunning():
            return
        self.btn_rerun.setEnabled(False)
        self.btn_copy_missing.setEnabled(False)
        self.lbl_summary.setText(f"Running live CIP tag audit against {self._ip}...")
        self.lbl_summary.setStyleSheet("color: #93c5fd; font-weight: 700;")
        thread = _TagAuditThread(
            self._ip,
            self._profile,
            self._tag_prefix,
            connection_backend=self._connection_backend,
            parent=self,
        )
        thread.audit_finished.connect(self._on_async_audit_finished)
        thread.finished.connect(lambda t=thread: self._on_qthread_finished(t))
        self._audit_thread = thread
        thread.start()

    def _on_qthread_finished(self, th: _TagAuditThread) -> None:
        if th in self._finishing_threads:
            self._finishing_threads.remove(th)
        if th in self._detached_threads:
            self._detached_threads.remove(th)
        if self._audit_thread is th:
            self._audit_thread = None
        if shiboken6.isValid(th):
            th.deleteLater()

    @Slot(dict)
    def _on_async_audit_finished(self, res: dict[str, Any]) -> None:
        th = self._audit_thread
        self._audit_thread = None
        if th is not None and shiboken6.isValid(th) and th.isRunning() and th not in self._finishing_threads:
            self._finishing_threads.append(th)
        if self._closing or not shiboken6.isValid(self):
            return
        self.btn_rerun.setEnabled(True)
        self._apply_audit_result(res)

    def _apply_audit_result(self, res: dict[str, Any]) -> None:
        self._last_result = res
        present = res.get("present", [])
        missing = res.get("missing", [])
        total = len(present) + len(missing)

        if res.get("error"):
            self.lbl_summary.setText(
                f"[{res.get('mode', 'LIVE')}] Connection/Audit failed for {self._ip} "
                f"({self._profile}): {res['error']}"
            )
            self.lbl_summary.setStyleSheet("color: #fca5a5; font-weight: 700;")
        elif not missing:
            self.lbl_summary.setText(
                f"[{res.get('mode')}] Verified {len(present)}/{total} tags for '{self._profile}' "
                f"(Published variables on target: {res.get('published_count', total)})."
            )
            self.lbl_summary.setStyleSheet("color: #6ee7b7; font-weight: 700;")
        else:
            self.lbl_summary.setText(
                f"[{res.get('mode')}] Matched {len(present)}/{total} tags — "
                f"{len(missing)} missing! Check Global Variables -> Publish Only in Sysmac Studio."
            )
            self.lbl_summary.setStyleSheet("color: #fde68a; font-weight: 700;")

        self.btn_copy_missing.setEnabled(bool(missing))
        rows: list[tuple[str, str, str, str, QColor]] = []
        for key, tag in missing:
            rows.append(("MISSING", key, tag, "Check Global Variables -> Publish Only", QColor("#fca5a5")))
        for key, tag, val in present:
            rows.append(("OK", key, tag, repr(val), QColor("#6ee7b7")))

        self.tbl_tags.setRowCount(len(rows))
        for r_idx, (status, key, tag, val_str, color) in enumerate(rows):
            for c_idx, text in enumerate((status, key, tag, val_str)):
                item = QTableWidgetItem(text)
                if c_idx == 0:
                    item.setForeground(color)
                self.tbl_tags.setItem(r_idx, c_idx, item)

    def _shutdown_thread(self) -> None:
        self._closing = True
        candidates: list[_TagAuditThread] = []
        if self._audit_thread is not None:
            candidates.append(self._audit_thread)
        for t_fin in self._finishing_threads:
            if t_fin not in candidates:
                candidates.append(t_fin)
        self._audit_thread = None
        self._finishing_threads.clear()

        for th in candidates:
            if not shiboken6.isValid(th):
                continue
            try:
                th.audit_finished.disconnect(self._on_async_audit_finished)
            except Exception:
                pass
            if th.isRunning():
                if not th.wait(3500):
                    th.setParent(None)
                    if th not in self._detached_threads:
                        self._detached_threads.append(th)
                elif shiboken6.isValid(th):
                    th.deleteLater()
            else:
                th.deleteLater()

    def done(self, result: int) -> None:
        self._shutdown_thread()
        super().done(result)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._shutdown_thread()
        super().closeEvent(event)

    @Slot()
    def _on_copy_missing(self) -> None:
        missing = self._last_result.get("missing", [])
        if not missing:
            return
        lines = [f"{tag}\t({key})" for key, tag in missing]
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText("\n".join(lines))
        self.lbl_summary.setText(f"Copied {len(missing)} missing tag names to clipboard.")
