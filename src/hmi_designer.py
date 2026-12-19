"""User-friendly in-app HMI Designer Studio for SoftHMI.

Allows operators and instructors to customize themes, touchscreen sizing,
panel visibility, 2x2 card order, friendly widget labels, and custom PLC-bound
widgets without editing XML or Python code, while keeping Qt Designer one click
away for advanced layout work.
"""

from __future__ import annotations

import copy
import uuid
from typing import Any

from PySide6.QtCore import Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config_manager import DEFAULT_CARD_ORDER, DEFAULT_UI_CUSTOMIZATION
from i18n import LANGUAGE_NAMES, normalize_language, t
from plc_transport import BACKEND_LABELS, DEFAULT_BACKEND, VALID_BACKENDS
from user_roles import is_pin_hashed

HMI_THEMES: dict[str, dict[str, str]] = {
    "Dark Slate (Default)": {},
    "Omron NA-Soft Blue": {
        "win_bg": "#0b1526",
        "card_bg": "#122138",
        "frame_bg": "#0f1c30",
        "input_bg": "#08101d",
        "border": "#28446e",
        "text": "#e6f0ff",
        "title": "#7dd3fc",
        "tab_sel": "#173154",
    },
    "High-Contrast Light": {
        "win_bg": "#f1f5f9",
        "card_bg": "#ffffff",
        "frame_bg": "#e2e8f0",
        "input_bg": "#ffffff",
        "border": "#94a3b8",
        "text": "#0f172a",
        "title": "#1d4ed8",
        "tab_sel": "#ffffff",
    },
    "Control Room Amber": {
        "win_bg": "#14110c",
        "card_bg": "#1f1a12",
        "frame_bg": "#19150e",
        "input_bg": "#0e0b07",
        "border": "#4a3c24",
        "text": "#fef3c7",
        "title": "#fbbf24",
        "tab_sel": "#2c2418",
    },
}

CARD_DISPLAY_NAMES: dict[str, str] = {
    "grp_axis_power": "Axis Power & Safety Interlocks",
    "grp_jog_control": "Manual Jog (MC_MoveJog)",
    "grp_move_relative": "Relative Move (MC_MoveRelative)",
    "grp_motion_status": "Live Axis Status & Pilot Lamps",
}

# Friendly labels that can be safely renamed without touching Qt objectName
CUSTOMIZABLE_LABELS: list[tuple[str, str]] = [
    ("grp_axis_power", "Group: Axis Power"),
    ("grp_jog_control", "Group: Manual Jog"),
    ("grp_move_relative", "Group: Relative Move"),
    ("grp_motion_status", "Group: Live Axis Status"),
    ("btn_home", "Button: Home Axis"),
    ("btn_reset", "Button: Reset Fault"),
    ("btn_stop", "Button: Stop"),
    ("btn_jog_rev", "Button: Jog Reverse"),
    ("btn_jog_fwd", "Button: Jog Forward"),
    ("btn_move_rel", "Button: Execute Move"),
    ("grp_custom_widgets", "Panel: Custom Station Controls"),
]

CUSTOM_WIDGET_TYPES: tuple[str, ...] = (
    "Pilot Lamp",
    "Toggle Button",
    "Momentary Button",
    "Numeric Readout",
)
LAMP_COLORS: tuple[str, ...] = ("green", "blue", "amber", "red")


