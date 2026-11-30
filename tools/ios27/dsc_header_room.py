#!/usr/bin/env python3
"""
For each island (lse.islands), find the cache sub-file whose mapping ends where the island's gap starts, and
report that file's header layout: mapping arrays (dyld_cache_mapping_info at mappingOffset 0x10/0x14,
dyld_cache_mapping_and_slide_info at 0x138/0x13c) and the zero bytes that follow them, i.e. room for one more
entry in each array without moving other header data.
  dsc_header_room.py CACHE_DIR BASENAME ISLANDS
"""
import glob, os, struct, sys

d, base, isl = sys.argv[1:4]
files = [p for p in sorted(glob.glob(os.path.join(d, base + '*')))
         if not p.endswith(('.symbols', '.atlas', '.map')) and 'dyldlinkedit' not in p]
info = {}
for p in files:
    h = open(p, 'rb').read(0x4000)
    if not h.startswith(b'dyld_v1'):
        continue
    mo, mc = struct.unpack_from('<II', h, 0x10)
    so, sc = struct.unpack_from('<II', h, 0x138)
    maps = [struct.unpack_from('<QQQII', h, mo + 32 * i) for i in range(mc)]
    smaps = [struct.unpack_from('<QQQQQQII', h, so + 56 * i) for i in range(sc)]
    info[p] = (h, mo, mc, so, sc, maps, smaps)

b = open(isl, 'rb').read()
assert b[:8] == b'DRGISL1\0'
n = struct.unpack_from('<I', b, 8)[0]
o = 12
for _ in range(n):
    va, sz = struct.unpack_from('<QQ', b, o)
    o += 16 + sz
    host = None
    for p, (h, mo, mc, so, sc, maps, smaps) in info.items():
        for a, s, fo, mp, ip in maps:
            if a + s == va:
                host = p
    if host is None:
        print(f'island 0x{va:x} ({sz} B): no mapping ends at its start')
        continue
    h, mo, mc, so, sc, maps, smaps = info[host]

    def zeros_after(off):
        k = 0
        while off + k < len(h) and h[off + k] == 0:
            k += 1
        return k

    e1, e2 = mo + 32 * mc, so + 56 * sc
    print(f'island 0x{va:x} ({sz} B) after {os.path.basename(host)}: header 0x{mo:x}; '
          f'mapping[{mc}] @0x{mo:x}..0x{e1:x} (zeros after {zeros_after(e1)}), '
          f'slide-mapping[{sc}] @0x{so:x}..0x{e2:x} (zeros after {zeros_after(e2)}); '
          f'file size {os.path.getsize(host)}, maps ' +
          ', '.join(f'0x{a:x}+0x{s:x}@0x{fo:x} p{ip}' for a, s, fo, mp, ip in maps))
