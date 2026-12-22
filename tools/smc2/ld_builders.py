"""Pure-Ladder XML and NDJSON rung builders."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

from .models import Smc2Error


def _xml_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _normalize_contact(spec: tuple[str, ...] | dict[str, object]) -> tuple[str, bool, bool]:
    if isinstance(spec, dict):
        return (
            str(spec["var"]),
            bool(spec.get("nc", False)),
            bool(spec.get("pos_edge", False)),
        )
    if len(spec) == 2:
        return str(spec[0]), bool(spec[1]), False
    if len(spec) == 3:
        return str(spec[0]), bool(spec[1]), bool(spec[2])
    raise Smc2Error(f"Invalid contact spec: {spec!r}")


def _normalize_pin(spec: tuple[str, ...]) -> tuple[str, str, str, bool]:
    if len(spec) == 3:
        pin_name, dtype, var_name = spec
        return pin_name, dtype, var_name, (dtype == "_sAXIS_REF")
    if len(spec) == 4:
        pin_name, dtype, var_name, is_inout = spec
        return pin_name, dtype, var_name, bool(is_inout)
    raise Smc2Error(f"Invalid FB pin spec: {spec!r}")


class LadderBuilder:
    """Builds a Sysmac Studio v1.30 ``<LadderDiagram>`` XML document.

    Enforces all verified v1.30 invariants:
    - Sequential GUIDs with ``<ConsecutiveLastId>`` strictly above the max used ID.
    - String interning: first empty comment is ``<Comment z:Id="3" />``; all later
      empty comments are ``<Comment z:Ref="3" i:nil="true" />``.
    - ``<Elements z:Size="N_elements + N_edges">`` per rung.
    - ``<ReduceSizeFormat />`` one-way edge serialization + back-reference stubs.
    """

    def __init__(self, *, guid_prefix: str | None = None, start_id: int = 0x6001) -> None:
        if guid_prefix is None:
            hx = uuid.uuid4().hex
            guid_prefix = f"{hx[:8]}-{hx[8:12]}-{hx[12:16]}-{hx[16:20]}-{hx[20:28]}"
        self._guid_prefix = guid_prefix
        self._next_id = start_id
        self._first_empty_comment_used = False
        self._rungs: list[str] = []

    def next_guid(self) -> str:
        val = f"{self._guid_prefix}{self._next_id:04x}"
        self._next_id += 1
        return val

    def _empty_comment(self) -> str:
        if not self._first_empty_comment_used:
            self._first_empty_comment_used = True
            return '<Comment z:Id="3" />'
        return '<Comment z:Ref="3" i:nil="true" />'

    def _comment_node(self, text: str) -> str:
        if not text:
            return self._empty_comment()
        return f"<Comment>{_xml_text(text)}</Comment>"

    @staticmethod
    def _nil_edge() -> str:
        return '<Edges z:Size="1"><ConnectionPointEdge i:nil="true" /></Edges>'

    def _edge_cp(self, *, is_input_cp: bool, source_xml: str = '<Source i:nil="true" />',
                 target_xml: str = '<Target i:nil="true" />', focusable: bool = True) -> str:
        return (
            f"<ConnectionPoint>{self._empty_comment()}"
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f'<Edges z:Size="1"><ConnectionPointEdge>{self._empty_comment()}'
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f"{source_xml}{target_xml}"
            f"<Focusable>{str(focusable).lower()}</Focusable>"
            f"</ConnectionPointEdge></Edges>"
            f"<IsInputConnection>{str(is_input_cp).lower()}</IsInputConnection>"
            f"</ConnectionPoint>"
        )

    @staticmethod
    def _stub_cp(peer_id: str) -> str:
        return f'<ConnectionPoint i:nil="true"><Id>{peer_id}</Id></ConnectionPoint>'

    @staticmethod
    def _ref_node(tag: str, peer_id: str, *, is_input_conn: bool) -> str:
        return (
            f"<{tag}>{''}"
            f'<Comment z:Ref="3" i:nil="true" />'
            f"<Id>{peer_id}</Id>"
            f'<Edges z:Size="1"><ConnectionPointEdge i:nil="true" /></Edges>'
            f"<IsInputConnection>{str(is_input_conn).lower()}</IsInputConnection>"
            f"</{tag}>"
        )

    def _fn_ref_node(
        self,
        tag: str,
        fn_id: str,
        *,
        is_input_conn: bool,
        pin_name: str,
        dtype: str,
        power_pin: bool,
        is_inout: bool = False,
    ) -> str:
        return (
            f'<{tag} i:type="FunctionConnectionPoint">'
            f'<Comment i:nil="true" />'
            f"<Id>{fn_id}</Id>"
            f"{self._nil_edge()}"
            f"<IsInputConnection>{str(is_input_conn).lower()}</IsInputConnection>"
            f"<CommentRowHeight>0</CommentRowHeight>"
            f"<DataType>{_xml_text(dtype)}</DataType>"
            f"<FallingEdge>false</FallingEdge>"
            f"<IsInOut>{str(is_inout).lower()}</IsInOut>"
            f"<IsUserCreatedPin>false</IsUserCreatedPin>"
            f"<Name>{_xml_text(pin_name)}</Name>"
            f"<Negated>false</Negated>"
            f"<PowerPin>{str(power_pin).lower()}</PowerPin>"
            f"<RisingEdge>false</RisingEdge>"
            f"<Virtual>false</Virtual>"
            f"</{tag}>"
        )

    def _contact_xml(
        self,
        cid: str,
        var_name: str,
        *,
        nc: bool,
        pos_edge: bool,
        in_cp: str,
        out_cp: str,
    ) -> str:
        return (
            f'<DiagramElement i:type="Contact">{self._empty_comment()}'
            f"<Id>{cid}</Id>"
            f'<ConnectionPoints z:Size="2">{in_cp}{out_cp}</ConnectionPoints>'
            f"<NegativeTransitionSensing>false</NegativeTransitionSensing>"
            f"<NormallyClosed>{str(nc).lower()}</NormallyClosed>"
            f"<PositiveTransitionSensing>{str(pos_edge).lower()}</PositiveTransitionSensing>"
            f"<Variable>{_xml_text(var_name)}</Variable>"
            f"</DiagramElement>"
        )

    def _coil_xml(
        self,
        cid: str,
        var_name: str,
        *,
        set_coil: bool,
        reset_coil: bool,
        negated: bool,
        in_cp: str,
        out_cp: str,
    ) -> str:
        return (
            f'<DiagramElement i:type="Coil">{self._empty_comment()}'
            f"<Id>{cid}</Id>"
            f'<ConnectionPoints z:Size="2">{in_cp}{out_cp}</ConnectionPoints>'
            f"<Negated>{str(negated).lower()}</Negated>"
            f"<NegativeTransitionSensing>false</NegativeTransitionSensing>"
            f"<PositiveTransitionSensing>false</PositiveTransitionSensing>"
            f"<Reset>{str(reset_coil).lower()}</Reset>"
            f"<Set>{str(set_coil).lower()}</Set>"
            f"<Variable>{_xml_text(var_name)}</Variable>"
            f"</DiagramElement>"
        )

    def _var_element_xml(self, vid: str, var_name: str, cp_xml: str) -> str:
        var_tag = f"<Variable>{_xml_text(var_name)}</Variable>" if var_name else "<Variable />"
        return (
            f'<DiagramElement i:type="VariableElement">{self._empty_comment()}'
            f"<Id>{vid}</Id>"
            f'<ConnectionPoints z:Size="1">{cp_xml}</ConnectionPoints>'
            f"{var_tag}"
            f"</DiagramElement>"
        )

    def _rails_xml(self, left_id: str, left_peer: str, right_id: str, right_peer: str) -> tuple[str, str]:
        return (
            f'<DiagramElement i:type="LeftPowerRail">{self._empty_comment()}'
            f"<Id>{left_id}</Id>"
            f'<ConnectionPoints z:Size="1">{self._stub_cp(left_peer)}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>",
            f'<DiagramElement i:type="RightPowerRail">{self._empty_comment()}'
            f"<Id>{right_id}</Id>"
            f'<ConnectionPoints z:Size="1">{self._stub_cp(right_peer)}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>",
        )

    def _wrap_rung(self, rung_id: str, comment: str, elements_xml: list[str], n_edges: int, height: float = 81.4) -> None:
        rung_num = len(self._rungs)
        z_size = len(elements_xml) + n_edges
        rung_xml = (
            f'<DiagramElement i:type="Rung">'
            f"{self._comment_node(comment)}"
            f"<Id>{rung_id}</Id>"
            f'<Elements z:Size="{z_size}">'
            + "".join(elements_xml)
            + f"</Elements>"
            f"<RungNumber>{rung_num}</RungNumber>"
            f'<RungSize xmlns:a="http://schemas.datacontract.org/2004/07/System.Windows">'
            f"<a:_height>{height}</a:_height><a:_width>697</a:_width></RungSize>"
            f"</DiagramElement>"
        )
        self._rungs.append(rung_xml)

    def add_series_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        coil_var: str,
        *,
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        if not contacts:
            raise Smc2Error("add_series_rung requires at least one contact.")
        rung_id = self.next_guid()
        coil_id = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()
        contact_specs = [_normalize_contact(c) for c in contacts]
        contact_ids = [self.next_guid() for _ in contact_specs]

        elements: list[str] = []
        n_edges = 0
        for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(contact_specs, contact_ids, strict=True)):
            if idx == 0:
                in_cp = self._edge_cp(
                    is_input_cp=True,
                    source_xml=self._ref_node("Source", left_id, is_input_conn=False),
                )
                n_edges += 1
            else:
                in_cp = self._stub_cp(contact_ids[idx - 1])
            next_id = contact_ids[idx + 1] if idx + 1 < len(contact_ids) else coil_id
            out_cp = self._edge_cp(
                is_input_cp=False,
                target_xml=self._ref_node("Target", next_id, is_input_conn=True),
            )
            n_edges += 1
            elements.append(self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp))

        coil_in_cp = self._stub_cp(contact_ids[-1])
        coil_out_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._ref_node("Target", right_id, is_input_conn=True),
        )
        n_edges += 1
        elements.append(
            self._coil_xml(
                coil_id,
                coil_var,
                set_coil=set_coil,
                reset_coil=reset_coil,
                negated=negated_coil,
                in_cp=coil_in_cp,
                out_cp=coil_out_cp,
            )
        )
        elements.extend(self._rails_xml(left_id, contact_ids[0], right_id, coil_id))
        self._wrap_rung(rung_id, comment, elements, n_edges, height=81.4)

    def add_fb_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        fb_def: str,
        fb_inst: str,
        in_pins: list[tuple[str, ...]],
        out_pins: list[tuple[str, ...]],
        out_coil_var: str,
        *,
        in_power_pin: str = "Enable",
        out_power_pin: str = "Done",
    ) -> None:
        if not contacts:
            raise Smc2Error("add_fb_rung requires at least one contact.")
        rung_id = self.next_guid()
        fb_id = self.next_guid()
        coil_id = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()

        contact_specs = [_normalize_contact(c) for c in contacts]
        contact_ids = [self.next_guid() for _ in contact_specs]
        norm_in_pins = [_normalize_pin(p) for p in in_pins]
        norm_out_pins = [_normalize_pin(p) for p in out_pins]
        in_var_ids = [self.next_guid() for _ in norm_in_pins]
        out_var_ids = [self.next_guid() for _ in norm_out_pins]

        elements: list[str] = []
        n_edges = 0

        # 1. Input contact chain
        for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(contact_specs, contact_ids, strict=True)):
            if idx == 0:
                in_cp = self._edge_cp(
                    is_input_cp=True,
                    source_xml=self._ref_node("Source", left_id, is_input_conn=False),
                )
                n_edges += 1
            else:
                in_cp = self._stub_cp(contact_ids[idx - 1])

            if idx + 1 < len(contact_ids):
                out_cp = self._edge_cp(
                    is_input_cp=False,
                    target_xml=self._ref_node("Target", contact_ids[idx + 1], is_input_conn=True),
                )
            else:
                out_cp = self._edge_cp(
                    is_input_cp=False,
                    target_xml=self._fn_ref_node(
                        "Target",
                        fb_id,
                        is_input_conn=True,
                        pin_name=in_power_pin,
                        dtype="BOOL",
                        power_pin=True,
                    ),
                )
            n_edges += 1
            elements.append(self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp))

        # 2. Output coil
        coil_in_cp = self._edge_cp(
            is_input_cp=True,
            source_xml=self._fn_ref_node(
                "Source",
                fb_id,
                is_input_conn=False,
                pin_name=out_power_pin,
                dtype="BOOL",
                power_pin=True,
            ),
        )
        n_edges += 1
        coil_out_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._ref_node("Target", right_id, is_input_conn=True),
        )
        n_edges += 1
        elements.append(
            self._coil_xml(
                coil_id,
                out_coil_var,
                set_coil=False,
                reset_coil=False,
                negated=False,
                in_cp=coil_in_cp,
                out_cp=coil_out_cp,
            )
        )

        # 3. Input VariableElements
        for (pin_name, dtype, var_name, is_inout), vid in zip(norm_in_pins, in_var_ids, strict=True):
            cp = self._edge_cp(
                is_input_cp=False,
                target_xml=self._fn_ref_node(
                    "Target",
                    fb_id,
                    is_input_conn=True,
                    pin_name=pin_name,
                    dtype=dtype,
                    power_pin=False,
                    is_inout=is_inout,
                ),
                focusable=False,
            )
            n_edges += 1
            elements.append(self._var_element_xml(vid, var_name, cp))

        # 4. Output VariableElements
        for (pin_name, dtype, var_name, is_inout), vid in zip(norm_out_pins, out_var_ids, strict=True):
            cp = self._edge_cp(
                is_input_cp=True,
                source_xml=self._fn_ref_node(
                    "Source",
                    fb_id,
                    is_input_conn=False,
                    pin_name=pin_name,
                    dtype=dtype,
                    power_pin=False,
                    is_inout=is_inout,
                ),
                focusable=False,
            )
            n_edges += 1
            elements.append(self._var_element_xml(vid, var_name, cp))

        # 5. FunctionBlockElement ConnectionPoints (all stubs in exact pin order)
        # Motion Control FBs place Axis (IN_OUT _sAXIS_REF) at index 0 and PowerPin at index 1;
        # standard IEC FBs (e.g. TON, CTU) place PowerPin (In/Q) at index 0.
        fb_cps: list[str] = []
        if in_var_ids and norm_in_pins[0][3]:
            fb_cps.append(self._stub_cp(in_var_ids[0]))
            fb_cps.append(self._stub_cp(contact_ids[-1]))
            for vid in in_var_ids[1:]:
                fb_cps.append(self._stub_cp(vid))
        else:
            fb_cps.append(self._stub_cp(contact_ids[-1]))
            for vid in in_var_ids:
                fb_cps.append(self._stub_cp(vid))

        if out_var_ids and norm_out_pins[0][3]:
            fb_cps.append(self._stub_cp(out_var_ids[0]))
            fb_cps.append(self._stub_cp(coil_id))
            for vid in out_var_ids[1:]:
                fb_cps.append(self._stub_cp(vid))
        else:
            fb_cps.append(self._stub_cp(coil_id))
            for vid in out_var_ids:
                fb_cps.append(self._stub_cp(vid))

        elements.append(
            f'<DiagramElement i:type="FunctionBlockElement">{self._empty_comment()}'
            f"<Id>{fb_id}</Id>"
            f'<ConnectionPoints z:Size="{len(fb_cps)}">' + "".join(fb_cps) + "</ConnectionPoints>"
            f"<Definition>{_xml_text(fb_def)}</Definition>"
            f"<IsUserDefinedType>false</IsUserDefinedType>"
            f"<Name>{_xml_text(fb_inst)}</Name>"
            f"</DiagramElement>"
        )

        # 6-7. Rails
        elements.extend(self._rails_xml(left_id, contact_ids[0], right_id, coil_id))
        fb_height = max(140.0, 50.0 + 28.0 * max(len(norm_in_pins) + 1, len(norm_out_pins) + 1))
        self._wrap_rung(rung_id, comment, elements, n_edges, height=fb_height)

    def add_move_rung(
        self,
        comment: str,
        in_var: str,
        out_var: str,
        data_type: str = "LREAL",
        *,
        contact_var: str = "P_On",
        contact_nc: bool = False,
    ) -> None:
        rung_id = self.next_guid()
        fn_id = self.next_guid()
        in_vid = self.next_guid()
        out_vid = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()
        cid = self.next_guid()

        elements: list[str] = []
        n_edges = 0

        # 1. Contact
        c_in = self._edge_cp(
            is_input_cp=True,
            source_xml=self._ref_node("Source", left_id, is_input_conn=False),
        )
        n_edges += 1
        c_out = self._edge_cp(
            is_input_cp=False,
            target_xml=self._fn_ref_node(
                "Target",
                fn_id,
                is_input_conn=True,
                pin_name="EN",
                dtype="BOOL",
                power_pin=True,
            ),
        )
        n_edges += 1
        elements.append(self._contact_xml(cid, contact_var, nc=contact_nc, pos_edge=False, in_cp=c_in, out_cp=c_out))

        # 2. Input VariableElement
        in_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._fn_ref_node(
                "Target",
                fn_id,
                is_input_conn=True,
                pin_name="In",
                dtype=data_type,
                power_pin=False,
            ),
            focusable=False,
        )
        n_edges += 1
        elements.append(self._var_element_xml(in_vid, in_var, in_cp))

        # 3. Output VariableElement
        out_cp = self._edge_cp(
            is_input_cp=True,
            source_xml=self._fn_ref_node(
                "Source",
                fn_id,
                is_input_conn=False,
                pin_name="Out",
                dtype=data_type,
                power_pin=False,
            ),
            focusable=False,
        )
        n_edges += 1
        elements.append(self._var_element_xml(out_vid, out_var, out_cp))

        # 4. FunctionElement (MOVE): CP0=stub EN, CP1=stub In, CP2=full ENO->RightPowerRail, CP3=stub Out
        eno_cp = (
            f'<ConnectionPoint i:type="FunctionConnectionPoint">'
            f'<Comment i:nil="true" />'
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f'<Edges z:Size="1"><ConnectionPointEdge>{self._empty_comment()}'
            f"<Id>00000000-0000-0000-0000-000000000000</Id>"
            f'<Source i:nil="true" />'
            f"{self._ref_node('Target', right_id, is_input_conn=True)}"
            f"<Focusable>true</Focusable>"
            f"</ConnectionPointEdge></Edges>"
            f"<IsInputConnection>false</IsInputConnection>"
            f"<CommentRowHeight>0</CommentRowHeight>"
            f"<DataType>BOOL</DataType>"
            f"<FallingEdge>false</FallingEdge>"
            f"<IsInOut>false</IsInOut>"
            f"<IsUserCreatedPin>false</IsUserCreatedPin>"
            f"<Name>ENO</Name>"
            f"<Negated>false</Negated>"
            f"<PowerPin>true</PowerPin>"
            f"<RisingEdge>false</RisingEdge>"
            f"<Virtual>false</Virtual>"
            f"</ConnectionPoint>"
        )
        n_edges += 1
        fn_cps = self._stub_cp(cid) + self._stub_cp(in_vid) + eno_cp + self._stub_cp(out_vid)
        elements.append(
            f'<DiagramElement i:type="FunctionElement">{self._empty_comment()}'
            f"<Id>{fn_id}</Id>"
            f'<ConnectionPoints z:Size="4">{fn_cps}</ConnectionPoints>'
            f"<IsPolynomial>false</IsPolynomial>"
            f"<IsUserDefinedType>false</IsUserDefinedType>"
            f"<Name>MOVE</Name>"
            f"</DiagramElement>"
        )

        # 5-6. Rails
        elements.extend(self._rails_xml(left_id, cid, right_id, fn_id))
        self._wrap_rung(rung_id, comment, elements, n_edges, height=81.4)

    def add_parallel_or_rung(
        self,
        comment: str,
        branches: list[list[tuple[str, ...]]],
        coil_var: str,
        *,
        post_contacts: list[tuple[str, ...]] | tuple[tuple[str, ...], ...] = (),
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        """Experimental v1.30 XML parallel OR rung using ``<DiagramElement i:type="Connection">``.

        Note: Per ``docs/SMC2_LADDER_SPEC.md``, Sysmac Studio's v1.30->v1.40+ converter
        can drop wires when a Connection feeds a downstream Contact. Prefer pure-series +
        Set/Reset coils in v1.30 XML or ``NdjsonLadderBuilder`` (v1.40+) for production.
        """
        if len(branches) < 2 or any(not b for b in branches):
            raise Smc2Error("add_parallel_or_rung requires at least 2 non-empty branches.")

        rung_id = self.next_guid()
        coil_id = self.next_guid()
        left_id = self.next_guid()
        right_id = self.next_guid()
        conn_id = self.next_guid()

        norm_branches = [[_normalize_contact(c) for c in b] for b in branches]
        branch_ids = [[self.next_guid() for _ in b] for b in norm_branches]
        norm_post = [_normalize_contact(c) for c in post_contacts]
        post_ids = [self.next_guid() for _ in norm_post]

        elements: list[str] = []
        n_edges = 0

        for b_specs, b_ids in zip(norm_branches, branch_ids, strict=True):
            for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(b_specs, b_ids, strict=True)):
                if idx == 0:
                    in_cp = self._edge_cp(
                        is_input_cp=True,
                        source_xml=self._ref_node("Source", left_id, is_input_conn=False),
                    )
                    n_edges += 1
                else:
                    in_cp = self._stub_cp(b_ids[idx - 1])
                next_id = b_ids[idx + 1] if idx + 1 < len(b_ids) else conn_id
                out_cp = self._edge_cp(
                    is_input_cp=False,
                    target_xml=self._ref_node("Target", next_id, is_input_conn=True),
                )
                n_edges += 1
                elements.append(
                    self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp)
                )

        # Match real Sysmac Studio v1.30 XML (parallel sample.smc2):
        # Connection holds STUBs only, downstream element owns the incoming EDGE (src=conn_id),
        # and Connection is serialized after RightPowerRail.
        conn_out_target = post_ids[0] if post_ids else coil_id
        conn_cps = "".join(self._stub_cp(b_ids[-1]) for b_ids in branch_ids) + self._stub_cp(conn_out_target)
        conn_xml = (
            f'<DiagramElement i:type="Connection">{self._empty_comment()}'
            f"<Id>{conn_id}</Id>"
            f'<ConnectionPoints z:Size="{len(branch_ids) + 1}">{conn_cps}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>"
        )

        for idx, ((var_name, nc, pos_edge), cid) in enumerate(zip(norm_post, post_ids, strict=True)):
            if idx == 0:
                in_cp = self._edge_cp(
                    is_input_cp=True,
                    source_xml=self._ref_node("Source", conn_id, is_input_conn=False),
                )
                n_edges += 1
            else:
                in_cp = self._stub_cp(post_ids[idx - 1])
            next_id = post_ids[idx + 1] if idx + 1 < len(post_ids) else coil_id
            out_cp = self._edge_cp(
                is_input_cp=False,
                target_xml=self._ref_node("Target", next_id, is_input_conn=True),
            )
            n_edges += 1
            elements.append(
                self._contact_xml(cid, var_name, nc=nc, pos_edge=pos_edge, in_cp=in_cp, out_cp=out_cp)
            )

        if post_ids:
            coil_in_cp = self._stub_cp(post_ids[-1])
        else:
            coil_in_cp = self._edge_cp(
                is_input_cp=True,
                source_xml=self._ref_node("Source", conn_id, is_input_conn=False),
            )
            n_edges += 1
        coil_out_cp = self._edge_cp(
            is_input_cp=False,
            target_xml=self._ref_node("Target", right_id, is_input_conn=True),
        )
        n_edges += 1
        elements.append(
            self._coil_xml(
                coil_id,
                coil_var,
                set_coil=set_coil,
                reset_coil=reset_coil,
                negated=negated_coil,
                in_cp=coil_in_cp,
                out_cp=coil_out_cp,
            )
        )

        # LeftPowerRail lists branch first-contact stubs in reverse order (verified against Sysmac Studio v1.30
        # parallel sample.smc2 and F7_Val_LD_Only_7.smc2).
        left_cps = "".join(self._stub_cp(b_ids[0]) for b_ids in reversed(branch_ids))
        elements.append(
            f'<DiagramElement i:type="LeftPowerRail">{self._empty_comment()}'
            f"<Id>{left_id}</Id>"
            f'<ConnectionPoints z:Size="{len(branch_ids)}">{left_cps}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>"
        )
        elements.append(
            f'<DiagramElement i:type="RightPowerRail">{self._empty_comment()}'
            f"<Id>{right_id}</Id>"
            f'<ConnectionPoints z:Size="1">{self._stub_cp(coil_id)}</ConnectionPoints>'
            f"<Name />"
            f"</DiagramElement>"
        )
        elements.append(conn_xml)
        self._wrap_rung(rung_id, comment, elements, n_edges, height=max(81.4, 42.0 * len(branch_ids)))

    def to_xml(self) -> str:
        last_id = self.next_guid()
        xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<LadderDiagram xmlns:i="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:z="http://schemas.microsoft.com/2003/10/Serialization/">'
            f"<ConsecutiveLastId>{last_id}</ConsecutiveLastId>"
            f'<Elements z:Size="{len(self._rungs)}">'
            + "".join(self._rungs)
            + "</Elements>"
            "<ReduceSizeFormat />"
            "</LadderDiagram>"
        )
        empty_comment_index = 0

        def intern_empty_comment(_match: re.Match[str]) -> str:
            nonlocal empty_comment_index
            empty_comment_index += 1
            if empty_comment_index == 1:
                return '<Comment z:Id="3" />'
            return '<Comment z:Ref="3" i:nil="true" />'

        return re.sub(
            r'<Comment z:(?:Id|Ref)="3"(?: i:nil="true")? />',
            intern_empty_comment,
            xml,
        )


class NdjsonLadderBuilder:
    """Builds Sysmac Studio v1.40–v1.60 NDJSON ladder sections (``CLs`` + ``VLs``).

    Each rung is emitted as a compact JSON line containing ``CMT``, ``LRI``, ``RRI``,
    ``CLs`` (explicit ``(X, Y)`` grid elements), and ``VLs`` (vertical branch wires).
    """

    def __init__(self) -> None:
        self._rungs: list[dict[str, Any]] = []

    def add_series_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        coil_var: str,
        *,
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        if not contacts:
            raise Smc2Error("add_series_rung requires at least one contact.")
        cls: list[dict[str, Any]] = []
        for x, spec in enumerate(contacts):
            var_name, nc, pos_edge = _normalize_contact(spec)
            cls.append({"T": "C", "X": x, "Y": 0, "V": var_name, "NC": nc, "PE": pos_edge})
        coil_x = len(contacts)
        cls.append(
            {
                "T": "O",
                "X": coil_x,
                "Y": 0,
                "V": coil_var,
                "S": set_coil,
                "R": reset_coil,
                "N": negated_coil,
            }
        )
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": 1},
                "RRI": {"X": coil_x + 1, "Y": 0, "H": 1},
                "CLs": cls,
                "VLs": [],
            }
        )

    def add_parallel_or_rung(
        self,
        comment: str,
        branches: list[list[tuple[str, ...]]],
        coil_var: str,
        *,
        post_contacts: list[tuple[str, ...]] | tuple[tuple[str, ...], ...] = (),
        set_coil: bool = False,
        reset_coil: bool = False,
        negated_coil: bool = False,
    ) -> None:
        if len(branches) < 2 or any(not b for b in branches):
            raise Smc2Error("add_parallel_or_rung requires at least 2 non-empty branches.")
        cls: list[dict[str, Any]] = []
        branch_cols = max(len(b) for b in branches)
        for y, branch in enumerate(branches):
            for x, spec in enumerate(branch):
                var_name, nc, pos_edge = _normalize_contact(spec)
                cls.append({"T": "C", "X": x, "Y": y, "V": var_name, "NC": nc, "PE": pos_edge})

        max_y = len(branches) - 1
        vls: list[dict[str, int]] = [
            {"X": 0, "Y1": 0, "Y2": max_y},
            {"X": branch_cols, "Y1": 0, "Y2": max_y},
        ]
        cur_x = branch_cols
        for spec in post_contacts:
            var_name, nc, pos_edge = _normalize_contact(spec)
            cls.append({"T": "C", "X": cur_x, "Y": 0, "V": var_name, "NC": nc, "PE": pos_edge})
            cur_x += 1

        cls.append(
            {
                "T": "O",
                "X": cur_x,
                "Y": 0,
                "V": coil_var,
                "S": set_coil,
                "R": reset_coil,
                "N": negated_coil,
            }
        )
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": max_y + 1},
                "RRI": {"X": cur_x + 1, "Y": 0, "H": max_y + 1},
                "CLs": cls,
                "VLs": vls,
            }
        )

    def add_fb_rung(
        self,
        comment: str,
        contacts: list[tuple[str, ...]],
        fb_def: str,
        fb_inst: str,
        in_pins: list[tuple[str, ...]],
        out_pins: list[tuple[str, ...]],
        out_coil_var: str,
        *,
        in_power_pin: str = "Enable",
        out_power_pin: str = "Done",
    ) -> None:
        if not contacts:
            raise Smc2Error("add_fb_rung requires at least one contact.")
        cls: list[dict[str, Any]] = []
        for x, spec in enumerate(contacts):
            var_name, nc, pos_edge = _normalize_contact(spec)
            cls.append({"T": "C", "X": x, "Y": 0, "V": var_name, "NC": nc, "PE": pos_edge})
        fb_x = len(contacts)
        cls.append(
            {
                "T": "FB",
                "X": fb_x,
                "Y": 0,
                "D": fb_def,
                "I": fb_inst,
                "IPP": in_power_pin,
                "OPP": out_power_pin,
                "IN": [list(_normalize_pin(p)) for p in in_pins],
                "OUT": [list(_normalize_pin(p)) for p in out_pins],
            }
        )
        coil_x = fb_x + 1
        cls.append(
            {
                "T": "O",
                "X": coil_x,
                "Y": 0,
                "V": out_coil_var,
                "S": False,
                "R": False,
                "N": False,
            }
        )
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": 1},
                "RRI": {"X": coil_x + 1, "Y": 0, "H": 1},
                "CLs": cls,
                "VLs": [],
            }
        )

    def add_move_rung(
        self,
        comment: str,
        in_var: str,
        out_var: str,
        data_type: str = "LREAL",
        *,
        contact_var: str = "P_On",
        contact_nc: bool = False,
    ) -> None:
        cls: list[dict[str, Any]] = [
            {"T": "C", "X": 0, "Y": 0, "V": contact_var, "NC": contact_nc, "PE": False},
            {"T": "FN", "X": 1, "Y": 0, "D": "MOVE", "DT": data_type, "IN": in_var, "OUT": out_var},
        ]
        self._rungs.append(
            {
                "CMT": comment,
                "LRI": {"X": 0, "Y": 0, "H": 1},
                "RRI": {"X": 2, "Y": 0, "H": 1},
                "CLs": cls,
                "VLs": [],
            }
        )

    def to_ndjson(self) -> str:
        return "\n".join(json.dumps(r, separators=(",", ":")) for r in self._rungs) + "\n"

    @staticmethod
    def parse_ndjson(text: str) -> list[dict[str, Any]]:
        rungs: list[dict[str, Any]] = []
        for idx, line in enumerate(text.splitlines()):
            s = line.strip()
            if not s:
                continue
            obj = json.loads(s)
            if not isinstance(obj, dict) or "CLs" not in obj or "VLs" not in obj:
                raise Smc2Error(f"Invalid NDJSON ladder rung at line {idx + 1}")
            rungs.append(obj)
        return rungs
