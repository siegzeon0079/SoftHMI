"""Multi-axis configuration dialog for adding, editing, and removing PLC axes."""

from __future__ import annotations

import copy
from typing import Any

from PySide6.QtCore import Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from axis_manager import AxisConfig, default_axis_config, normalize_tag_prefix
from i18n import t
from unit_scaler import SUPPORTED_UNITS


class AxesConfigDialog(QDialog):
    """Modal table editor for configuring multi-axis NJ301 motion axes."""

    COL_AXIS_ID = 0
    COL_LABEL = 1
    COL_PREFIX = 2
    COL_NODE = 3
    COL_DRIVE = 4
    COL_UNIT = 5
    COL_PPR = 6
    COL_LIMIT = 7

    def __init__(
        self,
        axes: list[dict[str, Any]],
        active_axis_id: str = "MC_Axis000",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(t("dlg.axis.title"))
        self.resize(820, 420)
        self._base_axes: list[dict[str, Any]] = copy.deepcopy(axes) if axes else [default_axis_config(0).to_dict()]
        self._active_axis_id = active_axis_id
        self._result_axes: list[dict[str, Any]] = copy.deepcopy(self._base_axes)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        hint = QLabel(
            "Configure one or more NJ301 motion axes. Leave Tag Prefix blank for standard single-axis "
            "tags (MC_Axis000); use a prefix like 'Ax1_' for additional axes (e.g. HMI_Ax1_Cmd_ServoOn)."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8;")
        root.addWidget(hint)

        self.tbl_axes = QTableWidget(0, 8)
        self.tbl_axes.setHorizontalHeaderLabels(
            [
                "Axis ID",
                "Display Label",
                "Tag Prefix",
                "ECAT Node",
                "Drive Model",
                "Unit",
                "pls/rev",
                "Travel Limit (pls)",
            ]
        )
        self.tbl_axes.setAlternatingRowColors(True)
        self.tbl_axes.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.tbl_axes.horizontalHeader()
        header.setSectionResizeMode(self.COL_AXIS_ID, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_LABEL, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(self.COL_PREFIX, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_NODE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_DRIVE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_UNIT, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_PPR, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(self.COL_LIMIT, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.tbl_axes, 1)

        action_row = QHBoxLayout()
        self.btn_add_axis = QPushButton(t("dlg.axis.add"))
        self.btn_remove_axis = QPushButton(t("dlg.axis.remove"))
        self.btn_reset_default = QPushButton(t("dlg.axis.reset"))
        action_row.addWidget(self.btn_add_axis)
        action_row.addWidget(self.btn_remove_axis)
        action_row.addWidget(self.btn_reset_default)
        action_row.addStretch(1)
        root.addLayout(action_row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.btn_add_axis.clicked.connect(self._on_add_axis)
        self.btn_remove_axis.clicked.connect(self._on_remove_axis)
        self.btn_reset_default.clicked.connect(self._on_reset_default)

        self._populate_table(self._base_axes)

    def _populate_table(self, axes: list[dict[str, Any]]) -> None:
        self.tbl_axes.setRowCount(0)
        for ax in axes:
            self._append_axis_row(ax)
        self._sync_remove_enabled()

    def _append_axis_row(self, ax: dict[str, Any]) -> None:
        row = self.tbl_axes.rowCount()
        self.tbl_axes.insertRow(row)

        self.tbl_axes.setItem(row, self.COL_AXIS_ID, QTableWidgetItem(str(ax.get("axis_id", ""))))
        self.tbl_axes.setItem(row, self.COL_LABEL, QTableWidgetItem(str(ax.get("label", ""))))
        self.tbl_axes.setItem(row, self.COL_PREFIX, QTableWidgetItem(str(ax.get("tag_prefix", ""))))
        self.tbl_axes.setItem(row, self.COL_NODE, QTableWidgetItem(str(ax.get("ecat_node", 1))))
        self.tbl_axes.setItem(
            row, self.COL_DRIVE, QTableWidgetItem(str(ax.get("drive_model", "R88D-KN02H-ECT")))
        )

        cbo_unit = QComboBox()
        cbo_unit.addItems(list(SUPPORTED_UNITS))
        unit_val = str(ax.get("display_unit", "pls"))
        u_idx = cbo_unit.findText(unit_val)
        if u_idx >= 0:
            cbo_unit.setCurrentIndex(u_idx)
        self.tbl_axes.setCellWidget(row, self.COL_UNIT, cbo_unit)

        self.tbl_axes.setItem(
            row, self.COL_PPR, QTableWidgetItem(f"{float(ax.get('pulses_per_rev', 10000.0)):g}")
        )
        self.tbl_axes.setItem(
            row,
            self.COL_LIMIT,
            QTableWidgetItem(f"{float(ax.get('travel_limit_pls', 5_000_000.0)):g}"),
        )

    def _sync_remove_enabled(self) -> None:
        self.btn_remove_axis.setEnabled(self.tbl_axes.rowCount() > 1)

    @Slot()
    def _on_add_axis(self) -> None:
        next_num = self.tbl_axes.rowCount()
        existing_ids = {
            (self.tbl_axes.item(r, self.COL_AXIS_ID).text().strip() if self.tbl_axes.item(r, self.COL_AXIS_ID) else "")
            for r in range(self.tbl_axes.rowCount())
        }
        while f"MC_Axis{next_num:03d}" in existing_ids:
            next_num += 1
        new_ax = default_axis_config(next_num).to_dict()
        self._base_axes.append(copy.deepcopy(new_ax))
        self._append_axis_row(new_ax)
        self._sync_remove_enabled()

    @Slot()
    def _on_remove_axis(self) -> None:
        if self.tbl_axes.rowCount() <= 1:
            return
        row = self.tbl_axes.currentRow()
        if row < 0:
            row = self.tbl_axes.rowCount() - 1
        self.tbl_axes.removeRow(row)
        if 0 <= row < len(self._base_axes):
            self._base_axes.pop(row)
        self._sync_remove_enabled()

    @Slot()
    def _on_reset_default(self) -> None:
        self._base_axes = [default_axis_config(0).to_dict()]
        self._populate_table(self._base_axes)

    def _collect_validated_axes(self) -> list[dict[str, Any]]:
        rows = self.tbl_axes.rowCount()
        if rows < 1:
            raise ValueError("At least one axis must be configured.")

        collected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for r in range(rows):
            def _cell(col: int, row: int = r) -> str:
                it = self.tbl_axes.item(row, col)
                return it.text().strip() if it is not None else ""

            axis_id = _cell(self.COL_AXIS_ID)
            if not axis_id:
                raise ValueError(f"Row {r + 1}: Axis ID cannot be empty.")
            if axis_id in seen_ids:
                raise ValueError(f"Row {r + 1}: Duplicate Axis ID '{axis_id}'.")
            seen_ids.add(axis_id)

            label = _cell(self.COL_LABEL) or f"Axis {r} ({axis_id})"
            prefix = normalize_tag_prefix(_cell(self.COL_PREFIX))

            try:
                node = int(float(_cell(self.COL_NODE)))
            except ValueError as exc:
                raise ValueError(f"Row {r + 1}: ECAT Node must be an integer >= 1.") from exc
            if node < 1:
                raise ValueError(f"Row {r + 1}: ECAT Node must be >= 1.")

            drive_model = _cell(self.COL_DRIVE) or "R88D-KN02H-ECT"
            unit_widget = self.tbl_axes.cellWidget(r, self.COL_UNIT)
            unit = unit_widget.currentText() if isinstance(unit_widget, QComboBox) else "pls"

            try:
                ppr = float(_cell(self.COL_PPR))
            except ValueError as exc:
                raise ValueError(f"Row {r + 1}: pls/rev must be numeric.") from exc
            if ppr < 1.0:
                raise ValueError(f"Row {r + 1}: pls/rev must be >= 1.")

            try:
                limit_pls = float(_cell(self.COL_LIMIT))
            except ValueError as exc:
                raise ValueError(f"Row {r + 1}: Travel Limit must be numeric.") from exc
            if limit_pls < 1.0:
                raise ValueError(f"Row {r + 1}: Travel Limit must be >= 1.")

            base_raw = copy.deepcopy(self._base_axes[r]) if r < len(self._base_axes) else {}
            base_raw.update(
                {
                    "axis_id": axis_id,
                    "label": label,
                    "axis_number": int(base_raw.get("axis_number", r)),
                    "tag_prefix": prefix,
                    "ecat_node": node,
                    "drive_model": drive_model,
                    "display_unit": unit,
                    "pulses_per_rev": ppr,
                    "travel_limit_pls": limit_pls,
                }
            )
            collected.append(AxisConfig.from_dict(base_raw, fallback_index=r).to_dict())
        return collected

    @Slot()
    def _on_accept(self) -> None:
        try:
            self._result_axes = self._collect_validated_axes()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid Axis Configuration", str(exc))
            return
        self.accept()

    def result_axes(self) -> list[dict[str, Any]]:
        """Return the validated list of axis configuration dictionaries."""
        return copy.deepcopy(self._result_axes)
