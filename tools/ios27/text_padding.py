#!/usr/bin/env python3
"""
Free space for stub islands: for named images in a dyld shared cache, the bytes between the end of the last
section in __TEXT and the end of the __TEXT segment (page padding), and whether those bytes are all zero.
  text_padding.py CACHE_DIR BASENAME IMAGE...
"""
import glob, os, struct, sys

d, base, want = sys.argv[1], sys.argv[2], set(sys.argv[3:])
files = [f for f in sorted(glob.glob(os.path.join(d, base + '*')))
         if not f.endswith(('.symbols', '.atlas', '.map')) and '.dyldlinkedit' not in f]
maps = []
for p in files:
    with open(p, 'rb') as fh:
        h = fh.read(0x400)
        if not h.startswith(b'dyld_v1'):
            continue
        mo, mc = struct.unpack_from('<II', h, 0x10)
        fh.seek(mo)
        for _ in range(mc):
            a, s, o, mp, ip = struct.unpack('<QQQII', fh.read(32))
            maps.append((a, s, p, o))
fhs = {}


def read(addr, n):
    for a, s, p, o in maps:
        if a <= addr < a + s:
            f = fhs.get(p) or open(p, 'rb')
            fhs[p] = f
            f.seek(o + addr - a)
            return f.read(n)
    return None


main = os.path.join(d, base)
h = open(main, 'rb').read(0x400)
io, ic = struct.unpack_from('<II', h, 0x1c0)
if ic == 0:
    io, ic = struct.unpack_from('<II', h, 0x18)
total = 0
with open(main, 'rb') as fh:
    fh.seek(io)
    imgs = [struct.unpack('<QQQII', fh.read(32)) for _ in range(ic)]
    for a, mt, ino, po, _ in imgs:
        fh.seek(po)
        name = fh.read(512).split(b'\0')[0].decode(errors='replace')
        bn = name.rsplit('/', 1)[-1]
        if bn not in want:
            continue
        mh = read(a, 32)
        ncmds, sz = struct.unpack_from('<II', mh, 16)
        lc = read(a + 32, sz)
        i = 0
        for _ in range(ncmds):
            cmd, cl = struct.unpack_from('<II', lc, i)
            if cmd == 0x19 and lc[i + 8:i + 24].rstrip(b'\0') == b'__TEXT':
                vm, vs = struct.unpack_from('<QQ', lc, i + 24)
                ns = struct.unpack_from('<I', lc, i + 64)[0]
                end = vm
                for k in range(ns):
                    b = i + 72 + k * 80
                    sa, ss = struct.unpack_from('<QQ', lc, b + 32)
                    end = max(end, sa + ss)
                pad = vm + vs - end
                blob = read(end, pad) if pad > 0 else b''
                zero = blob.count(0) == len(blob)
                print(f'{bn:28s} __TEXT {vs:>10d}  padding {pad:>7d} bytes  zero {zero}')
                total += pad if zero else 0
            i += cl
print(f'total zero padding in these images: {total} bytes')
