#!/usr/bin/env python3
"""dsc_dis.py CACHE_DIR BASENAME IMAGE_SUFFIX START_OFF END_OFF: disassemble IMAGE+START..IMAGE+END (unslid cache)."""
import glob, os, struct, subprocess, sys, tempfile
d, base, suf, s0, s1 = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4], 0), int(sys.argv[5], 0)
maps = []
for p in sorted(glob.glob(os.path.join(d, base + '*'))):
    if p.endswith(('.symbols', '.atlas', '.map')): continue
    h = open(p, 'rb').read(0x400)
    if not h.startswith(b'dyld_v1'): continue
    mo, mc = struct.unpack_from('<II', h, 0x10); f = open(p, 'rb'); f.seek(mo)
    for _ in range(mc):
        a, s, o, mp, ip = struct.unpack('<QQQII', f.read(32)); maps.append((a, s, p, o))
main = os.path.join(d, base); h = open(main, 'rb').read(0x400)
io, ic = struct.unpack_from('<II', h, 0x1c0); f = open(main, 'rb'); f.seek(io)
imgs = [struct.unpack('<QQQII', f.read(32)) for _ in range(ic)]
for a, mt, ino, po, _ in imgs:
    f.seek(po); n = f.read(512).split(b'\0')[0].decode()
    if n.endswith(suf):
        break
else:
    sys.exit('no image ' + suf)
A = a + s0
for ma, ms, p, o in maps:
    if ma <= A < ma + ms:
        data = open(p, 'rb'); data.seek(o + A - ma); blob = data.read(s1 - s0); break
t = tempfile.mkdtemp()
open(f'{t}/b.bin', 'wb').write(blob)
subprocess.run(['llvm-objcopy-21', '-I', 'binary', '-O', 'elf64-littleaarch64', f'{t}/b.bin', f'{t}/b.o'], check=True)
out = subprocess.run(['llvm-objdump-21', '-D', '-j', '.data', '--mattr=+all', '--no-show-raw-insn', f'{t}/b.o'], capture_output=True, text=True).stdout
for line in out.splitlines():
    q = line.strip().split(':', 1)
    if len(q) == 2 and all(c in '0123456789abcdef' for c in q[0]) and q[0]:
        print(f'{n.split("/")[-1]}+{s0 + int(q[0], 16):#x}:{q[1]}')
