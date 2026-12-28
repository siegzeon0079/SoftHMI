"""Standalone read-only GUI window for inspecting Sysmac Studio ``.smc2`` archives.

Reuses ``tools/smc2/`` and ``tools/smc2_svg.py`` without importing hardware,
network, or plotting modules (``pyqtgraph``, ``numpy``, ``aphyt``,
``native_cip``, ``plc_transport``, ``plc_worker``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, Qt, QTimer
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QFont, QShowEvent, QWheelEvent
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from tools.smc2.contract import _load_tag_profiles, check_contract, format_contract_report
from tools.smc2.diff import format_semantic_diff, semantic_diff
from tools.smc2.hardware import (
    HardwareSummary,
    hardware_summary_to_json,
    hardware_summary_to_markdown,
    inspect_hardware,
)
from tools.smc2.models import AxisInfo, PouInfo, Project, Smc2Error, Var
from tools.smc2.pous import op_export_code, op_export_ld_svg, op_export_st
from tools.smc2.sim3d import inspect_sim3d

try:
    from i18n import get_language, normalize_language, set_language, t
except ImportError:  # pragma: no cover - fallback when repo root is on sys.path only
    from src.i18n import get_language, normalize_language, set_language, t


_MIN_ZOOM = 0.1
_MAX_ZOOM = 10.0
_ZOOM_STEP = 1.2
_FIT_WIDTH_MIN_SCALE = 0.5
_FIT_WIDTH_MAX_SCALE = 1.5
_FIT_WIDTH_MARGIN = 24
_MIN_VISIBLE_VIEWPORT_WIDTH = 200


def _pou_short_kind(subtype: str) -> str:
    low = (subtype or "").strip().lower()
    if "structuredtext" in low or low == "st":
        return "ST"
    if "ladder" in low or low == "ld":
        return "LD"
    if "functionblock" in low or low == "fb":
        return "FB"
    if "function" in low or low == "fun":
        return "FUN"
    return subtype or "POU"


def _pou_badge(pou: PouInfo) -> str:
    subtypes = {b_sub.strip().lower() for _ep, b_sub, _bn in pou.body_entries if b_sub}
    if "structuredtext" in subtypes or "st" in subtypes:
        return "ST"
    if "ladder" in subtypes or "ld" in subtypes:
        return "LD"
    return _pou_short_kind(pou.subtype)


def _format_size_mb(size_bytes: int) -> str:
    return f"{size_bytes / (1024 * 1024):.1f} MB"


class _LadderGraphicsView(QGraphicsView):
    """Interactive pan/zoom SVG viewport backed by ``QGraphicsSvgItem``."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._renderer: QSvgRenderer | None = None
        self._svg_item: QGraphicsSvgItem | None = None
        self._zoom_factor = 1.0
        self._pending_initial_fit = False

        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.setRenderHints(self.renderHints())

    def load_svg(self, svg_text: str) -> bool:
        """Render ``svg_text`` into the scene. Returns ``True`` if valid."""
        self._scene.clear()
        self._svg_item = None
        self._pending_initial_fit = False
        renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
        if not renderer.isValid():
            self._renderer = None
            return False
        self._renderer = renderer
        item = QGraphicsSvgItem()
        item.setSharedRenderer(renderer)
        self._scene.addItem(item)
        self._scene.setSceneRect(item.boundingRect())
        self._svg_item = item
        self.zoom_reset()
        return True

    def clear_svg(self) -> None:
        self._scene.clear()
        self._svg_item = None
        self._renderer = None
        self._zoom_factor = 1.0
        self._pending_initial_fit = False

    def _apply_zoom(self, scale_delta: float) -> None:
        new_zoom = self._zoom_factor * scale_delta
        if new_zoom < _MIN_ZOOM or new_zoom > _MAX_ZOOM:
            return
        self._pending_initial_fit = False
        self._zoom_factor = new_zoom
        self.scale(scale_delta, scale_delta)

    def zoom_in(self) -> None:
        self._apply_zoom(_ZOOM_STEP)

    def zoom_out(self) -> None:
        self._apply_zoom(1.0 / _ZOOM_STEP)

    def zoom_reset(self) -> None:
        self._pending_initial_fit = False
        self.resetTransform()
        self._zoom_factor = 1.0

    def request_initial_fit(self) -> None:
        """Fit width immediately if visible and sized, else defer until shown."""
        if self._svg_item is None:
            return
        if not self.isVisible() or self.viewport().width() < _MIN_VISIBLE_VIEWPORT_WIDTH:
            self._pending_initial_fit = True
            return
        self.fit_width()

    def fit_width(self) -> None:
        """Scale SVG to viewport width (clamped to readable range) at top-left."""
        if self._svg_item is None:
            return
        rect = self._scene.sceneRect()
        if rect.isEmpty():
            return
        vp_width = self.viewport().width()
        if not self.isVisible() or vp_width < _MIN_VISIBLE_VIEWPORT_WIDTH:
            self._pending_initial_fit = True
            return
        self._pending_initial_fit = False
        available = max(1, vp_width - _FIT_WIDTH_MARGIN)
        scale = max(
            _FIT_WIDTH_MIN_SCALE,
            min(_FIT_WIDTH_MAX_SCALE, available / rect.width()),
        )
        self.resetTransform()
        self.scale(scale, scale)
        self._zoom_factor = scale
        self.horizontalScrollBar().setValue(0)
        self.verticalScrollBar().setValue(0)

    def fit_in_view(self) -> None:
        if self._svg_item is None:
            return
        rect = self._scene.sceneRect()
        if rect.isEmpty():
            return
        self._pending_initial_fit = False
        self.resetTransform()
        self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom_factor = max(_MIN_ZOOM, min(_MAX_ZOOM, self.transform().m11()))

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._pending_initial_fit:
            QTimer.singleShot(0, self.fit_width)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        delta = event.angleDelta().y()
        if delta > 0:
            self.zoom_in()
            event.accept()
            return
        if delta < 0:
            self.zoom_out()
            event.accept()
            return
        super().wheelEvent(event)


