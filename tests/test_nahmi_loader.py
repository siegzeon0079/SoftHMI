"""Synthetic unit tests for NA-HMI layout loader and PySide6 canvas renderer."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from nahmi_canvas import LampIndicatorWidget, NahmiLayoutWidget
from nahmi_loader import (
    classify_widget_kind,
    color_to_hex,
    extract_simple_tag_name,
    load_nahmi_layout,
)


def _get_qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def _write_synthetic_smc2(path: Path) -> Path:
    oem_xml = """<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" subtype="" id="00000000-0000-0000-0000-000000000001" name="SynthHmiProject">
    <ChildEntities>
      <Entity type="HmiPage" subtype="GraphicalPage" id="11111111-1111-1111-1111-111111111111" name="MainPage" />
      <Entity type="HmiPage" subtype="GraphicalPage" id="22222222-2222-2222-2222-222222222222" name="DiagPage" />
      <Entity type="HmiPage" subtype="VisualBasicPage" id="33333333-3333-3333-3333-333333333333" name="MainPageVB" />
    </ChildEntities>
  </Entity>
</sysmac>
"""
    loc_xml = """<?xml version="1.0" encoding="utf-8"?>
<LocalisationResourcesModel>
  <Items>
    <Item Key="LOC_START" Value="Go Diag" />
  </Items>
</LocalisationResourcesModel>
"""
    vb_xml = """<?xml version="1.0" encoding="utf-8"?>
<CodeEditorModel>
  <CodingLanguageName>VBNET</CodingLanguageName>
  <Text>Sub RunSomething()
    MsgBox("never execute")
