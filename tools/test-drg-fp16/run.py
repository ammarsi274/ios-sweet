#!/usr/bin/env python3
"""Offline test of the DRG FP16 emulation (xnu/drg-fp16): for random and special inputs, every emulated
instruction class runs (a) through drg_fp16_core() on Unicorn's Cortex-A53 model (ARMv8.0, no FP16: this also
proves the emulator itself needs no FP16) and (b) natively on Unicorn's MAX model (FEAT_FP16). X registers,
V registers, NZCV and the cumulative FPSR flags must match.
  python3 run.py BLOB.elf [N]"""
import random, struct, subprocess, sys
from unicorn import *
from unicorn.arm64_const import *

ELF = sys.argv[1]; N = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
syms = {}
for l in subprocess.run(['llvm-nm-21', ELF], capture_output=True, text=True).stdout.splitlines():
    p = l.split()
    if len(p) == 3: syms[p[2]] = int(p[0], 16)
subprocess.run(['llvm-objcopy-21', '-O', 'binary', ELF, ELF + '.bin'], check=True)
blob = open(ELF + '.bin', 'rb').read()
BASE = 0x10000; CTX = 0x200000; STACK = 0x300000; SENT = 0x400000

def mk(cpu):
    mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM); mu.ctl_set_cpu_model(cpu)
    mu.mem_map(BASE, 0x100000); mu.mem_map(CTX, 0x10000); mu.mem_map(STACK - 0x10000, 0x20000); mu.mem_map(SENT, 0x1000)
    mu.mem_write(SENT, b'\x00\x00\x20\xd4')        # brk #0
    # enable FP/SIMD at EL0/EL1 (CPACR_EL1.FPEN = 11)
    mu.reg_write(UC_ARM64_REG_CPACR_EL1, 3 << 20)
    return mu
emu = mk(UC_CPU_ARM64_A53); emu.mem_write(BASE, blob)
ref = mk(UC_CPU_ARM64_MAX)

CTXFMT = '<32Q64Q4I'
def run_emu(insn, x, v, nzcv, fpcr, fpsr):
    emu.mem_write(CTX, struct.pack(CTXFMT, *x, *[w for q in v for w in q], nzcv, fpcr, fpsr, 0))
    emu.reg_write(UC_ARM64_REG_X0, insn); emu.reg_write(UC_ARM64_REG_X1, CTX)
    emu.reg_write(UC_ARM64_REG_SP, STACK); emu.reg_write(UC_ARM64_REG_LR, SENT)
    emu.emu_start(syms['drg_fp16_core'], SENT, count=100000)
    done = emu.reg_read(UC_ARM64_REG_X0) & 1
    t = struct.unpack(CTXFMT, emu.mem_read(CTX, struct.calcsize(CTXFMT)))
    return done, list(t[:32]), [(t[32 + 2 * i], t[33 + 2 * i]) for i in range(32)], t[96], t[98]

QREGS = [getattr(__import__('unicorn.arm64_const', fromlist=['x']), f'UC_ARM64_REG_Q{i}') for i in range(32)]
def run_ref(insn, x, v, nzcv, fpcr, fpsr):
    ref.mem_write(BASE, struct.pack('<I', insn) + b'\x00\x00\x20\xd4')
    for i in range(31): ref.reg_write(UC_ARM64_REG_X0 + i if i < 29 else (UC_ARM64_REG_X29, UC_ARM64_REG_X30)[i - 29], x[i])
    for i in range(32): ref.reg_write(QREGS[i], v[i][0] | v[i][1] << 64)
    ref.reg_write(UC_ARM64_REG_NZCV, nzcv); ref.reg_write(UC_ARM64_REG_FPCR, fpcr); ref.reg_write(UC_ARM64_REG_FPSR, fpsr)
    ref.reg_write(UC_ARM64_REG_SP, STACK)
    try:
        ref.emu_start(BASE, BASE + 4, count=1)
    except UcError as e:
        return None
    xs = [ref.reg_read(UC_ARM64_REG_X0 + i if i < 29 else (UC_ARM64_REG_X29, UC_ARM64_REG_X30)[i - 29]) for i in range(31)] + [x[31]]
    vs = []
    for i in range(32):
        q = ref.reg_read(QREGS[i]); vs.append((q & (2**64 - 1), q >> 64))
    return 1, xs, vs, ref.reg_read(UC_ARM64_REG_NZCV) & 0xf0000000, ref.reg_read(UC_ARM64_REG_FPSR)

