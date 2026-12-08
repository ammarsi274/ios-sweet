#!/usr/bin/env python3
"""drgmetal-msaa-patch.py IN OUT: -[DrgMetalDevice supportsSampleCount:] says YES for 1, 2 and 4 (was 1 only), in a
copy of the CI-built, signed, arm64e-tagged DrgMetal (sha256 d76f8e20..., the one on the phone since boot #26).

Why (drg/BOOTLOG.md boot #27): MercuryPosterExtension asks supportsTextureSampleCount:2 (4 on its other path), which
_MTLDevice forwards to this method, and throws setupFailed on NO; there is no one-sample fallback. The library's
multisample resolve works on the Adreno 512 once its textures carry nr_storage_samples (fdk-air-integrate.py step 6,
44/44 checks in TWRP); DrgMetal's own resolve (resolveTexture at -endEncoding -> rwa_texture_copy) already exists.

The method is 3 instructions (cmp x2,#1; cset w0,eq; ret): an exact {1,2,4} test needs 6. So the first instruction
becomes a branch to a 6-instruction body in the zero padding of __TEXT after __unwind_info (0x2984c..0x2c000, all
zero, inside the r-x segment), and every CodeDirectory page slot is re-hashed; only the two pages touched may change.
    cmp x2, #4 ; mov w8, #0x16 ; lsr x8, x8, x2 ; and w8, w8, #1 ; csel w0, w8, wzr, ls ; ret
0x16 = bits 1, 2 and 4. Counts above 4 fail the cmp (ls), so the shift's modulo-64 never matters.
Source equivalent: drgmetal.m -supportsSampleCount: return count == 1 || count == 2 || count == 4.
"""
import hashlib, struct, sys

IN_SHA = 'd76f8e2031557f568ef4c608db49d180f7cae1da506a966ed7209cd09cd7f262'
IMP, CAVE = 0xb0b8, 0x2a000          # vmaddr == file offset in __TEXT (vmaddr 0, fileoff 0)
OLD = [0xF100045F, 0x1A9F17E0, 0xD65F03C0]                     # cmp x2,#1 ; cset w0,eq ; ret
BODY = [0xF100105F, 0x528002C8, 0x9AC22508, 0x12000108, 0x1A9F9100, 0xD65F03C0]
BRANCH = 0x14000000 | ((CAVE - IMP) // 4)                     # b CAVE
LC_SEGMENT_64, LC_CODE_SIGNATURE = 0x19, 0x1d


def die(msg):
    sys.exit(f'drgmetal-msaa-patch: {msg}')


src, dst = sys.argv[1], sys.argv[2]
b = bytearray(open(src, 'rb').read())
if hashlib.sha256(b).hexdigest() != IN_SHA:
    die('input is not the DrgMetal this patch was made for')
if list(struct.unpack_from('<3I', b, IMP)) != OLD:
    die('supportsSampleCount: is not cmp x2,#1 / cset w0,eq / ret')
ncmds = struct.unpack_from('<I', b, 16)[0]
off, cs, text = 32, None, None
for _ in range(ncmds):
    cmd, size = struct.unpack_from('<II', b, off)
    if cmd == LC_CODE_SIGNATURE:
        cs = struct.unpack_from('<II', b, off + 8)
    elif cmd == LC_SEGMENT_64 and b[off + 8:off + 24].rstrip(b'\0') == b'__TEXT':
        vm, vs, fo, fs = struct.unpack_from('<QQQQ', b, off + 24)
        text = (vm, vs, fo, fs)
        sects = [struct.unpack_from('<QQI', b, off + 72 + 80 * s + 32) for s in range(struct.unpack_from('<I', b, off + 64)[0])]
    off += size
if text is None or text[0] != 0 or text[2] != 0 or cs is None:
    die('expected __TEXT at vmaddr 0 / fileoff 0 and a code signature')
if any(a <= CAVE + 4 * len(BODY) and CAVE < a + s for a, s, _ in sects):
    die('the cave overlaps a section')
if not CAVE + 4 * len(BODY) <= text[3] or any(b[CAVE - 16:CAVE + 4 * len(BODY) + 16]):
    die('the cave is not zero padding inside __TEXT')
struct.pack_into('<I', b, IMP, BRANCH)
struct.pack_into(f'<{len(BODY)}I', b, CAVE, *BODY)

dataoff, datasize = cs
sb = bytes(b[dataoff:dataoff + datasize])
if struct.unpack_from('>I', sb, 0)[0] != 0xfade0cc0:
    die('no embedded signature superblob')
cds = [dataoff + boff for typ, boff in (struct.unpack_from('>II', sb, 12 + 8 * i)
                                        for i in range(struct.unpack_from('>I', sb, 8)[0]))
       if struct.unpack_from('>I', sb, boff)[0] == 0xfade0c02]
if not cds:
    die('no CodeDirectory')
changed = []
for cdo in cds:
    (ver, flags, hashoff, identoff, nspecial, ncode, codelimit, hsize, htype, plat, pgshift) = \
        struct.unpack_from('>IIIIIIIBBBB', b, cdo + 8)
    if ver >= 0x20300 and struct.unpack_from('>Q', b, cdo + 0x38)[0]:
        die('codeLimit64 not handled')
    algo = {1: 'sha1', 2: 'sha256', 3: 'sha256'}.get(htype) or die(f'hash type {htype}')
    page = 1 << pgshift
    for k in range(ncode):
        h = hashlib.new(algo, bytes(b[k * page:min((k + 1) * page, codelimit)])).digest()[:hsize]
        slot = cdo + hashoff + k * hsize
        if bytes(b[slot:slot + hsize]) != h:
            b[slot:slot + hsize] = h
            changed.append(k * page)
want = sorted({IMP & ~0xfff, CAVE & ~0xfff})
if sorted(set(changed)) != want:
    die(f'expected pages {[hex(p) for p in want]} to change, got {[hex(p) for p in changed]}')
open(dst, 'wb').write(b)
print(f'{dst}: supportsSampleCount: -> b {CAVE:#x} ({{1,2,4}}); re-hashed pages {[hex(p) for p in want]} '
      f'in {len(cds)} CodeDirectory(s); sha256 {hashlib.sha256(b).hexdigest()}')
