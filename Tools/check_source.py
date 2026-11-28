#!/usr/bin/env python3
"""Source-level release gates for LeviCreativeTabs (exit status 1 on any failure).

  * exactly one PL_REGISTER_MOD in the native sources, in src/Main.cpp
  * the Mod Menu owner id is ctx.id() (never a retyped literal) and modId() receives it
  * no TODO/FIXME/XXX/stub markers in authored code
  * one version source: manifest.json; README and Version.hpp.in agree with it
  * signature table, profile and validation record agree on the game build-id
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUTHORED = ["src", "include", "tests", "tools", "examples", ".github"]
failures = 0


def check(ok: bool, what: str) -> None:
    global failures
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        failures += 1


def files(exts: tuple[str, ...]) -> list[Path]:
    out = []
    for d in AUTHORED:
        base = ROOT / d
        if base.exists():
            out += [p for p in sorted(base.rglob("*")) if p.is_file() and p.suffix in exts]
    return out


code = files((".cpp", ".hpp", ".h", ".c", ".in"))
registrations = [(p, len(re.findall(r"^\s*PL_REGISTER_MOD\(", p.read_text(), re.M))) for p in code]
total = sum(n for _, n in registrations)
check(total == 1 and dict(registrations).get(ROOT / "src/Main.cpp") == 1,
      f"exactly one PL_REGISTER_MOD (found {total}) located in src/Main.cpp")

main = (ROOT / "src/Main.cpp").read_text()
check(re.search(r"mOwnerId\s*=\s*ctx\.id\(\)", main) is not None, "owner id taken from ctx.id()")
check(re.search(r"\.modId\(\s*owner\s*\)", main) is not None and re.search(r"const std::string owner = mOwnerId;", main) is not None,
      "Mod Menu modId() receives the lifecycle owner id unchanged")
check(re.search(r"\.modId\(\s*\"", main) is None, "no string literal passed to modId()")
check("extern \"C\"" not in main or "PLGetModRegistration" not in main, "lifecycle export produced only by PL_REGISTER_MOD")

marker = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b|\bstub(bed)?\b|not implemented", re.I)
hits = []
for p in files((".cpp", ".hpp", ".h", ".c", ".py", ".sh", ".yml", ".in")):
    if p.name == "check_source.py":
        continue
    for i, line in enumerate(p.read_text().splitlines(), 1):
        if marker.search(line):
            hits.append(f"{p.relative_to(ROOT)}:{i}")
check(not hits, "no unfinished-work markers" + (f" {hits[:5]}" if hits else ""))

manifest = json.loads((ROOT / "LeviCreativeTabs/manifest.json").read_text())
version = manifest["version"]
check(manifest == {"type": "preload-native", "name": "LeviCreativeTabs", "author": manifest.get("author"),
                   "version": version, "entry": "libLeviCreativeTabs.so",
                   "minecraft_versions": ["1.26.*", "1.26.6*"]} and bool(manifest.get("author")),
      "manifest fields (type, name, author, version, entry, minecraft_versions)")
readme = (ROOT / "README.md").read_text()
check(f"LeviCreativeTabs_{version}.levipack" in readme and f"LeviCreativeTabs_{version}_arm64.so" in readme
      and f"LeviCreativeTabs_{version}_src.zip" in readme, f"README names the {version} release artifacts")
check("@LCT_VERSION@" in (ROOT / "src/Version.hpp.in").read_text(), "Version.hpp generated from the project version")
check("string(JSON LCT_VERSION GET" in (ROOT / "CMakeLists.txt").read_text(), "CMake reads the version from manifest.json")

sigs = (ROOT / "src/profiles/Signatures.hpp").read_text()
build_ids = set(re.findall(r'kBuildId = "([0-9a-f]+)"', sigs))
validation = json.loads((ROOT / "docs/signature_validation.json").read_text())
check(build_ids == {"e96ddd68541814923c35460f8b99f27a66c51232"}, "Signatures.hpp pinned to build-id e96ddd68...1232")
check(validation.get("build_id") == "e96ddd68541814923c35460f8b99f27a66c51232", "signature_validation.json build-id")
targets = re.findall(r"inline constexpr Target k\w+\{\"(\w+)\"", sigs)
check(len(targets) == len(validation.get("targets", [])) >= 17, f"{len(targets)} signature targets recorded and validated")

sys.exit(1 if failures else 0)
