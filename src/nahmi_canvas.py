"""PySide6 canvas renderer for NA-HMI layouts loaded via :mod:`nahmi_loader`.

Renders :class:`~nahmi_loader.HmiScreen` pages into a :class:`QStackedWidget`
of aspect-preserving scaled native widgets with pluggable ``read_tag`` /
``write_tag`` callbacks. Never executes VB.NET code or evaluates expressions.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor, QFontMetrics, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from nahmi_loader import (
    HmiAction,
    HmiControl,
    HmiScreen,
    NahmiLayout,
    classify_widget_kind,
    control_bounding_box,
    extract_simple_tag_name,
    is_orthogonal_rotation,
    is_uuid,
)

ReadTagFn = Callable[[str], Any]
WriteTagFn = Callable[[str, Any], None]

# ISA-101 inspired dark-neutral fallback tokens
_FALLBACK_BG = "#1E293B"
_FALLBACK_SURFACE = "#334155"
_FALLBACK_BORDER = "#64748B"
_FALLBACK_TEXT = "#E2E8F0"
_FALLBACK_MUTED = "#94A3B8"
_FALLBACK_BTN_BG = "#3B4A5E"
_FALLBACK_LAMP_OFF = "#475569"
_FALLBACK_LAMP_ON = "#B59E6B"
_FALLBACK_DISPLAY_BG = "#0F172A"
_FALLBACK_DISPLAY_FG = "#38BDF8"


def _sanitize_display_text(text: str, fallback: str = "") -> str:
    """Never render unresolved raw UUIDs on widget faces."""
    if not text:
        return fallback
    if is_uuid(text):
        return fallback
    return text


def _contrast_text_color(bg_hex: str) -> str:
    """Choose light or dark foreground text based on background luminance."""
    color = QColor(bg_hex)
    if not color.isValid():
        return _FALLBACK_TEXT
    lum = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return "#0F172A" if lum > 155 else "#F8FAFC"


def _resolve_bound_tag(control: HmiControl) -> str:
    """Return a single PLC/HMI tag name for ``control``, or ``""`` if unbound/complex."""
    if control.variable_name:
        return control.variable_name.strip()
    if control.expression:
        return extract_simple_tag_name(control.expression)
    for anim in control.animations:
        tag = extract_simple_tag_name(anim.expression)
        if tag:
            return tag
    return ""


def _resolve_on_color(control: HmiControl) -> str:
    for anim in control.animations:
        if anim.on_color:
            return anim.on_color
    return _FALLBACK_LAMP_ON


def _action_kind(action: HmiAction) -> str:
    key = (action.resource_key or action.name or "").lower()
    if "showpage" in key:
        return "ShowPage"
    if "closepage" in key:
        return "ClosePage"
    if "resetvariable" in key:
        return "ResetVariable"
    if "callsubroutine" in key:
        return "CallSubroutine"
    if "logout" in key:
        return "Logout"
    if "login" in key:
        return "Login"
    return action.resource_key or action.name or "Unknown"


def _collect_actions(control: HmiControl) -> list[HmiAction]:
    actions: list[HmiAction] = []
    for ev in control.events:
        actions.extend(ev.actions)
    return actions


def _build_control_tooltip(control: HmiControl, bound_tag: str, actions: list[HmiAction]) -> str:
    parts: list[str] = []
    if control.name:
        parts.append(control.name)
    kind = classify_widget_kind(control.resource_key, control.name)
    parts.append(f"Type: {kind}")
    if bound_tag:
        parts.append(f"Tag: {bound_tag}")
    elif control.expression:
        parts.append(f"Expr (read-only): {control.expression}")
    if is_uuid(control.text):
        parts.append(f"Unresolved Text GUID: {control.text}")
    if is_uuid(control.text_on):
        parts.append(f"Unresolved TextOn GUID: {control.text_on}")
    if abs(control.rotation_angle) > 1e-3:
        parts.append(f"RotationAngle: {control.rotation_angle:g}°")

    has_stub = False
    for act in actions:
        ak = _action_kind(act)
        if ak == "ShowPage":
            parts.append(f"Action: ShowPage({act.page_name})")
        elif ak == "ClosePage":
            parts.append("Action: ClosePage")
        elif ak == "ResetVariable":
            parts.append(f"Action: ResetVariable({act.variable_name})")
        elif ak == "CallSubroutine":
            has_stub = True
            parts.append(f"VB Stub (read-only): CallSubroutine({act.subroutine_name})")
        else:
            has_stub = True
            parts.append(f"Action (read-only): {ak}")

    if not bound_tag and not actions and kind == "Button":
        parts.append("Unbound control (no declarative action)")
    if has_stub:
        parts.append("Note: VB.NET scripts are never executed.")
    return "\n".join(parts)


class RotatedLabelWidget(QWidget):
    """Lightweight widget that paints text rotated orthogonally (±90° / 270°)."""

    def __init__(
        self,
        text: str = "",
        *,
        angle: float = -90.0,
        fg_color: str = _FALLBACK_TEXT,
        bg_color: str = "",
        stroke_color: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._angle = angle
        self._fg_color = fg_color
        self._bg_color = bg_color
        self._stroke_color = stroke_color

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802
        if text != self._text:
            self._text = text
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        if w <= 0 or h <= 0:
            return
        if self._bg_color or self._stroke_color:
            pen = QPen(QColor(self._stroke_color), 1.0) if self._stroke_color else Qt.PenStyle.NoPen
            painter.setPen(pen)
            painter.setBrush(QColor(self._bg_color) if self._bg_color else Qt.BrushStyle.NoBrush)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if not self._text:
            return
        painter.translate(w / 2.0, h / 2.0)
        painter.rotate(self._angle)
        painter.setPen(QColor(self._fg_color))
        from PySide6.QtCore import QRectF

        # After ±90° rotation, draw into the swapped (h x w) rectangle centered at origin
        painter.drawText(QRectF(-h / 2.0, -w / 2.0, h, w), Qt.AlignmentFlag.AlignCenter, self._text)


class LampIndicatorWidget(QWidget):
    """ISA-101 lamp / pilot indicator widget with on/off color state."""

    def __init__(
        self,
        text: str = "",
        *,
        off_color: str = _FALLBACK_LAMP_OFF,
        on_color: str = _FALLBACK_LAMP_ON,
        stroke_color: str = _FALLBACK_BORDER,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._text = text
        self._off_color = off_color or _FALLBACK_LAMP_OFF
        self._on_color = on_color or _FALLBACK_LAMP_ON
        self._stroke_color = stroke_color or _FALLBACK_BORDER
        self._is_on = False

    @property
    def is_on(self) -> bool:
        return self._is_on

    def current_color_hex(self) -> str:
        return (self._on_color if self._is_on else self._off_color).upper()

    def set_state(self, active: bool, text: str | None = None) -> None:
        changed = active != self._is_on or (text is not None and text != self._text)
        self._is_on = bool(active)
        if text is not None:
            self._text = text
        if changed:
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(2, 2, -2, -2)
        bg_hex = self._on_color if self._is_on else self._off_color
        painter.setPen(QPen(QColor(self._stroke_color), 1.5))
        painter.setBrush(QColor(bg_hex))
        if rect.width() > 0 and rect.height() > 0:
            radius = min(rect.width(), rect.height()) / 2.0
            painter.drawRoundedRect(rect, radius, radius)
            if self._text:
                painter.setPen(QColor(_contrast_text_color(bg_hex)))
                painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._text)


class NahmiScreenCanvas(QWidget):
    """Aspect-preserving scaled canvas for a single :class:`HmiScreen`."""

    action_triggered = Signal(object, object)  # (HmiControl, HmiAction)
    status_message = Signal(str)

    def __init__(self, screen: HmiScreen, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.screen = screen
        self._items: list[tuple[QWidget, HmiControl, str, str]] = []
        self._scale = 1.0
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._bg_color = screen.background or _FALLBACK_BG
        # Clipped inner page container enforces [0, width] x [0, height] clipping
        self._page_frame = QWidget(self)
        self._page_frame.setObjectName("nahmi_page_frame")
        self._page_frame.setStyleSheet(f"QWidget#nahmi_page_frame {{ background-color: {self._bg_color}; border: 1px solid {_FALLBACK_BORDER}; }}")
        self.setMinimumSize(320, 200)
        self._build_controls()

    def _build_controls(self) -> None:
        for ctrl in self.screen.controls:
            kind = classify_widget_kind(ctrl.resource_key, ctrl.name)
            bound_tag = _resolve_bound_tag(ctrl)
            actions = _collect_actions(ctrl)
            tooltip = _build_control_tooltip(ctrl, bound_tag, actions)
            widget = self._create_widget(ctrl, kind, actions)
            widget.setToolTip(tooltip)
            widget.setObjectName(f"nahmi_{ctrl.name}" if ctrl.name else f"nahmi_{kind.lower()}")
            self._items.append((widget, ctrl, kind, bound_tag))
        self._relayout()

    def _create_widget(self, ctrl: HmiControl, kind: str, actions: list[HmiAction]) -> QWidget:
        stroke = ctrl.stroke or _FALLBACK_BORDER
        parent = self._page_frame

        if kind == "Button":
            clean_text = _sanitize_display_text(ctrl.text, fallback="")
            is_fallback_text = not bool(clean_text)
            display_text = clean_text or ctrl.name or ""
            btn = QPushButton(display_text, parent)
            bg = ctrl.fill or _FALLBACK_BTN_BG
            fg = _contrast_text_color(bg) if not is_fallback_text else _FALLBACK_MUTED
            has_stub = any(_action_kind(a) == "CallSubroutine" for a in actions)
            if has_stub and not any(_action_kind(a) in ("ShowPage", "ClosePage", "ResetVariable") for a in actions):
                btn.setProperty("vbStub", True)
                stroke = "#F59E0B"
            font_px = 11
            if display_text and ctrl.width > 0:
                fm = QFontMetrics(btn.font())
                if ctrl.width < 90 or fm.horizontalAdvance(display_text) > ctrl.width - 8:
                    font_px = 9 if ctrl.width >= 60 else 8
            font_css = f"font-size: {font_px}px; padding: 1px 2px;" if font_px < 11 else "padding: 2px 4px;"
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {bg}; color: {fg}; "
                f"border: 1px solid {stroke}; border-radius: 4px; {font_css} }}"
                f"QPushButton:pressed {{ border-width: 2px; }}"
            )
            btn.clicked.connect(lambda _checked=False, c=ctrl, acts=actions: self._on_button_clicked(c, acts))
            return btn

        if kind == "Indicator":
            lamp = LampIndicatorWidget(
                _sanitize_display_text(ctrl.text, fallback=""),
                off_color=ctrl.fill or _FALLBACK_LAMP_OFF,
                on_color=_resolve_on_color(ctrl),
                stroke_color=stroke,
                parent=parent,
            )
            return lamp

        if kind == "DataDisplay":
            clean_text = _sanitize_display_text(ctrl.text, fallback="")
            bg = ctrl.fill or _FALLBACK_DISPLAY_BG
            fg = _FALLBACK_DISPLAY_FG if not ctrl.fill else _contrast_text_color(bg)
            if is_orthogonal_rotation(ctrl.rotation_angle):
                return RotatedLabelWidget(
                    clean_text,
                    angle=ctrl.rotation_angle,
                    fg_color=fg,
                    bg_color=bg,
                    stroke_color=stroke,
                    parent=parent,
                )
            lbl = QLabel(clean_text, parent)
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lbl.setStyleSheet(
                f"QLabel {{ background-color: {bg}; color: {fg}; "
                f"border: 1px solid {stroke}; border-radius: 3px; padding: 2px 6px; "
                f"font-family: Consolas, monospace; }}"
            )
            return lbl

        if kind == "Label":
            clean_text = _sanitize_display_text(ctrl.text, fallback="")
            is_fallback_text = not bool(clean_text)
            if is_orthogonal_rotation(ctrl.rotation_angle):
                fg = (_contrast_text_color(ctrl.fill) if ctrl.fill else _FALLBACK_TEXT) if not is_fallback_text else _FALLBACK_MUTED
                return RotatedLabelWidget(
                    clean_text,
                    angle=ctrl.rotation_angle,
                    fg_color=fg,
                    bg_color=ctrl.fill,
                    stroke_color=ctrl.stroke,
                    parent=parent,
                )
            lbl = QLabel(clean_text or "", parent)
            lbl.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            lbl.setWordWrap(True)
            if ctrl.fill:
                fg = _contrast_text_color(ctrl.fill) if not is_fallback_text else _FALLBACK_MUTED
                border_css = f"border: 1px solid {ctrl.stroke};" if ctrl.stroke else "border: none;"
                lbl.setStyleSheet(f"QLabel {{ background-color: {ctrl.fill}; color: {fg}; {border_css} padding: 0px 2px; }}")
            elif ctrl.stroke:
                fg = _FALLBACK_TEXT if not is_fallback_text else _FALLBACK_MUTED
                lbl.setStyleSheet(f"QLabel {{ background: transparent; color: {fg}; border: 1px solid {ctrl.stroke}; padding: 0px 2px; }}")
            else:
                fg = _FALLBACK_TEXT if not is_fallback_text else _FALLBACK_MUTED
                lbl.setStyleSheet(f"QLabel {{ color: {fg}; background: transparent; border: none; padding: 0px 2px; }}")
            return lbl

        if kind in ("AlarmViewer", "RecipeViewer", "Trend", "Container", "Rectangle", "Ellipse", "Triangle", "Line"):
            frame = QFrame(parent)
            is_hairline = kind in ("Rectangle", "Line") and (ctrl.width <= 2 or ctrl.height <= 2)
            if is_hairline:
                line_color = ctrl.fill or ctrl.stroke or _FALLBACK_BORDER
                frame.setStyleSheet(f"QFrame {{ background-color: {line_color}; border: none; }}")
            else:
                bg = ctrl.fill or (_FALLBACK_SURFACE if kind in ("AlarmViewer", "RecipeViewer", "Trend") else "transparent")
                radius = "20px" if kind == "Ellipse" else "3px"
                border_css = f"border: 1px solid {ctrl.stroke};" if ctrl.stroke else (
                    f"border: 1px solid {_FALLBACK_BORDER};" if kind in ("AlarmViewer", "RecipeViewer", "Trend") else "border: none;"
                )
                frame.setStyleSheet(
                    f"QFrame {{ background-color: {bg}; {border_css} border-radius: {radius}; }}"
                )
            if kind in ("AlarmViewer", "RecipeViewer", "Trend"):
                inner = QLabel(ctrl.text or f"[{kind}]", frame)
                inner.setAlignment(Qt.AlignmentFlag.AlignCenter)
                inner.setStyleSheet(f"QLabel {{ color: {_FALLBACK_MUTED}; border: none; background: transparent; }}")
                lay = QVBoxLayout(frame)
                lay.setContentsMargins(4, 4, 4, 4)
                lay.addWidget(inner)
            return frame

        # Default fallback control (muted placeholder text, no noisy type badge)
        lbl = QLabel(ctrl.text or "", parent)
        bg = ctrl.fill or _FALLBACK_SURFACE
        fg = _contrast_text_color(bg) if ctrl.text else _FALLBACK_MUTED
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl.setStyleSheet(
            f"QLabel {{ background-color: {bg}; color: {fg}; border: 1px solid {stroke}; border-radius: 3px; }}"
        )
        return lbl

    def _on_button_clicked(self, ctrl: HmiControl, actions: list[HmiAction]) -> None:
        if not actions:
            self.status_message.emit(f"Unbound button '{ctrl.name or ctrl.text}' (no action).")
            return
        for act in actions:
            self.action_triggered.emit(ctrl, act)

    def _relayout(self) -> None:
        sw = max(1.0, float(self.screen.width))
        sh = max(1.0, float(self.screen.height))
        ww = max(1.0, float(self.width()))
        wh = max(1.0, float(self.height()))
        self._scale = min(ww / sw, wh / sh)
        draw_w = max(1, int(round(sw * self._scale)))
        draw_h = max(1, int(round(sh * self._scale)))
        self._offset_x = (ww - draw_w) / 2.0
        self._offset_y = (wh - draw_h) / 2.0
        self._page_frame.setGeometry(int(round(self._offset_x)), int(round(self._offset_y)), draw_w, draw_h)

        for widget, ctrl, kind, _tag in self._items:
            logical_w = ctrl.width
            logical_h = ctrl.height
            if kind == "Label" and (not ctrl.has_explicit_width or not ctrl.has_explicit_height):
                fm = QFontMetrics(widget.font())
                rect = fm.boundingRect(ctrl.text or "")
                if not ctrl.has_explicit_width:
                    logical_w = max(8.0, float(rect.width() + 8))
                if not ctrl.has_explicit_height:
                    logical_h = max(12.0, float(rect.height() + 4))

            bx, by, bw, bh = control_bounding_box(ctrl, width_override=logical_w, height_override=logical_h)
            # Hide controls completely outside [0, sw] x [0, sh]
            if bx + bw <= 0 or by + bh <= 0 or bx >= sw or by >= sh:
                widget.setVisible(False)
                continue
            widget.setVisible(True)

            x = int(round(bx * self._scale))
            y = int(round(by * self._scale))
            min_px = 1 if kind in ("Rectangle", "Line") else 8
            w = max(min_px, int(round(bw * self._scale)))
            h = max(min_px, int(round(bh * self._scale)))
            widget.setGeometry(x, y, w, h)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0F172A"))

    def widgets_for_control(self, name: str) -> list[QWidget]:
        """Return native child widgets matching ``HmiControl.name`` (test/inspection helper)."""
        return [w for w, c, _k, _t in self._items if c.name == name]

    def update_from_tags(self, read_tag: ReadTagFn) -> None:
        """Poll bound tag values and update lamps/indicators and data displays."""
        for widget, ctrl, kind, bound_tag in self._items:
            if not bound_tag:
                continue
            try:
                value = read_tag(bound_tag)
            except Exception:  # noqa: BLE001
                continue
            if value is None:
                continue
            if kind == "Indicator" and isinstance(widget, LampIndicatorWidget):
                active = bool(value)
                raw_text = ctrl.text_on if active and ctrl.text_on else ctrl.text
                widget.set_state(active, text=_sanitize_display_text(raw_text, fallback=""))
            elif kind == "DataDisplay" and isinstance(widget, (QLabel, RotatedLabelWidget)):
                widget.setText(f"{value:.2f}" if isinstance(value, float) else str(value))


class NahmiLayoutWidget(QWidget):
    """Multi-page NA-HMI viewer backed by a :class:`QStackedWidget`."""

    status_changed = Signal(str)

    def __init__(
        self,
        layout: NahmiLayout,
        *,
        read_tag: ReadTagFn | None = None,
        write_tag: WriteTagFn | None = None,
        poll_interval_ms: int = 250,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.layout_model = layout
        self._read_tag: ReadTagFn = read_tag or (lambda _name: None)
        self._write_tag: WriteTagFn = write_tag or (lambda _name, _val: None)
        self._page_index_by_name: dict[str, int] = {}
        self._page_history: list[int] = []
        self._canvases: list[NahmiScreenCanvas] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Toolbar row
        bar = QHBoxLayout()
        lbl_page = QLabel("Page:", self)
        bar.addWidget(lbl_page)

        self.cbo_page = QComboBox(self)
        bar.addWidget(self.cbo_page, 1)

        self.btn_back = QPushButton("Back", self)
        self.btn_back.setEnabled(False)
        self.btn_back.clicked.connect(self.close_current_page)
        bar.addWidget(self.btn_back)

        if layout.has_vb or layout.vb_page_count > 0:
            vb_badge = QLabel(f"VB.NET: {layout.vb_page_count} page(s) — read-only (not executed)", self)
            vb_badge.setStyleSheet(
                "QLabel { background-color: #78350F; color: #FDE68A; "
                "border: 1px solid #F59E0B; border-radius: 3px; padding: 2px 6px; font-size: 11px; }"
            )
            bar.addWidget(vb_badge)

        root.addLayout(bar)

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        self.lbl_status = QLabel("Ready.", self)
        self.lbl_status.setStyleSheet(f"QLabel {{ color: {_FALLBACK_MUTED}; font-size: 11px; }}")
        root.addWidget(self.lbl_status)

        for idx, screen in enumerate(layout.screens):
            canvas = NahmiScreenCanvas(screen, self.stack)
            canvas.action_triggered.connect(self._handle_action)
            canvas.status_message.connect(self._set_status)
            self.stack.addWidget(canvas)
            self._canvases.append(canvas)
            self._page_index_by_name[screen.name.lower()] = idx
            self.cbo_page.addItem(f"{screen.name} ({int(screen.width)}x{int(screen.height)})", idx)

        if not layout.screens:
            empty = QLabel("No NA-HMI graphical pages found in this .smc2 archive.", self.stack)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(f"QLabel {{ color: {_FALLBACK_MUTED}; }}")
            self.stack.addWidget(empty)

        self.cbo_page.currentIndexChanged.connect(self._on_combo_changed)

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(max(50, int(poll_interval_ms)))
        self._poll_timer.timeout.connect(self.poll_tags)
        if layout.screens:
            self._poll_timer.start()

    def _set_status(self, msg: str) -> None:
        self.lbl_status.setText(msg)
        self.status_changed.emit(msg)

    def _on_combo_changed(self, combo_idx: int) -> None:
        if 0 <= combo_idx < len(self._canvases):
            self.stack.setCurrentIndex(combo_idx)
            self.poll_tags()

    def show_page(self, page_name: str) -> bool:
        """Navigate to ``page_name``, pushing the current page onto the back stack."""
        target = self._page_index_by_name.get(page_name.strip().lower())
        if target is None:
            self._set_status(f"Page not found: '{page_name}'")
            return False
        current = self.stack.currentIndex()
        if current != target:
            self._page_history.append(current)
            self.btn_back.setEnabled(True)
        self.cbo_page.blockSignals(True)
        self.cbo_page.setCurrentIndex(target)
        self.cbo_page.blockSignals(False)
        self.stack.setCurrentIndex(target)
        self._set_status(f"Opened page '{self._canvases[target].screen.name}'.")
        self.poll_tags()
        return True

    def close_current_page(self) -> bool:
        """Pop the previous page from the navigation history stack."""
        if not self._page_history:
            self._set_status("No previous page to return to.")
            return False
        prev = self._page_history.pop()
        self.btn_back.setEnabled(bool(self._page_history))
        self.cbo_page.blockSignals(True)
        self.cbo_page.setCurrentIndex(prev)
        self.cbo_page.blockSignals(False)
        self.stack.setCurrentIndex(prev)
        self._set_status(f"Returned to page '{self._canvases[prev].screen.name}'.")
        self.poll_tags()
        return True

    def _handle_action(self, ctrl: HmiControl, action: HmiAction) -> None:
        ak = _action_kind(action)
        if ak == "ShowPage":
            self.show_page(action.page_name)
        elif ak == "ClosePage":
            self.close_current_page()
        elif ak == "ResetVariable":
            var_name = action.variable_name or ctrl.variable_name
            if not var_name:
                self._set_status(f"ResetVariable on '{ctrl.name}' has no variable bound.")
                return
            try:
                self._write_tag(var_name, False)
                self._set_status(f"ResetVariable: {var_name} := False")
            except Exception as exc:  # noqa: BLE001
                self._set_status(f"Failed to reset '{var_name}': {exc}")
            self.poll_tags()
        elif ak == "CallSubroutine":
            self._set_status(
                f"Stub (read-only): CallSubroutine('{action.subroutine_name}') — VB.NET is never executed."
            )
        else:
            self._set_status(f"Read-only action '{ak}' on '{ctrl.name}'.")

    def current_canvas(self) -> NahmiScreenCanvas | None:
        idx = self.stack.currentIndex()
        if 0 <= idx < len(self._canvases):
            return self._canvases[idx]
        return None

    def poll_tags(self) -> None:
        """Refresh the currently visible page's controls from ``read_tag``."""
        canvas = self.current_canvas()
        if canvas is not None:
            canvas.update_from_tags(self._read_tag)

    def closeEvent(self, event: QCloseEvent) -> None:
        self._poll_timer.stop()
        super().closeEvent(event)


class NahmiLayoutDialog(QDialog):
    """Secondary dialog hosting a :class:`NahmiLayoutWidget`."""

    def __init__(
        self,
        layout: NahmiLayout,
        *,
        read_tag: ReadTagFn | None = None,
        write_tag: WriteTagFn | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        title = layout.project_name or "NA-HMI Layout"
        self.setWindowTitle(f"NA-HMI Layout — {title}")
        self.resize(980, 680)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.viewer = NahmiLayoutWidget(
            layout,
            read_tag=read_tag,
            write_tag=write_tag,
            parent=self,
        )
        lay.addWidget(self.viewer)

    def reject(self) -> None:
        self.viewer._poll_timer.stop()
        super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.viewer._poll_timer.stop()
        super().closeEvent(event)