End Sub</Text>
</CodeEditorModel>
"""
    # MainPage exercises legacy {c: int32}, WPF {A,R,G,B}, ChildControls, nested IagControls,
    # Events/Actions (ShowPage, ResetVariable, CallSubroutine), and Animations (OnColor).
    main_page = {
        "Name": "MainPage",
        "PageIndex": 0,
        "Width": 800,
        "Height": 480,
        "PageType": "Standard",
        "BackgroundPage": "BasePage",
        "Background": {"A": 255, "R": 30, "G": 41, "B": 59},
        "ChildControls": [
            {
                "Name": "BtnGoDiag",
                "ResourceKey": "Omron.StandardControls.Button",
                "Left": 20,
                "Top": 20,
                "Width": 140,
                "Height": 44,
                "Text": "LOC_START",
                "Fill": {"c": -13158592},  # #373740
                "Stroke": {"A": 255, "R": 100, "G": 116, "B": 139},
                "Events": [
                    {
                        "Name": "Click",
                        "ResourceKey": "Omron.StandardEvents.Click",
                        "Actions": [
                            {
                                "Name": "Nav",
                                "ResourceKey": "Omron.StandardActions.ShowPage",
                                "PageName": "DiagPage",
                            }
                        ],
                    }
                ],
            },
            {
                "Name": "BtnResetFault",
                "ResourceKey": "Omron.StandardControls.Button",
                "Left": 180,
                "Top": 20,
                "Width": 140,
                "Height": 44,
                "Text": "Reset",
                "Events": [
                    {
                        "Name": "Release",
                        "ResourceKey": "Omron.StandardEvents.Release",
                        "Actions": [
                            {
                                "Name": "ResetAct",
                                "ResourceKey": "Omron.StandardActions.ResetVariable",
                                "VariableName": {"Id": "a1", "Name": "FaultFlag"},
                            }
                        ],
                    }
                ],
            },
            {
                "Name": "BtnVbStub",
                "ResourceKey": "Omron.StandardControls.Button",
                "Left": 340,
                "Top": 20,
                "Width": 140,
                "Height": 44,
                "Text": "VB Action",
                "Events": [
                    {
                        "Name": "Click",
                        "ResourceKey": "Omron.StandardEvents.Click",
                        "Actions": [
                            {
                                "Name": "CallVb",
                                "ResourceKey": "Omron.StandardActions.CallSubroutine",
                                "SubroutineName": "RunSomething",
                            }
                        ],
                    }
                ],
            },
            {
                "Name": "IagGroup",
                "ResourceKey": "Omron.StandardControls.Container",
                "Left": 20,
                "Top": 100,
                "Width": 400,
                "Height": 120,
                "IagControls": [
                    {
                        "Name": "RunLamp",
                        "ResourceKey": "Omron.StandardControls.Indicator",
                        "Left": 10,
                        "Top": 15,
                        "Width": 60,
                        "Height": 60,
                        "Text": "OFF",
                        "TextOn": "ON",
                        "Fill": {"A": 255, "R": 71, "G": 85, "B": 105},
                        "Variable": {"Id": "v1", "Name": "MotorRun"},
                        "Animations": [
                            {
                                "ResourceKey": "ColorAnimation",
                                "Expression": "MotorRun",
                                "OnColor": {"A": 255, "R": 16, "G": 185, "B": 129},
                            }
                        ],
                    },
                    {
                        "Name": "SpeedDisp",
                        "ResourceKey": "Omron.StandardControls.DataDisplay",
                        "Left": 90,
                        "Top": 20,
                        "Width": 150,
                        "Height": 40,
                        "Expression": "AxisSpeed",
                    },
                ],
            },
        ],
    }

    diag_page = {
        "Name": "DiagPage",
        "PageIndex": 1,
        "Width": 800,
        "Height": 480,
        "ChildControls": [
            {
                "Name": "BtnBack",
                "ResourceKey": "Omron.StandardControls.Button",
                "Left": 20,
                "Top": 20,
                "Width": 120,
                "Height": 40,
                "Text": "Close",
                "Events": [
                    {
                        "Name": "Click",
                        "ResourceKey": "Omron.StandardEvents.Click",
                        "Actions": [
                            {
                                "Name": "CloseAct",
                                "ResourceKey": "Omron.StandardActions.ClosePage",
                            }
                        ],
                    }
                ],
            }
        ],
    }

    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("proj/root.oem", oem_xml)
        zf.writestr("proj/loc.xml", loc_xml)
        zf.writestr("proj/11111111-1111-1111-1111-111111111111.xml", json.dumps(main_page))
        zf.writestr("proj/22222222-2222-2222-2222-222222222222.xml", json.dumps(diag_page))
        zf.writestr("proj/33333333-3333-3333-3333-333333333333.xml", vb_xml)
        # Nested ZIP disguised as .xml (Safety_SL5x00 pattern) must be skipped cleanly
        zf.writestr("proj/safety_nested.xml", b"PK\x03\x04\x14\x00\x00\x00fake-nested")
    return path


def test_color_and_helper_functions() -> None:
    assert color_to_hex("#abc") == "#AABBCC"
    assert color_to_hex("#FF10B981") == "#10B981"
    assert color_to_hex({"c": 0xFF112233}) == "#112233"
    assert color_to_hex({"A": 255, "R": 16, "G": 185, "B": 129}) == "#10B981"
    assert color_to_hex("not-a-color") == ""
    assert classify_widget_kind("Omron.StandardControls.Button") == "Button"
    assert classify_widget_kind("Omron.StandardControls.Indicator") == "Indicator"
    assert classify_widget_kind("Omron.StandardControls.DataDisplay") == "DataDisplay"
    assert extract_simple_tag_name("Motor_Run.Status") == "Motor_Run.Status"
    assert extract_simple_tag_name("A + B > 5") == ""


def test_load_nahmi_layout_schemas(tmp_path: Path) -> None:
    smc2 = _write_synthetic_smc2(tmp_path / "synth_nahmi.smc2")
    layout = load_nahmi_layout(smc2)

    assert layout.project_name == "SynthHmiProject"
    assert layout.has_vb is True
    assert layout.vb_page_count == 1
    assert layout.vb_page_names == ["MainPageVB"]
    assert layout.warnings == []
    assert [s.name for s in layout.screens] == ["MainPage", "DiagPage"]

    main = layout.screens[0]
    assert main.background == "#1E293B"
    assert main.page_type == "Standard"
    assert main.background_page == "BasePage"

    by_name = {c.name: c for c in main.controls}
    assert set(["BtnGoDiag", "BtnResetFault", "BtnVbStub", "IagGroup", "RunLamp", "SpeedDisp"]).issubset(by_name)

    # Localisation resolved
    assert by_name["BtnGoDiag"].text == "Go Diag"
    assert by_name["BtnGoDiag"].fill == "#373740"
    assert by_name["BtnGoDiag"].stroke == "#64748B"

    # Nested IagControls offset accumulated (20+10=30, 100+15=115)
    lamp = by_name["RunLamp"]
    assert lamp.left == 30.0
    assert lamp.top == 115.0
    assert lamp.variable_name == "MotorRun"
    assert lamp.text_on == "ON"
    assert lamp.animations[0].on_color == "#10B981"

    disp = by_name["SpeedDisp"]
    assert disp.expression == "AxisSpeed"


def test_nahmi_canvas_navigation_actions_and_tag_poll(tmp_path: Path) -> None:
    _get_qapp()
    smc2 = _write_synthetic_smc2(tmp_path / "synth_nahmi.smc2")
    layout = load_nahmi_layout(smc2)

    tags: dict[str, object] = {"MotorRun": False, "AxisSpeed": 123.45, "FaultFlag": True}
    writes: list[tuple[str, object]] = []

    def read_tag(name: str) -> object:
        return tags.get(name)

    def write_tag(name: str, value: object) -> None:
        writes.append((name, value))
        tags[name] = value

    viewer = NahmiLayoutWidget(layout, read_tag=read_tag, write_tag=write_tag, poll_interval_ms=60_000)
    viewer.resize(800, 520)
    assert viewer.stack.currentIndex() == 0

    main_canvas = viewer.current_canvas()
    assert main_canvas is not None

    # Initial poll updates DataDisplay and LampIndicatorWidget
    viewer.poll_tags()
    lamp_widget = main_canvas.widgets_for_control("RunLamp")[0]
    disp_widget = main_canvas.widgets_for_control("SpeedDisp")[0]
    assert isinstance(lamp_widget, LampIndicatorWidget)
    assert isinstance(disp_widget, QLabel)
    assert lamp_widget.is_on is False
    assert lamp_widget.current_color_hex() == "#475569"
    assert disp_widget.text() == "123.45"

    # Flip MotorRun -> True and re-poll
    tags["MotorRun"] = True
    viewer.poll_tags()
    assert lamp_widget.is_on is True
    assert lamp_widget.current_color_hex() == "#10B981"

    # ResetVariable button writes False via tag callback
    btn_reset = main_canvas.widgets_for_control("BtnResetFault")[0]
    assert isinstance(btn_reset, QPushButton)
    btn_reset.click()
    assert ("FaultFlag", False) in writes
    assert tags["FaultFlag"] is False

    # CallSubroutine button is flagged as read-only VB stub and never crashes
    btn_vb = main_canvas.widgets_for_control("BtnVbStub")[0]
    assert isinstance(btn_vb, QPushButton)
    assert btn_vb.property("vbStub") is True
    assert "VB Stub" in btn_vb.toolTip()
    btn_vb.click()
    assert "never executed" in viewer.lbl_status.text()

    # ShowPage / ClosePage navigation stack
    btn_go = main_canvas.widgets_for_control("BtnGoDiag")[0]
    assert isinstance(btn_go, QPushButton)
    btn_go.click()
    assert viewer.stack.currentIndex() == 1
    assert viewer.btn_back.isEnabled() is True

    diag_canvas = viewer.current_canvas()
    assert diag_canvas is not None
    btn_back = diag_canvas.widgets_for_control("BtnBack")[0]
    assert isinstance(btn_back, QPushButton)
    btn_back.click()
    assert viewer.stack.currentIndex() == 0
    assert viewer.btn_back.isEnabled() is False

    viewer.close()


def test_t91_visual_polish_fixes(tmp_path: Path) -> None:
    _get_qapp()
    oem_xml = """<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" subtype="" id="00000000-0000-0000-0000-000000000001" name="PolishTest">
    <ChildEntities>
      <Entity type="HmiPage" subtype="GraphicalPage" id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa" name="PopupKeypad" />
    </ChildEntities>
  </Entity>
