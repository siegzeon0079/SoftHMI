"""Unit and CLI tests for semantic ``.smc2`` diff (``tools/smc2/diff.py``)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools import smc2_tool  # noqa: E402
from tools.smc2.axes import op_set_axis  # noqa: E402
from tools.smc2.diff import format_semantic_diff, semantic_diff  # noqa: E402
from tools.smc2.models import Project  # noqa: E402
from tools.smc2.pous import op_export_st, op_sync_st  # noqa: E402
from tools.smc2.vars import op_add_var, op_unpublish  # noqa: E402

SAMPLES_DIR = REPO_ROOT / "SMC2 samples"


def test_reexports_match_diff_module() -> None:
    assert smc2_tool.semantic_diff is semantic_diff
    assert smc2_tool.format_semantic_diff is format_semantic_diff
    assert callable(smc2_tool._cmd_diff)


def test_identical_archive_no_changes(capsys: pytest.CaptureFixture[str]) -> None:
    sample = SAMPLES_DIR / "F7_Val_Mixed_ST_LD.smc2"
    if not sample.is_file():
        pytest.skip(f"Sample not present: {sample}")

    diff = semantic_diff(Project(sample), Project(sample))
    assert diff["has_changes"] is False
    assert format_semantic_diff(diff) == "No semantic differences found."

    rc = smc2_tool.main(["diff", str(sample), str(sample), "--exit-code"])
    assert rc == 0
    assert "No semantic differences found." in capsys.readouterr().out


def test_modified_copy_detects_var_st_and_axis_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base = SAMPLES_DIR / "F7_Val_Mixed_ST_LD.smc2"
    if not base.is_file():
        pytest.skip(f"Sample not present: {base}")

    proj = Project(base)
    # 1. Add a new global variable and unpublish an existing published global.
    op_add_var(proj, "HMI_Diff_TestVar", "BOOL", scope="global", publish=True)
    pub_global = next(
        v.name for v in proj.global_table().vars if not v.is_system and v.publication != "NoPublication"
    )
    op_unpublish(proj, [pub_global])

    # 2. Modify an ST POU body if present.
    st_pou_name: str | None = None
    for pou in proj.pous():
        if any(sub == "StructuredText" and ep for ep, sub, _bn in pou.body_entries):
            st_pou_name = pou.name
            break
    if st_pou_name is not None:
        _pou, body = op_export_st(proj, st_pou_name)
        op_sync_st(proj, st_pou_name, body + "\n(* diff-test marker *)\n")

    # 3. Modify an axis max velocity if an axis exists.
    axes = proj.axes()
    axis_changed_name: str | None = None
    if axes:
        axis_changed_name = axes[0].name
        new_vel = "123456.0" if axes[0].max_velocity != "123456.0" else "234567.0"
        op_set_axis(proj, axis_changed_name, max_vel=new_vel)

    modified = tmp_path / "modified.smc2"
    proj.save(modified)

    diff = semantic_diff(Project(base), Project(modified))
    assert diff["has_changes"] is True
    assert "HMI_Diff_TestVar" in diff["variables"]["global"]["added"]

    changed_globals = {item["name"]: item["changes"] for item in diff["variables"]["global"]["changed"]}
    assert pub_global in changed_globals
    assert "publication" in changed_globals[pub_global]

    if st_pou_name is not None:
        st_changed = {item["pou"]: item["unified_diff"] for item in diff["st_pous"]["changed"]}
        assert st_pou_name in st_changed
        assert any("diff-test marker" in line for line in st_changed[st_pou_name])

    if axis_changed_name is not None:
        ax_changed = {item["name"]: item["changes"] for item in diff["axes"]["changed"]}
        assert axis_changed_name in ax_changed
        assert "max_velocity" in ax_changed[axis_changed_name]

    # Default exit code is 0 even with differences; --exit-code returns 1.
    rc_default = smc2_tool.main(["diff", str(base), str(modified)])
    assert rc_default == 0
    text_out = capsys.readouterr().out
    assert "Global Variables:" in text_out
    assert "HMI_Diff_TestVar" in text_out

    rc_json = smc2_tool.main(["diff", str(base), str(modified), "--json", "--exit-code"])
    assert rc_json == 1
    parsed = json.loads(capsys.readouterr().out)
    assert parsed == diff

    rc_raw = smc2_tool.main(["diff", str(base), str(modified), "--raw", "--exit-code"])
    assert rc_raw == 1
    raw_out = capsys.readouterr().out
    assert "~ " in raw_out


def test_real_sample_pair_smoke() -> None:
    sample_a = SAMPLES_DIR / "F7_Val_LD_Only.smc2"
    sample_b = SAMPLES_DIR / "F7_Val_Mixed_ST_LD.smc2"
    if not (sample_a.is_file() and sample_b.is_file()):
        pytest.skip("Sample pair not present")

    diff = semantic_diff(Project(sample_a), Project(sample_b))
    assert diff["has_changes"] is True
    assert isinstance(json.dumps(diff), str)
    report = format_semantic_diff(diff)
    assert report and report != "No semantic differences found."
