#!/usr/bin/env python3
"""
Milestone 1b: dyld shared cache code-signature page hashes.
Each cache file's header has codeSignatureOffset/Size at 0x28/0x30. The blob there is an embedded-signature
SuperBlob (magic 0xfade0cc0, big endian: length, count, then {type, offset} entries); every CodeDirectory
(magic 0xfade0c02) holds one hash per page of the file up to codeLimit. CodeDirectory fields (big endian):
magic, length, version, flags, hashOffset, identOffset, nSpecialSlots, nCodeSlots, codeLimit, hashSize(u8),
hashType(u8), platform(u8), pageSize(u8, log2), spare2, [v>=0x20300: scatterOffset, teamOffset, spare3,
codeLimit64].
  cs_rehash.py check  DIR BASENAME   recompute every page hash and compare with the stored ones
  cs_rehash.py write  DIR BASENAME   recompute and write the hashes (for the rewritten copy), then check
"""
import glob, hashlib, mmap, os, struct, sys

HASH = {1: ('sha1', 20), 2: ('sha256', 32), 3: ('sha256', 20), 4: ('sha384', 48)}


def cds(m, so, ss):
    magic, length, count = struct.unpack_from('>III', m, so)
    assert magic == 0xfade0cc0, hex(magic)
    for i in range(count):
        typ, off = struct.unpack_from('>II', m, so + 12 + 8 * i)
        if struct.unpack_from('>I', m, so + off)[0] == 0xfade0c02:
            yield typ, so + off


def process(path, write):
    fd = os.open(path, os.O_RDWR if write else os.O_RDONLY)
    size = os.fstat(fd).st_size
    m = mmap.mmap(fd, size, access=mmap.ACCESS_WRITE if write else mmap.ACCESS_READ)
    if m[:7] != b'dyld_v1':
        return None
    so, ss = struct.unpack_from('<QQ', m, 0x28)
    if not ss:
        return (path, 0, 0, 0)
    pages = bad = written = 0
    for typ, cd in cds(m, so, ss):
        (magic, length, version, flags, hoff, ioff, nspecial, ncode, climit, hsize, htype, plat,
         pshift) = struct.unpack_from('>IIIIIIIIIBBBB', m, cd)
        if version >= 0x20300:
            c64 = struct.unpack_from('>Q', m, cd + 0x38)[0]
            if c64:
                climit = c64
        algo, n = HASH[htype]
        assert n == hsize, (htype, hsize)
        psz = 1 << pshift if pshift else climit
        for k in range(ncode):
            start = k * psz
            end = min(start + psz, climit)
            h = hashlib.new(algo, m[start:end]).digest()[:n]
            slot = cd + hoff + k * n
            if m[slot:slot + n] != h:
                bad += 1
                if write:
                    m[slot:slot + n] = h
                    written += 1
            pages += 1
    if write:
        m.flush()
    m.close()
    os.close(fd)
    return (path, pages, bad, written)


def main():
    mode, d, base = sys.argv[1:4]
    files = [f for f in sorted(glob.glob(os.path.join(d, base + '*'))) if not f.endswith(('.atlas',))]
    tp = tb = tw = 0
    for f in files:
        r = process(f, mode == 'write')
        if not r:
            continue
        _, p, b, w = r
        tp += p
        tb += b
        tw += w
        if b:
            print(f'{os.path.basename(f):42s} pages {p:8d} mismatched {b:6d} rewritten {w:6d}')
    print(f'TOTAL {len(files)} files, {tp} page hashes, {tb} mismatched, {tw} rewritten')
    if mode == 'write':
        print('re-check:')
        tb2 = sum(process(f, False)[2] for f in files if process(f, False))
        print(f'mismatched after writing: {tb2}')


if __name__ == '__main__':
    main()