</sysmac>
"""
    popup_page = {
        "Name": "PopupKeypad",
        "PageIndex": 0,
        "Width": None,
        "Height": None,
        "ChildControls": [
            {
                "Name": "LabelPlain",
                "ResourceKey": "Omron.StandardControls.Label",
                "Left": None,
                "Top": None,
                "Width": None,
                "Height": None,
                "Text": "Status:",
            },
            {
                "Name": "HairlineV",
                "ResourceKey": "Omron.StandardControls.Rectangle",
                "Left": 100,
                "Top": 0,
                "Width": 1,
                "Height": 300,
                "Fill": {"A": 255, "R": 148, "G": 163, "B": 184},
            },
            {
                "Name": "IagWrap",
                "ResourceKey": "Omron.StandardControls.Container",
                "Left": 0,
                "Top": 0,
                "Width": 200,
                "Height": 200,
                "IagControls": [
                    {
                        "Name": "NegPartial",
                        "ResourceKey": "Omron.StandardControls.DataDisplay",
                        "Left": -100,
                        "Top": 10,
                        "Width": 160,
                        "Height": 30,
                    },
                    {
                        "Name": "NegHidden",
                        "ResourceKey": "Omron.StandardControls.Label",
                        "Left": -250,
                        "Top": 10,
                        "Width": 50,
                        "Height": 20,
                        "Text": "Off",
                    },
                ],
            },
        ],
    }

    smc2 = tmp_path / "t91_polish.smc2"
    with zipfile.ZipFile(smc2, "w") as zf:
        zf.writestr("proj/root.oem", oem_xml)
        zf.writestr("proj/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa.xml", json.dumps(popup_page))

    layout = load_nahmi_layout(smc2)
    screen = layout.screens[0]

    # Unsized page derives logical dimensions from positive child bounding boxes + margin
    assert 200 <= screen.width < 1280
    assert 300 <= screen.height < 800

    viewer = NahmiLayoutWidget(layout, poll_interval_ms=60_000)
    viewer.resize(int(screen.width), int(screen.height))
    canvas = viewer.current_canvas()
    assert canvas is not None

    # Label with no fill/stroke renders transparently with no border
    lbl = canvas.widgets_for_control("LabelPlain")[0]
    assert isinstance(lbl, QLabel)
    assert "background: transparent" in lbl.styleSheet()
    assert "border: none" in lbl.styleSheet()
    assert lbl.parent() is canvas._page_frame

    # 1x300 hairline Rectangle keeps 1px width and no border
    hairline = canvas.widgets_for_control("HairlineV")[0]
    assert hairline.width() == 1
    assert "border: none" in hairline.styleSheet()

    # Negative-coordinate child wholly outside canvas is hidden; partial is clipped by _page_frame
    neg_hidden = canvas.widgets_for_control("NegHidden")[0]
    neg_partial = canvas.widgets_for_control("NegPartial")[0]
    assert neg_hidden.isHidden() is True
    assert neg_partial.parent() is canvas._page_frame

    viewer.close()


def test_t93_filter_non_visual_and_uuid_fallback(tmp_path: Path) -> None:
    _get_qapp()
    known_guid = "12345678-1234-1234-1234-1234567890ab"
    unknown_guid = "abcdef01-2345-6789-abcd-ef0123456789"
    oem_xml = """<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" subtype="" id="00000000-0000-0000-0000-000000000001" name="FilterTest">
    <ChildEntities>
      <Entity type="HmiPage" subtype="GraphicalPage" id="11111111-1111-1111-1111-111111111111" name="RealPage" />
      <Entity type="HmiPage" subtype="GraphicalPage" id="22222222-2222-2222-2222-222222222222" name="Global Events" />
      <Entity type="AlarmGroup" subtype="SubAlarmGroup" id="33333333-3333-3333-3333-333333333333" name="Group0" />
    </ChildEntities>
  </Entity>
