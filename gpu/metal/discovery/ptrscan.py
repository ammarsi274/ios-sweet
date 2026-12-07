#!/usr/bin/env python3
"""ptrscan.py CACHE_DIR SYMS.pkl IMAGE TARGET_VA...: 8-byte cache pointers (slide info v5: low 34 bits = offset from
0x180000000) to any TARGET_VA in IMAGE's __DATA* / __AUTH* segments: vtable and function-pointer table entries.
Prints the slot, the symbol nearest before it (e.g. a vtable) and the slot's index from that symbol."""
import glob, os, struct, sys, pickle, bisect
d, pk, img = sys.argv[1], sys.argv[2], sys.argv[3]
tg = {int(x, 0) for x in sys.argv[4:]}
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
            f = open(p, 'rb'); f.seek(o + addr - a); return f.read(min(n, a + s - addr))
    return b''
D = pickle.load(open(pk, 'rb')); base = dict((n, a) for a, n in sorted(D['names'].items()))[img]
sy = D['syms']; sk = [x[0] for x in sy]
def name(v):
    j = bisect.bisect_right(sk, v) - 1
    return (sy[j][1], v - sy[j][0]) if j >= 0 else (hex(v), 0)
h = rd(base, 0x8000); ncmds = struct.unpack_from('<I', h, 16)[0]; off = 32; segs = []
for _ in range(ncmds):
    cmd, sz = struct.unpack_from('<II', h, off)
    if cmd == 0x19:
        sn = h[off + 8:off + 24].rstrip(b'\0').decode(); va, vs = struct.unpack_from('<QQ', h, off + 24)
        if sn.startswith(('__DATA', '__AUTH')): segs.append((sn, va, vs))
    off += sz
for sn, va, vs in segs:
    b = rd(va, vs)
    for i in range(0, len(b) - 7, 8):
        v = struct.unpack_from('<Q', b, i)[0]
        if v and 0x180000000 + (v & 0x3ffffffff) in tg:
            s, o = name(va + i)
            print(f'{sn} slot {va + i:#x} -> {0x180000000 + (v & 0x3ffffffff):#x}  in {s}+{o:#x} (index {o // 8})')
