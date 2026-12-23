"""Pure-Python SVG renderer for Sysmac Studio ``.smc2`` Ladder Diagram sections.

Supports both Sysmac Studio Ladder encodings:
- v1.30–v1.32 XML ``<LadderDiagram>`` (``DataContractSerializer`` + ``<ReduceSizeFormat />``)
- v1.40–v1.60 NDJSON (``CLs`` + ``VLs`` grid coordinates)

Zero third-party dependencies: uses only the Python standard library so it runs
headlessly in CLI, CI, and can be loaded directly into PySide6 ``QSvgWidget``.
"""

from __future__ import annotations

import html
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

_XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
_XSI_TYPE = f"{{{_XSI_NS}}}type"
_XSI_NIL = f"{{{_XSI_NS}}}nil"

# Layout constants (px)
_MARGIN_X = 24
_HEADER_H = 52
_RUNG_GAP = 22
_GUTTER_W = 42
_RAIL_PAD = 18
_CONTACT_W = 140
_COIL_W = 140
_ROW_H = 64
_PIN_ROW_H = 22
_FB_MIN_W = 136
_FB_HEADER_H = 26
_FB_PAD_BOTTOM = 12
_PIN_LABEL_GAP = 10
_CHAR_W = 7.6
_MONO_CHAR_W = 7.6


@dataclass
class PinWire:
    """A single input or output pin on an FB/FN block."""

    pin_name: str
    var_name: str = ""
    is_power: bool = False
    is_input: bool = True


@dataclass
class LadderNode:
    """Visual element placed on a rung grid."""

    node_id: str
    kind: str  # contact | coil | fb | fn | inline_st | hline | unknown
    label: str = ""
    definition: str = ""
    nc: bool = False
    pos_edge: bool = False
    neg_edge: bool = False
    set_coil: bool = False
    reset_coil: bool = False
    negated_coil: bool = False
    in_pins: list[PinWire] = field(default_factory=list)
    out_pins: list[PinWire] = field(default_factory=list)
    inline_st_text: str = ""
    col: int = 0
    row: int = 0
    # Computed pixel geometry (filled during layout)
    x: float = 0.0
    y: float = 0.0  # input power-line Y coordinate
    out_y: float = 0.0  # output power-line Y coordinate (may differ from y on FB/FN)
    w: float = 0.0
    h: float = 0.0
    left_label_w: float = 0.0
    right_label_w: float = 0.0
    box_top_offset: float = 0.0  # distance from power-line Y to top of FB/FN box
    box_bottom_offset: float = 0.0  # distance from power-line Y to bottom of FB/FN box


@dataclass
class VerticalBus:
    """An orthogonal vertical branch/merge wire at a grid column boundary."""

    col_boundary: int  # boundary index: 0 = left rail, k = right edge of col k-1
    row_top: int
    row_bottom: int


@dataclass
class RungModel:
    """Parsed, laid-out representation of a single Ladder rung."""

    index: int
    comment: str
    nodes: list[LadderNode] = field(default_factory=list)
    # Power-flow edges between node_ids (or "__LRAIL__" / "__RRAIL__")
    edges: list[tuple[str, str]] = field(default_factory=list)
    # Explicit vertical buses (populated directly for NDJSON, inferred for XML)
    v_buses: list[VerticalBus] = field(default_factory=list)
    # Number of logical columns (0 .. num_cols-1)
    num_cols: int = 1
    num_rows: int = 1


# ---------------------------------------------------------------------------
# XML Ladder parser (v1.30–v1.32)
# ---------------------------------------------------------------------------


