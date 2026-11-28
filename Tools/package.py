#!/usr/bin/env python3
"""Release packager for LeviCreativeTabs.

Builds the three release artifacts from an already compiled arm64-v8a library:

    <Name>_<version>.levipack     ZIP with the stable top-level mod directory <Name>/
    <Name>_<version>_arm64.so     byte-identical copy of the packaged entry library
    <Name>_<version>_src.zip      complete source tree (no build outputs, no game files)
    <Name>_<version>.sha256       SHA-256 of all three

Every name is derived from LeviCreativeTabs/manifest.json.  The script audits its own output
(re-opens every archive) and exits non-zero on any violated invariant.

Usage: tools/package.py --lib build/android-arm64/libLeviCreativeTabs.so --out dist
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import stat
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MOD_DIR = ROOT / "LeviCreativeTabs"
FIXED_TIME = (2026, 11, 27, 0, 0, 0)  # deterministic member timestamps
REQUIRED_EXPORTS = ("PLGetModRegistration", "LCT_GetAPI")
EXPECTED_VERSIONS = ["1.26.*", "1.26.6*"]

# Files shipped inside the mod directory, relative to the project root -> path under <Name>/.
# config.json and tabs.json are deliberately absent: the mod writes its defaults when they are
# missing, so importing an update never replaces a player's edited configuration.
PACKAGE_FILES = {
    "LeviCreativeTabs/manifest.json": "manifest.json",
    "LeviCreativeTabs/config/config.schema.json": "config/config.schema.json",
    "LeviCreativeTabs/config/tabs.schema.json": "config/tabs.schema.json",
    "examples/config/tabs.example.json": "docs/tabs.example.json",
    "include/LeviCreativeTabsAPI.h": "include/LeviCreativeTabsAPI.h",
    "README.md": "README.md",
    "LICENSE": "LICENSE",
    "THIRD_PARTY_NOTICES.md": "THIRD_PARTY_NOTICES.md",
}

SRC_EXCLUDE_DIRS = {"build", "dist", ".git", "__pycache__", ".cache", ".idea", ".vscode"}
SRC_EXCLUDE_SUFFIXES = {".so", ".levipack", ".o", ".a", ".pyc"}


class AuditError(Exception):
    pass


def fail(msg: str) -> None:
    raise AuditError(msg)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------------------
# Minimal ELF64 reader (independent of host binutils)
def elf_info(data: bytes) -> dict:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        fail("entry library is not an ELF file")
    if data[4] != 2 or data[5] != 1:
        fail("entry library is not ELF64 little-endian")
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if e_type != 3:
        fail(f"entry library e_type={e_type}, expected ET_DYN (3)")
    if e_machine != 183:
        fail(f"entry library e_machine={e_machine}, expected AArch64 (183)")
    e_phoff, e_shoff = struct.unpack_from("<QQ", data, 32)
    e_phentsize, e_phnum, e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHHHH", data, 54)
    load_align = []
    for i in range(e_phnum):
        p_type, _flags, _off, _va, _pa, _fs, _ms, p_align = struct.unpack_from("<IIQQQQQQ", data, e_phoff + i * e_phentsize)
        if p_type == 1:
            load_align.append(p_align)
    sections = []
    for i in range(e_shnum):
        sections.append(struct.unpack_from("<IIQQQQIIQQ", data, e_shoff + i * e_shentsize))
    exports: dict[str, tuple[int, int, int]] = {}
    for sh in sections:
        if sh[1] != 11:  # SHT_DYNSYM
            continue
        strtab = sections[sh[6]]
        str_off = strtab[4]
        for k in range(sh[5] // 24):
            st_name, st_info, st_other, st_shndx, st_value, _size = struct.unpack_from("<IBBHQQ", data, sh[4] + k * 24)
            end = data.index(b"\0", str_off + st_name)
            name = data[str_off + st_name:end].decode()
            exports[name] = (st_info, st_other, st_shndx)
    return {"load_align": load_align, "dynsym": exports}


def check_library(data: bytes, label: str) -> None:
    if not data:
        fail(f"{label}: empty file")
    info = elf_info(data)
    if not info["load_align"] or min(info["load_align"]) < 16384:
        fail(f"{label}: LOAD segment alignment {info['load_align']} below 16 KiB")
    for name in REQUIRED_EXPORTS:
        sym = info["dynsym"].get(name)
        if sym is None:
            fail(f"{label}: dynamic export {name} absent")
        st_info, st_other, st_shndx = sym
        if (st_info >> 4) != 1 or (st_info & 0xF) != 2 or (st_other & 3) != 0 or st_shndx == 0:
            fail(f"{label}: {name} is not a defined GLOBAL DEFAULT FUNC")


# --------------------------------------------------------------------------------------
def read_manifest() -> dict:
    manifest = json.loads((MOD_DIR / "manifest.json").read_text(encoding="utf-8"))
    for key in ("type", "name", "author", "version", "entry", "minecraft_versions"):
        if key not in manifest:
            fail(f"manifest.json: missing '{key}'")
    if manifest["type"] != "preload-native":
        fail("manifest.json: type must be preload-native")
    if not re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"]):
        fail("manifest.json: version must be <update>.<major1>.<major2>")
    if manifest["minecraft_versions"] != EXPECTED_VERSIONS:
        fail(f"manifest.json: minecraft_versions must be {EXPECTED_VERSIONS}")
    entry = manifest["entry"]
    if "/" in entry or "\\" in entry or entry.startswith(".") or not entry.endswith(".so"):
        fail("manifest.json: entry must be a plain library file name inside the mod directory")
    if manifest["name"] != MOD_DIR.name:
        fail("manifest.json: name must equal the stable mod directory name")
    return manifest


def zip_member(zf: zipfile.ZipFile, arcname: str, data: bytes, executable: bool = False) -> None:
    info = zipfile.ZipInfo(arcname, FIXED_TIME)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    mode = 0o755 if executable else 0o644
    info.external_attr = ((stat.S_IFREG | mode) & 0xFFFF) << 16
    zf.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def source_files() -> list[Path]:
    out = []
    for path in sorted(ROOT.rglob("*")):
        rel = path.relative_to(ROOT)
        if any(part in SRC_EXCLUDE_DIRS for part in rel.parts):
            continue
        if path.is_dir() or path.suffix in SRC_EXCLUDE_SUFFIXES or path.is_symlink():
            continue
        out.append(path)
    return out


def build(lib: Path, out: Path) -> dict:
    manifest = read_manifest()
    name, version, entry = manifest["name"], manifest["version"], manifest["entry"]
    base = f"{name}_{version}"
    if lib.name != entry:
        fail(f"built library {lib.name} differs from manifest entry {entry}")
    lib_bytes = lib.read_bytes()
    check_library(lib_bytes, "pre-pack library")
    out.mkdir(parents=True, exist_ok=True)
    paths = {
        "levipack": out / f"{base}.levipack",
        "so": out / f"{base}_arm64.so",
        "src": out / f"{base}_src.zip",
        "sha": out / f"{base}.sha256",
    }

    # 1. .levipack
    with zipfile.ZipFile(paths["levipack"], "w") as zf:
        members = {f"{name}/{entry}": (lib_bytes, True)}
        for src, dst in PACKAGE_FILES.items():
            data = (ROOT / src).read_bytes()
            if not data:
                fail(f"{src}: empty file")
            members[f"{name}/{dst}"] = (data, False)
        for arc in sorted(members):
            zip_member(zf, arc, members[arc][0], members[arc][1])

    # 2. standalone byte-identical library
    shutil.copyfile(lib, paths["so"])

    # 3. source archive
    src_root = f"{base}_src"
    with zipfile.ZipFile(paths["src"], "w") as zf:
        for path in source_files():
            rel = path.relative_to(ROOT).as_posix()
            executable = bool(path.stat().st_mode & stat.S_IXUSR)
            zip_member(zf, f"{src_root}/{rel}", path.read_bytes(), executable)

    # 4. checksums
    lines = [f"{sha256(paths[k].read_bytes())}  {paths[k].name}" for k in ("levipack", "so", "src")]
    paths["sha"].write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"manifest": manifest, "paths": paths, "lib_sha": sha256(lib_bytes), "base": base}


# --------------------------------------------------------------------------------------
def audit(result: dict) -> list[str]:
    report = []
    manifest, paths, base = result["manifest"], result["paths"], result["base"]
    name, version, entry = manifest["name"], manifest["version"], manifest["entry"]

    m = re.fullmatch(re.escape(name) + r"_(\d+\.\d+\.\d+)\.levipack", paths["levipack"].name)
    if not m or m.group(1) != version:
        fail("levipack filename version differs from manifest version")
    for key in ("levipack", "so", "src"):
        if not paths[key].is_file() or paths[key].stat().st_size == 0:
            fail(f"{paths[key].name}: missing or empty")

    # .levipack layout and content
    with zipfile.ZipFile(paths["levipack"]) as zf:
        if zf.testzip() is not None:
            fail("levipack: CRC check failed")
        names = zf.namelist()
        if len(names) != len(set(names)):
            fail("levipack: duplicate members")
        for n in names:
            if n.startswith("/") or "\\" in n or ".." in n.split("/") or not n.startswith(f"{name}/"):
                fail(f"levipack: member outside the stable mod directory: {n}")
        manifests = [n for n in names if n.endswith("manifest.json")]
        if manifests != [f"{name}/manifest.json"]:
            fail(f"levipack: expected exactly one {name}/manifest.json, found {manifests}")
        packed_manifest = json.loads(zf.read(f"{name}/manifest.json"))
        if packed_manifest != manifest:
            fail("levipack: packaged manifest differs from the source manifest")
        for user_file in ("config/config.json", "config/tabs.json"):
            if f"{name}/{user_file}" in names:
                fail(f"levipack: {user_file} would overwrite the player's configuration on update")
        so_members = [n for n in names if n.endswith(".so")]
        if so_members != [f"{name}/{entry}"]:
            fail(f"levipack: expected exactly the entry library, found {so_members}")
        packed_lib = zf.read(f"{name}/{entry}")
        for n in names:
            if n.endswith(".json"):
                json.loads(zf.read(n))
        report.append(f"levipack members ({len(names)}): " + ", ".join(names))
    check_library(packed_lib, "extracted entry library")
    standalone = paths["so"].read_bytes()
    if sha256(packed_lib) != sha256(standalone) or sha256(standalone) != result["lib_sha"]:
        fail("standalone _arm64.so is not byte-identical to the packaged entry library")
    report.append(f"entry library sha256 {result['lib_sha']} (packaged == standalone == built)")

    # source archive
    with zipfile.ZipFile(paths["src"]) as zf:
        if zf.testzip() is not None:
            fail("src.zip: CRC check failed")
        names = zf.namelist()
        prefix = f"{base}_src/"
        if any(not n.startswith(prefix) or ".." in n.split("/") for n in names):
            fail("src.zip: member outside the source root")
        rel = {n[len(prefix):] for n in names}
        for required in ("CMakeLists.txt", "src/Main.cpp", "LeviCreativeTabs/manifest.json",
                         "include/LeviCreativeTabsAPI.h", "tools/package.py", "tools/build.sh",
                         "tools/check_source.py", "tools/check_elf.py", ".github/workflows/build.yml",
                         "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
            if required not in rel:
                fail(f"src.zip: {required} absent")
        if json.loads(zf.read(prefix + "LeviCreativeTabs/manifest.json")) != manifest:
            fail("src.zip: manifest differs")
        main = zf.read(prefix + "src/Main.cpp").decode()
        if main.count("PL_REGISTER_MOD(") != 1:
            fail("src.zip: Main.cpp must contain exactly one PL_REGISTER_MOD")
        for n in rel:
            low = n.lower()
            if low.endswith(".so") or "libminecraftpe" in low or low.endswith(".apk"):
                fail(f"src.zip: binary or game file included: {n}")
        report.append(f"src.zip members: {len(names)}")

    # checksum file
    lines = paths["sha"].read_text(encoding="utf-8").splitlines()
    if len(lines) != 3:
        fail("sha256 file must list the three release files")
    for line in lines:
        digest, fname = line.split("  ", 1)
        if sha256((paths["sha"].parent / fname).read_bytes()) != digest:
            fail(f"sha256 mismatch for {fname}")
    report.extend(lines)
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lib", required=True, type=Path, help="compiled libLeviCreativeTabs.so (arm64-v8a)")
    ap.add_argument("--out", default=ROOT / "dist", type=Path)
    a = ap.parse_args()
    try:
        result = build(a.lib.resolve(), a.out.resolve())
        for line in audit(result):
            print("PASS", line)
    except (AuditError, OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1
    print("PASS release artifacts:", ", ".join(result["paths"][k].name for k in ("levipack", "so", "src", "sha")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
