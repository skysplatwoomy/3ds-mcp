import hashlib
import json
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROFILES = json.loads((ROOT / "src/three_ds_mcp/releases.json").read_text())
BUILD = ROOT / "build"


@pytest.fixture(scope="module")
def selection_binary():
    if not (BUILD / "payload.h").exists():
        pytest.skip("Run make console to exercise release selection")
    subprocess.run(["make", "build/selector-test"], cwd=ROOT, check=True)


def boot(profile):
    with zipfile.ZipFile(BUILD / "cache" / f"luma-{profile['version']}.zip") as z:
        return z.read("boot.firm")


def settings(profile):
    major, minor = profile["config"]
    return f"[meta]\nconfig_version_major = {major}\nconfig_version_minor = {minor}\n[boot]\nenable_external_firm_and_modules = 0\n"


def run(root, profile, action="select", expect=0, **overrides):
    version = [int(n) for n in profile["version"].split(".")]
    values = {
        "version": sum(n << (24 - i * 8) for i, n in enumerate(version)),
        "commit": int(profile["commit"][:8], 16),
        "format": profile["config"][0] << 16 | profile["config"][1],
        "release": 1,
        "sd": 1,
        "model": 1,
        "path": "sdmc:/boot.firm",
    }
    values.update(overrides)
    p = subprocess.run(
        [BUILD / "selector-test", *map(str, values.values()), action],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p.returncode == expect, p.stdout + p.stderr
    if not expect:
        assert p.stdout.strip() == profile["version"]


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p["version"])
@pytest.mark.usefixtures("selection_binary")
def test_matching_and_mixed(tmp_path, profile):
    (tmp_path / ".test-only").touch()
    private = tmp_path / "luma/3ds-mcp"
    private.mkdir(parents=True)
    (private / "peers.bin").write_bytes(bytes(range(64)))
    bootfile = tmp_path / "boot.firm"
    config = tmp_path / "luma/config.ini"
    module = tmp_path / "luma/sysmodules/rosalina.cxi"
    cia = (BUILD / "console/3ds-mcp.cia").read_bytes()
    for other in PROFILES:
        payload = f"rosalina-{other['version']}.cxi"
        cxi = (BUILD / "manager-romfs" / payload).read_bytes()
        assert cia.count(cxi) == 1
        (tmp_path / payload).write_bytes(cxi)
        bootfile.write_bytes(boot(other))
        run(tmp_path, profile, expect=0 if other == profile else 12)
    bootfile.write_bytes(boot(profile))
    assert hashlib.sha256(bootfile.read_bytes()).hexdigest() == profile["firm_sha256"]
    for key in ("release", "sd", "model"):
        run(tmp_path, profile, expect=1, **{key: 0})
    run(tmp_path, profile, path="SDMC:/BOOT.FIRM")
    run(tmp_path, profile, path="sdmc:/test.firm", expect=14)
    run(tmp_path, profile, path="nand:/boot.firm", expect=14)
    run(tmp_path, profile, version=0, expect=10)
    run(tmp_path, profile, commit=0, expect=11)
    run(tmp_path, profile, format=1, expect=11)
    config.write_text(settings(profile).replace("minor = ", "minor = 1"))
    run(tmp_path, profile, "install", 4)
    assert not module.exists()
    config.write_text(settings(profile))
    run(tmp_path, profile, "install")
    assert module.read_bytes() == (tmp_path / f"rosalina-{profile['version']}.cxi").read_bytes()
    for other in PROFILES:
        if other == profile:
            continue
        bootfile.write_bytes(boot(other))
        config.write_text(settings(other))
        run(tmp_path, other, "install", 13)
        assert module.read_bytes() == (tmp_path / f"rosalina-{profile['version']}.cxi").read_bytes()


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p["version"])
@pytest.mark.usefixtures("selection_binary")
def test_offline_sd_check(tmp_path, profile):
    from three_ds_mcp.preflight import preflight

    (tmp_path / ".test-only").touch()
    manager = tmp_path / "luma/3ds-mcp"
    manager.mkdir(parents=True)
    (manager / "peers.bin").write_bytes(bytes(range(64)))
    (tmp_path / "boot.firm").write_bytes(boot(profile))
    config = manager.parent / "config.ini"
    config.write_text(settings(profile))

    def files():
        return {f.relative_to(tmp_path): f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}

    before = files()
    result = preflight(tmp_path)
    assert not result["blockers"] and result["matched"] == profile["version"]
    assert before == files()
    assert bytes(range(64)).hex() not in json.dumps(result)
    module = f"rosalina-{profile['version']}.cxi"
    (tmp_path / module).write_bytes((BUILD / "manager-romfs" / module).read_bytes())
    run(tmp_path, profile, "install")
    after = preflight(tmp_path)
    assert not after["blockers"] and after["external_modules_enabled"]
    assert "recognized by" in after["module"]
    config.write_text(settings(profile) + settings(profile))
    assert preflight(tmp_path)["blockers"]
    config.write_text(settings(profile))
    (manager.parent / "sysmodules/rosalina.cxi").write_bytes(b"foreign")
    (manager.parent / "NATIVE.FIRM").touch()
    (manager / "peers.bin.m3old").touch()
    (manager.parent / "sysmodules/other.CXI").touch()
    assert len(preflight(tmp_path)["blockers"]) == 4
    (tmp_path / "boot.firm").write_bytes(b"unknown")
    assert preflight(tmp_path)["matched"] is None


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p["version"])
@pytest.mark.usefixtures("selection_binary")
def test_twlbg_preflight_and_installer_match(tmp_path, profile):
    from three_ds_mcp.preflight import preflight

    (tmp_path / ".test-only").touch()
    (tmp_path / "boot.firm").write_bytes(boot(profile))
    private = tmp_path / "luma/3ds-mcp"
    private.mkdir(parents=True)
    (private / "peers.bin").write_bytes(bytes(range(64)))
    config = private.parent / "config.ini"
    modules = private.parent / "sysmodules"
    modules.mkdir()
    payload = f"rosalina-{profile['version']}.cxi"
    (tmp_path / payload).write_bytes((BUILD / "manager-romfs" / payload).read_bytes())
    twl = modules / "tWlBg.CXI"
    native = modules / "rosalina.cxi"

    def blocked():
        assert preflight(tmp_path)["blockers"]
        run(tmp_path, profile, "install", 6)
        assert not native.exists() and not (private / "owner.bin").exists()

    config.write_text(settings(profile))
    twl.write_bytes(bytes(8192))
    blocked()
    enabled = settings(profile).replace("modules = 0", "modules = 1")
    config.write_text(enabled)
    for size in (0, 0xC00, 0x1001, 0x600200):
        with twl.open("wb") as file:
            file.truncate(size)
        blocked()
    twl.unlink()
    twl.mkdir()
    blocked()
    twl.rmdir()
    twl.write_bytes(bytes(0x140000))
    for conflict in (modules / "TwlBg2.cxi", modules / "loader.CXI", private.parent / "twl.firm"):
        conflict.touch()
        blocked()
        conflict.unlink()
    checks = preflight(tmp_path)
    assert not checks["blockers"] and "DS-mode" in checks["twlbg"]
    run(tmp_path, profile, "install")
    assert config.read_text() == enabled and twl.read_bytes() == bytes(0x140000)
    assert native.read_bytes() == (tmp_path / payload).read_bytes()
    assert not preflight(tmp_path)["blockers"]


