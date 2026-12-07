#!/usr/bin/env python3
"""macho-adhoc-sign.py FILE: give an unsigned thin 64-bit Mach-O an ad-hoc, linker-style code signature, in place,
the way ld64.lld -adhoc_codesign writes one: an LC_CODE_SIGNATURE in the header padding, a superblob at the end of
__LINKEDIT (16-byte aligned, its size padded to 16) holding one CodeDirectory (version 0x20400, flags adhoc|linker-signed 0x20002, SHA-256
over 4 KiB pages up to the signature, identifier = file name, execSeg = __TEXT, execSeg flags 1 for MH_EXECUTE).

Why: Apple's ld signs ad-hoc by default only for macOS arm64; for an iOS target (CI's DrgMetal, 2026-12-07) it
writes no signature at all. Our libDrgAir.dylib is signed by ld64.lld; this makes DrgMetal carry the same kind.

Proof of the format (drg/GPU-METAL-ROUTES.md phase 6): strip ld64.lld's signature from libDrgAir.dylib
(--strip-test), sign it again with this script, and the result is byte for byte the file ld64.lld wrote.
"""
import hashlib, os, struct, sys

LC_SEGMENT_64, LC_CODE_SIGNATURE = 0x19, 0x1d
PAGE = 4096
MH_EXECUTE = 2


def die(msg):
    sys.exit(f'macho-adhoc-sign: {msg}')


def cmds(b):
    ncmds, sizeofcmds = struct.unpack_from('<II', b, 16)
    o, out = 32, []
    for _ in range(ncmds):
        cmd, sz = struct.unpack_from('<II', b, o)
        out.append((cmd, o, sz))
        o += sz
    assert o == 32 + sizeofcmds, 'load command sizes'
    return out


def segments(b):
    segs = {}
    for cmd, o, _ in cmds(b):
        if cmd == LC_SEGMENT_64:
            name = b[o + 8:o + 24].rstrip(b'\0').decode()
            segs[name] = (o,) + struct.unpack_from('<QQQQ', b, o + 24)
    return segs


def sign(b):
    magic, cpu, sub, ftype = struct.unpack_from('<IiII', b, 0)
    if magic != 0xfeedfacf:
        die('not a thin 64-bit Mach-O')
    cl = cmds(b)
    if any(c == LC_CODE_SIGNATURE for c, _, _ in cl):
        die('already signed')
    segs = segments(b)
    le = segs.get('__LINKEDIT')
    if le is None:
        die('no __LINKEDIT')
    lo, lvm, lvs, lfo, lfs = le
    if lfo + lfs != len(b):
        die(f'__LINKEDIT does not end the file ({lfo + lfs:#x} != {len(b):#x})')
    if any(fo + fs > lfo for n, (_, vm, vs, fo, fs) in segs.items() if n != '__LINKEDIT' and fs):
        die('a segment lies after __LINKEDIT in the file')
    # room for one more load command: up to the first section's file offset, all zero
    ncmds, sizeofcmds = struct.unpack_from('<II', b, 16)
    end = 32 + sizeofcmds
    first = min((struct.unpack_from('<I', b, o + 72 + 80 * s + 48)[0]
                 for c, o, _ in cl if c == LC_SEGMENT_64
                 for s in range(struct.unpack_from('<I', b, o + 64)[0])
                 if struct.unpack_from('<I', b, o + 72 + 80 * s + 48)[0]), default=len(b))
    if end + 16 > first or any(b[end:end + 16]):
        die(f'no 16 zero bytes of header padding at {end:#x} (first section at {first:#x})')
    tfo, tfs = segs['__TEXT'][3], segs['__TEXT'][4]
    ident = os.path.basename(path).encode() + b'\0'
    dataoff = (len(b) + 15) & ~15
    ncode = (dataoff + PAGE - 1) // PAGE
    cd_hdr = 0x58
    # ld64.lld's layout: the CodeDirectory at superblob offset 24 (12 + 8 aligned to 8), its hashes where all the
    # headers (superblob + index + CodeDirectory + identifier) end, rounded up to 16; the total rounded up to 16
    blob_off = 24
    all_hdrs = (12 + 8 + cd_hdr + len(ident) + 15) & ~15
    hashoff = all_hdrs - blob_off
    cd_len = hashoff + 32 * ncode
    sig_len = (all_hdrs + 32 * ncode + 15) & ~15
    out = bytearray(b) + bytes(dataoff - len(b))
    struct.pack_into('<II', out, 16, ncmds + 1, sizeofcmds + 16)
    struct.pack_into('<IIII', out, end, LC_CODE_SIGNATURE, 16, dataoff, sig_len)
    new_fs = dataoff + sig_len - lfo
    struct.pack_into('<QQQQ', out, lo + 24, lvm, max(lvs, new_fs), lfo, new_fs)
    cd = bytearray(cd_len)
    struct.pack_into('>9I4B4I4Q', cd, 0, 0xfade0c02, cd_len, 0x20400, 0x20002, hashoff, cd_hdr, 0, ncode, dataoff,
                     32, 2, 0, 12, 0, 0, 0, 0, 0, tfo, tfs, 1 if ftype == MH_EXECUTE else 0)
    cd[cd_hdr:cd_hdr + len(ident)] = ident
    for k in range(ncode):
        cd[hashoff + 32 * k:hashoff + 32 * (k + 1)] = hashlib.sha256(out[k * PAGE:min((k + 1) * PAGE, dataoff)]).digest()
    assert len(cd) == cd_len
    sb = struct.pack('>IIIII', 0xfade0cc0, sig_len, 1, 0, blob_off) + bytes(blob_off - 20) + bytes(cd)
    sb += bytes(sig_len - len(sb))
    return bytes(out) + sb


def strip(b):
    """the --strip-test inverse: remove a linker signature that is the last load command and ends the file"""
    cl = cmds(b)
    c, o, sz = cl[-1]
    if c != LC_CODE_SIGNATURE:
        die('signature is not the last load command')
    dataoff, size = struct.unpack_from('<II', b, o + 8)
    if dataoff + size != len(b):
        die('signature does not end the file')
    lo, lvm, lvs, lfo, lfs = segments(b)['__LINKEDIT']
    out = bytearray(b[:dataoff])
    ncmds, sizeofcmds = struct.unpack_from('<II', b, 16)
    struct.pack_into('<II', out, 16, ncmds - 1, sizeofcmds - 16)
    out[o:o + 16] = bytes(16)
    fs = dataoff - lfo
    struct.pack_into('<QQQQ', out, lo + 24, lvm, fs if lvs == lfs else lvs, lfo, fs)
    return bytes(out)


if sys.argv[1] == '--strip-test':
    path = sys.argv[2]
    orig = open(path, 'rb').read()
    again = sign(strip(orig))
    if again != orig:
        diff = [i for i in range(min(len(again), len(orig))) if again[i] != orig[i]][:10]
        die(f'strip+sign differs from the linker output: lengths {len(again):#x}/{len(orig):#x}, first at {diff}')
    print(f'{path}: strip + sign == the linker\'s own signed file ({len(orig)} bytes)')
    sys.exit(0)
path = sys.argv[1]
out = sign(open(path, 'rb').read())
open(path, 'wb').write(out)
print(f'{path}: ad-hoc signed ({len(out)} bytes)')
