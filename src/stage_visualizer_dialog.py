"""Non-modal 3-axis X-Y / X-Y-Z stage & trajectory visualizer dialog."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, Qt, Slot
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from i18n import t
from stage_visualizer import (
    VALID_VIEWS,
    VIEW_ISO_3D,
    VIEW_SIDE_XZ,
    VIEW_TOP_XY,
    TrajectoryBuffer,
    extract_sequence_waypoints,
    extract_xyz_from_snapshot,
    project_point_3d,
)
from tag_profiles import TelemetrySnapshot


class StageCanvasWidget(QWidget):
    """QPainter canvas displaying projected 2D/3D stage trajectory, limits, and toolhead."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(520, 340)
        self._view_mode: str = VIEW_TOP_XY
        self._trail: list[tuple[float, float, float]] = []
        self._waypoints: list[tuple[float, float, float]] = []
        self._limits: tuple[float, float, float] = (500_000.0, 500_000.0, 500_000.0)
        self._labels: tuple[str, str, str] = ("X", "Y", "Z")
        self._current_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)

    def set_scene(
        self,
        *,
        view_mode: str,
        trail: list[tuple[float, float, float]],
        waypoints: list[tuple[float, float, float]],
        limits: tuple[float, float, float],
        labels: tuple[str, str, str],
        current_xyz: tuple[float, float, float],
    ) -> None:
        """Update scene geometry and trigger a repaint."""
        self._view_mode = view_mode if view_mode in VALID_VIEWS else VIEW_TOP_XY
        self._trail = trail
        self._waypoints = waypoints
        self._limits = limits
        self._labels = labels
        self._current_xyz = current_xyz
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        del event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        p.fillRect(self.rect(), QColor("#0f172a"))

        margin = 36.0
        usable_w = max(40.0, w - 2.0 * margin)
        usable_h = max(40.0, h - 2.0 * margin)

        lx, ly, lz = self._limits
        corners_3d = [
            (sx * lx, sy * ly, sz * lz)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
            for sz in (-1.0, 1.0)
        ]
        all_pts = corners_3d + self._trail + self._waypoints + [self._current_xyz]
        proj = [project_point_3d(x, y, z, self._view_mode) for x, y, z in all_pts]
        xs = [pt[0] for pt in proj]
        ys = [pt[1] for pt in proj]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_x = max(1.0, max_x - min_x)
        span_y = max(1.0, max_y - min_y)
        scale = min(usable_w / span_x, usable_h / span_y)
        cx = (min_x + max_x) * 0.5
        cy = (min_y + max_y) * 0.5

        def to_screen(x: float, y: float, z: float) -> QPointF:
            px, py = project_point_3d(x, y, z, self._view_mode)
            return QPointF(w * 0.5 + (px - cx) * scale, h * 0.5 - (py - cy) * scale)

        # Origin crosshairs
        p.setPen(QPen(QColor("#1e293b"), 1.0))
        o = to_screen(0.0, 0.0, 0.0)
        p.drawLine(QPointF(margin, o.y()), QPointF(w - margin, o.y()))
        p.drawLine(QPointF(o.x(), margin), QPointF(o.x(), h - margin))

        # Bounding box / stage limits
        p.setPen(QPen(QColor("#334155"), 1.2, Qt.PenStyle.DashLine))
        if self._view_mode == VIEW_TOP_XY:
            box = [to_screen(-lx, -ly, 0), to_screen(lx, -ly, 0), to_screen(lx, ly, 0), to_screen(-lx, ly, 0)]
            for i in range(4):
                p.drawLine(box[i], box[(i + 1) % 4])
        elif self._view_mode == VIEW_SIDE_XZ:
            box = [to_screen(-lx, 0, -lz), to_screen(lx, 0, -lz), to_screen(lx, 0, lz), to_screen(-lx, 0, lz)]
            for i in range(4):
                p.drawLine(box[i], box[(i + 1) % 4])
        else:
            edges = (
                ((-lx, -ly, -lz), (lx, -ly, -lz)),
                ((lx, -ly, -lz), (lx, ly, -lz)),
                ((lx, ly, -lz), (-lx, ly, -lz)),
                ((-lx, ly, -lz), (-lx, -ly, -lz)),
                ((-lx, -ly, lz), (lx, -ly, lz)),
                ((lx, -ly, lz), (lx, ly, lz)),
                ((lx, ly, lz), (-lx, ly, lz)),
                ((-lx, ly, lz), (-lx, -ly, lz)),
                ((-lx, -ly, -lz), (-lx, -ly, lz)),
                ((lx, -ly, -lz), (lx, -ly, lz)),
                ((lx, ly, -lz), (lx, ly, lz)),
                ((-lx, ly, -lz), (-lx, ly, lz)),
            )
            for a, b in edges:
                p.drawLine(to_screen(*a), to_screen(*b))

        # Planned sequence path
        if len(self._waypoints) >= 2:
            p.setPen(QPen(QColor("#64748b"), 1.5, Qt.PenStyle.DotLine))
            for i in range(len(self._waypoints) - 1):
                p.drawLine(to_screen(*self._waypoints[i]), to_screen(*self._waypoints[i + 1]))

        # Live trajectory trail
        if len(self._trail) >= 2:
            p.setPen(QPen(QColor("#38bdf8"), 2.2))
            for i in range(len(self._trail) - 1):
                p.drawLine(to_screen(*self._trail[i]), to_screen(*self._trail[i + 1]))

        # Current toolhead marker
        cur_pt = to_screen(*self._current_xyz)
        p.setPen(QPen(QColor("#10b981"), 2.0))
        p.setBrush(QColor("#10b981"))
        p.drawEllipse(cur_pt, 5.5, 5.5)
        p.setPen(QPen(QColor("#a7f3d0"), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(cur_pt, 10.0, 10.0)

        # Legend
        p.setPen(QColor("#94a3b8"))
        ax, ay, az = self._labels
        p.drawText(
            12,
            20,
            f"View: {self._view_mode.upper()} | Axes: {ax}, {ay}, {az} | Trail pts: {len(self._trail)}",
        )
        p.end()


class StageVisualizerDialog(QDialog):
    """Non-modal 3-axis stage & trajectory visualizer."""

    def __init__(
        self,
        axes: list[dict[str, Any]],
        *,
        sequence_steps: list[dict[str, Any]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.stage_viz.title"))
        self.setMinimumSize(680, 500)
        self._axes: list[dict[str, Any]] = []
        self._axis_ids: list[str] = []
        self._labels: tuple[str, str, str] = ("X", "Y", "Z")
        self._limits: tuple[float, float, float] = (500_000.0, 500_000.0, 500_000.0)
        self._buffer = TrajectoryBuffer(maxlen=600)
        self._waypoints: list[tuple[float, float, float]] = []
        self._view_mode: str = VIEW_TOP_XY

        root = QVBoxLayout(self)
        root.setSpacing(10)

        top = QHBoxLayout()
        top.addWidget(QLabel("Projection:"))
        self.cbo_view = QComboBox()
        self.cbo_view.addItem("Top (X-Y)", VIEW_TOP_XY)
        self.cbo_view.addItem("Side (X-Z)", VIEW_SIDE_XZ)
        self.cbo_view.addItem("Isometric (3D)", VIEW_ISO_3D)
        top.addWidget(self.cbo_view)

        self.btn_clear_trail = QPushButton(t("dlg.stage_viz.clear_trail"))
        top.addWidget(self.btn_clear_trail)
        top.addStretch(1)

        self.lbl_coords = QLabel("X: 0.0 | Y: 0.0 | Z: 0.0 pls")
        self.lbl_coords.setStyleSheet("font-weight: 700; color: #38bdf8;")
        top.addWidget(self.lbl_coords)
        root.addLayout(top)

        self.canvas = StageCanvasWidget(self)
        root.addWidget(self.canvas, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.cbo_view.currentIndexChanged.connect(self._on_view_changed)
        self.btn_clear_trail.clicked.connect(self.clear_trail)

        self.set_axes(axes)
        if sequence_steps is not None:
            self.set_sequence_steps(sequence_steps)

    def set_axes(self, axes: list[dict[str, Any]]) -> None:
        """Update axis IDs, labels, and bounding limits from configured axes."""
        self._axes = [dict(a) for a in axes]
        self._axis_ids = [str(a.get("axis_id", f"MC_Axis{i:03d}")) for i, a in enumerate(self._axes)]
        lbls = [str(a.get("label", f"Axis {i}")) for i, a in enumerate(self._axes[:3])]
        while len(lbls) < 3:
            lbls.append(f"Axis {len(lbls)}")
        self._labels = (lbls[0], lbls[1], lbls[2])

        lims = [
            max(1000.0, min(5_000_000.0, float(a.get("travel_limit_pls", 500_000.0) or 500_000.0)))
            for a in self._axes[:3]
        ]
        while len(lims) < 3:
            lims.append(500_000.0)
        self._limits = (lims[0], lims[1], lims[2])
        self._repaint_canvas()

    def set_sequence_steps(self, steps: list[dict[str, Any]]) -> None:
        """Update dashed planned-path waypoints from sequence steps."""
        self._waypoints = extract_sequence_waypoints(steps, self._axis_ids)
        self._repaint_canvas()

    def set_view_mode(self, view: str) -> None:
        """Select projection mode (``'xy'``, ``'xz'``, or ``'iso'``)."""
        idx = self.cbo_view.findData(view)
        if idx >= 0:
            self.cbo_view.setCurrentIndex(idx)
        else:
            self._view_mode = view if view in VALID_VIEWS else VIEW_TOP_XY
            self._repaint_canvas()

    @Slot()
    def _on_view_changed(self) -> None:
        self._view_mode = str(self.cbo_view.currentData() or VIEW_TOP_XY)
        self._repaint_canvas()

    @Slot()
    def clear_trail(self) -> None:
        """Clear recorded toolhead trajectory points."""
        self._buffer.clear()
        self._repaint_canvas()

    def update_snapshot(self, snap: TelemetrySnapshot) -> None:
        """Append live ``(X, Y, Z)`` telemetry and repaint canvas."""
        x, y, z = extract_xyz_from_snapshot(snap, self._axis_ids)
        self._buffer.append(x, y, z)
        self.lbl_coords.setText(f"X: {x:,.1f} | Y: {y:,.1f} | Z: {z:,.1f} pls")
        self._repaint_canvas()

    def _repaint_canvas(self) -> None:
        self.canvas.set_scene(
            view_mode=self._view_mode,
            trail=self._buffer.points(),
            waypoints=self._waypoints,
            limits=self._limits,
            labels=self._labels,
            current_xyz=self._buffer.latest(),
        )
