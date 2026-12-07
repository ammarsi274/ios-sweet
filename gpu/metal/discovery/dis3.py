#!/usr/bin/env python3
"""dis3.py CACHE_DIR SYMS.pkl IMAGE START END: dis2.py plus adrp+add/ldr operands shown as C string,
CFString (@'...') or pointer-to-string such as a selref (*'...'). START/END are offsets from the image base."""
import glob, os, struct, subprocess, sys, tempfile, re, pickle, bisect
d, pk, img, s0, s1 = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4], 0), int(sys.argv[5], 0)
base = 'dyld_shared_cache_arm64e'; maps = []
for p in sorted(glob.glob(os.path.join(d, base + '*'))):
    if p.endswith(('.symbols', '.atlas', '.map')): continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10); f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32)); maps.append((a, s, p, o))
def rd(addr, n):
    for a, s, p, o in maps:
        if a <= addr < a + s:
            f = open(p, 'rb'); f.seek(o + addr - a); return f.read(n)
D = pickle.load(open(pk, 'rb')); ims = sorted(D['names'].items()); rev = {n: a for a, n in ims}; rev['abs'] = 0
sy = D['syms']; sk = [x[0] for x in sy]
def name(v):
    j = bisect.bisect_right(sk, v) - 1
    return f'{sy[j][1]}+{v - sy[j][0]:#x}' if j >= 0 else hex(v)
def ptr(v):   # cache pointer (slide info v5): low 34 bits = offset from 0x180000000
    return 0x180000000 + (v & 0x3ffffffff)
def stub(t):
    b = rd(t, 12)
    if not b: return None
    i0, i1, i2 = struct.unpack('<III', b)
    if i0 & 0x9f000000 == 0x90000000:               # adrp
        imm = ((i0 >> 29) & 3) | (((i0 >> 5) & 0x7ffff) << 2)
        if imm & (1 << 20): imm -= 1 << 21
        pg = (t & ~0xfff) + (imm << 12)
        if i1 & 0xffc00000 == 0xf9400000:            # ldr x, [x, #imm]
            g = pg + ((i1 >> 10) & 0xfff) * 8
            return 'stub->' + name(ptr(struct.unpack('<Q', rd(g, 8))[0]))
        if i1 & 0xff800000 == 0x91000000:            # add
            g = pg + ((i1 >> 10) & 0xfff)
            if i2 == 0xd61f0200: return 'island->' + name(g)
            if i2 & 0xffc00000 == 0xf9400000:
                g2 = g + ((i2 >> 10) & 0xfff) * 8
                return 'stub->' + name(ptr(struct.unpack('<Q', rd(g2, 8))[0]))
    return None
NUL = bytes(1)
def cstr_at(a):
    b = rd(a, 200)
    if not b or NUL not in b: return None
    t = b[:b.index(NUL)]
    if len(t) >= 2 and all(32 <= c < 127 for c in t): return t.decode()
    return None
def describe(a):
    c = cstr_at(a)
    if c: return repr(c)
    b = rd(a, 32)
    if b and len(b) == 32:
        isa, fl, p, n = struct.unpack('<QQQQ', b)
        if 0 < n < 400 and (fl & 0xffffffff) in (0x7c8, 0x7d0, 0x7c0):   # __cfstring constant
            c = cstr_at(ptr(p))
            if c: return '@' + repr(c)
        c = cstr_at(ptr(isa))                                           # selref or other pointer to a string
        if c: return '*' + repr(c)
    return None
A = rev[img] + s0; blob = rd(A, s1 - s0)
t = tempfile.mkdtemp(); open(f'{t}/b.bin', 'wb').write(blob)
subprocess.run(['llvm-objcopy-21', '-I', 'binary', '-O', 'elf64-littleaarch64', f'--change-section-address=.data={A:#x}', f'{t}/b.bin', f'{t}/b.o'], check=True)
out = subprocess.run(['llvm-objdump-21', '-d', '-D', '-j', '.data', '--mattr=+all', '--no-show-raw-insn', f'{t}/b.o'], capture_output=True, text=True).stdout
regs = {}
for line in out.splitlines():
    q = line.strip().split(':', 1)
    if len(q) != 2 or not q[0] or any(c not in '0123456789abcdef' for c in q[0]): continue
    va = int(q[0], 16); ins = re.sub(r'\s*<[^>]*>', '', q[1]).strip()
    m = re.match(r'(bl|b)\s+0x([0-9a-f]+)$', ins)
    extra = ''
    if m:
        tv = int(m.group(2), 16); n = name(tv); s = stub(tv)
        if not s:                                    # objc_msgSend selector stub: adrp x1; add/ldr x1
            b = rd(tv, 8)
            if b and len(b) == 8:
                i0, i1 = struct.unpack('<II', b)
                if i0 & 0x9f00001f == 0x90000001:
                    imm = ((i0 >> 29) & 3) | (((i0 >> 5) & 0x7ffff) << 2)
                    if imm & (1 << 20): imm -= 1 << 21
                    pg = (tv & ~0xfff) + (imm << 12)
                    sel = None
                    if i1 & 0xffc003ff == 0x91000021: sel = cstr_at(pg + ((i1 >> 10) & 0xfff))
                    elif i1 & 0xffc003ff == 0xf9400021:
                        v = rd(pg + ((i1 >> 10) & 0xfff) * 8, 8)
                        if v: sel = cstr_at(ptr(struct.unpack('<Q', v)[0]))
                    if sel: s = '[' + sel + ']'
        extra = f'   ; {n}' + (f' {s}' if s else '')
    m2 = re.match(r'adrp\s+(x\d+), 0x([0-9a-f]+)', ins)
    if m2: regs[m2.group(1)] = int(m2.group(2), 16)
    m3 = re.match(r'(add|ldr)\s+(x\d+), \[?(x\d+)(?:, #(0x[0-9a-f]+|\d+))?', ins)
    if m3 and m3.group(3) in regs:
        a = regs[m3.group(3)] + (int(m3.group(4), 0) if m3.group(4) else 0)
        dsc = describe(a)
        if dsc: extra = f'   ; {dsc}'
    print(f'{img}+{va - rev[img]:#x}: {ins}{extra}')
