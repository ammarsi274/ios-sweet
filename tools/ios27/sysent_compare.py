#!/usr/bin/env python3
"""
Compare the iOS 27 kernel's system call table with a public xnu source's syscalls.master.
struct sysent (bsd/sys/sysent.h): sy_call ptr(8) | sy_arg_munge ptr(8) | sy_return_type i32 | sy_narg i16 |
sy_arg_bytes u16 = 24 bytes. Pointers are chained-fixup encoded, so the table is found by its argument counts:
entries 1..6 = exit(1) fork(0) read(3) write(3) open(3) close(1).
  sysent_compare.py KERNEL.macho syscalls.master
"""
import re, struct, sys

k = open(sys.argv[1], 'rb').read()
master = open(sys.argv[2], encoding='utf-8', errors='replace').read()

src = {}
for line in master.splitlines():
    m = re.match(r'^(\d+)\s+\S+\s+\S+\s+\{\s*(.*?)\s*\}', line)
    if not m:
        continue
    n, proto = int(m.group(1)), m.group(2)
    pm = re.match(r'.*?(\w+)\((.*)\)', proto)
    if not pm:
        continue
    name, args = pm.group(1), pm.group(2).strip()
    nargs = 0 if args in ('', 'void') else args.count(',') + 1
    if n not in src or src[n][0] in ('nosys', 'enosys'):	# #if/#else: keep the real call over its stub
        src[n] = (name, nargs)

want = [1, 0, 3, 3, 3, 1]
hits = []
for off in range(0, len(k) - 24 * 8, 4):
    ok = True
    for i, w in enumerate(want, start=1):
        narg = struct.unpack_from('<h', k, off + i * 24 + 20)[0]
        if narg != w:
            ok = False
            break
    if ok and struct.unpack_from('<h', k, off + 20)[0] == 0:
        hits.append(off)
print('candidate sysent tables at file offsets:', [hex(h) for h in hits[:8]])
if not hits:
    sys.exit(1)
off = hits[0]
kern = []
for i in range(1000):
    rt, narg, ab = struct.unpack_from('<ihH', k, off + i * 24 + 16)
    if not (0 <= narg <= 10 and 0 <= rt <= 8 and ab <= 64):
        break
    kern.append((narg, ab, rt))
print(f'iOS 27 kernel: {len(kern)} sysent entries; xnu-12377 source: highest number {max(src)}, {len(src)} entries')
diff = [(i, src.get(i), kern[i][0]) for i in range(len(kern)) if i in src and src[i][1] != kern[i][0]]
print(f'argument-count differences at numbers present in both: {len(diff)}')
for i, s, kn in diff[:40]:
    print(f'  {i:4d} source {s[0]}({s[1]} args)  iOS 27 kernel {kn} args')
extra = [i for i in range(len(kern)) if i not in src]
print(f'numbers in the iOS 27 table with no source entry: {len(extra)} {extra[:40]}')
