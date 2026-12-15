"""SD application lifecycle and guarded deployments of user-supplied packages."""

from __future__ import annotations

import re
import struct
import time
from pathlib import Path

from .cancel import pause
from .packages import MANAGER_ID, check_3dsx, inspect_cia, smdh_text, title_id
from .protocol import Error, Op
from .saves import HEADER
from .storage import FILE_TIMEOUT, remote

RECHECK_AFTER_CLOSE = "Close the application and verify save access"


def target(app_id: str) -> bytes:
    if title_id(app_id) == MANAGER_ID:
        raise Error("UNSAFE", "Open the manager physically")
    return struct.pack("<Q", int(app_id, 16))


def confirmation(app_id: str, confirm: str):
    if app_id != confirm:
        raise ValueError("Confirm with the exact title ID. Unsaved work can be lost.")


class Titles:
    def list_titles(self, names: bool = True, language: int = 1) -> list[dict]:
        """List SD apps. Include optional untrusted SMDH labels in language 0..11 (English 1). Set names=false for a compact list."""
        if not 0 <= language < 12:
            raise ValueError("SMDH language must be 0..11")
        labels = names and "catalog" in self.link.ensure()["commands"]
        result = []
        for data in self.link.request(
            Op.CATALOG if labels else Op.TITLES, bytes([language]) if labels else b"", timeout=60
        ):
            if len(data) not in ((20, 532) if labels else (20,)):
                raise Error("PROTOCOL", "Invalid title descriptor")
            app, size, version, media, flags = struct.unpack_from("<QQHBB", data)
            result.append(
                {
                    "title_id": f"{app:016x}",
                    "size": size,
                    "version": version,
                    "media": "SD" if media == 1 else "other",
                    "flags": flags,
                    **({"labels": smdh_text(data[20:], language)} if labels else {}),
                }
            )
        return result

    def get_title_info(self, app_id: str, language: int = 1) -> dict:
        """Read SD title metadata, save flags and optional untrusted SMDH labels in language 0..11."""
        if not 0 <= language < 12:
            raise ValueError("SMDH language must be 0..11")
        app_id = title_id(app_id)
        raw = b"".join(
            self.link.request(Op.TITLE_DETAIL, struct.pack("<Q", int(app_id, 16)), limit=56)
        )
        if len(raw) != 56:
            raise Error("PROTOCOL", "Invalid title detail record")
        app, size, version, media, flags = struct.unpack_from("<QQHBB", raw)
        if app != int(app_id, 16) or media != 1:
            raise Error("UNSAFE", "Expected an installed SD application")
        product = raw[20:36].partition(b"\0")[0].decode("ascii", "replace")
        _, _, save, _, _, capacity = HEADER.unpack_from(raw, 36)
        labels = None
        if "catalog" in self.link.caps["commands"]:
            row = self.link.request(Op.CATALOG, struct.pack("<BQ", language, app), limit=532)
            if len(row) != 1 or len(row[0]) not in (20, 532) or raw[:19] != row[0][:19]:
                raise Error("CONFLICT", "SD application changed while reading metadata")
            labels = smdh_text(row[0][20:], language)
        return {
            "title_id": app_id,
            "size": size,
            "version": version,
            "product_code": product,
            "labels": labels,
            "media": "SD",
            "registration": {1: "development", 2: "adopted"}.get(flags, "external"),
            "save": {
                "present": bool(save & 1),
                "capacity": capacity,
                "secure_value": bool(save & 2),
                "uncertain": bool(save & 4),
            },
        }

    def _installed(self, app_id):
        try:
            return self.get_title_info(app_id)
        except Error as exc:
            if exc.code != "MISSING":
                raise
            return None

    def _wait_title(self, expected, timeout_ms):
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            state = self.device_status()
            active = state["application_id"]
            if active == expected and (
                (state["media"] == "SD" and state["foreground"] == "application")
                if expected
                else state["foreground"] == "HOME"
            ):
                return state
            if time.monotonic() >= deadline:
                raise Error("TIMEOUT", f"Application transition unconfirmed. Last status: {state}")
            pause(0.1)

    def launch(self, app_id: str, observe_after: bool = False, settle_ms: int = 0):
        """Launch an installed SD application from idle HOME and verify foreground identity."""
        self._validate_settle(settle_ms)
        self.link.request(Op.LAUNCH, target(app_id))
        return self._after(self._wait_title(title_id(app_id), 15000), observe_after, settle_ms)

    def close_title(
        self, app_id: str, confirm: str, observe_after: bool = False, settle_ms: int = 0
    ):
        """Terminate this running SD title. Unsaved progress can be lost. Confirm its ID."""
        self._validate_settle(settle_ms)
        confirmation(app_id, confirm)
        self.link.request(Op.CLOSE, target(app_id) + b"YES!")
        return self._after(self._wait_title(None, 10000), observe_after, settle_ms)

    def restart(self, app_id: str, confirm: str, observe_after: bool = False, settle_ms: int = 0):
        """Close then relaunch the running application. Confirm its ID to discard unsaved state."""
        self._validate_settle(settle_ms)
        self.close_title(app_id, confirm)
        return self.launch(app_id, observe_after, settle_ms)

    def list_homebrew(self, path: str = "") -> list[str]:
        """Find .3dsx executables in the managed root, limited to 256 directories."""
        todo = [path]
        result = []
        visited = 0
        while todo:
            current = todo.pop()
            visited += 1
            if visited > 256:
                raise ValueError("Search a smaller subdirectory")
            for item in self.sd_list(current):
                name = (current + "/" if current else "") + item["name"]
                if item["directory"]:
                    todo.append(name)
                elif name.endswith(".3dsx"):
                    result.append(name)
        return sorted(result)

    def run_3dsx(self, path: str, observe_after: bool = False, settle_ms: int = 0):
        """Use Luma hb:ldr with a configured SD host. Verifies the host started, not application readiness."""
        self._validate_settle(settle_ms)
        if not path.endswith(".3dsx"):
            raise ValueError("Use a lowercase .3dsx extension")
        reply = self.link.request(Op.RUN3DSX, remote(path), limit=8)
        if len(reply) != 1 or len(reply[0]) != 8:
            raise Error("PROTOCOL", "3DSX launch unconfirmed. Inspect the host before retrying.")
        host = f"{int.from_bytes(reply[0], 'little'):016x}"
        target(host)
        state = self._wait_title(host, 15000)
        return self._after({"requested_path": path, "host": state}, observe_after, settle_ms)

    def inspect_cia(self, local: str) -> dict:
        """Inspect an unencrypted local application CIA without installing it."""
        return inspect_cia(self._local(local))

    def _stage(self, local, info, dest):
        existing = self._existing(dest)
        if not existing:
            self._parents(dest)
            existing = self.upload(local, dest)
        if existing["blake2b"] != info["blake2b"]:
            raise Error("INTEGRITY", "Staged file does not match inspected package")
        return existing

    def _prior_package(self, current):
        """Find a staged backup candidate. A full package check follows the download."""
        folder = f"packages/{current['title_id']}"
        pattern = rf"v{current['version']}-[a-f0-9]{{12}}\.cia"
        try:
            files = self.sd_list(folder)
        except Error as exc:
            if exc.code == "MISSING":
                return None
            raise
        matches = [
            row["name"]
            for row in files
            if not row["directory"] and re.fullmatch(pattern, row["name"])
        ]
        return folder + "/" + matches[0] if len(matches) == 1 else None

    def preview_cia(self, local: str) -> dict:
        """Preview a local SD CIA, title identity, update and save impact. Does not stage or mutate."""
        info = self.inspect_cia(local)
        app_id = info["title_id"]
        target(app_id)
        current = self._installed(app_id)
        available = self.sd_free_space()["free_bytes"]
        dest = f"packages/{app_id}/v{info['version']}-{info['blake2b'][:12]}.cia"
        staged = self._existing(dest)
        staging = 0 if staged else info["size"]
        required = staging + info["size"] + info["save_size"] + (1 << 20)
        candidate = self._prior_package(current) if current else None
        fast = (
            bool(re.fullmatch(r"000400000f73[0-9a-f]{2}00", app_id))
            and not info["save_size"]
            and (
                not current
                or (current["registration"] == "development" and not current["save"]["present"])
            )
        )
        action = "update" if current else "install"
        prior = f" v{current['version']} to" if current else ""
        backup = bool(current and current["save"]["present"])
        blockers = []
        warnings = []
        if staged and (staged["blake2b"] != info["blake2b"] or staged["size"] != info["size"]):
            blockers.append("An existing staged package has unexpected contents")
        if current and not candidate:
            warnings.append(
                "No unique prior CIA in staging. Keep an independent copy of the installed version."
            )
        if current and current["product_code"] != info["product_code"]:
            warnings.append(
                "Product code differs. Verify the issuer, package and compatibility with this save."
            )
            fast = False
        if current and current["version"] >= info["version"]:
            blockers.append("New version must be higher")
        if available < required:
            blockers.append("Insufficient staging and installation space")
        recheck = bool(current and self.device_status()["application_id"] == app_id)
        if current and current["save"]["uncertain"]:
            blockers.append(
                RECHECK_AFTER_CLOSE if recheck else "Cannot verify the current save archive"
            )
        if current and current["save"]["secure_value"]:
            blockers.append("Secure-value saves are export-only")
        if backup and info["save_size"] != current["save"]["capacity"]:
            blockers.append("Save capacity differs")
        return {
            "action": action,
            "package": info,
            "current": current,
            "required_bytes": required,
            "staging_bytes": staging,
            "stage_path": dest,
            "prior_package_candidate": candidate,
            "verify_after_close": recheck,
            "available_bytes": available,
            "verified_backup_required": backup,
            "required_role": "developer" if fast else "admin",
            "blockers": blockers,
            "warnings": warnings,
            "impact": "In-place overwrite. Save backup and verification are mandatory if present."
            if current
            else "Installs a new SD application.",
            "confirm": None
            if fast
            else f"{action.upper()} {app_id}{prior} v{info['version']} {info['sha256'][:12]}",
        }

    def preview_title(self, app_id: str) -> dict:
        """Review adoption, closure and removal of an installed SD application. No mutations."""
        app_id = title_id(app_id)
        target(app_id)
        info = self.get_title_info(app_id)
        version = info["version"]
        state = self.device_status()
        fast = info["registration"] == "development" and not info["save"]["present"]
        return {
            "current": info,
            "running": state["application_id"] == app_id,
            "adopt_confirm": f"ADOPT {app_id} v{version}",
            "close_confirm": app_id,
            "uninstall_confirm": app_id if fast else f"UNINSTALL {app_id} v{version}",
            "verified_backup_required": info["save"]["present"],
            "uninstall_blocked": info["save"]["secure_value"] or info["save"]["uncertain"],
            "impact": "Uninstall can remove the user archive. Adoption records metadata only. Closing discards unsaved progress.",
        }

    def adopt_title(self, app_id: str, confirm: str) -> dict:
        """Record the current SD title version and size without changing the app or its save."""
        plan = self.preview_title(app_id)
        if confirm != plan["adopt_confirm"]:
            raise Error("CONSENT", "Use preview_title.adopt_confirm")
        self.link.request(
            Op.ADOPT, target(app_id) + struct.pack("<H", plan["current"]["version"]) + b"YES!"
        )
        result = self.get_title_info(app_id)
        if result["registration"] != "adopted":
            raise Error("INTEGRITY", "Adoption did not persist")
        return result

    def _general(self, op, body, backup):
        previous = bytes.fromhex(backup["blake2b"]) if backup else bytes(32)
        try:
            self.link.request(
                Op.MANAGE, bytes([op]) + b"YES!" + previous + body, timeout=FILE_TIMEOUT
            )
        except Error as exc:
            detail = f"{exc.detail} Inspect current title and save before retrying."
            if backup:
                detail += f" Verified backup: {backup['local']}."
            raise Error(exc.code, detail, exc.native) from exc

    def _install(self, local, app_id, prior, confirm=None):
        app_id = title_id(app_id)
        plan = self.preview_cia(local)
        info = plan["package"]
        if info["title_id"] != app_id:
            raise Error("UNSAFE", "The CIA does not match the expected title ID")
        current = plan["current"]
        if prior is None and current:
            raise Error("CONFLICT", "Already installed. Review the version and use update_cia.")
        if prior is not None and (
            not current or prior != current["version"] or prior >= info["version"]
        ):
            raise Error(
                "BAD_VERSION",
                "Check current_version. The new CIA must have a strictly higher title version.",
            )
        if self.device_status()["application_id"] == app_id:
            raise Error("BUSY", "Close the target application first")
        if plan["blockers"]:
            raise Error("UNSAFE", ". ".join(plan["blockers"]))
        general = plan["required_role"] == "admin"
        if general:
            if self.connect()["role"] != "admin":
                raise Error("DENIED", "General CIA management requires admin")
            if confirm != plan["confirm"]:
                raise Error(
                    "CONSENT", "Use preview_cia and confirm the exact package, version and title"
                )
        backup = self._protect_save(current) if current else None
        dest = plan["stage_path"]
        self._stage(local, info, dest)
        command = (
            struct.pack("<QHH", int(app_id, 16), info["version"], prior or 0)
            + bytes.fromhex(info["blake2b"])
            + remote(dest)
        )
        op = Op.INSTALL if prior is None else Op.UPDATE
        if general:
            self._general(op, command, backup)
        else:
            self.link.request(op, command, timeout=FILE_TIMEOUT)
        installed = self.get_title_info(app_id)
        if installed["version"] != info["version"]:
            raise Error("INTEGRITY", "Post-install version mismatch")
        if backup:
            _, save = self._snapshot(app_id)
            if save["blake2b"] != backup["blake2b"]:
                raise Error(
                    "INTEGRITY", f"Save changed. Do not launch. Verified backup: {backup['local']}"
                )
        return {
            "installed": installed,
            "package": dest,
            "sha256": info["sha256"],
            "previous_version": prior,
            "save_backup": backup,
            "save_preservation_verified": True if backup else None,
        }

    def install_cia(self, local: str, app_id: str, confirm: str | None = None) -> dict:
        """Install a new SD application from the workspace. Use preview_cia for general admin consent."""
        return self._install(local, app_id, None, confirm)

    def update_cia(
        self, local: str, app_id: str, current_version: int, confirm: str | None = None
    ) -> dict:
        """In-place update with matching identity, higher version and automatic verified save backup.
        Use preview_cia for general admin consent. No delete and reinstall fallback.
        """
        return self._install(local, app_id, current_version, confirm)

    def uninstall(self, app_id: str, confirm: str) -> dict:
        """Remove an inactive SD application after preview_title. Saves require verified backup."""
        plan = self.preview_title(app_id)
        if confirm != plan["uninstall_confirm"]:
            raise Error("CONSENT", "Use preview_title.uninstall_confirm for this title and version")
        if plan["running"]:
            raise Error("BUSY", "Close the application before removal")
        info = plan["current"]
        backup = self._protect_save(info)
        if plan["uninstall_confirm"] == info["title_id"]:
            self.link.request(
                Op.UNINSTALL,
                target(app_id) + struct.pack("<H", info["version"]) + b"YES!",
                timeout=FILE_TIMEOUT,
            )
        else:
            body = target(app_id) + struct.pack("<HH", 0, info["version"])
            self._general(Op.UNINSTALL, body, backup)
        if self._installed(app_id):
            raise Error("INTEGRITY", "Title still registered after removal")
        return {"uninstalled": app_id, "save_backup": backup}

    def stage_service_update(self, local: str, sha256: str) -> dict:
        """Verify a manager CIA against a trusted SHA-256 and stage it for physical FBI installation."""
        info = self.inspect_cia(local)
        if info["title_id"] != MANAGER_ID or info["sha256"] != sha256.lower():
            raise Error("UNSAFE", "Expected the manager title and a matching trusted SHA-256")
        current = self._installed(MANAGER_ID)
        if current and info["version"] <= current["version"]:
            raise Error("BAD_VERSION", "Manager must be newer")
        path = f"updates/3ds-mcp-v{info['version']}.cia"
        staged = self._stage(local, info, path)
        return {
            **staged,
            "installed": False,
            "next": "Physically verify and install this file with FBI, open the manager, apply the update and reboot.",
        }

    def deploy(
        self,
        local: str,
        app_id: str | None = None,
        destination: str | None = None,
        replace: bool = False,
        backup: bool | None = None,
        close_running: str | None = None,
        launch: bool = True,
        wait_stable: bool = True,
        observe_after: bool = True,
        settle_ms: int = 300,
        confirm: str | None = None,
    ) -> dict:
        """Deploy a workspace CIA (app_id required) or 3DSX. Explicitly enable replace for updates.
        Backup defaults to copying prior staged artifacts when available. Set true to require a copy,
        false to skip the artifact copy. Save protection is always mandatory. To allow closure,
        supply the exact active title ID. Saving unsaved progress is the operator's responsibility.
        """
        self._validate_settle(settle_ms)
        source = self._local(local)
        if not source.is_file():
            raise FileNotFoundError(local)
        suffix = source.suffix.lower()
        backup_path = None
        old = None
        if suffix == ".cia":
            if destination is not None or not app_id:
                raise ValueError("Supply app_id and omit destination for CIAs")
            app_id = title_id(app_id)
            plan = self.preview_cia(local)
            if plan["required_role"] == "admin" and (
                self.connect()["role"] != "admin" or confirm != plan["confirm"]
            ):
                raise Error(
                    "CONSENT", "General deployment needs admin and exact preview_cia consent"
                )
            info = plan["package"]
            if info["title_id"] != app_id:
                raise Error("UNSAFE", "Wrong CIA identity")
            old = plan["current"]
            if old and info["version"] <= old["version"]:
                raise Error("BAD_VERSION", "Use a newer CIA")
            blockers = list(plan["blockers"])
            if plan["verify_after_close"] and close_running == app_id:
                blockers = [b for b in blockers if b != RECHECK_AFTER_CLOSE]
            if blockers:
                raise Error("UNSAFE", ". ".join(blockers))
            if old and backup is not False:
                backup_path = plan["prior_package_candidate"]
                if backup_path is None and (backup or old["registration"] == "development"):
                    raise Error(
                        "UNSAFE",
                        "No unambiguous prior staged CIA to back up. Preserve an independent copy before choosing backup=false.",
                    )
        elif suffix == ".3dsx":
            if app_id is not None:
                raise ValueError("3DSX uses the configured host. Omit app_id.")
            destination = destination or "apps/" + source.stem + ".3dsx"
            if not destination.endswith(".3dsx"):
                raise ValueError("Destination must end in .3dsx")
            with source.open("rb") as f:
                check_3dsx(f.read(32), source.stat().st_size)
            old = self._existing(destination)
            if old and backup is not False:
                backup_path = destination
            free = self.sd_free_space()["free_bytes"]
            if source.stat().st_size + 65536 > free:
                raise Error("NO_SPACE", "Insufficient space to stage a 3DSX")
        else:
            raise ValueError("Deploy a .cia or .3dsx built by your local shell")
        if old and not replace:
            raise Error("CONFLICT", "Pass replace=true to replace an existing deployment")
        state = self.device_status()
        active = state["application_id"]
        if active and (launch or active == app_id) and active != close_running:
            raise Error(
                "BUSY",
                f"Running {active}. Save and close it or explicitly authorize close_running.",
            )
        if close_running and active != close_running:
            raise Error("CONFLICT", "Running title changed")
        result = {"type": suffix[1:]}
        if old and not backup_path:
            result["artifact_backup"] = (
                "skipped" if backup is False else "no unique staged prior CIA"
            )
        if backup_path:
            saved_copy = self.download(
                backup_path, f"backups/{time.time_ns()}-{Path(backup_path).name}"
            )
            if suffix == ".cia":
                saved = inspect_cia(Path(saved_copy["local"]))
                if (
                    saved["title_id"] != app_id
                    or saved["version"] != old["version"]
                    or saved["product_code"] != old["product_code"]
                    or not backup_path.endswith("-" + saved["blake2b"][:12] + ".cia")
                ):
                    raise Error(
                        "INTEGRITY", "Prior package identity differs from installed version"
                    )
            result["backup"] = saved_copy
        if close_running:
            self.close_title(close_running, close_running)
        if suffix == ".cia":
            result["deployment"] = self._install(local, app_id, old and old["version"], confirm)
        else:
            self._parents(destination)
            result["deployment"] = self.upload(local, destination, old and old["blake2b"])
        if launch:
            result["launched"] = self.launch(app_id) if app_id else self.run_3dsx(destination)
            pause(settle_ms / 1000)
            if wait_stable:
                stable = self.wait_for_stable()
                result["stable"] = True
                if observe_after:
                    result["observation"] = stable
            elif observe_after:
                result["observation"] = self.observe()
        elif observe_after:
            result["observation"] = self.observe()
        return result

    def _power(self, op, confirm):
        if confirm != op.name:
            raise ValueError(f"confirm must be {op.name}. Save all work first.")
        self.link.request(op, b"YES!")
        self.close()
        return {"request_accepted": op.name.lower(), "power_state_verified": False}

    def reboot(self, confirm: str) -> dict:
        """Request a reset, dropping the connection. Confirm with REBOOT after saving."""
        return self._power(Op.REBOOT, confirm)

    def shutdown(self, confirm: str) -> dict:
        """Request power-off. Confirm with SHUTDOWN after saving. Completion requires physical verification."""
        return self._power(Op.SHUTDOWN, confirm)