</sysmac>
"""
    loc_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<LocalisationResourcesModel>
  <Strings>
    <Entry>
      <Key>{known_guid}</Key>
      <Value>Export USB</Value>
    </Entry>
  </Strings>
</LocalisationResourcesModel>
"""
    real_page = {
        "Name": "RealPage",
        "PageIndex": 0,
        "Width": 640,
        "Height": 480,
        "ChildControls": [
            {
                "Name": "Button_USB",
                "ResourceKey": "Omron.StandardControls.Button",
                "Left": 10,
                "Top": 10,
                "Width": 72,
                "Height": 32,
                "Text": known_guid.upper(),
            },
            {
                "Name": "Button_FTP",
                "ResourceKey": "Omron.StandardControls.Button",
                "Left": 100,
                "Top": 10,
                "Width": 72,
                "Height": 32,
                "Text": unknown_guid,
            },
            {
                "Name": "FallbackLamp",
                "ResourceKey": "Omron.StandardControls.Indicator",
                "Left": 200,
                "Top": 10,
                "Width": 40,
                "Height": 40,
                "Variable": {"Id": "l1", "Name": "LampTag"},
            },
        ],
    }
    empty_global_events = {
        "Name": "Global Events",
        "PageIndex": 1,
        "Width": None,
        "Height": None,
        "ChildControls": [],
    }
    alarm_group = {
        "Name": "Group0",
        "PageElementIdentifier": "ag-0",
        "Alarms": [],
    }

    smc2 = tmp_path / "t93_filter.smc2"
    with zipfile.ZipFile(smc2, "w") as zf:
        zf.writestr("proj/root.oem", oem_xml)
        zf.writestr("proj/loc.xml", loc_xml)
        zf.writestr("proj/11111111-1111-1111-1111-111111111111.xml", json.dumps(real_page))
        zf.writestr("proj/22222222-2222-2222-2222-222222222222.xml", json.dumps(empty_global_events))
        zf.writestr("proj/33333333-3333-3333-3333-333333333333.xml", json.dumps(alarm_group))

    layout = load_nahmi_layout(smc2)
    assert [s.name for s in layout.screens] == ["RealPage"]

    viewer = NahmiLayoutWidget(layout, read_tag=lambda n: True if n == "LampTag" else None, poll_interval_ms=60_000)
    canvas = viewer.current_canvas()
    assert canvas is not None

    # Known GUID resolves case-insensitively to localized text
    btn_usb = canvas.widgets_for_control("Button_USB")[0]
    assert isinstance(btn_usb, QPushButton)
    assert btn_usb.text() == "Export USB"

    # Unresolved GUID never displays raw UUID on widget face; falls back to control.name
    btn_ftp = canvas.widgets_for_control("Button_FTP")[0]
    assert isinstance(btn_ftp, QPushButton)
    assert btn_ftp.text() == "Button_FTP"
    assert unknown_guid not in btn_ftp.text()
    assert unknown_guid in btn_ftp.toolTip()

    # Fallback indicator color is softened (not harsh neon #10B981)
    viewer.poll_tags()
    lamp = canvas.widgets_for_control("FallbackLamp")[0]
    assert isinstance(lamp, LampIndicatorWidget)
    assert lamp.is_on is True
    assert lamp.current_color_hex() != "#10B981"

    viewer.close()


