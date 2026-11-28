#!/usr/bin/env python3
"""Generate and verify hardcoded AArch64 wildcard signatures for LeviCreativeTabs.

Offline, read-only. Usage:
  python3 -I tools/generate_signatures.py <libminecraftpe.so> <out_header> [<out_report.json>]

For every target RVA (recovered by static analysis, see docs/REVERSE_ENGINEERING.md) the
tool builds a byte pattern from the function entry, wildcarding the PC-relative fields of
ADRP/ADR/B/BL/B.cond/CBZ/CBNZ/TBZ/TBNZ/LDR-literal, and grows the pattern until it matches
exactly once across every PT_LOAD file byte of the binary.  It refuses to emit a header if
any pattern is not unique or does not match its expected RVA.
"""
import hashlib
import json
import struct
import sys

TARGETS = [
    # name, rva, role
    ('CraftingScreenController_ctor', 0x9ddf264, 'hook: register bindings + create session'),
    ('CraftingScreenController_dtor', 0x9de5bcc, 'hook: retire session'),
    ('CraftingScreenController_tick', 0x9de6780, 'hook: dirty flag + deferred restore'),
    ('CraftingScreenController_navigationTabLambda', 0x9e0d6c0, 'hook: navigation_tab toggle events'),
    ('CraftingScreenController_setLeftSideInventoryTab', 0x9dee828, 'hook + call: vanilla tab change'),
    ('CraftingScreenController_tabLabelTextInvoke', 0x9e10ae0, 'call: vanilla #tab_label_text value'),
    ('CraftingContainerManagerModel_setSearchString', 0x10148614, 'call: apply search string (model)'),
    ('CraftingContainerManagerModel_searchFilter', 0x101619e8, 'hook: creative search predicate'),
    ('CraftingContainerManagerModel_populateStep', 0x10162a44, 'hook: incremental creative population'),
    ('FilteredContainerModel_setItem', 0x1016cff0, 'hook: catalog namespace observation'),
    ('DirectoryPackAccessStrategy_getAsset', 0x11b89638, 'hook: JSON UI composition'),
    ('BakedPackAccessStrategy_getAsset', 0x11b83648, 'hook: JSON UI composition'),
    ('ZipPackAccessStrategy_getAsset', 0x11af0498, 'hook: JSON UI composition'),
    ('ItemStackBase_getIdAuxEnchanted', 0x10777fe0, 'call: item renderer id/aux of a catalog entry'),
]

# Functions whose bodies are byte-identical to other instantiations are located through a
# unique call site instead: the pattern covers the call site, `branch_offset` is the byte
# offset of the BL/B instruction inside the pattern, and the decoded branch target must equal
# the expected RVA (checked here and again at runtime).
CALLSITES = [
    # name, target rva, call-site rva, role
    ('ScreenController_bindBool', 0x9e9de90, 0x9de05f4, 'call: register bool binding'),
    ('ScreenController_bindString', 0x9e9d9ac, 0x9de15f8, 'call: register string binding'),
    ('CraftingContainerManagerController_setSearchString', 0x1014852c, 0x9de6bec, 'call: apply search string'),
    ('ClientInstanceScreenModel_isCreative', 0xa5e9840, 0x9e0e354, 'call: creative check'),
    ('ScreenController_bindInt', 0x9e9e374, 0x89b5ed4, 'call: register int binding (tab item icons)'),
]

MIN_BYTES = 32
MAX_BYTES = 160


def load(path):
    data = open(path, 'rb').read()
    eh = data[:64]
    phoff, = struct.unpack_from('<Q', eh, 0x20)
    phentsize, phnum = struct.unpack_from('<HH', eh, 0x36)
    loads = []
    note_build_id = None
    for i in range(phnum):
        p_type, p_flags, p_offset, p_vaddr, _, p_filesz, _, _ = struct.unpack_from('<IIQQQQQQ', data, phoff + i * phentsize)
        if p_type == 1:
            loads.append((p_vaddr, p_offset, p_filesz, p_flags))
        if p_type == 4:
            off = p_offset
            end = p_offset + p_filesz
            while off + 12 <= end:
                namesz, descsz, ntype = struct.unpack_from('<III', data, off)
                name = data[off + 12: off + 12 + namesz]
                desc_off = off + 12 + ((namesz + 3) & ~3)
                if ntype == 3 and name[:3] == b'GNU':
                    note_build_id = data[desc_off: desc_off + descsz].hex()
                off = desc_off + ((descsz + 3) & ~3)
    return data, loads, note_build_id


