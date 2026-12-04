#!/usr/bin/env python3
"""emu27: run iOS 27 launchd's start-up (dyld + launchd) offline on Unicorn's Cortex-A53 model (ARMv8.0, the
Nokia 6.1 Plus cores) and stop at the first instruction the phone cannot execute, with PC, word, image, backtrace.

It reproduces what our DRG kernel (xnu-12377 + patches-12377) gives pid 1, from the kernel source:
  - exec: launchd (rewritten root, /root/r27/stage) + dyld, the stack of exec_copyout_strings/exec_add_apple_strings
    (mach_header, argc, argv, envp, apple[]), entry = dyld's LC_UNIXTHREAD pc;
  - commpage (osfmk/arm/commpage/commpage.c) with the capability bits that code derives from the phone's measured
    ID registers (BOOTLOG: ISAR0 0x11120, PFR0 0x1002222; ISAR1 = 0 on Kryo 260 / Cortex-A53/A73), timebase type 1;
  - shared region 0x180000000 + 8 GiB (patch 0929), shared_region_map_and_slide_2_np, slide info v5 applied the
    kernel's way with auth pointers stored unsigned (vm_shared_region_slide_page_v5, DRG branch);
  - LSE atomics and LDAPR emulated as patch 0902 does (drg_lse_emul.c); every other undefined instruction stops.
System calls: only the ones implemented here run; any other stops the run with its number and name, so nothing is
answered by guess. Every mprotect/vm_protect inside the shared region is logged (the boot #7 "unnest" lines).
Runs at EL1 (Unicorn traps CNTVCT_EL0 at EL0 regardless of CNTKCTL); user code reading EL1-only registers would not
fault here (none in the closure: tools/ios27/v80_scan.sh found only EL0/IMPDEF accesses).

  python3 emu27.py [--root /root/r27/stage] [--slide 0x10000000] [--max-insns N] [--trace-syscalls]
"""
import argparse, ctypes, mmap, os, stat as st, struct, sys, time
from unicorn import *
from unicorn.arm64_const import *

XNU = '/root/port12377/git'
PAGE = 0x4000
SR_BASE, SR_SIZE = 0x180000000, 0x200000000           # patch 0929
COMMPAGE, COMMPAGE_RO = 0xFFFFFC000, 0xFFFFF4000

# ---------------------------------------------------------------- names
def load_names():
    bsd, mach = {}, {}
    # #if blocks: a DRG condition takes its first branch (the DRG kernel); any other keeps the first entry seen
    stack = []                                    # per #if: [is_drg, in_else]
    for line in open(f'{XNU}/bsd/kern/syscalls.master'):
        t = line.strip()
        if t.startswith('#if'):
            stack.append(['ARM64_BOARD_CONFIG_DRG' in t, False]); continue
        if t.startswith('#else'):
            stack[-1][1] = True; continue
        if t.startswith('#endif'):
            stack.pop(); continue
        if any(d and e for d, e in stack):
            continue
        p = line.split(None, 3)
        if len(p) == 4 and p[0].isdigit() and '{' in p[3]:
            body = p[3][p[3].index('{') + 1:]
            name = body.split('(')[0].split()[-1]
            bsd.setdefault(int(p[0]), name)
    skip = []                                     # syscall_sw.c: arm64 LP64 -> the first branch of each #if
    for line in open(f'{XNU}/osfmk/kern/syscall_sw.c'):
        t = line.strip()
        if t.startswith('#if'): skip.append(False); continue
        if t.startswith('#else'): skip[-1] = True; continue
        if t.startswith('#endif'): skip.pop(); continue
        if any(skip): continue
        if '/* ' in line and 'MACH_TRAP(' in line:
            num = int(line.split('/*')[1].split('*/')[0])
            mach.setdefault(num, line.split('MACH_TRAP(')[1].split(',')[0])
    return bsd, mach

BSD_NAMES, MACH_NAMES = load_names()