def _extract_xml_rung(rung_el: ET.Element, idx: int) -> RungModel:
    comment = (rung_el.findtext("Comment") or "").strip()
    children_el = rung_el.find("Elements")
    if children_el is None:
        return RungModel(index=idx, comment=comment)

    elements_by_id: dict[str, ET.Element] = {}
    elem_order: dict[str, int] = {}
    elem_types: dict[str, str] = {}
    left_rail_id: str | None = None
    right_rail_id: str | None = None

    for order_i, el in enumerate(children_el):
        etype = el.attrib.get(_XSI_TYPE, "")
        eid = (el.findtext("Id") or "").strip()
        if not eid:
            continue
        elements_by_id[eid] = el
        elem_order[eid] = order_i
        elem_types[eid] = etype
        if etype == "LeftPowerRail":
            left_rail_id = eid
        elif etype == "RightPowerRail":
            right_rail_id = eid

    # Collect directed edges: (src_id, src_pin, tgt_id, tgt_pin, src_power, tgt_power)
    raw_edges: list[tuple[str, str, str, str, bool, bool]] = []
    seen_edges: set[tuple[str, str, str, str]] = set()

    def _add_edge(
        s_id: str,
        s_pin: str,
        t_id: str,
        t_pin: str,
        s_pwr: bool,
        t_pwr: bool,
    ) -> None:
        key = (s_id, s_pin, t_id, t_pin)
        if key not in seen_edges and s_id and t_id:
            seen_edges.add(key)
            raw_edges.append((s_id, s_pin, t_id, t_pin, s_pwr, t_pwr))

    for eid, el in elements_by_id.items():
        cp_list = el.find("ConnectionPoints")
        if cp_list is None:
            continue
        for cp in cp_list:
            if cp.attrib.get(_XSI_NIL) == "true":
                continue
            is_in = (cp.findtext("IsInputConnection") or "").lower() == "true"
            self_pin = (cp.findtext("Name") or "").strip()
            self_pwr = (cp.findtext("PowerPin") or "").lower() == "true"
            edges_el = cp.find("Edges")
            if edges_el is None:
                continue
            for edge in edges_el:
                src = edge.find("Source")
                tgt = edge.find("Target")
                if is_in and src is not None and src.attrib.get(_XSI_NIL) != "true":
                    s_id = (src.findtext("Id") or "").strip()
                    s_pin = (src.findtext("Name") or "").strip()
                    s_pwr = (src.findtext("PowerPin") or "").lower() == "true"
                    _add_edge(s_id, s_pin, eid, self_pin, s_pwr, self_pwr)
                if not is_in and tgt is not None and tgt.attrib.get(_XSI_NIL) != "true":
                    t_id = (tgt.findtext("Id") or "").strip()
                    t_pin = (tgt.findtext("Name") or "").strip()
                    t_pwr = (tgt.findtext("PowerPin") or "").lower() == "true"
                    _add_edge(eid, self_pin, t_id, t_pin, self_pwr, t_pwr)

    # Map VariableElements to their connected FB/FN pins
    var_to_fb_in: dict[str, dict[str, str]] = {}  # fb_id -> {var_el_id: pin_name}
    var_to_fb_out: dict[str, dict[str, str]] = {}  # fb_id -> {var_el_id: pin_name}
    pwr_pin_in: dict[str, str] = {}  # fb_id -> input power pin name
    pwr_pin_out: dict[str, str] = {}  # fb_id -> output power pin name

    power_edges: list[tuple[str, str]] = []
    for s_id, s_pin, t_id, t_pin, s_pwr, t_pwr in raw_edges:
        s_type = elem_types.get(s_id, "")
        t_type = elem_types.get(t_id, "")
        if s_type == "VariableElement" and t_type in ("FunctionBlockElement", "FunctionElement"):
            var_to_fb_in.setdefault(t_id, {})[s_id] = t_pin
            continue
        if t_type == "VariableElement" and s_type in ("FunctionBlockElement", "FunctionElement"):
            var_to_fb_out.setdefault(s_id, {})[t_id] = s_pin
            continue
        # Record power-pin names on FB/FN blocks
        if t_type in ("FunctionBlockElement", "FunctionElement") and t_pin:
            if t_pwr or t_id not in pwr_pin_in:
                pwr_pin_in[t_id] = t_pin
        if s_type in ("FunctionBlockElement", "FunctionElement") and s_pin:
            if s_pwr or s_id not in pwr_pin_out:
                pwr_pin_out[s_id] = s_pin
        power_edges.append((s_id, t_id))

    # Build LadderNode objects for all non-rail, non-VariableElement, non-Connection elements
    nodes_by_id: dict[str, LadderNode] = {}
    connection_ids: set[str] = set()

    for eid, el in elements_by_id.items():
        etype = elem_types[eid]
        if etype in ("LeftPowerRail", "RightPowerRail", "VariableElement"):
            continue
        if etype == "Connection":
            connection_ids.add(eid)
            continue

        if etype == "Contact":
            nodes_by_id[eid] = LadderNode(
                node_id=eid,
                kind="contact",
                label=(el.findtext("Variable") or "").strip(),
                nc=(el.findtext("NormallyClosed") or "").lower() == "true",
                pos_edge=(el.findtext("PositiveTransitionSensing") or "").lower() == "true",
                neg_edge=(el.findtext("NegativeTransitionSensing") or "").lower() == "true",
            )
        elif etype == "Coil":
            nodes_by_id[eid] = LadderNode(
                node_id=eid,
                kind="coil",
                label=(el.findtext("Variable") or "").strip(),
                set_coil=(el.findtext("Set") or "").lower() == "true",
                reset_coil=(el.findtext("Reset") or "").lower() == "true",
                negated_coil=(el.findtext("Negated") or "").lower() == "true",
            )
        elif etype in ("FunctionBlockElement", "FunctionElement"):
            is_fb = etype == "FunctionBlockElement"
            inst = (el.findtext("Name") or "").strip()
            defn = (el.findtext("Definition") or inst).strip() if is_fb else inst
            in_pins: list[PinWire] = []
            out_pins: list[PinWire] = []
            in_map = var_to_fb_in.get(eid, {})
            out_map = var_to_fb_out.get(eid, {})

            # Walk ConnectionPoints in exact Sysmac pin order
            cp_list = el.find("ConnectionPoints")
            if cp_list is not None:
                for cp in cp_list:
                    if cp.attrib.get(_XSI_NIL) == "true":
                        ref_id = (cp.findtext("Id") or "").strip()
                        if ref_id in in_map:
                            var_txt = (elements_by_id[ref_id].findtext("Variable") or "").strip()
                            in_pins.append(PinWire(pin_name=in_map[ref_id], var_name=var_txt, is_input=True))
                        elif ref_id in out_map:
                            var_txt = (elements_by_id[ref_id].findtext("Variable") or "").strip()
                            out_pins.append(PinWire(pin_name=out_map[ref_id], var_name=var_txt, is_input=False))
                        else:
                            # Power pin stub (connected to Contact, Connection, Coil, or PowerRail)
                            ref_type = elem_types.get(ref_id, "")
                            if ref_id == right_rail_id or ref_type == "Coil":
                                out_pins.append(
                                    PinWire(
                                        pin_name=pwr_pin_out.get(eid, "ENO" if not is_fb else "Out"),
                                        is_power=True,
                                        is_input=False,
                                    )
                                )
                            elif ref_id == left_rail_id or ref_type in ("Contact", "Connection"):
                                in_pins.append(
                                    PinWire(
                                        pin_name=pwr_pin_in.get(eid, "EN" if not is_fb else "Enable"),
                                        is_power=True,
                                        is_input=True,
                                    )
                                )
                            else:
                                # Fallback based on direction in power_edges
                                if any(s == ref_id and t == eid for s, t in power_edges):
                                    in_pins.append(
                                        PinWire(
                                            pin_name=pwr_pin_in.get(eid, "EN"),
                                            is_power=True,
                                            is_input=True,
                                        )
                                    )
                                elif any(s == eid and t == ref_id for s, t in power_edges):
                                    out_pins.append(
                                        PinWire(
                                            pin_name=pwr_pin_out.get(eid, "ENO"),
                                            is_power=True,
                                            is_input=False,
                                        )
                                    )
                    else:
                        # Non-nil ConnectionPoint (e.g. ENO on FunctionElement targeting RightPowerRail)
                        is_in = (cp.findtext("IsInputConnection") or "").lower() == "true"
                        pname = (cp.findtext("Name") or "").strip()
                        is_pwr = (cp.findtext("PowerPin") or "").lower() == "true"
                        if is_in:
                            in_pins.append(PinWire(pin_name=pname or "EN", is_power=is_pwr, is_input=True))
                        else:
                            out_pins.append(PinWire(pin_name=pname or "ENO", is_power=is_pwr, is_input=False))

            # Ensure power pins exist if missing
            if not any(p.is_power for p in in_pins):
                in_pins.insert(0, PinWire(pin_name=pwr_pin_in.get(eid, "EN"), is_power=True, is_input=True))
            if not any(p.is_power for p in out_pins):
                out_pins.insert(0, PinWire(pin_name=pwr_pin_out.get(eid, "ENO"), is_power=True, is_input=False))

            nodes_by_id[eid] = LadderNode(
                node_id=eid,
                kind="fb" if is_fb else "fn",
                label=inst if is_fb else "",
                definition=defn,
                in_pins=in_pins,
                out_pins=out_pins,
            )
        elif etype == "InlineST":
            st_txt = (el.findtext("Text") or el.findtext("Program") or "").strip()
            nodes_by_id[eid] = LadderNode(
                node_id=eid,
                kind="inline_st",
                label="Inline ST",
                inline_st_text=st_txt,
            )
        else:
            lbl = (el.findtext("Variable") or el.findtext("Name") or etype).strip()
            nodes_by_id[eid] = LadderNode(
                node_id=eid,
                kind="unknown",
                label=lbl,
                definition=etype,
            )

    # Collapse Connection junction nodes into direct edges (keeping track of fan-in/fan-out)
    adj_all: dict[str, list[str]] = {}
    rev_all: dict[str, list[str]] = {}
    for s, t in power_edges:
        adj_all.setdefault(s, []).append(t)
        rev_all.setdefault(t, []).append(s)

    def _expand_targets(nid: str, visited: set[str] | None = None) -> list[str]:
        if visited is None:
            visited = set()
        if nid in visited:
            return []
        visited.add(nid)
        if nid in connection_ids:
            out: list[str] = []
            for nxt in adj_all.get(nid, []):
                out.extend(_expand_targets(nxt, visited))
            return out
        return [nid]

    clean_edges: list[tuple[str, str]] = []
    seen_clean: set[tuple[str, str]] = set()
    for s, t in power_edges:
        if s in connection_ids:
            continue
        s_norm = "__LRAIL__" if s == left_rail_id else s
        for target in _expand_targets(t):
            t_norm = "__RRAIL__" if target == right_rail_id else target
            if s_norm != t_norm and (s_norm, t_norm) not in seen_clean:
                seen_clean.add((s_norm, t_norm))
                clean_edges.append((s_norm, t_norm))

    # Build adjacency for topological column + branch row assignment
    adj: dict[str, list[str]] = {}
    rev: dict[str, list[str]] = {}
    for s, t in clean_edges:
        adj.setdefault(s, []).append(t)
        rev.setdefault(t, []).append(s)

    # Sort outgoing branches by XML document order so top branch is row 0
    for k in adj:
        adj[k].sort(key=lambda nid: elem_order.get(nid, 999999))

    # Assign columns via longest path from __LRAIL__ (with cycle guard)
    col_of: dict[str, int] = {}
    visiting: set[str] = set()

    def _compute_col(nid: str) -> int:
        if nid == "__LRAIL__":
            return -1
        if nid in col_of:
            return col_of[nid]
        if nid in visiting:
            return 0
        visiting.add(nid)
        preds = rev.get(nid, [])
        if not preds:
            c = 0
        else:
            c = max(_compute_col(p) + 1 for p in preds)
        visiting.discard(nid)
        col_of[nid] = c
        return c

    for nid in nodes_by_id:
        _compute_col(nid)

    # Align coils to the rightmost column (just before RightPowerRail)
    if nodes_by_id:
        max_col = max(col_of.values(), default=0)
        for nid, node in nodes_by_id.items():
            if node.kind == "coil" and "__RRAIL__" in adj.get(nid, []):
                col_of[nid] = max_col

    # Assign rows by DFS branch lanes from __LRAIL__
    row_of: dict[str, int] = {}
    next_free_row = 0

    def _assign_rows(nid: str, current_row: int) -> None:
        nonlocal next_free_row
        if nid in ("__LRAIL__", "__RRAIL__"):
            return
        if nid in row_of:
            # Merge node: keep the topmost incoming row
            row_of[nid] = min(row_of[nid], current_row)
            return
        row_of[nid] = current_row
        next_free_row = max(next_free_row, current_row + 1)
        outs = [t for t in adj.get(nid, []) if t != "__RRAIL__"]
        for i, nxt in enumerate(outs):
            if i == 0:
                _assign_rows(nxt, current_row)
            else:
                branch_row = next_free_row
                next_free_row += 1
                _assign_rows(nxt, branch_row)

    roots = [t for t in adj.get("__LRAIL__", []) if t != "__RRAIL__"]
    for i, root_id in enumerate(roots):
        lane = 0 if i == 0 else next_free_row
        if i > 0:
            next_free_row += 1
        _assign_rows(root_id, lane)

    # Any orphan nodes not reachable from __LRAIL__
    for nid in sorted(nodes_by_id, key=lambda x: elem_order.get(x, 999999)):
        if nid not in row_of:
            row_of[nid] = next_free_row
            next_free_row += 1

    # Guard against two nodes landing on the exact same (col, row)
    occupied: set[tuple[int, int]] = set()
    for nid in sorted(nodes_by_id, key=lambda x: (col_of.get(x, 0), row_of.get(x, 0), elem_order.get(x, 0))):
        c = col_of.get(nid, 0)
        r = row_of.get(nid, 0)
        while (c, r) in occupied:
            r += 1
        occupied.add((c, r))
        nodes_by_id[nid].col = c
        nodes_by_id[nid].row = r

    nodes_list = sorted(nodes_by_id.values(), key=lambda n: (n.row, n.col))
    num_cols = max((n.col + 1 for n in nodes_list), default=1)
    num_rows = max((n.row + 1 for n in nodes_list), default=1)

    return RungModel(
        index=idx,
        comment=comment,
        nodes=nodes_list,
        edges=clean_edges,
        v_buses=[],
        num_cols=num_cols,
        num_rows=num_rows,
    )


