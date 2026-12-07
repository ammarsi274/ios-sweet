#!/usr/bin/env python3
"""xref.py CACHE_DIR SYMS.pkl IMAGE TARGET_VA [SCAN_BYTES]: adrp+add/ldr pairs in IMAGE's first SCAN_BYTES
(default 0x800000) that form TARGET_VA; prints each site and the symbol it is in."""
import glob, os, struct, sys, pickle, bisect
d, pk, img, tgt = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4], 0)
span = int(sys.argv[5], 0) if len(sys.argv) > 5 else 0x800000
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
D = pickle.load(open(pk, 'rb')); ims = sorted(D['names'].items()); rev = {n: a for a, n in ims}
sy = D['syms']; sk = [x[0] for x in sy]
def name(v):
    j = bisect.bisect_right(sk, v) - 1
    return f'{sy[j][1]}+{v - sy[j][0]:#x}' if j >= 0 else hex(v)
A = rev[img]; blob = rd(A, span); n = len(blob) // 4
w = struct.unpack(f'<{n}I', blob[:n * 4])
page, off = tgt & ~0xfff, tgt & 0xfff
for i, ins in enumerate(w):
    if ins & 0x9f000000 != 0x90000000: continue
    pc = A + i * 4
    imm = ((ins >> 29) & 3) | (((ins >> 5) & 0x7ffff) << 2)
    if imm & (1 << 20): imm -= 1 << 21
    if (pc & ~0xfff) + (imm << 12) != page: continue
    rdreg = ins & 31
    for k in range(1, 6):
        if i + k >= n: break
        j = w[i + k]
        if j & 0xff800000 == 0x91000000 and (j >> 5) & 31 == rdreg and (j >> 10) & 0xfff == off:
            print(hex(pc), name(pc)); break
