#!/usr/bin/env python3
"""vcalls.py CACHE_DIR SYMS.pkl IMAGE SLOT_OFF [REGEX]: arm64e virtual calls through vtable byte offset SLOT_OFF
(offset from the vptr): 'mov x17, #SLOT_OFF' + 'add x16, x16, x17', 'add x16, x16, #SLOT_OFF', 'ldr xN, [x16, #SLOT_OFF]' or 'ldr xN, [x16, #SLOT_OFF]!', followed
within 10 instructions by blr/blraa. Prints the site and its function (filtered by REGEX on the function name)."""
import glob, os, struct, sys, pickle, bisect, re
d, pk, img, so = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4], 0)
rx = re.compile(sys.argv[5]) if len(sys.argv) > 5 else None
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
D = pickle.load(open(pk, 'rb')); ims = sorted(D['names'].items()); starts = [a for a, n in ims]
st = dict((n, a) for a, n in ims)[img]; en = starts[starts.index(st) + 1]
sy = D['syms']; sk = [x[0] for x in sy]
def name(v):
    j = bisect.bisect_right(sk, v) - 1
    return sy[j][1] if j >= 0 else hex(v)
movz17 = 0xd2800000 | (so << 5) | 17
add16 = 0x8b110210                                     # add x16, x16, x17
ldr16 = 0xf9400200 | ((so // 8) << 10)                # ldr xN, [x16, #so] (N masked)
CH = 0x400000; a = st
while a < en:
    b = rd(a, min(CH + 64, en - a)); n = min(CH, len(b))
    for i in range(0, n - 3, 4):
        w = struct.unpack_from('<I', b, i)[0]
        hit = (w == movz17 and any(struct.unpack_from('<I', b, i + 4 * k)[0] == add16 for k in (1, 2, 3) if i + 4 * k + 4 <= len(b))) \
              or (w & 0xffffffe0) == ldr16 or w == (0x91000210 | (so << 10)) \
              or (so < 256 and (w & 0xffffffe0) == (0xf8400e00 | (so << 12)))   # ldr xN, [x16, #so]!
        if not hit: continue
        blr = any((struct.unpack_from('<I', b, i + 4 * k)[0] & 0xfffffc1f) in (0xd63f0000, 0xd73f0800 & 0xfffffc1f)
                  or (struct.unpack_from('<I', b, i + 4 * k)[0] & 0xfffff800) == 0xd73f0800
                  for k in range(1, 11) if i + 4 * k + 4 <= len(b))
        if not blr: continue
        fn = name(a + i)
        if rx and not rx.search(fn): continue
        print(f'{a + i:#x}  in {fn}')
    a += n