class Smc2UtilityWindow(QMainWindow):
    """Standalone read-only ``.smc2`` inspector window."""

    def __init__(
        self,
        initial_path: str | Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._proj: Project | None = None
        self._current_path: Path | None = None
        self._metadata: dict[str, Any] = {}
        self._axes: list[AxisInfo] = []
        self._globals: list[Var] = []
        self._pous: list[PouInfo] = []
        self._hardware: HardwareSummary | None = None
        self._sim3d: dict[str, Any] = {}
        self._current_pou: PouInfo | None = None
        self._current_st_text: str = ""
        self._current_svg_text: str = ""
        self._contract_report: dict[str, Any] | None = None
        self._contract_config_path: Path | None = None
        self._diff_result: dict[str, Any] | None = None
        self._diff_path_a: Path | None = None
        self._diff_path_b: Path | None = None

        self.setAcceptDrops(True)
        self.resize(1160, 760)
        self._build_ui()
        self.retranslate(get_language())

        if initial_path is not None:
            self.load_archive(initial_path)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------
    @property
    def project(self) -> Project | None:
        return self._proj

    @property
    def current_path(self) -> Path | None:
        return self._current_path

    @property
    def current_svg_text(self) -> str:
        return self._current_svg_text

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 8)
        root_layout.setSpacing(8)

        # Header toolbar
        header = QFrame(central)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(6, 4, 6, 4)
        header_layout.setSpacing(8)

        self.header_title_label = QLabel(header)
        title_font = QFont()
        title_font.setPointSize(12)
        title_font.setBold(True)
        self.header_title_label.setFont(title_font)
        header_layout.addWidget(self.header_title_label)
        header_layout.addStretch(1)

        self.btn_open = QPushButton(header)
        self.btn_open.clicked.connect(self._on_open_clicked)
        header_layout.addWidget(self.btn_open)

        self.btn_reload = QPushButton(header)
        self.btn_reload.setEnabled(False)
        self.btn_reload.clicked.connect(self.reload_archive)
        header_layout.addWidget(self.btn_reload)

        self.btn_export_code = QPushButton(header)
        self.btn_export_code.setEnabled(False)
        self.btn_export_code.clicked.connect(self._on_export_code_clicked)
        header_layout.addWidget(self.btn_export_code)

        self.lang_label = QLabel(header)
        header_layout.addWidget(self.lang_label)

        self.lang_combo = QComboBox(header)
        self.lang_combo.addItem("English", "en")
        self.lang_combo.addItem("Español", "es")
        active_lang = normalize_language(get_language())
        idx = self.lang_combo.findData(active_lang)
        self.lang_combo.setCurrentIndex(max(0, idx))
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        header_layout.addWidget(self.lang_combo)

        root_layout.addWidget(header)

        # Tabs
        self.tabs = QTabWidget(central)
        self.tabs.addTab(self._build_overview_tab(), "")
        self.tabs.addTab(self._build_topology_tab(), "")
        self.tabs.addTab(self._build_pou_tab(), "")
        self.tabs.addTab(self._build_sim3d_tab(), "")
        self.tabs.addTab(self._build_contract_tab(), "")
        self.tabs.addTab(self._build_diff_tab(), "")
        self._nahmi_tab_index = self.tabs.addTab(self._build_nahmi_tab(), "")
        self.tabs.setTabEnabled(self._nahmi_tab_index, False)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root_layout.addWidget(self.tabs, 1)

        # Status bar
        status_bar = QStatusBar(self)
        self.setStatusBar(status_bar)
        self.status_file_label = QLabel(self)
        self.status_readonly_label = QLabel(self)
        status_bar.addWidget(self.status_file_label, 1)
        status_bar.addPermanentWidget(self.status_readonly_label)

    def _build_overview_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        # Summary card
        card = QFrame(tab)
        card.setFrameShape(QFrame.Shape.StyledPanel)
        grid = QGridLayout(card)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(4)

        self._meta_keys: dict[str, QLabel] = {}
        self._meta_vals: dict[str, QLabel] = {}
        fields = ("project", "controller", "version", "pous", "axes", "globals", "tasks", "drives")
        for i, key in enumerate(fields):
            row, col = divmod(i, 4)
            k_lbl = QLabel(card)
            k_lbl.setStyleSheet("font-weight: bold;")
            v_lbl = QLabel("—", card)
            v_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(k_lbl, row, col * 2)
            grid.addWidget(v_lbl, row, col * 2 + 1)
            self._meta_keys[key] = k_lbl
            self._meta_vals[key] = v_lbl
        layout.addWidget(card)

        self.overview_empty_label = QLabel(tab)
        self.overview_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.overview_empty_label)

        # Split Hardware (Tasks/Drives), Axes & Globals tables
        splitter = QSplitter(Qt.Orientation.Vertical, tab)

        hw_splitter = QSplitter(Qt.Orientation.Horizontal, splitter)

        tasks_box = QWidget(hw_splitter)
        tasks_layout = QVBoxLayout(tasks_box)
        tasks_layout.setContentsMargins(0, 0, 0, 0)
        self.tasks_section_label = QLabel(tasks_box)
        self.tasks_section_label.setStyleSheet("font-weight: bold;")
        tasks_layout.addWidget(self.tasks_section_label)
        self.tasks_table = QTableWidget(0, 4, tasks_box)
        self.tasks_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tasks_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tasks_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        tasks_layout.addWidget(self.tasks_table)

        drives_box = QWidget(hw_splitter)
        drives_layout = QVBoxLayout(drives_box)
        drives_layout.setContentsMargins(0, 0, 0, 0)
        self.drives_section_label = QLabel(drives_box)
        self.drives_section_label.setStyleSheet("font-weight: bold;")
        drives_layout.addWidget(self.drives_section_label)
        self.drives_table = QTableWidget(0, 4, drives_box)
        self.drives_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.drives_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.drives_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        drives_layout.addWidget(self.drives_table)

        hw_splitter.addWidget(tasks_box)
        hw_splitter.addWidget(drives_box)

        axes_box = QWidget(splitter)
        axes_layout = QVBoxLayout(axes_box)
        axes_layout.setContentsMargins(0, 0, 0, 0)
        axes_hdr = QHBoxLayout()
        self.axes_section_label = QLabel(axes_box)
        self.axes_section_label.setStyleSheet("font-weight: bold;")
        self.axes_filter_edit = QLineEdit(axes_box)
        self.axes_filter_edit.setPlaceholderText("Filter...")
        self.axes_filter_edit.textChanged.connect(self._populate_axes_table)
        axes_hdr.addWidget(self.axes_section_label)
        axes_hdr.addStretch(1)
        axes_hdr.addWidget(self.axes_filter_edit)
        axes_layout.addLayout(axes_hdr)

        self.axes_table = QTableWidget(0, 8, axes_box)
        self.axes_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.axes_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.axes_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.axes_table.horizontalHeader().setStretchLastSection(True)
        axes_layout.addWidget(self.axes_table)

        globals_box = QWidget(splitter)
        globals_layout = QVBoxLayout(globals_box)
        globals_layout.setContentsMargins(0, 0, 0, 0)
        globals_hdr = QHBoxLayout()
        self.globals_section_label = QLabel(globals_box)
        self.globals_section_label.setStyleSheet("font-weight: bold;")
        self.globals_filter_edit = QLineEdit(globals_box)
        self.globals_filter_edit.setPlaceholderText("Filter...")
        self.globals_filter_edit.textChanged.connect(self._populate_globals_table)
        globals_hdr.addWidget(self.globals_section_label)
        globals_hdr.addStretch(1)
        globals_hdr.addWidget(self.globals_filter_edit)
        globals_layout.addLayout(globals_hdr)

        self.globals_table = QTableWidget(0, 4, globals_box)
        self.globals_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.globals_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.globals_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        globals_layout.addWidget(self.globals_table)

        splitter.addWidget(hw_splitter)
        splitter.addWidget(axes_box)
        splitter.addWidget(globals_box)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 2)
        layout.addWidget(splitter, 1)
        return tab

    def _build_topology_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        self.topology_controller_label = QLabel("—", tab)
        self.topology_controller_label.setStyleSheet("font-weight: bold;")
        self.topology_controller_label.setWordWrap(True)
        layout.addWidget(self.topology_controller_label)

        export_row = QHBoxLayout()
        export_row.setContentsMargins(0, 0, 6, 0)
        export_row.setSpacing(8)
        export_row.addStretch(1)
        self.btn_topology_export_json = QPushButton(tab)
        self.btn_topology_export_json.setEnabled(False)
        self.btn_topology_export_json.setMinimumWidth(110)
        self.btn_topology_export_json.clicked.connect(self._export_topology_json)
        export_row.addWidget(self.btn_topology_export_json)
        self.btn_topology_export_markdown = QPushButton(tab)
        self.btn_topology_export_markdown.setEnabled(False)
        self.btn_topology_export_markdown.setMinimumWidth(140)
        self.btn_topology_export_markdown.clicked.connect(self._export_topology_markdown)
        export_row.addWidget(self.btn_topology_export_markdown)
        layout.addLayout(export_row)

        rack_box = QWidget(tab)
        rack_layout = QVBoxLayout(rack_box)
        rack_layout.setContentsMargins(0, 0, 0, 0)
        self.topology_rack_label = QLabel(rack_box)
        self.topology_rack_label.setStyleSheet("font-weight: bold;")
        rack_layout.addWidget(self.topology_rack_label)
        self.topology_rack_table = QTableWidget(0, 4, rack_box)
        self.topology_rack_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.topology_rack_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.topology_rack_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        rack_layout.addWidget(self.topology_rack_table)
        layout.addWidget(rack_box)

        drives_box = QWidget(tab)
        drives_layout = QVBoxLayout(drives_box)
        drives_layout.setContentsMargins(0, 0, 0, 0)
        self.topology_drives_label = QLabel(drives_box)
        self.topology_drives_label.setStyleSheet("font-weight: bold;")
        drives_layout.addWidget(self.topology_drives_label)
        self.topology_drives_table = QTableWidget(0, 7, drives_box)
        self.topology_drives_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.topology_drives_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.topology_drives_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        drives_layout.addWidget(self.topology_drives_table)
        layout.addWidget(drives_box)

        # Short aliases keep topology data easy to discover for integrations/tests.
        self.rack_units_table = self.topology_rack_table
        self.servo_drives_table = self.topology_drives_table
        return tab

    def _build_pou_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        splitter = QSplitter(Qt.Orientation.Horizontal, tab)

        # Left pane: POU list
        left = QWidget(splitter)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        self.pou_list_label = QLabel(left)
        self.pou_list_label.setStyleSheet("font-weight: bold;")
        left_layout.addWidget(self.pou_list_label)

        self.pou_list = QListWidget(left)
        self.pou_list.currentRowChanged.connect(self._on_pou_selected)
        left_layout.addWidget(self.pou_list, 1)

        # Right pane: stacked ST / LD / Fallback
        self.pou_stack = QStackedWidget(splitter)

        # Page 0: Empty / fallback
        self.pou_fallback_label = QLabel(self.pou_stack)
        self.pou_fallback_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.pou_fallback_label.setWordWrap(True)
        self.pou_stack.addWidget(self.pou_fallback_label)

        # Page 1: ST viewer
        st_page = QWidget(self.pou_stack)
        st_layout = QVBoxLayout(st_page)
        st_layout.setContentsMargins(0, 0, 0, 0)
        st_bar = QHBoxLayout()
        self.st_title_label = QLabel(st_page)
        self.st_title_label.setStyleSheet("font-weight: bold;")
        self.btn_copy_st = QPushButton(st_page)
        self.btn_copy_st.clicked.connect(self._on_copy_st_clicked)
        st_bar.addWidget(self.st_title_label)
        st_bar.addStretch(1)
        st_bar.addWidget(self.btn_copy_st)
        st_layout.addLayout(st_bar)

        self.st_editor = QPlainTextEdit(st_page)
        self.st_editor.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(10)
        self.st_editor.setFont(mono)
        st_layout.addWidget(self.st_editor, 1)
        self.pou_stack.addWidget(st_page)

        # Page 2: Ladder SVG viewer
        ld_page = QWidget(self.pou_stack)
        ld_layout = QVBoxLayout(ld_page)
        ld_layout.setContentsMargins(0, 0, 0, 0)
        ld_bar = QHBoxLayout()
        self.ld_section_combo = QComboBox(ld_page)
        self.ld_section_combo.currentIndexChanged.connect(self._on_ld_section_changed)
        ld_bar.addWidget(self.ld_section_combo)
        ld_bar.addStretch(1)

        self.btn_zoom_in = QPushButton(ld_page)
        self.btn_zoom_out = QPushButton(ld_page)
        self.btn_zoom_fit = QPushButton(ld_page)
        self.btn_zoom_reset = QPushButton(ld_page)
        self.btn_save_svg = QPushButton(ld_page)

        self.ladder_view = _LadderGraphicsView(ld_page)
        self.btn_zoom_in.clicked.connect(self.ladder_view.zoom_in)
        self.btn_zoom_out.clicked.connect(self.ladder_view.zoom_out)
        self.btn_zoom_fit.clicked.connect(self.ladder_view.fit_in_view)
        self.btn_zoom_reset.clicked.connect(self.ladder_view.zoom_reset)
        self.btn_save_svg.clicked.connect(self._on_save_svg_clicked)

        for btn in (
            self.btn_zoom_in,
            self.btn_zoom_out,
            self.btn_zoom_fit,
            self.btn_zoom_reset,
            self.btn_save_svg,
        ):
            ld_bar.addWidget(btn)
        ld_layout.addLayout(ld_bar)
        ld_layout.addWidget(self.ladder_view, 1)
        self.pou_stack.addWidget(ld_page)

        splitter.addWidget(left)
        splitter.addWidget(self.pou_stack)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        layout.addWidget(splitter, 1)
        return tab

    def _build_sim3d_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        self.sim3d_header_label = QLabel(tab)
        self.sim3d_header_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.sim3d_header_label)

        summary_card = QFrame(tab)
        summary_card.setFrameShape(QFrame.Shape.StyledPanel)
        s_grid = QGridLayout(summary_card)
        s_grid.setContentsMargins(10, 8, 10, 8)
        self._sim3d_keys: dict[str, QLabel] = {}
        self._sim3d_vals: dict[str, QLabel] = {}
        for col, key in enumerate(("models", "cad_entries", "hulobj")):
            k_lbl = QLabel(summary_card)
            k_lbl.setStyleSheet("font-weight: bold;")
            v_lbl = QLabel("—", summary_card)
            s_grid.addWidget(k_lbl, 0, col * 2)
            s_grid.addWidget(v_lbl, 0, col * 2 + 1)
            self._sim3d_keys[key] = k_lbl
            self._sim3d_vals[key] = v_lbl
        layout.addWidget(summary_card)

        self.sim3d_empty_label = QLabel(tab)
        self.sim3d_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.sim3d_empty_label)

        self.sim3d_table = QTableWidget(0, 5, tab)
        self.sim3d_table.setHorizontalHeaderLabels(
            ["Model", "Mecha Type", "CAD Parts", "Motion Axes / Joints", ".hulobj"]
        )
        self.sim3d_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sim3d_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sim3d_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.sim3d_table, 1)
        return tab

    def _build_contract_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        ctrl_bar = QHBoxLayout()
        self.contract_profile_label = QLabel(tab)
        ctrl_bar.addWidget(self.contract_profile_label)

        self.contract_profile_combo = QComboBox(tab)
        try:
            profiles, default_profile = _load_tag_profiles()
            for pname in sorted(profiles):
                self.contract_profile_combo.addItem(pname, pname)
            idx = self.contract_profile_combo.findData(default_profile)
            if idx >= 0:
                self.contract_profile_combo.setCurrentIndex(idx)
        except Smc2Error:
            pass
        self.contract_profile_combo.currentIndexChanged.connect(self._on_contract_params_changed)
        ctrl_bar.addWidget(self.contract_profile_combo)

        self.contract_config_edit = QLineEdit(tab)
        self.contract_config_edit.setReadOnly(True)
        self.contract_config_edit.setPlaceholderText("Optional config.json override...")
        ctrl_bar.addWidget(self.contract_config_edit, 1)

        self.btn_contract_config = QPushButton("Config...", tab)
        self.btn_contract_config.clicked.connect(self._on_contract_config_browse)
        ctrl_bar.addWidget(self.btn_contract_config)

        self.btn_contract_clear = QPushButton("Clear", tab)
        self.btn_contract_clear.setEnabled(False)
        self.btn_contract_clear.clicked.connect(self._on_contract_config_clear)
        ctrl_bar.addWidget(self.btn_contract_clear)

        self.btn_contract_run = QPushButton(tab)
        self.btn_contract_run.setEnabled(False)
        self.btn_contract_run.clicked.connect(self.run_contract_audit)
        ctrl_bar.addWidget(self.btn_contract_run)

        self.btn_contract_copy = QPushButton(tab)
        self.btn_contract_copy.setEnabled(False)
        self.btn_contract_copy.clicked.connect(self._on_copy_contract_clicked)
        ctrl_bar.addWidget(self.btn_contract_copy)
        layout.addLayout(ctrl_bar)

        banner_row = QHBoxLayout()
        self.contract_summary_label = QLabel("—", tab)
        self.contract_summary_label.setStyleSheet("font-weight: bold;")
        banner_row.addWidget(self.contract_summary_label, 1)

        self.contract_filter_edit = QLineEdit(tab)
        self.contract_filter_edit.setPlaceholderText("Filter...")
        self.contract_filter_edit.textChanged.connect(self._populate_contract_table)
        banner_row.addWidget(self.contract_filter_edit)

        self.contract_status_filter = QComboBox(tab)
        self.contract_status_filter.addItem("All", "")
        self.contract_status_filter.addItem("Published", "published")
        self.contract_status_filter.addItem("Unpublished", "unpublished")
        self.contract_status_filter.addItem("Local Only", "local_only")
        self.contract_status_filter.addItem("Missing", "missing")
        self.contract_status_filter.currentIndexChanged.connect(self._populate_contract_table)
        banner_row.addWidget(self.contract_status_filter)
        layout.addLayout(banner_row)

        self.contract_empty_label = QLabel(tab)
        self.contract_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.contract_empty_label)

        self.contract_table = QTableWidget(0, 6, tab)
        self.contract_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.contract_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.contract_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.contract_table.setVisible(False)
        layout.addWidget(self.contract_table, 1)
        return tab

    def _build_diff_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        row_a = QHBoxLayout()
        self.diff_a_label = QLabel("Archive A:", tab)
        row_a.addWidget(self.diff_a_label)
        self.diff_a_edit = QLineEdit(tab)
        self.diff_a_edit.setReadOnly(True)
        self.diff_a_edit.setPlaceholderText("Loaded .smc2 archive...")
        row_a.addWidget(self.diff_a_edit, 1)
        self.btn_diff_browse_a = QPushButton("Browse A...", tab)
        self.btn_diff_browse_a.clicked.connect(self._on_diff_browse_a)
        row_a.addWidget(self.btn_diff_browse_a)
        layout.addLayout(row_a)

        row_b = QHBoxLayout()
        self.diff_b_label = QLabel(tab)
        row_b.addWidget(self.diff_b_label)
        self.diff_b_edit = QLineEdit(tab)
        self.diff_b_edit.setReadOnly(True)
        self.diff_b_edit.setPlaceholderText("Select archive B (.smc2)...")
        row_b.addWidget(self.diff_b_edit, 1)
        self.btn_diff_browse_b = QPushButton(tab)
        self.btn_diff_browse_b.clicked.connect(self._on_diff_browse_b)
        row_b.addWidget(self.btn_diff_browse_b)
        self.btn_diff_compare = QPushButton(tab)
        self.btn_diff_compare.setEnabled(False)
        self.btn_diff_compare.clicked.connect(lambda: self.run_semantic_diff())
        row_b.addWidget(self.btn_diff_compare)
        self.btn_diff_copy = QPushButton(tab)
        self.btn_diff_copy.setEnabled(False)
        self.btn_diff_copy.clicked.connect(self._on_copy_diff_clicked)
        row_b.addWidget(self.btn_diff_copy)
        layout.addLayout(row_b)

        self.diff_summary_label = QLabel(tab)
        self.diff_summary_label.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.diff_summary_label)

        splitter = QSplitter(Qt.Orientation.Vertical, tab)
        self.diff_table = QTableWidget(0, 4, splitter)
        self.diff_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.diff_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.diff_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        splitter.addWidget(self.diff_table)

        self.diff_details_edit = QPlainTextEdit(splitter)
        self.diff_details_edit.setReadOnly(True)
        mono = QFont("Consolas")
        mono.setStyleHint(QFont.StyleHint.Monospace)
        mono.setPointSize(9)
        self.diff_details_edit.setFont(mono)
        splitter.addWidget(self.diff_details_edit)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)
        return tab

    def _build_nahmi_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(6, 6, 6, 6)
        self._nahmi_container_layout = layout
        self._nahmi_widget: QWidget | None = None
        self.nahmi_empty_label = QLabel(t("smc2_util.nahmi_empty"), tab)
        self.nahmi_empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.nahmi_empty_label.setStyleSheet("color: #94a3b8; font-size: 13px; padding: 24px;")
        layout.addWidget(self.nahmi_empty_label, 1)
        return tab

    def _populate_nahmi_tab(self, path: Path) -> None:
        from nahmi_canvas import NahmiLayoutWidget
        from nahmi_loader import load_nahmi_layout

        if self._nahmi_widget is not None:
            self._nahmi_container_layout.removeWidget(self._nahmi_widget)
            self._nahmi_widget.deleteLater()
            self._nahmi_widget = None

        try:
            nahmi_layout = load_nahmi_layout(path)
        except Exception:  # noqa: BLE001 - non-fatal in utility viewer
            nahmi_layout = None

        if nahmi_layout is not None and nahmi_layout.screens:
            self.nahmi_empty_label.setVisible(False)
            widget = NahmiLayoutWidget(nahmi_layout, parent=self.tabs)
            self._nahmi_container_layout.addWidget(widget, 1)
            self._nahmi_widget = widget
            self.tabs.setTabEnabled(self._nahmi_tab_index, True)
        else:
            self.nahmi_empty_label.setVisible(True)
            self.tabs.setTabEnabled(self._nahmi_tab_index, False)

    # ------------------------------------------------------------------
    # i18n
    # ------------------------------------------------------------------
    def _on_language_changed(self) -> None:
        lang = str(self.lang_combo.currentData() or "en")
        set_language(lang)
        self.retranslate(lang)

    def retranslate(self, lang: str | None = None) -> None:
        """Apply live translations for ``lang`` (or active language)."""
        active = normalize_language(lang if lang is not None else get_language())
        self.setWindowTitle(t("smc2_util.title", active))
        self.header_title_label.setText(t("smc2_util.header_title", active))
        self.btn_open.setText(t("smc2_util.btn_open", active))
        self.btn_reload.setText(t("smc2_util.btn_reload", active))
        self.btn_export_code.setText(t("smc2_util.btn_export_code", active))
        self.lang_label.setText(t("smc2_util.lang_label", active))
        self.status_readonly_label.setText(t("smc2_util.readonly_note", active))

        self.tabs.setTabText(0, t("smc2_util.tab_overview", active))
        self.tabs.setTabText(1, t("smc2_util.tab_topology", active))
        self.tabs.setTabText(2, t("smc2_util.tab_pou", active))
        self.tabs.setTabText(3, t("smc2_util.tab_sim3d", active))
        self.tabs.setTabText(4, t("smc2_util.tab_contract", active))
        self.tabs.setTabText(5, t("smc2_util.tab_diff", active))
        self.tabs.setTabText(self._nahmi_tab_index, t("smc2_util.tab_nahmi", active))
        self.nahmi_empty_label.setText(t("smc2_util.nahmi_empty", active))

        self.topology_rack_label.setText(t("smc2_util.topology_rack_units", active))
        self.topology_drives_label.setText(t("smc2_util.topology_drives", active))
        self.btn_topology_export_json.setText(t("smc2_util.topology_export_json", active))
        self.btn_topology_export_markdown.setText(t("smc2_util.topology_export_markdown", active))
        self.topology_rack_table.setHorizontalHeaderLabels(
            [
                t("smc2_util.topology_col_rack", active),
                t("smc2_util.topology_col_slot", active),
                t("smc2_util.topology_col_unit_type", active),
                t("smc2_util.topology_col_model", active),
            ]
        )
        self.topology_drives_table.setHorizontalHeaderLabels(
            [
                t("smc2_util.topology_col_node", active),
                t("smc2_util.topology_col_name", active),
                t("smc2_util.topology_col_type", active),
                t("smc2_util.topology_col_model_family", active),
                t("smc2_util.topology_col_firmware_ip", active),
                t("smc2_util.topology_col_motor", active),
                t("smc2_util.topology_col_param_count", active),
            ]
        )
        self._populate_topology()

        is_es = active == "es"
        for key, lbl in self._meta_keys.items():
            if key == "tasks":
                lbl.setText("Tareas PLC:" if is_es else "PLC Tasks:")
            elif key == "drives":
                lbl.setText("Dispositivos:" if is_es else "Drives/Devices:")
            else:
                lbl.setText(f"{t(f'smc2_util.meta_{key}', active)}:")

        self.tasks_section_label.setText("Tareas PLC" if is_es else "PLC Tasks")
        self.drives_section_label.setText("Servo Drives / Dispositivos" if is_es else "Servo Drives / Devices")
        self.tasks_table.setHorizontalHeaderLabels(
            ["Tarea", "Periodo (ms)", "Prioridad", "Programas"]
            if is_es
            else ["Task", "Period (ms)", "Priority", "Programs"]
        )
        self.drives_table.setHorizontalHeaderLabels(
            ["Nodo / Dispositivo", "Tipo", "Modelo / Familia", "Firmware"]
            if is_es
            else ["Node / Device", "Type", "Model / Family", "Firmware"]
        )
        self.axes_section_label.setText(t("smc2_util.section_axes", active))
        self.globals_section_label.setText(t("smc2_util.section_globals", active))
        self.axes_table.setHorizontalHeaderLabels(
            [
                "Eje (#)",
                "Tipo / Dispositivo",
                "Unidad / Escala",
                "Vel / Jog / Acel / Dec",
                "Torque (+/-)",
                "Límites Soft (neg..pos)",
                "Homing",
                "Encoder / Conteo",
            ]
            if is_es
            else [
                "Axis (#)",
                "Type / Output Device",
                "Unit / Scale",
                "Vel / Jog / Acc / Dec",
                "Torque (+/-)",
                "Soft Limits (neg..pos)",
                "Homing",
                "Encoder / Count",
            ]
        )
        self.globals_table.setHorizontalHeaderLabels(
            [
                t("smc2_util.col_name", active),
                t("smc2_util.col_type", active),
                t("smc2_util.col_scope", active),
                t("smc2_util.col_comment", active),
            ]
        )

        self.pou_list_label.setText(t("smc2_util.pou_list_label", active))
        self.btn_copy_st.setText(t("smc2_util.btn_copy_st", active))
        self.btn_save_svg.setText(t("smc2_util.btn_save_svg", active))
        self.btn_zoom_in.setText(t("smc2_util.btn_zoom_in", active))
        self.btn_zoom_out.setText(t("smc2_util.btn_zoom_out", active))
        self.btn_zoom_fit.setText(t("smc2_util.btn_zoom_fit", active))
        self.btn_zoom_reset.setText(t("smc2_util.btn_zoom_reset", active))

        self.sim3d_header_label.setText(t("smc2_util.sim3d_header", active))
        self._sim3d_keys["models"].setText(f"{t('smc2_util.sim3d_models', active)}:")
        self._sim3d_keys["cad_entries"].setText(f"{t('smc2_util.sim3d_cad_entries', active)}:")
        self._sim3d_keys["hulobj"].setText(f"{t('smc2_util.sim3d_hulobj', active)}:")

        self.contract_profile_label.setText(t("smc2_util.contract.profile_label", active))
        self.btn_contract_run.setText(t("smc2_util.contract.btn_run", active))
        self.btn_contract_copy.setText(t("smc2_util.contract.btn_copy", active))
        self.contract_table.setHorizontalHeaderLabels(
            [
                "HMI Key",
                t("smc2_util.contract.col_tag", active),
                t("smc2_util.contract.col_expected", active),
                t("smc2_util.contract.col_details", active),
                "Publication",
                t("smc2_util.contract.col_status", active),
            ]
        )
        self.contract_empty_label.setText(t("smc2_util.contract.empty", active))
        if self._contract_report is not None:
            self._update_contract_summary(active)
            self._populate_contract_table()

        self.diff_b_label.setText(t("smc2_util.diff.baseline_label", active))
        self.btn_diff_browse_b.setText(t("smc2_util.diff.btn_browse", active))
        self.btn_diff_compare.setText(t("smc2_util.diff.btn_compare", active))
        self.btn_diff_copy.setText(t("smc2_util.diff.btn_copy", active))
        self.diff_table.setHorizontalHeaderLabels(
            [
                t("smc2_util.diff.col_category", active),
                t("smc2_util.diff.col_item", active),
                t("smc2_util.diff.col_change", active),
                t("smc2_util.diff.col_details", active),
            ]
        )
        if self._diff_result is None:
            self.diff_summary_label.setText(t("smc2_util.diff.empty", active))
        else:
            self._populate_diff_views(active)

        if self._proj is None:
            self.overview_empty_label.setText(t("smc2_util.empty_no_file", active))
            self.pou_fallback_label.setText(t("smc2_util.empty_no_file", active))
            self.sim3d_empty_label.setText(t("smc2_util.empty_no_file", active))
            self.status_file_label.setText(t("smc2_util.empty_no_file", active))
        else:
            if not self._pous:
                self.pou_fallback_label.setText(t("smc2_util.empty_no_pous", active))
            if not self._sim3d.get("has_sim3d"):
                self.sim3d_empty_label.setText(t("smc2_util.empty_no_sim3d", active))
            self.status_file_label.setText(
                t("smc2_util.status_loaded", active, path=self._current_path.name if self._current_path else "")
            )

    # ------------------------------------------------------------------
    # Drag-and-drop
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:  # noqa: N802 - Qt override
        mime = event.mimeData()
        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile() and url.toLocalFile().lower().endswith(".smc2"):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:  # noqa: N802 - Qt override
        for url in event.mimeData().urls():
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".smc2"):
                self.load_archive(url.toLocalFile())
                event.acceptProposedAction()
                return
        event.ignore()

    # ------------------------------------------------------------------
    # Archive loading
    # ------------------------------------------------------------------
    def _on_open_clicked(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            t("smc2_util.btn_open"),
            str(self._current_path.parent) if self._current_path else "",
            "Sysmac Studio Projects (*.smc2);;All Files (*)",
        )
        if file_path:
            self.load_archive(file_path)

    def reload_archive(self) -> bool:
        if self._current_path is None:
            return False
        return self.load_archive(self._current_path)

    def load_archive(self, path: str | Path) -> bool:
        """Load a ``.smc2`` archive read-only and populate all tabs."""
        target = Path(path)
        try:
            proj = Project(target, skip_cad_payloads=True)
            metadata = proj.project_metadata()
            axes = proj.axes()
            try:
                gtable = proj.global_table()
                gvars = list(gtable.vars)
            except Smc2Error:
                gvars = []
            pous = proj.pous()
            hardware = inspect_hardware(proj)
            sim3d = inspect_sim3d(proj)
        except Exception as exc:  # noqa: BLE001 - display cleanly in GUI
            QMessageBox.critical(
                self,
                t("smc2_util.title"),
                t("smc2_util.err_open_failed", error=str(exc)),
            )
            return False

        self._proj = proj
        self._current_path = target
        self._metadata = metadata
        self._axes = axes
        self._globals = gvars
        self._pous = pous
        self._hardware = hardware
        self._sim3d = sim3d
        self._current_pou = None
        self._current_st_text = ""
        self._current_svg_text = ""

        self.btn_reload.setEnabled(True)
        self.btn_export_code.setEnabled(True)
        self.btn_contract_run.setEnabled(True)

        self._populate_overview()
        self._populate_topology()
        self._populate_pou_list()
        self._populate_sim3d()
        self._populate_nahmi_tab(target)
        self.run_contract_audit()
        self._diff_path_a = target
        self.diff_a_edit.setText(str(target))
        self.btn_diff_compare.setEnabled(self._diff_path_b is not None)

        ctrl = metadata.get("controller") or "—"
        ver = metadata.get("version") or ""
        fmts = ", ".join(metadata.get("var_formats", []) + metadata.get("ladder_formats", []))
        summary = f"{target.name}  |  {ctrl} {ver}".strip()
        if fmts:
            summary = f"{summary}  [{fmts}]"
        self.status_file_label.setText(summary)
        return True

    def _populate_overview(self) -> None:
        self.overview_empty_label.setVisible(self._proj is None)
        if self._proj is None or self._current_path is None:
            return
        self._meta_vals["project"].setText(self._current_path.name)
        self._meta_vals["controller"].setText(str(self._metadata.get("controller") or "—"))
        ver = str(self._metadata.get("version") or "—")
        var_fmts = "/".join(self._metadata.get("var_formats") or [])
        ld_fmts = "/".join(self._metadata.get("ladder_formats") or [])
        extra = " | ".join(x for x in (var_fmts, ld_fmts) if x)
        self._meta_vals["version"].setText(f"{ver} ({extra})" if extra else ver)
        self._meta_vals["axes"].setText(str(len(self._axes)))
        self._meta_vals["globals"].setText(str(len(self._globals)))
        self._meta_vals["pous"].setText(str(len(self._pous)))
        tasks_n = len(self._hardware.tasks) if self._hardware is not None else 0
        drives_n = len(self._hardware.drives) if self._hardware is not None else 0
        self._meta_vals["tasks"].setText(str(tasks_n))
        self._meta_vals["drives"].setText(str(drives_n))
        self._populate_tasks_table()
        self._populate_drives_table()
        self._populate_axes_table()
        self._populate_globals_table()

    def _populate_topology(self) -> None:
        hardware = self._hardware
        rack_units = hardware.rack_units if hardware is not None else []
        drives = hardware.drives if hardware is not None else []
        self.btn_topology_export_json.setEnabled(hardware is not None)
        self.btn_topology_export_markdown.setEnabled(hardware is not None)

        controller = (hardware.controller if hardware is not None else "") or str(
            self._metadata.get("controller") or ""
        )
        version = (hardware.version if hardware is not None else "") or str(
            self._metadata.get("version") or ""
        )
        tasks = len(hardware.tasks) if hardware is not None else 0
        axes = len(hardware.axes) if hardware is not None else len(self._axes)
        rack_count = len(rack_units)
        drive_count = len(drives)
        active = normalize_language(get_language())
        identity = t(
            "smc2_util.topology_identity",
            active,
            controller=controller or "—",
            version=version or "—",
            rack_units=rack_count,
            drives=drive_count,
            tasks=tasks,
            axes=axes,
        )
        self.topology_controller_label.setText(identity)

        rack_units = sorted(rack_units, key=lambda unit: (unit.rack_index, unit.slot_index))
        self.topology_rack_table.setRowCount(len(rack_units))
        for row, unit in enumerate(rack_units):
            values = (
                str(unit.rack_index) if unit.rack_index is not None else "—",
                str(unit.slot_index) if unit.slot_index is not None else "—",
                unit.unit_type or "—",
                unit.model or "—",
            )
            for column, value in enumerate(values):
                self.topology_rack_table.setItem(row, column, QTableWidgetItem(str(value)))

        self.topology_drives_table.setRowCount(len(drives))
        for row, drive in enumerate(drives):
            drive_type = drive.drive_type or drive.subtype or "—"
            if (drive.subtype or "").upper() == "NA" or "hmi_na" in (drive.name or "").lower():
                drive_type = f"{drive_type} [HMI]"
            model_family = (
                f"{drive.model} ({drive.family})"
                if drive.model and drive.family
                else drive.model or drive.family or "—"
            )
            firmware_ip = (
                f"{drive.firmware} ({drive.ip_address})"
                if drive.firmware and drive.ip_address
                else drive.firmware or drive.ip_address or "—"
            )
            values = (
                drive.node_address or "—",
                drive.name or "—",
                drive_type,
                model_family,
                firmware_ip,
                drive.motor_model or "—",
                str(drive.param_count) if drive.param_count is not None else "—",
            )
            for column, value in enumerate(values):
                self.topology_drives_table.setItem(row, column, QTableWidgetItem(str(value)))

    def _populate_tasks_table(self) -> None:
        tasks = self._hardware.tasks if self._hardware is not None else []
        self.tasks_table.setRowCount(len(tasks))
        for r, task in enumerate(tasks):
            period_s = f"{task.period_ms:g}" if task.period_ms is not None else "—"
            prio_s = str(task.priority) if task.priority is not None else "—"
            progs_s = ", ".join(p.get("program_name", "") for p in task.programs if p.get("program_name")) or "—"
            tip_bits: list[str] = []
            if task.timeout_ms is not None:
                tip_bits.append(f"Timeout: {task.timeout_ms:g} ms")
            if task.cycle_time_over_detection:
                tip_bits.append(f"Overrun: {task.cycle_time_over_detection}")
            if task.variable_access_time_ratio:
                tip_bits.append(f"VarRatio: {task.variable_access_time_ratio}")
            tip = " | ".join(tip_bits)
            for c, val in enumerate((task.name, period_s, prio_s, progs_s)):
                item = QTableWidgetItem(val)
                if tip:
                    item.setToolTip(tip)
                self.tasks_table.setItem(r, c, item)

    def _populate_drives_table(self) -> None:
        drives = self._hardware.drives if self._hardware is not None else []
        self.drives_table.setRowCount(len(drives))
        for r, drv in enumerate(drives):
            node_s = f"{drv.name} [#{drv.node_address}]" if drv.node_address else drv.name
            type_s = drv.drive_type or drv.subtype or "—"
            if (drv.subtype or "").upper() == "NA" or "hmi_na" in (drv.name or "").lower():
                type_s = f"{type_s} [HMI]"
            if drv.model and drv.family:
                model_s = f"{drv.model} ({drv.family})"
            else:
                model_s = drv.model or drv.family or "—"
            if drv.firmware and drv.ip_address:
                fw_s = f"{drv.firmware} ({drv.ip_address})"
            else:
                fw_s = drv.firmware or drv.ip_address or "—"
            tip_bits = [
                b
                for b in (
                    f"Subtype: {drv.subtype}" if drv.subtype else "",
                    f"Node: {drv.node_address}" if drv.node_address else "",
                    f"IP: {drv.ip_address}" if drv.ip_address else "",
                    f"Params: {drv.param_count}" if drv.param_count else "",
                    f"Motor: {drv.motor_model}" if drv.motor_model else "",
                )
                if b
            ]
            tip = " | ".join(tip_bits)
            for c, val in enumerate((node_s, type_s, model_s, fw_s)):
                item = QTableWidgetItem(val)
                if tip:
                    item.setToolTip(tip)
                self.drives_table.setItem(r, c, item)

    def _populate_axes_table(self) -> None:
        needle = self.axes_filter_edit.text().strip().lower()
        rows = [
            ax
            for ax in self._axes
            if not needle
            or needle in ax.name.lower()
            or needle in ax.axis_type.lower()
            or needle in ax.output_device.lower()
        ]
        self.axes_table.setRowCount(len(rows))
        for r, ax in enumerate(rows):
            name_text = f"{ax.name} (#{ax.axis_number})" if ax.axis_number >= 0 else ax.name
            type_text = ax.axis_type or "—"
            if ax.output_device:
                type_text = f"{type_text} / {ax.output_device}"
            unit_text = ax.unit or "—"
            if ax.pulses_per_rev or ax.travel_per_rev:
                unit_text = f"{unit_text} ({ax.pulses_per_rev or '—'} ppr / {ax.travel_per_rev or '—'})"
            dyn_text = (
                f"v={ax.max_velocity or '—'} | j={ax.max_jog_velocity or '—'} | "
                f"a={ax.max_accel or '—'} | d={ax.max_decel or '—'}"
            )
            torque_text = f"{ax.max_torque_pos or '—'} / {ax.max_torque_neg or '—'}"
            unit_sfx = f" {ax.unit}" if ax.unit else ""
            limits_text = f"{ax.soft_limit_neg or '—'}..{ax.soft_limit_pos or '—'}{unit_sfx} ({ax.soft_limit_mode or '—'})"
            homing_text = f"{ax.homing_mode or '—'} @ {ax.homing_velocity or '—'}"
            enc_text = f"{ax.encoder_type or '—'} / {ax.count_mode or '—'}"
            for c, val in enumerate(
                (name_text, type_text, unit_text, dyn_text, torque_text, limits_text, homing_text, enc_text)
            ):
                self.axes_table.setItem(r, c, QTableWidgetItem(val))

    def _populate_globals_table(self) -> None:
        needle = self.globals_filter_edit.text().strip().lower()
        rows = [
            var
            for var in self._globals
            if not needle
            or needle in var.name.lower()
            or needle in var.data_type.lower()
            or needle in var.comment.lower()
        ]
        self.globals_table.setRowCount(len(rows))
        for r, var in enumerate(rows):
            self.globals_table.setItem(r, 0, QTableWidgetItem(var.name))
            self.globals_table.setItem(r, 1, QTableWidgetItem(var.data_type))
            scope = var.group or ("System" if var.is_system else "Global")
            if var.publication:
                scope = f"{scope} / {var.publication}"
            self.globals_table.setItem(r, 2, QTableWidgetItem(scope))
            self.globals_table.setItem(r, 3, QTableWidgetItem(var.comment))

    # ------------------------------------------------------------------
    # POU viewer
    # ------------------------------------------------------------------
    def _populate_pou_list(self) -> None:
        self.pou_list.clear()
        self._current_pou = None
        self.ladder_view.clear_svg()
        self.st_editor.clear()
        if not self._pous:
            self.pou_fallback_label.setText(t("smc2_util.empty_no_pous"))
            self.pou_stack.setCurrentIndex(0)
            return
        for pou in self._pous:
            badge = _pou_badge(pou)
            kind = _pou_short_kind(pou.subtype)
            item = QListWidgetItem(f"[{badge}] {pou.name}  ({kind})")
            item.setData(Qt.ItemDataRole.UserRole, pou.name)
            self.pou_list.addItem(item)
        self.pou_list.setCurrentRow(0)

    def _on_pou_selected(self, row: int) -> None:
        if self._proj is None or row < 0 or row >= len(self._pous):
            self.pou_stack.setCurrentIndex(0)
            return
        pou = self._pous[row]
        self._current_pou = pou
        badge = _pou_badge(pou)
        if badge == "ST":
            self._show_st_pou(pou)
        elif badge == "LD":
            self._show_ld_pou(pou)
        else:
            self.pou_fallback_label.setText(f"{pou.name} ({pou.subtype}) — unsupported body format.")
            self.pou_stack.setCurrentIndex(0)

    def _show_st_pou(self, pou: PouInfo) -> None:
        assert self._proj is not None
        try:
            _p, body = op_export_st(self._proj, pou.name)
        except Exception as exc:  # noqa: BLE001 - display cleanly in viewer
            self.pou_fallback_label.setText(str(exc))
            self.pou_stack.setCurrentIndex(0)
            return
        self._current_st_text = body
        self.st_title_label.setText(f"{pou.name} [ST]")
        self.st_editor.setPlainText(body)
        self.pou_stack.setCurrentIndex(1)

    def _show_ld_pou(self, pou: PouInfo) -> None:
        sections = [
            sec_name or "Section0"
            for _ep, sub, sec_name in pou.body_entries
            if sub.strip().lower() in ("ladder", "ld")
        ]
        if not sections:
            self.pou_fallback_label.setText(f"{pou.name} — no Ladder sections found.")
            self.pou_stack.setCurrentIndex(0)
            return
        self.ld_section_combo.blockSignals(True)
        self.ld_section_combo.clear()
        for sec in sections:
            self.ld_section_combo.addItem(sec, sec)
        self.ld_section_combo.blockSignals(False)
        self.ld_section_combo.setEnabled(len(sections) > 1)
        self._render_ld_section(pou.name, sections[0])

    def _on_ld_section_changed(self) -> None:
        if self._current_pou is None:
            return
        sec = str(self.ld_section_combo.currentData() or "")
        if sec:
            self._render_ld_section(self._current_pou.name, sec)

    def _render_ld_section(self, pou_name: str, section: str) -> None:
        assert self._proj is not None
        try:
            _p, _s, svg = op_export_ld_svg(self._proj, pou_name, section=section)
        except Exception as exc:  # noqa: BLE001 - display cleanly in viewer
            self._current_svg_text = ""
            self.ladder_view.clear_svg()
            self.pou_fallback_label.setText(str(exc))
            self.pou_stack.setCurrentIndex(0)
            return
        self._current_svg_text = svg
        if not self.ladder_view.load_svg(svg):
            self.pou_fallback_label.setText(f"{pou_name} / {section} — invalid SVG output.")
            self.pou_stack.setCurrentIndex(0)
            return
        self.pou_stack.setCurrentIndex(2)
        self.ladder_view.request_initial_fit()

    def _on_tab_changed(self, index: int) -> None:
        if index == 2 and self.pou_stack.currentIndex() == 2 and self.ladder_view._pending_initial_fit:
            QTimer.singleShot(0, self.ladder_view.fit_width)

    def _on_copy_st_clicked(self) -> None:
        if not self._current_st_text:
            return
        QApplication.clipboard().setText(self._current_st_text)
        name = self._current_pou.name if self._current_pou else ""
        self.status_file_label.setText(t("smc2_util.status_copied_st", name=name))

    def _on_save_svg_clicked(self) -> None:
        if not self._current_svg_text:
            return
        default_name = "ladder.svg"
        if self._current_pou is not None:
            sec = str(self.ld_section_combo.currentData() or "Section0")
            default_name = f"{self._current_pou.name}__{sec}.svg"
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("smc2_util.btn_save_svg"),
            default_name,
            "SVG Images (*.svg);;All Files (*)",
        )
        if not path:
            return
        Path(path).write_text(self._current_svg_text, encoding="utf-8")
        self.status_file_label.setText(t("smc2_util.status_saved_svg", path=Path(path).name))

    def _export_topology_json(self) -> None:
        if self._hardware is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("smc2_util.topology_export_json"),
            "hardware-topology.json",
            "JSON Files (*.json);;All Files (*)",
        )
        if not path:
            return
        try:
            Path(path).write_text(hardware_summary_to_json(self._hardware), encoding="utf-8")
            self.status_file_label.setText(t("smc2_util.topology_exported", path=Path(path).name))
        except Exception as exc:  # noqa: BLE001 - surface cleanly in GUI
            self.status_file_label.setText(t("smc2_util.topology_export_error", error=str(exc)))

    def _export_topology_markdown(self) -> None:
        if self._hardware is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            t("smc2_util.topology_export_markdown"),
            "hardware-topology.md",
            "Markdown Files (*.md);;All Files (*)",
        )
        if not path:
            return
        try:
            Path(path).write_text(hardware_summary_to_markdown(self._hardware), encoding="utf-8")
            self.status_file_label.setText(t("smc2_util.topology_exported", path=Path(path).name))
        except Exception as exc:  # noqa: BLE001 - surface cleanly in GUI
            self.status_file_label.setText(t("smc2_util.topology_export_error", error=str(exc)))

    # ------------------------------------------------------------------
    # Export code bundle
    # ------------------------------------------------------------------
    def _on_export_code_clicked(self) -> None:
        out_dir = QFileDialog.getExistingDirectory(self, t("smc2_util.btn_export_code"))
        if out_dir:
            self.export_code_bundle(out_dir)

    def export_code_bundle(self, out_dir: str | Path) -> bool:
        if self._proj is None:
            return False
        target = Path(out_dir)
        try:
            op_export_code(self._proj, target, force=True)
        except Exception as exc:  # noqa: BLE001 - surface cleanly in GUI
            QMessageBox.critical(
                self,
                t("smc2_util.title"),
                t("smc2_util.err_export_failed", error=str(exc)),
            )
            return False
        self.status_file_label.setText(t("smc2_util.status_exported_code", path=str(target)))
        return True

    # ------------------------------------------------------------------
    # 3D Simulation (read-only metadata)
    # ------------------------------------------------------------------
    def _populate_sim3d(self) -> None:
        has_sim3d = bool(self._sim3d.get("has_sim3d"))
        models = list(self._sim3d.get("models") or [])
        cad_count = int(self._sim3d.get("cad_entry_count") or 0)
        cad_bytes = int(self._sim3d.get("cad_uncompressed_bytes") or 0)
        has_hulobj = bool(self._sim3d.get("has_hulobj"))

        self._sim3d_vals["models"].setText(str(len(models)))
        self._sim3d_vals["cad_entries"].setText(f"{cad_count} ({_format_size_mb(cad_bytes)})")
        self._sim3d_vals["hulobj"].setText("Yes" if has_hulobj else "No")

        self.sim3d_empty_label.setVisible(not has_sim3d)
        self.sim3d_table.setVisible(bool(models))
        if not has_sim3d:
            self.sim3d_empty_label.setText(t("smc2_util.empty_no_sim3d"))
            self.sim3d_table.setRowCount(0)
            return

        self.sim3d_table.setRowCount(len(models))
        for r, model in enumerate(models):
            self.sim3d_table.setItem(r, 0, QTableWidgetItem(str(model.get("name") or "")))
            self.sim3d_table.setItem(r, 1, QTableWidgetItem(str(model.get("mecha_type") or "")))
            parts = ", ".join(str(p) for p in (model.get("cad_parts") or []))
            self.sim3d_table.setItem(r, 2, QTableWidgetItem(parts or "—"))

            move_dirs = model.get("move_directions") or []
            rot_axes = model.get("rotate_axes") or []
            props = model.get("properties") or {}
            joint_count = props.get("JointCount")
            motion_bits: list[str] = []
            if move_dirs:
                motion_bits.append(f"Linear: {len(move_dirs)}")
            if rot_axes:
                motion_bits.append(f"Rotary: {len(rot_axes)}")
            if joint_count:
                motion_bits.append(f"Joints: {joint_count}")
            self.sim3d_table.setItem(r, 3, QTableWidgetItem(", ".join(motion_bits) or "—"))

            hull_badge = "has .hulobj" if (model.get("has_multiple_hulls") or has_hulobj) else "—"
            self.sim3d_table.setItem(r, 4, QTableWidgetItem(hull_badge))

    # ------------------------------------------------------------------
    # Tag Contract Audit (S11b)
    # ------------------------------------------------------------------
    def _on_contract_params_changed(self) -> None:
        if self._proj is not None:
            self.run_contract_audit()

    def _on_contract_config_browse(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select SoftHMI config.json",
            str(self._current_path.parent) if self._current_path else "",
            "JSON Config (*.json);;All Files (*)",
        )
        if not file_path:
            return
        self.set_contract_config(Path(file_path))

    def set_contract_config(self, config_path: Path | None) -> None:
        """Set or clear the optional ``config.json`` override path and re-run audit."""
        self._contract_config_path = Path(config_path) if config_path is not None else None
        self.contract_config_edit.setText(str(self._contract_config_path) if self._contract_config_path else "")
        self.btn_contract_clear.setEnabled(self._contract_config_path is not None)
        if self._proj is not None:
            self.run_contract_audit()

    def _on_contract_config_clear(self) -> None:
        self.set_contract_config(None)

    def run_contract_audit(self) -> dict[str, Any] | None:
        """Run ``check_contract`` on the loaded archive and refresh the Contract tab."""
        if self._proj is None:
            return None
        profile = self.contract_profile_combo.currentData()
        profile_arg = str(profile) if profile else None
        try:
            report = check_contract(
                self._proj,
                profile=profile_arg,
                config_path=self._contract_config_path,
            )
        except Exception as exc:  # noqa: BLE001 - surface cleanly in GUI
            self._contract_report = None
            self.btn_contract_copy.setEnabled(False)
            self.contract_table.setRowCount(0)
            self.contract_table.setVisible(False)
            self.contract_empty_label.setVisible(True)
            self.contract_summary_label.setText(t("smc2_util.contract.err_failed", error=str(exc)))
            return None

        self._contract_report = report
        self.btn_contract_copy.setEnabled(True)
        self.contract_empty_label.setVisible(False)
        self.contract_table.setVisible(True)
        self._update_contract_summary()
        self._populate_contract_table()
        return report

    def _update_contract_summary(self, lang: str | None = None) -> None:
        if self._contract_report is None:
            return
        active = normalize_language(lang if lang is not None else get_language())
        rep = self._contract_report
        badge = "PASS" if rep.get("ok") else "FAIL"
        pub_s = t("smc2_util.contract.summary_published", active, count=len(rep.get("published") or []))
        unpub_s = t("smc2_util.contract.summary_unpublished", active, count=len(rep.get("unpublished") or []))
        loc_s = t("smc2_util.contract.summary_local", active, count=len(rep.get("local_only") or []))
        miss_s = t("smc2_util.contract.summary_missing", active, count=len(rep.get("missing") or []))
        self.contract_summary_label.setText(
            f"[{badge}] {rep.get('profile', '')}  —  {pub_s} | {unpub_s} | {loc_s} | {miss_s}"
        )

    def _populate_contract_table(self) -> None:
        if self._contract_report is None:
            self.contract_table.setRowCount(0)
            return
        needle = self.contract_filter_edit.text().strip().lower()
        status_req = str(self.contract_status_filter.currentData() or "")
        entries = list(self._contract_report.get("entries") or [])
        filtered = [
            e
            for e in entries
            if (not status_req or e.get("status") == status_req)
            and (
                not needle
                or needle in str(e.get("logical_key", "")).lower()
                or needle in str(e.get("expected_tag", "")).lower()
                or needle in str(e.get("actual_tag", "")).lower()
            )
        ]

        active = normalize_language(get_language())
        colors = {
            "published": QColor(46, 125, 50, 70),
            "unpublished": QColor(237, 108, 2, 70),
            "local_only": QColor(211, 158, 0, 70),
            "missing": QColor(198, 40, 40, 70),
        }
        status_labels = {
            "published": t("smc2_util.contract.status_published", active),
            "unpublished": t("smc2_util.contract.status_unpublished", active),
            "local_only": t("smc2_util.contract.status_local_only", active),
            "missing": t("smc2_util.contract.status_missing", active),
        }

        self.contract_table.setRowCount(len(filtered))
        for r, entry in enumerate(filtered):
            status_code = str(entry.get("status") or "")
            vals = [
                str(entry.get("logical_key") or ""),
                str(entry.get("expected_tag") or ""),
                "—",
                str(entry.get("data_type") or "—"),
                str(entry.get("publication") or "—"),
                status_labels.get(status_code, status_code),
            ]
            bg = colors.get(status_code)
            for c, val in enumerate(vals):
                item = QTableWidgetItem(val)
                if bg is not None:
                    item.setBackground(bg)
                self.contract_table.setItem(r, c, item)

    def _on_copy_contract_clicked(self) -> None:
        if self._contract_report is None:
            return
        QApplication.clipboard().setText(format_contract_report(self._contract_report))
        self.status_file_label.setText(t("smc2_util.contract.status_copied"))

    # ------------------------------------------------------------------
    # Semantic Diff (S11b)
    # ------------------------------------------------------------------
    def _on_diff_browse_a(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Archive A (.smc2)",
            str(self._diff_path_a.parent) if self._diff_path_a else "",
            "Sysmac Studio Projects (*.smc2);;All Files (*)",
        )
        if not file_path:
            return
        self._diff_path_a = Path(file_path)
        self.diff_a_edit.setText(str(self._diff_path_a))
        self.btn_diff_compare.setEnabled(self._diff_path_b is not None)

    def _on_diff_browse_b(self) -> None:
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            t("smc2_util.diff.btn_browse"),
            str(self._diff_path_a.parent) if self._diff_path_a else "",
            "Sysmac Studio Projects (*.smc2);;All Files (*)",
        )
        if not file_path:
            return
        self._diff_path_b = Path(file_path)
        self.diff_b_edit.setText(str(self._diff_path_b))
        self.btn_diff_compare.setEnabled(self._diff_path_a is not None)

    def run_semantic_diff(
        self,
        path_b: str | Path | None = None,
        *,
        path_a: str | Path | None = None,
    ) -> dict[str, Any] | None:
        """Compare Archive A against Archive B using ``skip_cad_payloads=True``."""
        target_a = Path(path_a) if path_a is not None else self._diff_path_a
        target_b = Path(path_b) if path_b is not None else self._diff_path_b
        if target_a is None or target_b is None:
            return None
        try:
            proj_a = (
                self._proj
                if self._proj is not None and self._current_path == target_a
                else Project(target_a, skip_cad_payloads=True)
            )
            proj_b = Project(target_b, skip_cad_payloads=True)
            diff = semantic_diff(proj_a, proj_b)
        except Exception as exc:  # noqa: BLE001 - surface cleanly in GUI
            self._diff_result = None
            self.btn_diff_copy.setEnabled(False)
            self.diff_table.setRowCount(0)
            self.diff_details_edit.clear()
            err_msg = t("smc2_util.diff.err_failed", error=str(exc))
            self.diff_summary_label.setText(err_msg)
            QMessageBox.critical(self, t("smc2_util.title"), err_msg)
            return None

        self._diff_path_a = target_a
        self._diff_path_b = target_b
        self.diff_a_edit.setText(str(target_a))
        self.diff_b_edit.setText(str(target_b))
        self._diff_result = diff
        self.btn_diff_copy.setEnabled(True)
        self.btn_diff_compare.setEnabled(True)
        self._populate_diff_views()
        return diff

    def _populate_diff_views(self, lang: str | None = None) -> None:
        if self._diff_result is None:
            return
        active = normalize_language(lang if lang is not None else get_language())
        diff = self._diff_result
        self.diff_details_edit.setPlainText(format_semantic_diff(diff))

        if not diff.get("has_changes"):
            self.diff_summary_label.setText(t("smc2_util.diff.no_changes", active))
            self.diff_table.setRowCount(0)
            return

        lbl_add = t("smc2_util.diff.change_added", active)
        lbl_rem = t("smc2_util.diff.change_removed", active)
        lbl_chg = t("smc2_util.diff.change_changed", active)
        bg_add = QColor(46, 125, 50, 70)
        bg_rem = QColor(198, 40, 40, 70)
        bg_chg = QColor(237, 108, 2, 70)

        rows: list[tuple[str, str, str, str, QColor]] = []
        ctrl = diff.get("controller")
        if ctrl:
            rows.append(("Controller", "Model", lbl_chg, f"{ctrl['before']} -> {ctrl['after']}", bg_chg))

        def _collect_var_sec(cat: str, sec: dict[str, Any]) -> None:
            for name in sec.get("added") or []:
                rows.append((cat, str(name), lbl_add, "", bg_add))
            for name in sec.get("removed") or []:
                rows.append((cat, str(name), lbl_rem, "", bg_rem))
            for item in sec.get("changed") or []:
                details = ", ".join(f"{k}: {v['before']} -> {v['after']}" for k, v in item["changes"].items())
                rows.append((cat, str(item["name"]), lbl_chg, details, bg_chg))

        g_sec = diff["variables"]["global"]
        _collect_var_sec("Global", g_sec)
        local_added = local_removed = local_changed = 0
        for pou_name, l_sec in diff["variables"]["local"].items():
            _collect_var_sec(f"Local ({pou_name})", l_sec)
            local_added += len(l_sec.get("added") or [])
            local_removed += len(l_sec.get("removed") or [])
            local_changed += len(l_sec.get("changed") or [])

        st_sec = diff["st_pous"]
        for name in st_sec.get("added") or []:
            rows.append(("ST POU", str(name), lbl_add, "", bg_add))
        for name in st_sec.get("removed") or []:
            rows.append(("ST POU", str(name), lbl_rem, "", bg_rem))
        for item in st_sec.get("changed") or []:
            rows.append(("ST POU", str(item["pou"]), lbl_chg, f"{len(item['unified_diff'])} diff lines", bg_chg))

        ld_sec = diff["ld_sections"]
        for name in ld_sec.get("added") or []:
            rows.append(("LD Section", str(name), lbl_add, "", bg_add))
        for name in ld_sec.get("removed") or []:
            rows.append(("LD Section", str(name), lbl_rem, "", bg_rem))
        for item in ld_sec.get("changed") or []:
            rows.append(
                (
                    "LD Section",
                    f"{item['pou']}/{item['section']}",
                    lbl_chg,
                    f"rungs: {item['rungs_before']} -> {item['rungs_after']}",
                    bg_chg,
                )
            )

        ax_sec = diff["axes"]
        for name in ax_sec.get("added") or []:
            rows.append(("Axis", str(name), lbl_add, "", bg_add))
        for name in ax_sec.get("removed") or []:
            rows.append(("Axis", str(name), lbl_rem, "", bg_rem))
        for item in ax_sec.get("changed") or []:
            details = ", ".join(f"{k}: {v['before']} -> {v['after']}" for k, v in item["changes"].items())
            rows.append(("Axis", str(item["name"]), lbl_chg, details, bg_chg))

        self.diff_table.setRowCount(len(rows))
        for r, (cat, item_name, change_lbl, details, bg) in enumerate(rows):
            for c, val in enumerate((cat, item_name, change_lbl, details)):
                cell = QTableWidgetItem(val)
                cell.setBackground(bg)
                self.diff_table.setItem(r, c, cell)

        g_tot = len(g_sec["added"]) + len(g_sec["removed"]) + len(g_sec["changed"])
        l_tot = local_added + local_removed + local_changed
        st_tot = len(st_sec["added"]) + len(st_sec["removed"]) + len(st_sec["changed"])
        ld_tot = len(ld_sec["added"]) + len(ld_sec["removed"]) + len(ld_sec["changed"])
        ax_tot = len(ax_sec["added"]) + len(ax_sec["removed"]) + len(ax_sec["changed"])
        self.diff_summary_label.setText(
            f"Changes: {len(rows)}  —  Globals: {g_tot} | Locals: {l_tot} | "
            f"Axes: {ax_tot} | ST POUs: {st_tot} | LD Sections: {ld_tot}"
        )

    def _on_copy_diff_clicked(self) -> None:
        if self._diff_result is None:
            return
        QApplication.clipboard().setText(format_semantic_diff(self._diff_result))
        self.status_file_label.setText(t("smc2_util.diff.status_copied"))
