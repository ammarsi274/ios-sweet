#!/usr/bin/env python3
"""kread.py SYMBOL [SIZE]: initial value of a kernel data symbol in the CI kernel (k12377-run9), from the file."""
import struct, sys
K = '/mnt/f/Nokia-HackiOs/ci-cc/k12377-run9/kernel.development.drg'
syms = {l.split()[-1]: int(l.split()[0], 16) for l in open('/root/k9.syms') if len(l.split()) == 3}
name = sys.argv[1]; size = int(sys.argv[2]) if len(sys.argv) > 2 else 4
va = syms['_' + name] if '_' + name in syms else syms[name]
d = open(K, 'rb').read()
ncmds = struct.unpack_from('<I', d, 16)[0]; off = 32
for _ in range(ncmds):
    cmd, sz = struct.unpack_from('<2I', d, off)
    if cmd == 0x19:
        seg = d[off + 8:off + 24].split(b'\0')[0].decode()
        vmaddr, vmsize, fileoff, filesize = struct.unpack_from('<4Q', d, off + 24)
        if vmaddr <= va < vmaddr + vmsize:
            if va - vmaddr >= filesize:
                print(f'{name} @ {va:#x} in {seg} zero-fill -> 0'); break
            b = d[fileoff + va - vmaddr:fileoff + va - vmaddr + size]
            print(f'{name} @ {va:#x} ({seg}): {b.hex()} = {int.from_bytes(b, "little")}'); break
    off += sz
