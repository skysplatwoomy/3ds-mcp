"""Explicit public RPC surface shared by stdio MCP and the CLI."""

from __future__ import annotations

import base64
import inspect
import json
from functools import cache
from typing import get_type_hints

from pydantic import ConfigDict, create_model

from .client import Console
from .protocol import ROLES, Error
from .vision import Observation

GROUPS = {
    "observer": """connect ping device_status diagnostics firmware benchmark reconnect observe screenshot
                 wait_for_change wait_for_stable record""",
    "player": """press hold release release_all touch swipe circle_pad c_stick type_text execute_sequence
               list_titles get_title_info preview_title launch close_title restart""",
    "developer": """sd_list sd_free_space sd_hash sd_mkdir sd_read sd_write upload download
                   sd_move sd_delete sync list_homebrew run_3dsx inspect_cia preview_cia install_cia update_cia deploy
                   debug_status debug_control read_logs run_test performance collect_artifacts
                   list_crashes crash_report analyze_dump symbolicate""",
    "admin": """adopt_title uninstall stage_service_update reboot shutdown list_saves backup_save
                verify_save restore_save preview_restore import_save export_save""",
}
TOOLS = {name: role for role, names in GROUPS.items() for name in names.split()}
READ_ONLY = {
    "firmware",
    "benchmark",
    "debug_status",
    "read_logs",
    "performance",
    "list_crashes",
    "crash_report",
    "analyze_dump",
    "symbolicate",
    "ping",
    "connect",
    "device_status",
    "diagnostics",
    "observe",
    "list_titles",
    "get_title_info",
    "inspect_cia",
    "preview_cia",
    "preview_title",
    "preview_restore",
    "list_saves",
    "verify_save",
    "list_homebrew",
    "sd_list",
    "sd_free_space",
    "sd_hash",
    "sd_read",
    "wait_for_change",
    "wait_for_stable",
}


@cache
def schema(name: str):
    if name not in TOOLS:
        raise ValueError(f"Unknown operation {name!r}")
    method = getattr(Console, name)
    hints = get_type_hints(method)
    fields = {}
    for key, p in inspect.signature(method).parameters.items():
        if key == "self":
            continue
        fields[key] = (hints[key], ... if p.default is p.empty else p.default)
    return create_model(
        name + "Arguments",
        __config__=ConfigDict(extra="forbid", strict=True, allow_inf_nan=False),
        **fields,
    )


def invoke(console: Console, name: str, arguments: dict):
    model = schema(name)
    values = model.model_validate(arguments)
    if console.link.expected and ROLES.index(console.link.expected[0]) < ROLES.index(TOOLS[name]):
        raise Error("DENIED", f"{name} requires {TOOLS[name]} access")
    return getattr(console, name)(**values.model_dump())


def description(name: str) -> str:
    return inspect.getdoc(getattr(Console, name)) or name


def present(value) -> tuple[object, list[bytes]]:
    """Extract native images without downscaling, including from compound operations."""
    images = []

    def visit(obj):
        if isinstance(obj, Observation):
            images.extend(obj.png(screen) for screen in ("top", "bottom"))
            return {**obj.status, "images": ["top", "bottom"]}
        if isinstance(obj, dict):
            return {k: visit(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [visit(v) for v in obj]
        return obj

    return visit(value), images


def json_result(value):
    content, images = present(value)
    if images:
        content["png_base64"] = [base64.b64encode(image).decode() for image in images]
    return json.dumps(content, ensure_ascii=False, allow_nan=False)
