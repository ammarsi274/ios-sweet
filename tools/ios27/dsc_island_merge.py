#!/usr/bin/env python3
"""
Milestone 3 (no-kernel islands): put the LSE stub islands (lse.islands from lse_island.c) INTO the cache.
Every island starts exactly where the only (r-x) mapping of a small sub-file ends, and that mapping's file data
ends where the code signature starts. So the island is appended to that mapping: insert its bytes at the
signature offset, grow mapping[0].size in both header arrays (dyld_cache_mapping_info @0x10, and
dyld_cache_mapping_and_slide_info @0x138), move codeSignatureOffset (0x28), and rebuild the signature: the
CodeDirectory gets one more page slot per 16 KiB (codeLimit, nCodeSlots, length), every page hash is recomputed,
the SuperBlob offsets follow, the signature area keeps its size. dyld then maps the islands as ordinary signed
r-x file pages at vmaddr + slide (same slide as the cache): no kernel support needed.
  dsc_island_merge.py CACHE_DIR BASENAME ISLANDS        (edits CACHE_DIR in place; checks everything after)
"""
import glob, hashlib, os, struct, sys

d, base, isl = sys.argv[1:4]
files = [p for p in sorted(glob.glob(os.path.join(d, base + '*')))
         if not p.endswith(('.symbols', '.atlas', '.map')) and 'dyldlinkedit' not in p]


def header_maps(b):
    mo, mc = struct.unpack_from('<II', b, 0x10)
    return mo, mc, [struct.unpack_from('<QQQII', b, mo + 32 * i) for i in range(mc)]


islands = []
b = open(isl, 'rb').read()
assert b[:8] == b'DRGISL1\0'
o = 12
for _ in range(struct.unpack_from('<I', b, 8)[0]):
    va, sz = struct.unpack_from('<QQ', b, o)
    islands.append((va, b[o + 16:o + 16 + sz]))
    o += 16 + sz

all_maps = []
for p in files:
    h = open(p, 'rb').read(0x1000)
    if h.startswith(b'dyld_v1'):
        all_maps += [(a, s, p) for a, s, _, _, _ in header_maps(h)[2]]
all_maps.sort()

for va, data in islands:
    host = [p for a, s, p in all_maps if a + s == va]
    assert len(host) == 1, hex(va)
    p = host[0]
    nxt = min(a for a, s, q in all_maps if a >= va)
    assert va + len(data) <= nxt, f'island 0x{va:x} overlaps the next mapping at 0x{nxt:x}'
    f = bytearray(open(p, 'rb').read())
    mo, mc, maps = header_maps(f)
    assert mc == 1, (p, mc)
    a, s, fo, mp, ip = maps[0]
    assert a + s == va and fo == 0 and ip == 5 and mp == 5, (p, maps)
    so, ss = struct.unpack_from('<QQ', f, 0x28)
    assert so == fo + s, (p, hex(so), hex(fo + s))
    sm_off, sm_cnt = struct.unpack_from('<II', f, 0x138)
    assert sm_cnt == 1
    sa, sz_, sfo = struct.unpack_from('<QQQ', f, sm_off)
    assert (sa, sz_, sfo) == (a, s, fo)
    assert len(data) % 0x4000 == 0
    sig = bytes(f[so:so + ss])
    body = f[:so] + bytearray(data)
    n = len(data)
    struct.pack_into('<Q', body, mo + 8, s + n)            # mapping_info.size
    struct.pack_into('<Q', body, sm_off + 8, s + n)        # mapping_and_slide_info.size
    struct.pack_into('<Q', body, 0x28, so + n)             # codeSignatureOffset

    # rebuild the SuperBlob with a grown CodeDirectory
    magic, length, count = struct.unpack_from('>III', sig, 0)
    assert magic == 0xfade0cc0
    blobs = []
    for i in range(count):
        typ, off = struct.unpack_from('>II', sig, 12 + 8 * i)
        bl = struct.unpack_from('>I', sig, off + 4)[0]
        blobs.append([typ, bytearray(sig[off:off + bl])])
    climit = so + n
    for blob in blobs:
        cd = blob[1]
        if struct.unpack_from('>I', cd, 0)[0] != 0xfade0c02:
            continue
        (cm, clen, ver, flags, hoff, ioff, nsp, nc, lim, hs, ht, plat, ps) = struct.unpack_from('>IIIIIIIIIBBBB', cd, 0)
        assert ht == 2 and hs == 32 and ps == 14 and hoff + nc * hs == clen and lim == so, (p, ht, hs, ps)
        if ver >= 0x20300:
            assert struct.unpack_from('>Q', cd, 0x38)[0] in (0, lim)
            if struct.unpack_from('>Q', cd, 0x38)[0]:
                struct.pack_into('>Q', cd, 0x38, climit)
        nc2 = (climit + 0x3fff) // 0x4000
        hashes = b''.join(hashlib.sha256(bytes(body[k * 0x4000:min((k + 1) * 0x4000, climit)])).digest()
                          for k in range(nc2))
        cd = cd[:hoff] + bytearray(hashes)
        struct.pack_into('>I', cd, 4, len(cd))
        struct.pack_into('>I', cd, 28, nc2)
        struct.pack_into('>I', cd, 32, climit)
        blob[1] = cd
    out = bytearray(struct.pack('>III', 0xfade0cc0, 0, count))
    off = 12 + 8 * count
    idx = b''
    for typ, bl in blobs:
        idx += struct.pack('>II', typ, off)
        off += len(bl)
    out += idx
    for _, bl in blobs:
        out += bl
    struct.pack_into('>I', out, 4, len(out))
    assert len(out) <= ss, (p, len(out), ss)
    body += out + bytes(ss - len(out))
    open(p, 'wb').write(body)
    print(f'{os.path.basename(p)}: mapping 0x{a:x}+0x{s:x} -> +0x{s + n:x} (island 0x{va:x}, {n} B), '
          f'signature @0x{so + n:x}, {nc2} page hashes, superblob {len(out)} B')

# checks: every island readable through the new mappings, byte-exact
for va, data in islands:
    ok = False
    for p in files:
        h = open(p, 'rb').read(0x1000)
        if not h.startswith(b'dyld_v1'):
            continue
        for a, s, fo, mp, ip in header_maps(h)[2]:
            if a <= va and va + len(data) <= a + s:
                with open(p, 'rb') as fh:
                    fh.seek(fo + va - a)
                    ok = fh.read(len(data)) == data
    print(f'check island 0x{va:x}: {"mapped, bytes identical" if ok else "NOT FOUND"}')
    assert ok
