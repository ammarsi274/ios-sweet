#!/usr/bin/env python3
"""slotsym.py CACHE_DIR SYMS.pkl SLOT_VA...: the function each 8-byte cache pointer slot points to (slide info v5)."""
import glob, os, struct, sys, pickle, bisect
d, pk = sys.argv[1], sys.argv[2]
maps = []
for p in sorted(glob.glob(os.path.join(d, 'dyld_shared_cache_arm64e*'))):
    if p.endswith(('.symbols', '.atlas', '.map')): continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10); f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32)); maps.append((a, s, p, o))
def rd(addr, n):
    for a, s, p, o in maps:
        if a <= addr < a + s:
            f = open(p, 'rb'); f.seek(o + addr - a); return f.read(n)
D = pickle.load(open(pk, 'rb')); sy = D['syms']; sk = [x[0] for x in sy]
for x in sys.argv[3:]:
    s = int(x, 0); v = 0x180000000 + (struct.unpack('<Q', rd(s, 8))[0] & 0x3ffffffff)
    j = bisect.bisect_right(sk, v) - 1
    print(f'{s:#x} -> {v:#x} {sy[j][1]}+{v - sy[j][0]:#x}')
