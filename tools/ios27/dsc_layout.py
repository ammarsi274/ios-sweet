#!/usr/bin/env python3
"""
Write the cache's mapping table and its address gaps (>= 1 MiB) as text, for lse_island.c:
  maps.txt: "file vmaddr size fileoff initprot"     gaps.txt: "start size"
  dsc_layout.py CACHE_DIR BASENAME OUT_DIR
"""
import glob, os, struct, sys

d, base, out = sys.argv[1:4]
ms = []
for p in sorted(glob.glob(os.path.join(d, base + '*'))):
    if p.endswith(('.symbols', '.atlas', '.map')) or 'dyldlinkedit' in p:
        continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'):
        continue
    mo, mc = struct.unpack_from('<II', h, 0x10)
    f = open(p, 'rb')
    f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32))
        ms.append((a, s, o, ip, p))
ms.sort()
with open(os.path.join(out, 'maps.txt'), 'w') as f:
    for a, s, o, ip, p in ms:
        f.write(f'{p} {a} {s} {o} {ip}\n')
with open(os.path.join(out, 'gaps.txt'), 'w') as f:
    for x, y in zip(ms, ms[1:]):
        g0, g = x[0] + x[1], y[0] - (x[0] + x[1])
        if g >= 1 << 20:
            f.write(f'{g0} {g}\n')
print(len(ms), 'mappings written')