def generate_theme_qss(
    base_qss: str,
    theme_name: str,
    font_size: int = 13,
    touch_mode: bool = False,
) -> str:
    """Build final QSS combining base styles, theme palette, font size, and touch sizing."""
    chunks: list[str] = [base_qss]
    font_px = max(11, min(18, int(font_size)))

    palette = HMI_THEMES.get(theme_name, {})
    if palette:
        win_bg = palette["win_bg"]
        card_bg = palette["card_bg"]
        frame_bg = palette["frame_bg"]
        input_bg = palette["input_bg"]
        border = palette["border"]
        text = palette["text"]
        title = palette["title"]
        tab_sel = palette["tab_sel"]

        chunks.append(
            f"""
            /* Theme Override: {theme_name} */
            QMainWindow, QWidget {{
                background-color: {win_bg};
                color: {text};
                font-size: {font_px}px;
            }}
            QLabel, QCheckBox {{
                background-color: transparent;
            }}
            QFrame#frame_header, QGroupBox {{
                background-color: {card_bg};
                border-color: {border};
                color: {text};
            }}
            QGroupBox::title {{
                background-color: {card_bg};
                color: {title};
            }}
            QFrame#frame_units, QFrame#frame_axis_bar, QTabWidget::pane, QStatusBar {{
                background-color: {frame_bg};
                border-color: {border};
                color: {text};
            }}
            QLabel#lbl_app_title {{
                color: {title};
            }}
            QTabBar::tab {{
                background-color: {card_bg};
                border-color: {border};
                color: {text};
            }}
            QTabBar::tab:selected {{
                background-color: {tab_sel};
                border-color: {title};
                color: {text};
            }}
            QLineEdit, QDoubleSpinBox, QComboBox, QSpinBox, QTableWidget {{
                background-color: {input_bg};
                color: {text};
                border-color: {border};
            }}
            """
        )
    elif font_px != 13:
        chunks.append(f"QMainWindow, QWidget {{ font-size: {font_px}px; }}")

    if theme_name == "High-Contrast Light":
        chunks.append(
            """
            QPushButton {
                background-color: #e2e8f0;
                color: #0f172a;
                border-color: #94a3b8;
            }
            QPushButton:hover {
                background-color: #cbd5e1;
            }
            QPushButton#btn_connect, QPushButton#btn_home,
            QPushButton#btn_jog_fwd, QPushButton#btn_jog_rev {
                color: #ffffff;
            }
            QPushButton#btn_move_rel, QPushButton#btn_stop, QPushButton#btn_reset {
                color: #ffffff;
            }
            QLabel#lbl_scale_hint, QLabel#lbl_axis_summary {
                color: #475569;
            }
            QHeaderView::section {
                background-color: #e2e8f0;
                color: #1e293b;
            }
            """
        )

    if touch_mode:
        chunks.append(
            """
            /* Touchscreen Ergonomics */
            QPushButton {
                min-height: 46px;
                padding: 10px 16px;
            }
            QPushButton#btn_jog_fwd, QPushButton#btn_jog_rev {
                min-height: 68px;
            }
            QLineEdit, QDoubleSpinBox, QComboBox, QSpinBox {
                min-height: 36px;
                padding: 6px 10px;
            }
            QTabBar::tab {
                padding: 12px 24px;
            }
            """
        )

    return "\n".join(chunks)


