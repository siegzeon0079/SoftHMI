"""Dynamic N-axis live overview and coordinated control dialog for SoftHMI."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from i18n import t
from tag_profiles import TelemetrySnapshot
from unit_scaler import DEFAULT_PULSES_PER_REV, DEFAULT_SCALES_BY_UNIT, UnitScaler


class MultiAxisOverviewDialog(QDialog):
    """Non-modal live overview and quick control for 1..N configured servo axes."""

    stop_all_requested = Signal()
    servo_off_all_requested = Signal()
    axis_servo_toggled = Signal(str, bool)
    axis_home_requested = Signal(str)
    axis_stop_requested = Signal(str)
    axis_select_requested = Signal(str)
    stage_view_requested = Signal()

    def __init__(
        self,
        axes: list[dict[str, Any]],
        active_axis_id: str,
        *,
        connected: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.multi_axis.title"))
        self.setMinimumSize(780, 420)
        self._axes: list[dict[str, Any]] = []
        self._active_axis_id: str = active_axis_id
        self._connected: bool = bool(connected)
        self._cards: dict[str, dict[str, Any]] = {}

        root = QVBoxLayout(self)
        root.setSpacing(10)

        top_bar = QHBoxLayout()
        self.lbl_count = QLabel("")
        self.lbl_count.setStyleSheet("font-weight: 700; color: #93c5fd;")
        self.btn_stop_all = QPushButton(t("btn.stop_all_axes"))
        self.btn_stop_all.setStyleSheet(
            "background-color: #b91c1c; color: #ffffff; font-weight: 700; padding: 6px 14px;"
        )
        self.btn_servo_off_all = QPushButton(t("dlg.multi_axis.servo_off_all"))
        self.btn_servo_off_all.setStyleSheet(
            "background-color: #92400e; color: #fef3c7; font-weight: 700; padding: 6px 12px;"
        )
        self.btn_stage_view = QPushButton(t("btn.stage_view"))
        self.btn_stage_view.setVisible(len(axes) >= 2)
        top_bar.addWidget(self.lbl_count)
        top_bar.addStretch(1)
        top_bar.addWidget(self.btn_stage_view)
        top_bar.addWidget(self.btn_servo_off_all)
        top_bar.addWidget(self.btn_stop_all)
        root.addLayout(top_bar)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._container = QWidget()
        self._grid = QGridLayout(self._container)
        self._grid.setSpacing(10)
        self._scroll.setWidget(self._container)
        root.addWidget(self._scroll, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.btn_stop_all.clicked.connect(self.stop_all_requested.emit)
        self.btn_servo_off_all.clicked.connect(self.servo_off_all_requested.emit)
        self.btn_stage_view.clicked.connect(self.stage_view_requested.emit)

        self.set_axes(axes, active_axis_id)
        self.set_controls_enabled(connected)

    def set_axes(self, axes: list[dict[str, Any]], active_axis_id: str) -> None:
        """Rebuild axis cards dynamically for the configured axes list."""
        self._axes = [dict(ax) for ax in axes]
        self._active_axis_id = active_axis_id
        self._cards.clear()

        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        cols = 3 if len(self._axes) >= 3 else max(1, len(self._axes))
        self.lbl_count.setText(f"Configured Servo Axes: {len(self._axes)}")
        if hasattr(self, "btn_stage_view"):
            self.btn_stage_view.setVisible(len(self._axes) >= 2)

        for idx, ax in enumerate(self._axes):
            aid = str(ax.get("axis_id", f"MC_Axis{idx:03d}"))
            label = str(ax.get("label", aid))
            node = int(ax.get("ecat_node", idx + 1) or (idx + 1))
            drive = str(ax.get("drive_model", "R88D-KN02H-ECT"))
            unit = str(ax.get("display_unit", "pls"))
            scales = dict(ax.get("scales_by_unit", DEFAULT_SCALES_BY_UNIT))
            ppr = float(ax.get("pulses_per_rev", DEFAULT_PULSES_PER_REV) or DEFAULT_PULSES_PER_REV)
            scaler = UnitScaler(unit, float(scales.get(unit, 1.0)), ppr)

            is_active = aid == self._active_axis_id
            grp = QGroupBox(f"{label} [Node {node}]")
            if is_active:
                grp.setStyleSheet("QGroupBox { border: 1px solid #38bdf8; }")
            lay = QVBoxLayout(grp)
            lay.setSpacing(6)

            lbl_meta = QLabel(f"{drive} | Prefix: {ax.get('tag_prefix') or '(none)'}")
            lbl_meta.setStyleSheet("color: #94a3b8; font-size: 11px;")
            lbl_state = QLabel("OFFLINE")
            lbl_state.setStyleSheet("font-weight: 700; color: #94a3b8;")
            lbl_pos = QLabel(f"Pos: 0.00 {scaler.unit}")
            lbl_vel = QLabel("Vel: 0 RPM | Trq: 0.0 %")

            btn_row = QHBoxLayout()
            btn_servo = QPushButton("Servo ON")
            btn_servo.setCheckable(True)
            btn_home = QPushButton("Home")
            btn_stop = QPushButton("Stop")
            btn_select = QPushButton("Active" if is_active else "Select")
            btn_select.setEnabled(not is_active)

            btn_servo.clicked.connect(lambda checked, a=aid: self.axis_servo_toggled.emit(a, bool(checked)))
            btn_home.clicked.connect(lambda _c=False, a=aid: self.axis_home_requested.emit(a))
            btn_stop.clicked.connect(lambda _c=False, a=aid: self.axis_stop_requested.emit(a))
            btn_select.clicked.connect(lambda _c=False, a=aid: self.axis_select_requested.emit(a))

            for b in (btn_servo, btn_home, btn_stop, btn_select):
                btn_row.addWidget(b)

            lay.addWidget(lbl_meta)
            lay.addWidget(lbl_state)
            lay.addWidget(lbl_pos)
            lay.addWidget(lbl_vel)
            lay.addLayout(btn_row)

            self._grid.addWidget(grp, idx // cols, idx % cols)
            self._cards[aid] = {
                "scaler": scaler,
                "lbl_state": lbl_state,
                "lbl_pos": lbl_pos,
                "lbl_vel": lbl_vel,
                "btn_servo": btn_servo,
                "btn_home": btn_home,
                "btn_stop": btn_stop,
                "btn_select": btn_select,
            }

        self.set_controls_enabled(self._connected)

    def set_controls_enabled(self, connected: bool) -> None:
        """Enable or disable motion controls based on PLC/sim connection state."""
        self._connected = bool(connected)
        self.btn_stop_all.setEnabled(self._connected)
        self.btn_servo_off_all.setEnabled(self._connected)
        for card in self._cards.values():
            card["btn_servo"].setEnabled(self._connected)
            card["btn_home"].setEnabled(self._connected)
            card["btn_stop"].setEnabled(self._connected)

    def update_snapshot(self, snap: TelemetrySnapshot) -> None:
        """Refresh every axis card from ``snap.all_axes_status``."""
        for aid, card in self._cards.items():
            st = snap.all_axes_status.get(aid)
            scaler: UnitScaler = card["scaler"]
            lbl_state: QLabel = card["lbl_state"]
            lbl_pos: QLabel = card["lbl_pos"]
            lbl_vel: QLabel = card["lbl_vel"]
            btn_servo: QPushButton = card["btn_servo"]

            if st is None:
                lbl_state.setText("NO DATA")
                lbl_state.setStyleSheet("font-weight: 700; color: #94a3b8;")
                continue

            fault = bool(st.get("fault", False))
            err_id = int(st.get("error_id", 0) or 0)
            busy = bool(st.get("busy", False))
            servo_on = bool(st.get("servo_on", False))
            homed = bool(st.get("homed", False))
            pos_pls = float(st.get("pos", 0.0) or 0.0)
            vel_pls = float(st.get("vel", 0.0) or 0.0)
            torque = float(st.get("torque", 0.0) or 0.0)

            if fault:
                lbl_state.setText(f"FAULT (0x{err_id:04X})")
                lbl_state.setStyleSheet("font-weight: 700; color: #fca5a5;")
            elif busy:
                lbl_state.setText("MOVING" + (" [HOMED]" if homed else ""))
                lbl_state.setStyleSheet("font-weight: 700; color: #38bdf8;")
            elif servo_on:
                lbl_state.setText("SERVO ON" + (" [HOMED]" if homed else ""))
                lbl_state.setStyleSheet("font-weight: 700; color: #6ee7b7;")
            else:
                lbl_state.setText("SERVO OFF" + (" [HOMED]" if homed else ""))
                lbl_state.setStyleSheet("font-weight: 700; color: #cbd5e1;")

            pos_dec = scaler.pos_decimals()
            lbl_pos.setText(f"Pos: {scaler.to_display(pos_pls):,.{pos_dec}f} {scaler.unit}")
            lbl_vel.setText(f"Vel: {scaler.to_rpm(vel_pls):,.0f} RPM | Trq: {torque:.1f} %")

            btn_servo.blockSignals(True)
            btn_servo.setChecked(servo_on)
            btn_servo.setText("Servo OFF" if servo_on else "Servo ON")
            btn_servo.blockSignals(False)
