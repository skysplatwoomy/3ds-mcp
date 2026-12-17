"""Build in an isolated directory. Never mount or write to console storage."""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import tarfile
import urllib.request
import wave
import zipfile
from pathlib import Path

from kip import check_elf, manager_payloads, read_code
from PIL import Image, ImageDraw
from rosalina import integrate

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
CACHE = BUILD / "cache"
CONSOLE = ROOT / "console"
OUTPUT = BUILD / "console"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fetch(name, url, digest):
    path = CACHE / name
    if not path.exists():
        print("Fetching", url, flush=True)
        with urllib.request.urlopen(url, timeout=60) as source:
            data = source.read(32 * 1024 * 1024)
        require(hashlib.sha256(data).hexdigest() == digest, f"Wrong SHA-256 for {name}")
        path.write_bytes(data)
    require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, f"Wrong SHA-256 for {path}")
    return path


def run(*args, cwd=ROOT):
    subprocess.run([str(a) for a in args], cwd=cwd, check=True)


def stock_module(firm, profile):
    require(
        hashlib.sha256(firm).hexdigest() == profile["firm_sha256"]
        and hashlib.blake2b(firm, digest_size=32).hexdigest() == profile["firm_blake2b"]
        and firm[:4] == b"FIRM",
        "Invalid boot.firm",
    )
    start, address, length = struct.unpack_from("<III", firm, 0x40)
    require(address == 0x18180000 and start + length <= len(firm), "Unexpected FIRM section")
    modules = {}
    end = start + length
    while start < end:
        size = struct.unpack_from("<I", firm, start + 0x104)[0] * 512
        require(
            firm[start + 0x100 : start + 0x104] == b"NCCH" and size > 0xC00 and start + size <= end,
            "Invalid KIP",
        )
        modules[firm[start + 0x200 : start + 0x208].rstrip(b"\0")] = firm[start : start + size]
        start += size
    require(
        set(modules) == {b"loader", b"sm", b"pm", b"pxi", b"rosalina"}
        and len(modules[b"rosalina"]) == profile["cxi_limit"]
        and sum(map(len, modules.values())) == length,
        "Unexpected release module set",
    )
    return modules[b"rosalina"]


