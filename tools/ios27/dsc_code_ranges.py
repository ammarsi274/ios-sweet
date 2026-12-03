#!/usr/bin/env python3
"""
List every image's code sections in a dyld shared cache, as "file offset size image" lines, for insn_census.c.
Code = any section with S_ATTR_PURE_INSTRUCTIONS (0x80000000) or S_ATTR_SOME_INSTRUCTIONS (0x400), in any
segment (iOS 27 boot #7: libsystem_platform's __TEXT,__resolver_help holds `braaz x16`; the first version of this
tool listed only __text/__auth_stubs/__stubs by name and missed it). --extra: only the sections the old
name list missed. Our own parser of the documented cache/Mach-O layout:
dyld_cache_header mappingOffset/Count at 0x10/0x14 (32-byte entries: addr, size, fileOffset, maxProt, initProt),
images at 0x1c0/0x1c4 (imagesOffset/Count, 32-byte entries: address, modTime, inode, pathFileOffset, pad), falling
back to 0x18/0x1c in older caches. Subcache files carry their own mapping tables.
  dsc_code_ranges.py CACHE_DIR BASENAME [--extra] > ranges.txt
"""
import glob, os, struct, sys

d, base = sys.argv[1], sys.argv[2]
extra = '--extra' in sys.argv[3:]
OLD = (b'__text', b'__auth_stubs', b'__stubs')
files = [f for f in sorted(glob.glob(os.path.join(d, base + '*')))
         if not f.endswith(('.symbols', '.atlas', '.map')) and '.dyldlinkedit' not in f]
maps = []   # (addr, size, path, fileoff)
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
maps.sort()


def where(addr):
    for a, s, p, o in maps:
        if a <= addr < a + s:
            return p, o + addr - a
    return None, None


fhs = {}


def read(addr, n):
    p, o = where(addr)
    if p is None:
        return None
    f = fhs.get(p) or open(p, 'rb')
    fhs[p] = f
    f.seek(o)
    return f.read(n)


main = os.path.join(d, base)
h = open(main, 'rb').read(0x400)
io, ic = struct.unpack_from('<II', h, 0x1c0)
if ic == 0:
    io, ic = struct.unpack_from('<II', h, 0x18)
with open(main, 'rb') as fh:
    fh.seek(io)
    imgs = [struct.unpack('<QQQII', fh.read(32)) for _ in range(ic)]
    names = []
    for a, mt, ino, po, _ in imgs:
        fh.seek(po)
        names.append(fh.read(512).split(b'\0')[0].decode(errors='replace'))
total = 0
for (a, *_), name in zip(imgs, names):
    mh = read(a, 32)
    if not mh or struct.unpack_from('<I', mh, 0)[0] != 0xfeedfacf:
        continue
    ncmds, sz = struct.unpack_from('<II', mh, 16)
    lc = read(a + 32, sz)
    i = 0
    for _ in range(ncmds):
        cmd, cl = struct.unpack_from('<II', lc, i)
        if cmd == 0x19:
            ns = struct.unpack_from('<I', lc, i + 64)[0]
            for k in range(ns):
                b = i + 72 + k * 80
                sn = lc[b:b + 16].rstrip(b'\0')
                seg = lc[b + 16:b + 32].rstrip(b'\0')
                flags = struct.unpack_from('<I', lc, b + 64)[0]
                old = seg == b'__TEXT' and sn in OLD
                if flags & 0x80000400 and not (extra and old):
                    sa, ss = struct.unpack_from('<QQ', lc, b + 32)
                    p, o = where(sa)
                    if p:
                        print(p, o, ss, name, (seg + b',' + sn).decode())
                        total += ss
        i += cl
print(f'# {len(names)} images, {total} bytes of code', file=sys.stderr)
