"""M3DS/1 client. Only one request can be in flight. Mutations are never replayed."""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
import socket
import struct
import threading
import time
from collections.abc import Callable
from enum import IntEnum

from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_decrypt as decrypt
from nacl.bindings import crypto_aead_xchacha20poly1305_ietf_encrypt as encrypt
from nacl.exceptions import CryptoError

from .cancel import checkpoint

PORT = 17483
MAGIC = b"M3DS\x01\0"
MAX = 8192
ROLES = ("observer", "player", "developer", "admin")


class Op(IntEnum):
    PING = 1
    STATUS = 2
    CAPTURE = 3
    INPUT = 4
    LIST = 8
    READ = 9
    HASH = 10
    SPACE = 11
    PUT = 12
    CHUNK = 13
    COMMIT = 14
    ABORT = 15
    MKDIR = 16
    MOVE = 17
    REMOVE = 18
    TITLES = 20
    LAUNCH = 21
    CLOSE = 22
    RUN3DSX = 23
    INSTALL = 24
    UPDATE = 25
    UNINSTALL = 26
    REBOOT = 28
    SHUTDOWN = 29
    CRASH_LIST = 30
    CRASH_READ = 31
    TITLE_DETAIL = 32
    ADOPT = 33
    MANAGE = 34
    SAVE_EXPORT = 35
    SAVE_RESTORE = 36
    SYSTEM = 37
    CATALOG = 38
    PACKED = 39
    SIM_TRACE = 40
    PROGRESS = 41


def minimum_role(op: Op) -> int:
    if op in (Op.PING, Op.STATUS, Op.CAPTURE, Op.PACKED, Op.SYSTEM, Op.PROGRESS):
        return 0
    if op in (Op.INPUT, Op.TITLES, Op.LAUNCH, Op.CLOSE, Op.TITLE_DETAIL, Op.CATALOG, Op.SIM_TRACE):
        return 1
    if op in (
        Op.ADOPT,
        Op.MANAGE,
        Op.SAVE_EXPORT,
        Op.SAVE_RESTORE,
        Op.REBOOT,
        Op.SHUTDOWN,
        Op.UNINSTALL,
    ):
        return 3
    return 2


ERRORS = {
    2: ("INVALID", "Invalid command, file format or path. Check the operation's arguments."),
    3: ("DENIED", "Pair a slot with the required permissions in the manager."),
    4: ("UNSUPPORTED", "This operation is unavailable on this backend or firmware."),
    5: ("MISSING", "The requested file, folder or title was not found."),
    6: ("CONFLICT", "Target changed or already exists. Inspect it before trying again."),
    7: ("IO", "I/O failed. Check SD space, write protection, path and recovery files."),
    8: ("NO_SPACE", "Free more SD space, including space for staging and backup."),
    9: ("BUSY", "Finish the current transfer or close the running title first."),
    10: ("INTEGRITY", "Verification failed. Inspect the artifact and SD card."),
    11: ("PLATFORM", "Console service failed. Check the native result and run doctor."),
    12: ("UNSAFE", "Safety check failed. Check ownership, path, save type and confirmation."),
    13: ("CANCELLED", "Action interrupted. Inspect current state before continuing."),
    14: ("TOO_LARGE", "File, response or operation exceeds the supported limit."),
    15: ("BAD_VERSION", "Updates require the installed version and a strictly newer version."),
}


class Error(Exception):
    """Actionable failure, including the native 3DS result when available."""

    def __init__(self, code: str, detail: str, native: int = 0):
        self.code = code
        self.detail = detail
        self.native = native
        super().__init__(f"{code}: {detail}" + (f" (0x{native:08x})" if native else ""))


def check_ip(host: str) -> str:
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError as exc:
        raise Error("ADDRESS", "Use a numeric LAN IPv4 address.") from exc
    if not (
        ip.is_loopback
        or ip.is_link_local
        or any(
            ip in ipaddress.IPv4Network(block)
            for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        )
    ):
        raise Error("ADDRESS", "Use a private LAN or loopback address.")
    return str(ip)


