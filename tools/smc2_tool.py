"""Offline inspector and generator for Sysmac Studio ``.smc2`` project files.

Backward-compatible CLI entry point and re-export shim for :mod:`tools.smc2`.
Supports both package imports (``from tools import smc2_tool``) and direct CLI
execution (``python tools/smc2_tool.py ...``).
"""

from __future__ import annotations

import sys

try:
    from tools.smc2.audit import _SMC2_BARE_EDIT_RE, _SMC2_EXPLICIT_VERSION_RE, audit_project, catalog_smc2_directory, diff_archives, parse_smc2_sample_name, verify_archive  # noqa: F401, I001
    from tools.smc2.axes import SHARED_STATION_GLOBAL_NAMES, _apply_axis_xml_updates, _format_compact_number, _get_axis_xml_options, _get_axis_xml_value, _parse_axis_number, _prefix_axis_tag, _set_axis_xml_field, generate_multiaxis_tsv, op_add_axis, op_set_axis  # noqa: F401, I001
    from tools.smc2.cli import _cmd_add_axis, _cmd_add_ld_pou, _cmd_add_st_pou, _cmd_add_var, _cmd_audit, _cmd_build_ladder, _cmd_catalog, _cmd_check_contract, _cmd_diff, _cmd_export_code, _cmd_export_ld, _cmd_export_st, _cmd_fix_section0, _cmd_gen_multiaxis, _cmd_info, _cmd_list, _cmd_list_axes, _cmd_list_pous, _cmd_publish, _cmd_remove_var, _cmd_set_axis, _cmd_set_task, _cmd_sim3d, _cmd_sync, _cmd_sync_ld, _cmd_sync_st, _cmd_unpublish, _cmd_verify, _finish, build_parser, main  # noqa: F401, I001
    from tools.smc2.contract import check_contract, format_contract_report  # noqa: F401, I001
    from tools.smc2.diff import format_semantic_diff, semantic_diff  # noqa: F401, I001
    from tools.smc2.ld_builders import LadderBuilder, NdjsonLadderBuilder, _normalize_contact, _normalize_pin, _xml_text  # noqa: F401, I001
    from tools.smc2.ld_ops import _compile_ld_spec, _format_ld_export_text, _load_ld_spec, _project_uses_ndjson_ld, _resolve_ld_section, _spec_parse_coil, _spec_parse_contact, _spec_parse_pin, op_add_ld_pou, op_export_ld, op_sync_ld  # noqa: F401, I001
    from tools.smc2.ld_templates import SERVO_LOCAL_VARS, THREE_SERVO_SEQUENCE_GLOBALS, THREE_WIRE_GLOBALS, _add_3wire_rungs, _add_servo_rungs, _add_three_servo_sequence_rungs, _standard_hmi_global_rows, _three_servo_sequence_global_rows, _three_servo_sequence_local_vars, _update_section_mc_mcr, op_build_ladder  # noqa: F401, I001
    from tools.smc2.models import _AXIS_COUNT_MODE_ENUM_TO_NAME, _AXIS_COUNT_MODE_NAME_TO_ENUM, _AXIS_SOFT_LIMIT_ENUM_TO_NAME, _AXIS_SOFT_LIMIT_NAME_TO_ENUM, _AXIS_TYPE_ENUM_TO_NAME, _AXIS_TYPE_NAME_TO_ENUM, _AXIS_UNIT_ENUM_TO_NAME, _AXIS_UNIT_NAME_TO_ENUM, _AXIS_UNIT_VALUE2_TAGS, _AXIS_USE_ENUM_TO_NAME, _AXIS_USE_NAME_TO_ENUM, ATTR_RE, DEFAULT_PUBLISH_VALUE, ELEMENTARY_TYPES, GROUP_RE, MAX_SMC2_TOTAL_BYTES, MAX_SMC2_XML_ENTRY_BYTES, PUBLISH_TEXT_TO_XML, VAR_RE, AxisInfo, PouInfo, Project, Smc2Error, Var, VarTable, _parse_vars, _read_zip_member_bounded, _safe_xml_fromstring  # noqa: F401, I001
    from tools.smc2.pous import _ASSOC_PROG_XML, _BOOKMARK_GROUP_XML, _ENTITY_TAG_RE, _allocate_unique_filename, _collect_all_guids, _find_entity_span, _import_smc2_svg, _insert_into_child_entities, _pou_short_type, _resolve_st_body, _safe_filename_stem, _store_oem, _sync_pou_tsvs, op_add_st_pou, op_export_code, op_export_ld_svg, op_export_st, op_set_task, op_sync_st  # noqa: F401, I001
    from tools.smc2.sim3d import format_sim3d_report, inspect_sim3d  # noqa: F401, I001
    from tools.smc2.slwd import _parse_slwd_kv_line, _parse_slwd_var_objects, _slwd_uses_kv_syntax, is_slwd_text, parse_slwd_variables, patch_slwd_variables, remove_slwd_variables  # noqa: F401, I001
    from tools.smc2.vars import _attr, _collect_existing_ids, _collect_ladder_variables, _ensure_local_vars, _find_var_references, _fresh_uuid, _insert_xml_var_into_group, _is_local_supported_type, _is_supported_type, _is_valid_ident, _new_external_element, _new_global_element, _new_local_element, _op_sync_global, _publication_xml, _read_local_tsv, _resolve_pou_table, _resolve_slwd_table, _separator, _set_attrs, _slwd_var_tables, _store_slwd, _sync_var_external, op_add_var, op_fix_section0, op_publish, op_remove_var, op_sync, op_unpublish, read_tsv  # noqa: F401, I001
