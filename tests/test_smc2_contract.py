"""Unit and CLI tests for offline HMI tag-contract checker (``tools/smc2/contract.py``)."""

from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tag_profiles import DEFAULT_TAG_PROFILE, TAG_PROFILES  # noqa: E402
from tools import smc2_tool  # noqa: E402
from tools.smc2.contract import check_contract, format_contract_report  # noqa: E402
from tools.smc2.models import Project, Smc2Error  # noqa: E402

SAMPLES_DIR = REPO_ROOT / "SMC2 samples"


def _make_xml_var_table(group: str, vars_spec: list[tuple[str, str, str]]) -> str:
    """Build a minimal Sysmac XML variable table string."""
    elems = []
    for idx, (name, dtype, pub) in enumerate(vars_spec):
        elems.append(
            f'  <Variable DataTypeName="{dtype}" Name="{name}" Address="" Length="" '
            f'Retained="false" InitialValue="" Comment="" NetworkPublication="{pub}" '
            f'IsReadOnlyNetwork="false" Edge="NoEdge" Id="00000000-0000-0000-0000-{idx:012d}" '
            f'Order="" IsControllerVariable="false" IsReadOnly="false" IsConstant="false" '
            f'Group="{group}" IsAddedInOnlineEdit="false" InitialValueArrayLength="" />'
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<VariableGroup Name="{group}">\n'
        + "\n".join(elems)
        + "\n</VariableGroup>\n"
    )


def _write_synthetic_smc2(path: Path, entries: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in entries.items():
            zf.writestr(name, content.encode("utf-8"))
    return path


def _make_minimal_oem(local_var_id: str, pou_name: str = "Program0") -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<Project>\n"
        f'  <Entity type="Program" name="{pou_name}" id="11111111-1111-1111-1111-111111111111">\n'
        f'    <Entity type="Variables" name="Vars" id="{local_var_id}" />\n'
        "  </Entity>\n"
        "</Project>\n"
    )


def test_reexports_match_contract_module() -> None:
    assert smc2_tool.check_contract is check_contract
    assert smc2_tool.format_contract_report is format_contract_report


def test_xml_all_published_ok_and_cli_exit_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    profile = "Standard (HMI_*)"
    # Use lowercase on one tag to verify case-insensitive matching.
    global_vars = [
        (tag.lower() if idx == 0 else tag, "BOOL", "PublicationOnly")
        for idx, tag in enumerate(TAG_PROFILES[profile].values())
    ]
    smc2 = _write_synthetic_smc2(
        tmp_path / "all_ok.smc2",
        {
            "project.oem": _make_minimal_oem("22222222-2222-2222-2222-222222222222"),
            "global.xml": _make_xml_var_table("VAR_GLOBAL", global_vars),
        },
    )

    report = check_contract(Project(smc2), profile=profile)
    assert report["ok"] is True
    assert report["profile"] == profile
    assert report["total"] == len(TAG_PROFILES[profile])
    assert report["published_count"] == report["total"]
    assert report["unpublished"] == []
    assert report["local_only"] == []
    assert report["missing"] == []
    first_entry = report["entries"][0]
    assert first_entry["status"] == "published"
    assert first_entry["actual_tag"] == first_entry["expected_tag"].lower()

    rc = smc2_tool.main(["check-contract", str(smc2), "--profile", profile])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Contract Check [OK]" in out


def test_xml_classification_unpublished_local_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = "Standard (HMI_*)"
    expected = list(TAG_PROFILES[profile].values())
    unpub_tag = expected[0]
    local_tag = expected[1]
    missing_tag = expected[2]
    published_tags = expected[3:]

    global_vars = [(t, "BOOL", "PublicationOnly") for t in published_tags]
    global_vars.append((unpub_tag, "BOOL", "NoPublication"))
    local_vars = [(local_tag, "BOOL", "NoPublication")]

    smc2 = _write_synthetic_smc2(
        tmp_path / "mixed.smc2",
        {
            "project.oem": _make_minimal_oem("22222222-2222-2222-2222-222222222222"),
            "global.xml": _make_xml_var_table("VAR_GLOBAL", global_vars),
            "22222222-2222-2222-2222-222222222222.xml": _make_xml_var_table("VAR", local_vars),
        },
    )

    report = check_contract(Project(smc2), profile=profile)
    assert report["ok"] is False
    assert report["unpublished"] == [unpub_tag]
    assert report["local_only"] == [local_tag]
    assert report["missing"] == [missing_tag]
    assert report["published_count"] == len(published_tags)

    rc = smc2_tool.main(["check-contract", str(smc2), "--profile", profile])
    assert rc == 1
    out = capsys.readouterr().out
    assert "MISMATCH" in out
    assert unpub_tag in out
    assert local_tag in out
    assert missing_tag in out


