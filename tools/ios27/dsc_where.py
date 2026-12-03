#!/usr/bin/env python3
"""dsc_where.py CACHE_DIR BASENAME UNSLID_ADDR...: which image segment/section (if any) holds each address,
and which subcache file mapping. Same parsing as dsc_code_ranges.py."""
import glob, os, struct, sys
d, base = sys.argv[1], sys.argv[2]
addrs = [int(x, 0) for x in sys.argv[3:]]
files = [f for f in sorted(glob.glob(os.path.join(d, base + '*'))) if not f.endswith(('.symbols', '.atlas', '.map'))]
maps = []
for p in files:
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10)
    f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32)); maps.append((a, s, p, o, ip))
def where(a):
    for m in maps:
        if m[0] <= a < m[0] + m[1]: return m
def read(a, n):
    m = where(a)
    if not m: return None
    f = open(m[2], 'rb'); f.seek(m[3] + a - m[0]); return f.read(n)
main = os.path.join(d, base)
h = open(main, 'rb').read(0x400)
io, ic = struct.unpack_from('<II', h, 0x1c0)
f = open(main, 'rb'); f.seek(io)
imgs = [struct.unpack('<QQQII', f.read(32)) for _ in range(ic)]
names = []
for a, mt, ino, po, _ in imgs:
    f.seek(po); names.append(f.read(512).split(b'\0')[0].decode())
for A in addrs:
    m = where(A)
    print(f'{A:#x}: file {m[2].split("/")[-1] if m else "?"} +{(m[3] + A - m[0]) if m else 0:#x} prot {m[4] if m else "?"}')
    hit = False
    for (ia, *_), name in zip(imgs, names):
        mh = read(ia, 32)
        if not mh or struct.unpack_from('<I', mh)[0] != 0xfeedfacf: continue
        ncmds, sz = struct.unpack_from('<II', mh, 16); lc = read(ia + 32, sz); i = 0
        for _ in range(ncmds):
            cmd, cl = struct.unpack_from('<II', lc, i)
            if cmd == 0x19:
                seg = lc[i + 8:i + 24].rstrip(b'\0').decode(); va, vs = struct.unpack_from('<QQ', lc, i + 24)
                if va <= A < va + vs:
                    ns = struct.unpack_from('<I', lc, i + 64)[0]; sect = '(no section)'
                    for k in range(ns):
                        b = i + 72 + 80 * k; sa, ss = struct.unpack_from('<QQ', lc, b + 32)
                        fl = struct.unpack_from('<I', lc, b + 64)[0]
                        if sa <= A < sa + ss: sect = f'{lc[b:b + 16].rstrip(bytes(1)).decode()} flags {fl:#x}'
                    print(f'   image {name} segment {seg} {va:#x}+{vs:#x}, section {sect}'); hit = True
            i += cl
    if not hit: print('   in no image segment')