def test_manager_embeds_exact_executables():
    if not (BUILD / "console/3ds-mcp.cia").exists():
        pytest.skip("Run make console for the CIA and ELF comparisons")
    from scripts.kip import check_elf, manager_payloads, read_code

    data = (BUILD / "console/3ds-mcp.cia").read_bytes()
    files = manager_payloads(data)
    reports = json.loads((BUILD / "console/limits.json").read_text())
    assert set(files) == {f"rosalina-{p['version']}.cxi" for p in PROFILES}
    for i, profile in enumerate(PROFILES):
        top = f"rosalina-{profile['version']}"
        cxi = files[top + ".cxi"]
        report = reports[profile["version"]]
        assert hashlib.sha256(cxi).hexdigest() == report["sha256"]
        assert (
            check_elf(cxi, BUILD / "console" / (top + ".elf")) == report["uncompressed_code_sha256"]
        )
        wrong = PROFILES[(i + 1) % len(PROFILES)]["version"]
        with pytest.raises(ValueError, match="ELF"):
            check_elf(cxi, BUILD / f"console/rosalina-{wrong}.elf")
        tamper = bytearray(data)
        tamper[data.index(cxi) + 0x801] ^= 1
        with pytest.raises(ValueError, match="IVFC block"):
            manager_payloads(tamper)
        altered = bytearray(cxi)
        altered[0x218] ^= 1
        with pytest.raises(ValueError, match="KIP"):
            read_code(altered)


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p["version"])
@pytest.mark.usefixtures("selection_binary")
def test_full_luma_config_template(profile, tmp_path):
    import re

    from three_ds_mcp.preflight import preflight

    # Exercise every line of the release's real template. Only this test's
    # uninterpreted Luma settings get illustrative substitution values.
    template = BUILD / ("Luma3DS-" + profile["commit"]) / "arm9/data/config_template.ini"
    content = template.read_bytes().partition(b"\0")[0].decode()
    for name, value in zip(("major", "minor"), profile["config"]):
        content = content.replace(f"config_version_{name} = %d", f"config_version_{name} = {value}")
    content = re.sub(r"%[0-9.]*l*[dsuxX]", "0", content)
    (tmp_path / ".test-only").touch()
    manager = tmp_path / "luma/3ds-mcp"
    manager.mkdir(parents=True)
    (manager / "peers.bin").write_bytes(bytes(range(64)))
    (tmp_path / "boot.firm").write_bytes(boot(profile))
    f = tmp_path / "luma/config.ini"
    f.write_bytes(content.encode())
    name = f"rosalina-{profile['version']}.cxi"
    (tmp_path / name).write_bytes((BUILD / "manager-romfs" / name).read_bytes())
    assert preflight(tmp_path)["blockers"] == []
    run(tmp_path, profile, "install")
    assert (
        f.read_bytes()
        == content.replace(
            "enable_external_firm_and_modules = 0", "enable_external_firm_and_modules = 1"
        ).encode()
    )
