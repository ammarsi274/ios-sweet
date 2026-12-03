"""Unicorn A53 at EL0: does svc reach the hook and resume, does CNTVCT read work, does an undefined op stop?"""
from unicorn import *
from unicorn.arm64_const import *
import struct
mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM); mu.ctl_set_cpu_model(UC_CPU_ARM64_A53)
code = [0xd2800030, 0xd4001001, 0xd53be041, 0xd53bd062, 0xf8200041, 0xd503201f]  # mov x16,#1; svc #0x80; mrs x1,cntvct; mrs x2,tpidrro; ldadd; nop
mu.mem_map(0x10000, 0x10000); mu.mem_write(0x10000, b''.join(struct.pack('<I', w) for w in code))
print('pstate before', hex(mu.reg_read(UC_ARM64_REG_PSTATE)))
import sys
if sys.argv[1:] == ['el0']: mu.reg_write(UC_ARM64_REG_PSTATE, 0x0)
mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, 0x1234)
print('pstate set', hex(mu.reg_read(UC_ARM64_REG_PSTATE)))
n = [0]
def intr(uc, no, _):
    n[0] += 1
    if n[0] > 3: uc.emu_stop(); return
    print('intr', no, 'pc', hex(uc.reg_read(UC_ARM64_REG_PC)), 'x16', uc.reg_read(UC_ARM64_REG_X16), 'esr?', hex(uc.reg_read(UC_ARM64_REG_ESR_EL1) if hasattr(__import__("unicorn.arm64_const",fromlist=["x"]),"UC_ARM64_REG_ESR_EL1") else 0))
def inv(uc, _):
    print('invalid at', hex(uc.reg_read(UC_ARM64_REG_PC))); return False
mu.hook_add(UC_HOOK_INTR, intr); mu.hook_add(UC_HOOK_INSN_INVALID, inv)
mu.reg_write(UC_ARM64_REG_X2, 0)
try:
    mu.emu_start(0x10000, 0x10000 + 4 * len(code))
except UcError as e:
    print('stop', e)
print('pc', hex(mu.reg_read(UC_ARM64_REG_PC)), 'x1', hex(mu.reg_read(UC_ARM64_REG_X1)), 'x2', hex(mu.reg_read(UC_ARM64_REG_X2)), 'pstate', hex(mu.reg_read(UC_ARM64_REG_PSTATE)))
