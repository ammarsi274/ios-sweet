#!/usr/bin/env python3
"""macho-tag-arm64e.py FILE: mark a thin arm64 Mach-O (plain ARMv8.0 code, ad-hoc signed) as arm64e
(cpusubtype 0x80000002) and re-hash its CodeDirectory page slots, in place.

Why (proved in iOS 27's own /usr/lib/dyld, 2026-12-07; drg/GPU-METAL-ROUTES.md phase 6):
- ProcessConfig::Process::getMainArchs: an arm64e main executable is "keys off" only with the apple string
  ptrauth_disabled=1, which our non-PAC kernel never passes (kern_exec.c adds it under ptrauth_calls only).
- GradedArchitectures::loadableFrom(arm64e, keysOff=0) = {arm64e (0x0100000c, 0x80000002)}: every arm64e process
  (backboardd, SpringBoard, PosterBoard...) refuses a plain arm64 image. With this subtype it is accepted.
- The other two arm64e branches in dyld: applyFixupsGeneric's is behind hasOpcodeFixups (our images use chained
  fixups, checked here); findAndRunAllInitializers' only skips classic terminators (__mod_term_func, checked here).
  Chained fixups are applied by pointer_format (DYLD_CHAINED_PTR_64 here), not by architecture; the kernel's
  vm_dyld_pager handles DYLD_CHAINED_PTR_64 without PAC.
The code stays plain ARMv8.0 (no PAC instructions): nothing for tools/ios27/macho_rewrite.c to do.
"""
import hashlib, struct, sys

CPU_ARM64, SUB_ALL, SUB_ARM64E = 0x0100000c, 0, 0x80000002
LC_SEGMENT_64, LC_CODE_SIGNATURE, LC_DYLD_INFO, LC_DYLD_INFO_ONLY, LC_DYLD_CHAINED_FIXUPS = \
    0x19, 0x1d, 0x22, 0x80000022, 0x80000034


def die(msg):
    sys.exit(f'macho-tag-arm64e: {msg}')


path = sys.argv[1]
b = bytearray(open(path, 'rb').read())
magic, cpu, sub, ftype, ncmds, sizeofcmds = struct.unpack_from('<IiIIII', b, 0)
if magic != 0xfeedfacf or cpu != CPU_ARM64:
    die('not a thin 64-bit arm64 Mach-O')
if sub == SUB_ARM64E:
    die('already arm64e')
if sub != SUB_ALL:
    die(f'cpusubtype {sub:#x}, expected ARM64_ALL')
off, cs, chained, opcodes, term = 32, None, False, False, False
for _ in range(ncmds):
    cmd, size = struct.unpack_from('<II', b, off)
    if cmd == LC_CODE_SIGNATURE:
        cs = struct.unpack_from('<II', b, off + 8)
    elif cmd == LC_DYLD_CHAINED_FIXUPS:
        chained = True
    elif cmd in (LC_DYLD_INFO, LC_DYLD_INFO_ONLY):
        opcodes = any(struct.unpack_from('<10I', b, off + 8)[1:9:2])    # rebase/bind/weak/lazy sizes
    elif cmd == LC_SEGMENT_64:
        nsects = struct.unpack_from('<I', b, off + 64)[0]
        for s in range(nsects):
            so = off + 72 + 80 * s
            flags = struct.unpack_from('<I', b, so + 64)[0]
            if flags & 0xff == 0x0a:   # S_MOD_TERM_FUNC_POINTERS
                term = True
    off += size
if not chained or opcodes:
    die('needs chained fixups and no fixup opcodes (dyld applyFixupsGeneric arm64e branch)')
if term:
    die('has __mod_term_func: dyld skips classic terminators for arm64e images')
if cs is None:
    die('not signed (link with -adhoc_codesign)')
dataoff, datasize = cs
sb = bytes(b[dataoff:dataoff + datasize])
if struct.unpack_from('>I', sb, 0)[0] != 0xfade0cc0:
    die('no embedded signature superblob')
count = struct.unpack_from('>I', sb, 8)[0]
cds = []
for i in range(count):
    typ, boff = struct.unpack_from('>II', sb, 12 + 8 * i)
    if struct.unpack_from('>I', sb, boff)[0] == 0xfade0c02:
        cds.append(dataoff + boff)
if not cds:
    die('no CodeDirectory')
struct.pack_into('<I', b, 8, SUB_ARM64E)
changed = []
for cdo in cds:
    (ver, flags, hashoff, identoff, nspecial, ncode, codelimit, hsize, htype, plat, pgshift) = \
        struct.unpack_from('>IIIIIIIBBBB', b, cdo + 8)
    if ver >= 0x20300 and struct.unpack_from('>Q', b, cdo + 0x38)[0]:
        die('codeLimit64 not handled')
    algo = {1: 'sha1', 2: 'sha256', 3: 'sha256'}.get(htype)
    if algo is None:
        die(f'hash type {htype}')
    page = 1 << pgshift
    for k in range(ncode):
        lo = k * page
        h = hashlib.new(algo, bytes(b[lo:min(lo + page, codelimit)])).digest()[:hsize]
        slot = cdo + hashoff + k * hsize
        if bytes(b[slot:slot + hsize]) != h:
            b[slot:slot + hsize] = h
            changed.append((algo, k))
if sorted(set(k for _, k in changed)) != [0]:
    die(f'expected only page 0 to change, got {changed}')
open(path, 'wb').write(b)
print(f'{path}: arm64e (0x80000002); re-hashed page 0 in {len(cds)} CodeDirectory(s)')