def va_to_off(loads, va):
    for v, o, n, _ in loads:
        if v <= va < v + n:
            return o + va - v
    raise ValueError(hex(va))


def word_mask(w):
    """Return a 32-bit mask of the bits that are stable (not PC-relative immediates)."""
    if (w & 0x9F000000) == 0x90000000 or (w & 0x9F000000) == 0x10000000:  # ADRP / ADR
        return 0x9F00001F  # keep op + rd
    if (w & 0x7C000000) == 0x14000000:  # B / BL
        return 0xFC000000
    if (w & 0xFF000010) == 0x54000000:  # B.cond
        return 0xFF00001F
    if (w & 0x7E000000) == 0x34000000:  # CBZ / CBNZ
        return 0xFF00001F
    if (w & 0x7E000000) == 0x36000000:  # TBZ / TBNZ
        return 0xFFF8001F
    if (w & 0x3B000000) == 0x18000000:  # LDR (literal)
        return 0xFF00001F
    return 0xFFFFFFFF


def to_tokens(code, nbytes):
    toks = []
    for i in range(0, nbytes, 4):
        w, = struct.unpack_from('<I', code, i)
        m = word_mask(w)
        for b in range(4):
            vb = (w >> (8 * b)) & 0xFF
            mb = (m >> (8 * b)) & 0xFF
            hi = '%X' % (vb >> 4) if (mb & 0xF0) == 0xF0 else '?'
            lo = '%X' % (vb & 0xF) if (mb & 0x0F) == 0x0F else '?'
            if (mb & 0xF0) not in (0, 0xF0) or (mb & 0x0F) not in (0, 0x0F):
                # partially masked nibble -> whole nibble wildcard (conservative)
                hi = '%X' % (vb >> 4) if (mb & 0xF0) == 0xF0 else '?'
                lo = '%X' % (vb & 0xF) if (mb & 0x0F) == 0x0F else '?'
            toks.append(hi + lo)
    return toks


def compile_tokens(toks):
    vals, masks = [], []
    for t in toks:
        v = m = 0
        for i, ch in enumerate(t):
            sh = (1 - i) * 4
            if ch != '?':
                v |= int(ch, 16) << sh
                m |= 0xF << sh
        vals.append(v)
        masks.append(m)
    return vals, masks


def find_all(data, loads, toks, limit=3):
    vals, masks = compile_tokens(toks)
    # anchor: longest run of exact bytes
    best, cur, start, bs = 0, 0, 0, 0
    for i, m in enumerate(masks):
        if m == 0xFF:
            cur += 1
            if cur > best:
                best, bs = cur, i - cur + 1
        else:
            cur = 0
    anchor = bytes(vals[bs:bs + min(best, 8)])
    hits = []
    for v, o, n, _ in loads:
        seg = data[o:o + n]
        pos = seg.find(anchor)
        while pos >= 0:
            cand = pos - bs
            if cand >= 0 and cand + len(vals) <= len(seg):
                ok = True
                for k in range(len(vals)):
                    if (seg[cand + k] & masks[k]) != vals[k]:
                        ok = False
                        break
                if ok:
                    hits.append(v + cand)
                    if len(hits) >= limit:
                        return hits
            pos = seg.find(anchor, pos + 1)
    return hits


