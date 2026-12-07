#!/usr/bin/env python3
"""fieldscan.py CACHE_DIR SYMS.pkl IMAGE OFFSET [x|w|h|b]: str/ldr [Xn, #OFFSET] (unsigned-offset form; size x=64 w=32 h=16 b=8 bits) in IMAGE;
prints kind, site and the symbol it is in. Finds who writes and reads one C++ object field."""
import glob, os, struct, sys, pickle, bisect
d, pk, img, off = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4], 0)
base = 'dyld_shared_cache_arm64e'; maps = []
for p in sorted(glob.glob(os.path.join(d, base + '*'))):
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
D = pickle.load(open(pk, 'rb')); ims = sorted(D['names'].items()); starts = [a for a, n in ims]
st = dict((n, a) for a, n in ims)[img]; en = starts[starts.index(st) + 1]
sy = D['syms']; sk = [x[0] for x in sy]
def name(v):
    j = bisect.bisect_right(sk, v) - 1
    return f'{sy[j][1]}+{v - sy[j][0]:#x}' if j >= 0 else hex(v)
K = sys.argv[5] if len(sys.argv) > 5 else 'x'
ST, LD, R, sz = {'x': (0xf9000000, 0xf9400000, 'x', 8), 'w': (0xb9000000, 0xb9400000, 'w', 4),
                 'h': (0x79000000, 0x79400000, 'h', 2), 'b': (0x39000000, 0x39400000, 'b', 1)}[K]
assert off % sz == 0; imm = off // sz
CH = 0x400000; a = st
while a < en:
    b = rd(a, min(CH, en - a))
    if not b: break
    for i in range(0, len(b) - 3, 4):
        w = struct.unpack_from('<I', b, i)[0]
        if (w >> 10) & 0xfff != imm: continue
        top = w & 0xffc00000
        k = {ST: 'str', LD: 'ldr'}.get(top)
        if k: print(f'{k} {R}{w & 31}, [x{(w >> 5) & 31}, #{off:#x}]  at {a + i:#x}  in {name(a + i)}')
    a += len(b)