def discover(port: int = PORT, timeout: float = 1.5, address: str = "255.255.255.255") -> list[str]:
    """Find possible peers. A response is only a hint, never evidence of trust."""
    checkpoint()
    broadcast = address == "255.255.255.255"
    if not broadcast:
        address = check_ip(address)
    if not 1 <= port <= 65535 or not 0 < timeout <= 30:
        raise ValueError("Invalid discovery port or timeout")
    challenge = secrets.token_bytes(16)
    deadline = time.monotonic() + timeout
    peers = set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        if broadcast:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        # Retry a lost directed probe once within the original budget. Accept a late
        # reply to either packet. A broadcast stays a single request to the LAN.
        windows = (deadline,) if broadcast else (deadline - timeout / 2, deadline)
        for end in windows:
            checkpoint()
            if time.monotonic() >= deadline:
                break
            sock.sendto(b"M3F?\x01\0" + challenge, (address, port))
            while (remaining := end - time.monotonic()) > 0:
                checkpoint()
                sock.settimeout(remaining)
                try:
                    data, (host, source) = sock.recvfrom(64)
                except TimeoutError:
                    break
                if source != port or data != b"M3F!\x01\0" + challenge:
                    continue
                if not broadcast:
                    if host == address:
                        return [host]
                    continue
                try:
                    peers.add(check_ip(host))
                except Error:
                    pass
    return sorted(peers)


def derive(key: bytes, transcript: bytes, purpose: int) -> bytes:
    return hashlib.blake2b(transcript + bytes([purpose]), key=key, digest_size=32).digest()


