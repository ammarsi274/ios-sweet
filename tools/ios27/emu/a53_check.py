"""Check Unicorn's Cortex-A53 model against the ARMv8.0 line: each word must fault (or run) as on the phone."""
from unicorn import *
from unicorn.arm64_const import *
import struct
T = [('add x0,x1,x2', 0x8b020020, True), ('isb; mrs CNTVCT_EL0', 0xd53be040, True),
     ('aese (crypto)', 0x4e284800, True), ('crc32b', 0x1ac24020, True),
     ('ldadd (LSE)', 0xf8200041, False), ('retab (PAC)', 0xd65f0fff, False), ('pacibsp (hint)', 0xd503237f, True),
     ('ldapr (RCPC)', 0xf8bfc020, False), ('fjcvtzs', 0x1e7e0000, False), ('fadd h (FP16)', 0x1ee22820, False),
     ('sdot', 0x4e829420, False), ('eor3 (SHA3)', 0xce020020, False), ('sb', 0xd50330ff, False),
     ('msr DIT,#1', 0xd503415f, False), ('mrs S3_6_C15_C1_5', 0xd53ef1a0, False), ('mrs CNTVCTSS_EL0', 0xd53be0c0, False),
     ('mrs TPIDRRO_EL0', 0xd53bd060, True)]
bad = 0
for name, w, ok in T:
    mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    mu.ctl_set_cpu_model(UC_CPU_ARM64_A53)
    mu.mem_map(0x10000, 0x10000)
    mu.mem_write(0x10000, struct.pack('<I', w))
    mu.reg_write(UC_ARM64_REG_X2, 0x18000)
    mu.reg_write(UC_ARM64_REG_X1, 0x18000)
    try:
        mu.emu_start(0x10000, 0x10004); ran = True
    except UcError as e:
        ran = False
    flag = 'ok ' if ran == ok else 'BAD'
    bad += ran != ok
    print(f'{flag} {name:22s} {w:08x} {"runs" if ran else "faults"} (phone: {"runs" if ok else "faults"})')
print('mismatches:', bad)
