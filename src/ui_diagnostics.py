"""Tab 3 diagnostics, alarm history, and simulation fault injection handlers."""

from __future__ import annotations

import ipaddress
import logging
from pathlib import Path

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QFileDialog, QTableWidgetItem

from alarm_manager import AlarmRecord
from app_paths import writable_app_dir
from fins_diag_dialog import FinsDiagDialog
from i18n import t
from ui_constants import MAX_ALARM_ROWS
from usb_direct_dialog import UsbDirectDialog
from user_roles import get_permissions

_ui_log = logging.getLogger("softhmi.ui")


class DiagnosticsMixin:
    """Mixin providing alarm log, acknowledge/export, and simulation fault handlers."""

    @Slot()
    def _on_clear_log_clicked(self) -> None:
        keep_unacked = self.chk_require_ack.isChecked()
        self._alarm_mgr.clear(keep_unacked=keep_unacked)
        self._rebuild_alarm_table()
        if keep_unacked and self._alarm_mgr.unacked_count() > 0:
            self.statusbar.showMessage(
                t("diag.alarms_retained", count=self._alarm_mgr.unacked_count())
            )

    @Slot(bool)
    def _on_require_ack_toggled(self, checked: bool) -> None:
        self._config["require_alarm_ack"] = bool(checked)
        self._update_unacked_badge()

    @Slot()
    def _on_ack_selected_clicked(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_alarm_log.selectedIndexes()})
        changed = False
        for row in rows:
            item0 = self.tbl_alarm_log.item(row, 0)
            if item0 is None:
                continue
            rec_id = item0.data(Qt.ItemDataRole.UserRole)
            if rec_id is not None and self._alarm_mgr.acknowledge(int(rec_id)):
                changed = True
        if changed:
            self._rebuild_alarm_table()

    @Slot()
    def _on_ack_all_clicked(self) -> None:
        self.acknowledge_all_alarms()

    def acknowledge_all_alarms(self) -> int:
        """Acknowledge all unacknowledged FAULT/ALARM entries and refresh the table."""
        count = self._alarm_mgr.acknowledge_all()
        if count > 0:
            self._rebuild_alarm_table()
        return count

    @Slot()
    def _on_export_alarms_clicked(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        path_str, selected_filter = QFileDialog.getSaveFileName(
            self.window,
            t("diag.export_alarms_title"),
            str(logs_dir / "alarm_history.csv"),
            "CSV Files (*.csv);;JSON Files (*.json)",
        )
        if not path_str:
            return
        target = Path(path_str)
        if "JSON" in selected_filter and target.suffix.lower() != ".json":
            target = target.with_suffix(".json")
        self.export_alarm_history(target)
        self.statusbar.showMessage(t("diag.alarms_exported", filename=target.name))

    def export_alarm_history(self, target_path: Path) -> Path:
        """Export persisted alarm history to CSV or JSON based on file extension."""
        target_path = Path(target_path)
        if target_path.suffix.lower() == ".json":
            return self._alarm_mgr.export_json(target_path)
        return self._alarm_mgr.export_csv(target_path)

    @Slot()
    def _on_usb_direct_clicked(self) -> None:
        if not get_permissions(self._active_role).can_use_designer:
            return
        import shiboken6

        if self._usb_direct_dialog is not None and shiboken6.isValid(self._usb_direct_dialog):
            self._usb_direct_dialog.refresh_devices()
            self._usb_direct_dialog.show()
            self._usb_direct_dialog.raise_()
            self._usb_direct_dialog.activateWindow()
            return
        dlg = UsbDirectDialog(parent=self.window)
        dlg.plc_ip_recovered.connect(self._on_usb_plc_ip_recovered)
        self._usb_direct_dialog = dlg
        dlg.show()

    @Slot(str)
    def _on_usb_plc_ip_recovered(self, ip_address: str) -> bool:
        import shiboken6

        from i18n import t

        usb_dlg = getattr(self, "_usb_direct_dialog", None)
        has_usb_dlg = usb_dlg is not None and shiboken6.isValid(usb_dlg)

        if not get_permissions(self._active_role).can_edit_connection:
            msg = t("dlg.usb_direct.ip_copy_blocked_role")
            self.statusbar.showMessage(msg)
            if has_usb_dlg:
                usb_dlg.set_ip_copy_result(False, msg)
            return False
        if self.worker is not None:
            msg = t("dlg.usb_direct.ip_copy_blocked_connected")
            self.statusbar.showMessage(msg)
            if has_usb_dlg:
                usb_dlg.set_ip_copy_result(False, msg)
            return False
        try:
            clean_ip = str(ipaddress.IPv4Address(str(ip_address or "").strip()))
        except ValueError:
            if has_usb_dlg:
                usb_dlg.set_ip_copy_result(False, "Invalid IPv4 address.")
            return False
        self.line_plc_ip.setText(clean_ip)
        self._config["plc_ip"] = clean_ip
        msg = t("dlg.usb_direct.ip_copied", ip=clean_ip)
        self.statusbar.showMessage(msg)
        if has_usb_dlg:
            usb_dlg.set_ip_copy_result(True, msg)
        _ui_log.info(msg)
        return True

    @Slot()
    def _on_fins_diag_clicked(self) -> None:
        import shiboken6

        ip_addr = self.line_plc_ip.text().strip() or "192.168.250.1"
        sim = self.chk_sim_mode.isChecked()
        if self._fins_diag_dialog is not None and shiboken6.isValid(self._fins_diag_dialog):
            self._fins_diag_dialog.set_connection_context(ip_addr, sim)
            self._fins_diag_dialog.run_query(read_memory=False)
            self._fins_diag_dialog.show()
            self._fins_diag_dialog.raise_()
            self._fins_diag_dialog.activateWindow()
            return
        dlg = FinsDiagDialog(ip_address=ip_addr, sim_mode=sim, parent=self.window)
        self._fins_diag_dialog = dlg
        dlg.show()

    def _populate_alarm_row(self, row: int, rec: AlarmRecord) -> None:
        color_map = {
            "FAULT": QColor("#fca5a5"),
            "ALARM": QColor("#fca5a5"),
            "WARN": QColor("#fde68a"),
            "INFO": QColor("#cbd5e1"),
        }
        fg = color_map.get(rec.level, QColor("#cbd5e1"))
        if not rec.requires_ack:
            ack_txt = "—"
            ack_fg = QColor("#64748b")
        elif rec.acknowledged:
            ack_txt = f"ACK {rec.acked_at}" if rec.acked_at else "ACK"
            ack_fg = QColor("#34d399")
        else:
            ack_txt = "UNACKED"
            ack_fg = QColor("#fbbf24")

        values = (rec.timestamp, rec.level, rec.source, rec.message, ack_txt)
        for col, text in enumerate(values):
            item = QTableWidgetItem(text)
            item.setForeground(ack_fg if col == 4 else fg)
            if col == 0:
                item.setData(Qt.ItemDataRole.UserRole, rec.id)
            if col == 4:
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.tbl_alarm_log.setItem(row, col, item)

    def _rebuild_alarm_table(self) -> None:
        self.tbl_alarm_log.setRowCount(0)
        for idx, rec in enumerate(self._alarm_mgr.records):
            self.tbl_alarm_log.insertRow(idx)
            self._populate_alarm_row(idx, rec)
        self._update_unacked_badge()

    def _update_unacked_badge(self) -> None:
        unacked = self._alarm_mgr.unacked_count()
        if unacked > 0:
            self.lbl_unacked_count.setText(f"Unacked: {unacked}")
            self.lbl_unacked_count.setStyleSheet("color: #f87171; font-weight: 700;")
        else:
            self.lbl_unacked_count.setText("All Acked")
            self.lbl_unacked_count.setStyleSheet("color: #34d399; font-weight: 600;")
        self.btn_ack_all.setEnabled(unacked > 0)
        self.btn_ack_selected.setEnabled(unacked > 0)

    def _append_alarm(self, level: str, source: str, message: str) -> None:
        rec = self._alarm_mgr.add(level, source, message)
        lvl = str(level).upper()
        if lvl in ("FAULT", "ALARM"):
            _ui_log.error("[%s] %s", source, message)
        elif lvl == "WARN":
            _ui_log.warning("[%s] %s", source, message)
        else:
            _ui_log.info("[%s] %s", source, message)
        if self.tbl_alarm_log.rowCount() >= MAX_ALARM_ROWS:
            self.tbl_alarm_log.removeRow(self.tbl_alarm_log.rowCount() - 1)
        self.tbl_alarm_log.insertRow(0)
        self._populate_alarm_row(0, rec)
        self._update_unacked_badge()

    @Slot()
    def _on_sim_fault_limit_clicked(self) -> None:
        if self.worker is not None:
            self.worker.inject_sim_fault(0x5430, drive_fault=False)

    @Slot()
    def _on_sim_fault_drive_clicked(self) -> None:
        if self.worker is not None:
            self.worker.inject_sim_fault(0x1600, drive_fault=True)

    @Slot()
    def _on_sim_toggle_ready_clicked(self) -> None:
        if self.worker is not None:
            self.worker.toggle_sim_drv_ready()
            self._append_alarm("WARN", "SIM", "Toggled simulated G5 DrvStatus.Ready.")

    @Slot()
    def _on_sim_toggle_ecat_clicked(self) -> None:
        if self.worker is not None:
            self.worker.toggle_sim_ecat()
            self._append_alarm("WARN", "SIM", "Toggled simulated EtherCAT link.")

    @Slot()
    def _on_sim_toggle_estop_clicked(self) -> None:
        if self.worker is not None:
            self.worker.toggle_sim_estop()
            self._append_alarm("WARN", "SIM", "Toggled simulated hardwired E-Stop.")