class HmiDesignerDialog(QDialog):
    """No-code HMI Studio dialog for themes, layout, labels, and custom PLC widgets."""

    customization_applied = Signal(dict)
    reset_requested = Signal()
    open_qt_designer_requested = Signal()
    export_setup_requested = Signal()
    import_setup_requested = Signal()

    def __init__(
        self,
        current_cfg: dict[str, Any],
        default_labels: dict[str, str],
        lock_pin: str = "1234",
        engineer_pin: str = "0000",
        language: str = "en",
        connection_backend: str = DEFAULT_BACKEND,
        is_connected: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.designer.title"))
        self.setMinimumSize(760, 560)
        self._cfg = copy.deepcopy(current_cfg)
        self._default_labels = dict(default_labels)
        self._lock_pin = str(lock_pin or "1234")
        self._engineer_pin = str(engineer_pin or "0000")
        self._language = normalize_language(language)
        clean_backend = str(connection_backend or DEFAULT_BACKEND).strip().lower()
        self._connection_backend = clean_backend if clean_backend in VALID_BACKENDS else DEFAULT_BACKEND
        self._is_connected = bool(is_connected)

        self._build_ui()
        self._load_values(self._cfg)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        self.tabs = QTabWidget(self)
        root.addWidget(self.tabs)

        # --- Tab 1: Appearance & Panels ---
        tab_app = QWidget()
        app_lay = QVBoxLayout(tab_app)

        grp_theme = QGroupBox("Branding, Theme & Ergonomics")
        form_theme = QFormLayout(grp_theme)
        self.line_station_title = QLineEdit()
        self.cbo_theme = QComboBox()
        self.cbo_theme.addItems(list(HMI_THEMES.keys()))
        self.cbo_language = QComboBox()
        for code, name in LANGUAGE_NAMES.items():
            self.cbo_language.addItem(name, code)
        lang_idx = self.cbo_language.findData(self._language)
        if lang_idx >= 0:
            self.cbo_language.setCurrentIndex(lang_idx)
        self.cbo_connection_backend = QComboBox()
        for b_key in VALID_BACKENDS:
            self.cbo_connection_backend.addItem(BACKEND_LABELS.get(b_key, b_key), b_key)
        b_idx = self.cbo_connection_backend.findData(self._connection_backend)
        if b_idx >= 0:
            self.cbo_connection_backend.setCurrentIndex(b_idx)
        self.cbo_connection_backend.setEnabled(not self._is_connected)
        self.cbo_connection_backend.setToolTip(t("dlg.designer.conn_backend_tip", lang=self._language))
        self.spin_font_size = QSpinBox()
        self.spin_font_size.setRange(11, 18)
        self.spin_font_size.setSuffix(" px")
        self.chk_touch_mode = QCheckBox("Touchscreen Mode (larger buttons & inputs)")
        self.txt_lock_pin = QLineEdit("" if is_pin_hashed(self._lock_pin) else self._lock_pin)
        self.txt_lock_pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_lock_pin.setPlaceholderText(
            "Leave blank to keep current PIN" if is_pin_hashed(self._lock_pin) else "Default: 1234"
        )
        self.txt_engineer_pin = QLineEdit("" if is_pin_hashed(self._engineer_pin) else self._engineer_pin)
        self.txt_engineer_pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.txt_engineer_pin.setPlaceholderText(
            "Leave blank to keep current PIN" if is_pin_hashed(self._engineer_pin) else "Default: 0000"
        )

        form_theme.addRow("Station Title:", self.line_station_title)
        form_theme.addRow("Color Theme:", self.cbo_theme)
        form_theme.addRow("Language / Idioma:", self.cbo_language)
        form_theme.addRow(t("dlg.designer.conn_backend", lang=self._language), self.cbo_connection_backend)
        form_theme.addRow("Base Font Size:", self.spin_font_size)
        form_theme.addRow("Instructor Lock PIN:", self.txt_lock_pin)
        form_theme.addRow("Engineer PIN:", self.txt_engineer_pin)
        form_theme.addRow("", self.chk_touch_mode)
        app_lay.addWidget(grp_theme)

        grp_vis = QGroupBox("Visible HMI Panels & Controls")
        vis_lay = QVBoxLayout(grp_vis)
        self.chk_show_hw_mimic = QCheckBox("Show PLC / EtherCAT / G5 Hardware Status Mimic")
        self.chk_show_motor_gauge = QCheckBox("Show Animated Servo Motor Rotor Gauge")
        self.chk_show_mc_interlocks = QCheckBox("Show Section0 Master Control & StartPG Buttons")
        self.chk_show_advanced_profile = QCheckBox("Show Acceleration / Deceleration / Jerk Inputs")
        self.chk_show_csv_bar = QCheckBox("Show CSV Telemetry Recorder Toolbar (Tab 2)")
        for chk in (
            self.chk_show_hw_mimic,
            self.chk_show_motor_gauge,
            self.chk_show_mc_interlocks,
            self.chk_show_advanced_profile,
            self.chk_show_csv_bar,
        ):
            vis_lay.addWidget(chk)
        app_lay.addWidget(grp_vis)
        app_lay.addStretch(1)
        self.tabs.addTab(tab_app, "Appearance & Panels")

        # --- Tab 2: Labels & Layout ---
        tab_lay = QWidget()
        lay_vbox = QVBoxLayout(tab_lay)

        grp_order = QGroupBox("Motion Tab 2×2 Card Order (Top-Left → Bottom-Right)")
        order_hbox = QHBoxLayout(grp_order)
        self.list_card_order = QListWidget()
        self.list_card_order.setMaximumHeight(110)
        order_btns = QVBoxLayout()
        self.btn_card_up = QPushButton("Move Up")
        self.btn_card_down = QPushButton("Move Down")
        order_btns.addWidget(self.btn_card_up)
        order_btns.addWidget(self.btn_card_down)
        order_btns.addStretch(1)
        order_hbox.addWidget(self.list_card_order, 1)
        order_hbox.addLayout(order_btns)
        lay_vbox.addWidget(grp_order)

        grp_labels = QGroupBox("Friendly Button & Group Labels (Leave blank for default)")
        lbl_vbox = QVBoxLayout(grp_labels)
        self.tbl_labels = QTableWidget(len(CUSTOMIZABLE_LABELS), 3)
        self.tbl_labels.setHorizontalHeaderLabels(["Element", "Default Text", "Custom Text"])
        self.tbl_labels.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_labels.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tbl_labels.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        lbl_vbox.addWidget(self.tbl_labels)
        lay_vbox.addWidget(grp_labels, 1)
        self.tabs.addTab(tab_lay, "Labels & Layout")

        # --- Tab 3: Custom PLC Widgets ---
        tab_cw = QWidget()
        cw_vbox = QVBoxLayout(tab_cw)

        grp_add_cw = QGroupBox("Add Custom PLC-Bound Widget (Appears on Motion Tab)")
        cw_form = QFormLayout(grp_add_cw)
        self.cbo_cw_type = QComboBox()
        self.cbo_cw_type.addItems(list(CUSTOM_WIDGET_TYPES))
        self.line_cw_label = QLineEdit()
        self.line_cw_label.setPlaceholderText("e.g. Conveyor Ready")
        self.line_cw_tag = QLineEdit()
        self.line_cw_tag.setPlaceholderText("e.g. HMI_Custom_ConveyorReady")
        self.cbo_cw_color = QComboBox()
        self.cbo_cw_color.addItems(list(LAMP_COLORS))
        self.line_cw_unit = QLineEdit()
        self.line_cw_unit.setPlaceholderText("Optional unit for Numeric Readout (e.g. °C)")
        self.btn_cw_add = QPushButton("Add Widget")
        self.btn_cw_remove = QPushButton("Remove Selected")

        cw_btn_row = QHBoxLayout()
        cw_btn_row.addWidget(self.btn_cw_add)
        cw_btn_row.addWidget(self.btn_cw_remove)
        cw_btn_row.addStretch(1)

        cw_form.addRow("Widget Type:", self.cbo_cw_type)
        cw_form.addRow("Display Label:", self.line_cw_label)
        cw_form.addRow("PLC Global Tag:", self.line_cw_tag)
        cw_form.addRow("Lamp Color:", self.cbo_cw_color)
        cw_form.addRow("Unit (Readout):", self.line_cw_unit)
        cw_form.addRow("", cw_btn_row)
        cw_vbox.addWidget(grp_add_cw)

        self.tbl_custom_widgets = QTableWidget(0, 5)
        self.tbl_custom_widgets.setHorizontalHeaderLabels(["Type", "Label", "PLC Tag", "Color", "Unit"])
        self.tbl_custom_widgets.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_custom_widgets.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tbl_custom_widgets.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        cw_vbox.addWidget(self.tbl_custom_widgets, 1)
        self.tabs.addTab(tab_cw, "Custom PLC Widgets")

        # --- Footer ---
        footer = QHBoxLayout()
        self.btn_advanced_qt_designer = QPushButton("Qt Designer (Advanced)")
        self.btn_export_setup = QPushButton(t("dlg.designer.export_setup"))
        self.btn_import_setup = QPushButton(t("dlg.designer.import_setup"))
        self.btn_reset_defaults = QPushButton(t("dlg.designer.reset"))
        self.btn_apply = QPushButton("Apply Live")
        self.btn_close = QPushButton(t("dlg.common.close"))

        footer.addWidget(self.btn_advanced_qt_designer)
        footer.addWidget(self.btn_export_setup)
        footer.addWidget(self.btn_import_setup)
        footer.addWidget(self.btn_reset_defaults)
        footer.addStretch(1)
        footer.addWidget(self.btn_apply)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        # Wire internal dialog signals
        self.btn_card_up.clicked.connect(lambda: self._move_card(-1))
        self.btn_card_down.clicked.connect(lambda: self._move_card(1))
        self.btn_cw_add.clicked.connect(self._on_add_custom_widget)
        self.btn_cw_remove.clicked.connect(self._on_remove_custom_widget)
        self.btn_apply.clicked.connect(self._on_apply_clicked)
        self.btn_reset_defaults.clicked.connect(self._on_reset_clicked)
        self.btn_advanced_qt_designer.clicked.connect(self.open_qt_designer_requested.emit)
        self.btn_export_setup.clicked.connect(self.export_setup_requested.emit)
        self.btn_import_setup.clicked.connect(self.import_setup_requested.emit)
        self.btn_close.clicked.connect(self.accept)

    def _load_values(self, cfg: dict[str, Any]) -> None:
        self.line_station_title.setText(str(cfg.get("station_title", "SoftHMI | NJ301-1100")))
        t_idx = self.cbo_theme.findText(str(cfg.get("theme", "Dark Slate (Default)")))
        if t_idx >= 0:
            self.cbo_theme.setCurrentIndex(t_idx)
        self.spin_font_size.setValue(int(cfg.get("font_size", 13)))
        self.chk_touch_mode.setChecked(bool(cfg.get("touch_mode", False)))

        self.chk_show_hw_mimic.setChecked(bool(cfg.get("show_hw_mimic", True)))
        self.chk_show_motor_gauge.setChecked(bool(cfg.get("show_motor_gauge", True)))
        self.chk_show_mc_interlocks.setChecked(bool(cfg.get("show_mc_interlocks", True)))
        self.chk_show_advanced_profile.setChecked(bool(cfg.get("show_advanced_profile", True)))
        self.chk_show_csv_bar.setChecked(bool(cfg.get("show_csv_bar", True)))

        # Card order list
        self.list_card_order.clear()
        order = cfg.get("card_order", DEFAULT_CARD_ORDER)
        if not isinstance(order, list) or set(order) != set(DEFAULT_CARD_ORDER):
            order = list(DEFAULT_CARD_ORDER)
        for key in order:
            item = QListWidgetItem(CARD_DISPLAY_NAMES.get(key, key))
            item.setData(256, key)
            self.list_card_order.addItem(item)

        # Label overrides table
        overrides = cfg.get("label_overrides", {})
        for row, (obj_name, friendly_name) in enumerate(CUSTOMIZABLE_LABELS):
            el_item = QTableWidgetItem(friendly_name)
            el_item.setData(256, obj_name)
            el_item.setFlags(el_item.flags() & ~el_item.flags().ItemIsEditable)

            def_text = self._default_labels.get(obj_name, "")
            def_item = QTableWidgetItem(def_text)
            def_item.setFlags(def_item.flags() & ~def_item.flags().ItemIsEditable)

            cust_item = QTableWidgetItem(str(overrides.get(obj_name, "")))
            self.tbl_labels.setItem(row, 0, el_item)
            self.tbl_labels.setItem(row, 1, def_item)
            self.tbl_labels.setItem(row, 2, cust_item)

        # Custom widgets table
        self._custom_widgets = copy.deepcopy(cfg.get("custom_widgets", []))
        self._custom_panel_position = (
            "top" if str(cfg.get("custom_panel_position", "bottom")).lower() == "top" else "bottom"
        )
        self._show_travel_bar = bool(cfg.get("show_travel_bar", True))
        self._show_move_exec = bool(cfg.get("show_move_exec", True))
        self._refresh_custom_widgets_table()

    def _refresh_custom_widgets_table(self) -> None:
        self.tbl_custom_widgets.setRowCount(len(self._custom_widgets))
        for row, cw in enumerate(self._custom_widgets):
            self.tbl_custom_widgets.setItem(row, 0, QTableWidgetItem(cw.get("widget_type", "")))
            self.tbl_custom_widgets.setItem(row, 1, QTableWidgetItem(cw.get("label", "")))
            self.tbl_custom_widgets.setItem(row, 2, QTableWidgetItem(cw.get("plc_tag", "")))
            self.tbl_custom_widgets.setItem(row, 3, QTableWidgetItem(cw.get("on_color", "green")))
            self.tbl_custom_widgets.setItem(row, 4, QTableWidgetItem(cw.get("unit", "")))

    @Slot()
    def _move_card(self, delta: int) -> None:
        row = self.list_card_order.currentRow()
        if row < 0:
            return
        new_row = row + delta
        if not (0 <= new_row < self.list_card_order.count()):
            return
        item = self.list_card_order.takeItem(row)
        self.list_card_order.insertItem(new_row, item)
        self.list_card_order.setCurrentRow(new_row)

    @Slot()
    def _on_add_custom_widget(self) -> None:
        label = self.line_cw_label.text().strip()
        tag = self.line_cw_tag.text().strip()
        if not label or not tag:
            QMessageBox.information(self, "Missing Info", "Enter both a Display Label and a PLC Global Tag.")
            return
        self._custom_widgets.append({
            "id": uuid.uuid4().hex[:8],
            "widget_type": self.cbo_cw_type.currentText(),
            "label": label,
            "plc_tag": tag,
            "on_color": self.cbo_cw_color.currentText(),
            "unit": self.line_cw_unit.text().strip(),
        })
        self.line_cw_label.clear()
        self.line_cw_tag.clear()
        self.line_cw_unit.clear()
        self._refresh_custom_widgets_table()

    @Slot()
    def _on_remove_custom_widget(self) -> None:
        row = self.tbl_custom_widgets.currentRow()
        if 0 <= row < len(self._custom_widgets):
            self._custom_widgets.pop(row)
            self._refresh_custom_widgets_table()

    def get_lock_pin(self) -> str:
        """Return configured instructor lock PIN."""
        typed = self.txt_lock_pin.text().strip()
        return typed if typed else (self._lock_pin or "1234")

    def get_engineer_pin(self) -> str:
        """Return configured engineer role PIN."""
        typed = self.txt_engineer_pin.text().strip()
        return typed if typed else (self._engineer_pin or "0000")

    def get_language(self) -> str:
        """Return selected UI language code (``'en'`` or ``'es'``)."""
        return normalize_language(self.cbo_language.currentData())

    def get_connection_backend(self) -> str:
        """Return selected PLC transport backend key."""
        val = str(self.cbo_connection_backend.currentData() or DEFAULT_BACKEND).strip().lower()
        return val if val in VALID_BACKENDS else DEFAULT_BACKEND

    def collect_config(self) -> dict[str, Any]:
        """Collect current dialog selections as a ``ui_customization`` dictionary."""
        card_order = [
            str(self.list_card_order.item(i).data(256))
            for i in range(self.list_card_order.count())
        ]
        label_overrides: dict[str, str] = {}
        for row in range(self.tbl_labels.rowCount()):
            el_item = self.tbl_labels.item(row, 0)
            cust_item = self.tbl_labels.item(row, 2)
            if el_item is not None and cust_item is not None:
                val = cust_item.text().strip()
                if val:
                    label_overrides[str(el_item.data(256))] = val

        return {
            "station_title": self.line_station_title.text().strip() or "SoftHMI | NJ301-1100",
            "theme": self.cbo_theme.currentText(),
            "language": self.get_language(),
            "font_size": int(self.spin_font_size.value()),
            "touch_mode": self.chk_touch_mode.isChecked(),
            "show_hw_mimic": self.chk_show_hw_mimic.isChecked(),
            "show_motor_gauge": self.chk_show_motor_gauge.isChecked(),
            "show_mc_interlocks": self.chk_show_mc_interlocks.isChecked(),
            "show_advanced_profile": self.chk_show_advanced_profile.isChecked(),
            "show_csv_bar": self.chk_show_csv_bar.isChecked(),
            "card_order": card_order,
            "label_overrides": label_overrides,
            "custom_widgets": copy.deepcopy(self._custom_widgets),
            "custom_panel_position": self._custom_panel_position,
            "show_travel_bar": self._show_travel_bar,
            "show_move_exec": self._show_move_exec,
        }

    @Slot()
    def _on_apply_clicked(self) -> None:
        self.customization_applied.emit(self.collect_config())

    @Slot()
    def _on_reset_clicked(self) -> None:
        self._load_values(copy.deepcopy(DEFAULT_UI_CUSTOMIZATION))
        self.reset_requested.emit()