SPECIAL = [0x0000, 0x8000, 0x3c00, 0xbc00, 0x7c00, 0xfc00, 0x7e00, 0x7d00, 0xfe01, 0x0001, 0x8001, 0x03ff, 0x0400,
           0x7bff, 0xfbff, 0x3800, 0x3e00, 0x4200, 0x5640, 0x3555, 0x1400, 0x6000, 0x7a00, 0xc500]
def rh():
    return random.choice(SPECIAL) if random.random() < 0.5 else random.getrandbits(16)
def ri():
    r = random.random()
    if r < 0.3: return random.getrandbits(64)
    if r < 0.6: return random.randint(-70000, 70000) & (2**64 - 1)
    return random.choice([0, 1, 2**31 - 1, 2**31, 2**32 - 1, 2**63 - 1, 2**63, 2**64 - 1, 65504, 65519, 65520])

# allocated (U, a, opcode) combinations, Arm ARM AdvSIMD FP16 encoding tables
VEC3 = [(0,0,o) for o in (0,1,2,3,4,6,7)] + [(0,1,o) for o in (0,1,2,6,7)] + [(1,0,o) for o in (0,2,3,4,5,6,7)] + [(1,1,o) for o in (0,2,4,5,6)]
SC3 = [(0,0,3),(0,0,4),(0,0,7),(0,1,7),(1,0,4),(1,0,5),(1,1,2),(1,1,4),(1,1,5)]
VEC2 = [(0,0,o) for o in (0x18,0x19,0x1a,0x1b,0x1c,0x1d)] + [(0,1,o) for o in (0xc,0xd,0xe,0xf,0x18,0x19,0x1a,0x1b,0x1d)] +        [(1,0,o) for o in (0x18,0x19,0x1a,0x1b,0x1c,0x1d)] + [(1,1,o) for o in (0xc,0xd,0xf,0x19,0x1a,0x1b,0x1d,0x1f)]
SC2 = [(0,0,o) for o in (0x1a,0x1b,0x1c,0x1d)] + [(0,1,o) for o in (0xc,0xd,0xe,0x1a,0x1b,0x1d,0x1f)] +       [(1,0,o) for o in (0x1a,0x1b,0x1c,0x1d)] + [(1,1,o) for o in (0xc,0xd,0x1a,0x1b,0x1d)]
def gen(kind):
    rd, rn, rm, ra = (random.randrange(32) for _ in range(4))
    if kind == 'imm': return 0x1ee01000 | random.getrandbits(8) << 13 | rd
    if kind == '1src': return 0x1ee04000 | random.choice([0, 1, 2, 3, 8, 9, 10, 11, 12, 14, 15]) << 15 | rn << 5 | rd
    if kind == '2src': return 0x1ee00800 | rm << 16 | random.randrange(9) << 12 | rn << 5 | rd
    if kind == '3src': return 0x1fc00000 | random.getrandbits(1) << 21 | rm << 16 | random.getrandbits(1) << 15 | ra << 10 | rn << 5 | rd
    if kind == 'cmp':
        z = random.getrandbits(1); e = random.getrandbits(1)
        return 0x1ee02000 | (0 if z else rm << 16) | rn << 5 | e << 4 | z << 3
    if kind == 'ccmp': return 0x1ee00400 | rm << 16 | random.randrange(16) << 12 | rn << 5 | random.getrandbits(1) << 4 | random.randrange(16)
    if kind == 'csel': return 0x1ee00c00 | rm << 16 | random.randrange(16) << 12 | rn << 5 | rd
    if kind == 'int':
        sf = random.getrandbits(1)
        rmode, opc = random.choice([(0, 0), (0, 1), (0, 2), (0, 3), (0, 4), (0, 5), (0, 6), (0, 7), (1, 0), (1, 1), (2, 0), (2, 1), (3, 0), (3, 1)])
        return sf << 31 | 0x1ee00000 | rmode << 19 | opc << 16 | rn << 5 | rd
    q = random.getrandbits(1); u = random.getrandbits(1); a = random.getrandbits(1)
    if kind == 'vec3':
        u, a, o = random.choice(VEC3); return 0x0e400400 | q << 30 | u << 29 | a << 23 | rm << 16 | o << 11 | rn << 5 | rd
    if kind == 'sc3':
        u, a, o = random.choice(SC3); return 0x5e400400 | u << 29 | a << 23 | rm << 16 | o << 11 | rn << 5 | rd
    if kind == 'vec2':
        u, a, o = random.choice(VEC2); return 0x0e780800 | q << 30 | u << 29 | a << 23 | o << 12 | rn << 5 | rd
    if kind == 'sc2':
        u, a, o = random.choice(SC2); return 0x5e780800 | u << 29 | a << 23 | o << 12 | rn << 5 | rd
    if kind == 'fmovv': return 0x0f00fc00 | q << 30 | random.getrandbits(3) << 16 | random.getrandbits(5) << 5 | rd
    if kind == 'elem':
        sc = random.getrandbits(1)
        base = 0x5f000000 if sc else (0x0f000000 | q << 30)
        o = random.choice([1, 5, 9]); u = u if o == 9 else 0
        return base | u << 29 | random.getrandbits(2) << 20 | random.randrange(16) << 16 | o << 12 | random.getrandbits(1) << 11 | rn << 5 | rd
    if kind == 'pair': return random.choice([0x5e30c800, 0x5e30d800, 0x5e30f800]) | a << 23 | rn << 5 | rd
    if kind == 'across': return random.choice([0x0e30c800, 0x0e30f800]) | q << 30 | a << 23 | rn << 5 | rd
    if kind == 'fixed':
        sf = random.getrandbits(1)
        rmode, opc = random.choice([(0, 2), (0, 3), (3, 0), (3, 1)])
        scale = random.randrange(0 if sf else 32, 64)
        return sf << 31 | 0x1ec00000 | rmode << 19 | opc << 16 | scale << 10 | rn << 5 | rd

