#!/usr/bin/env python3
"""dsc_orphan_code.py CACHE_DIR BASENAME CODE_RANGES > orphan.txt
Executable cache mappings (initProt & VM_PROT_EXECUTE) minus every listed image code section (CODE_RANGES from
dsc_code_ranges.py, all-attributes mode): the executable bytes no image owns (e.g. stub islands between images;
iOS 27 boot #7 emulation: `braa x16, x17` at .43+0x6629c, in no image). Output lines: "file offset size ORPHAN".
Header bytes of each file (before its first code) are excluded when they are not executable."""
import glob, os, struct, sys
d, base, rpath = sys.argv[1], sys.argv[2], sys.argv[3]
cov = {}
for line in open(rpath):
    p = line.split()
    cov.setdefault(p[0], []).append((int(p[1]), int(p[1]) + int(p[2])))
tot = 0
for p in sorted(glob.glob(os.path.join(d, base + '*'))):
    if p.endswith(('.symbols', '.atlas', '.map')): continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10)
    f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32))
        if not ip & 4: continue
        cur = o
        for cs, ce in sorted(x for x in cov.get(p, []) if x[1] > o and x[0] < o + s) + [(o + s, o + s)]:
            if cs > cur:
                print(p, cur, cs - cur, 'ORPHAN'); tot += cs - cur
            cur = max(cur, ce)
print(f'# {tot} executable bytes outside image code sections', file=sys.stderr)
