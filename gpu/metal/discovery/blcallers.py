#!/usr/bin/env python3
"""blcallers.py CACHE_DIR SYMS.pkl IMAGE REGEX: the bl/b sites in IMAGE that branch to a function of IMAGE whose
symbol matches REGEX; prints target, call site and the symbol the site is in."""
import glob, os, struct, sys, pickle, bisect, re
d, pk, img, rx = sys.argv[1], sys.argv[2], sys.argv[3], re.compile(sys.argv[4])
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
tg = {a: n for a, n in sy if st <= a < en and rx.search(n)}
for a, n in sorted(tg.items()): print(f'# target {a:#x} {n}')
CH = 0x400000; a = st
while a < en:
    b = rd(a, min(CH, en - a))
    if not b: break
    for i in range(0, len(b) - 3, 4):
        w = struct.unpack_from('<I', b, i)[0]
        if w & 0x7c000000 == 0x14000000:          # b / bl
            imm = w & 0x3ffffff
            if imm & (1 << 25): imm -= 1 << 26
            pc = a + i; t = pc + imm * 4
            if t in tg:
                print(f'{"bl" if w >> 31 else "b "} {tg[t]}  from {pc:#x}  in {name(pc)}')
    a += len(b)