def main():
    random.seed(int(__import__("os").environ.get("SEED", "27")))
    kinds = ['imm', '1src', '2src', '3src', 'cmp', 'ccmp', 'csel', 'int', 'fixed', 'vec3', 'sc3', 'vec2', 'sc2', 'fmovv', 'elem', 'pair', 'across']
    bad = {}; total = {}; flagdiff = {}; undef_taken = {}
    for it in range(N):
        kind = kinds[it % len(kinds)]
        insn = gen(kind)
        x = [ri() for _ in range(31)] + [0]
        v = [(rh() | rh() << 16 | rh() << 32 | rh() << 48, rh() | rh() << 16 | rh() << 32 | rh() << 48) for _ in range(32)]
        nzcv = random.getrandbits(4) << 28
        fpcr = random.getrandbits(2) << 22 | random.getrandbits(1) << 19 | random.getrandbits(1) << 25
        fpsr = 0
        r = run_ref(insn, x, v, nzcv, fpcr, fpsr)
        if r is None:
            e = run_emu(insn, x, v, nzcv, fpcr, fpsr)
            if e[0]: undef_taken[kind] = undef_taken.get(kind, 0) + 1
            continue
        e = run_emu(insn, x, v, nzcv, fpcr, fpsr)
        total[kind] = total.get(kind, 0) + 1
        ok = e[0] == 1 and e[1][:31] == r[1][:31] and e[2] == r[2] and e[3] == r[3]
        if not ok:
            bad.setdefault(kind, []).append((insn, x, v, nzcv, fpcr, e, r))
        elif (e[4] & 0x9f) != (r[4] & 0x9f):
            flagdiff.setdefault(kind, []).append((insn, fpcr, e[4] & 0x9f, r[4] & 0x9f))
    for k in kinds:
        print(f'{k:6} tests {total.get(k, 0):5}  mismatches {len(bad.get(k, [])):4}  fpsr-flag diffs {len(flagdiff.get(k, [])):4}  emulated-but-UNDEF {undef_taken.get(k, 0)}')
    for k, L in bad.items():
        for insn, x, v, nzcv, fpcr, e, r in L[:4]:
            rd = insn & 31
            print(f'  BAD {k} insn {insn:08x} fpcr {fpcr:08x} emulated={e[0]} ',
                  f'v[rd] emu {e[2][rd][1]:016x}{e[2][rd][0]:016x} ref {r[2][rd][1]:016x}{r[2][rd][0]:016x}  x[rd] emu {e[1][rd]:x} ref {r[1][rd]:x}  nzcv emu {e[3]:x} ref {r[3]:x}',
                  ' n', f'{v[(insn >> 5) & 31][1]:016x}{v[(insn >> 5) & 31][0]:016x}', 'm', f'{v[(insn >> 16) & 31][1]:016x}{v[(insn >> 16) & 31][0]:016x}', 'd', f'{v[insn & 31][1]:016x}{v[insn & 31][0]:016x}')
    for k, L in flagdiff.items():
        for t in L[:3]:
            print(f'  FLAGS {k} insn {t[0]:08x} fpcr {t[1]:08x} emu {t[2]:02x} ref {t[3]:02x}')
    sys.exit(1 if bad else 0)