# ---------------------------------------------------------------------------
# NDJSON Ladder parser (v1.40–v1.60)
# ---------------------------------------------------------------------------


def _parse_sysmac_ndjson_pins(raw_pins: Any, *, is_input: bool) -> list[PinWire]:
    """Parse Sysmac v1.40–v1.60 NDJSON ``In``/``Out`` pin lists (``PF``/``PRM``)."""
    pins: list[PinWire] = []
    if not isinstance(raw_pins, list):
        return pins
    for pin in raw_pins:
        if not isinstance(pin, dict):
            continue
        ptype = str(pin.get("__type", "") or "")
        arg = str(pin.get("Arg", pin.get("name", "")) or "")
        var = str(pin.get("Var", pin.get("var", "")) or "")
        if ptype == "PF":
            pins.append(PinWire(pin_name=arg, is_power=True, is_input=is_input))
        elif ptype == "PRM":
            pins.append(PinWire(pin_name=arg, var_name=var, is_power=False, is_input=is_input))
        else:
            pins.append(PinWire(pin_name=arg, var_name=var, is_power=False, is_input=is_input))
    return pins


def _extract_ndjson_rung(raw_rung: dict[str, Any], idx: int) -> RungModel:
    comment = str(raw_rung.get("CMT", "") or "").strip()
    cls = raw_rung.get("CLs", []) or []
    vls = raw_rung.get("VLs", []) or []

    nodes: list[LadderNode] = []
    pos_map: dict[tuple[int, int], LadderNode] = {}

    for ci, cl in enumerate(cls):
        t = str(cl.get("T", "") or "")
        native_type = str(cl.get("__type", "") or "")
        x = int(cl.get("X", 0) or 0)
        y = int(cl.get("Y", 0) or 0)
        nid = f"nd_{idx}_{ci}"

        if t == "C":
            node = LadderNode(
                node_id=nid,
                kind="contact",
                label=str(cl.get("V", "")),
                nc=bool(cl.get("NC")),
                pos_edge=bool(cl.get("PE")),
                neg_edge=bool(cl.get("NE")),
                col=x,
                row=y,
            )
        elif native_type == "LD":
            node = LadderNode(
                node_id=nid,
                kind="contact",
                label=str(cl.get("Var", "")),
                nc=bool(cl.get("Not") or cl.get("Neg")),
                pos_edge=bool(cl.get("Up")),
                neg_edge=bool(cl.get("Down") or cl.get("Dn")),
                col=x,
                row=y,
            )
        elif t == "O":
            node = LadderNode(
                node_id=nid,
                kind="coil",
                label=str(cl.get("V", "")),
                set_coil=bool(cl.get("S")),
                reset_coil=bool(cl.get("R")),
                negated_coil=bool(cl.get("N")),
                col=x,
                row=y,
            )
        elif native_type == "ST":
            node = LadderNode(
                node_id=nid,
                kind="coil",
                label=str(cl.get("Var", "")),
                set_coil=bool(cl.get("Set") or cl.get("S")),
                reset_coil=bool(cl.get("Rst") or cl.get("Reset") or cl.get("R") or cl.get("RS")),
                negated_coil=bool(cl.get("Not") or cl.get("Neg")),
                col=x,
                row=y,
            )
        elif t == "FB" or native_type == "FB":
            if native_type == "FB":
                in_pins = _parse_sysmac_ndjson_pins(cl.get("In"), is_input=True)
                out_pins = _parse_sysmac_ndjson_pins(cl.get("Out"), is_input=False)
                if not any(p.is_power for p in in_pins):
                    in_pins.insert(0, PinWire(pin_name="Enable", is_power=True, is_input=True))
                if not any(p.is_power for p in out_pins):
                    out_pins.insert(0, PinWire(pin_name="Done", is_power=True, is_input=False))
                node = LadderNode(
                    node_id=nid,
                    kind="fb",
                    label=str(cl.get("Var", "") or cl.get("I", "")),
                    definition=str(cl.get("Name", "") or cl.get("D", "")),
                    in_pins=in_pins,
                    out_pins=out_pins,
                    col=x,
                    row=y,
                )
            else:
                ipp = str(cl.get("IPP", "Enable") or "Enable")
                opp = str(cl.get("OPP", "Done") or "Done")
                in_pins = [PinWire(pin_name=ipp, is_power=True, is_input=True)]
                for pin in cl.get("IN", []) or []:
                    if isinstance(pin, (list, tuple)) and len(pin) >= 3:
                        in_pins.append(PinWire(pin_name=str(pin[0]), var_name=str(pin[2]), is_input=True))
                    elif isinstance(pin, dict):
                        in_pins.append(
                            PinWire(pin_name=str(pin.get("name", "")), var_name=str(pin.get("var", "")), is_input=True)
                        )
                out_pins = [PinWire(pin_name=opp, is_power=True, is_input=False)]
                for pin in cl.get("OUT", []) or []:
                    if isinstance(pin, (list, tuple)) and len(pin) >= 3:
                        out_pins.append(PinWire(pin_name=str(pin[0]), var_name=str(pin[2]), is_input=False))
                    elif isinstance(pin, dict):
                        out_pins.append(
                            PinWire(pin_name=str(pin.get("name", "")), var_name=str(pin.get("var", "")), is_input=False)
                        )
                node = LadderNode(
                    node_id=nid,
                    kind="fb",
                    label=str(cl.get("I", "")),
                    definition=str(cl.get("D", "")),
                    in_pins=in_pins,
                    out_pins=out_pins,
                    col=x,
                    row=y,
                )
        elif t == "FN" or native_type in ("FUN", "FN", "F"):
            if native_type in ("FUN", "FN", "F") and (cl.get("In") is not None or cl.get("Out") is not None):
                in_pins = _parse_sysmac_ndjson_pins(cl.get("In"), is_input=True)
                out_pins = _parse_sysmac_ndjson_pins(cl.get("Out"), is_input=False)
                if not any(p.is_power for p in in_pins):
                    in_pins.insert(0, PinWire(pin_name="EN", is_power=True, is_input=True))
                if not any(p.is_power for p in out_pins):
                    out_pins.insert(0, PinWire(pin_name="ENO", is_power=True, is_input=False))
            else:
                in_pins = [PinWire(pin_name="EN", is_power=True, is_input=True)]
                if cl.get("IN"):
                    in_pins.append(PinWire(pin_name="In", var_name=str(cl.get("IN")), is_input=True))
                out_pins = [PinWire(pin_name="ENO", is_power=True, is_input=False)]
                if cl.get("OUT"):
                    out_pins.append(PinWire(pin_name="Out", var_name=str(cl.get("OUT")), is_input=False))
            node = LadderNode(
                node_id=nid,
                kind="fn",
                label="",
                definition=str(cl.get("Name", "") or cl.get("D", "FN")),
                in_pins=in_pins,
                out_pins=out_pins,
                col=x,
                row=y,
            )
        elif native_type == "HL":
            node = LadderNode(
                node_id=nid,
                kind="hline",
                col=x,
                row=y,
            )
        else:
            disp_type = native_type or t or "Cell"
            node = LadderNode(
                node_id=nid,
                kind="unknown",
                label=str(cl.get("Var", "") or cl.get("V", "") or cl.get("Name", "") or cl.get("D", "") or disp_type),
                definition=disp_type,
                col=x,
                row=y,
            )
        nodes.append(node)
        pos_map[(x, y)] = node

    v_buses: list[VerticalBus] = []
    # Group native Sysmac per-row VL segments (Ix + X + optional Y, connecting row Y to Y+1)
    native_vl_rows: dict[int, list[int]] = {}
    for vl in vls:
        vx = int(vl.get("X", 0) or 0)
        if "Y1" in vl or "Y2" in vl or "H" in vl:
            y1 = int(vl.get("Y1", vl.get("Y", 0)) or 0)
            y2 = int(vl.get("Y2", y1 + int(vl.get("H", 1)) - 1))
            if y2 > y1:
                v_buses.append(VerticalBus(col_boundary=vx, row_top=y1, row_bottom=y2))
        else:
            vy = int(vl.get("Y", 0) or 0)
            native_vl_rows.setdefault(vx, []).append(vy)

    for vx, ys in sorted(native_vl_rows.items()):
        sorted_ys = sorted(set(ys))
        run_start = sorted_ys[0]
        run_end = sorted_ys[0]
        for y in sorted_ys[1:]:
            if y == run_end + 1:
                run_end = y
            else:
                v_buses.append(VerticalBus(col_boundary=vx, row_top=run_start, row_bottom=run_end + 1))
                run_start = y
                run_end = y
        v_buses.append(VerticalBus(col_boundary=vx, row_top=run_start, row_bottom=run_end + 1))

    # Build horizontal adjacency edges on each row
    num_cols = max((n.col + 1 for n in nodes), default=1)
    num_rows = max((n.row + 1 for n in nodes), default=1)
    edges: list[tuple[str, str]] = []

    for r in range(num_rows):
        row_nodes = sorted((n for n in nodes if n.row == r), key=lambda n: n.col)
        if not row_nodes:
            continue
        # Left rail -> first node on row if col == 0 or connected via a vertical bus
        first = row_nodes[0]
        if first.col == 0 or any(vb.col_boundary == first.col and vb.row_top <= r <= vb.row_bottom for vb in v_buses):
            edges.append(("__LRAIL__" if first.col == 0 else f"__VBUS_{first.col}__", first.node_id))
        for a, b in zip(row_nodes, row_nodes[1:], strict=False):
            edges.append((a.node_id, b.node_id))
        last = row_nodes[-1]
        # Connect last node to right rail or to the next vertical merge bus
        next_vbus = min(
            (
                vb.col_boundary
                for vb in v_buses
                if last.col < vb.col_boundary < num_cols and vb.row_top <= r <= vb.row_bottom
            ),
            default=None,
        )
        has_right_vbus = any(
            vb.col_boundary >= num_cols and vb.row_top <= r <= vb.row_bottom for vb in v_buses
        )
        if next_vbus is not None:
            edges.append((last.node_id, f"__VBUS_{next_vbus}__"))
        elif r == 0 or last.kind == "coil" or has_right_vbus:
            edges.append((last.node_id, "__RRAIL__"))

    return RungModel(
        index=idx,
        comment=comment,
        nodes=nodes,
        edges=edges,
        v_buses=v_buses,
        num_cols=num_cols,
        num_rows=num_rows,
    )


