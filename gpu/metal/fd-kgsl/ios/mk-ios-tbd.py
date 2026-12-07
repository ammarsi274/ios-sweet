# mk-ios-tbd.py OUTDIR: link stubs (.tbd v4) for the iOS 27 dylibs the Mesa iOS build links against,
# listing the names their export tries carry in the phone's dyld cache (/root/dsc27r), following
# LC_REEXPORT_DYLIB (libSystem re-exports the libsystem_* dylibs, libc++ re-exports libc++abi).
# Names only; nothing of Apple's is copied. Output stays out of git.
import sys, struct, os
exec(open('/mnt/f/Nokia-HackiOs/scratch/sym/dis2.py').read().split("A = rev[img]")[0].replace(
 "d, pk, img, s0, s1 = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4], 0), int(sys.argv[5], 0)",
 "d, pk = '/root/dsc27r', '/root/dsc27r-syms.pkl'"))
outdir = sys.argv[1]

def uleb(b, i):
    r = sh = 0
    while True:
        x = b[i]; i += 1; r |= (x & 0x7f) << sh; sh += 7
        if x < 0x80: return r, i

def image(img):
    """(exported names, re-exported dylib basenames, install name) of one cache image (name or base)"""
    base = img if isinstance(img, int) else rev[img]; hd = rd(base, 0x8000)
    nc, = struct.unpack_from('<I', hd, 16); o = 32; le = trie = None; reexp = []; idn = None
    for _ in range(nc):
        c, s = struct.unpack_from('<II', hd, o)
        if c == 0x19 and hd[o+8:o+24].rstrip(b'\0') == b'__LINKEDIT': le = struct.unpack_from('<QQQQ', hd, o + 24)
        if c == 0x80000033: trie = struct.unpack_from('<II', hd, o + 8)
        if c in (0x22, 0x80000022): trie = struct.unpack_from('<II', hd, o + 40)
        if c == 0xd:		# LC_ID_DYLIB
            so, = struct.unpack_from('<I', hd, o + 8)
            idn = hd[o + so:o + s].split(b'\0')[0].decode()
        if c == 0x8000001f:	# LC_REEXPORT_DYLIB
            so, = struct.unpack_from('<I', hd, o + 8)
            reexp.append(os.path.basename(hd[o + so:o + s].split(b'\0')[0].decode()))
        o += s
    names = []
    if trie and trie[1]:
        va, vs, fo, fs = le; t = rd(va + trie[0] - fo, trie[1])
        stack = [(0, '')]
        while stack:
            n, pre = stack.pop()
            sz, i = uleb(t, n)
            if sz: names.append(pre)	# regular, re-exported (flag 8) and stub-and-resolver entries
            i += sz; cnt = t[i]; i += 1
            for _ in range(cnt):
                e = t.index(b'\0', i); s = t[i:e].decode(); i = e + 1
                ch, i = uleb(t, i); stack.append((ch, pre + s))
    return names, reexp, idn

def collect(img, seen):
    if img in seen or (not isinstance(img, int) and img not in rev):
        if img not in seen: print('  (not in cache index:', img, ')')
        return set()
    seen.add(img)
    names, reexp, _ = image(img)
    out = set(names)
    for r in reexp: out |= collect(r, seen)
    return out

os.makedirs(outdir, exist_ok=True)
# the index has two images named IOKit (0x18f578000, 0x2473b7000); the framework is checked by its
# LC_ID_DYLIB below
for img, fn in [('libSystem.B.dylib', 'libSystem.tbd'), ('libc++.1.dylib', 'libc++.tbd'),
                ('libz.1.dylib', 'libz.tbd'), (0x18f578000, 'IOKit.tbd'), ('IOSurface', 'IOSurface.tbd'),
                ('CoreFoundation', 'CoreFoundation.tbd')]:
    install = image(img)[2]
    seen = set(); syms = sorted(collect(img, seen))
    syms = [s for s in syms if not s.startswith('_OBJC_')]
    with open(os.path.join(outdir, fn), 'w') as f:
        f.write("--- !tapi-tbd\ntbd-version: 4\ntargets: [ arm64-ios ]\n")
        f.write(f"install-name: '{install}'\nexports:\n  - targets: [ arm64-ios ]\n    symbols: [ ")
        f.write(", ".join("'" + s + "'" for s in syms))
        f.write(" ]\n...\n")
    with open(os.path.join(outdir, fn + '.names'), 'w') as f: f.write('\n'.join(syms) + '\n')
    print(fn, install, len(syms), 'names from', len(seen), 'images:', ' '.join(sorted(str(x) for x in seen)))
