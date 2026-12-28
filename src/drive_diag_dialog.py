"""Accurax G5 Drive Statusword, CN1/CN8 Digital I/O & 10F3 Diagnosis History dialog."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from error_codes import decode_g5_sub_error, decode_g5_warning, decode_sysmac_error_status
from g5_decoders import (
    DiagHistoryEntry,
    decode_cia402_statusword,
    decode_g5_digital_inputs,
    decode_g5_statusword1,
)
from i18n import t


class DriveDiagDialog(QDialog):
    """Non-modal G5 CiA 402 Statusword, Digital I/O (60FD/STO), and 10F3 History viewer."""

    _HIST_COLS = ("Slot", "Code", "Severity", "Description", "Recommended Action")

    def __init__(
        self,
        node_adr: int = 1,
        on_refresh: Callable[[int], None] | None = None,
        on_error_reset: Callable[[int], None] | None = None,
        on_clear_history: Callable[[int], None] | None = None,
        on_merge_alarms: Callable[[list[DiagHistoryEntry]], None] | None = None,
        on_arm_tp: Callable[[int], None] | None = None,
        on_sim_latch: Callable[[], None] | None = None,
        on_read_tp: Callable[[int], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.drive_diag.title"))
        self.resize(900, 620)
        self._node_adr = int(node_adr)
        self._last_sto_active = False
        self._on_refresh = on_refresh
        self._on_error_reset = on_error_reset
        self._on_clear_history = on_clear_history
        self._on_merge_alarms = on_merge_alarms
        self._on_arm_tp = on_arm_tp
        self._on_sim_latch = on_sim_latch
        self._on_read_tp = on_read_tp
        self._can_write = False
        self._is_online = False
        self._entries: list[DiagHistoryEntry] = []

        root = QVBoxLayout(self)
        root.setSpacing(8)

        # Top bar
        top = QHBoxLayout()
        self.lbl_node = QLabel(f"EtherCAT Node {self._node_adr}")
        self.lbl_node.setStyleSheet("font-weight: 700;")
        top.addWidget(self.lbl_node)
        top.addStretch(1)

        self.btn_refresh = QPushButton(t("dlg.diag.refresh"))
        self.btn_refresh.setObjectName("btn_diag_refresh")
        self.btn_refresh.clicked.connect(self._on_refresh_clicked)
        top.addWidget(self.btn_refresh)

        self.btn_error_reset = QPushButton(t("dlg.diag.error_reset"))
        self.btn_error_reset.setObjectName("btn_diag_error_reset")
        self.btn_error_reset.clicked.connect(self._on_error_reset_clicked)
        top.addWidget(self.btn_error_reset)

        self.btn_clear_history = QPushButton(t("dlg.diag.clear_history"))
        self.btn_clear_history.setObjectName("btn_diag_clear_history")
        self.btn_clear_history.clicked.connect(self._on_clear_history_clicked)
        top.addWidget(self.btn_clear_history)

        self.btn_merge_alarms = QPushButton(t("dlg.diag.merge_alarms"))
        self.btn_merge_alarms.setObjectName("btn_diag_merge_alarms")
        self.btn_merge_alarms.clicked.connect(self._on_merge_clicked)
        top.addWidget(self.btn_merge_alarms)
        root.addLayout(top)

        # Live CiA 402 + Statusword 1 + CN1/CN8 I/O summary
        grp_io = QGroupBox(t("dlg.diag.grp_io"))
        io_layout = QVBoxLayout(grp_io)

        summary_row = QHBoxLayout()
        self.lbl_state_machine = QLabel("6041h State: --")
        self.lbl_state_machine.setStyleSheet("font-weight: 600;")
        self.lbl_sw1_flags = QLabel("4000h Flags: --")
        self.lbl_sysmac_status = QLabel("2002:01h Sysmac: --")
        self.lbl_active_err = QLabel(t("dlg.diag.active_none"))
        summary_row.addWidget(self.lbl_state_machine, 1)
        summary_row.addWidget(self.lbl_sw1_flags, 1)
        summary_row.addWidget(self.lbl_sysmac_status, 1)
        io_layout.addLayout(summary_row)
        io_layout.addWidget(self.lbl_active_err)

        grid = QGridLayout()
        self._io_labels: dict[str, QLabel] = {}
        sig_names = (
            "POT", "NOT", "DEC", "STOP", "BKIR", "SF1", "SF2",
            "EDM", "PCL", "NCL", "EXT1", "EXT2", "EXT3", "STO",
        )
        for idx, name in enumerate(sig_names):
            lbl = QLabel(f"{name}: --")
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet("padding: 3px 6px; border: 1px solid #334155; border-radius: 4px;")
            self._io_labels[name] = lbl
            grid.addWidget(lbl, idx // 7, idx % 7)
        io_layout.addLayout(grid)
        root.addWidget(grp_io)

        # Touch Probe / Latch (60B8-60BD)
        grp_tp = QGroupBox(t("dlg.diag.grp_tp"))
        tp_lay = QHBoxLayout(grp_tp)
        self.btn_arm_tp1 = QPushButton(t("dlg.diag.arm_tp1"))
        self.btn_arm_tp1.clicked.connect(lambda: self._on_arm_tp(self._node_adr) if self._on_arm_tp else None)
        self.btn_sim_latch = QPushButton(t("dlg.diag.sim_latch"))
        self.btn_sim_latch.clicked.connect(lambda: self._on_sim_latch() if self._on_sim_latch else None)
        self.btn_read_tp = QPushButton(t("dlg.diag.read_tp"))
        self.btn_read_tp.clicked.connect(lambda: self._on_read_tp(self._node_adr) if self._on_read_tp else None)
        self.lbl_tp_values = QLabel("60B9h: 0x0000 | TP1+: 0 | TP1-: 0 | TP2+: 0 | TP2-: 0")
        tp_lay.addWidget(self.btn_arm_tp1)
        tp_lay.addWidget(self.btn_sim_latch)
        tp_lay.addWidget(self.btn_read_tp)
        tp_lay.addWidget(self.lbl_tp_values, 1)
        root.addWidget(grp_tp)

        # 10F3 Diagnosis History table
        self.tbl_diag_history = QTableWidget(0, len(self._HIST_COLS))
        self.tbl_diag_history.setHorizontalHeaderLabels([
            t("dlg.diag.col_slot"),
            t("dlg.diag.col_code"),
            t("dlg.diag.col_severity"),
            t("dlg.diag.col_desc"),
            t("dlg.diag.col_action"),
        ])
        self.tbl_diag_history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_diag_history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_diag_history.verticalHeader().setVisible(False)
        hdr = self.tbl_diag_history.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.tbl_diag_history, 1)

        bottom = QHBoxLayout()
        self.lbl_diag_status = QLabel(t("dlg.diag.status_hint"))
        bottom.addWidget(self.lbl_diag_status, 1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

        self._sync_buttons()

    def set_node_adr(self, node_adr: int) -> None:
        self._node_adr = int(node_adr)
        self._last_sto_active = False
        self.lbl_node.setText(f"EtherCAT Node {self._node_adr}")

    def set_permissions(self, can_write: bool, is_online: bool) -> None:
        self._can_write = bool(can_write)
        self._is_online = bool(is_online)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.btn_refresh.setEnabled(self._is_online)
        self.btn_error_reset.setEnabled(self._can_write and self._is_online)
        self.btn_clear_history.setEnabled(self._can_write and self._is_online)
        self.btn_merge_alarms.setEnabled(bool(self._entries))
        self.btn_arm_tp1.setEnabled(self._can_write and self._is_online)
        self.btn_sim_latch.setEnabled(self._is_online and self._on_sim_latch is not None)
        self.btn_read_tp.setEnabled(self._is_online)

    def update_touch_probe(self, payload: dict[str, Any]) -> None:
        sts = int(payload.get("status", 0) or 0)
        tp1_p = int(payload.get("tp1_pos", 0) or 0)
        tp1_n = int(payload.get("tp1_neg", 0) or 0)
        tp2_p = int(payload.get("tp2_pos", 0) or 0)
        tp2_n = int(payload.get("tp2_neg", 0) or 0)
        self.lbl_tp_values.setText(
            f"60B9h: 0x{sts:04X} | TP1+: {tp1_p:,} | TP1-: {tp1_n:,} | TP2+: {tp2_p:,} | TP2-: {tp2_n:,}"
        )

    @Slot()
    def _on_refresh_clicked(self) -> None:
        if self._on_refresh is not None:
            self._on_refresh(self._node_adr)
        self.lbl_diag_status.setText(f"Reading CiA 402 I/O and 10F3 history from Node {self._node_adr}...")

    @Slot()
    def _on_error_reset_clicked(self) -> None:
        if self._on_error_reset is not None:
            self._on_error_reset(self._node_adr)

    @Slot()
    def _on_clear_history_clicked(self) -> None:
        ans = QMessageBox.question(
            self,
            "Clear Drive History (2100 hex)",
            "Clear all 14 stored Diagnosis History entries (10F3 hex) in the Servo Drive?",
        )
        if ans == QMessageBox.StandardButton.Yes and self._on_clear_history is not None:
            self._on_clear_history(self._node_adr)

    @Slot()
    def _on_merge_clicked(self) -> None:
        if self._on_merge_alarms is not None and self._entries:
            self._on_merge_alarms(list(self._entries))
            self.lbl_diag_status.setText(f"Merged {len(self._entries)} drive history entry/entries into Alarm Log.")

    def _set_sig_badge(self, name: str, text: str, color: str) -> None:
        lbl = self._io_labels.get(name)
        if lbl is None:
            return
        lbl.setText(text)
        lbl.setStyleSheet(
            f"padding: 3px 6px; border: 1px solid {color}; color: {color}; "
            "border-radius: 4px; font-weight: 600;"
        )

    def reset_indicators(self) -> None:
        """Reset drive diagnostics labels and I/O badges to neutral unknown state."""
        self._last_sto_active = False
        self.lbl_state_machine.setText("6041h: --")
        self.lbl_sw1_flags.setText("4000h: --")
        self.lbl_sysmac_status.setText("2002:01h: --")
        off_gray = "#64748b"
        for name in ("POT", "NOT", "DEC", "STOP", "BKIR", "SF1", "SF2", "EDM", "PCL", "NCL", "EXT1", "EXT2", "EXT3"):
            self._set_sig_badge(name, f"{name}: --", off_gray)
        self._set_sig_badge("STO", t("g5.sto_unknown"), off_gray)

    def update_drive_io(self, payload: dict[str, Any]) -> None:
        sw_raw = payload.get("statusword")
        sw1_raw = payload.get("statusword1")
        din_raw = payload.get("digital_inputs")
        sysmac_raw = payload.get("sysmac_error")

        if sw_raw is None:
            self.lbl_state_machine.setText("6041h: --")
        else:
            sw = decode_cia402_statusword(int(sw_raw))
            self.lbl_state_machine.setText(f"6041h: {sw.state_name} (0x{sw.raw:04X})")

        if sw1_raw is None:
            self.lbl_sw1_flags.setText("4000h: --")
        else:
            sw1 = decode_g5_statusword1(int(sw1_raw))
            flags = ", ".join(sw1.active_flags()) or "None"
            self.lbl_sw1_flags.setText(f"4000h: {flags}")

        if sysmac_raw is None:
            self.lbl_sysmac_status.setText("2002:01h: --")
        else:
            sysmac = decode_sysmac_error_status(int(sysmac_raw))
            self.lbl_sysmac_status.setText(f"2002:01h: {sysmac['summary']}")

        on_amber = "#f59e0b"
        on_green = "#10b981"
        off_gray = "#64748b"
        red = "#ef4444"

        if din_raw is None:
            for name in ("POT", "NOT", "DEC", "STOP", "BKIR", "SF1", "SF2", "EDM", "PCL", "NCL", "EXT1", "EXT2", "EXT3"):
                self._set_sig_badge(name, f"{name}: --", off_gray)
            if self._last_sto_active:
                self._set_sig_badge("STO", t("g5.sto_active"), red)
            else:
                self._set_sig_badge("STO", t("g5.sto_unknown"), off_gray)
            return

        din = decode_g5_digital_inputs(int(din_raw))
        self._last_sto_active = din.sto_active
        self._set_sig_badge("POT", f"POT: {'ON' if din.pot_in else 'OFF'}", on_amber if din.pot_in else off_gray)
        self._set_sig_badge("NOT", f"NOT: {'ON' if din.not_in else 'OFF'}", on_amber if din.not_in else off_gray)
        self._set_sig_badge("DEC", f"DEC: {'ON' if din.home_dec else 'OFF'}", on_green if din.home_dec else off_gray)
        self._set_sig_badge("STOP", f"STOP: {'ON' if din.stop_in else 'OFF'}", red if din.stop_in else off_gray)
        self._set_sig_badge("BKIR", f"BKIR: {'LOCK' if din.bkir else 'REL'}", on_amber if din.bkir else on_green)
        self._set_sig_badge("SF1", f"SF1: {'ON' if din.sf1 else 'OFF'}", on_green if din.sf1 else red)
        self._set_sig_badge("SF2", f"SF2: {'ON' if din.sf2 else 'OFF'}", on_green if din.sf2 else red)
        self._set_sig_badge("EDM", f"EDM: {'ON' if din.edm else 'OFF'}", on_amber if din.edm else off_gray)
        self._set_sig_badge("PCL", f"PCL: {'ON' if din.pcl else 'OFF'}", on_amber if din.pcl else off_gray)
        self._set_sig_badge("NCL", f"NCL: {'ON' if din.ncl else 'OFF'}", on_amber if din.ncl else off_gray)
        self._set_sig_badge("EXT1", f"EXT1: {'ON' if din.ext1 else 'OFF'}", on_green if din.ext1 else off_gray)
        self._set_sig_badge("EXT2", f"EXT2: {'ON' if din.ext2 else 'OFF'}", on_green if din.ext2 else off_gray)
        self._set_sig_badge("EXT3", f"EXT3: {'ON' if din.ext3 else 'OFF'}", on_green if din.ext3 else off_gray)
        self._set_sig_badge("STO", t("g5.sto_active") if din.sto_active else t("g5.sto_safe"), red if din.sto_active else on_green)

    def update_diag_history(self, payload: dict[str, Any]) -> None:
        err_603f = int(payload.get("error_603f", 0) or 0)
        sub_4001 = int(payload.get("sub_error_4001", 0) or 0)
        warn = decode_g5_warning(err_603f)
        sub_err = decode_g5_sub_error(sub_4001)
        if sub_err is not None:
            self.lbl_active_err.setText(f"Active Fault: {sub_err.name} — {sub_err.action}")
            self.lbl_active_err.setStyleSheet("color: #f87171; font-weight: 600;")
        elif warn is not None:
            self.lbl_active_err.setText(f"Active Warning: {warn.name} — {warn.action}")
            self.lbl_active_err.setStyleSheet("color: #fbbf24; font-weight: 600;")
        else:
            self.lbl_active_err.setText(t("dlg.diag.active_none"))
            self.lbl_active_err.setStyleSheet("color: #34d399; font-weight: 600;")

        entries: list[DiagHistoryEntry] = list(payload.get("entries", []))
        self._entries = entries
        self.tbl_diag_history.setRowCount(len(entries))
        for r, entry in enumerate(entries):
            vals = (str(entry.slot), entry.code_hex, entry.severity, entry.title, entry.action)
            fg = QColor("#fbbf24") if entry.severity == "WARN" else QColor("#fca5a5")
            for c, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setForeground(fg)
                if c in (0, 1, 2):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.tbl_diag_history.setItem(r, c, item)
        self.lbl_diag_status.setText(f"Loaded {len(entries)} 10F3 history entry/entries from Node {self._node_adr}.")
        self._sync_buttons()
