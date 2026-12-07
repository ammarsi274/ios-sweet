#!/usr/bin/env python3
"""bitwin.py CACHE_DIR SITES.txt N: for each 'at 0x...' load site in SITES.txt (fieldscan.py output), disassemble the
next N instructions in one llvm-objdump call and print those that test or extract bits of the loaded register
(tbz/tbnz/and/ands/tst/ubfx/lsr), plus the register's next store."""
import glob, os, struct, sys, subprocess, tempfile, re
d, sites, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
maps = []
for p in sorted(glob.glob(os.path.join(d, 'dyld_shared_cache_arm64e*'))):
    if p.endswith(('.symbols', '.atlas', '.map')): continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10); f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32)); maps.append((a, s, p, o))
def rd(addr, k):
    for a, s, p, o in maps:
        if a <= addr < a + s:
            f = open(p, 'rb'); f.seek(o + addr - a); return f.read(k)
t = tempfile.mkdtemp()
for line in open(sites):
    m = re.search(r'^ldr (w\d+), .* at (0x[0-9a-f]+)  in (.*)$', line.strip())
    if not m: continue
    reg, a, fn = m.group(1), int(m.group(2), 16), m.group(3)
    open(f'{t}/b.bin', 'wb').write(rd(a, 4 * n))
    subprocess.run(['llvm-objcopy-21', '-I', 'binary', '-O', 'elf64-littleaarch64', f'--change-section-address=.data={a:#x}',
                    f'{t}/b.bin', f'{t}/b.o'], check=True)
    out = subprocess.run(['llvm-objdump-21', '-d', '-D', '-j', '.data', '--no-show-raw-insn', f'{t}/b.o'],
                         capture_output=True, text=True).stdout
    xr = 'x' + reg[1:]
    hits = []
    for l in out.splitlines():
        q = l.strip().split(':', 1)
        if len(q) != 2 or not re.fullmatch(r'[0-9a-f]+', q[0]): continue
        ins = re.sub(r'\s*<[^>]*>', '', q[1]).strip()
        if re.match(rf'(tbn?z|ands?|tst|ubfx|lsr|sbfx)\s+.*\b({reg}|{xr})\b', ins) or re.match(rf'str\s+{reg},', ins):
            hits.append(ins)
    print(f'{a:#x} {fn[:70]}: ' + ' | '.join(hits[:4]))
