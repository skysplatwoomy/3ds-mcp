"""Pair, diagnose and operate a 3ds-mcp service from the terminal."""

from __future__ import annotations

import argparse
import getpass
import importlib.metadata
import json
import os
import signal
import sys
import tempfile
from pathlib import Path

from .config import client_entry, configure, default_config, from_config, pair
from .crashes import analyze_file, resolve_elf
from .packages import inspect_cia
from .preflight import preflight, profiles
from .protocol import PORT, Error, discover
from .saves import load_save
from .simulator import Simulator
from .tools import TOOLS, description, invoke, json_result, schema
from .workspace import local_path


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=(
            "Examples: 3ds-mcp pair --ip 192.168.1.20 | 3ds-mcp press A duration_ms=100 | "
            '3ds-mcp call touch \'{"x":100,"y":40}\' | 3ds-mcp tools execute_sequence'
        ),
    )
    parser.add_argument(
        "command",
        choices=[
            "pair",
            "doctor",
            "check_sd",
            "configure",
            "entry",
            "discover",
            "tools",
            "call",
            "session",
            "simulate",
            *TOOLS,
        ],
    )
    parser.add_argument("args", nargs="*", metavar="ARG")
    parser.add_argument(
        "--config", type=Path, default=default_config(), help="private pairing file"
    )
    parser.add_argument("--ip", help="numeric LAN address, overriding discovery or saved IP")
    parser.add_argument("--port", type=int, help=f"LAN port (default {PORT})")
    parser.add_argument(
        "--workspace", type=Path, default=Path.cwd(), help="local root for artifacts and uploads"
    )
    parser.add_argument(
        "--sim-binary", type=Path, help="explicit path to a trusted local simulator executable"
    )
    parser.add_argument(
        "--offline", action="store_true", help="check PC dependencies only with doctor"
    )
    parser.add_argument(
        "--check-discovery",
        action="store_true",
        help="with online doctor, test directed UDP after closing the authenticated session",
    )
    parser.add_argument(
        "--replace", action="store_true", help="replace an existing pairing after authentication"
    )
    parser.add_argument(
        "--key-stdin",
        action="store_true",
        help="read pairing key on stdin instead of interactive prompt",
    )
    return parser.parse_intermixed_args()


def tool_args(name, params):
    model = schema(name)
    if len(params) == 1 and params[0].lstrip().startswith("{"):
        return json.loads(params[0])
    keys = list(model.model_fields)
    data = {}
    for value in params:
        if "=" in value:
            key, value = value.split("=", 1)
        else:
            key = next((k for k in keys if k not in data), None)
        if not key or key in data:
            raise ValueError("Unexpected or repeated argument")
        field = model.model_fields.get(key)
        if field and field.annotation is str and not value.startswith('"'):
            data[key] = value
        else:
            try:
                data[key] = json.loads(value)
            except json.JSONDecodeError:
                data[key] = value
    return data


def doctor(args):
    result = {
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "packages": {
            name: importlib.metadata.version(name)
            for name in (
                "3ds-mcp",
                "mcp",
                "PyNaCl",
                "Pillow",
                "pydantic",
                "tomlkit",
                "pyelftools",
                "anyio",
            )
        },
        "workspace": str(args.workspace.resolve()),
        "paired": args.config.is_file(),
        "supported_luma": [p["version"] for p in profiles()],
    }
    if not args.workspace.is_dir() or not os.access(args.workspace, os.R_OK | os.W_OK):
        raise OSError("Choose a readable, writable workspace directory")
    if not args.offline:
        with from_config(args.config, ip=args.ip, port=args.port, workspace=args.workspace) as c:
            result["device"] = c.diagnostics()
            frame = c.observe()
            result["capture"] = {
                "top": frame.top.size,
                "bottom": frame.bottom.size,
                "hash": frame.digest(),
                "transfer": frame.status["transfer"],
            }
        # The resident services UDP only while it has no active TCP session.
        if args.check_discovery:
            try:
                found = discover(c.link.port, address=c.link.host)
                status = "reply" if c.link.host in found else "no_reply"
            except OSError:
                status = "socket_error"
            result["directed_udp"] = {"status": status}
            if status != "reply":
                result["directed_udp"]["advice"] = (
                    "Authenticated TCP worked. Reuse this profile and pass --ip ADDRESS "
                    "if the console address changes."
                )
    return result