class Link:
    def __init__(self, host: str, key: bytes, port: int = PORT, timeout: float = 8):
        if len(key) != 16 or not any(key):
            raise Error("KEY", "Use the 32 hex digits shown on the console.")
        if not 1 <= port <= 65535 or not 0 < timeout <= 120:
            raise ValueError("port or timeout out of range")
        self.host, self.port, self.timeout = check_ip(host), port, timeout
        self._key = key
        self.lock = threading.RLock()
        self.sock: socket.socket | None = None
        self.generation = 0
        self.auto_discover = False
        self._supported = 0
        self.last_use = 0.0
        self.caps: dict = {}
        self.expected: tuple[str, str] | None = None

    def interrupt(self):
        """Cancel a blocked request without waiting for the operation lock."""
        sock = self.sock
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self):
        with self.lock:
            if self.sock is not None:
                self.sock.close()
                self.sock = None
            self._tx = self._rx = b""

    def _exact(self, count: int, deadline: float) -> bytes:
        assert self.sock
        buf = bytearray()
        while len(buf) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.sock.settimeout(remaining)
            chunk = self.sock.recv(count - len(buf))
            if not chunk:
                raise EOFError
            buf.extend(chunk)
        return bytes(buf)

    def _receive(self, deadline: float) -> bytes:
        header = self._exact(2, deadline)
        size = int.from_bytes(header, "little")
        if not 1 <= size <= MAX:
            raise Error("PROTOCOL", "Invalid record size. Connection closed.")
        body = self._exact(size + 16, deadline)
        data = decrypt(body, header, self._rx_id.to_bytes(24, "little"), self._rx)
        self._rx_id += 1
        return data

    def connect(self, timeout: float | None = None) -> dict:
        with self.lock:
            checkpoint()
            if self.sock is not None:
                return self.caps
            start = time.monotonic()
            budget = self.timeout if timeout is None else min(timeout, self.timeout)
            if budget <= 0:
                raise Error("CONNECT", "Connection deadline expired")
            if not self.auto_discover:
                return self._connect_one(self.host, budget)
            try:
                return self._connect_one(self.host, min(budget, 2.0))
            except Error as initial:
                remaining = budget - (time.monotonic() - start)
                if remaining <= 0.1:
                    raise
                try:
                    candidates = discover(self.port, min(remaining / 3, 1.0))
                except OSError:
                    raise initial from None
                for candidate in candidates[:16]:
                    remaining = budget - (time.monotonic() - start)
                    if remaining <= 0:
                        break
                    if candidate == self.host:
                        continue
                    try:
                        caps = self._connect_one(candidate, min(remaining, 2.0))
                    except Error:
                        continue
                    self.host = candidate
                    return caps
                raise

    def _connect_one(self, host: str, timeout: float) -> dict:
        with self.lock:
            checkpoint()
            if self.sock is not None:
                return self.caps
            try:
                deadline = time.monotonic() + timeout
                self.sock = socket.create_connection((host, self.port), timeout)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                hello = self._exact(22, deadline)
                if hello[:6] != MAGIC:
                    raise Error("VERSION", "Expected M3DS 1.0. Check the port and manager version.")
                challenge = secrets.token_bytes(16)
                transcript = hello + challenge
                self.sock.sendall(challenge + derive(self._key, transcript, 0))
                self._tx, self._rx = (derive(self._key, transcript, i) for i in (1, 2))
                self._tx_id = self._rx_id = 0
                welcome = self._receive(deadline)
                if len(welcome) != 13 or welcome[0]:
                    raise Error("PROTOCOL", "Invalid capability negotiation.")
                role, backend, maximum, ops = struct.unpack("<BBHQ", welcome[1:])
                if role >= len(ROLES) or backend > 1 or maximum != MAX:
                    raise Error("PROTOCOL", "Unsupported role, backend or record size.")
                self._supported = ops
                self.caps = {
                    "protocol": "1.0",
                    "role": ROLES[role],
                    "backend": ("simulator", "rosalina")[backend],
                    "commands": [
                        op.name.lower() for op in Op if ops & (1 << op) and minimum_role(op) <= role
                    ],
                }
                if self.expected and self.expected != (self.caps["role"], self.caps["backend"]):
                    raise Error(
                        "IDENTITY",
                        "Peer role or backend changed. Verify the console and pair again.",
                    )
                self.generation += 1
                self.last_use = time.monotonic()
                return self.caps
            except (EOFError, CryptoError) as exc:
                self.close()
                raise Error(
                    "AUTH", "Peer authentication failed. Check the pairing slot and key."
                ) from exc
            except OSError as exc:
                self.close()
                raise Error(
                    "CONNECT",
                    f"{host}:{self.port} unavailable. Close the manager, check Wi-Fi and other clients. {exc}",
                ) from exc
            except BaseException:
                self.close()
                raise

    def ensure(self):
        with self.lock:
            checkpoint()
            if self.sock and time.monotonic() - self.last_use > 2:
                try:
                    self._request(Op.PING, b"", min(self.timeout, 2), None, 0)
                except Error as exc:
                    if exc.code != "DISCONNECTED":
                        raise
            return self.connect()

    def request(
        self,
        op: Op,
        body: bytes = b"",
        *,
        timeout: float | None = None,
        sink: Callable[[bytes], object] | None = None,
        limit: int = 2**20,
    ) -> list[bytes]:
        with self.lock:
            self.ensure()
            return self._request(op, body, timeout or self.timeout, sink, limit)

    def _request(self, op, body, timeout, sink, limit):
        assert self.sock
        checkpoint()
        if not self._supported & (1 << op):
            raise Error(*ERRORS[4])
        if len(body) >= MAX:
            raise ValueError("Request exceeds one record")
        # Long operations opt into authenticated liveness records. The inner
        # operation still carries its normal permissions and size limits.
        progress = timeout > 120 and self._supported & (1 << Op.PROGRESS) and len(body) < MAX - 1
        data = (bytes([Op.PROGRESS, op]) if progress else bytes([op])) + body
        header = struct.pack("<H", len(data))
        deadline = time.monotonic() + timeout
        records = []
        try:
            self.sock.settimeout(min(timeout, 120))
            self.sock.sendall(
                header + encrypt(data, header, self._tx_id.to_bytes(24, "little"), self._tx)
            )
            self._tx_id += 1
            while True:
                checkpoint()
                reply = self._receive(min(deadline, time.monotonic() + 120))
                if progress and reply == b"\x10":
                    continue
                if reply[0] != 1:
                    break
                limit -= len(reply) - 1
                if limit < 0 or len(reply) == 1:
                    raise Error("PROTOCOL", "Oversized or empty response record.")
                (sink or records.append)(reply[1:])
            self.last_use = time.monotonic()
        except (EOFError, OSError, CryptoError) as exc:
            self.close()
            raise Error(
                "DISCONNECTED",
                f"Lost authenticated session during {op.name}. Outcome uncertain. Reconnect and inspect before retrying.",
            ) from exc
        except BaseException:
            self.close()
            raise
        if reply == b"\0":
            return records
        if len(reply) != 5 or reply[0] not in ERRORS:
            self.close()
            raise Error("PROTOCOL", "Malformed terminal status.")
        raise Error(*ERRORS[reply[0]], native=int.from_bytes(reply[1:], "little"))