except ImportError:
    from smc2.audit import _SMC2_BARE_EDIT_RE, _SMC2_EXPLICIT_VERSION_RE, audit_project, catalog_smc2_directory, diff_archives, parse_smc2_sample_name, verify_archive  # noqa: F401, I001
    from smc2.axes import SHARED_STATION_GLOBAL_NAMES, _apply_axis_xml_updates, _format_compact_number, _get_axis_xml_options, _get_axis_xml_value, _parse_axis_number, _prefix_axis_tag, _set_axis_xml_field, generate_multiaxis_tsv, op_add_axis, op_set_axis  # noqa: F401, I001
    from smc2.cli import _cmd_add_axis, _cmd_add_ld_pou, _cmd_add_st_pou, _cmd_add_var, _cmd_audit, _cmd_build_ladder, _cmd_catalog, _cmd_check_contract, _cmd_diff, _cmd_export_code, _cmd_export_ld, _cmd_export_st, _cmd_fix_section0, _cmd_gen_multiaxis, _cmd_info, _cmd_list, _cmd_list_axes, _cmd_list_pous, _cmd_publish, _cmd_remove_var, _cmd_set_axis, _cmd_set_task, _cmd_sim3d, _cmd_sync, _cmd_sync_ld, _cmd_sync_st, _cmd_unpublish, _cmd_verify, _finish, build_parser, main  # noqa: F401, I001
    from smc2.contract import check_contract, format_contract_report  # noqa: F401, I001
    from smc2.diff import format_semantic_diff, semantic_diff  # noqa: F401, I001
    from smc2.ld_builders import LadderBuilder, NdjsonLadderBuilder, _normalize_contact, _normalize_pin, _xml_text  # noqa: F401, I001
    from smc2.ld_ops import _compile_ld_spec, _format_ld_export_text, _load_ld_spec, _project_uses_ndjson_ld, _resolve_ld_section, _spec_parse_coil, _spec_parse_contact, _spec_parse_pin, op_add_ld_pou, op_export_ld, op_sync_ld  # noqa: F401, I001
    from smc2.ld_templates import SERVO_LOCAL_VARS, THREE_SERVO_SEQUENCE_GLOBALS, THREE_WIRE_GLOBALS, _add_3wire_rungs, _add_servo_rungs, _add_three_servo_sequence_rungs, _standard_hmi_global_rows, _three_servo_sequence_global_rows, _three_servo_sequence_local_vars, _update_section_mc_mcr, op_build_ladder  # noqa: F401, I001
    from smc2.models import _AXIS_COUNT_MODE_ENUM_TO_NAME, _AXIS_COUNT_MODE_NAME_TO_ENUM, _AXIS_SOFT_LIMIT_ENUM_TO_NAME, _AXIS_SOFT_LIMIT_NAME_TO_ENUM, _AXIS_TYPE_ENUM_TO_NAME, _AXIS_TYPE_NAME_TO_ENUM, _AXIS_UNIT_ENUM_TO_NAME, _AXIS_UNIT_NAME_TO_ENUM, _AXIS_UNIT_VALUE2_TAGS, _AXIS_USE_ENUM_TO_NAME, _AXIS_USE_NAME_TO_ENUM, ATTR_RE, DEFAULT_PUBLISH_VALUE, ELEMENTARY_TYPES, GROUP_RE, MAX_SMC2_TOTAL_BYTES, MAX_SMC2_XML_ENTRY_BYTES, PUBLISH_TEXT_TO_XML, VAR_RE, AxisInfo, PouInfo, Project, Smc2Error, Var, VarTable, _parse_vars, _read_zip_member_bounded, _safe_xml_fromstring  # noqa: F401, I001
    from smc2.pous import _ASSOC_PROG_XML, _BOOKMARK_GROUP_XML, _ENTITY_TAG_RE, _allocate_unique_filename, _collect_all_guids, _find_entity_span, _import_smc2_svg, _insert_into_child_entities, _pou_short_type, _resolve_st_body, _safe_filename_stem, _store_oem, _sync_pou_tsvs, op_add_st_pou, op_export_code, op_export_ld_svg, op_export_st, op_set_task, op_sync_st  # noqa: F401, I001
    from smc2.sim3d import format_sim3d_report, inspect_sim3d  # noqa: F401, I001
    from smc2.slwd import _parse_slwd_kv_line, _parse_slwd_var_objects, _slwd_uses_kv_syntax, is_slwd_text, parse_slwd_variables, patch_slwd_variables, remove_slwd_variables  # noqa: F401, I001
    from smc2.vars import _attr, _collect_existing_ids, _collect_ladder_variables, _ensure_local_vars, _find_var_references, _fresh_uuid, _insert_xml_var_into_group, _is_local_supported_type, _is_supported_type, _is_valid_ident, _new_external_element, _new_global_element, _new_local_element, _op_sync_global, _publication_xml, _read_local_tsv, _resolve_pou_table, _resolve_slwd_table, _separator, _set_attrs, _slwd_var_tables, _store_slwd, _sync_var_external, op_add_var, op_fix_section0, op_publish, op_remove_var, op_sync, op_unpublish, read_tsv  # noqa: F401, I001


if __name__ == "__main__":
    sys.exit(main())
