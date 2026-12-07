#!/usr/bin/env python3
"""selcalls.py CACHE_DIR SYMS.pkl IMAGE REGEX [MAXFN]: the Objective-C selectors called (through objc_msgSend
selector stubs, `_objc_msgSend$sel` symbols, or adrp/ldr x1 selref + bl objc_msgSend) from every function of IMAGE
whose symbol matches REGEX. Prints selector -> number of calling functions, then the functions per selector (-v)."""
import glob, os, struct, sys, pickle, bisect, re
d, pk, img, rx = sys.argv[1], sys.argv[2], sys.argv[3], re.compile(sys.argv[4])
verbose = '-v' in sys.argv
base = 'dyld_shared_cache_arm64e'; maps = []
for p in sorted(glob.glob(os.path.join(d, base + '*'))):
    if p.endswith(('.symbols', '.atlas', '.map')): continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10); f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32)); maps.append((a, s, p, o))
fh = {}
def rd(addr, n):
    for a, s, p, o in maps:
        if a <= addr < a + s:
            f = fh.setdefault(p, open(p, 'rb')); f.seek(o + addr - a); return f.read(min(n, a + s - addr))
D = pickle.load(open(pk, 'rb')); ims = sorted(D['names'].items()); starts = [a for a, n in ims]
sy = D['syms']; sk = [x[0] for x in sy]
def name(v):
    j = bisect.bisect_right(sk, v) - 1
    return sy[j][1] if j >= 0 and sy[j][0] == v else None
NUL = bytes(1)
def cstr(a):
    b = rd(a, 256)
    if not b or NUL not in b: return None
    t = b[:b.index(NUL)]
    return t.decode() if t and all(32 <= c < 127 for c in t) else None
def ptr(v): return 0x180000000 + (v & 0x3ffffffff)
def adrp_page(pc, ins):
    imm = ((ins >> 29) & 3) | (((ins >> 5) & 0x7ffff) << 2)
    if imm & (1 << 20): imm -= 1 << 21
    return (pc & ~0xfff) + (imm << 12)
cache = {}
def stub_sel(t):
    """selector of a selector stub at t: adrp x1; add x1 (string) | ldr x1 (selref)."""
    if t in cache: return cache[t]
    r = None
    n = name(t)
    if n and n.startswith('_objc_msgSend$'): r = n[len('_objc_msgSend$'):]
    else:
        b = rd(t, 8)
        if b and len(b) == 8:
            i0, i1 = struct.unpack('<II', b)
            if i0 & 0x9f00001f == 0x90000001:
                pg = adrp_page(t, i0)
                if i1 & 0xffc003ff == 0x91000021:
                    r = cstr(pg + ((i1 >> 10) & 0xfff))
                elif i1 & 0xffc003ff == 0xf9400021:
                    v = rd(pg + ((i1 >> 10) & 0xfff) * 8, 8)
                    if v: r = cstr(ptr(struct.unpack('<Q', v)[0]))
    cache[t] = r
    return r
img_base = dict((n, a) for a, n in ims)[img]
j = starts.index(img_base); img_end = starts[j + 1] if j + 1 < len(starts) else img_base + 0x4000000
fns = [(a, n) for a, n in sy if img_base <= a < img_end and rx.search(n)]
fns.sort()
allfn = sorted(set(a for a, n in sy if img_base <= a < img_end))
used = {}
for a, n in fns:
    k = bisect.bisect_right(allfn, a)
    end = allfn[k] if k < len(allfn) else a + 0x2000
    end = min(end, a + 0x10000)
    b = rd(a, end - a) or b''
    w = struct.unpack(f'<{len(b) // 4}I', b[:len(b) // 4 * 4])
    for i, ins in enumerate(w):
        if ins & 0xfc000000 == 0x94000000:            # bl
            off = ins & 0x3ffffff
            if off & (1 << 25): off -= 1 << 26
            t = a + i * 4 + off * 4
            s = stub_sel(t)
            if s: used.setdefault(s, set()).add(n)
for s in sorted(used, key=lambda s: (-len(used[s]), s)):
    print(f'{len(used[s]):4d}  {s}')
    if verbose:
        for n in sorted(used[s])[:6]: print('        ', n)
print(f'# {len(fns)} functions, {len(used)} selectors', file=sys.stderr)
