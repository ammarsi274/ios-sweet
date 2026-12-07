#!/usr/bin/env python3
"""strimg.py CACHE_DIR SYMS.pkl STRING...: which cache images hold each exact C string (NUL-terminated)."""
import glob, os, struct, sys, pickle, bisect
d, pk = sys.argv[1], sys.argv[2]
base = 'dyld_shared_cache_arm64e'
D = pickle.load(open(pk, 'rb')); ims = sorted(D['names'].items()); starts = [a for a, n in ims]
for want in sys.argv[3:]:
    needle = want.encode() + bytes(1)
    hits = {}
    for p in sorted(glob.glob(os.path.join(d, base + '*'))):
        if p.endswith(('.symbols', '.atlas', '.map')): continue
        h = open(p, 'rb').read(0x400)
        if not h.startswith(b'dyld_v1'): continue
        mo, mc = struct.unpack_from('<II', h, 0x10); f = open(p, 'rb'); f.seek(mo)
        maps = [struct.unpack('<QQQII', f.read(32)) for _ in range(mc)]
        data = open(p, 'rb').read()
        i = data.find(needle)
        while i >= 0:
            if i == 0 or data[i - 1] == 0:             # a whole string, not a suffix
                for a, s, o, mp, ip in maps:
                    if o <= i < o + s:
                        va = a + i - o
                        j = bisect.bisect_right(starts, va) - 1
                        hits.setdefault(ims[j][1] if j >= 0 else '?', []).append(hex(va))
            i = data.find(needle, i + 1)
    print(want, "->", {k: (len(v) if len(v) > 3 else v) for k, v in sorted(hits.items())})
