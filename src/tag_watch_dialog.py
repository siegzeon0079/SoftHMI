"""Live PLC Tag Watch & Symbol Browser dialog for SoftHMI."""

from __future__ import annotations

import csv
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app_paths import writable_app_dir
from i18n import t


def parse_tag_write_value(text: str, current_value: Any = None) -> Any:
    """Parse user-entered text into a typed PLC tag value.

    Checks ``isinstance(current_value, bool)`` before ``int`` because ``bool`` is
    a subclass of ``int`` in Python.
    """
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("Enter a value to write.")

    low = raw.lower()
    if isinstance(current_value, bool) or low in ("true", "false", "on", "off"):
        if low in ("true", "1", "on", "yes"):
            return True
        if low in ("false", "0", "off", "no"):
            return False
        raise ValueError(f"Expected BOOL value (true/false/1/0), got '{raw}'.")

    if isinstance(current_value, int):
        try:
            return int(raw, 0)
        except ValueError as exc:
            raise ValueError(f"Expected integer value, got '{raw}'.") from exc

    if isinstance(current_value, float):
        try:
            return float(raw)
        except ValueError as exc:
            raise ValueError(f"Expected numeric value, got '{raw}'.") from exc

    try:
        return int(raw, 0)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def _infer_type_str(value: Any, fallback: str = "") -> str:
    if isinstance(value, bool):
        return "BOOL"
    if isinstance(value, int):
        return "DINT"
    if isinstance(value, float):
        return "LREAL"
    if isinstance(value, str):
        return "STRING"
    return fallback


def _format_value(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value) < 1e9 else f"{value:.3e}"
    return str(value)


def _format_delta(prev_val: Any, new_val: Any) -> str:
    if prev_val is None or new_val is None:
        return "—"
    if isinstance(prev_val, bool) or isinstance(new_val, bool):
        if bool(prev_val) == bool(new_val):
            return "—"
        return f"{'TRUE' if prev_val else 'FALSE'} -> {'TRUE' if new_val else 'FALSE'}"
    if isinstance(prev_val, (int, float)) and isinstance(new_val, (int, float)):
        diff = float(new_val) - float(prev_val)
        if abs(diff) < 1e-9:
            return "0"
        return f"{diff:+.4g}"
    if str(prev_val) == str(new_val):
        return "—"
    return f"{prev_val} -> {new_val}"