# ---------------------------------------------------------------- Mach-O
def macho_segments(blob):
    magic, cpu, sub, ftype, ncmds, sizeofcmds, flags, _ = struct.unpack_from('<8I', blob, 0)
    assert magic == 0xfeedfacf, hex(magic)
    off, segs, entry, cs = 32, [], None, None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<2I', blob, off)
        if cmd == 0x19:
            name = blob[off + 8:off + 24].split(b'\0')[0].decode()
            vmaddr, vmsize, fileoff, filesize, maxprot, initprot = struct.unpack_from('<4Q2i', blob, off + 24)
            segs.append((name, vmaddr, vmsize, fileoff, filesize, initprot))
        elif cmd == 0x5:                                  # LC_UNIXTHREAD: flavor, count, x0..x28 fp lr sp pc
            flavor, count = struct.unpack_from('<2I', blob, off + 8)
            entry = struct.unpack_from('<Q', blob, off + 16 + 32 * 8)[0]
        elif cmd == 0x1d:
            cs = struct.unpack_from('<2I', blob, off + 8)
        off += size
    return ftype, segs, entry, cs

def cd_code_limit(blob, sig_off):
    """Code limit of the CodeDirectory in the SuperBlob at sig_off (big endian), as F_ADDFILESIGS_RETURN reports."""
    magic, length, count = struct.unpack_from('>3I', blob, sig_off)
    assert magic == 0xfade0cc0, hex(magic)
    for i in range(count):
        typ, off = struct.unpack_from('>2I', blob, sig_off + 12 + 8 * i)
        if typ == 0:
            cd = sig_off + off
            version = struct.unpack_from('>I', blob, cd + 8)[0]
            limit = struct.unpack_from('>I', blob, cd + 32)[0]
            if version >= 0x20300:
                limit64 = struct.unpack_from('>Q', blob, cd + 56)[0]
                limit = limit64 or limit
            return limit
    raise ValueError('no CodeDirectory')

# ---------------------------------------------------------------- the process
class Stop(Exception):
    pass

class Switch(Exception):
    """Raised by a syscall handler when the current thread blocks, parks or exits: the scheduler picks the
    next thread (emu27_sched.py)."""
    pass

