"""Does Unicorn fault a read of a mem_map_ptr page mapped with UC_PROT_NONE, and call UC_HOOK_MEM_INVALID?"""
from unicorn import *
from unicorn.arm64_const import *
import mmap, ctypes, struct
mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM); mu.ctl_set_cpu_model(UC_CPU_ARM64_A53)
mu.mem_map(0x10000, 0x1000); mu.mem_write(0x10000, struct.pack('<II', 0xf9400020, 0xd503201f))  # ldr x0,[x1]; nop
mm = mmap.mmap(-1, 0x4000)
mu.mem_map_ptr(0x200000, 0x4000, UC_PROT_NONE, ctypes.addressof(ctypes.c_char.from_buffer(mm)))
seen = []
def h(uc, acc, addr, size, val, _): seen.append((acc, hex(addr))); return False
mu.hook_add(UC_HOOK_MEM_INVALID, h)
mu.reg_write(UC_ARM64_REG_X1, 0x200010)
try: mu.emu_start(0x10000, 0x10008)
except UcError as e: print('err', e)
print('hook calls', seen, 'x0', hex(mu.reg_read(UC_ARM64_REG_X0)))
print([ (hex(a), hex(b), p) for a, b, p in mu.mem_regions()])