class TagWatchDialog(QDialog):
    """Non-modal PLC Symbol Browser and 100 ms Live Tag Watch table."""

    SYM_COL_NAME = 0
    SYM_COL_TYPE = 1

    WATCH_COL_TAG = 0
    WATCH_COL_TYPE = 1
    WATCH_COL_VAL = 2
    WATCH_COL_DELTA = 3
    WATCH_COL_TIME = 4

    def __init__(
        self,
        initial_watch_tags: list[str] | None = None,
        on_refresh_symbols: Callable[[], None] | None = None,
        on_watch_tags_changed: Callable[[list[str]], None] | None = None,
        on_write_tag: Callable[[str, Any], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.tag_watch.title"))
        self.resize(960, 560)
        self._on_refresh_symbols = on_refresh_symbols
        self._on_watch_tags_changed = on_watch_tags_changed
        self._on_write_tag = on_write_tag

        self._symbols: list[dict[str, Any]] = []
        self._symbol_types: dict[str, str] = {}
        self._watch_tags: list[str] = list(
            dict.fromkeys(str(t).strip() for t in (initial_watch_tags or []) if str(t).strip())
        )
        self._watch_row_by_tag: dict[str, int] = {}
        self._last_values: dict[str, Any] = {}
        self._can_write = False
        self._is_online = False

        root = QVBoxLayout(self)
        root.setSpacing(8)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        root.addWidget(splitter, 1)

        # Left pane: Symbol Browser
        grp_sym = QGroupBox("PLC Symbol Browser")
        lay_sym = QVBoxLayout(grp_sym)
        sym_top = QHBoxLayout()
        self.line_symbol_filter = QLineEdit()
        self.line_symbol_filter.setPlaceholderText("Filter symbols (e.g. HMI_Act, Ax1, Cmd)...")
        self.btn_refresh_symbols = QPushButton("Refresh")
        sym_top.addWidget(self.line_symbol_filter, 1)
        sym_top.addWidget(self.btn_refresh_symbols)
        lay_sym.addLayout(sym_top)

        self.lbl_symbol_count = QLabel("0 symbols (connect to discover)")
        self.lbl_symbol_count.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay_sym.addWidget(self.lbl_symbol_count)

        self.tbl_symbols = QTableWidget(0, 2)
        self.tbl_symbols.setHorizontalHeaderLabels(["Symbol Name", "Type"])
        self.tbl_symbols.setAlternatingRowColors(True)
        self.tbl_symbols.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_symbols.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        sym_hdr = self.tbl_symbols.horizontalHeader()
        sym_hdr.setSectionResizeMode(self.SYM_COL_NAME, QHeaderView.ResizeMode.Stretch)
        sym_hdr.setSectionResizeMode(self.SYM_COL_TYPE, QHeaderView.ResizeMode.ResizeToContents)
        lay_sym.addWidget(self.tbl_symbols, 1)

        sym_bot = QHBoxLayout()
        self.btn_add_watch = QPushButton("Add to Watch >>")
        self.line_custom_tag = QLineEdit()
        self.line_custom_tag.setPlaceholderText("Custom tag name...")
        self.btn_add_custom = QPushButton("Add Tag")
        sym_bot.addWidget(self.btn_add_watch)
        sym_bot.addWidget(self.line_custom_tag, 1)
        sym_bot.addWidget(self.btn_add_custom)
        lay_sym.addLayout(sym_bot)
        splitter.addWidget(grp_sym)

        # Right pane: Live Watch Table
        grp_watch = QGroupBox("Live Watch Table (100 ms)")
        lay_watch = QVBoxLayout(grp_watch)
        watch_top = QHBoxLayout()
        self.btn_remove_watch = QPushButton("Remove Selected")
        self.btn_clear_watch = QPushButton("Clear All")
        self.btn_export_watch = QPushButton(t("dlg.common.export_csv"))
        watch_top.addWidget(self.btn_remove_watch)
        watch_top.addWidget(self.btn_clear_watch)
        watch_top.addStretch(1)
        watch_top.addWidget(self.btn_export_watch)
        lay_watch.addLayout(watch_top)

        self.tbl_watch = QTableWidget(0, 5)
        self.tbl_watch.setHorizontalHeaderLabels(
            ["PLC Tag", "Type", "Live Value", "Delta / Prev", "Updated"]
        )
        self.tbl_watch.setAlternatingRowColors(True)
        self.tbl_watch.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tbl_watch.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        w_hdr = self.tbl_watch.horizontalHeader()
        w_hdr.setSectionResizeMode(self.WATCH_COL_TAG, QHeaderView.ResizeMode.Stretch)
        w_hdr.setSectionResizeMode(self.WATCH_COL_TYPE, QHeaderView.ResizeMode.ResizeToContents)
        w_hdr.setSectionResizeMode(self.WATCH_COL_VAL, QHeaderView.ResizeMode.ResizeToContents)
        w_hdr.setSectionResizeMode(self.WATCH_COL_DELTA, QHeaderView.ResizeMode.ResizeToContents)
        w_hdr.setSectionResizeMode(self.WATCH_COL_TIME, QHeaderView.ResizeMode.ResizeToContents)
        lay_watch.addWidget(self.tbl_watch, 1)

        write_row = QHBoxLayout()
        self.line_write_value = QLineEdit()
        self.line_write_value.setPlaceholderText("Write value (true/false, int, float)...")
        self.btn_write_value = QPushButton(t("dlg.watch.write"))
        self.btn_toggle_bool = QPushButton(t("dlg.watch.toggle"))
        write_row.addWidget(self.line_write_value, 1)
        write_row.addWidget(self.btn_write_value)
        write_row.addWidget(self.btn_toggle_bool)
        lay_watch.addLayout(write_row)

        self.lbl_write_gate = QLabel("Engineer role & active connection required for writes.")
        self.lbl_write_gate.setStyleSheet("color: #94a3b8; font-size: 11px;")
        lay_watch.addWidget(self.lbl_write_gate)
        splitter.addWidget(grp_watch)
        splitter.setSizes([380, 560])

        footer = QHBoxLayout()
        footer.addStretch(1)
        self.btn_close = QPushButton(t("dlg.common.close"))
        self.btn_close.clicked.connect(self.close)
        footer.addWidget(self.btn_close)
        root.addLayout(footer)

        self.line_symbol_filter.textChanged.connect(self._apply_symbol_filter)
        self.btn_refresh_symbols.clicked.connect(self._on_refresh_clicked)
        self.btn_add_watch.clicked.connect(self._on_add_selected_symbols)
        self.tbl_symbols.itemDoubleClicked.connect(lambda _item: self._on_add_selected_symbols())
        self.btn_add_custom.clicked.connect(self._on_add_custom_clicked)
        self.btn_remove_watch.clicked.connect(self.remove_selected_watch_tags)
        self.btn_clear_watch.clicked.connect(self.clear_watch_tags)
        self.btn_export_watch.clicked.connect(self._on_export_clicked)
        self.btn_write_value.clicked.connect(self._on_write_clicked)
        self.btn_toggle_bool.clicked.connect(self._on_toggle_clicked)

        self._rebuild_watch_table()
        self.set_write_permission(False, False)

    def watch_tags(self) -> list[str]:
        return list(self._watch_tags)

    def set_write_permission(self, can_write: bool, is_online: bool) -> None:
        self._can_write = bool(can_write)
        self._is_online = bool(is_online)
        allow = self._can_write and self._is_online
        self.line_write_value.setEnabled(allow)
        self.btn_write_value.setEnabled(allow)
        self.btn_toggle_bool.setEnabled(allow)
        if not self._is_online:
            self.lbl_write_gate.setText("Disconnected — connect in Simulation Mode or live PLC to watch/write.")
            self.lbl_write_gate.setStyleSheet("color: #94a3b8; font-size: 11px;")
        elif not self._can_write:
            self.lbl_write_gate.setText("Read-only: switch to Engineer role to write or toggle tags.")
            self.lbl_write_gate.setStyleSheet("color: #fbbf24; font-size: 11px;")
        else:
            self.lbl_write_gate.setText("Engineer write access enabled (writes are logged to Alarm History).")
            self.lbl_write_gate.setStyleSheet("color: #34d399; font-size: 11px;")

    def set_symbols(self, symbols: list[dict[str, Any]]) -> None:
        self._symbols = list(symbols or [])
        self._symbol_types = {
            str(s.get("name", "")): str(s.get("type", ""))
            for s in self._symbols
            if s.get("name")
        }
        self._apply_symbol_filter()
        # Seed initial values if provided (e.g., Simulation Mode)
        seed_vals = {
            str(s["name"]): s["value"]
            for s in self._symbols
            if s.get("name") in self._watch_row_by_tag and s.get("value") is not None
        }
        if seed_vals:
            self.update_values(seed_vals)

    @Slot()
    def _apply_symbol_filter(self) -> None:
        needle = self.line_symbol_filter.text().strip().lower()
        filtered = [
            s for s in self._symbols
            if not needle or needle in str(s.get("name", "")).lower() or needle in str(s.get("type", "")).lower()
        ]
        self.tbl_symbols.setRowCount(0)
        for idx, sym in enumerate(filtered):
            self.tbl_symbols.insertRow(idx)
            self.tbl_symbols.setItem(idx, self.SYM_COL_NAME, QTableWidgetItem(str(sym.get("name", ""))))
            self.tbl_symbols.setItem(idx, self.SYM_COL_TYPE, QTableWidgetItem(str(sym.get("type", ""))))
        self.lbl_symbol_count.setText(f"{len(filtered)} / {len(self._symbols)} symbols")

    def add_watch_tag(self, tag_name: str) -> bool:
        clean = str(tag_name or "").strip()
        if not clean or clean in self._watch_tags:
            return False
        self._watch_tags.append(clean)
        self._rebuild_watch_table()
        if self._on_watch_tags_changed is not None:
            self._on_watch_tags_changed(list(self._watch_tags))
        return True

    @Slot()
    def remove_selected_watch_tags(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_watch.selectedIndexes()}, reverse=True)
        if not rows:
            return
        for row in rows:
            item = self.tbl_watch.item(row, self.WATCH_COL_TAG)
            if item is not None:
                tag = item.text()
                if tag in self._watch_tags:
                    self._watch_tags.remove(tag)
                self._last_values.pop(tag, None)
        self._rebuild_watch_table()
        if self._on_watch_tags_changed is not None:
            self._on_watch_tags_changed(list(self._watch_tags))

    @Slot()
    def clear_watch_tags(self) -> None:
        if not self._watch_tags:
            return
        self._watch_tags.clear()
        self._last_values.clear()
        self._rebuild_watch_table()
        if self._on_watch_tags_changed is not None:
            self._on_watch_tags_changed([])

    def _rebuild_watch_table(self) -> None:
        self.tbl_watch.setRowCount(0)
        self._watch_row_by_tag.clear()
        for row, tag in enumerate(self._watch_tags):
            self.tbl_watch.insertRow(row)
            self._watch_row_by_tag[tag] = row
            cur_val = self._last_values.get(tag)
            dtype = _infer_type_str(cur_val, self._symbol_types.get(tag, ""))
            self.tbl_watch.setItem(row, self.WATCH_COL_TAG, QTableWidgetItem(tag))
            self.tbl_watch.setItem(row, self.WATCH_COL_TYPE, QTableWidgetItem(dtype))
            self.tbl_watch.setItem(row, self.WATCH_COL_VAL, QTableWidgetItem(_format_value(cur_val)))
            self.tbl_watch.setItem(row, self.WATCH_COL_DELTA, QTableWidgetItem("—"))
            self.tbl_watch.setItem(row, self.WATCH_COL_TIME, QTableWidgetItem("—"))

    def update_values(self, values: dict[str, Any]) -> None:
        if not values:
            return
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        for tag, row in self._watch_row_by_tag.items():
            if tag not in values:
                continue
            new_val = values[tag]
            prev_val = self._last_values.get(tag)
            self._last_values[tag] = new_val
            dtype = _infer_type_str(new_val, self._symbol_types.get(tag, ""))
            delta_txt = _format_delta(prev_val, new_val)

            self.tbl_watch.item(row, self.WATCH_COL_TYPE).setText(dtype)
            val_item = self.tbl_watch.item(row, self.WATCH_COL_VAL)
            val_item.setText(_format_value(new_val))
            delta_item = self.tbl_watch.item(row, self.WATCH_COL_DELTA)
            delta_item.setText(delta_txt)
            if delta_txt not in ("—", "0"):
                delta_item.setForeground(QColor("#fbbf24"))
            else:
                delta_item.setForeground(QColor("#94a3b8"))
            self.tbl_watch.item(row, self.WATCH_COL_TIME).setText(stamp)

    def _selected_watch_tag(self) -> str | None:
        row = self.tbl_watch.currentRow()
        if row < 0:
            return None
        item = self.tbl_watch.item(row, self.WATCH_COL_TAG)
        return item.text() if item is not None else None

    def write_selected_tag(self, value_text: str, *, confirm: bool = True) -> bool:
        if not (self._can_write and self._is_online) or self._on_write_tag is None:
            return False
        tag = self._selected_watch_tag()
        if not tag:
            QMessageBox.information(self, "No Tag Selected", "Select a row in the Live Watch Table first.")
            return False
        cur_val = self._last_values.get(tag)
        try:
            parsed = parse_tag_write_value(value_text, cur_val)
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Value", str(exc))
            return False
        if confirm:
            ans = QMessageBox.question(
                self,
                "Confirm PLC Tag Write",
                f"Write {parsed!r} to PLC tag '{tag}'?",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return False
        self._on_write_tag(tag, parsed)
        return True

    def toggle_selected_bool(self, *, confirm: bool = True) -> bool:
        if not (self._can_write and self._is_online) or self._on_write_tag is None:
            return False
        tag = self._selected_watch_tag()
        if not tag:
            QMessageBox.information(self, "No Tag Selected", "Select a BOOL row in the Live Watch Table first.")
            return False
        cur_val = self._last_values.get(tag)
        next_val = not bool(cur_val)
        if confirm:
            ans = QMessageBox.question(
                self,
                "Confirm PLC BOOL Toggle",
                f"Toggle '{tag}' to {'TRUE' if next_val else 'FALSE'}?",
            )
            if ans != QMessageBox.StandardButton.Yes:
                return False
        self._on_write_tag(tag, next_val)
        return True

    def export_watch_csv(self, target_path: Path) -> Path:
        target_path = Path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with target_path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh)
            writer.writerow(["PLC Tag", "Type", "Live Value", "Delta / Prev", "Updated"])
            for row in range(self.tbl_watch.rowCount()):
                writer.writerow(
                    [
                        self.tbl_watch.item(row, col).text()
                        if self.tbl_watch.item(row, col) is not None
                        else ""
                        for col in range(5)
                    ]
                )
        return target_path

    @Slot()
    def _on_refresh_clicked(self) -> None:
        if self._on_refresh_symbols is not None:
            self._on_refresh_symbols()

    @Slot()
    def _on_add_selected_symbols(self) -> None:
        rows = sorted({idx.row() for idx in self.tbl_symbols.selectedIndexes()})
        added = False
        for row in rows:
            item = self.tbl_symbols.item(row, self.SYM_COL_NAME)
            if item is not None and item.text():
                if item.text() not in self._watch_tags:
                    self._watch_tags.append(item.text())
                    added = True
        if added:
            self._rebuild_watch_table()
            if self._on_watch_tags_changed is not None:
                self._on_watch_tags_changed(list(self._watch_tags))

    @Slot()
    def _on_add_custom_clicked(self) -> None:
        tag = self.line_custom_tag.text().strip()
        if tag and self.add_watch_tag(tag):
            self.line_custom_tag.clear()

    @Slot()
    def _on_write_clicked(self) -> None:
        self.write_selected_tag(self.line_write_value.text(), confirm=True)

    @Slot()
    def _on_toggle_clicked(self) -> None:
        self.toggle_selected_bool(confirm=True)

    @Slot()
    def _on_export_clicked(self) -> None:
        logs_dir = writable_app_dir() / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "Export Tag Watch Snapshot",
            str(logs_dir / "tag_watch.csv"),
            "CSV Files (*.csv)",
        )
        if path_str:
            self.export_watch_csv(Path(path_str))