def module_layout(cxi):
    require(
        len(cxi) > 0xC00 and cxi[0x100:0x104] == b"NCCH" and cxi[0x200:0x208] == b"rosalina",
        "Wrong CXI",
    )
    require(
        cxi[0x18E] == 0 and struct.unpack_from("<I", cxi, 0x104)[0] * 512 == len(cxi),
        "CXI size mismatch",
    )
    require(
        hashlib.sha256(cxi[0x200:0x600]).digest() == cxi[0x160:0x180], "CXI exheader hash mismatch"
    )
    require(cxi[0x20D] & 1, "CXI must use compressed code")
    offset, length = struct.unpack_from("<II", cxi, 0x1A0)
    exefs = cxi[offset * 512 : (offset + length) * 512]
    require(
        len(exefs) == length * 512
        and len(exefs) >= 512
        and exefs[:12] == b".code" + bytes(7)
        and not any(exefs[16:32]),
        "Unexpected ExeFS",
    )
    require(0 < struct.unpack_from("<I", exefs, 12)[0] <= len(exefs) - 512, "Invalid .code length")
    code_size = struct.unpack_from("<I", exefs, 12)[0]
    require(
        hashlib.sha256(exefs[:512]).digest() == cxi[0x1C0:0x1E0]
        and hashlib.sha256(exefs[512 : 512 + code_size]).digest() == exefs[0x1E0:0x200],
        "Bad KIP ExeFS or .code digest",
    )
    h = struct.unpack_from("<12I", cxi, 0x210)
    require(
        h[0] == 0x14000000 and h[4] == h[0] + 4096 * h[1] and h[8] == h[4] + 4096 * h[5],
        "Unexpected address layout",
    )
    require(all(h[i + 1] == (h[i + 2] + 4095) // 4096 for i in (0, 4, 8)), "Invalid page count")
    return {
        "compressed_bytes": len(cxi),
        "static_bytes": 4096 * (h[1] + h[5] + (h[10] + h[11] + 4095) // 4096),
        "main_stack": h[3],
    }


def gate(stock, cxi, profile):
    ref = module_layout(stock)
    actual = module_layout(cxi)
    require(
        cxi[0x108:0x110] == stock[0x108:0x110]
        and cxi[0x118:0x120] == stock[0x118:0x120]
        and cxi[0x200:0x210] == stock[0x200:0x210]
        and cxi[0x240:0x600] == stock[0x240:0x600],
        "KIP identity or permissions changed",
    )
    require(actual["main_stack"] == ref["main_stack"], "KIP stack size differs from official")
    read_code(stock)
    read_code(cxi)
    for key in ref:
        require(actual[key] <= ref[key], f"{key} exceeds stock limit: {actual[key]} > {ref[key]}")
    require(ref["static_bytes"] == profile["static_limit"], "Unexpected stock memory footprint")
    return {
        "luma_commit": profile["commit"],
        "config": profile["config"],
        "official": ref,
        "replacement": actual,
        "sha256": hashlib.sha256(cxi).hexdigest(),
    }


def pinned_abi(folder, profile):
    # In addition to the whole-source pin, fail loudly when adapting a new release.
    config = (folder / "arm9/source/config.h").read_text()
    for flag, n in zip(("MAJOR", "MINOR"), profile["config"]):
        require(f"#define CONFIG_VERSION{flag} {n}\n" in config, "Configuration ABI changed")
    # The manager preserves an already enabled TwlBg.cxi only because these
    # releases look up exact module names in separate native and TWL lists.
    firm = (folder / "arm9/source/firm.c").read_bytes()
    start = firm.index(b"static void mergeSection0(")
    end = firm.index(b"\n}\n", start) + 3
    require(
        hashlib.sha256(firm[start:end]).hexdigest()
        == "f701f0d9dc71b212da31bfc2ff5b73e423314d781de81ed5f0ad3a56424b9661",
        "Review ARM9 module names, TWL separation and size budgets before supporting this release",
    )
    checks = {
        "arm9/source/firm.c": [
            "moduleList[6]",
            '"sysmodules/%.8s.cxi"',
            "0x80000",
            "mergeSection0(NATIVE_FIRM, firmVersion, loadFromStorage);",
            "mergeSection0(TWL_FIRM, 0, loadFromStorage);",
        ],
        "arm9/source/main.c": ["CONFIG(LOADEXTFIRMSANDMODULES)"],
        "k11_extension/source/svc/GetSystemInfo.c": [
            "case 0x10000:",
            "case 0x200:",
            "case 0x203:",
            "cfwInfo.commitHash",
            "cfwInfo.configFormatVersionMinor",
        ],
        "sysmodules/rosalina/include/luma_shared_config.h": ["hbldr_3dsx_tid", "use_hbldr"],
        "sysmodules/rosalina/source/input_redirection.c": ["0x007FF7FF", "0x80800081", "hidData[]"],
    }
    for file, anchors in checks.items():
        source = (folder / file).read_text()
        for anchor in anchors:
            require(anchor in source, f"{file} changed: missing {anchor}")


def packed_version(text):
    fields = [int(f) for f in text.split(".")]
    require(2 <= len(fields) <= 3 and all(0 <= v < 256 for v in fields), "Invalid Luma version")
    return sum(v << (24 - 8 * i) for i, v in enumerate(fields))


def digest_array(data):
    return "{" + ",".join(map(str, hashlib.blake2b(data, digest_size=32).digest())) + "}"


def portable_debug_paths():
    # Preserve source lines and keep builder-specific root paths out of local artifacts.
    return [
        f"-ffile-prefix-map={ROOT}=.",
        f"-ffile-prefix-map={os.environ['DEVKITPRO']}=/opt/devkitpro",
    ]


def build_one(profile, romfs):
    tag = profile["version"]
    rev = profile["commit"]
    archive = fetch(
        f"luma-{tag}.tar.gz",
        f"https://codeload.github.com/LumaTeam/Luma3DS/tar.gz/{rev}",
        profile["source_sha256"],
    )
    release = fetch(
        f"luma-{tag}.zip",
        f"https://github.com/LumaTeam/Luma3DS/releases/download/v{tag}/Luma3DSv{tag}.zip",
        profile["release_sha256"],
    )
    with zipfile.ZipFile(release) as z:
        firm = z.read("boot.firm")
    stock = stock_module(firm, profile)
    commit = int(rev[:8], 16)
    require(struct.pack("<I", commit) in firm, "Release build does not contain expected commit")
    folder = BUILD / f"Luma3DS-{rev}"
    if folder.exists():
        shutil.rmtree(folder)
    with tarfile.open(archive) as t:
        t.extractall(BUILD, filter="data")
    pinned_abi(folder, profile)
    module = folder / "sysmodules/rosalina"
    integrate(module)
    source = module / "source/m3"
    source.mkdir()
    version = packed_version(tag)
    cfg = (profile["config"][0] << 16) | profile["config"][1]
    (source / "m3_release.h").write_text(
        f"#define M3_LUMA_VERSION {version:#x}u\n#define M3_LUMA_COMMIT {commit:#x}u\n"
        f'#define M3_LUMA_FORMAT {cfg:#x}u\n#define M3_LUMA_LABEL "{tag}"\n'
    )
    for src in ("resident", "common", "vendor/monocypher"):
        for path in (CONSOLE / src).glob("*.[ch]"):
            shutil.copy2(path, source)
    run(
        "make",
        "-j4",
        "--no-print-directory",
        "CPPFLAGS=" + " ".join(portable_debug_paths()),
        cwd=module,
    )
    cxi = (module / "rosalina.cxi").read_bytes()
    report = gate(stock, cxi, profile)
    report["uncompressed_code_sha256"] = check_elf(cxi, module / "rosalina.elf")
    official = struct.unpack_from("<I", firm, 0x48)[0]
    budget = 0x80000 - (official - len(stock) + len(cxi))
    require(budget >= 0x80000 - official > 0, "Native KIP budget shrank")
    report["remaining_for_stock_fs_bytes"] = budget
    symbols = subprocess.check_output(["arm-none-eabi-nm", str(module / "rosalina.elf")], text=True)
    for name in ("m3_start", "m3_serve", "m3_redirect", "InputRedirection_DoOrUndoPatches"):
        require(f" {name}\n" in symbols, f"Missing resident symbol {name}")
    for name in (
        "gdbServer",
        "GDB_",
        "GDBServer_",
        "InputRedirection_Start",
        "InputRedirection_Enable",
        "InputRedirectionThread",
        "MiscellaneousMenu_InputRedirection",
    ):
        require(name not in symbols, f"Unwanted upstream listener {name}")
    stack = []
    for file in (module / "build").glob("*.su"):
        for line in file.read_text().splitlines():
            func, usage, kind = line.split("\t")
            if f" {func.split(':')[-1]}\n" not in symbols:
                continue  # Unlinked library code.
            stack.append((int(usage), func.split(":")[-1]))
            require("dynamic" not in kind or "bounded" in kind, f"Unbounded stack use in {func}")
    require(stack and max(stack)[0] <= 2048, "Check the resident's per-function stack allocations")
    report["largest_stack_frame_bytes"], report["largest_stack_function"] = max(stack)
    print(tag, json.dumps(report, indent=2), flush=True)
    file = f"rosalina-{tag}.cxi"
    (romfs / file).write_bytes(cxi)
    shutil.copy2(module / "rosalina.elf", OUTPUT / f"rosalina-{tag}.elf")
    fields = [
        f'"{tag}"',
        f'"romfs:/{file}"',
        str(version),
        str(commit) + "u",
        str(cfg),
        str(profile["cxi_limit"]),
        digest_array(firm),
        digest_array(cxi),
    ]
    return report, "{" + ",".join(fields) + "}"


def build_resident():
    profiles = json.loads((ROOT / "src/three_ds_mcp/releases.json").read_text())
    romfs = BUILD / "manager-romfs"
    if romfs.exists():
        shutil.rmtree(romfs)
    romfs.mkdir()
    entries = []
    reports = {}
    for profile in profiles:
        tag = profile["version"]
        require(tag not in reports, "Duplicate release")
        reports[tag], entry = build_one(profile, romfs)
        entries.append(entry)
    (OUTPUT / "limits.json").write_text(json.dumps(reports, indent=2) + "\n")
    (BUILD / "payload.h").write_text(
        "static const Release releases[]={\n" + ",\n".join(entries) + "\n};\n"
    )
    return romfs


def metadata(name, description, accent):
    # Render our own simplified dual-screen mark directly into the two banner sizes.
    for side, filename in ((48, "icon"), (128, "banner")):
        w = 256 if side == 128 else side
        img = Image.new("RGB", (w * 4, side * 4), "#0b1824")
        draw = ImageDraw.Draw(img)

        def box(x, y, right, bottom, r, fill, side=side, w=w, draw=draw):
            unit = side / 12
            inset = 2 * (w - side)
            draw.rounded_rectangle(
                (inset + x * unit, y * unit, inset + right * unit, bottom * unit),
                radius=unit * r,
                fill=fill,
            )

        box(3, 4, 45, 23, 4, accent)
        box(3, 25, 45, 44, 4, accent)
        box(7, 7, 41, 20, 2, "#102637")
        box(12, 28, 36, 41, 2, "#102637")
        for x, y in (
            (14, 10),
            (17, 13),
            (14, 16),
            (23, 16),
            (26, 16),
            (29, 16),
            (6, 33),
            (38, 35),
            (41, 32),
        ):
            box(x, y, x + 2.5, y + 2.5, 0.5, "#ffffff")
        img.resize((w, side), Image.Resampling.LANCZOS).save(BUILD / f"{filename}.png")
    with wave.open(str(BUILD / "silence.wav"), "w") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        wav.writeframes(bytes(8000))
    run(
        "bannertool",
        "makesmdh",
        "-s",
        name,
        "-l",
        description,
        "-p",
        "3ds-mcp",
        "-i",
        BUILD / "icon.png",
        "-o",
        BUILD / "icon.smdh",
    )
    run(
        "bannertool",
        "makebanner",
        "-i",
        BUILD / "banner.png",
        "-a",
        BUILD / "silence.wav",
        "-o",
        BUILD / "banner.bnr",
    )


def application(name, files, unique, product, romfs=None, version=1, save_kb=0):
    lib = Path(os.environ["DEVKITPRO"]) / "libctru"
    elf = OUTPUT / f"{name}.elf"
    run(
        "arm-none-eabi-gcc",
        *portable_debug_paths(),
        "-march=armv6k",
        "-mtune=mpcore",
        "-mfloat-abi=hard",
        "-mtp=soft",
        "-mword-relocations",
        "-std=gnu11",
        "-D__3DS__",
        "-DBLAKE2_NO_UNROLLING",
        "-O2",
        "-g",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-ffunction-sections",
        "-fdata-sections",
        f"-I{lib}/include",
        f"-I{BUILD}",
        "-Iconsole/common",
        "-Iconsole/vendor/monocypher",
        "-Iconsole/sdk",
        "-specs=3dsx.specs",
        *files,
        f"-L{lib}/lib",
        "-lctru",
        "-lm",
        "-o",
        elf,
    )
    rsf = (CONSOLE / "manager/application.rsf").read_text()
    rsf = rsf.replace("SaveDataSize: 0KB", f"SaveDataSize: {save_kb}KB")
    if romfs:
        rsf += "\nRomFs:\n  RootPath: $(APP_ROOT)\n"
    else:
        run("3dsxtool", elf, OUTPUT / f"{name}.3dsx", f"--smdh={BUILD}/icon.smdh")
    (BUILD / "application.rsf").write_text(rsf)
    run(
        "makerom",
        "-f",
        "cia",
        "-o",
        OUTPUT / f"{name}.cia",
        "-elf",
        elf,
        "-rsf",
        BUILD / "application.rsf",
        "-target",
        "t",
        "-icon",
        BUILD / "icon.smdh",
        "-banner",
        BUILD / "banner.bnr",
        "-ver",
        version,
        f"-DAPP_TITLE={name[:8]}",
        f"-DAPP_ID={unique}",
        f"-DAPP_PRODUCT={product}",
        *([f"-DAPP_ROOT={romfs}"] if romfs else []),
    )


def build_sdk():
    lib = Path(os.environ["DEVKITPRO"]) / "libctru"
    obj = BUILD / "3dsmcp.o"
    archive = OUTPUT / "lib3dsmcp.a"
    run(
        "arm-none-eabi-gcc",
        *portable_debug_paths(),
        "-march=armv6k",
        "-mtune=mpcore",
        "-mfloat-abi=hard",
        "-mtp=soft",
        "-mword-relocations",
        "-std=gnu11",
        "-D__3DS__",
        "-O2",
        "-g",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-ffunction-sections",
        "-fdata-sections",
        f"-I{lib}/include",
        "-c",
        "console/sdk/3dsmcp.c",
        "-o",
        obj,
    )
    run("arm-none-eabi-ar", "rcsD", archive, obj)
    shutil.copy2(CONSOLE / "sdk/3dsmcp.h", OUTPUT / "3dsmcp.h")
    return archive


def multi_content_fixture():
    # Parser integration fixture only. This contains a text file instead of an
    # actual electronic manual. Keep it out of the installation bundle.
    folder = BUILD / "parser-test"
    folder.mkdir(exist_ok=True)
    data = folder / "manual"
    data.mkdir(exist_ok=True)
    (data / "test.txt").write_text("3ds-mcp test data\n")
    raw = (OUTPUT / "archive-v1.cia").read_bytes()
    length, _, cert, ticket, tmd, _, size = struct.unpack_from("<6IQ", raw)
    start = sum((n + 63) & ~63 for n in (length, cert, ticket, tmd))
    (folder / "app.cxi").write_bytes(raw[start : start + size])
    run(
        "makerom",
        "-f",
        "cfa",
        "-o",
        folder / "extra.cfa",
        "-rsf",
        ROOT / "tests/manual.rsf",
        "-target",
        "t",
        f"-DAPP_ROOT={data}",
    )
    run(
        "makerom",
        "-f",
        "cia",
        "-o",
        folder / "multi.cia",
        "-content",
        f"{folder}/app.cxi:0:5",
        "-content",
        f"{folder}/extra.cfa:1:6",
        "-ver",
        "3",
        "-target",
        "t",
    )


def main():
    require(
        "DEVKITPRO" in os.environ and "DEVKITARM" in os.environ,
        "Set DEVKITPRO and DEVKITARM. See docs/BUILD.md",
    )
    for tool in ("make", "arm-none-eabi-gcc", "makerom", "bannertool", "3dsxtool"):
        require(shutil.which(tool), f"Missing {tool}. See docs/BUILD.md")
    CACHE.mkdir(exist_ok=True, parents=True)
    OUTPUT.mkdir(exist_ok=True, parents=True)
    manager_version = int(os.environ.get("M3_MANAGER_VERSION", "1"))
    require(1 <= manager_version <= 65535, "Choose a numeric manager version in 1..65535")
    romfs = build_resident()
    metadata("3ds-mcp", "3ds-mcp service and pairing", "#32c7b5")
    application(
        "3ds-mcp",
        [
            "console/manager/main.c",
            "console/manager/install.c",
            "console/vendor/monocypher/monocypher.c",
        ],
        "0xF73D0",
        "CTR-P-M3CP",
        romfs,
        manager_version,
    )
    embedded = manager_payloads((OUTPUT / "3ds-mcp.cia").read_bytes())
    require(
        embedded == {p.name: p.read_bytes() for p in romfs.glob("*.cxi")},
        "Manager RomFS differs from verified modules",
    )
    sdk = build_sdk()
    metadata("M3 sample", "Instrumented 3ds-mcp sample", "#ffbd68")
    for version in (1, 2):
        application(
            f"sample-v{version}",
            ["examples/telemetry/main.c", sdk],
            "0xF73D1",
            "CTR-P-M3SP",
            version=version,
        )
        application(
            f"archive-v{version}",
            ["examples/telemetry/main.c", sdk],
            "0xE735A",
            "CTR-P-M3SV",
            version=version,
            save_kb=512,
        )
    multi_content_fixture()
    from three_ds_mcp.packages import check_3dsx, inspect_cia

    require(
        len(inspect_cia(BUILD / "parser-test/multi.cia")["contents"]) == 2,
        "Bad multi-content fixture",
    )
    for v in (1, 2):
        info = inspect_cia(OUTPUT / f"archive-v{v}.cia")
        require(
            info["title_id"] == "000400000e735a00"
            and info["version"] == v
            and info["save_size"] == 524288,
            "Save-bearing out-of-range fixture mismatch",
        )
    for name, version, identity in (
        ("3ds-mcp", manager_version, "000400000f73d000"),
        ("sample-v1", 1, "000400000f73d100"),
        ("sample-v2", 2, "000400000f73d100"),
    ):
        info = inspect_cia(OUTPUT / f"{name}.cia")
        require(
            info["version"] == version and info["title_id"] == identity,
            f"Unexpected package {name}",
        )
        if name.startswith("sample"):
            file = OUTPUT / f"{name}.3dsx"
            check_3dsx(file.read_bytes()[:32], file.stat().st_size)
    (OUTPUT / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n"
            for file in sorted(OUTPUT.iterdir())
            if file.is_file() and file.name != "SHA256SUMS"
        )
    )
    for p in sorted(OUTPUT.glob("*.cia")):
        print(p.name, p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