def main():
    lib, out_h = sys.argv[1], sys.argv[2]
    out_json = sys.argv[3] if len(sys.argv) > 3 else None
    data, loads, build_id = load(lib)
    sha = hashlib.sha256(data).hexdigest()
    results = []
    failures = []
    for name, rva, role in TARGETS:
        off = va_to_off(loads, rva)
        code = data[off: off + MAX_BYTES]
        n = MIN_BYTES
        chosen = None
        while n <= MAX_BYTES:
            toks = to_tokens(code, n)
            hits = find_all(data, loads, toks)
            if len(hits) == 1:
                chosen = (toks, hits)
                break
            n += 8
        if chosen is None:
            failures.append(f'{name}: no unique pattern within {MAX_BYTES} bytes')
            continue
        toks, hits = chosen
        if hits[0] != rva:
            failures.append(f'{name}: unique match {hits[0]:#x} != expected {rva:#x}')
            continue
        exact = sum(1 for t in toks if '?' not in t)
        results.append({'name': name, 'rva': rva, 'role': role, 'pattern': ' '.join(toks),
                        'bytes': len(toks), 'exact_bytes': exact, 'wildcard_bytes': len(toks) - exact,
                        'matches': len(hits), 'file_offset': off})
        print(f'{name:55s} {rva:#011x} {len(toks):3d} bytes ({len(toks) - exact} wildcard) unique')
    for name, target, site, role in CALLSITES:
        chosen = None
        for before in range(4, 40, 2):
            start = site - before * 4
            n = before * 4 + 16
            off = va_to_off(loads, start)
            toks = to_tokens(data[off: off + n], n)
            hits = find_all(data, loads, toks)
            if len(hits) == 1 and hits[0] == start:
                chosen = (start, toks, before * 4)
                break
        if chosen is None:
            failures.append(f'{name}: no unique call-site pattern')
            continue
        start, toks, boff = chosen
        w, = struct.unpack_from('<I', data, va_to_off(loads, site))
        imm = w & 0x3FFFFFF
        if imm & (1 << 25):
            imm -= 1 << 26
        decoded = site + imm * 4
        if (w & 0x7C000000) != 0x14000000 or decoded != target:
            failures.append(f'{name}: call site {site:#x} decodes to {decoded:#x}, expected {target:#x}')
            continue
        exact = sum(1 for t in toks if '?' not in t)
        results.append({'name': name, 'rva': target, 'role': role, 'pattern': ' '.join(toks),
                        'bytes': len(toks), 'exact_bytes': exact, 'wildcard_bytes': len(toks) - exact,
                        'matches': 1, 'callsite_rva': start, 'branch_offset': boff,
                        'file_offset': va_to_off(loads, start)})
        print(f'{name:55s} {target:#011x} via call site {site:#x}: {len(toks)} bytes unique')
    if failures:
        print('\n'.join(failures), file=sys.stderr)
        sys.exit(1)
    lines = [
        '// Generated by tools/generate_signatures.py - do not edit by hand.',
        '// Every pattern matched exactly once across all PT_LOAD bytes of the target binary',
        '// and the single match equals the expected RVA.',
        '#pragma once',
        '#include <cstdint>',
        '#include <string_view>',
        '',
        'namespace lct::profile {',
        '',
        f'inline constexpr std::string_view kGameVersion = "1.26.66.1";',
        f'inline constexpr std::string_view kBuildId = "{build_id}";',
        f'inline constexpr std::string_view kSha256 = "{sha}";',
        '',
        'struct Target {',
        '  std::string_view name;',
        '  std::uintptr_t rva;           // expected function RVA',
        '  std::string_view pattern;     // unique byte pattern',
        '  std::uintptr_t patternRva;    // RVA where the pattern must match',
        '  int branchOffset;             // -1: pattern is the function entry; else offset of BL/B',
        '};',
        '',
    ]
    for r in results:
        prva = r.get('callsite_rva', r['rva'])
        boff = r.get('branch_offset', -1)
        lines.append(f'inline constexpr Target k{r["name"]}{{"{r["name"]}", {r["rva"]:#x},')
        lines.append(f'    "{r["pattern"]}",')
        lines.append(f'    {prva:#x}, {boff}}};')
    lines.append('')
    lines.append('inline constexpr const Target *kAllTargets[] = {')
    for r in results:
        lines.append(f'    &k{r["name"]},')
    lines.append('};')
    lines.append('')
    lines.append('}  // namespace lct::profile')
    open(out_h, 'w').write('\n'.join(lines) + '\n')
    if out_json:
        json.dump({'game_version': '1.26.66.1', 'build_id': build_id, 'sha256': sha, 'targets': results},
                  open(out_json, 'w'), indent=2)
    print(f'build-id {build_id}\nsha256   {sha}\nwrote {out_h}')


if __name__ == '__main__':
    main()