def test_slwd_globals_and_locals_classified(tmp_path: Path) -> None:
    profile = DEFAULT_TAG_PROFILE
    expected = list(TAG_PROFILES[profile].values())
    unpub_tag = expected[0]
    local_tag = expected[1]
    missing_tag = expected[2]
    pub_tags = expected[3:]

    global_lines = [
        "[SLWD version=1.0]",
        "_EN=Variables",
        "+GN=VAR_GLOBAL\tGVT=GlobalNamespace",
        *(f"++D=BOOL\tN={t}\tNP=PublicationOnly\tG=VAR_GLOBAL" for t in pub_tags),
        f"++D=BOOL\tN={unpub_tag}\tG=VAR_GLOBAL",
    ]
    local_lines = [
        "[SLWD version=1.0]",
        "_EN=Variables",
        "+GN=VAR\tGVT=DefaultGroup",
        f"++D=BOOL\tN={local_tag}\tG=VAR",
    ]
    smc2 = _write_synthetic_smc2(
        tmp_path / "slwd_case.smc2",
        {
            "project.oem": _make_minimal_oem("33333333-3333-3333-3333-333333333333"),
            "globals.slwd": "\n".join(global_lines) + "\n",
            "33333333-3333-3333-3333-333333333333.slwd": "\n".join(local_lines) + "\n",
        },
    )

    report = check_contract(Project(smc2), profile=profile)
    assert report["ok"] is False
    assert report["unpublished"] == [unpub_tag]
    assert report["local_only"] == [local_tag]
    assert report["missing"] == [missing_tag]
    assert report["published_count"] == len(pub_tags)


def test_config_override_json_and_export_contract_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    profile = "Standard (HMI_*)"
    # Remap cmd_mc_en -> Custom_MC_En and leave standard HMI_Cmd_MCEnable absent.
    global_vars = []
    for key, tag in TAG_PROFILES[profile].items():
        if key == "cmd_mc_en":
            global_vars.append(("Custom_MC_En", "BOOL", "PublicationOnly"))
        else:
            global_vars.append((tag, "BOOL", "PublicationOnly"))

    smc2 = _write_synthetic_smc2(
        tmp_path / "override.smc2",
        {
            "project.oem": _make_minimal_oem("44444444-4444-4444-4444-444444444444"),
            "global.xml": _make_xml_var_table("VAR_GLOBAL", global_vars),
        },
    )
    cfg = tmp_path / "softhmi_config.json"
    cfg.write_text(
        json.dumps(
            {
                "tag_profile": profile,
                "tag_map": {"cmd_mc_en": "Custom_MC_En"},
            }
        ),
        encoding="utf-8",
    )
    export_path = tmp_path / "contract_out.json"

    rc = smc2_tool.main(
        [
            "check-contract",
            str(smc2),
            "--config",
            str(cfg),
            "--json",
            "--export-contract",
            str(export_path),
        ]
    )
    assert rc == 0
    stdout_json = json.loads(capsys.readouterr().out)
    assert stdout_json["ok"] is True
    assert stdout_json["profile"] == profile
    assert export_path.is_file()
    saved_json = json.loads(export_path.read_text(encoding="utf-8"))
    assert saved_json == stdout_json

    # Without --force, overwriting must fail with exit code 1.
    rc_clobber = smc2_tool.main(
        [
            "check-contract",
            str(smc2),
            "--config",
            str(cfg),
            "--export-contract",
            str(export_path),
        ]
    )
    assert rc_clobber == 1
    assert "already exists" in capsys.readouterr().err

    # With --force, overwriting succeeds.
    rc_force = smc2_tool.main(
        [
            "check-contract",
            str(smc2),
            "--config",
            str(cfg),
            "--export-contract",
            str(export_path),
            "--force",
        ]
    )
    assert rc_force == 0


def test_unknown_profile_raises_smc2_error(tmp_path: Path) -> None:
    smc2 = _write_synthetic_smc2(
        tmp_path / "empty.smc2",
        {
            "project.oem": _make_minimal_oem("55555555-5555-5555-5555-555555555555"),
            "global.xml": _make_xml_var_table("VAR_GLOBAL", []),
        },
    )
    with pytest.raises(Smc2Error, match="Unknown tag profile"):
        check_contract(Project(smc2), profile="NonExistentProfile")


@pytest.mark.parametrize("sample_name", ["F7_Val_Mixed_ST_LD.smc2", "F7_Val_ST_Only.smc2"])
def test_real_sample_smoke(sample_name: str) -> None:
    sample_path = SAMPLES_DIR / sample_name
    if not sample_path.is_file():
        pytest.skip(f"Sample not present: {sample_path}")
    report = check_contract(Project(sample_path))
    assert isinstance(report["ok"], bool)
    assert report["total"] == len(TAG_PROFILES[DEFAULT_TAG_PROFILE])
    assert len(report["entries"]) == report["total"]
    text = format_contract_report(report)
    assert "Contract Check [" in text
