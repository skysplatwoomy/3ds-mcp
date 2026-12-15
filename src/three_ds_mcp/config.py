"""Pair once using a high-entropy key displayed on the physical console."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import tomlkit

from .client import Console
from .protocol import PORT, ROLES, Error, discover
from .workspace import is_link


def default_config() -> Path:
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / "3ds-mcp" / "pairing.json"


def _strict_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key. Resolve the ambiguity before continuing.")
            result[key] = value
        return result

    def reject_constant(_):
        raise ValueError("Non-finite number in JSON.")

    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)


def _read_current(path: Path, *, limit: int = 8 << 20) -> bytes | None:
    if is_link(path):
        raise ValueError("Refusing a linked configuration file")
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > limit:
        raise ValueError("Expected an unlinked, regular configuration file within the size limit")
    return path.read_bytes()


def _safe_write(path: Path, data: bytes, *, original: bytes | None, backup=False):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup_path = None
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".3ds-mcp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if original != _read_current(path):
            raise ValueError("Client configuration changed during setup. Review and retry.")
        if backup and original is not None:
            backup_path = path.with_name(path.name + f".3ds-mcp-{time.time_ns()}.bak")
            with os.fdopen(
                os.open(backup_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb"
            ) as b:
                b.write(original)
                b.flush()
                os.fsync(b.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return str(backup_path) if backup_path else None


def _protect(data: bytes, encode: bool) -> bytes:
    """Bind Windows secrets to the logged-in account with DPAPI."""
    if sys.platform != "win32":
        return data
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("data", ctypes.c_void_p)]

    array = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.addressof(array))
    dst = Blob()
    lib = ctypes.windll.crypt32
    fn = lib.CryptProtectData if encode else lib.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise OSError("Windows could not protect or unlock the pairing credential")
    try:
        return ctypes.string_at(dst.data, dst.length)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dst.data))


def pair(
    config: Path, key: bytes, ip: str | None = None, port: int = PORT, *, replace: bool = False
) -> dict:
    original = _read_current(config, limit=8192)
    if original is not None and not replace:
        raise FileExistsError(
            "Pairing already exists. Use another --config or explicitly pass --replace."
        )
    discovered = not ip
    if discovered:
        hosts = discover(port)
        if len(hosts) != 1:
            raise Error(
                "DISCOVERY", f"Found {len(hosts)} candidates. Specify --ip from the manager."
            )
        ip = hosts[0]
    with Console(ip, key, port) as client:
        caps = client.connect()
        client.ping()
    profile = {
        "format": 1,
        "discovery": discovered,
        "ip": ip,
        "port": port,
        "role": caps["role"],
        "backend": caps["backend"],
        "credential": _protect(key, True).hex(),
    }
    _safe_write(config, (json.dumps(profile, indent=2) + "\n").encode(), original=original)
    return {"paired": True, "config": str(config), "ip": ip, "port": port, **caps}


def from_config(
    config: Path | None = None,
    *,
    ip: str | None = None,
    port: int | None = None,
    workspace: Path | str = ".",
    timeout: float = 8,
) -> Console:
    """Create a client from an authenticated pairing profile. Does not open a connection yet."""
    path = config or default_config()
    if is_link(path) or not path.is_file() or path.stat().st_nlink != 1:
        raise Error("UNPAIRED", f"Run 3ds-mcp pair first. Expected a regular file at {path}.")
    if os.name == "posix" and (path.stat().st_mode & 0o077 or path.stat().st_uid != os.getuid()):
        raise Error("PERMISSIONS", f"Pairing must be owned by you with mode 0600. Check {path}.")
    try:
        if path.stat().st_size > 8192:
            raise ValueError
        p = _strict_json(path.read_bytes())
        if (
            p["format"] != 1
            or p["role"] not in ROLES
            or p["backend"] not in ("rosalina", "simulator")
        ):
            raise ValueError
        key = _protect(bytes.fromhex(p["credential"]), False)
        client = Console(
            ip or p["ip"],
            key,
            p["port"] if port is None else port,
            workspace=workspace,
            timeout=timeout,
        )
        client.link.expected = (p["role"], p["backend"])
        client.link.auto_discover = ip is None and p.get("discovery") is True
        client._credential_path = path.resolve(strict=True)
        return client
    except (KeyError, TypeError, ValueError) as exc:
        raise Error("CONFIG", "Invalid pairing profile. Pair again with a new profile.") from exc


def client_entry(config: Path, workspace: Path) -> dict:
    workspace = workspace.expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise NotADirectoryError(workspace)
    return {
        "command": sys.executable,
        "args": [
            "-m",
            "three_ds_mcp.mcp_server",
            "--config",
            str(config.expanduser().absolute()),
            "--workspace",
            str(workspace),
        ],
    }


def configure(path: Path, config: Path, workspace: Path) -> dict:
    """Edit one explicitly selected standard MCP client file, preserving other servers."""
    if path.suffix.lower() not in (".toml", ".json"):
        raise ValueError("Use a .json or .toml client file")
    if path.resolve() == config.resolve():
        raise ValueError("Client file cannot be the private pairing file")
    toml = path.suffix.lower() == ".toml"
    original = _read_current(path)
    if original is not None:
        raw = original.decode("utf-8-sig")
        root = tomlkit.parse(raw) if toml else _strict_json(raw)
    else:
        root = tomlkit.document() if toml else {}
    name = "mcp_servers" if toml else "mcpServers"
    if not isinstance(root, dict) or not isinstance(root.get(name, {}), dict):
        raise TypeError(f"Expected a {name} mapping")
    entry = client_entry(config, workspace)
    if name not in root:
        root[name] = {}
    servers = root[name]
    if "3ds-mcp" in servers:
        existing = servers["3ds-mcp"]
        if (
            not isinstance(existing, dict)
            or "url" in existing
            or any(existing.get(key, "stdio") != "stdio" for key in ("type", "transport"))
        ):
            raise ValueError("Existing 3ds-mcp entry is not a local stdio server")
        if all(existing.get(k) == v for k, v in entry.items()):
            return {"changed": False, "path": str(path)}
        for key, value in entry.items():
            existing[key] = value
    else:
        servers["3ds-mcp"] = entry
    content = (
        tomlkit.dumps(root)
        if toml
        else json.dumps(root, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )
    backup = _safe_write(path, content.encode(), backup=True, original=original)
    return {"changed": True, "path": str(path), "backup": backup}