class Proc:
    def __init__(self, a):
        self.a = a
        self.root = a.root
        self.mu = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        self.mu.ctl_set_cpu_model(UC_CPU_ARM64_A53)
        self.maps = []            # (start, end, desc)
        self.keep = []            # host mmaps kept alive
        self.fds = {}
        self.next_fd = 3
        self.mmap_floor = 0x300000000 if False else 0x110000000
        self.images = []          # (start, end, name)
        self.sr_slide = None
        self.sr_files = []
        self.syscalls = 0
        self.lse = {}
        self.log = []
        self.entropy = 0x5eed
        self.mwl_pending = []     # map_with_linking ranges not yet faulted in
        self.mwl_done = set()     # pager pages already filled
        self.mwl_prot = {}        # page -> protection to apply once the pager has filled it
        self.hostmaps = []        # (start, end, host pointer) of file mappings
        self.filemaps = []        # (start, end, host path, file offset)
        self.inodes = {}          # (st_dev, st_ino) -> guest path, for fsgetpath

    # ---- memory
    def overlaps(self, s, e):
        return [m for m in self.maps if m[0] < e and s < m[1]]

    def unmap(self, s, e):
        for m in self.overlaps(s, e):
            a, b = max(s, m[0]), min(e, m[1])
            self.mu.mem_unmap(a, b - a)
            self.maps.remove(m)
            if m[0] < a: self.maps.append((m[0], a, m[2]))
            if b < m[1]: self.maps.append((b, m[1], m[2]))

    def map_anon(self, s, size, prot, desc):
        size = (size + 0xfff) & ~0xfff
        self.unmap(s, s + size)
        self.mu.mem_map(s, size, prot)
        self.maps.append((s, s + size, desc))

    def map_file(self, s, size, path, off, prot, desc):
        """Private (copy-on-write) host mapping of a file region: nothing is copied into RAM up front."""
        size = (size + 0xfff) & ~0xfff
        self.unmap(s, s + size)
        fd = os.open(path, os.O_RDONLY)
        flen = os.fstat(fd).st_size
        n = min(size, max(0, flen - off))
        mm = mmap.mmap(-1, size, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS)
        if n:
            fm = mmap.mmap(fd, (n + 0xfff) & ~0xfff if off + ((n + 0xfff) & ~0xfff) <= flen else n,
                           flags=mmap.MAP_PRIVATE, prot=mmap.PROT_READ | mmap.PROT_WRITE, offset=off)
            # map the file pages over the anonymous range (MAP_FIXED through libc)
            libc = ctypes.CDLL(None, use_errno=True)
            libc.mmap.restype = ctypes.c_void_p
            libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
            base = ctypes.addressof(ctypes.c_char.from_buffer(mm))
            r = libc.mmap(base, (n + 0xfff) & ~0xfff, 3, 0x02 | 0x10, fd, off)   # PROT_RW, MAP_PRIVATE|MAP_FIXED
            assert r == base, ctypes.get_errno()
            fm.close()
        os.close(fd)
        ptr = ctypes.addressof(ctypes.c_char.from_buffer(mm))
        self.mu.mem_map_ptr(s, size, prot, ptr)
        self.keep.append(mm)
        self.hostmaps.append((s, s + size, ptr))
        self.filemaps.append((s, s + size, path, off))
        self.maps.append((s, s + size, desc))

    def host_ptr(self, a):
        for s, e, ptr in reversed(self.hostmaps):
            if s <= a < e:
                return ptr + (a - s)
        raise Stop(f'no host mapping at {a:#x}')

    def find_free(self, size, hint=0):
        size = (size + PAGE - 1) & ~(PAGE - 1)
        a = max(hint, self.mmap_floor)
        while True:
            a = (a + PAGE - 1) & ~(PAGE - 1)
            if SR_BASE <= a + size and a < SR_BASE + SR_SIZE:
                a = SR_BASE + SR_SIZE
                continue
            ov = self.overlaps(a, a + size)
            if not ov:
                return a
            a = max(m[1] for m in ov)

    def rd(self, a, n): return bytes(self.mu.mem_read(a, n))
    def wr(self, a, b): self.mu.mem_write(a, bytes(b))
    def r64(self, a): return struct.unpack('<Q', self.rd(a, 8))[0]
    def w64(self, a, v): self.wr(a, struct.pack('<Q', v & (2**64 - 1)))
    def w32(self, a, v): self.wr(a, struct.pack('<I', v & 0xffffffff))
    def cstr(self, a, maxn=4096):
        out = b''
        while len(out) < maxn:
            c = self.rd(a + len(out), 64)
            if b'\0' in c:
                return (out + c[:c.index(b'\0')]).decode('utf-8', 'replace')
            out += c
        return out.decode('utf-8', 'replace')

    # ---- files
    def host(self, path, follow=True):
        """Guest path -> host path under the root, resolving symlinks inside the root (relative: from cwd)."""
        if not path.startswith('/'):
            path = getattr(self, 'cwd', '/') + '/' + path
        parts = [p for p in path.split('/') if p and p != '.']
        cur = []
        hops = 0
        i = 0
        while i < len(parts):
            p = parts[i]
            if p == '..':
                if cur: cur.pop()
                i += 1
                continue
            cand = os.path.join(self.root, *cur, p)
            last = i == len(parts) - 1
            if os.path.islink(cand) and (follow or not last):
                hops += 1
                if hops > 40: raise OSError(62, 'ELOOP')
                t = os.readlink(cand)
                rest = parts[i + 1:]
                if t.startswith('/'):
                    cur = []
                parts = [x for x in t.split('/') if x and x != '.'] + rest
                i = 0
                continue
            cur.append(p)
            i += 1
        out = os.path.join(self.root, *cur)
        if self.a.cache_dir:                      # test a rewritten cache in place of the root's copy
            for d in ('/private/preboot/Cryptexes/OS/System/Library/Caches/com.apple.dyld', '/System/Library/Caches/com.apple.dyld'):
                pre = self.root + d
                if out == pre or out.startswith(pre + '/'):
                    return self.a.cache_dir + out[len(pre):]
        return out

    # ---- images (for reports)
    def where(self, pc):
        for s, e, n in self.images:
            if s <= pc < e:
                return f'{n}+{pc - s:#x}'
        for s, e, d in self.maps:
            if s <= pc < e:
                return f'[{d}]+{pc - s:#x}'
        return '?'


