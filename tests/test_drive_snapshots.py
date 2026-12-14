"""Tests for Drive Parameter Snapshots & Diff (v1.1.0)."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from PySide6.QtWidgets import QApplication

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from drive_snapshots import (  # noqa: E402
    DriveSnapshot,
    diff_drive_snapshots,
    export_diff_markdown,
    load_drive_snapshot,
    save_drive_snapshot,
)
from smc2_dialog import DriveParamsDialog  # noqa: E402
from smc2_reader import ServoDriveInfo, ServoParam, lookup_g5_param, pn_to_coe  # noqa: E402


def _make_drive_info(params_dict: dict[str, str]) -> ServoDriveInfo:
    params: list[ServoParam] = []
    for k, v in params_dict.items():
        coe = pn_to_coe(k)
        desc, unit, cat = lookup_g5_param(k)
        params.append(
            ServoParam(
                index=k,
                value=v,
                coe_index=coe[0] if coe else None,
                coe_subindex=coe[1] if coe else 0,
                description=desc,
                unit=unit,
                category=cat,
            )
        )
    return ServoDriveInfo(
        model="R88D-KN02H-ECT",
        firmware="2.1x",
        node_address=2,
        parameters=params,
    )


def _make_smc2(path: Path, pn100: str = "55") -> Path:
    drv_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<Servo>
  <Model>R88D-KN02H-ECT</Model>
  <Firmware>2.1x</Firmware>
  <DeviceName>E001</DeviceName>
  <Address Value="2" />
  <ParameterCollection>
    <Parameter Index="Pn000" Value="0" />
    <Parameter Index="Pn100" Value="{pn100}" />
    <Parameter Index="Pn102" Value="250" />
  </ParameterCollection>
</Servo>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("Servo0.xml", drv_xml)
    return path


def test_snapshot_roundtrip_diff_and_markdown(tmp_path: Path) -> None:
    base = DriveSnapshot(
        source="smc2",
        project_name="BaseCell",
        node_address=2,
        parameters={"Pn000": "0", "Pn100": "40", "Pn101": "200", "Pn500": "10"},
    )
    snap_path = save_drive_snapshot(base, tmp_path / "base.json")
    loaded = load_drive_snapshot(snap_path)
    assert loaded.parameters == base.parameters

    smc2_path = _make_smc2(tmp_path / "other.smc2", pn100="55")
    tgt = load_drive_snapshot(smc2_path, node_address=2)
    assert tgt.source == "smc2"
    assert tgt.parameters["Pn100"] == "55"

    rows = diff_drive_snapshots(base, tgt)
    by_key = {r["key"]: r for r in rows}
    assert by_key["Pn000"]["status"] == "MATCH"
    assert by_key["Pn100"]["status"] == "CHANGED"
    assert by_key["Pn102"]["status"] == "ADDED"
    assert by_key["Pn500"]["status"] == "REMOVED"

    md_all = export_diff_markdown(base, tgt, rows, tmp_path / "diff_all.md", changes_only=False)
    md_chg = export_diff_markdown(base, tgt, rows, tmp_path / "diff_chg.md", changes_only=True)
    assert "Pn000" in md_all.read_text(encoding="utf-8")
    chg_text = md_chg.read_text(encoding="utf-8")
    assert "Pn100" in chg_text and "Pn000" not in chg_text


def test_drive_params_dialog_category_snapshot_compare_and_export(tmp_path: Path) -> None:
    _ = QApplication.instance() or QApplication(sys.argv)
    drv = _make_drive_info({"Pn000": "0", "Pn100": "40", "Pn500": "10"})
    dlg = DriveParamsDialog(drive_info=drv, project_name="DemoProj")

    # Save snapshot
    snap_file = dlg.save_snapshot(tmp_path / "saved.json")
    assert snap_file is not None and snap_file.is_file()

    # Category filter ('Gain' should keep Pn100 visible, hide Pn000)
    dlg.cbo_category.setCurrentText("Gain")
    row_pn000 = dlg._row_by_key["Pn000"]
    row_pn100 = dlg._row_by_key["Pn100"]
    assert dlg.tbl_params.isRowHidden(row_pn000)
    assert not dlg.tbl_params.isRowHidden(row_pn100)
    dlg.cbo_category.setCurrentText("All Categories")

    # Compare against .smc2 with changed Pn100 and added Pn101
    smc2_file = _make_smc2(tmp_path / "modified.smc2", pn100="99")
    counts = dlg.compare_with_file(smc2_file)
    assert counts["match"] == 1
    assert counts["mismatch"] == 1
    assert counts["added"] == 1
    assert counts["removed"] == 1

    # Mismatches/Changes filter keeps Pn100 visible and hides Pn000
    dlg.chk_mismatches_only.setChecked(True)
    assert dlg.tbl_params.isRowHidden(row_pn000)
    assert not dlg.tbl_params.isRowHidden(row_pn100)

    # Export Markdown diff report
    md_path = dlg.export_diff_report(tmp_path / "dialog_diff.md", changes_only=True)
    assert md_path is not None and md_path.is_file()
    md_txt = md_path.read_text(encoding="utf-8")
    assert "Pn100" in md_txt
    assert "Pn000" not in md_txt
    dlg.close()