def test_t94_rotation_angle_orthogonal_layout(tmp_path: Path) -> None:
    _get_qapp()
    from nahmi_canvas import RotatedLabelWidget

    oem_xml = """<?xml version="1.0" encoding="utf-8"?>
<sysmac schemaVersion="1">
  <Entity type="Solution" subtype="" id="00000000-0000-0000-0000-000000000001" name="RotTest">
    <ChildEntities>
      <Entity type="HmiPage" subtype="GraphicalPage" id="11111111-1111-1111-1111-111111111111" name="GraphPage" />
    </ChildEntities>
  </Entity>
</sysmac>
"""
    graph_page = {
        "Name": "GraphPage",
        "PageIndex": 0,
        "Width": 800,
        "Height": 700,
        "ChildControls": [
            {
                "Name": "XY_Graph",
                "ResourceKey": "Omron.StandardControls.Container",
                "Left": 130,
                "Top": 30,
                "Width": 500,
                "Height": 640,
                "IagControls": [
                    {
                        "Name": "Y_Axis_Label",
                        "ResourceKey": "Omron.StandardControls.DataDisplay",
                        "Left": -285,
                        "Top": 305,
                        "Width": 600,
                        "Height": 30,
                        "RotationAngle": -90,
                        "Text": "Y Axis",
                        "Variable": {"Id": "y1", "Name": "YLabelTag"},
                    }
                ],
            }
        ],
    }

    smc2 = tmp_path / "t94_rotation.smc2"
    with zipfile.ZipFile(smc2, "w") as zf:
        zf.writestr("proj/root.oem", oem_xml)
        zf.writestr("proj/11111111-1111-1111-1111-111111111111.xml", json.dumps(graph_page))

    layout = load_nahmi_layout(smc2)
    by_name = {c.name: c for c in layout.screens[0].controls}
    y_ctrl = by_name["Y_Axis_Label"]
    assert y_ctrl.rotation_angle == -90.0

    viewer = NahmiLayoutWidget(layout, read_tag=lambda n: "Pressure (kPa)" if n == "YLabelTag" else None, poll_interval_ms=60_000)
    viewer.resize(800, 740)
    canvas = viewer.current_canvas()
    assert canvas is not None
    canvas.setGeometry(0, 0, 800, 700)
    canvas._relayout()

    y_widget = canvas.widgets_for_control("Y_Axis_Label")[0]
    assert isinstance(y_widget, RotatedLabelWidget)
    assert y_widget.isHidden() is False
    assert y_widget.x() == 130
    assert y_widget.y() == 50
    assert y_widget.width() == 30
    assert y_widget.height() == 600
    assert y_widget.width() < y_widget.height()
    assert "RotationAngle: -90°" in y_widget.toolTip()

    viewer.poll_tags()
    assert y_widget.text() == "Pressure (kPa)"

    viewer.close()