def build_commpage():
    """The DRG kernel's commpage (osfmk/arm/commpage/commpage.c) for the phone's measured CPU."""
    cp = bytearray(0x4000)
    cp[0:16] = b'commpage 64-bit\0'
    isar0, pfr0 = 0x11120, 0x1002222
    # commpage_init_cpu_capabilities(): L1D line 64 B (CCSIDR, A53/A73) -> kCache64; cpus = 4; kFastThreadLocalStorage,
    # kHasVfp, kHasFMA, kHasEvent; optional features from ISAR0 0x11120 (CRC32; SHA2 field 1 = no SHA512; atomic 0),
    # DRG.h __ARM_V8_CRYPTO_EXTENSIONS__ -> kHasARMv8Crypto; PFR0 AdvSIMD field 0 -> kHasAdvSIMD only (no FP16);
    # ISAR1/MMFR2/PFR1 = 0 on Cortex-A53/A73; DRG has no HAS_UCNORMAL_MEM.
    caps = 0x20 | (4 << 16) | 0x80 | 0x400 | 0x2000 | 0x1000 | 0x04000000 | 0x01000000 | 0x100
    struct.pack_into('<Q', cp, 0x10, caps)
    struct.pack_into('<H', cp, 0x1e, 3)
    struct.pack_into('<I', cp, 0x20, caps & 0xffffffff)
    cp[0x22] = 4
    cp[0x24] = 14; cp[0x25] = 14                          # user page shift 32/64 legacy
    struct.pack_into('<H', cp, 0x26, 64)
    cp[0x2f] = 1; cp[0x34] = 4; cp[0x35] = 4; cp[0x36] = 4; cp[0x37] = 14
    struct.pack_into('<Q', cp, 0x38, 0xd03c0000)          # max_mem = mem_size of boot #7's payload
    struct.pack_into('<I', cp, 0x80, 0)                   # cpuid_get_cpufamily(): implementer 0x51 -> 0
    cp[0x90] = 1                                          # USER_TIMEBASE_SPEC (user_timebase_type() = 1, CI kernel)
    cp[0xc8] = 1
    return cp, caps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', default='/root/r27/stage')
    ap.add_argument('--slide', type=lambda x: int(x, 0), default=0xf7d0000, help='shared region slide the kernel picks (boot #6 measured 0xf7d0000)')
    ap.add_argument('--max-insns', type=int, default=0)
    ap.add_argument('--sandbox-0930', action='store_true', help='model patch 0930: Sandbox op 0x43 (container expected) answers "not expected"')
    ap.add_argument('--pager-0930', action='store_true', help='model kernel patch 0930: dyld pager fixes arm64e pages, pointers unsigned')
    ap.add_argument('--cache-dir', help='use this cache directory instead of the root image copy (e.g. /root/dsc27q)')
    ap.add_argument('--trace-syscalls', action='store_true')
    ap.add_argument('--cpufamily', type=lambda x: int(x, 0), default=None)
    ap.add_argument('--exe', default='/sbin/launchd', help='executable to run (a spawned child when not launchd)')
    ap.add_argument('--arg', action='append', default=None, help='argv[1..] for --exe (repeat)')
    ap.add_argument('--pid', type=int, default=None, help='pid (default 1 for launchd, else 100)')
    ap.add_argument('--ppid', type=int, default=None)
    ap.add_argument('--pidversion', type=int, default=None, help='p_idversion (launchd 1: fork 0, exec 1)')
    ap.add_argument('--root-rw', action='store_true', help='the root was already remounted rw (after mount -P 1)')
    ap.add_argument('--fork-as', choices=['parent', 'child'], default='parent', help='which side of fork() to follow')
    ap.add_argument('--sr-file', default='/root/emu-sr.pkl', help='launchd saves its map_and_slide request here; a child replays it')
    a = ap.parse_args()
    a.child = a.exe != '/sbin/launchd'
    if a.pid is None: a.pid = 100 if a.child else 1
    if a.ppid is None: a.ppid = 1 if a.child else 0
    if a.pidversion is None: a.pidversion = 1 if not a.child else 0
    P = Proc(a)
    mu = P.mu

    # ---- commpage (rw + ro copies)
    cp, caps = build_commpage()
    if a.cpufamily is not None:
        struct.pack_into('<I', cp, 0x80, a.cpufamily)
    P.map_anon(COMMPAGE, 0x4000, UC_PROT_READ, 'commpage')
    P.wr(COMMPAGE, cp)
    P.map_anon(COMMPAGE_RO, 0x4000, UC_PROT_READ, 'commpage-ro')
    ro = bytearray(0x4000); ro[0x24] = 14; ro[0x25] = 14; ro[0x37] = 14
    P.wr(COMMPAGE_RO, ro)

    # ---- launchd + dyld
    def load(path, slide, name):
        hp = P.host(path)
        blob = open(hp, 'rb').read()
        ftype, segs, entry, cs = macho_segments(blob)
        lo = min(s[1] for s in segs if s[0] != '__PAGEZERO')
        hi = max(s[1] + s[2] for s in segs)
        for sname, vmaddr, vmsize, fileoff, filesize, prot in segs:
            if sname == '__PAGEZERO' or vmsize == 0:
                continue
            perm = (UC_PROT_READ if prot & 1 else 0) | (UC_PROT_WRITE if prot & 2 else 0) | (UC_PROT_EXEC if prot & 4 else 0)
            P.map_anon(vmaddr + slide, vmsize, UC_PROT_ALL, f'{name}:{sname}')
            P.wr(vmaddr + slide, blob[fileoff:fileoff + filesize])
            P.mu.mem_protect(vmaddr + slide, (vmsize + 0xfff) & ~0xfff, perm or UC_PROT_READ)
        P.images.append((lo + slide, hi + slide, name))
        return lo + slide, entry, hp

    main_mh, _, main_host = load(a.exe, 0x4000, a.exe.split('/')[-1])
    dyld_slide = 0x100800000 - 0
    dyld_mh, dyld_entry, dyld_host = load('/usr/lib/dyld', dyld_slide, 'dyld')

    # ---- stack (exec_copyout_strings)
    STACK_TOP, STACK_SIZE = 0x16fe00000, 0x800000
    P.map_anon(STACK_TOP - STACK_SIZE, STACK_SIZE, UC_PROT_READ | UC_PROT_WRITE, 'stack')
    sm, dm = os.stat(main_host), os.stat(dyld_host)
    P.inodes[(0x01000000, sm.st_ino)] = a.exe          # root fs device makedev(1, 0) (emu27_sys.ROOT_DEV)
    P.inodes[(0x01000000, dm.st_ino)] = '/usr/lib/dyld'
    # exec_add_apple_strings: executable_cdhash (ubc_cs_getcdhash: first 20 bytes of the CodeDirectory hash) and
    # executable_boothash = SHA-256(salt, boot session uuid, cdhash)[:20] (salt and uuid are per boot: fixed here)
    import hashlib
    lb = open(main_host, 'rb').read()
    _, _, _, cs = macho_segments(lb)
    so = cs[0]
    nb = struct.unpack_from('>I', lb, so + 8)[0]
    cd = None
    for i in range(nb):
        t, o = struct.unpack_from('>II', lb, so + 12 + 8 * i)
        if t == 0:
            cd = so + o
    cdlen = struct.unpack_from('>I', lb, cd + 4)[0]
    htype = lb[cd + 37]
    cdhash = (hashlib.sha256 if htype == 2 else hashlib.sha1)(lb[cd:cd + cdlen]).digest()[:20]
    boothash = hashlib.sha256(b'emu27-salt' + b'00000000-0000-0000-0000-000000000000\0' + cdhash).digest()[:20]
    argv = [a.exe.split('/')[-1] if a.child else a.exe] + (a.arg or [])
    envp = []
    apple = [f'executable_path={a.exe}',
             f'pfz=0x{0xffffff000:x}' if False else 'pfz=0xfffffc000',
             'stack_guard=0x6c0a2b3e4d5f6000', 'malloc_entropy=0x1122334455667788,0x99aabbccddeeff00',
             'ptr_munge=0x0f1e2d3c4b5a6978',
             f'main_stack=0x{STACK_TOP:x},0x{STACK_SIZE:x},0x{STACK_TOP - STACK_SIZE:x},0x0',
             f'executable_file=0x1000000,0x{sm.st_ino:x}', f'dyld_file=0x1000000,0x{dm.st_ino:x}',
             f'executable_cdhash={cdhash.hex()}', f'executable_boothash={boothash.hex()}',
             'th_port=0x103', 'security_config=0x0']
    strs = b''
    offs = []
    for s in argv + envp + apple:
        offs.append(len(strs)); strs += s.encode() + b'\0'
    sp = (STACK_TOP - len(strs) - 64) & ~0xf
    strbase = sp
    P.wr(strbase, strs)
    ptrs = [main_mh, len(argv)] + [strbase + o for o in offs[:len(argv)]] + [0] + \
           [strbase + o for o in offs[len(argv):len(argv) + len(envp)]] + [0] + \
           [strbase + o for o in offs[len(argv) + len(envp):]] + [0]
    sp = (strbase - 8 * len(ptrs) - 16) & ~0xf
    P.wr(sp, b''.join(struct.pack('<Q', v) for v in ptrs))
    mu.reg_write(UC_ARM64_REG_SP, sp)
    tsd = P.find_free(0x4000); P.map_anon(tsd, 0x4000, UC_PROT_READ | UC_PROT_WRITE, 'tsd0')
    mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, 0)
    pc0 = dyld_entry + dyld_slide
    print(f'launchd mh {main_mh:#x}, dyld mh {dyld_mh:#x}, entry {pc0:#x}, sp {sp:#x}, commpage caps {caps:#x}')

    import emu27_sys
    emu27_sys.E = sys.modules[__name__]      # one Stop class whether run as __main__ or imported
    from emu27_sys import Syscalls
    S = Syscalls(P)
    if a.child:
        S.replay_shared_region(a.sr_file)   # the child is exec'd into the existing region
        S.child_fds()
        import emu27_sys as _s0
        _s0.load_state(S, a.pid)
    if a.root_rw:
        import emu27_sys as _s
        _s.ROOT_MNT.update(flags=0x1480d000, **{'from': b'/dev/emmcroot0'})

    def on_intr(uc, no, _):
        pc = uc.reg_read(UC_ARM64_REG_PC)
        if no == 2:                                       # svc: PC is after the svc
            try:
                S.dispatch()
            except Switch as e:
                P.switch = str(e); uc.emu_stop()
            except Stop as e:
                P.stop_reason = str(e); uc.emu_stop()
            except UcError as e:
                P.stop_reason = (f'emulator: {e} inside syscall x16={uc.reg_read(UC_ARM64_REG_X16):#x} '
                                 f'x0={uc.reg_read(UC_ARM64_REG_X0):#x} x1={uc.reg_read(UC_ARM64_REG_X1):#x} at {P.where(pc - 4)}')
                uc.emu_stop()
            return
        if no == 1:                                       # undefined instruction at PC
            w = struct.unpack('<I', P.rd(pc, 4))[0]
            if S.emulate_lse(pc, w):
                uc.reg_write(UC_ARM64_REG_PC, pc + 4)
                return
            fm = [f'{pth}+{off + pc - s:#x}' for s, e, pth, off in P.filemaps if s <= pc < e]
            P.stop_reason = f'UNDEFINED INSTRUCTION (SIGILL) pc={pc:#x} word={w:08x} at {P.where(pc)} file {fm[-1] if fm else "?"}'
            uc.emu_stop(); return
        if no == 7:
            w = struct.unpack('<I', P.rd(pc, 4))[0]
            P.stop_reason = f'BRK (SIGTRAP) pc={pc:#x} word={w:08x} at {P.where(pc)}'
            uc.emu_stop(); return
        P.stop_reason = f'exception {no} at pc={pc:#x} {P.where(pc)}'
        uc.emu_stop()

    def on_unmapped(uc, access, addr, size, value, _):
        pc = uc.reg_read(UC_ARM64_REG_PC)
        if P.mwl_pending:
            try:
                if emu27_sys.mwl_fault2(P, addr):
                    P.resume = True                  # page filled: restart at this PC outside the hook
                    return False
            except Stop as e:
                P.stop_reason = str(e)
                return False
        kind = {UC_MEM_READ_UNMAPPED: 'read', UC_MEM_WRITE_UNMAPPED: 'write', UC_MEM_FETCH_UNMAPPED: 'fetch',
                UC_MEM_WRITE_PROT: 'write-protected', UC_MEM_READ_PROT: 'read-protected', UC_MEM_FETCH_PROT: 'fetch-protected'}.get(access, access)
        P.stop_reason = f'MEMORY FAULT (SIGSEGV/SIGBUS) {kind} {addr:#x} size {size} pc={pc:#x} at {P.where(pc)}'
        return False

    mu.hook_add(UC_HOOK_INTR, on_intr)
    mu.hook_add(UC_HOOK_MEM_INVALID, on_unmapped)
    P.stop_reason = None
    P.resume = False
    P.switch = None
    import emu27_sched
    emu27_sched.init(P, S)
    t0 = time.time()
    pc = pc0
    while True:
        try:
            mu.emu_start(pc, 0, count=a.max_insns)
        except UcError as e:
            if P.resume:
                P.resume = False
                pc = mu.reg_read(UC_ARM64_REG_PC)
                continue
            if not P.stop_reason:
                P.stop_reason = f'unicorn: {e} pc={mu.reg_read(UC_ARM64_REG_PC):#x} {P.where(mu.reg_read(UC_ARM64_REG_PC))}'
        if P.switch and not P.stop_reason:
            why, P.switch = P.switch, None
            try:
                pc = emu27_sched.next_thread(P, S, why)
            except Stop as e:
                P.stop_reason = str(e)
                break
            continue
        break
    print(f'\n=== stopped after {time.time() - t0:.1f} s, {P.syscalls} syscalls: {P.stop_reason}')
    regs = [mu.reg_read(getattr(__import__("unicorn.arm64_const", fromlist=["x"]), f"UC_ARM64_REG_X{i}")) for i in range(29)]
    fp, lr, sp = mu.reg_read(UC_ARM64_REG_FP), mu.reg_read(UC_ARM64_REG_LR), mu.reg_read(UC_ARM64_REG_SP)
    print(' '.join(f'x{i}={v:#x}' for i, v in enumerate(regs)))
    print(f'fp={fp:#x} lr={lr:#x} ({P.where(lr)}) sp={sp:#x}')
    print('backtrace:')
    f = fp
    for _ in range(24):
        try:
            nf, ret = P.r64(f), P.r64(f + 8)
        except UcError:
            break
        if not ret:
            break
        print(f'  {ret:#x} {P.where(ret)}')
        if nf <= f:
            break
        f = nf
    if P.lse:
        print('LSE/LDAPR emulated (pc: count):', ', '.join(f'{P.where(k)}:{v}' for k, v in list(P.lse.items())[:20]))
    if P.sr_slide is not None:
        print(f'shared region slide {P.sr_slide:#x}')


if __name__ == '__main__':
    main()