def parse_ladder_rungs(raw_text: str) -> tuple[str, list[RungModel]]:
    """Parse raw Ladder XML or NDJSON text into ``(format_name, rungs)``."""
    stripped = raw_text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("{"):
        rungs: list[RungModel] = []
        for idx, line in enumerate(stripped.splitlines()):
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if isinstance(obj, dict):
                rungs.append(_extract_ndjson_rung(obj, idx))
        return "ndjson", rungs

    root = ET.fromstring(stripped.encode("utf-8"))
    elements = root.find("Elements")
    rungs = []
    if elements is not None:
        idx = 0
        for el in elements:
            if el.attrib.get(_XSI_TYPE) == "Rung":
                rungs.append(_extract_xml_rung(el, idx))
                idx += 1
    return "xml", rungs


# ---------------------------------------------------------------------------
# Layout & SVG rendering
# ---------------------------------------------------------------------------


def _measure_node(node: LadderNode) -> None:
    """Compute required width, label gutters, and vertical extents for a node."""
    if node.kind in ("contact", "coil", "hline"):
        lbl_w = max(len(node.label) * _CHAR_W + 32, _CONTACT_W)
        node.w = min(max(lbl_w, _CONTACT_W), 360.0)
        node.h = _ROW_H
        node.box_top_offset = 24.0
        node.box_bottom_offset = 24.0
    elif node.kind in ("fb", "fn"):
        max_in_pin = max((len(p.pin_name) for p in node.in_pins), default=2)
        max_out_pin = max((len(p.pin_name) for p in node.out_pins), default=3)
        title_len = max(len(node.definition), len(node.label))
        inner_w = max(
            _FB_MIN_W,
            (max_in_pin + max_out_pin) * _CHAR_W + 60,
            title_len * _CHAR_W + 28,
        )
        node.w = inner_w
        max_left_var = max((len(p.var_name) for p in node.in_pins if not p.is_power and p.var_name), default=0)
        max_right_var = max((len(p.var_name) for p in node.out_pins if not p.is_power and p.var_name), default=0)
        node.left_label_w = (max_left_var * _CHAR_W + _PIN_LABEL_GAP + 14) if max_left_var else 0.0
        node.right_label_w = (max_right_var * _CHAR_W + _PIN_LABEL_GAP + 14) if max_right_var else 0.0

        n_pin_rows = max(len(node.in_pins), len(node.out_pins), 1)
        box_h = _FB_HEADER_H + n_pin_rows * _PIN_ROW_H + _FB_PAD_BOTTOM
        # Power pin index determines where the power rail line hits the box
        pwr_idx = next((i for i, p in enumerate(node.in_pins) if p.is_power), 0)
        pwr_y_in_box = _FB_HEADER_H + pwr_idx * _PIN_ROW_H + _PIN_ROW_H * 0.5
        inst_pad = 18.0 if node.label else 6.0
        node.box_top_offset = pwr_y_in_box + inst_pad
        node.box_bottom_offset = (box_h - pwr_y_in_box) + 12.0
        node.h = node.box_top_offset + node.box_bottom_offset
    elif node.kind == "inline_st":
        lines = node.inline_st_text.splitlines() or ["(empty ST)"]
        max_line = max((len(ln) for ln in lines[:12]), default=12)
        node.w = min(max(max_line * _MONO_CHAR_W + 28, 180.0), 420.0)
        box_h = 26.0 + min(len(lines), 12) * 15.0 + 12.0
        node.box_top_offset = 24.0
        node.box_bottom_offset = max(box_h - 24.0, 24.0)
        node.h = node.box_top_offset + node.box_bottom_offset
    else:
        node.w = max(len(node.label) * _CHAR_W + 32, 130.0)
        node.box_top_offset = 22.0
        node.box_bottom_offset = 22.0
        node.h = 44.0


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def render_ladder_svg(
    raw_text: str,
    *,
    pou_name: str = "Program0",
    section_name: str = "Section0",
    title: str | None = None,
) -> str:
    """Render a raw Sysmac XML or NDJSON Ladder section to a standalone SVG string."""
    fmt, rungs = parse_ladder_rungs(raw_text)
    header_title = title or f"{pou_name} / {section_name}"

    # Pass 1: measure every node & compute per-rung column widths and row heights
    rung_layouts: list[dict[str, Any]] = []
    max_content_w = 680.0

    for rung in rungs:
        for n in rung.nodes:
            _measure_node(n)

        col_widths = [_CONTACT_W] * max(rung.num_cols, 1)
        for n in rung.nodes:
            cell_w = n.left_label_w + n.w + n.right_label_w + 16.0
            if cell_w > col_widths[n.col]:
                col_widths[n.col] = cell_w

        # Compute row top/bottom clearances around each row's power-line Y
        row_above = [28.0] * max(rung.num_rows, 1)
        row_below = [26.0] * max(rung.num_rows, 1)
        for n in rung.nodes:
            row_above[n.row] = max(row_above[n.row], n.box_top_offset + 6.0)
            row_below[n.row] = max(row_below[n.row], n.box_bottom_offset + 6.0)

        col_x_starts: list[float] = []
        cx = float(_MARGIN_X + _GUTTER_W + _RAIL_PAD)
        for cw in col_widths:
            col_x_starts.append(cx)
            cx += cw
        right_rail_x = cx + _RAIL_PAD
        max_content_w = max(max_content_w, right_rail_x + _MARGIN_X)

        comment_h = 26.0 if rung.comment else 8.0
        row_y_lines: list[float] = []
        cy = comment_h
        for r in range(len(row_above)):
            cy += row_above[r]
            row_y_lines.append(cy)
            cy += row_below[r]

        rung_h = max(cy + 8.0, 62.0)
        rung_layouts.append(
            {
                "rung": rung,
                "col_widths": col_widths,
                "col_x_starts": col_x_starts,
                "row_y_lines": row_y_lines,
                "comment_h": comment_h,
                "rung_h": rung_h,
                "right_rail_x": right_rail_x,
            }
        )

    svg_w = max_content_w
    left_rail_x = float(_MARGIN_X + _GUTTER_W)
    right_rail_x_global = svg_w - _MARGIN_X

    # Compute vertical offsets for each rung
    y_cursor = float(_HEADER_H + 14)
    for lay in rung_layouts:
        lay["top_y"] = y_cursor
        y_cursor += lay["rung_h"] + _RUNG_GAP

    svg_h = max(y_cursor + 12.0, 140.0)

    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_w:.0f}" height="{svg_h:.0f}" '
        f'viewBox="0 0 {svg_w:.0f} {svg_h:.0f}">',
        "<defs><style><![CDATA[",
        "  .bg { fill: #f8fafc; }",
        "  .hdr-bg { fill: #0f172a; }",
        "  .hdr-title { font-family: Segoe UI, Arial, sans-serif; font-size: 15px; font-weight: bold; fill: #f8fafc; }",
        "  .hdr-meta { font-family: Segoe UI, Arial, sans-serif; font-size: 11.5px; font-weight: normal; fill: #94a3b8; }",
        "  .rung-card { fill: #ffffff; stroke: #e2e8f0; stroke-width: 1; }",
        "  .rung-num-bg { fill: #e2e8f0; }",
        "  .rung-num { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 11px; font-weight: bold; fill: #334155; }",
        "  .rung-cmt { font-family: Segoe UI, Arial, sans-serif; font-size: 12px; font-weight: bold; fill: #0f766e; }",
        "  .rail { stroke: #1e293b; stroke-width: 3; stroke-linecap: square; }",
        "  .wire { stroke: #334155; stroke-width: 1.8; fill: none; }",
        "  .sym { stroke: #0f172a; stroke-width: 2; fill: none; }",
        "  .sym-accent { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 11px; font-weight: bold; fill: #b91c1c; }",
        "  .var-lbl { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 11px; font-weight: bold; fill: #0f172a; }",
        "  .pin-var { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 10.5px; font-weight: normal; fill: #1d4ed8; }",
        "  .pin-lbl { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 10px; font-weight: normal; fill: #475569; }",
        "  .fb-box { fill: #ffffff; stroke: #1e3a8a; stroke-width: 1.8; }",
        "  .fb-hdr { fill: #dbeafe; stroke: #1e3a8a; stroke-width: 1.2; }",
        "  .fb-def { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 11.5px; font-weight: bold; fill: #1e3a8a; }",
        "  .fb-inst { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 11px; font-weight: bold; fill: #7c2d12; }",
        "  .fn-box { fill: #ffffff; stroke: #0f766e; stroke-width: 1.8; }",
        "  .fn-hdr { fill: #ccfbf1; stroke: #0f766e; stroke-width: 1.2; }",
        "  .fn-def { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 11.5px; font-weight: bold; fill: #115e59; }",
        "  .st-box { fill: #fefce8; stroke: #ca8a04; stroke-width: 1.5; }",
        "  .st-code { font-family: Consolas, DejaVu Sans Mono, monospace; font-size: 10.5px; font-weight: normal; fill: #422006; }",
        "  .unk-box { fill: #fff7ed; stroke: #ea580c; stroke-width: 1.5; stroke-dasharray: 5 3; }",
        "]]></style></defs>",
        f'<rect class="bg" x="0" y="0" width="{svg_w:.0f}" height="{svg_h:.0f}" />',
        # Header banner
        f'<rect class="hdr-bg" x="0" y="0" width="{svg_w:.0f}" height="{_HEADER_H}" />',
        f'<text class="hdr-title" x="{_MARGIN_X}" y="23">{_esc(header_title)}</text>',
        f'<text class="hdr-meta" x="{_MARGIN_X}" y="41">'
        f"Format: {_esc(fmt.upper())}  •  Rungs: {len(rungs)}</text>",
    ]

    if not rungs:
        parts.append(
            f'<text class="var-lbl" x="{_MARGIN_X}" y="{_HEADER_H + 40}">'
            f"(No rungs found in section)</text>"
        )
        parts.append("</svg>")
        return "\n".join(parts) + "\n"

    # Pass 2: render each rung
    for lay in rung_layouts:
        rung: RungModel = lay["rung"]
        top_y: float = lay["top_y"]
        rung_h: float = lay["rung_h"]
        col_x_starts: list[float] = lay["col_x_starts"]
        col_widths: list[float] = lay["col_widths"]
        row_y_lines: list[float] = lay["row_y_lines"]

        # Stretch rightmost column's coil flush to the global right rail
        rail_top = top_y + lay["comment_h"] + 4.0
        rail_bot = top_y + rung_h - 6.0

        parts.append(f'<g id="rung-{rung.index}">')
        parts.append(
            f'  <rect class="rung-card" x="12" y="{top_y:.1f}" rx="6" ry="6" '
            f'width="{svg_w - 24:.1f}" height="{rung_h:.1f}" />'
        )
        # Rung number badge
        badge_y = top_y + (row_y_lines[0] if row_y_lines else 24.0) - 10.0
        parts.append(f'  <rect class="rung-num-bg" x="18" y="{badge_y:.1f}" width="32" height="20" rx="4" ry="4" />')
        parts.append(
            f'  <text class="rung-num" x="34" y="{badge_y + 14:.1f}" text-anchor="middle">'
            f"{rung.index:02d}</text>"
        )
        # Rung comment
        if rung.comment:
            parts.append(
                f'  <text class="rung-cmt" x="{left_rail_x + 8:.1f}" y="{top_y + 19:.1f}">'
                f"// {_esc(rung.comment)}</text>"
            )

        # Left and right power rails
        parts.append(
            f'  <line class="rail" x1="{left_rail_x:.1f}" y1="{rail_top:.1f}" '
            f'x2="{left_rail_x:.1f}" y2="{rail_bot:.1f}" />'
        )
        parts.append(
            f'  <line class="rail" x1="{right_rail_x_global:.1f}" y1="{rail_top:.1f}" '
            f'x2="{right_rail_x_global:.1f}" y2="{rail_bot:.1f}" />'
        )

        # Position nodes in pixel coordinates
        node_by_id: dict[str, LadderNode] = {}
        for n in rung.nodes:
            node_by_id[n.node_id] = n
            py = top_y + row_y_lines[n.row]
            n.y = py
            if n.kind in ("fb", "fn"):
                in_pwr_idx = next((i for i, pin in enumerate(n.in_pins) if pin.is_power), 0)
                out_pwr_idx = next((i for i, pin in enumerate(n.out_pins) if pin.is_power), 0)
                n.out_y = py + (out_pwr_idx - in_pwr_idx) * _PIN_ROW_H
            else:
                n.out_y = py
            if n.kind == "coil" and n.col == rung.num_cols - 1:
                # Flush to right rail
                n.x = right_rail_x_global - _RAIL_PAD - n.w
            else:
                cell_x = col_x_starts[n.col]
                cell_w = col_widths[n.col]
                if n.kind in ("fb", "fn"):
                    # Reserve left_label_w inside the cell
                    n.x = cell_x + n.left_label_w + 8.0
                else:
                    n.x = cell_x + (cell_w - n.w) * 0.5

        # Compute column boundary X coordinates for vertical branch buses
        col_boundary_x: list[float] = [left_rail_x]
        for ci in range(len(col_x_starts)):
            col_boundary_x.append(col_x_starts[ci] + col_widths[ci])

        # Draw explicit NDJSON vertical buses
        for vb in rung.v_buses:
            if vb.col_boundary == 0:
                bx = left_rail_x
            elif vb.col_boundary < len(col_boundary_x):
                bx = col_boundary_x[vb.col_boundary]
            else:
                bx = right_rail_x_global
            y1 = top_y + row_y_lines[min(vb.row_top, len(row_y_lines) - 1)]
            y2 = top_y + row_y_lines[min(vb.row_bottom, len(row_y_lines) - 1)]
            if vb.col_boundary > 0:
                parts.append(f'  <line class="wire" x1="{bx:.1f}" y1="{y1:.1f}" x2="{bx:.1f}" y2="{y2:.1f}" />')

        # Precompute shared vertical merge X for any target with multiple incoming branches
        incoming_sources: dict[str, list[str]] = {}
        for s_id, t_id in rung.edges:
            if s_id in node_by_id and t_id in node_by_id:
                incoming_sources.setdefault(t_id, []).append(s_id)
        merge_x_by_target: dict[str, float] = {}
        for t_id, s_ids in incoming_sources.items():
            if len(s_ids) > 1:
                t_node = node_by_id[t_id]
                max_sx = max(node_by_id[s].x + node_by_id[s].w for s in s_ids)
                safe_right = t_node.x - t_node.left_label_w - 10.0
                merge_x_by_target[t_id] = min(max_sx + 14.0, max(max_sx + 6.0, safe_right))

        # Draw edges (wires) between nodes and rails
        for s_id, t_id in rung.edges:
            if s_id == "__LRAIL__":
                t_node = node_by_id.get(t_id)
                if t_node is None:
                    continue
                x1, y1 = left_rail_x, t_node.y
                x2, y2 = t_node.x, t_node.y
                parts.append(f'  <line class="wire" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" />')
            elif t_id == "__RRAIL__":
                s_node = node_by_id.get(s_id)
                if s_node is None:
                    continue
                x1, y1 = s_node.x + s_node.w, s_node.out_y
                x2, y2 = right_rail_x_global, s_node.out_y
                parts.append(f'  <line class="wire" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" />')
            elif s_id.startswith("__VBUS_"):
                b_idx = int(s_id.removeprefix("__VBUS_").removesuffix("__"))
                bx = col_boundary_x[min(b_idx, len(col_boundary_x) - 1)]
                t_node = node_by_id.get(t_id)
                if t_node is not None:
                    parts.append(
                        f'  <line class="wire" x1="{bx:.1f}" y1="{t_node.y:.1f}" '
                        f'x2="{t_node.x:.1f}" y2="{t_node.y:.1f}" />'
                    )
            elif t_id.startswith("__VBUS_"):
                b_idx = int(t_id.removeprefix("__VBUS_").removesuffix("__"))
                bx = col_boundary_x[min(b_idx, len(col_boundary_x) - 1)]
                s_node = node_by_id.get(s_id)
                if s_node is not None:
                    parts.append(
                        f'  <line class="wire" x1="{s_node.x + s_node.w:.1f}" y1="{s_node.out_y:.1f}" '
                        f'x2="{bx:.1f}" y2="{s_node.out_y:.1f}" />'
                    )
            else:
                s_node = node_by_id.get(s_id)
                t_node = node_by_id.get(t_id)
                if s_node is None or t_node is None:
                    continue
                x1, y1 = s_node.x + s_node.w, s_node.out_y
                x2, y2 = t_node.x, t_node.y
                if abs(y1 - y2) < 0.5:
                    parts.append(f'  <line class="wire" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" />')
                else:
                    # Orthogonal dog-leg for parallel merge/split
                    mid_x = merge_x_by_target.get(t_id, min(x1 + 14.0, max(x1 + 6.0, x2 - t_node.left_label_w - 10.0)))
                    parts.append(
                        f'  <polyline class="wire" points="{x1:.1f},{y1:.1f} '
                        f'{mid_x:.1f},{y1:.1f} {mid_x:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" />'
                    )

        # Draw each node symbol
        for n in rung.nodes:
            _draw_node(parts, n)

        parts.append("</g>")

    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _draw_node(parts: list[str], n: LadderNode) -> None:
    cx = n.x + n.w * 0.5
    py = n.y

    if n.kind == "hline":
        parts.append(f'  <line class="wire" x1="{n.x:.1f}" y1="{py:.1f}" x2="{n.x + n.w:.1f}" y2="{py:.1f}" />')

    elif n.kind == "contact":
        gap = 10.0
        bar_h = 12.0
        # Lead wires inside the contact cell
        parts.append(f'  <line class="wire" x1="{n.x:.1f}" y1="{py:.1f}" x2="{cx - gap:.1f}" y2="{py:.1f}" />')
        parts.append(f'  <line class="wire" x1="{cx + gap:.1f}" y1="{py:.1f}" x2="{n.x + n.w:.1f}" y2="{py:.1f}" />')
        # Contact vertical bars | |
        parts.append(
            f'  <line class="sym" x1="{cx - gap:.1f}" y1="{py - bar_h:.1f}" '
            f'x2="{cx - gap:.1f}" y2="{py + bar_h:.1f}" />'
        )
        parts.append(
            f'  <line class="sym" x1="{cx + gap:.1f}" y1="{py - bar_h:.1f}" '
            f'x2="{cx + gap:.1f}" y2="{py + bar_h:.1f}" />'
        )
        if n.nc:
            parts.append(
                f'  <line class="sym" x1="{cx - gap + 2:.1f}" y1="{py + bar_h - 2:.1f}" '
                f'x2="{cx + gap - 2:.1f}" y2="{py - bar_h + 2:.1f}" />'
            )
        if n.pos_edge:
            parts.append(
                f'  <text class="sym-accent" x="{cx:.1f}" y="{py + 4:.1f}" text-anchor="middle">P</text>'
            )
        elif n.neg_edge:
            parts.append(
                f'  <text class="sym-accent" x="{cx:.1f}" y="{py + 4:.1f}" text-anchor="middle">N</text>'
            )
        parts.append(
            f'  <text class="var-lbl" x="{cx:.1f}" y="{py - 17:.1f}" text-anchor="middle">{_esc(n.label)}</text>'
        )

    elif n.kind == "coil":
        rad = 12.0
        parts.append(f'  <line class="wire" x1="{n.x:.1f}" y1="{py:.1f}" x2="{cx - rad:.1f}" y2="{py:.1f}" />')
        parts.append(f'  <line class="wire" x1="{cx + rad:.1f}" y1="{py:.1f}" x2="{n.x + n.w:.1f}" y2="{py:.1f}" />')
        # Parentheses ( )
        parts.append(
            f'  <path class="sym" d="M {cx - rad + 4:.1f},{py - rad:.1f} '
            f'A {rad:.1f},{rad:.1f} 0 0 0 {cx - rad + 4:.1f},{py + rad:.1f}" />'
        )
        parts.append(
            f'  <path class="sym" d="M {cx + rad - 4:.1f},{py - rad:.1f} '
            f'A {rad:.1f},{rad:.1f} 0 0 1 {cx + rad - 4:.1f},{py + rad:.1f}" />'
        )
        marker = "S" if n.set_coil else "R" if n.reset_coil else "/" if n.negated_coil else ""
        if marker:
            parts.append(
                f'  <text class="sym-accent" x="{cx:.1f}" y="{py + 4:.1f}" text-anchor="middle">{marker}</text>'
            )
        parts.append(
            f'  <text class="var-lbl" x="{cx:.1f}" y="{py - 17:.1f}" text-anchor="middle">{_esc(n.label)}</text>'
        )

    elif n.kind in ("fb", "fn"):
        is_fb = n.kind == "fb"
        n_pin_rows = max(len(n.in_pins), len(n.out_pins), 1)
        box_h = _FB_HEADER_H + n_pin_rows * _PIN_ROW_H + _FB_PAD_BOTTOM
        pwr_idx = next((i for i, p in enumerate(n.in_pins) if p.is_power), 0)
        pwr_y_in_box = _FB_HEADER_H + pwr_idx * _PIN_ROW_H + _PIN_ROW_H * 0.5
        box_top = py - pwr_y_in_box

        box_cls = "fb-box" if is_fb else "fn-box"
        hdr_cls = "fb-hdr" if is_fb else "fn-hdr"
        def_cls = "fb-def" if is_fb else "fn-def"

        if is_fb and n.label:
            parts.append(
                f'  <text class="fb-inst" x="{cx:.1f}" y="{box_top - 5:.1f}" text-anchor="middle">'
                f"{_esc(n.label)}</text>"
            )
        parts.append(
            f'  <rect class="{box_cls}" x="{n.x:.1f}" y="{box_top:.1f}" width="{n.w:.1f}" height="{box_h:.1f}" rx="3" ry="3" />'
        )
        parts.append(
            f'  <rect class="{hdr_cls}" x="{n.x:.1f}" y="{box_top:.1f}" width="{n.w:.1f}" height="{_FB_HEADER_H}" />'
        )
        parts.append(
            f'  <text class="{def_cls}" x="{cx:.1f}" y="{box_top + 17:.1f}" text-anchor="middle">'
            f"{_esc(n.definition)}</text>"
        )

        # Input pins
        for i, pin in enumerate(n.in_pins):
            pin_y = box_top + _FB_HEADER_H + i * _PIN_ROW_H + _PIN_ROW_H * 0.5
            parts.append(
                f'  <text class="pin-lbl" x="{n.x + 6:.1f}" y="{pin_y + 3.5:.1f}">{_esc(pin.pin_name)}</text>'
            )
            if not pin.is_power and pin.var_name:
                parts.append(
                    f'  <line class="wire" x1="{n.x - 10:.1f}" y1="{pin_y:.1f}" x2="{n.x:.1f}" y2="{pin_y:.1f}" />'
                )
                parts.append(
                    f'  <text class="pin-var" x="{n.x - 13:.1f}" y="{pin_y + 3.5:.1f}" text-anchor="end">'
                    f"{_esc(pin.var_name)}</text>"
                )

        # Output pins
        for i, pin in enumerate(n.out_pins):
            pin_y = box_top + _FB_HEADER_H + i * _PIN_ROW_H + _PIN_ROW_H * 0.5
            parts.append(
                f'  <text class="pin-lbl" x="{n.x + n.w - 6:.1f}" y="{pin_y + 3.5:.1f}" text-anchor="end">'
                f"{_esc(pin.pin_name)}</text>"
            )
            if not pin.is_power and pin.var_name:
                parts.append(
                    f'  <line class="wire" x1="{n.x + n.w:.1f}" y1="{pin_y:.1f}" '
                    f'x2="{n.x + n.w + 10:.1f}" y2="{pin_y:.1f}" />'
                )
                parts.append(
                    f'  <text class="pin-var" x="{n.x + n.w + 13:.1f}" y="{pin_y + 3.5:.1f}">'
                    f"{_esc(pin.var_name)}</text>"
                )

    elif n.kind == "inline_st":
        lines = (n.inline_st_text.splitlines() or ["(empty ST)"])[:12]
        box_h = 26.0 + len(lines) * 15.0 + 12.0
        box_top = py - 24.0
        parts.append(
            f'  <rect class="st-box" x="{n.x:.1f}" y="{box_top:.1f}" width="{n.w:.1f}" height="{box_h:.1f}" rx="4" ry="4" />'
        )
        parts.append(
            f'  <text class="fb-inst" x="{n.x + 8:.1f}" y="{box_top + 16:.1f}">Inline ST</text>'
        )
        for li, ln in enumerate(lines):
            parts.append(
                f'  <text class="st-code" x="{n.x + 10:.1f}" y="{box_top + 34 + li * 15:.1f}">'
                f"{_esc(ln[:60])}</text>"
            )
    else:
        box_top = py - 18.0
        parts.append(
            f'  <rect class="unk-box" x="{n.x:.1f}" y="{box_top:.1f}" width="{n.w:.1f}" height="36" rx="4" ry="4" />'
        )
        parts.append(
            f'  <text class="var-lbl" x="{cx:.1f}" y="{py + 4:.1f}" text-anchor="middle">'
            f"{_esc(n.definition)}: {_esc(n.label)}</text>"
        )