def simulate(args):
    if args.config.resolve() == default_config().resolve() or args.config.exists():
        raise ValueError("Use --config with a new, separate temporary pairing filename")
    with (
        tempfile.TemporaryDirectory(prefix="3ds-mcp-") as folder,
        Simulator(Path(folder), args.port or 0, binary=args.sim_binary) as sim,
    ):
        info = pair(args.config, sim.keys["admin"], "127.0.0.1", sim.port)
        stat = args.config.stat()
        print(json_result(info), flush=True)
        try:
            return {"exit": sim.process.wait()}
        finally:
            if args.config.exists() and os.path.samestat(stat, args.config.stat()):
                args.config.unlink()


def run(args):
    cmd = args.command
    if args.check_discovery and (cmd != "doctor" or args.offline):
        raise ValueError("--check-discovery requires online doctor")
    if args.sim_binary and cmd != "simulate":
        raise ValueError("Use --sim-binary only with simulate")
    if cmd in ("pair", "doctor", "discover", "entry", "simulate", "session") and args.args:
        raise ValueError(f"{cmd} accepts options only")
    if cmd == "discover":
        return discover(args.port or PORT, address=args.ip or "255.255.255.255")
    if cmd == "tools":
        if not args.args:
            return TOOLS
        if len(args.args) != 1:
            raise ValueError("Specify exactly one tool name")
        return {
            "schema": schema(args.args[0]).model_json_schema(),
            "description": description(args.args[0]),
        }
    if cmd == "pair":
        if not args.key_stdin and not sys.stdin.isatty():
            raise ValueError("Use a terminal for pairing or explicitly pass --key-stdin")
        prompt = "Private 32-digit hex key from the CIA: "
        raw = sys.stdin.readline() if args.key_stdin else getpass.getpass(prompt)
        try:
            key = bytes.fromhex(raw.replace("-", ""))
        except ValueError as exc:
            raise ValueError("Enter the 32 hexadecimal digits shown in the manager") from exc
        return pair(args.config, key, args.ip, args.port or PORT, replace=args.replace)
    if cmd == "check_sd":
        if len(args.args) != 1:
            raise ValueError("Provide a path to an SD backup or mounted SD directory")
        return preflight(Path(args.args[0]))
    if cmd == "doctor":
        return doctor(args)
    if cmd == "entry":
        return {"mcpServers": {"3ds-mcp": client_entry(args.config, args.workspace)}}
    if cmd == "configure":
        if len(args.args) != 1:
            raise ValueError("Specify a JSON or TOML MCP client file")
        return configure(Path(args.args[0]).expanduser(), args.config, args.workspace)
    if cmd == "simulate":
        return simulate(args)
    if cmd == "call":
        if not args.args:
            raise ValueError("Specify a tool name and optional JSON object")
        cmd = args.args.pop(0)
    if cmd in ("inspect_cia", "symbolicate", "analyze_dump", "verify_save"):
        # Local inspection does not require a console, credentials or a simulator.
        values = schema(cmd).model_validate(tool_args(cmd, args.args))

        def source(name):
            return local_path(args.workspace.resolve(strict=True), name, args.config.resolve())

        if cmd == "symbolicate":
            return resolve_elf(source(values.elf), values.addresses)
        path = source(values.local)
        if cmd == "inspect_cia":
            return inspect_cia(path)
        if cmd == "verify_save":
            return load_save(path, values.app_id)[1]
        return analyze_file(path, values.app_id, source(values.elf) if values.elf else None)
    with from_config(args.config, ip=args.ip, port=args.port, workspace=args.workspace) as c:
        if cmd == "session":
            for line in sys.stdin:
                try:
                    request = json.loads(line)
                    result = invoke(c, request["name"], request.get("arguments", {}))
                    print(json_result(result), flush=True)
                except (ValueError, KeyError, TypeError, Error, OSError) as exc:
                    print(json.dumps({"error": str(exc)}), flush=True)
            return None
        if cmd == "hold":
            raise ValueError("Use session, execute_sequence or MCP for holds across calls")
        return invoke(c, cmd, tool_args(cmd, args.args))


def main():
    try:
        args = parse_args()
        if args.command == "simulate":
            signal.signal(signal.SIGTERM, signal.default_int_handler)
        value = run(args)
        if value is not None:
            print(json_result(value))
            if args.command == "check_sd" and value["blockers"]:
                raise SystemExit(2)
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except (Error, OSError, ValueError, TypeError, RuntimeError) as exc:
        print(
            json.dumps(
                {"error": str(exc), "code": exc.code if isinstance(exc, Error) else "LOCAL"}
            ),
            file=sys.stderr,
        )
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
