#!/usr/bin/env python3
"""ELF gate for the packaged library (run on the exact bytes that are shipped).

Usage: check_elf.py <libLeviCreativeTabs.so> [--runtime-dir <dir with libpreloader.so and the
       game's libc++_shared.so>] [--sysroot <NDK sysroot lib dir for API 26>]
Checks: ELF64/AArch64/DYN, 16 KiB LOAD alignment, PLGetModRegistration and LCT_GetAPI exported
as default-visible defined functions, NEEDED list, no TEXTREL, GNU build-id present and, when
runtime libraries are given, that every undefined dynamic symbol is provided by them.
"""
import argparse
import subprocess
import sys

ALLOWED_NEEDED = {'libpreloader.so', 'liblog.so', 'libdl.so', 'libm.so', 'libc++_shared.so', 'libc.so'}


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True).stdout


def exports(path):
    out = set()
    for line in run('llvm-nm', '-D', '--defined-only', path).splitlines():
        out.add(line.split()[-1].split('@')[0])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('lib')
    ap.add_argument('--runtime-dir')
    ap.add_argument('--sysroot')
    ap.add_argument('--exports', default='PLGetModRegistration,LCT_GetAPI',
                    help='comma-separated dynamic exports that must be defined')
    a = ap.parse_args()
    failures = []

    def check(cond, msg):
        print(('PASS ' if cond else 'FAIL ') + msg)
        if not cond:
            failures.append(msg)

    hdr = run('llvm-readelf', '-h', a.lib)
    check('ELF64' in hdr, 'ELF64')
    check('AArch64' in hdr, 'machine AArch64')
    check('DYN (Shared object file)' in hdr, 'shared object')
    phdrs = run('llvm-readelf', '-l', '-W', a.lib)
    loads = [l for l in phdrs.splitlines() if l.strip().startswith('LOAD')]
    check(loads and all(l.split()[-1] in ('0x4000', '0x10000') for l in loads), '16 KiB LOAD alignment')
    dyn = run('llvm-readelf', '-d', a.lib)
    check('TEXTREL' not in dyn, 'no TEXTREL')
    needed = {l.split('[')[1].rstrip(']') for l in dyn.splitlines() if '(NEEDED)' in l}
    check(needed <= ALLOWED_NEEDED, f'NEEDED {sorted(needed)}')
    syms = run('llvm-readelf', '--dyn-syms', '-W', a.lib)
    for name in a.exports.split(','):
        rows = [l.split() for l in syms.splitlines() if l.split() and l.split()[-1] == name]
        ok = any(r[3] == 'FUNC' and r[4] == 'GLOBAL' and r[5] == 'DEFAULT' and r[6] != 'UND' for r in rows)
        check(ok, f'{name} exported (FUNC GLOBAL DEFAULT, defined)')
    notes = run('llvm-readelf', '-n', a.lib)
    check('Build ID' in notes, 'GNU build-id present')
    if a.runtime_dir:
        provided = exports(f'{a.runtime_dir}/libpreloader.so') | exports(f'{a.runtime_dir}/libc++_shared.so')
        if a.sysroot:
            for lib in ('libc.so', 'libm.so', 'libdl.so', 'liblog.so'):
                provided |= exports(f'{a.sysroot}/{lib}')
        und = {l.split()[-1].split('@')[0] for l in run('llvm-nm', '-D', '--undefined-only', a.lib).splitlines()}
        missing = sorted(und - provided)
        check(not missing, f'{len(und)} undefined symbols resolved by runtime libraries {missing[:5]}')
    sys.exit(1 if failures else 0)


if __name__ == '__main__':
    main()
