"""Custom industrial HMI visual widgets for SoftHMI."""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from i18n import t
from tag_profiles import STO_FRESHNESS_THRESHOLD_S


class ServoMotorGaugeWidget(QWidget):
    """Animated Accurax G5 servo rotor, speed arc, and torque load bar."""

    UNITS_PER_REV = 10_000.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pos = 0.0
        self._vel = 0.0
        self._target_vel = 1_000_000.0
        self._torque = 0.0
        self._servo_on = False
        self._busy = False
        self._fault = False
        self._homed = False
        self._units_per_rev = self.UNITS_PER_REV
        self.setMinimumSize(220, 220)

    def update_state(
        self,
        *,
        pos: float,
        vel: float,
        target_vel: float,
        torque: float,
        servo_on: bool,
        busy: bool,
        fault: bool,
        homed: bool,
        units_per_rev: float | None = None,
    ) -> None:
        """Update motor telemetry and schedule a repaint."""
        self._pos = pos
        self._vel = vel
        self._target_vel = max(1.0, abs(target_vel))
        self._torque = torque
        self._servo_on = servo_on
        self._busy = busy
        self._fault = fault
        self._homed = homed
        self._units_per_rev = max(1e-6, float(units_per_rev)) if units_per_rev else self.UNITS_PER_REV
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        gauge_h = h - 42.0
        diameter = max(90.0, min(w - 28.0, gauge_h - 14.0))
        cx = w / 2.0
        cy = 10.0 + diameter / 2.0
        radius = diameter / 2.0

        # Status color
        if self._fault:
            ring_color = QColor("#ef4444")
            state_text = t("widget.fault")
        elif self._busy and self._servo_on:
            ring_color = QColor("#38bdf8")
            state_text = t("widget.moving")
        elif self._servo_on:
            ring_color = QColor("#10b981")
            state_text = t("widget.servo_on")
        else:
            ring_color = QColor("#475569")
            state_text = t("widget.idle_off")

        # Outer housing circle
        housing_rect = QRectF(cx - radius, cy - radius, diameter, diameter)
        painter.setPen(QPen(QColor("#2a3548"), 2.0))
        painter.setBrush(QColor("#0b0f17"))
        painter.drawEllipse(housing_rect)

        # Speed arc (270 deg sweep, starting at 225 deg)
        arc_margin = 9.0
        arc_rect = QRectF(
            cx - radius + arc_margin,
            cy - radius + arc_margin,
            diameter - 2 * arc_margin,
            diameter - 2 * arc_margin,
        )
        painter.setPen(QPen(QColor("#1e293b"), 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(arc_rect, 225 * 16, -270 * 16)

        speed_ratio = min(1.0, abs(self._vel) / self._target_vel)
        if speed_ratio > 0.005:
            painter.setPen(QPen(ring_color, 7.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(arc_rect, 225 * 16, int(-270.0 * speed_ratio * 16))

        # Status ring
        inner_r = radius - 22.0
        painter.setPen(QPen(ring_color, 3.0))
        painter.setBrush(QColor("#131a26"))
        painter.drawEllipse(QPointF(cx, cy), inner_r, inner_r)

        # Rotor shaft + rotating keyway marker
        angle_rad = math.radians((self._pos / self._units_per_rev) * 360.0 - 90.0)
        rotor_r = max(18.0, inner_r * 0.58)
        painter.setPen(QPen(QColor("#334155"), 2.0))
        painter.setBrush(QColor("#1e293b"))
        painter.drawEllipse(QPointF(cx, cy), rotor_r, rotor_r)

        # 4 rotor tick marks for clear rotation visibility
        for idx in range(4):
            a = angle_rad + idx * (math.pi / 2.0)
            p1 = QPointF(cx + math.cos(a) * (rotor_r * 0.35), cy + math.sin(a) * (rotor_r * 0.35))
            p2 = QPointF(cx + math.cos(a) * (rotor_r - 3.0), cy + math.sin(a) * (rotor_r - 3.0))
            pen_color = ring_color if idx == 0 else QColor("#475569")
            pen_w = 3.5 if idx == 0 else 1.5
            painter.setPen(QPen(pen_color, pen_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(p1, p2)

        # Center hub
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ring_color)
        painter.drawEllipse(QPointF(cx, cy), 5.0, 5.0)

        # State badge inside bottom of gauge
        font_state = QFont("Segoe UI", 9, QFont.Weight.Bold)
        painter.setFont(font_state)
        painter.setPen(ring_color)
        painter.drawText(
            QRectF(cx - radius, cy + rotor_r + 4.0, diameter, 18.0),
            Qt.AlignmentFlag.AlignCenter,
            state_text,
        )

        # Torque load bar at bottom
        bar_x = 16.0
        bar_w = max(80.0, w - 32.0)
        bar_y = h - 24.0
        bar_h = 10.0

        font_meta = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        painter.setFont(font_meta)
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(
            QRectF(bar_x, bar_y - 16.0, bar_w, 14.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f"{t('widget.torque')}: {self._torque:+.1f}%",
        )
        painter.drawText(
            QRectF(bar_x, bar_y - 16.0, bar_w, 14.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            f"{t('widget.spd')}: {speed_ratio * 100.0:.0f}%",
        )

        painter.setPen(QPen(QColor("#2a3548"), 1.0))
        painter.setBrush(QColor("#0b0f17"))
        painter.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 4.0, 4.0)

        torque_ratio = min(1.0, abs(self._torque) / 150.0)
        if torque_ratio > 0.01:
            if abs(self._torque) > 100.0:
                bar_color = QColor("#ef4444")
            elif abs(self._torque) > 65.0:
                bar_color = QColor("#f59e0b")
            else:
                bar_color = QColor("#10b981")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bar_color)
            painter.drawRoundedRect(
                QRectF(bar_x + 1.0, bar_y + 1.0, max(4.0, (bar_w - 2.0) * torque_ratio), bar_h - 2.0),
                3.0,
                3.0,
            )


class HardwareTopologyWidget(QWidget):
    """Live hardware mimic diagram: NJ301-1100 PLC -> EtherCAT -> G5 Drive -> Motor."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._conn_state = "disconnected"
        self._ip_address = "192.168.250.1"
        self._poll_ms = 0.0
        self._plc_run = False
        self._ecat_ok = False
        self._drv_main_pwr = False
        self._drv_ready = False
        self._servo_on = False
        self._drive_fault = False
        self._axis_error = False
        self._error_id = 0
        self._drv_pot = False
        self._drv_not = False
        self._busy = False
        self._homed = False
        self._torque = 0.0
        self._estop_active = False
        self._sto_active = False
        self._sto_known = False
        self._sto_age_s: float | None = None
        self._plc_label = "OMRON NJ301-1100 PLC"
        self._drive_label = "ACCURAX G5 (R88D-KN02H)"
        self._motor_label = "SERVO MOTOR (R88M-K20030H)"
        self.setMinimumHeight(112)
        self.setMaximumHeight(128)

    def set_hardware_labels(
        self,
        *,
        plc_label: str | None = None,
        drive_label: str | None = None,
        motor_label: str | None = None,
    ) -> None:
        """Update the PLC, drive, and motor card titles (e.g. from ``.smc2``)."""
        if plc_label:
            self._plc_label = plc_label
        if drive_label:
            self._drive_label = drive_label
        if motor_label:
            self._motor_label = motor_label
        self.update()

    def update_state(
        self,
        *,
        conn_state: str,
        ip_address: str,
        poll_ms: float,
        plc_run: bool,
        ecat_ok: bool,
        drv_main_pwr: bool,
        drv_ready: bool,
        servo_on: bool,
        drive_fault: bool,
        axis_error: bool,
        error_id: int,
        drv_pot: bool,
        drv_not: bool,
        busy: bool,
        homed: bool,
        torque: float,
        estop_active: bool = False,
        sto_active: bool = False,
        sto_known: bool = False,
        sto_age_s: float | None = None,
    ) -> None:
        """Update PLC, EtherCAT, and Accurax G5 drive mimic state."""
        self._conn_state = conn_state
        self._ip_address = ip_address
        self._poll_ms = poll_ms
        self._plc_run = plc_run
        self._ecat_ok = ecat_ok
        self._drv_main_pwr = drv_main_pwr
        self._drv_ready = drv_ready
        self._servo_on = servo_on
        self._drive_fault = drive_fault
        self._axis_error = axis_error
        self._error_id = error_id
        self._drv_pot = drv_pot
        self._drv_not = drv_not
        self._busy = busy
        self._homed = homed
        self._torque = torque
        self._estop_active = bool(estop_active)
        self._sto_active = bool(sto_active)
        self._sto_known = bool(sto_known)
        self._sto_age_s = None if sto_age_s is None else float(sto_age_s)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        online = self._conn_state in ("connected", "sim")
        has_fault = online and (self._drive_fault or self._axis_error or self._error_id != 0 or self._estop_active)

        pad_x = 10.0
        pad_y = 8.0
        card_h = max(84.0, h - 2 * pad_y)
        gap = max(54.0, min(80.0, w * 0.068))
        avail = max(540.0, w - 2 * pad_x - 2 * gap)
        plc_w = avail * 0.31
        drv_w = avail * 0.38
        mtr_w = avail - plc_w - drv_w

        plc_rect = QRectF(pad_x, pad_y, plc_w, card_h)
        drv_rect = QRectF(pad_x + plc_w + gap, pad_y, drv_w, card_h)
        mtr_rect = QRectF(pad_x + plc_w + drv_w + 2 * gap, pad_y, mtr_w, card_h)

        # Bus connectors
        bus_y = pad_y + card_h * 0.5
        if not online:
            ecat_color = QColor("#475569")
            ecat_label = "ECAT OFF"
        elif self._ecat_ok:
            ecat_color = QColor("#10b981")
            ecat_label = "ECAT OP"
        else:
            ecat_color = QColor("#ef4444")
            ecat_label = "ECAT ERR"

        p.setPen(QPen(ecat_color, 3.0))
        p.drawLine(QPointF(plc_rect.right(), bus_y), QPointF(drv_rect.left(), bus_y))
        self._draw_bus_label(p, (plc_rect.right() + drv_rect.left()) / 2.0, bus_y - 16.0, ecat_label, ecat_color)

        mtr_bus_color = (
            QColor("#ef4444")
            if has_fault
            else (QColor("#38bdf8") if (online and self._busy) else (QColor("#10b981") if (online and self._servo_on) else QColor("#475569")))
        )
        p.setPen(QPen(mtr_bus_color, 3.0))
        p.drawLine(QPointF(drv_rect.right(), bus_y), QPointF(mtr_rect.left(), bus_y))
        self._draw_bus_label(p, (drv_rect.right() + mtr_rect.left()) / 2.0, bus_y - 16.0, "U/V/W+Enc", mtr_bus_color)

        # 1. NJ301-1100 PLC Card
        plc_border = QColor("#ef4444") if (online and not self._plc_run) else (QColor("#38bdf8") if self._conn_state == "sim" else (QColor("#10b981") if online else QColor("#334155")))
        self._draw_card(p, plc_rect, self._plc_label, plc_border)

        plc_mode = t("widget.offline") if not online else (t("widget.sim_run") if self._conn_state == "sim" else ("RUN" if self._plc_run else "PROGRAM"))
        plc_sub = f"IP: {self._ip_address}" if self._conn_state != "sim" else "Simulator (100 ms)"
        if online:
            plc_sub += f"  |  {self._poll_ms:.1f} ms"
        self._draw_subtext(p, plc_rect, plc_mode, plc_sub, plc_border)
        self._draw_led_row(
            p,
            plc_rect,
            [
                ("PWR", QColor("#10b981") if online else QColor("#334155")),
                ("RUN", QColor("#10b981") if (online and self._plc_run) else QColor("#334155")),
                ("ERR", QColor("#ef4444") if has_fault else QColor("#334155")),
                ("EIP", QColor("#38bdf8") if online else QColor("#334155")),
            ],
        )

        # 2. Accurax G5 Servo Drive Card
        drv_border = QColor("#ef4444") if (online and (self._drive_fault or not self._ecat_ok or self._estop_active)) else (QColor("#10b981") if (online and self._servo_on) else (QColor("#f59e0b") if (online and not self._drv_ready) else QColor("#334155")))
        self._draw_card(p, drv_rect, self._drive_label, drv_border)

        if not online:
            seg_text = "--"
            seg_color = QColor("#64748b")
        elif self._estop_active:
            seg_text = "ES"
            seg_color = QColor("#ef4444")
        elif self._error_id:
            seg_text = f"E.{self._error_id >> 8:02X}"
            seg_color = QColor("#ef4444")
        elif self._drive_fault or not self._ecat_ok:
            seg_text = "Err"
            seg_color = QColor("#ef4444")
        elif self._servo_on:
            seg_text = "run"
            seg_color = QColor("#10b981")
        elif self._drv_ready:
            seg_text = "bb"
            seg_color = QColor("#38bdf8")
        else:
            seg_text = "nrd"
            seg_color = QColor("#f59e0b")

        seg_rect = QRectF(drv_rect.left() + 10.0, drv_rect.top() + 26.0, 50.0, 28.0)
        p.setPen(QPen(QColor("#2a3548"), 1.0))
        p.setBrush(QColor("#070a10"))
        p.drawRoundedRect(seg_rect, 4.0, 4.0)
        p.setFont(QFont("Consolas", 12, QFont.Weight.Bold))
        p.setPen(seg_color)
        p.drawText(seg_rect, Qt.AlignmentFlag.AlignCenter, seg_text)

        drv_status_txt = t("widget.offline") if not online else ("E-STOP" if self._estop_active else (t("widget.alarm") if (self._drive_fault or self._error_id) else (t("widget.servo_on") if self._servo_on else (t("widget.ready_bb") if self._drv_ready else t("widget.not_ready")))))
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        p.setPen(seg_color)
        p.drawText(
            QRectF(seg_rect.right() + 8.0, drv_rect.top() + 27.0, drv_rect.width() - 74.0, 26.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            drv_status_txt,
        )

        if not online:
            sto_color = QColor("#334155")
        elif self._sto_active or self._estop_active:
            sto_color = QColor("#ef4444")
        elif not self._sto_known:
            sto_color = QColor("#64748b")
        elif self._sto_age_s is not None and self._sto_age_s > STO_FRESHNESS_THRESHOLD_S:
            sto_color = QColor("#f59e0b")
        else:
            sto_color = QColor("#10b981")
        self._draw_led_row(
            p,
            drv_rect,
            [
                ("MAIN", QColor("#10b981") if (online and self._drv_main_pwr) else QColor("#334155")),
                ("RDY", QColor("#10b981") if (online and self._drv_ready) else QColor("#334155")),
                ("SVON", QColor("#10b981") if (online and self._servo_on) else QColor("#334155")),
                ("ALM", QColor("#ef4444") if (online and (self._drive_fault or self._error_id)) else QColor("#334155")),
                ("POT", QColor("#f59e0b") if (online and self._drv_pot) else QColor("#334155")),
                ("NOT", QColor("#f59e0b") if (online and self._drv_not) else QColor("#334155")),
                ("STO", sto_color),
            ],
        )

        # 3. Servo Motor Card
        self._draw_card(p, mtr_rect, self._motor_label, mtr_bus_color)
        if not online:
            mtr_state = t("widget.offline")
        elif has_fault:
            mtr_state = t("widget.fault_stop")
        elif self._busy:
            mtr_state = t("widget.moving")
        elif self._servo_on:
            mtr_state = t("widget.holding")
        else:
            mtr_state = t("widget.freewheel")

        mtr_sub = f"Torque: {self._torque:+.1f}%  |  {t('widget.homed') if self._homed else t('widget.unhomed')}" if online else t("widget.awaiting_conn")
        self._draw_subtext(p, mtr_rect, mtr_state, mtr_sub, mtr_bus_color)
        self._draw_led_row(
            p,
            mtr_rect,
            [
                ("PWR", QColor("#10b981") if (online and self._servo_on) else QColor("#334155")),
                ("MOV", QColor("#38bdf8") if (online and self._busy) else QColor("#334155")),
                ("HOM", QColor("#10b981") if (online and self._homed) else QColor("#334155")),
                ("FLT", QColor("#ef4444") if has_fault else QColor("#334155")),
            ],
        )

    @staticmethod
    def _draw_card(p: QPainter, rect: QRectF, title: str, border: QColor) -> None:
        p.setPen(QPen(border, 1.5))
        p.setBrush(QColor("#111722"))
        p.drawRoundedRect(rect, 7.0, 7.0)
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.setPen(QColor("#93c5fd"))
        p.drawText(
            QRectF(rect.left() + 10.0, rect.top() + 5.0, rect.width() - 20.0, 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

    @staticmethod
    def _draw_subtext(p: QPainter, rect: QRectF, main_txt: str, sub_txt: str, main_color: QColor) -> None:
        p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        p.setPen(main_color)
        p.drawText(
            QRectF(rect.left() + 10.0, rect.top() + 24.0, rect.width() - 20.0, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            main_txt,
        )
        p.setFont(QFont("Segoe UI", 8))
        p.setPen(QColor("#94a3b8"))
        p.drawText(
            QRectF(rect.left() + 10.0, rect.top() + 42.0, rect.width() - 20.0, 16.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            sub_txt,
        )

    @staticmethod
    def _draw_led_row(p: QPainter, rect: QRectF, leds: list[tuple[str, QColor]]) -> None:
        y = rect.bottom() - 22.0
        x = rect.left() + 8.0
        step = max(26.0, (rect.width() - 16.0) / max(1, len(leds)))
        p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        for label, color in leds:
            p.setPen(QPen(color.lighter(120), 1.0))
            p.setBrush(color)
            p.drawEllipse(QPointF(x + 5.0, y + 6.0), 4.5, 4.5)
            p.setPen(QColor("#cbd5e1"))
            p.drawText(
                QRectF(x + 12.0, y, step - 12.0, 13.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                label,
            )
            x += step

    @staticmethod
    def _draw_bus_label(p: QPainter, cx: float, y: float, text: str, color: QColor) -> None:
        p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        p.setPen(color)
        p.drawText(QRectF(cx - 34.0, y, 68.0, 14.0), Qt.AlignmentFlag.AlignCenter, text)


class AxisTravelBarWidget(QWidget):
    """Linear axis travel bar showing live position relative to ±software limits."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pos_pls = 0.0
        self._limit_pls = 5_000_000.0
        self._display_scale = 1.0
        self._unit = "pls"
        self._drv_pot = False
        self._drv_not = False
        self._homed = False
        self._fault = False
        self._target_pls: float | None = None
        self.setMinimumHeight(38)
        self.setMaximumHeight(44)

    def update_state(
        self,
        *,
        pos_pls: float,
        limit_pls: float = 5_000_000.0,
        display_scale: float = 1.0,
        unit: str = "pls",
        drv_pot: bool = False,
        drv_not: bool = False,
        homed: bool = False,
        fault: bool = False,
        target_pls: float | None = None,
    ) -> None:
        """Update travel bar position, engineering unit scale, and limit flags."""
        self._pos_pls = float(pos_pls)
        self._limit_pls = max(1.0, float(limit_pls))
        self._display_scale = max(1e-6, float(display_scale))
        self._unit = str(unit or "pls")
        self._drv_pot = bool(drv_pot)
        self._drv_not = bool(drv_not)
        self._homed = bool(homed)
        self._fault = bool(fault)
        self._target_pls = target_pls
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        left = 44.0
        right = max(left + 40.0, w - 44.0)
        bar_w = right - left
        cy = 14.0

        # End-stop badges (N_OT / P_OT)
        p.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        p.setPen(QColor("#ef4444") if self._drv_not else QColor("#64748b"))
        p.drawText(QRectF(4.0, 5.0, 36.0, 18.0), Qt.AlignmentFlag.AlignCenter, "N_OT")
        p.setPen(QColor("#ef4444") if self._drv_pot else QColor("#64748b"))
        p.drawText(QRectF(right + 4.0, 5.0, 36.0, 18.0), Qt.AlignmentFlag.AlignCenter, "P_OT")

        # Track
        track_rect = QRectF(left, cy - 4.0, bar_w, 8.0)
        p.setPen(QPen(QColor("#334155"), 1.0))
        p.setBrush(QColor("#0f172a"))
        p.drawRoundedRect(track_rect, 4.0, 4.0)

        # Center 0 tick
        cx = left + bar_w * 0.5
        p.setPen(QPen(QColor("#64748b"), 1.5))
        p.drawLine(QPointF(cx, cy - 8.0), QPointF(cx, cy + 8.0))

        # Optional target marker
        if self._target_pls is not None:
            t_ratio = max(-1.0, min(1.0, self._target_pls / self._limit_pls))
            tx = cx + t_ratio * (bar_w * 0.5)
            p.setPen(QPen(QColor("#fbbf24"), 1.5))
            p.drawLine(QPointF(tx, cy - 7.0), QPointF(tx, cy + 7.0))

        # Live position marker
        ratio = max(-1.0, min(1.0, self._pos_pls / self._limit_pls))
        px = cx + ratio * (bar_w * 0.5)
        marker_color = (
            QColor("#ef4444")
            if (self._fault or self._drv_pot or self._drv_not)
            else (QColor("#10b981") if self._homed else QColor("#38bdf8"))
        )
        p.setPen(QPen(QColor("#f8fafc"), 1.5))
        p.setBrush(marker_color)
        p.drawEllipse(QPointF(px, cy), 6.0, 6.0)

        # Bottom scale labels
        lim_disp = self._limit_pls / self._display_scale
        pos_disp = self._pos_pls / self._display_scale
        p.setFont(QFont("Segoe UI", 7))
        p.setPen(QColor("#94a3b8"))
        p.drawText(QRectF(left, h - 15.0, 90.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"-{lim_disp:,.0f}")
        p.setPen(QColor("#cbd5e1"))
        p.drawText(QRectF(cx - 80.0, h - 15.0, 160.0, 14.0), Qt.AlignmentFlag.AlignCenter, f"0  |  Pos: {pos_disp:,.1f} {self._unit}")
        p.setPen(QColor("#94a3b8"))
        p.drawText(QRectF(right - 90.0, h - 15.0, 90.0, 14.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"+{lim_disp:,.0f}")