def words_mode(path, k=40):
    """Real instruction words from the cache (scratch/sym/fp16words.py): each one with k random states."""
    random.seed(7); unsup = []; bad = []; n = 0
    for line in open(path):
        w, img, cnt, *dis = line.split(); insn = int(w, 16); dis = ' '.join(dis)
        if (insn & 0xfc000000) in (0x94000000, 0x14000000): continue
        for _ in range(k):
            x = [ri() for _ in range(31)] + [0]
            v = [(rh() | rh() << 16 | rh() << 32 | rh() << 48, rh() | rh() << 16 | rh() << 32 | rh() << 48) for _ in range(32)]
            nzcv = random.getrandbits(4) << 28
            fpcr = random.getrandbits(2) << 22 | random.getrandbits(1) << 19 | random.getrandbits(1) << 25
            r = run_ref(insn, x, v, nzcv, fpcr, 0)
            if r is None: break
            e = run_emu(insn, x, v, nzcv, fpcr, 0); n += 1
            if not e[0]: unsup.append((w, img, cnt, dis)); break
            if not (e[1][:31] == r[1][:31] and e[2] == r[2] and e[3] == r[3] and (e[4] & 0x9f) == (r[4] & 0x9f)):
                bad.append((w, img, dis)); break
    print(f'{n} runs; unsupported words {len(unsup)}; mismatching words {len(bad)}')
    fpu = [u for u in unsup if u[3].split()[0].startswith(('f', 'scvtf', 'ucvtf'))]
    print(f'unsupported FP mnemonics: {len(fpu)}  (the rest are ARMv8.0 integer SIMD on .4h/.8h lanes)')
    import collections
    print(collections.Counter(u[3].split()[0] for u in fpu).most_common())
    for u in fpu[:60]: print('  UNSUPPORTED', *u)
    for b in bad[:20]: print('  MISMATCH', *b)

import os
if os.environ.get('WORDS'):
    words_mode(os.environ['WORDS'])
else:
    main()
