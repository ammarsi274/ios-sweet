"""System calls and Mach traps for emu27.py, each answered the way xnu-12377 (DRG) answers pid 1.
Any number not handled here stops the run (Stop) with its name: add it only after reading the kernel's code."""
import os, struct, stat as st, time
from unicorn import UcError
from unicorn.arm64_const import *
import emu27 as E

X = [getattr(__import__('unicorn.arm64_const', fromlist=['x']), f'UC_ARM64_REG_X{i}') for i in range(31)]
ENOENT, EBADF, ENOMEM, EINVAL, ENOTSUP, ENOTDIR, EISDIR, ENOSYS, EPERM, ESRCH = 2, 9, 12, 22, 45, 20, 21, 78, 1, 3
NZCV_C = 1 << 29

# Root fs device: boot #7 log 'BSD root: emmcroot0, major 1, minor 0', 'hfs: mounted iOSRoot on device b(1, 0)';
# DRG HFS va_fsid = f_fsid.val[0] = hfs_raw_dev = makedev(1, 0). Typenum: drg_hfs_iokit.c vfs_fsadd with
# VFS_TBLNOTYPENUM takes the first free number from fstypenumstart = FT_BINDFS + 1 = 24.
ROOT_DEV = 0x01000000
HFS_TYPENUM = 24
ROOT_MNT = {'flags': 0x480d001, 'from': b'root_device'}

def stat_blob(s):
    def ts(t): return struct.pack('<qq', int(t), int((t % 1) * 1e9))
    b = struct.pack('<iHHQIIi4x', ROOT_DEV, s.st_mode, min(s.st_nlink, 0xffff), s.st_ino, s.st_uid, s.st_gid, 0)
    b += ts(s.st_atime) + ts(s.st_mtime) + ts(s.st_ctime) + ts(s.st_mtime)
    b += struct.pack('<qqiIIi2q', s.st_size, s.st_blocks, 4096, 0, 0, 0, 0, 0)
    assert len(b) == 144
    return b


class Syscalls:
    def __init__(self, P):
        self.P = P
        self.mu = P.mu
        import emu27_ipc as IPC
        IPC.E = E
        self.space = IPC.Space(self)                # port names and rights (emu27_ipc.py)
        self.trace = P.a.trace_syscalls

    def arg(self, i): return self.mu.reg_read(X[i])

    def ret(self, v, err=0):
        mu = self.mu
        pstate = mu.reg_read(UC_ARM64_REG_NZCV)
        if err:
            mu.reg_write(X[0], err); mu.reg_write(UC_ARM64_REG_NZCV, pstate | NZCV_C)
        else:
            mu.reg_write(X[0], v & (2**64 - 1)); mu.reg_write(UC_ARM64_REG_NZCV, pstate & ~NZCV_C)
        return v, err

    def note(self, s):
        print(s); self.P.log.append(s)

    def dispatch(self):
        P = self.P
        P.syscalls += 1
        num = self.mu.reg_read(X[16])
        if num >= 2**63: num -= 2**64
        pc = self.mu.reg_read(UC_ARM64_REG_PC) - 4
        if num < 0:
            name = E.MACH_NAMES.get(-num, '?')
            fn = getattr(self, f'mach_{name}', None)
            if fn is None:
                raise E.Stop(f'unhandled Mach trap {num} ({name}) at {P.where(pc)} x0={self.arg(0):#x} x1={self.arg(1):#x} x2={self.arg(2):#x}')
            r = fn()
            if self.trace: print(f'  mach {name}(...) -> {self.mu.reg_read(X[0]):#x}  [{P.where(pc)}]')
            return
        if num == 0x80000000:                           # platform_syscall (osfmk/arm64/machine_routines.c)
            code = self.arg(3) & 0xffffffff
            if code == 2:                               # thread_set_cthread_self -> TPIDRRO_EL0
                self.mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, self.arg(0))
            elif code == 3:
                self.mu.reg_write(X[0], self.mu.reg_read(UC_ARM64_REG_TPIDRRO_EL0))
            if self.trace: print(f'  platform_syscall code {code} x0={self.arg(0):#x}  [{P.where(pc)}]')
            return
        if num == 0:                                    # indirect syscall
            raise E.Stop('indirect syscall 0')
        name = E.BSD_NAMES.get(num, '?')
        fn = getattr(self, f'sys_{name}', None)
        if fn is None and name.startswith('sys_'):
            fn = getattr(self, f'sys_{name[4:]}', None)
        if fn is None:
            raise E.Stop(f'unhandled syscall {num} ({name}) at {P.where(pc)} x0={self.arg(0):#x} x1={self.arg(1):#x} x2={self.arg(2):#x} x3={self.arg(3):#x}')
        args = [self.arg(i) for i in range(8)]          # arm64: up to 8 register arguments
        co = fn.__func__.__code__
        v, err = fn(*(args if co.co_flags & 4 else args[:co.co_argcount - 1]))
        if self.trace or err:
            print(f'  {name}({", ".join(hex(a) for a in args[:4])}) -> {"errno %d" % err if err else hex(v & (2**64-1))}  [{P.where(pc)}]')

    # ------------------------------------------------------------ Mach traps (osfmk/kern/syscall_sw.c)
    # Port names: opaque per-task names; fixed here (task 0x203, thread 0x103 = apple th_port, host 0x307).
    def mret(self, v): self.mu.reg_write(X[0], v & (2**64 - 1))
    def mach_task_self_trap(self): self.mret(0x203)
    def mach_thread_self_trap(self): self.mret(0x103)
    def mach_host_self_trap(self): self.mret(0x307)
    def mach_mach_reply_port(self):
        self.mret(self.space.add('recv', type='REPLY_PORT'))
    def mach_thread_get_special_reply_port(self):
        self.mret(self.space.add('recv', type='SPECIAL_REPLY_PORT'))
    def mach__kernelrpc_mach_port_allocate_trap(self):
        # mach_port_allocate: MACH_PORT_RIGHT_RECEIVE 1 / PORT_SET 3 / DEAD_NAME 4, else KERN_INVALID_VALUE
        if self.arg(0) & 0xffffffff != 0x203: return self.mret(0x10000003)
        kind = {1: 'recv', 3: 'pset', 4: 'dead'}.get(self.arg(1) & 0xffffffff)
        if kind is None: return self.mret(18)
        n = self.space.add(kind, type='PORT', members=[]) if kind == 'pset' else self.space.add(kind, type='PORT')
        self.P.w32(self.arg(2), n); self.mret(0)
    def mach__kernelrpc_mach_port_construct_trap(self):
        if self.arg(0) & 0xffffffff != 0x203: return self.mret(0x10000003)   # port_name_to_current_task_noref
        import emu27_ipc as IPC
        kr, n = IPC.construct(self, self.arg(1), self.arg(2))
        if kr == 0: self.P.w32(self.arg(3), n)
        self.mret(kr)
    def mach__kernelrpc_mach_port_type_trap(self):
        # mach_port_type: NULL -> KERN_INVALID_NAME (15), DEAD (~0) -> DEAD_NAME, missing -> KERN_INVALID_NAME;
        # type = right bits (SEND 0x10000, RECEIVE 0x20000, SEND_ONCE 0x40000, PORT_SET 0x80000, DEAD 0x100000)
        # | request bits (dead-name/port-destroyed requests are not tracked yet: stop if one was made)
        if self.arg(0) & 0xffffffff != 0x203: return self.mret(0x10000003)
        name = self.arg(1) & 0xffffffff
        if name == 0: return self.mret(15)
        if name == 0xffffffff: self.P.w32(self.arg(2), 0x100000); return self.mret(0)
        e = self.space.lookup(name)
        if e is None: return self.mret(15)
        if e.get('requests'): raise E.Stop(f'mach_port_type {name:#x} with notification requests: not modelled')
        t = {'recv': 0x20000 | (0x10000 if e.get('send') else 0), 'send': 0x10000, 'sonce': 0x40000,
             'pset': 0x80000, 'dead': 0x100000}[e['kind']]
        self.P.w32(self.arg(2), t); self.mret(0)
    def mach__kernelrpc_mach_port_request_notification_trap(self):
        import emu27_ipc as IPC
        self.mret(IPC.request_notification(self))
    def mach__exclaves_ctl_trap(self):
        # osfmk/kern/exclaves.c: DRG config_exclaves.h NCONFIG_EXCLAVES 0 -> KERN_NOT_SUPPORTED (46)
        self.note(f'  _exclaves_ctl_trap(op {self.arg(1):#x}) -> KERN_NOT_SUPPORTED (no CONFIG_EXCLAVES on DRG)')
        self.mret(46)
    def mach_mach_generate_activity_id(self):     # osfmk/kern/ipc_misc? (kern/task_ident): ids from a counter, copyout to x2
        self.__dict__.setdefault('act_id', 0x1000); self.act_id += self.arg(1) & 0xffffffff
        self.P.w64(self.arg(2), self.act_id); self.mret(0)
    def mach__kernelrpc_mach_port_deallocate_trap(self): self.mret(0)
    def mach__kernelrpc_mach_port_mod_refs_trap(self): self.mret(0)
    def mach__kernelrpc_mach_port_destruct_trap(self): self.mret(0)
    def mach__kernelrpc_mach_port_insert_right_trap(self): self.mret(0)
    def mach__kernelrpc_mach_port_guard_trap(self): self.mret(0)
    def mach__kernelrpc_mach_port_unguard_trap(self): self.mret(0)
    def mach__kernelrpc_mach_vm_allocate_trap(self):
        P = self.P
        addrp, size, flags = self.arg(1), self.arg(2), self.arg(3)
        size = (size + 0x3fff) & ~0x3fff
        a = P.r64(addrp) if not (flags & 1) else P.find_free(size)     # VM_FLAGS_ANYWHERE = 1
        if not (flags & 1) and P.overlaps(a, a + size) and not (flags & 0x4000):
            self.mret(3); return                         # KERN_NO_SPACE
        P.map_anon(a, size, 3, 'vm_allocate'); P.w64(addrp, a); self.mret(0)
    def mach__kernelrpc_mach_vm_deallocate_trap(self):
        a, size = self.arg(1), self.arg(2)
        self.P.unmap(a, a + ((size + 0x3fff) & ~0x3fff)); self.mret(0)
    def mach__kernelrpc_mach_vm_protect_trap(self):
        P = self.P
        a, size, setmax, prot = self.arg(1), self.arg(2), self.arg(3), self.arg(4)
        size = (size + 0x3fff) & ~0x3fff
        if E.SR_BASE <= a < E.SR_BASE + E.SR_SIZE:
            self.note(f'  vm_protect IN SHARED REGION {a:#x}+{size:#x} max {setmax} prot {prot:#x} from {P.where(self.mu.reg_read(UC_ARM64_REG_LR))}')
        if not setmax: self.protect(a, size, self.prot(prot))
        self.mret(0)

    # ------------------------------------------------------------ process / identity
    def sys_nosys(self, *a): return self.ret(0, ENOSYS)
    def sys_enosys(self, *a):
        self.note(f'  enosys: syscall {self.mu.reg_read(X[16])} (DRG 0924 logs it)'); return self.ret(0, ENOSYS)
    def sys_sys_crossarch_trap(self, name, *a):        # bsd/kern/kern_crossarch.c
        return self.ret(0, EINVAL if (name & 0xffffffff) > 1 else ENOTSUP)
    def sys_getpid(self, *a): return self.ret(self.P.a.pid)
    def sys_getppid(self, *a): return self.ret(self.P.a.ppid)
    def sys_getuid(self, *a): return self.ret(0)
    def sys_geteuid(self, *a): return self.ret(0)
    def sys_getgid(self, *a): return self.ret(0)
    def sys_getegid(self, *a): return self.ret(0)
    def sys_issetugid(self, *a): return self.ret(0)
    def sys_thread_selfid(self, *a): return self.ret(0x100)

    def sys_exit(self, code, *a):
        for a_, size, parent in getattr(self, 'shared_maps', []):    # shared named-entry pages, for the parent
            self.P.mu.mem_protect(a_, size, 3)
            open(f'/root/emu-shared-{parent:#x}.bin', 'wb').write(self.P.rd(a_, size))
            self.note(f'  [exit] shared pages {parent:#x}+{size:#x} saved for the parent')
        raise E.Stop(f'exit({code})')

    def sys_terminate_with_payload(self, pid, ns, code, payload, plen, reason, *a):
        raise E.Stop(f'terminate_with_payload ns {ns} code {code:#x} reason "{self.P.cstr(reason) if reason else ""}"')

    def sys_abort_with_payload(self, ns, code, payload, plen, reason, flags):
        raise E.Stop(f'abort_with_payload ns {ns} code {code:#x} reason "{self.P.cstr(reason) if reason else ""}"')

    # ------------------------------------------------------------ POSIX named semaphores (bsd/kern/posix_sem.c)
    # sem_open returns a descriptor index (retval = indx); without O_CREAT a name not in the cache is ENOENT.
    def sys_sem_open(self, name, oflag, mode, value, *a):
        n = self.P.cstr(name); sems = self.__dict__.setdefault('sems', {})
        print(f'  sem_open("{n}", oflag {oflag:#x}, value {value})')
        if n not in sems:
            if not oflag & 0x200: return self.ret(0, ENOENT)       # O_CREAT
            sems[n] = {'value': value & 0xffffffff}
        elif oflag & 0x200 and oflag & 0x800: return self.ret(0, 17)   # O_CREAT|O_EXCL -> EEXIST
        return self.ret(self.newfd({'path': 'sem:' + n, 'host': None, 'dir': False, 'pos': 0, 'sem': sems[n]}))
    def sys_sem_close(self, sem, *a): return self.sys_close(sem)
    def sys_sem_unlink(self, name, *a):
        return self.ret(0) if self.__dict__.setdefault('sems', {}).pop(self.P.cstr(name), None) else self.ret(0, ENOENT)
    def sys_sem_post(self, sem, *a):
        o = self.fileobj(sem)
        if not o or 'sem' not in o: return self.ret(0, 22)
        o['sem']['value'] += 1; return self.ret(0)
    def sys_sem_trywait(self, sem, *a):
        o = self.fileobj(sem)
        if not o or 'sem' not in o: return self.ret(0, 22)
        if o['sem']['value'] == 0: return self.ret(0, 35)          # EAGAIN
        o['sem']['value'] -= 1; return self.ret(0)
    def sys_sem_wait(self, sem, *a):
        o = self.fileobj(sem)
        if o and 'sem' in o and o['sem']['value'] == 0: raise E.Stop('sem_wait would block')
        return self.sys_sem_trywait(sem)
    sys_sem_wait_nocancel = sys_sem_wait

    # ------------------------------------------------------------ files
    def newfd(self, obj):
        fd = 0                                          # fdalloc(): lowest free descriptor
        while fd in self.P.fds: fd += 1
        self.P.fds[fd] = obj
        return fd

    def _open(self, path, flags):
        P = self.P
        ov = ovl_get(self, path)
        if ov is not None:
            if ov['type'] == 'dir':
                return {'path': os.path.normpath(path), 'host': None, 'dir': True, 'pos': 0, 'ovl': True}, 0
            return {'path': ovl_norm(self, path), 'host': None, 'dir': False, 'pos': 0, 'ovlf': ov, 'acc': 0}, 0
        try:
            hp = P.host(path, follow=not (flags & 0x100))   # O_NOFOLLOW
        except OSError as e:
            return None, e.errno
        if not os.path.lexists(hp):
            return None, ENOENT
        try:
            s_ = os.stat(hp); P.inodes[(ROOT_DEV, s_.st_ino)] = os.path.normpath(path)
        except OSError:
            pass
        if os.path.isdir(hp):
            return {'path': path, 'host': hp, 'dir': True, 'pos': 0}, 0
        return {'path': path, 'host': hp, 'dir': False, 'pos': 0, 'f': open(hp, 'rb')}, 0

    def sys_open(self, path, flags, mode, *a):
        p = self.P.cstr(path)
        if p.rstrip('/') == '/dev':                     # the devfs root directory
            return self.ret(self.newfd({'path': '/dev', 'host': None, 'dir': True, 'pos': 0, 'devfs': True}))
        if p.startswith('/dev/'):                       # devfs (bsd/miscfs/devfs): character devices
            dev = p[5:]
            if dev == 'emmcroot0':                      # spec_open VBLK: vfs_mountedon (the root is on it) -> EBUSY
                return self.ret(0, 16)
            if dev not in ('null', 'console', 'zero', 'random', 'urandom'):
                raise E.Stop(f'open("{p}"): device not modelled')
            return self.ret(self.newfd({'path': p, 'host': None, 'dir': False, 'pos': 0, 'dev': dev}))
        if flags & 3 or flags & 0x200:
            return self.ret(*ovl_open_write(self, p, flags, mode))
        o, err = self._open(p, flags)
        if err: return self.ret(0, err)
        return self.ret(self.newfd(o))
    sys_open_nocancel = sys_open

    def sys_openat(self, dirfd, path, flags, mode, *a):
        p = self.P.cstr(path)
        if not p.startswith('/') and (dirfd & 0xffffffff) != 0xfffffffe:      # not AT_FDCWD
            d = self.fileobj(dirfd & 0xffffffff)
            if d is None or not d['dir']: return self.ret(0, ENOTDIR if d else EBADF)
            full = d['path'].rstrip('/') + '/' + p
            o, err = self._open(full, flags)
            if err: return self.ret(0, err)
            o['path'] = os.path.normpath(full)
            return self.ret(self.newfd(o))
        return self.sys_open(path, flags, mode)
    sys_openat_nocancel = sys_openat

    def sys_close(self, fd, *a):
        o = self.P.fds.pop(fd, None)
        if o is None: return self.ret(0, EBADF)
        if o.get('f'): o['f'].close()
        if o.get('pipe'):
            o['pipe']['readers' if o['end'] == 'r' else 'writers'] -= 1
        return self.ret(0)
    sys_close_nocancel = sys_close

    def fileobj(self, fd):
        o = self.P.fds.get(fd)
        return o

    def sys_pread(self, fd, buf, n, off, *a):
        o = self.fileobj(fd)
        if o is None or o['dir']: return self.ret(0, EBADF)
        o['f'].seek(off); d = o['f'].read(n)
        self.P.wr(buf, d)
        return self.ret(len(d))
    sys_pread_nocancel = sys_pread

    def sys_read(self, fd, buf, n, *a):
        o = self.fileobj(fd)
        if o is not None and o.get('ovlf') is not None:
            d = bytes(o['ovlf']['data'][o['pos']:o['pos'] + n]); o['pos'] += len(d)
            self.P.wr(buf, d); return self.ret(len(d))
        if o is not None and o.get('pipe'):            # pipe read end: buffered bytes, EOF once writers are gone
            pp = o['pipe']
            if o['end'] != 'r': return self.ret(0, EBADF)
            if not pp['buf']:
                if pp['writers'] == 0: return self.ret(0)
                raise E.Stop('read on an empty pipe with a live writer (would block): not modelled')
            d = bytes(pp['buf'][:n]); del pp['buf'][:n]
            self.P.wr(buf, d); return self.ret(len(d))
        if o is not None and o.get('dev'):
            if o['dev'] in ('null', 'console'): return self.ret(0)
            self.P.wr(buf, b'\0' * n); return self.ret(n)
        if o is None or o['dir']: return self.ret(0, EBADF)
        o['f'].seek(o['pos']); d = o['f'].read(n); o['pos'] += len(d)
        self.P.wr(buf, d)
        return self.ret(len(d))
    sys_read_nocancel = sys_read

    def sys_lseek(self, fd, off, whence, *a):
        o = self.fileobj(fd)
        if o is None: return self.ret(0, EBADF)
        if off >= 2**63: off -= 2**64
        size = os.path.getsize(o['host'])
        o['pos'] = [off, o['pos'] + off, size + off][whence]
        return self.ret(o['pos'])

    def sys_write(self, fd, buf, n, *a):
        d = self.P.rd(buf, n)
        o = self.fileobj(fd)
        if o is not None and o.get('ovlf') is not None:
            if not o['acc'] & 3: return self.ret(0, EBADF)
            data = o['ovlf']['data']
            pos = len(data) if o.get('append') else o['pos']
            if pos > len(data): data.extend(bytes(pos - len(data)))
            data[pos:pos + n] = d; o['pos'] = pos + n
            return self.ret(n)
        if o is not None and o.get('pipe'):
            if o['end'] != 'w': return self.ret(0, EBADF)
            if o['pipe']['readers'] == 0: raise E.Stop('write to a pipe without readers (SIGPIPE): not modelled')
            o['pipe']['buf'] += d; return self.ret(n)
        if o is not None and o.get('dev') == 'console':
            self.note('[console] ' + d.decode('utf-8', 'replace').rstrip()); return self.ret(n)
        if o is not None and o.get('dev'):
            return self.ret(n)
        if fd in (1, 2):
            self.note(f'[launchd fd{fd}] ' + d.decode('utf-8', 'replace').rstrip())
            return self.ret(n)
        raise E.Stop(f'write to fd {fd}: not modelled')
    sys_write_nocancel = sys_write

    def _stat(self, path, follow, ub):
        ov = ovl_get(self, path)
        if ov is not None:
            self.P.wr(ub, ovl_stat(ov)); return self.ret(0)
        if path.startswith('/dev/') or path.rstrip('/') == '/dev':
            b = devfs_stat(path)
            if b is None: return self.ret(0, ENOENT)
            self.P.wr(ub, b); return self.ret(0)
        try:
            hp = self.P.host(path, follow=follow)
            s = os.stat(hp) if follow else os.lstat(hp)
            self.P.inodes[(ROOT_DEV, s.st_ino)] = os.path.normpath(path)
        except OSError as e:
            return self.ret(0, e.errno if e.errno else ENOENT)
        b = bytearray(stat_blob(s))
        m = self.__dict__.get('meta', {}).get(os.path.normpath(path))
        if m:                                            # chmod/chown done in this run (root image untouched)
            if 'mode' in m: struct.pack_into('<H', b, 4, (s.st_mode & ~0o7777) | m['mode'])
            if 'uid' in m: struct.pack_into('<I', b, 16, m['uid'])
            if 'gid' in m: struct.pack_into('<I', b, 20, m['gid'])
        self.P.wr(ub, bytes(b))
        return self.ret(0)

    def sys_stat64(self, path, ub, *a): return self._stat(self.P.cstr(path), True, ub)
    def sys_lstat64(self, path, ub, *a): return self._stat(self.P.cstr(path), False, ub)
    def sys_sys_fstat64(self, fd, ub, *a):
        o = self.fileobj(fd)
        if o is None: return self.ret(0, EBADF)
        if o.get('ovlf') is not None:
            self.P.wr(ub, ovl_stat(o['ovlf'])); return self.ret(0)
        if o.get('dev'):
            # devfs_getattr: mode = dn_mode | S_IFCHR, rdev = v_rdev, uid root, gid wheel, nlink 1, size 0,
            # iosize MAXPHYSIO = MAXPHYS 64 KiB (bsd/arm/param.h); devfs_vfsops.c nodes: console makedev(0,0) 0622
            DEVS = {'console': (0, 0o622, 2), 'null': (makedev_(3, 2), 0o666, 3), 'zero': (makedev_(3, 3), 0o666, 4)}
            if o['dev'] not in DEVS: raise E.Stop(f'fstat of /dev/{o["dev"]}: not modelled')
            rdev, mode, ino = DEVS[o['dev']]
            b = struct.pack('<iHHQIIi4x', 0x1000013, 0o20000 | mode, 1, ino, 0, 0, rdev)
            b += struct.pack('<qq', 1796266999, 0) * 4
            b += struct.pack('<qqiIIi2q', 0, 0, 0x10000, 0, 0, 0, 0, 0)
            self.P.wr(ub, b); return self.ret(0)
        self.P.wr(ub, stat_blob(os.stat(o['host'])))
        return self.ret(0)
    sys_fstat64 = sys_sys_fstat64

    def sys_fstatat64(self, dirfd, path, ub, flag, *a):
        p = self.P.cstr(path)
        if not p.startswith('/'):
            raise E.Stop(f'fstatat64 relative path "{p}": not modelled')
        return self._stat(p, not (flag & 0x20), ub)       # AT_SYMLINK_NOFOLLOW

    def sys_fsgetpath(self, buf, size, fsidp, objid, *a):
        """vfs_syscalls.c fsgetpath -> build_path: path of (fsid, object id); length includes the NUL."""
        dev = struct.unpack('<i', self.P.rd(fsidp, 4))[0]
        path = self.P.inodes.get((dev & 0xffffffff, objid))
        if path is None:
            raise E.Stop(f'fsgetpath for unknown object {dev:#x}/{objid:#x}')
        b = path.encode() + b'\0'
        if len(b) > size: return self.ret(0, 63)        # ENAMETOOLONG
        self.P.wr(buf, b); return self.ret(len(b))

    def sys_fcntl(self, fd, cmd, arg, *a):
        P = self.P
        o = self.fileobj(fd)
        if o is None: return self.ret(0, EBADF)
        if cmd in (1, 2):                                # F_GETFD / F_SETFD
            return self.ret(0)
        if cmd == 3 and 'oflags' in o:                   # F_GETFL: OFLAGS(f_flag), f_flag = FFLAGS(oflags) & FMASK
            return self.ret(o['oflags'] & (0x3 | 0x8 | 0x40 | 0x80 | 0x400000 | 0x4))
        if cmd == 50:                                    # F_GETPATH
            P.wr(arg, o['path'].encode() + b'\0'); return self.ret(0)
        if cmd == 48:                                    # F_NOCACHE
            return self.ret(0)
        if cmd == 97:                                    # F_ADDFILESIGS_RETURN: fsignatures {fs_file_start, fs_blob_start, fs_blob_size, ...}
            start, blob, size = struct.unpack('<3Q', P.rd(arg, 24))
            data = open(o['host'], 'rb').read(max(start + blob + size, 0) if False else None)
            limit = E.cd_code_limit(data, start + blob) if blob or start else None
            if limit is None:
                raise E.Stop('F_ADDFILESIGS_RETURN without a blob offset: not modelled')
            # The kernel returns the end of the code-signature coverage in fs_file_start.
            P.w64(arg, start + limit if False else limit)
            self.note(f'  F_ADDFILESIGS_RETURN {o["path"]} sig@{start + blob:#x} -> code limit {limit:#x}')
            return self.ret(0)
        if cmd == 98:                                    # F_CHECK_LV: DRG AMFI permissive stand-in accepts
            return self.ret(0)
        if cmd == 64:                                    # F_SETPROTECTIONCLASS -> VNOP_SETATTR -> cp_vnode_setclass
            if o.get('dev') or o.get('sock'): raise E.Stop(f'F_SETPROTECTIONCLASS on {o["path"]}: not modelled')
            klass = arg & 0x1f                           # CP_CLASS (CP_EFFECTIVE_CLASSMASK)
            isdir = o['dir']
            ok = (klass == 7 or 0 <= klass <= 4) if isdir else (1 <= klass <= 7)
            if not ok: return self.ret(0, EINVAL)       # cp_is_valid_class
            # eligible (dir/reg); cp_fs_protected: the root mount has no MNT_CPROTECT -> ENOTSUP
            self.note(f'  F_SETPROTECTIONCLASS {o["path"]} class {klass}: root not content-protected -> ENOTSUP')
            return self.ret(0, ENOTSUP)
        raise E.Stop(f'fcntl cmd {cmd} on {o["path"]}: not modelled')
    sys_fcntl_nocancel = sys_fcntl

    def sys_getentropy(self, buf, n, *a):
        out = bytearray()
        while len(out) < n:
            self.P.entropy = (self.P.entropy * 6364136223846793005 + 1442695040888963407) & (2**64 - 1)
            out += struct.pack('<Q', self.P.entropy)
        self.P.wr(buf, out[:n]); return self.ret(0)

    # ------------------------------------------------------------ memory
    def prot(self, p):
        from unicorn import UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC
        return (UC_PROT_READ if p & 1 else 0) | (UC_PROT_WRITE if p & 2 else 0) | (UC_PROT_EXEC if p & 4 else 0)

    def sys_mmap(self, addr, length, prot, flags, fd, off):
        P = self.P
        if fd >= 2**31: fd -= 2**32
        length = (length + 0x3fff) & ~0x3fff
        fixed = flags & 0x10
        if not fixed:
            addr = P.find_free(length, addr)
        if flags & 0x1000:                               # MAP_ANON
            P.map_anon(addr, length, self.prot(prot) or 1, 'anon')
            P.mu.mem_protect(addr, length, self.prot(prot) or 1) if prot else None
        else:
            o = self.fileobj(fd)
            if o is None: return self.ret(0, EBADF)
            P.map_file(addr, length, o['host'], off, self.prot(prot) or 1, o['path'].split('/')[-1])
        if not prot:
            P.mu.mem_protect(addr, length, 0)
        return self.ret(addr)

    def sys_munmap(self, addr, length, *a):
        self.P.unmap(addr, addr + ((length + 0x3fff) & ~0x3fff))
        return self.ret(0)

    def sys_mprotect(self, addr, length, prot, *a):
        P = self.P
        length = (length + 0x3fff) & ~0x3fff
        if E.SR_BASE <= addr < E.SR_BASE + E.SR_SIZE:
            self.note(f'  mprotect IN SHARED REGION {addr:#x}+{length:#x} prot {prot:#x} from {P.where(self.mu.reg_read(UC_ARM64_REG_LR))}')
        self.protect(addr, length, self.prot(prot))
        return self.ret(0)

    def protect(self, a, size, uprot):
        """Change protections; pages of a map_with_linking range not yet faulted in stay inaccessible (the pager
        fixes them up on first access whatever their protection)."""
        P = self.P
        cuts = [(pg, pg + 0x4000) for s, e, *_ in P.mwl_pending if s < a + size and a < e
                for pg in range(max(a, s) & ~0x3fff, min(a + size, e), 0x4000) if pg not in P.mwl_done]
        for s, e, *_ in P.mwl_pending:
            if s < a + size and a < e:
                for pg in range(max(a, s), min(a + size, e), 0x4000):
                    P.mwl_prot[pg] = uprot
        pos = a
        for cs, ce in sorted(cuts) + [(a + size, a + size)]:
            if cs > pos: P.mu.mem_protect(pos, cs - pos, uprot)
            pos = max(pos, ce)

    def sys_madvise(self, addr, size, advice, *a):
        """kern_mman.c madvise -> mach_vm_behavior_set. MADV_ZERO (11) = VM_BEHAVIOR_ZERO -> vm_map_zero: the
        pages read back as zeros (16 KiB map pages = hardware pages, so it is supported; unmapped holes are not
        touched here). MADV_NORMAL..MADV_CAN_REUSE (0-9) keep the contents in this model (FREE_REUSABLE may
        discard, keeping is a valid outcome). Advice outside the switch -> EINVAL."""
        advice &= 0xffffffff
        if advice == 11:
            s, e = addr & ~0x3fff, (addr + size + 0x3fff) & ~0x3fff
            for m in self.P.overlaps(s, e):
                a_, b_ = max(s, m[0]), min(e, m[1])
                self.P.mu.mem_write(a_, bytes(b_ - a_))
            return self.ret(0)
        if advice > 11 or advice == 10: return self.ret(0, EINVAL if advice > 11 else ENOTSUP)
        return self.ret(0)

    # ------------------------------------------------------------ code signing
    def sys_csops(self, pid, ops, addr, size, *a):
        """kern_proc.c csops_internal: pid 0 = self; an unknown pid ESRCH; every op is answered from that
        process's executable. Root (launchd) passes the non-self restriction."""
        P = self.P
        pid &= 0xffffffff; ops &= 0xffffffff
        if pid == 0: pid = P.a.pid
        if pid == P.a.pid:
            exe = P.a.exe
        elif pid in getattr(self, 'children', {}):
            exe = self.children[pid]['path']
        else:
            return self.ret(0, ESRCH)
        cd = launchd_cs_slot(P, 0, exe)
        if ops == 0:
            # CS_OPS_STATUS: CodeDirectory flags | CS_VALID | CS_SIGNED (DRG AMFI) | CS_PLATFORM_BINARY (root fs);
            # launchd's own value 0x24000003 = CD flags 0x2 (adhoc) | 0x24000001
            cdflags = struct.unpack_from('>I', cd, 12)[0] if cd else 0
            P.w32(addr, cdflags | 0x24000001)
            return self.ret(0)
        if ops in (11, 14):
            # CS_OPS_IDENTITY / CS_OPS_TEAMID: 8-byte fake blob header {0, htonl(len+8)} + NUL-terminated string;
            # usize < 8 ERANGE; no identity ENOENT; usize < 8 + len ERANGE after the header
            if size < 8: return self.ret(0, 34)
            ident = None
            if cd:
                if ops == 11:
                    io = struct.unpack_from('>I', cd, 20)[0]
                    ident = cd[io:].split(bytes(1))[0]
                else:
                    ver = struct.unpack_from('>I', cd, 8)[0]
                    to = struct.unpack_from('>I', cd, 48)[0] if ver >= 0x20200 else 0
                    ident = cd[to:].split(bytes(1))[0] if to else None
            if ident is None: return self.ret(0, ENOENT)
            ln = len(ident) + 1
            P.wr(addr, bytes(4) + struct.pack('>I', ln + 8))
            if size < 8 + ln: return self.ret(0, 34)
            P.wr(addr + 8, ident + bytes(1))
            return self.ret(0)
        if ops == 16:                                    # CS_OPS_DER_ENTITLEMENTS_BLOB: slot 7
            der = launchd_cs_slot(P, 7, exe)
            if size < 8: return self.ret(0, 34)          # ERANGE
            if der is None:
                P.wr(addr, bytes(8)); return self.ret(0)
            if size < len(der):
                P.wr(addr, bytes(4) + struct.pack('>I', len(der))); return self.ret(0, 34)
            P.wr(addr, der); return self.ret(0)
        raise E.Stop(f'csops op {ops} for pid {pid}: not modelled')
    def sys_csops_audittoken(self, pid, ops, addr, size, *a): return self.sys_csops(pid, ops, addr, size)

    # ------------------------------------------------------------ shared region
    def sys_shared_region_check_np(self, startp, *a):
        P = self.P
        if startp == 2**64 - 1:                          # DYLD_VM_END_MWL: no more map_with_linking for this process
            P.mwl_disallowed = True
            return self.ret(0)
        if P.sr_slide is None:
            return self.ret(0, ENOMEM)                   # no region yet for pid 1 (boot #7 log: errno 12)
        P.w64(startp, P.sr_start)
        hdr = P.rd(P.sr_start, 0x80)
        self.note(f'  check_np -> {P.sr_start:#x}: {hdr[:16]!r} uuid {hdr[0x58:0x68].hex()} mapping0 {[hex(m[0]) for m in sorted(P.maps) if m[2].startswith("dsc:")][:2]}')
        return self.ret(0)

    def sys_shared_region_map_and_slide_2_np(self, nfiles, files, nmaps, maps, *a):
        P = self.P
        fl = [struct.unpack('<iII', P.rd(files + 12 * i, 12)) for i in range(nfiles)]
        ml = [struct.unpack('<5Q2i', P.rd(maps + 48 * i, 48)) for i in range(nmaps)]
        max_slide = fl[0][2]
        # vm_unix.c: slide = (random % max_slide) & SLIDE_AMOUNT_MASK, added to every sms_address and sms_slide_start
        slide = P.a.slide
        assert slide < max_slide, (slide, max_slide)
        ml = [(ad + slide, sz, fo, ss, (st + slide) if ss else st, mx, ip) for ad, sz, fo, ss, st, mx, ip in ml]
        self.note(f'  map_and_slide_2: {nfiles} files, {nmaps} mappings, max slide {max_slide:#x}, kernel slide {slide:#x}')
        k = 0
        first = None
        to_slide = []
        rec = []
        for fd, cnt, sl in fl:
            if fd == -1:                                 # vm_shared_region.c: copyin from dyld's memory to an anon object
                addr, size, foff, slsize, slstart, maxp, initp = ml[k]; k += 1
                data = P.rd(foff, size)
                rec.append(('anon', addr, size, initp, data))
                P.map_anon(addr, size, 3, 'dsc:fd-1 data')
                P.wr(addr, data)
                P.mu.mem_protect(addr, (size + 0xfff) & ~0xfff, self.prot(initp & 7) or 1)
                self.note(f'    fd -1 mapping {addr:#x}+{size:#x} from user {foff:#x}')
                continue
            o = self.fileobj(fd)
            if o is None:
                raise E.Stop(f'map_and_slide_2: fd {fd} not open')
            for j in range(cnt):
                addr, size, foff, slsize, slstart, maxp, initp = ml[k]; k += 1
                a = addr                                 # already slid above (the kernel's fix-up)
                if not (E.SR_BASE <= a and a + size <= E.SR_BASE + E.SR_SIZE):
                    raise E.Stop(f'mapping {a:#x}+{size:#x} outside the shared region (kernel: KERN_INVALID_ARGUMENT)')
                if size == 0: continue
                if first is None: first = a
                rec.append(('file', a, size, o['host'], o['path'], foff, initp, maxp, slstart, slsize))
                if initp & 0x10:                         # VM_PROT_ZF: zero-filled anonymous memory
                    P.map_anon(a, size, self.prot(initp & 7) or 1, 'dsc:zf')
                else:
                    P.map_file(a, size, o['host'], foff, self.prot(initp & 7) or 1, 'dsc:' + o['path'].split('/')[-1])
                if maxp & 0x20:                          # VM_PROT_SLIDE: slid in the second pass
                    to_slide.append((a, size, slstart, slsize, initp))
        # vm_shared_region_map_file: a second pass slides, copying the slide info in from the user address
        # (it lies in the mappings just established)
        for a, size, slstart, slsize, initp in to_slide:
            self._dbg_slstart = slstart
            P.mu.mem_protect(a, (size + 0xfff) & ~0xfff, 3)
            self.slide_v5(a, size, P.rd(slstart, slsize), slide)
            P.mu.mem_protect(a, (size + 0xfff) & ~0xfff, self.prot(initp & 7) or 1)
        P.sr_slide = slide
        P.sr_start = E.SR_BASE + slide if first is None else min(first, E.SR_BASE + slide)
        P.sr_start = E.SR_BASE + slide
        if not P.a.child:
            import pickle
            pickle.dump(dict(slide=slide, rec=rec), open(P.a.sr_file, 'wb'))
        # cache images for reports
        self.load_cache_images()
        return self.ret(0)

    def slide_v5(self, a, size, info, slide):
        """slide5.so: the kernel's v5 arithmetic in C over the host pages of the mapping (copy-on-write mmap)."""
        import ctypes
        if not hasattr(self, '_s5'):
            self._s5 = ctypes.CDLL('/root/slide5.so')
            self._s5.slide5.restype = ctypes.c_uint64
            self._s5.slide5.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_uint64, ctypes.c_uint32]
        host = self.P.host_ptr(a)
        n = self._s5.slide5(host, size, info, len(info), slide)
        if n == 2**64 - 1:
            raise E.Stop(f'slide info version {struct.unpack_from("<I", info)[0]}: not modelled')
        self.note(f'    slid {n} pointers in {a:#x}+{size:#x}')

    def load_cache_images(self):
        P = self.P
        for line in open('/root/ios27/ranges27p.txt'):
            pass
        # image list straight from the mapped cache header
        base = P.sr_start
        hdr = P.rd(base, 0x200)
        img_off, img_cnt = struct.unpack_from('<II', hdr, 0x1c0)   # imagesOffset/imagesCount (new layout)
        if img_cnt == 0 or img_cnt > 10000:
            return
        addrs = []
        for i in range(img_cnt):
            ad, mt, ino, path_off, pad = struct.unpack_from('<QQQII', P.rd(base + img_off + 32 * i, 32))
            addrs.append((ad + P.sr_slide, P.cstr(base + path_off).split('/')[-1]))
        addrs.sort()
        for i, (ad, name) in enumerate(addrs):
            end = addrs[i + 1][0] if i + 1 < len(addrs) else ad + 0x1000000
            P.images.append((ad, end, name))

    # ------------------------------------------------------------ LSE / LDAPR (patch 0902)
    def emulate_lse(self, pc, w):
        mu, P = self.mu, self.P
        def reg(n, sp=False):
            if n == 31: return mu.reg_read(UC_ARM64_REG_SP) if sp else 0
            return mu.reg_read(X[n]) if n < 29 else mu.reg_read(UC_ARM64_REG_FP if n == 29 else UC_ARM64_REG_LR)
        def setreg(n, v):
            if n == 31: return
            mu.reg_write(X[n] if n < 29 else (UC_ARM64_REG_FP if n == 29 else UC_ARM64_REG_LR), v & (2**64 - 1))
        size = w >> 30
        nbytes = 1 << size
        mask = (1 << (8 * nbytes)) - 1
        rn, rt, rs = (w >> 5) & 31, w & 31, (w >> 16) & 31
        def rmem(addr, nb): return int.from_bytes(P.rd(addr, nb), 'little')
        def wmem(addr, nb, v): P.wr(addr, (v & ((1 << (8 * nb)) - 1)).to_bytes(nb, 'little'))
        kind = None
        if (w & 0x3fa07c00) == 0x08a07c00:              # CAS{A,L,AL}{B,H,}  (size 001000 1 L 1 Rs o0 11111 Rn Rt)
            addr = reg(rn, True); old = rmem(addr, nbytes)
            if old == reg(rs) & mask: wmem(addr, nbytes, reg(rt))
            setreg(rs, old); kind = 'CAS'
        elif (w & 0xbfa07c00) == 0x08207c00:            # CASP (0 sz 001000 0 L 1 Rs o0 11111 Rn Rt)
            nb = 8 if w & (1 << 30) else 4
            m = (1 << (8 * nb)) - 1
            addr = reg(rn, True)
            o1, o2 = rmem(addr, nb), rmem(addr + nb, nb)
            if o1 == reg(rs) & m and o2 == reg(rs + 1) & m:
                wmem(addr, nb, reg(rt)); wmem(addr + nb, nb, reg(rt + 1))
            setreg(rs, o1); setreg(rs + 1, o2); kind = 'CASP'
        elif (w & 0x3f200c00) == 0x38200000:            # LD<op>/SWP/LDAPR: size 111 0 00 A R 1 Rs o3 opc 00 Rn Rt
            o3, opc = (w >> 15) & 1, (w >> 12) & 7
            addr = reg(rn, True)
            if o3 and opc == 4:
                if rs != 31: return False
                setreg(rt, rmem(addr, nbytes)); kind = 'LDAPR'
            else:
                old = rmem(addr, nbytes); v = reg(rs) & mask
                def sx(x): return x - (1 << (8 * nbytes)) if x >> (8 * nbytes - 1) else x
                if o3:
                    if opc != 0: return False
                    new = v; kind = 'SWP'
                else:
                    new = [old + v, old & ~v, old ^ v, old | v, old if sx(old) >= sx(v) else v,
                           old if sx(old) <= sx(v) else v, max(old, v), min(old, v)][opc]
                    kind = ['LDADD', 'LDCLR', 'LDEOR', 'LDSET', 'LDSMAX', 'LDSMIN', 'LDUMAX', 'LDUMIN'][opc]
                wmem(addr, nbytes, new)
                setreg(rt, old)
        if kind is None:
            return False
        P.lse[pc] = P.lse.get(pc, 0) + 1
        return True


def _vm_map_trap(self):
    """_kernelrpc_mach_vm_map_trap(target, *addr, size, mask, flags, cur_protection): anonymous memory."""
    P = self.P
    addrp, size, mask, flags, prot = self.arg(1), self.arg(2), self.arg(3), self.arg(4), self.arg(5)
    size = (size + 0x3fff) & ~0x3fff
    if flags & 1:                                        # VM_FLAGS_ANYWHERE
        a = P.find_free(size + mask) if mask > 0x3fff else P.find_free(size)
        a = (a + mask) & ~mask
    else:
        a = P.r64(addrp)
        if P.overlaps(a, a + size) and not (flags & 0x4000):       # VM_FLAGS_OVERWRITE replaces the old mapping
            self.mret(3); return                         # KERN_NO_SPACE
    P.map_anon(a, size, self.prot(prot) or 1, f'vm_map tag {(flags >> 24) & 0xff}')
    if not prot: P.mu.mem_protect(a, size, 0)
    P.w64(addrp, a)
    self.mret(0)

Syscalls.mach__kernelrpc_mach_vm_map_trap = _vm_map_trap


def _mac_syscall(self, policy, call, arg, *a):
    """security/mac_base.c __mac_syscall -> bsd/kern/drg_amfi.c drg_sandbox_syscall / drg_amfi_syscall."""
    name = self.P.cstr(policy, 64)
    call &= 0xffffffff
    if name == 'Sandbox':
        fp = self.mu.reg_read(UC_ARM64_REG_FP)
        chain = []
        for _ in range(4):
            try:
                nf, ret = self.P.r64(fp), self.P.r64(fp + 8)
            except Exception:
                break
            chain.append(f'{ret:#x} {self.P.where(ret)}'); fp = nf
        self.note(f'  Sandbox op {call} arg {arg:#x} [{self.P.rd(arg, 32).hex()}] lr {self.P.where(self.mu.reg_read(UC_ARM64_REG_LR))} <- {chain}')
        if call not in getattr(self, 'sb_seen', set()):
            self.sb_seen = getattr(self, 'sb_seen', set()) | {call}
            self.note(f'  [kernel] DRG Sandbox: launchd op {call}')
        if call == 0x43 and self.P.a.sandbox_0930:
            # patch 0930: container expected -> copyout 0 to both flags ({u64 *expected, u64 *other}), success
            o1, o2 = struct.unpack('<QQ', self.P.rd(arg, 16))
            if o1: self.P.w64(o1, 0)
            if o2: self.P.w64(o2, 0)
            return self.ret(0)
        return self.ret(0, ENOENT if call in (4, 5, 6, 0x43) else 0)
    if name == 'AMFI':
        if call != 0x5a:
            return self.ret(0, 103)                      # ENOPOLICY
        inp, outp = struct.unpack('<2Q', self.P.rd(arg, 16))
        self.P.w64(outp, 0x02 | 0x20)
        return self.ret(0)
    return self.ret(0, 103)                              # no policy of that name

Syscalls.sys___mac_syscall = _mac_syscall


# sysctl values: each one from the DRG kernel source or its boot log; add entries only with their source.
SYSCTL = {}          # tuple(mib) or name -> bytes


def _necp_drop_dest_write(self, old, oldlenp, new, newlen):
    """necp.c sysctl_handle_necp_drop_dest_level with a new value: root passes the privilege check; newlen must be
    sizeof(struct necp_drop_dest_policy) (EINVAL); sysctl_io_opaque copies the old value out, the new one in;
    unchanged -> 0; entry_count >= 8 -> EINVAL; entries need a known level and a valid AF_INET/AF_INET6 address
    (not modelled: stops); entry_count 0 commits the zeroed policy."""
    P = self.P
    cur = SYSCTL['net.necp.drop_dest_level']
    if newlen != len(cur): return self.ret(0, EINVAL)
    if old and oldlenp:
        n = P.r64(oldlenp)
        if n < len(cur): return self.ret(0, 12)        # ENOMEM
        P.wr(old, cur); P.w64(oldlenp, len(cur))
    nv = P.rd(new, newlen)
    cnt = struct.unpack_from('<I', nv)[0]
    self.note(f'  sysctl write net.necp.drop_dest_level: entry_count {cnt}{"" if nv != cur else " (unchanged)"}')
    if nv == cur: return self.ret(0)
    if cnt >= 8: return self.ret(0, EINVAL)
    if cnt: raise E.Stop(f'net.necp.drop_dest_level write with {cnt} entries: validation/order not modelled')
    SYSCTL['net.necp.drop_dest_level'] = bytes(len(cur))
    return self.ret(0)


def _sysctl_answer(self, key, old, oldlenp, new, newlen):
    P = self.P
    if key == 'net.necp.drop_dest_level' and new and newlen:
        return _necp_drop_dest_write(self, old, oldlenp, new, newlen)
    if new and newlen:
        raise E.Stop(f'sysctl write {key}: not modelled')
    if key not in SYSCTL:
        raise E.Stop(f'sysctl {key}: value not modelled yet')
    val = SYSCTL[key]
    if isinstance(val, int):
        return self.ret(0, val)
    if oldlenp:
        have = P.r64(oldlenp)
        if old:
            if have < len(val): return self.ret(0, 12)       # ENOMEM
            P.wr(old, val)
        P.w64(oldlenp, len(val))
    return self.ret(0)


def _sysctl(self, name, namelen, old, oldlenp, new, newlen):
    mib = tuple(struct.unpack(f'<{namelen}i', self.P.rd(name, 4 * namelen)))
    if mib[:2] == (0, 3):                                     # sysctl.name2oid
        s = self.P.rd(new, newlen).split(b'\0')[0].decode()
        raise E.Stop(f'sysctl name2oid "{s}": not modelled')
    return _sysctl_answer(self, mib, old, oldlenp, new, newlen)


def _sysctlbyname(self, name, namelen, old, oldlenp, new, newlen):
    s = self.P.rd(name, namelen).split(b'\0')[0].decode()
    return _sysctl_answer(self, s, old, oldlenp, new, newlen)

Syscalls.sys_sysctl = _sysctl
Syscalls.sys_sysctlbyname = _sysctlbyname


# ---- sysctl values (source for each)
SYSCTL['security.mac.lockdown_mode_state'] = struct.pack('<i', 0)    # bsd/kern/lockdown_mode.c, NVRAM unset -> 0
NAME_OIDS = {}


def _name2oid(self, s, old, oldlenp):
    if s not in SYSCTL:
        raise E.Stop(f'sysctl name2oid "{s}": not modelled')
    oid = NAME_OIDS.setdefault(s, (0x7f000000 + len(NAME_OIDS),))
    b = struct.pack(f'<{len(oid)}i', *oid)
    self.P.wr(old, b); self.P.w64(oldlenp, len(b))
    return self.ret(0)


def _sysctl2(self, name, namelen, old, oldlenp, new, newlen):
    mib = tuple(struct.unpack(f'<{namelen}i', self.P.rd(name, 4 * namelen)))
    if mib[:2] == (0, 3):
        return _name2oid(self, self.P.rd(new, newlen).split(b'\0')[0].decode(), old, oldlenp)
    for n, o in NAME_OIDS.items():
        if o == mib:
            return _sysctl_answer(self, n, old, oldlenp, new, newlen)
    return _sysctl_answer(self, mib, old, oldlenp, new, newlen)

Syscalls.sys_sysctl = _sysctl2


# ---- signals: pid 1 starts with an empty mask and default actions (bsd/kern/kern_sig.c); stored, not delivered
def _sigprocmask(self, how, setp, osetp, *a):
    P = self.P
    cur = getattr(self, 'sigmask', 0)
    if osetp: P.w32(osetp, cur)
    if setp:
        s = struct.unpack('<I', P.rd(setp, 4))[0]
        cur = {1: cur | s, 2: cur & ~s, 3: s}[how]
    self.sigmask = cur
    return self.ret(0)

def _sigaction(self, sig, nsa, osa, *a):
    P = self.P
    acts = self.__dict__.setdefault('sigacts', {})
    if osa:
        P.wr(osa, acts.get(sig, b'\0' * 16)[:16])
    if nsa:
        acts[sig] = P.rd(nsa, 24)
    return self.ret(0)

Syscalls.sys_sigprocmask = _sigprocmask
Syscalls.sys___pthread_sigmask = _sigprocmask
Syscalls.sys_sigaction = _sigaction


def _dup2(self, fd, nfd, *a):
    o = self.P.fds.get(fd)
    if o is None: return self.ret(0, EBADF)
    self.P.fds[nfd] = dict(o)
    if o.get('host') and not o.get('dir') and not o.get('dev'):
        self.P.fds[nfd]['f'] = open(o['host'], 'rb')
    return self.ret(nfd)

def _dup(self, fd, *a):
    nfd = 0
    while nfd in self.P.fds: nfd += 1
    return _dup2(self, fd, nfd)

Syscalls.sys_sys_dup2 = _dup2
Syscalls.sys_dup2 = _dup2
Syscalls.sys_sys_dup = _dup
Syscalls.sys_dup = _dup

# kern.bootargs: sysctl_sysctl_bootargs -> sysctl_io_string (strlen + 1); the string from boot image #7's payload
SYSCTL['kern.bootargs'] = (b'debug=0xc serial=3 cpus=4 keepsyms=1 -noprogress rd=emmcroot0 emmcrw=1 drg_perf=60 '
    b'drgfb_noconsole=1 drgfb_hz=60 ignition_level=1 launchd_unsecure_cache=1 unentitled_ios_sim_launch=1 wdt=-1 '
    b'wdt_test=no_user_checkin drggpu_idle=0 msgbuf=1048576 drgusb=2\0')


_SRC_CACHE = {}

def sysctl_in_source(name):
    """True when some SYSCTL_* declaration in the kernel source names the leaf of `name` (grep, cached)."""
    leaf = name.split('.')[-1]
    if leaf not in _SRC_CACHE:
        import subprocess
        r = subprocess.run(['grep', '-rlE', '--include=*.c', '--include=*.cpp', '--include=*.h',
                            rf'SYSCTL_[A-Z0-9_]+\([^,]*,[^,]*,\s*{leaf}\s*,', E.XNU + '/bsd', E.XNU + '/osfmk',
                            E.XNU + '/security', E.XNU + '/iokit', E.XNU + '/san', E.XNU + '/libkern'],
                           capture_output=True, text=True)
        _SRC_CACHE[leaf] = bool(r.stdout.strip())
    return _SRC_CACHE[leaf]


_orig_name2oid = _name2oid

def _name2oid_checked(self, s, old, oldlenp):
    if s not in SYSCTL and not sysctl_in_source(s):
        self.note(f'  sysctl "{s}": no such OID in the DRG kernel source -> ENOENT')
        return self.ret(0, ENOENT)
    return _orig_name2oid(self, s, old, oldlenp)

_name2oid = _name2oid_checked

# hw.osenvironment: kern_mib.c sysctl_osenvironment -> EINVAL without /chosen/osenvironment (DRG ADT has none;
# phone log "os environment : n/a")
SYSCTL['hw.osenvironment'] = EINVAL

# hw.target: sysctl_hw_generic HW_TARGET -> PEGetTargetName = ADT compatible[0] (mkadt --ios27: "N104AP"; phone log
# "hardware target : n104ap"), strlen + 1
SYSCTL['hw.target'] = b'N104AP\0'
# bsd/net/necp.c sysctl_handle_necp_drop_dest_level: sysctl_io_opaque of the static (zeroed) necp_drop_dest_policy:
# u32 entry_count + 8 x necp_drop_dest_entry {u32 level, u32 order, packed necp_policy_condition_addr (29 B)} = 40 B
SYSCTL['net.necp.drop_dest_level'] = bytes(4 + 8 * 40)
# hw.optional.arm.caps: sysctl_hw_caps, CAP_BIT_NB 92 -> 12 bytes; gARM_* set on this CPU (commpage.c with ISAR0
# 0x11120, PFR0 0x1002222, __ARM_V8_CRYPTO_EXTENSIONS__): SHA256 7, SHA1 9, AES 10, PMULL 11, AdvSIMD 49, CRC32 51.
# FP_SyncExceptions: A53/A73 FPCR trap-enable bits read as zero -> not set.
def _caps(bits, nb=92):
    b = bytearray((nb + 7) // 8)
    for n in bits: b[n >> 3] |= 1 << (n & 7)
    return bytes(b)
SYSCTL['hw.optional.arm.caps'] = _caps([7, 9, 10, 11, 49, 51])
# kern.dyld_flags: TUNABLE "dyld_flags" default 0 (no boot-arg), sysctl_handle_quad
SYSCTL['kern.dyld_flags'] = struct.pack('<Q', 0)


def _fsctl(self, path, cmd, data, options, *a):
    """vfs_syscalls.c fsctl_internal: commands it does not know go to VNOP_IOCTL; the root is DRG HFS
    (hfs_vnop_ioctl: 'h'-group HFSIOC_* only, default ENOTTY). 0x40084a6a = _IOR('J', 106, 8): defined nowhere
    in the DRG kernel -> ENOTTY."""
    p = self.P.cstr(path)
    cmd &= 0xffffffff
    if cmd == 0x40084a6a:
        self.note(f'  fsctl("{p}", {cmd:#x}) -> ENOTTY (unknown to the kernel and to HFS)')
        return self.ret(0, 25)
    raise E.Stop(f'fsctl("{p}", {cmd:#x}): not modelled')

Syscalls.sys_fsctl = _fsctl


def statfs_root():
    """struct statfs64 of / on the phone: HFS+ 'iOSRoot' on emmcroot0 (log: 'hfs: mounted iOSRoot on device b(1, 0)'),
    f_flags 0x480d001 (log: libignition 'rootfs mount flags : 0x480d001'), mntfrom 'root_device'
    (vfs_subr.c vfs_rootmountalloc_internal(vfsp, "root_device")), sizes from the r1 volume header (4096 B blocks,
    8,388,608 total, 2,693,783 free, 258,449 files). f_type: DRG HFS is added with vfs_fsadd, number not checked
    (libignition prints only the flags)."""
    b = struct.pack('<Ii5Q2iIIII', 4096, 1048576, 8388608, 2693783, 2693783, 258449 + 259355, 0x7fffffff, ROOT_DEV, HFS_TYPENUM, 0, HFS_TYPENUM, ROOT_MNT['flags'], 0)
    b += b'hfs'.ljust(16, b'\0') + b'/'.ljust(1024, b'\0') + ROOT_MNT['from'].ljust(1024, b'\0') + struct.pack('<I7I', 0, *[0] * 7)
    assert len(b) == 2168, len(b)
    return b


def _statfs64(self, path, buf, *a):
    p = self.P.cstr(path)
    if p != '/':
        raise E.Stop(f'statfs64("{p}"): not modelled')
    self.P.wr(buf, statfs_root()); return self.ret(0)

def _fstatfs64(self, fd, buf, *a):
    o = self.fileobj(fd)
    if o is None: return self.ret(0, EBADF)
    if o.get('dev'): raise E.Stop(f'fstatfs64 on /dev/{o["dev"]}: not modelled')
    self.P.wr(buf, statfs_root()); return self.ret(0)

Syscalls.sys_statfs64 = _statfs64
Syscalls.sys_fstatfs64 = _fstatfs64


def _sysctl_write_dyld_flags(self, key, old, oldlenp, new, newlen):
    """kern.dyld_flags: pid 1 may set it (sysctl_dyld_flags); commpage_update_dyld_flags -> _COMM_PAGE_DYLD_FLAGS."""
    v = struct.unpack('<Q', self.P.rd(new, 8))[0]
    SYSCTL['kern.dyld_flags'] = struct.pack('<Q', v)
    self.P.mu.mem_write(E.COMMPAGE + 0x160, struct.pack('<Q', v))
    self.note(f'  kern.dyld_flags <- {v:#x} (commpage 0x160)')
    if old and oldlenp:
        self.P.wr(old, struct.pack('<Q', 0)); self.P.w64(oldlenp, 8)
    return self.ret(0)

_plain_answer = _sysctl_answer

def _sysctl_answer2(self, key, old, oldlenp, new, newlen):
    if new and newlen and key == 'kern.dyld_flags':
        return _sysctl_write_dyld_flags(self, key, old, oldlenp, new, newlen)
    return _plain_answer(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer2


# ---- map_with_linking_np (bsd/vm/vm_unix.c) + the dyld pager (osfmk/vm/vm_dyld_pager.c), as built for DRG:
# no HAS_APPLE_PAC, so fixup_page() handles only DYLD_CHAINED_PTR_64 (2), _64_OFFSET (6), _32 (3); any arm64e
# format hits "default: printf("%s(): unknown pointer_format %d") -> KERN_FAILURE" when the page is faulted in.
PTR_NAMES = {1: 'ARM64E', 2: '64', 3: '32', 6: '64_OFFSET', 9: 'ARM64E_USERLAND', 12: 'ARM64E_USERLAND24',
             13: 'ARM64E_SHARED_CACHE'}

def _map_with_linking(self, regions, count, link_info, link_size, *a):
    P = self.P
    count &= 0xffffffff; link_size &= 0xffffffff
    regs = [struct.unpack('<iiQQQ', P.rd(regions + 32 * i, 32)) for i in range(count)]
    info = P.rd(link_info, link_size)
    ver, psz, fmt, boff, bcnt, coff, csz, slide, imgaddr = struct.unpack_from('<IHHIIIIQQ', info, 0)
    self.note(f'  map_with_linking_np: {count} regions, info v{ver} page {psz:#x} format {fmt} '
              f'({PTR_NAMES.get(fmt, "?")}), {bcnt} binds, image {imgaddr:#x}, slide {slide:#x}')
    for fd, prot, foff, addr, size in regs:
        self.note(f'    region fd {fd} prot {prot:#x} file {foff:#x} -> {addr:#x}+{size:#x}')
    if ver != 7 or psz != 0x4000:
        raise E.Stop('map_with_linking: version/page size path not modelled')
    o = self.fileobj(regs[0][0])
    # the kernel over-maps each region from the file with the pager; pages are fixed up when first touched
    for fd, prot, foff, addr, size in regs:
        P.map_file(addr, size, o['host'], foff, 0, f'mwl {o["path"].split("/")[-1]}')
        P.mwl_pending.append((addr, addr + size, prot & 7, info, fmt))
        for pg in range(addr, addr + size, 0x4000):
            P.mwl_prot[pg] = self.prot(prot & 7)
    return self.ret(0)

Syscalls.sys_map_with_linking_np = _map_with_linking


def mwl_fault(P, addr):
    """Called on the first access to a map_with_linking page: the DRG pager's fixup_page()."""
    for i, (s, e, prot, info, fmt) in enumerate(P.mwl_pending):
        if s <= addr < e:
            if fmt not in (2, 3, 6):
                pc = P.mu.reg_read(UC_ARM64_REG_PC)
                P.log.append(f'[kernel] fixup_page(): unknown pointer_format {fmt}')
                raise E.Stop(f'DYLD PAGER FIXUP FAILURE: fixup_page(): unknown pointer_format {fmt} '
                             f'({PTR_NAMES.get(fmt, "?")}) on first access to {addr:#x} (pc {pc:#x} {P.where(pc)}); '
                             f'the kernel returns KERN_FAILURE from dyld_pager_data_request -> fault error')
            raise E.Stop(f'map_with_linking page fixup for format {fmt}: not modelled yet')
    return False


# ---- Mach messages to kernel objects (MIG). Ports: task 0x203, thread 0x103, host 0x307 (see the traps above).
MIG = {}     # msgh_id -> handler(self, port, body) -> reply body bytes (after the 24-byte header)

def _mach_msg2(self):
    P = self.P
    data, opts, bits_size, rem_loc, vouch_id, desc_rcv, rcvsize_prio, timeout = [self.arg(i) for i in range(8)]
    bits, size = bits_size & 0xffffffff, bits_size >> 32
    remote, local = rem_loc & 0xffffffff, rem_loc >> 32
    msgid = vouch_id >> 32
    rcv_size = rcvsize_prio & 0xffffffff
    msg = P.rd(data, max(size, 24))
    body = msg[24:size]
    if not (opts & 1):                                   # receive only
        rcv_name = desc_rcv >> 32
        if opts & 0x100 and timeout == 0 and not self.__dict__.get('queued', {}).get(rcv_name):
            self.note(f'  mach_msg2 poll on {rcv_name:#x}: nothing queued -> MACH_RCV_TIMED_OUT')
            self.mret(0x10004003); return
        raise E.Stop(f'mach_msg2 RECEIVE only: opts {opts:#x} rcv_name {rcv_name:#x} rcv_size {rcv_size:#x} '
                     f'timeout {timeout} (args {[hex(self.arg(i)) for i in range(8)]}) from {P.where(self.mu.reg_read(UC_ARM64_REG_LR))}')
    if self.trace:
        e_ = self.space.lookup(remote)
        self.note(f'  mach_msg2 send id {msgid:#x} to {remote:#x} ({e_.get("obj") if e_ else "?"}/{e_.get("kind") if e_ else "?"}) '
                  f'opts {opts:#x} size {size} rcv {desc_rcv >> 32:#x}')
    h = MIG.get(msgid)
    if h is None:
        raise E.Stop(f'mach_msg2 id {msgid} to port {remote:#x} (opts {opts:#x}, size {size}, body {body[:64].hex()}): MIG routine not modelled')
    reply = h(self, remote, body)
    rbits = 0x12                                         # MACH_MSG_TYPE_MOVE_SEND_ONCE remote (reply)
    if isinstance(reply, tuple):                         # (complex body,) -> MACH_MSGH_BITS_COMPLEX
        reply = reply[0]; rbits |= 0x80000000
    rsize = 24 + len(reply)
    if rsize > rcv_size:
        raise E.Stop(f'mach_msg2 id {msgid}: reply {rsize} B larger than the receive buffer {rcv_size}')
    P.wr(data, struct.pack('<IIIIII', rbits, rsize, 0, local, 0, msgid + 100) + reply)
    self.mret(0)

Syscalls.mach_mach_msg2_trap = _mach_msg2

NDR = bytes.fromhex('0000000001000000')

def mig_reply(kr, *ints, arr=None):
    """MIG reply body: NDR, RetCode, then (on success) scalar outs and an optional trimmed int array with count."""
    b = NDR + struct.pack('<I', kr & 0xffffffff)
    if kr:
        return b
    b += b''.join(struct.pack('<i', v) for v in ints)
    if arr is not None:
        b += struct.pack('<I', len(arr)) + b''.join(struct.pack('<i', v) for v in arr)
    return b

def _host_info(self, port, body):
    """osfmk/kern/host.c host_info()."""
    flavor, count = struct.unpack_from('<iI', body, 8)
    if flavor == 5:                                      # HOST_PRIORITY_INFO (count 8)
        if count < 8: return mig_reply(5)                # KERN_FAILURE
        return mig_reply(0, arr=[80, 80, 64, 31, 0, 0, 0, 79])
    raise E.Stop(f'host_info flavor {flavor}: not modelled')

MIG[200] = _host_info


def _bsdthread_register(self, threadstart, wqthread, pthsize, init_data, init_size, dq_off, *a):
    """bsd/pthread/drg_libpthread/kern/kern_support.c _bsdthread_register (DRG built-in libpthread kern)."""
    P = self.P
    KSZ = 56                                             # sizeof(struct _pthread_registration_data), packed
    if init_data:
        sz = min(KSZ, init_size)
        d = bytearray(P.rd(init_data, sz)).ljust(KSZ, b'\0')
        if struct.unpack_from('<Q', d, 0)[0] != init_size:
            return self.ret(0, EINVAL)
        tsd_off = struct.unpack_from('<I', d, 24)[0]
        maxo = pthsize - tsd_off - 8 if pthsize >= 8 and tsd_off <= pthsize - 8 else 0
        if not (pthsize >= 8 and tsd_off <= pthsize - 8): struct.pack_into('<I', d, 24, 0)
        if struct.unpack_from('<Q', d, 8)[0] > maxo: struct.pack_into('<Q', d, 8, 0)
        for o in (28, 32, 52):                            # return_to_kernel, mach_thread_self, wq_quantum offsets
            if struct.unpack_from('<I', d, o)[0] > maxo: struct.pack_into('<I', d, o, 0)
        struct.pack_into('<Q', d, 0, KSZ)
        # qos_main_thread_active() TRUE; pid 1's main thread QoS unspecified -> LEGACY (4), relpri 0
        struct.pack_into('<Q', d, 16, (1 << (8 + 4 - 1)) | 0xff)
        struct.pack_into('<Q', d, 36, E_STACK_TOP)        # stack_addr_hint = main thread stack top (arm64)
        struct.pack_into('<I', d, 44, 0)                  # pthread_mutex_default_policy: no boot-arg -> 0
        P.wr(init_data, bytes(d[:sz]))
        self.pth = dict(threadstart=threadstart, wqthread=wqthread, pthsize=pthsize, tsd=struct.unpack_from('<I', d, 24)[0],
                        mts=struct.unpack_from('<I', d, 32)[0])
    # PTHREAD_FEATURE_SUPPORTED: DISPATCHFUNC|FINEPRIO|BSDTHREADCTL|SETSELF|QOS_MAINTENANCE|QOS_DEFAULT|KEVENT|WORKLOOP|COOPERATIVE_WORKQ
    return self.ret(0x01 | 0x02 | 0x04 | 0x08 | 0x10 | 0x40000000 | 0x40 | 0x80 | 0x100)

E_STACK_TOP = 0x16fe00000
Syscalls.sys_bsdthread_register = _bsdthread_register


def mig_port_reply(name, disposition=0x11):
    """Complex MIG reply with one port: msgh_body (count 1) + mach_msg_port_descriptor_t
    {name u32, pad1 u32, pad2 u16, disposition u8, type u8 = MACH_MSG_PORT_DESCRIPTOR 0}.
    disposition 0x11 = MACH_MSG_TYPE_MOVE_SEND as seen by the receiver (kernel copyout of a send right)."""
    return (struct.pack('<I', 1) + struct.pack('<IIHBB', name, 0, 0, disposition, 0),)

def new_port(self, obj='kobject'):
    return self.space.add('send', obj=obj)

def _host_get_clock_service(self, port, body):
    """host.c host_get_clock_service -> the clock's send right (SYSTEM_CLOCK 0 / CALENDAR_CLOCK 1)."""
    clock_id = struct.unpack_from('<i', body, 8)[0]
    if clock_id not in (0, 1): return mig_reply(4)       # KERN_INVALID_ARGUMENT
    return mig_port_reply(new_port(self, obj=('clock', clock_id)))

MIG[206] = _host_get_clock_service


def _semaphore_create(self, port, body):
    """osfmk/kern/sync_sema.c semaphore_create: value >= 0, policy <= SYNC_POLICY_MAX -> new semaphore port."""
    policy, value = struct.unpack_from('<ii', body, 8)
    if value < 0 or policy > 0x7: return mig_reply(4)
    name = new_port(self)
    self.__dict__.setdefault('semas', {})[name] = value
    return mig_port_reply(name)

MIG[3418] = _semaphore_create


def _shm_open(self, name, oflag, mode, *a):
    """bsd/kern/posix_shm.c shm_open: without O_CREAT, a name nobody created -> ENOENT."""
    n = self.P.cstr(name, 256)
    shms = self.__dict__.setdefault('shms', {})
    if n in shms:
        raise E.Stop(f'shm_open("{n}") of an existing object: not modelled')
    if oflag & 0x200:                                    # O_CREAT
        raise E.Stop(f'shm_open("{n}", O_CREAT): not modelled')
    self.note(f'  shm_open("{n}", {oflag:#x}) -> ENOENT')
    return self.ret(0, ENOENT)

Syscalls.sys_shm_open = _shm_open


def _ioctl(self, fd, cmd, arg, *a):
    """vfs_vnops.c vn_ioctl FIODTYPE -> cdevsw[major].d_type (bsd/dev/arm64/conf.c: console [0] D_TTY 3,
    mm devices null/zero [3] D_DISK 2)."""
    o = self.fileobj(fd)
    if o is None: return self.ret(0, EBADF)
    cmd &= 0xffffffff
    if cmd == 0x4004667a and o.get('dev'):              # FIODTYPE
        self.P.w32(arg, 3 if o['dev'] == 'console' else 2)
        return self.ret(0)
    raise E.Stop(f'ioctl({o["path"]}, {cmd:#x}): not modelled')

Syscalls.sys_ioctl = _ioctl

# kern.boottime: struct timeval {tv_sec i64, tv_usec i32 + pad} of boot; boot #7 rebooted 2026-12-02 22:03:19
# (local, UTC-5) -> 1796266999. Only read as a timestamp.
SYSCTL['kern.boottime'] = struct.pack('<qi4x', 1796266999, 0)


def _gettimeofday(self, tp, tzp, machp, *a):
    """kern_time.c gettimeofday: copyout user64_timeval {u32-cast secs as i64, usecs}, tz, mach time; returns 0."""
    import time as _t
    secs = 1796266999 + int(self.P.syscalls)              # deterministic wall clock after boot #7's reboot time
    if tp: self.P.wr(tp, struct.pack('<qi4x', secs & 0xffffffff, 0))
    if tzp: self.P.wr(tzp, struct.pack('<ii', 0, 0))
    # clock_gettimeofday_and_absolute_time: mach_absolute_time in timebase ticks (625/12 ns per tick, 19.2 MHz);
    # the virtual uptime (uptime_ns) is the one clock every time call uses. Never 0 (mach_get_times traps on 0).
    if machp: self.P.w64(machp, max(1, uptime_ns() * 12 // 625))
    return self.ret(0)

Syscalls.sys_gettimeofday = _gettimeofday


def _mig_mach_vm_map(self, port, body):
    """mach_vm.defs mach_vm_map (4811) -> vm_user.c mach_vm_map_external; object MACH_PORT_NULL = anonymous memory.
    Request body (MIG, 4-byte packing): desc count, port descriptor (12), NDR, address Q, size Q, mask Q, flags i,
    offset Q, copy i, cur i, max i, inheritance i."""
    P = self.P
    obj = struct.unpack_from('<I', body, 4)[0]
    addr, size, mask, flags = struct.unpack_from('<QQQi', body, 24)
    off, copy, cur, mx, inh = struct.unpack_from('<Qiiii', body, 52)
    self.note(f'  mach_vm_map addr {addr:#x} size {size:#x} mask {mask:#x} flags {flags:#x} obj {obj:#x} off {off:#x} copy {copy} cur {cur} max {mx} inh {inh}')
    shared = None
    if obj != 0:
        ent = self.space.lookup(obj)
        o = ent.get('obj') if ent else None
        if not (isinstance(o, tuple) and o[0] == 'mementry'):
            raise E.Stop(f'mach_vm_map with memory object {obj:#x} ({o}): not modelled')
        # vm_map_enter_mem_object: VM_PROT_IS_MASK (0x40) intersects with the entry's protection; then the entry
        # must allow max and cur (else KERN_INVALID_RIGHT 17)
        if mx & 0x40: mx &= o[3]
        if cur & 0x40: cur &= o[3]
        mx &= ~0x40; cur &= ~0x40
        if (o[3] & mx) != mx or (o[3] & cur) != cur: return mig_reply(17)
        if off + size > o[2]: return mig_reply(1)
        shared = o
    size = (size + 0x3fff) & ~0x3fff
    if flags & 1:
        a = P.find_free(size + mask) if mask > 0x3fff else P.find_free(size)
        a = (a + mask) & ~mask
    else:
        a = addr
        if P.overlaps(a, a + size) and not (flags & 0x4000):     # VM_FLAGS_OVERWRITE
            return mig_reply(3)                                    # KERN_NO_SPACE
    P.map_anon(a, size, self.prot(cur) or 1, f'mach_vm_map tag {(flags >> 24) & 0xff}')
    if not cur: P.mu.mem_protect(a, size, 0)
    if shared:                                         # the parent's pages; launchd's copy is replayed at exit
        P.mu.mem_protect(a, size, 3)
        init = open(SHARED_INIT, 'rb').read() if os.path.exists(SHARED_INIT) else b''
        P.wr(a, (init[off:off + size]).ljust(size, bytes(1)))
        P.mu.mem_protect(a, size, self.prot(cur) or 1)
        self.__dict__.setdefault('shared_maps', []).append((a, size, shared[1] + off))
        self.note(f'  mach_vm_map of named entry {obj:#x}: parent {shared[1] + off:#x}+{size:#x} at {a:#x} (shared)')
    return NDR + struct.pack('<iQ', 0, a)

MIG[4811] = _mig_mach_vm_map


def _mig_make_memory_entry(self, port, body):
    """mach_vm.defs _mach_make_memory_entry (4817) -> vm_memory_entry.c mach_make_memory_entry_64. Request: desc
    count, parent port descriptor, NDR, size Q, offset Q, permission i. Modelled: no parent, MAP_MEM_VM_SHARE
    (0x400000) of the caller's own range, protections READ|WRITE as a mask (VM_PROT_IS_MASK 0x40): the range must
    be mapped (else KERN_INVALID_ADDRESS); size = page-rounded span. Reply: the named-entry send right, NDR, size."""
    P = self.P
    parent = struct.unpack_from('<I', body, 4)[0]
    size, off, perm = struct.unpack_from('<QQi', body, 24)
    if parent or (perm & ~0x40007f) != 0 or not perm & 0x400000:
        raise E.Stop(f'mach_make_memory_entry parent {parent:#x} perm {perm:#x}: not modelled')
    s, e = off & ~0x3fff, (off + size + 0x3fff) & ~0x3fff
    covered, a = True, s
    for m in sorted(P.overlaps(s, e)):
        if m[0] > a: covered = False; break
        a = max(a, m[1])
    if not covered or a < e:
        self.note(f'  mach_make_memory_entry VM_SHARE {off:#x}+{size:#x}: range not mapped -> KERN_INVALID_ADDRESS')
        return mig_reply(1)
    name = new_port(self, obj=('mementry', s, e - s, perm & 0x7))
    self.note(f'  mach_make_memory_entry VM_SHARE {off:#x}+{size:#x} perm {perm:#x} -> named entry {name:#x}, size {e - s:#x}')
    return (struct.pack('<I', 1) + struct.pack('<IIHBB', name, 0, 0, 0x11, 0) + NDR + struct.pack('<Q', e - s),)

MIG[4817] = _mig_make_memory_entry


def _timebase_info(self):
    """clock.c mach_timebase_info_trap -> rtclock_timebase_const: timebase_callback with the ADT timebase
    19,200,000 Hz (CNTFRQ 0x0124F800 measured): numer = 1e9, denom = 19.2e6, reduced by gcd 1.6e6 -> 625/12."""
    self.P.wr(self.arg(0), struct.pack('<II', 625, 12))
    self.mret(0)

Syscalls.mach_mach_timebase_info_trap = _timebase_info


_KSYMS = None

def sysctl_in_kernel(name):
    """True when the CI kernel (k12377-run9) has the sysctl OID: symbol _sysctl__<a_b_c> (SYSCTL_* macros)."""
    global _KSYMS
    if _KSYMS is None:
        _KSYMS = set(l.split()[-1] for l in open('/root/k9.syms') if ' _sysctl__' in l)
    return '_sysctl__' + name.replace('.', '_') in _KSYMS

def _name2oid_kernel(self, s, old, oldlenp):
    if s not in SYSCTL and not sysctl_in_kernel(s):
        self.note(f'  sysctl "{s}": not in the DRG kernel (no _sysctl__ symbol) -> ENOENT')
        return self.ret(0, ENOENT)
    return _orig_name2oid(self, s, old, oldlenp)

_name2oid = _name2oid_kernel

# bsd/dev/arm/stubs.c objc_bp_assist_cfg_np: returns KERN_FAILURE (5) as the syscall error
Syscalls.sys_objc_bp_assist_cfg_np = lambda self, *a: self.ret(0, 5)


def _restartable_register(self, port, body):
    """osfmk/kern/restartable.c task_restartable_ranges_register: one thread, first registration, ranges valid
    (length/recovery <= TASK_RESTARTABLE_OFFSET_MAX 4096, flags 0, sorted, no overlap) -> KERN_SUCCESS."""
    count = struct.unpack_from('<I', body, 8)[0]
    rs = sorted(struct.unpack_from('<QHHI', body, 12 + 16 * i) for i in range(count))   # qsort by location first
    ok = count > 0 and all(l <= 4096 and r <= 4096 and f == 0 for _, l, r, f in rs) and \
        all(rs[i][0] + rs[i][1] <= rs[i + 1][0] for i in range(count - 1))
    if getattr(self, 'rr_done', False):
        return mig_reply(46)                             # KERN_NOT_SUPPORTED (dev kernel allows re-registering: see note)
    self.rr_done = ok
    self.note(f'  task_restartable_ranges_register: {count} ranges, {"valid" if ok else "INVALID"}')
    return mig_reply(0 if ok else 4)

MIG[8000] = _restartable_register

# restartable.c task_restartable_ranges_synchronize(task == current) -> KERN_SUCCESS
MIG[8001] = lambda self, port, body: mig_reply(0)


def pager_fixup_auth64(P, page_va, info, offset_based):
    """vm_dyld_pager.c fixupPageAuth64 as patch 0930 builds it for DRG (no HAS_APPLE_PAC): signPointer() stores
    the unsigned address (the kernel's own arm_user_jop_disabled path). One 16 KiB page."""
    ver, psz, fmt, boff, bcnt, coff, csz, slide, img = struct.unpack_from('<IHHIIIIQQ', info, 0)
    binds = struct.unpack_from(f'<{bcnt}Q', info, boff)
    segc = struct.unpack_from('<I', info, coff)[0]
    seginfo = None
    for i in range(segc):
        so = coff + struct.unpack_from('<I', info, coff + 4 + 4 * i)[0]
        size, pgsz, pfmt, segoff, maxv, pcount = struct.unpack_from('<IHHQIH', info, so)
        start = img + segoff
        if start <= page_va < start + pcount * pgsz:
            seginfo = (so, start, pcount); break
    if seginfo is None:
        raise E.Stop(f'pager: no segment for {page_va:#x} ("No segment for user VA")')
    so, start, pcount = seginfo
    idx = (page_va - start) // 0x4000
    first = struct.unpack_from('<H', info, so + 22 + 2 * idx)[0]
    if first == 0xffff:
        return 0
    adj = img if offset_based else slide
    loc = page_va + first
    n = 0
    while True:
        v = P.r64(loc)
        delta = ((v >> 51) & 0x7ff) * 8
        auth, bind = v >> 63, (v >> 62) & 1
        if auth:
            if (v >> 49) & 1:                            # keys 1/3 = IB/DB: signPointer "Invalid ptr auth key"
                raise E.Stop(f'pager: B-key pointer at {loc:#x} (kernel: Invalid ptr auth key -> KERN_FAILURE)')
            if bind:
                o = v & 0xffffff
                if o >= bcnt: raise E.Stop('pager: bind ordinal out of range')
                nv = binds[o]
            else:
                nv = (v & 0xffffffff) + img
        else:
            if bind:
                o = v & 0xffffff
                if o >= bcnt: raise E.Stop('pager: bind ordinal out of range')
                add = (v >> 32) & 0x7ffff
                if add & 0x40000: add |= 0xfffffffffffc0000
                nv = (binds[o] + add) & (2**64 - 1)
            else:
                nv = (v & 0x7ffffffffff) + adj + ((v << 13) & 0xff00000000000000)
        P.w64(loc, nv); n += 1
        if not delta: break
        loc += delta
        if loc + 8 > page_va + 0x4000: raise E.Stop('pager: chain crosses the page')
    return n


def mwl_fault2(P, addr):
    for s, e, prot, info, fmt in P.mwl_pending:
        if s <= addr < e:
            pg = addr & ~0x3fff
            if pg in P.mwl_done:
                return False
            if fmt in (9, 12) and P.a.pager_0930:
                n = pager_fixup_auth64(P, pg, info, True)
                P.mwl_done.add(pg)
                P.mu.mem_protect(pg, 0x4000, P.mwl_prot.get(pg, 1))
                print(f'  pager 0930: fixed {n} pointers in {pg:#x}'); P.log.append(f'pager 0930: fixed {n} pointers in {pg:#x}')
                return True
            return mwl_fault(P, addr)
    return False

# kern_sysctl.c: strings launchd sets once (_already_set_or_not_launchd), empty until then; sysctl_handle_string
# returns strlen + 1.
LAUNCHD_STRINGS = ('kern.osproductversion', 'kern.osreleasetype', 'kern.osversion', 'kern.iossupportversion',
                   'kern.osproductversioncompat', 'kern.bootsessionuuid')
for _n in LAUNCHD_STRINGS:
    SYSCTL.setdefault(_n, b'\0')

_plain_answer2 = _sysctl_answer

def _sysctl_answer3(self, key, old, oldlenp, new, newlen):
    if new and newlen and key in LAUNCHD_STRINGS:
        if SYSCTL[key] != b'\0':
            return self.ret(0, EPERM)                    # already set
        v = self.P.rd(new, newlen).split(b'\0')[0]
        SYSCTL[key] = v + b'\0'
        self.note(f'  {key} <- "{v.decode(errors="replace")}"')
        return self.ret(0)
    return _plain_answer2(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer3

# quads pid 1 may set once (kern_sysctl.c sysctl_osvariant_status): read the old value, then store the new one
LAUNCHD_QUADS = {'kern.osvariant_status': 0}
for _n, _v in LAUNCHD_QUADS.items():
    SYSCTL.setdefault(_n, struct.pack('<Q', _v))

_plain_answer3 = _sysctl_answer

def _sysctl_answer4(self, key, old, oldlenp, new, newlen):
    if key in LAUNCHD_QUADS and new and newlen:
        cur = struct.unpack('<Q', SYSCTL[key])[0]
        if cur != 0:
            return self.ret(0, EPERM)
        if old and oldlenp:
            self.P.wr(old, SYSCTL[key]); self.P.w64(oldlenp, 8)
        v = struct.unpack('<Q', self.P.rd(new, 8))[0]
        SYSCTL[key] = struct.pack('<Q', v)
        self.note(f'  {key} <- {v:#x}')
        return self.ret(0)
    return _plain_answer3(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer4

# kern_mib.c: /chosen ephemeral-storage, use-recovery-securityd absent from the DRG ADT (mkadt.py) -> EINVAL
SYSCTL['hw.ephemeral_storage'] = EINVAL
SYSCTL['hw.use_recovery_securityd'] = EINVAL

# kern.osbuildconfig: SYSCTL_STRING osbuild_config, read from the CI kernel's data: "development"
SYSCTL['kern.osbuildconfig'] = b'development\0'


def _access(self, path, mode, *a):
    """access(): pid 1 is root (uid 0): only existence decides (X_OK needs some execute bit)."""
    p = self.P.cstr(path)
    try:
        hp = self.P.host(p)
    except OSError as e:
        return self.ret(0, e.errno)
    if not os.path.exists(hp):
        return self.ret(0, ENOENT)
    if mode & 1 and not (os.stat(hp).st_mode & 0o111):
        return self.ret(0, 13)                           # EACCES
    return self.ret(0)

def _faccessat(self, fd, path, mode, flag, *a):
    p = self.P.cstr(path)
    if not p.startswith('/'):
        raise E.Stop(f'faccessat relative "{p}": not modelled')
    return _access(self, path, mode)

def _readlink(self, path, buf, size, *a):
    p = self.P.cstr(path)
    try:
        hp = self.P.host(p, follow=False)
    except OSError as e:
        return self.ret(0, e.errno)
    if not os.path.islink(hp):
        return self.ret(0, ENOENT if not os.path.lexists(hp) else EINVAL)
    t = os.readlink(hp).encode()[:size]
    self.P.wr(buf, t)
    return self.ret(len(t))

Syscalls.sys_access = _access
Syscalls.sys_faccessat = _faccessat
Syscalls.sys_readlink = _readlink


def _host_set_atm(self, port, body):
    """host.c host_set_atm_diagnostic_flag: launchd has com.apple.private.set-atm-diagnostic-flag (its XML
    entitlements); CONFIG_ATM is built (_atm_set_diagnostic_config in the kernel), no exclaves -> KERN_SUCCESS,
    commpage _COMM_PAGE_ATM_DIAGNOSTIC_CONFIG (0x104) updated."""
    flag = struct.unpack_from('<I', body, 8)[0]
    self.P.mu.mem_write(E.COMMPAGE + 0x104, struct.pack('<I', flag))
    return mig_reply(0)

MIG[225] = _host_set_atm


def _task_set_special_port(self, port, body):
    """ipc_tt.c task_set_special_port_from_user: MACF (DRG policies have no hook) -> task_set_special_port:
    TASK_KERNEL_PORT/TASK_HOST_PORT need SIP off (lp-sip0 0x6f has CSR_ALLOW_KERNEL_DEBUGGER? not modelled),
    others -> task_set_special_port_internal = KERN_SUCCESS."""
    name = struct.unpack_from('<I', body, 4)[0]
    which = struct.unpack_from('<i', body, 24)[0]
    if which in (1, 2):
        raise E.Stop(f'task_set_special_port({which}): CSR path not modelled')
    self.__dict__.setdefault('task_special', {})[which] = name
    self.note(f'  task_set_special_port({which}) <- {name:#x}')
    return mig_reply(0)

def _task_get_special_port(self, port, body):
    which = struct.unpack_from('<i', body, 8)[0]
    sp = self.__dict__.setdefault('task_special', {})
    if which == 4 and 4 not in sp:
        # pid 1 starts with the bootstrap port of the kernel task: none (MACH_PORT_NULL); the kernel's
        # ipc_kmsg_copyin_from_kernel still sets disposition = ipc_object_copyin_type(MOVE_SEND) = 0x11
        return mig_port_reply(0)
    if which in sp:
        return mig_port_reply(sp[which])
    raise E.Stop(f'task_get_special_port({which}): not modelled')

def _ports_lookup3(self, port, body):
    """ipc_tt.c _kernelrpc_mach_ports_lookup3: send rights to itk_registered[0..2]; launchd never called
    mach_ports_register, so all three are MACH_PORT_NULL (disposition still PORT_SEND 0x11)."""
    reg = (list(getattr(self, 'registered', None) or []) + [0, 0, 0])[:3]
    out = b''
    for nm in reg:                                     # copy_send: a further send right under the same name
        out += struct.pack('<IIHBB', nm, 0, 0, 0x11, 0)
    if any(reg): self.note(f'  mach_ports_lookup3 -> {[hex(n) for n in reg]}')
    return (struct.pack('<I', 3) + out,)

MIG[3404] = _ports_lookup3


def _ports_register3(self, port, body):
    """ipc_tt.c _kernelrpc_mach_ports_register3: three send rights (COPY_SEND 0x13 copied in by the message);
    KERN_INVALID_RIGHT (17) if one is immovable-send (ipc_should_mark_immovable_send -> !pol_movable_send)."""
    import emu27_ipc as IPC
    cnt = struct.unpack_from('<I', body, 0)[0]
    if cnt != 3: raise E.Stop(f'mach_ports_register3 with {cnt} descriptors')
    names = []
    for i in range(3):
        nm, _, _, disp, typ = struct.unpack_from('<IIHBB', body, 4 + 12 * i)
        if typ != 0 or disp not in (0x13, 0x14, 0x11): raise E.Stop(f'mach_ports_register3 desc {i}: disp {disp:#x} type {typ}')
        if nm:
            t = IPC.send_right_type(self, nm)
            if t is None: raise E.Stop(f'mach_ports_register3: no send right {nm:#x} (MACH_SEND_INVALID_RIGHT path)')
            if t != 'KOBJECT' and not IPC.MOVABLE_SEND.get(t, False):
                return mig_reply(17)
        names.append(nm)
    self.registered = names
    self.note(f'  mach_ports_register3 {[hex(n) for n in names]}')
    return mig_reply(0)

MIG[3403] = _ports_register3
MIG[3410] = _task_set_special_port
MIG[3409] = _task_get_special_port


def _persona(self, op, flags, info, idp, idlen, path, *a):
    """sys_persona.c persona(): built (config_personas, _persona in the kernel). PIDINFO for any pid: no persona
    has been allocated yet (persona_proc_get -> NULL) -> ESRCH."""
    op &= 0xffffffff
    if op == 6:
        pid = struct.unpack('<i', self.P.rd(idp, 4))[0]
        self.note(f'  persona PIDINFO pid {pid} -> ESRCH')
        return self.ret(0, ESRCH)
    if op == 4:                                         # kpersona_get_syscall: persona_lookup(current id) -> NULL -> ESRCH
        self.note('  persona GET -> ESRCH')
        return self.ret(0, ESRCH)
    raise E.Stop(f'persona op {op}: not modelled')

Syscalls.sys_persona = _persona


def _getattrlist(self, path, alist, buf, size, opts, *a):
    p = self.P.cstr(path)
    bc, res, common, vol, d, f, fork = struct.unpack('<HHIIIII', self.P.rd(alist, 24))
    raise E.Stop(f'getattrlist("{p}", common {common:#x} vol {vol:#x} dir {d:#x} file {f:#x} fork {fork:#x}, '
                 f'size {size:#x}, options {opts:#x}): not modelled')

Syscalls.sys_getattrlist = _getattrlist


def _getattrlist2(self, path, alist, buf, size, opts, *a):
    """vfs_attrlist.c getattrlist: only ATTR_CMN_FULLPATH (0x08000000) modelled: u32 length, attrreference_t
    {i32 offset from the reference, u32 length incl. NUL}, then the path (vn_getpath), padded to 4 bytes."""
    p = self.P.cstr(path)
    bc, res, common, vol, d, f, fork = struct.unpack('<HHIIIII', self.P.rd(alist, 24))
    if common == 0 and vol == 0x20000 and not (d or f or fork) and p == '/':
        # ATTR_VOL_CAPABILITIES of the root (getvolattrlist -> hfs_vfs_getattr): u32 length + vol_capabilities_attr_t
        # {capabilities[4], valid[4]}. FORMAT: persistent ids, symlinks, hardlinks, journal (+active: the journal is
        # open, boot #7 'jnl: b(1, 0)'), zero runs, case preserving, fast statfs, 2TB, hidden files, document id,
        # write gen count, path from id (+ decmpfs/dir hardlinks when HFS_COMPRESSION/CONFIG_HFS_DIRLINK: assumed
        # on; the only reader, mount's verbose printout, tests 'journaled' bits alone).
        fmt = 0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x80 | 0x200 | 0x400 | 0x800 | 0x2000 | 0x80000 | 0x100000 | 0x4000 | 0x10000 | 0x40000
        intf = 0x2 | 0x4 | 0x8 | 0x40 | 0x80 | 0x100 | 0x200 | 0x80000 | 0x200000 | 0x4000
        vfmt = 0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x20 | 0x40 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800 | 0x1000 | 0x2000 | 0x4000 | 0x10000 | 0x80000 | 0x100000 | 0x40000
        vint = 0x2 | 0x4 | 0x8 | 0x20 | 0x40 | 0x80 | 0x100 | 0x200 | 0x1000 | 0x4000 | 0x2000 | 0x1 | 0x10 | 0x80000 | 0x200000
        out = struct.pack('<I8I', 36, fmt, intf, 0, 0, vfmt, vint, 0, 0)
        self.P.wr(buf, out[:size]); return self.ret(0)
    if common != 0x08000000 or vol or d or f or fork:
        raise E.Stop(f'getattrlist("{p}", common {common:#x} vol {vol:#x} dir {d:#x} file {f:#x} fork {fork:#x} '
                     f'size {size:#x} opts {opts:#x}): not modelled')
    try:
        hp = self.P.host(p)
    except OSError as e:
        return self.ret(0, e.errno)
    if not os.path.lexists(hp): return self.ret(0, ENOENT)
    full = os.path.normpath('/' + os.path.relpath(hp, self.P.root)).encode() + b'\0'
    body = struct.pack('<iI', 8, len(full)) + full
    body += b'\0' * (-len(body) % 4)
    out = struct.pack('<I', 4 + len(body)) + body
    self.P.wr(buf, out[:size])
    return self.ret(0)

Syscalls.sys_getattrlist = _getattrlist2


def launchd_uuid(P, path=None):
    blob = open(P.host(path or P.a.exe), 'rb').read(0x8000)
    ncmds = struct.unpack_from('<I', blob, 16)[0]; off = 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<2I', blob, off)
        if cmd == 0x1b: return blob[off + 8:off + 24]
        off += size
    return b'\0' * 16

def _proc_info(self, callnum, pid, flavor, arg, buf, size):
    """proc_info.c: PROC_INFO_CALL_PIDINFO (2) for pid 1, flavor PROC_PIDUNIQIDENTIFIERINFO (17): uuid of the
    main executable (launchd LC_UUID), uniqueid 1 / parent 0 (kern_fork.c: ++nextuniqueid from 0; kernproc 0),
    idversion 0 (OSIncrementAtomic(&nextpidversion) returns the old value 0); returns sizeof = 56."""
    callnum &= 0xffffffff; flavor &= 0xffffffff
    if callnum == 2 and (pid & 0xffffffff) in (self.P.a.pid, 0) and flavor == 17 and self.P.a.pid != 1:
        # PROC_PIDUNIQIDENTIFIERINFO for a spawned child: its LC_UUID, uniqueid = pid order (launchd is 1),
        # parent uniqueid 1
        if size < 56: return self.ret(0, ENOMEM)
        self.P.wr(buf, launchd_uuid(self.P) + struct.pack('<QQiiQQ', self.P.a.pid, 1, self.P.a.pidversion, 1, 0, 0))
        return self.ret(56)
    if callnum == 2 and pid in (1, 0) and flavor == 17:
        if size < 56: return self.ret(0, ENOMEM)
        b = launchd_uuid(self.P) + struct.pack('<QQiiQQ', 1, 0, self.P.a.pidversion, 0, 0, 0)
        self.P.wr(buf, b)
        return self.ret(56)
    me = self.P.a.pid
    comm16 = self.P.a.exe.split('/')[-1].encode()[:15]
    if callnum == 2 and pid & 0xffffffff in (me, 0xffffffff if False else me) and flavor == 18:
        # PROC_PIDT_BSDINFOWITHUNIQID: proc_bsdinfo (136) + proc_uniqidentifierinfo (56) = 192 (launchd asks for
        # exactly 0xc0). launchd+0x25c50 reads only pbi_flags bit 26 (PROC_FLAG_SEC_ENABLED, set only under
        # HAS_MTE: not on DRG). Flags: LP64 0x10 | SLEADER 0x20 (after setsid) | EXEC 0x4000. p_stat SRUN 2.
        if size < 192: return self.ret(0, ENOMEM)
        fl = 0x10 | 0x4000 | (0x20 if getattr(self, 'sid', 0) == 1 else 0)
        comm = comm16.ljust(16, b'\0'); name = self.P.a.exe.split('/')[-1].encode()[:31].ljust(32, b'\0')
        b = struct.pack('<12I', fl, 2, 0, me, self.P.a.ppid, 0, 0, 0, 0, 0, 0, 0) + comm + name
        b += struct.pack('<IIIIIi', 0, getattr(self, 'pgid', 0), 0, 0xffffffff, 0, 0) + struct.pack('<QQ', 0, 0)
        assert len(b) == 136, len(b)
        b += launchd_uuid(self.P) + struct.pack('<QQiiQQ', me, self.P.a.ppid, self.P.a.pidversion, 0, 0, 0)
        self.P.wr(buf, b)
        return self.ret(192)
    if callnum == 9:
        # PROC_INFO_CALL_PIDRUSAGE -> proc_pid_rusage -> proc_get_rusage: flavor <= RUSAGE_INFO_CURRENT (6), root
        # passes proc_security_policy. rusage_info_v6 = 464 bytes: ri_uuid = executable LC_UUID,
        # ri_proc_start_abstime = spawn time; the counters are those of a process that has barely run (0 here;
        # only logged by launchd).
        pid &= 0xffffffff
        if flavor > 6: return self.ret(0, EINVAL)
        c = getattr(self, 'children', {}).get(pid)
        if pid != self.P.a.pid and c is None: return self.ret(0, ESRCH)
        path = self.P.a.exe if c is None else c['path']
        b = bytearray(464)
        b[0:16] = launchd_uuid(self.P, path)
        start = c.get('start', 1) if c else 1
        struct.pack_into('<Q', b, 16 + 8 * 8, start)
        if c and c['state'] == 'zombie': struct.pack_into('<Q', b, 16 + 9 * 8, c.get('end', start + 1))
        sizes = {0: 16 + 8 * 8, 1: 16 + 8 * 18, 2: 16 + 8 * 20, 3: 16 + 8 * 34, 4: 16 + 8 * 36, 5: 16 + 8 * 39, 6: 464}
        self.P.wr(buf, bytes(b[:sizes[flavor]]))
        return self.ret(0)
    if callnum == 2 and flavor == 25:
        # PROC_PIDEXITREASONBASICINFO (findzomb): only the parent (EACCES); p_exit_reason is NULL for a running
        # child and for a plain exit() (exit1 -> OS_REASON_NULL) -> ENOENT
        c = getattr(self, 'children', {}).get(pid & 0xffffffff)
        if c is None: return self.ret(0, ESRCH)
        return self.ret(0, ENOENT)
    if callnum == 8 and flavor == 3:
        # PROC_INFO_CALL_DIRTYCONTROL GET: proc_find (or zombie ref); memorystatus_dirty_get: not tracked -> 0
        if pid & 0xffffffff != self.P.a.pid and pid & 0xffffffff not in getattr(self, 'children', {}):
            return self.ret(0, ESRCH)
        return self.ret(0)
    if callnum == 15:
        # PROC_INFO_CALL_SET_DYLD_IMAGES: pid must be self, buffer non-NULL (EINVAL); task_set_dyld_info: the range
        # may change from non-zero to non-zero once, then it is final (KERN_FAILURE -> EINVAL)
        if pid & 0xffffffff != self.P.a.pid or not buf: return self.ret(0, EINVAL)
        cur = getattr(self, 'dyld_info', (0, 0, False))
        if cur[2]: return self.ret(0, EINVAL)
        final = (buf or size) and (cur[0] or cur[1])
        self.dyld_info = (buf, size, bool(final))
        return self.ret(0)
    if callnum == 2 and pid & 0xffffffff == me and flavor == 13:
        # PROC_PIDT_SHORTBSDINFO (64 bytes): launchd+0x43128 reads only pbsi_comm (log string). Flags as above;
        # task bits (hardened heap / TPRO / guard objects) are not read by this caller. libxpc+0x3a524
        # (children) reads only bit 1 PROC_FLAG_TRACED (not traced).
        if size < 64: return self.ret(0, ENOMEM)
        fl = 0x10 | 0x4000
        pg = getattr(self, 'pgid', 0) if me == 1 else 1
        b = struct.pack('<4I', me, self.P.a.ppid, pg, 2) + comm16.ljust(16, b'\0') + struct.pack('<8I', fl, 0, 0, 0, 0, 0, 0, 0)
        assert len(b) == 64
        self.P.wr(buf, b)
        return self.ret(64)
    raise E.Stop(f'proc_info call {callnum} pid {pid} flavor {flavor} arg {arg:#x}: not modelled')

Syscalls.sys_proc_info = _proc_info


def launchd_cs_slot(P, slot, path=None):
    """Blob `slot` of the executable's code signature (whole blob incl. its magic/length header), or None."""
    d = open(P.host(path or P.a.exe), 'rb').read()
    ncmds = struct.unpack_from('<I', d, 16)[0]; off = 32; so = None
    for _ in range(ncmds):
        cmd, size = struct.unpack_from('<2I', d, off)
        if cmd == 0x1d: so = struct.unpack_from('<I', d, off + 8)[0]
        off += size
    m, l, c = struct.unpack_from('>3I', d, so)
    for i in range(c):
        t, o = struct.unpack_from('>2I', d, so + 12 + 8 * i)
        if t == slot:
            bl = struct.unpack_from('>I', d, so + o + 4)[0]
            return d[so + o:so + o + bl]
    return None


def kinfo_proc_pid1():
    """kern_sysctl.c fill_user64_proc for launchd: user64_kinfo_proc (648 bytes). Filled: kp_proc.p_flag @0x20 =
    P_LP64 0x4 | P_EXEC 0x4000 (not P_TRACED 0x800), p_stat @0x24 = SRUN 2, p_pid @0x28 = 1, p_comm @0xf3.
    Readers seen: libsystem_trace tests p_flag bit 11 only."""
    b = bytearray(648)
    struct.pack_into('<i', b, 0x20, 0x4 | 0x4000)
    b[0x24] = 2
    struct.pack_into('<i', b, 0x28, 1)
    b[0xf3:0xf3 + 8] = b'launchd\0'
    return bytes(b)

SYSCTL[(1, 14, 1, 1)] = kinfo_proc_pid1()


def _socket(self, dom, typ, proto, *a):
    """socket(): AF_UNIX/AF_INET... -> a socket fd (bsd/kern/uipc_syscalls.c). Connections are modelled per call."""
    fd = self.newfd({'path': f'<socket {dom}/{typ}>', 'host': None, 'dir': False, 'pos': 0, 'sock': (dom, typ)})
    self.note(f'  socket({dom}, {typ}, {proto}) -> fd {fd}')
    return self.ret(fd)

def _connect(self, fd, addr, alen, *a):
    """AF_UNIX connect to a path: no listener exists on a fresh root (the file is absent) -> ENOENT."""
    o = self.fileobj(fd)
    if o is None or 'sock' not in o: return self.ret(0, 38)    # ENOTSOCK
    raw = self.P.rd(addr, alen)
    fam = raw[1]
    if fam == 1:
        path = raw[2:].split(b'\0')[0].decode()
        hp = self.P.host(path)
        self.note(f'  connect(fd {fd}, "{path}") -> {"ENOENT" if not os.path.lexists(hp) else "?"}')
        if not os.path.lexists(hp): return self.ret(0, ENOENT)
    raise E.Stop(f'connect family {fam} {raw.hex()}: not modelled')

def _bind(self, fd, addr, alen, *a):
    """uipc_usrreq.c unp_bind (AF_UNIX): EINVAL if already bound; the path's parent must exist (ENOENT) and the
    name must not (EADDRINUSE); creates a VSOCK node with mode ACCESSPERMS & ~umask, kept in the overlay."""
    o = self.fileobj(fd)
    if o is None or 'sock' not in o: return self.ret(0, 38)
    raw = self.P.rd(addr, alen)
    if raw[1] != 1: raise E.Stop(f'bind family {raw[1]}: not modelled')
    if o.get('bound'): return self.ret(0, EINVAL)
    path = raw[2:].split(b'\0')[0].decode()
    n = ovl_norm(self, path)
    if path_exists(self, n): return self.ret(0, 48)
    if not path_exists(self, os.path.dirname(n)): return self.ret(0, ENOENT)
    ino = 0x7f000000 + len(self.__dict__.setdefault('ovl', {}))
    self.ovl[n] = dict(type='sock', mode=0o140000 | (0o777 & ~UMASK[0]), uid=0, gid=parent_gid(self, n), ino=ino)
    o['bound'] = n
    self.note(f'  [fs] bind(fd {fd}) creates socket {n}')
    return self.ret(0)

Syscalls.sys_bind = _bind
Syscalls.sys_socket = _socket
Syscalls.sys_connect = _connect
Syscalls.sys_connect_nocancel = _connect

# ints pid 1 may set once (kern_exit.c sysctl_initproc_spawned): 0 until launchd sets it
LAUNCHD_INTS = {'kern.initproc_spawned': 0}
for _n, _v in LAUNCHD_INTS.items():
    SYSCTL.setdefault(_n, struct.pack('<i', _v))

_plain_answer4 = _sysctl_answer

def _sysctl_answer5(self, key, old, oldlenp, new, newlen):
    if key in LAUNCHD_INTS and new and newlen:
        cur = struct.unpack('<i', SYSCTL[key])[0]
        if cur != 0: return self.ret(0, EPERM)
        if old and oldlenp:
            self.P.wr(old, SYSCTL[key]); self.P.w64(oldlenp, 4)
        v = struct.unpack('<i', self.P.rd(new, 4))[0]
        SYSCTL[key] = struct.pack('<i', v)
        self.note(f'  {key} <- {v}')
        return self.ret(0)
    return _plain_answer4(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer5

# kern.minimalboot: TUNABLE "-minimalboot" (bsd_init.c), absent from boot #7's boot-args -> 0 (int)
SYSCTL['kern.minimalboot'] = struct.pack('<i', 0)

# identity strings and sizes, from the CI kernel (k12377-run9) and boot #7's payload (mem_size 0xd03c0000)
KVER = b'Darwin Kernel Version 25.5.0: Wed Jun 17 23:28:50 UTC 2026; runner:xnu-12377.121.6'
SYSCTL.update({
    'kern.osrelease': b'25.5.0\0', 'kern.ostype': b'Darwin\0', 'kern.version': KVER + b'\0',
    (1, 2): KVER + b'\0', (1, 1): b'Darwin\0', (1, 3): b'25.5.0\0',
    'hw.memsize': struct.pack('<Q', 0xd03c0000), 'hw.memsize_usable': struct.pack('<Q', 0xd03c0000),
    (6, 24): struct.pack('<Q', 0xd03c0000),
    'hw.ncpu': struct.pack('<i', 4), 'hw.activecpu': struct.pack('<i', 4), 'hw.physicalcpu': struct.pack('<i', 4),
    'hw.logicalcpu': struct.pack('<i', 4), 'hw.physicalcpu_max': struct.pack('<i', 4),
    'hw.logicalcpu_max': struct.pack('<i', 4), (6, 3): struct.pack('<i', 4), (6, 25): struct.pack('<i', 4),
    'hw.pagesize': struct.pack('<q', 0x4000), (6, 7): struct.pack('<i', 0x4000),
})

# limits: param.c NPROC 1000 etc., startup.c scale 2 (max_mem_actual 3.25 GiB >= 3 GiB), bsd_scale_setup(2):
# maxproc 2000, maxprocperuid 1333, hard_maxproc 2000, maxfiles 30720 (scale <= 2), maxfilesperproc 10240
SYSCTL.update({'kern.maxproc': struct.pack('<i', 2000), (1, 6): struct.pack('<i', 2000),
               'kern.maxprocperuid': struct.pack('<i', 1333), (1, 29): struct.pack('<i', 1333),
               'kern.maxfiles': struct.pack('<i', 30720), (1, 7): struct.pack('<i', 30720),
               'kern.maxfilesperproc': struct.pack('<i', 10240), (1, 29 + 0): struct.pack('<i', 1333)})


def _workq_kernreturn(self, op, item, arg2, arg3, *a):
    """pthread_workqueue.c workq_kernreturn: only WQOPS_SETUP_DISPATCH (0x400) modelled: copyin
    workq_dispatch_config {u32 version, u32 flags, u64 serialno_offs, u64 label_offs}; flags must be within
    WORKQ_DISPATCH_SUPPORTED_FLAGS (0) and version >= 1, else ENOTSUP."""
    op &= 0xffffffff
    if not getattr(self, 'pth', None): return self.ret(0, EINVAL)      # P_LREGISTER
    arg2 &= 0xffffffff; arg3 &= 0xffffffff                              # int affinity, int prio
    if op == 0x10:                                                      # QUEUE_NEWSPISUPP: serialno offset
        self.dq_serialno_off = arg2
        return self.ret(0)
    if op == 0x80:                                                      # SET_EVENT_MANAGER_PRIORITY
        if not getattr(self, 'wq_open', False): return self.ret(0, EINVAL)
        pri = arg2
        if pri & 0x20000000:                                            # _PTHREAD_PRIORITY_SCHED_PRI_FLAG
            pri &= 0x0000ffff | 0x20000000
        else:
            has_qos = (pri & (0x20000000 | 0x02000000)) == 0 and (pri & 0x3f00) != 0
            qos = ((pri & 0x3f00) >> 8 & -(pri & 0x3f00) >> 8).bit_length() if has_qos else 0
            relpri = ((pri & 0xff) ^ 0x80) - 0x80 + 1 if has_qos else 0
            if relpri > 0 or relpri < -15 or qos == 0: return self.ret(0, EINVAL)
            pri &= ~0xff000000 & 0xffffffff
        self.wq_mgr_pri = max(getattr(self, 'wq_mgr_pri', 0), pri)
        return self.ret(0)
    if op == 0x200:                                                     # SHOULD_NARROW: not a workqueue thread
        if not getattr(self, 'cur_is_wq', False): return self.ret(0, EINVAL)
    if op == 0x400:
        cfg = self.P.rd(item, min(24, arg2)).ljust(24, b'\0')
        ver, flags = struct.unpack_from('<II', cfg, 0)
        if flags or ver < 1: return self.ret(0, ENOTSUP)
        return self.ret(0)
    if op in (0x4, 0x40, 0x100):                       # THREAD_RETURN / THREAD_KEVENT_RETURN / WORKLOOP_RETURN
        import emu27_sched
        err = emu27_sched.thread_return(self.P, self, op, item, arg2)
        return self.ret(0, err)
    if op in (0x20, 0x30):                              # QUEUE_REQTHREADS(2): workq_reqthreads(n, priority)
        if not getattr(self, 'wq_open', False): return self.ret(0, EINVAL)
        n, pri = arg2, arg3
        if n <= 0: return self.ret(0, EINVAL)
        self.__dict__.setdefault('reqthreads', []).append((n, pri))
        self.note(f'  workq_reqthreads({n}, {pri:#x})')
        return self.ret(0)
    raise E.Stop(f'workq_kernreturn op {op:#x} (threads): not modelled')

Syscalls.sys_workq_kernreturn = _workq_kernreturn


def _workq_open(self, *a):
    """pthread_workqueue.c workq_open: EINVAL unless bsdthread_register ran (P_LREGISTER), else sets up the
    process workqueue once and returns 0."""
    if not getattr(self, 'pth', None): return self.ret(0, EINVAL)
    self.wq_open = True
    return self.ret(0)

Syscalls.sys_workq_open = _workq_open


import emu27_kq as KQ


def _kevent_qos(self, fd, changelist, nchanges, eventlist, nevents, data_out, data_avail, flags, *a):
    """kern_event.c kevent_qos: flags &= KEVENT_FLAG_USER (0x6042b), KEVENT_ID_FLAG_USER bits -> EINVAL, + PROC64;
    KEVENT_FLAG_WORKQ -> the process workq kq (EINVAL when events are requested without ERROR_EVENTS)."""
    KQ.E = E
    fd = fd & 0xffffffff; nchanges &= 0xffffffff; nevents &= 0xffffffff; flags &= 0xffffffff
    if nchanges & 0x80000000 or nevents & 0x80000000: return self.ret(0, EINVAL)
    flags &= 0x6042b                                     # KEVENT_FLAG_USER
    if flags & (0x400 | 0x20000 | 0x40000): return self.ret(0, EINVAL)   # KEVENT_ID_FLAG_USER
    if data_avail and data_out: raise E.Stop('kevent_qos with data_out: not modelled')
    if flags & KQ.KEVENT_FLAG_WORKQ:
        if not (flags & KQ.KEVENT_FLAG_ERROR_EVENTS) and nevents > 0: return self.ret(0, EINVAL)
        if getattr(self, 'kqwq', None) is None: self.kqwq = KQ.Kq('workq')
        kq = self.kqwq
    else:
        kq = getattr(self, 'kqfiles', {}).get(fd)
        if kq is None: raise E.Stop(f'kevent_qos on fd {fd}: not a modelled kqueue')
    err, n = KQ.kevent_internal(self, kq, changelist, nchanges, eventlist, nevents, flags | 0x100)
    return self.ret(0, err) if err else self.ret(n)

Syscalls.sys_kevent_qos = _kevent_qos


def _kevent_id(self, kqid, changelist, nchanges, eventlist, nevents, data_out, data_avail, flags, *a):
    """kern_event.c kevent_id: flags &= KEVENT_FLAG_USER, + DYNAMIC_KQUEUE; WORKQ|WORKLOOP must be exactly
    WORKLOOP (EINVAL); events requested by a thread not bound to this workloop -> EXDEV;
    kqworkloop_get_or_create: id 0/-1 EINVAL, MUST_NOT_EXIST on an existing one EEXIST, MUST_EXIST on a
    missing one ENOENT. A workloop is freed when no knote, thread request or bound thread holds it."""
    KQ.E = E
    nchanges &= 0xffffffff; nevents &= 0xffffffff
    flags = (flags & 0x6042b) | 0x2000
    if (flags & (0x20 | 0x400)) != 0x400: return self.ret(0, EINVAL)
    if data_avail and data_out: raise E.Stop('kevent_id with data_out: not modelled')
    if not (flags & 0x2) and nevents > 0:
        bound = getattr(self, 'bound_wl', None)
        if bound != kqid: return self.ret(0, 18)                    # EXDEV
    if kqid in (0, 2**64 - 1): return self.ret(0, EINVAL)
    wls = self.__dict__.setdefault('workloops', {})
    wl = wls.get(kqid)
    if wl is not None and flags & 0x40000: return self.ret(0, 17)   # EEXIST
    if wl is None:
        if flags & 0x20000: return self.ret(0, ENOENT)
        wl = wls[kqid] = KQ.Kq('workloop', kqid)
    err, n = KQ.kevent_internal(self, wl, changelist, nchanges, eventlist, nevents, flags | 0x100)
    if not wl.knotes and not wl.active and getattr(self, 'bound_wl', None) != kqid:
        del wls[kqid]
    return self.ret(0, err) if err else self.ret(n)

Syscalls.sys_kevent_id = _kevent_id


# kern_memorystatus.c memorystatus_control. DRG builds the macOS config: CONFIG_MEMORYSTATUS yes, CONFIG_JETSAM no
# (CI compile line: -DCONFIG_MEMORYSTATUS, no -DCONFIG_JETSAM), so every case inside #if CONFIG_JETSAM falls to
# default: EINVAL. launchd is root (kauth_cred_issuser) -> no entitlement needed; no DRG MAC hook.
MEMSTAT_NO_JETSAM = {6: 'SET_JETSAM_TASK_LIMIT', 5: 'SET_JETSAM_HIGH_WATER_MARK'}

def _memorystatus_control(self, cmd, pid, flags, buf, size, *a):
    cmd &= 0xffffffff
    if cmd in MEMSTAT_NO_JETSAM:
        self.note(f'  memorystatus_control {MEMSTAT_NO_JETSAM[cmd]} pid {pid & 0xffffffff} flags {flags:#x}: '
                  'inside #if CONFIG_JETSAM, not built for DRG -> EINVAL')
        return self.ret(0, EINVAL)
    raise E.Stop(f'memorystatus_control cmd {cmd} pid {pid:#x} flags {flags:#x} buf {buf:#x} size {size:#x}: not modelled')

Syscalls.sys_memorystatus_control = _memorystatus_control


def _proc_rlimit_control(self, pid, flavor, arg, *a):
    """kern_resource.c proc_rlimit_control: pid -1 = self, unknown pid ESRCH; launchd is root (no EACCES);
    RLIMIT_WAKEUPS_MONITOR (1) is ignored (0); unknown flavors EINVAL; 2/3/4 not modelled."""
    pid = pid & 0xffffffff
    if pid not in (1, 0xffffffff) and pid not in getattr(self, 'children', {}): return self.ret(0, ESRCH)
    flavor &= 0xffffffff
    if flavor == 1: return self.ret(0)
    if flavor in (2, 3, 4): raise E.Stop(f'proc_rlimit_control flavor {flavor} arg {arg:#x}: not modelled')
    return self.ret(0, EINVAL)

Syscalls.sys_proc_rlimit_control = _proc_rlimit_control


def _setsid(self, *a):
    """kern_prot.c setsid_internal: EPERM if already a group leader or pgrp <pid> exists. initproc is cloned
    from kernproc (pgrp 0, session 0), so the first setsid makes pgrp/session 1 and returns the pid."""
    if getattr(self, 'pgid', 0) == 1: return self.ret(0, EPERM)
    self.pgid = self.sid = 1
    return self.ret(1)

Syscalls.sys_setsid = _setsid


def _chdir(self, path, *a):
    """vfs_syscalls.c chdir: namei (ENOENT/ENOTDIR/ELOOP), must be a directory (ENOTDIR); root may search."""
    p = self.P.cstr(path)
    try:
        hp = self.P.host(p)
        sres = os.stat(hp)
    except OSError as e:
        return self.ret(0, e.errno or ENOENT)
    if not st.S_ISDIR(sres.st_mode): return self.ret(0, ENOTDIR)
    self.P.cwd = os.path.normpath('/' + os.path.relpath(hp, self.P.root)) if hp.startswith(self.P.root) else p
    self.note(f'  chdir("{p}") -> cwd {self.P.cwd}')
    return self.ret(0)

Syscalls.sys_chdir = _chdir


def _setlogin(self, namebuf, *a):
    """kern_prot.c setlogin: root (proc_suser ok); copyinstr up to MAXLOGNAME-1 (254) incl. NUL, else EINVAL."""
    raw = self.P.rd(namebuf, 254)
    if b'\0' not in raw: return self.ret(0, EINVAL)
    self.login = raw.split(b'\0')[0].decode(errors='replace')
    self.note(f'  setlogin("{self.login}")')
    return self.ret(0)

Syscalls.sys_setlogin = _setlogin


def _iopolicysys(self, cmd, arg, *a):
    """kern_resource.c iopolicysys: copyin _iopol_param_t {int scope, iotype, policy}; dispatch by iotype.
    No DRG MAC hook for iopolicysys."""
    try:
        scope, iotype, policy = struct.unpack('<3i', self.P.rd(arg, 12))
    except Exception:
        return self.ret(0, 14)
    cmd &= 0xffffffff
    h = IOPOL.get(iotype)
    if h is None:
        raise E.Stop(f'iopolicysys cmd {cmd} type {iotype} scope {scope} policy {policy:#x}: not modelled')
    return h(self, cmd, scope, policy, arg)

IOPOL = {}
Syscalls.sys_iopolicysys = _iopolicysys


def launchd_entitlements(self):
    """DRG AMFI (bsd/kern/drg_amfi.c drg_amfi_attach_entitlements): the XML entitlements blob (slot 5), only if
    its hash matches the code directory's special slot 5 (csblob_get_entitlements); else none."""
    if hasattr(self, '_ents'): return self._ents
    import hashlib, plistlib
    self._ents = {}
    cd, xml = launchd_cs_slot(self.P, 0), launchd_cs_slot(self.P, 5)
    if cd is None or xml is None: return self._ents
    hoff, nspecial, hsize, htype = (struct.unpack_from('>I', cd, 16)[0], struct.unpack_from('>I', cd, 24)[0],
                                    cd[36], cd[37])
    if nspecial < 5: return self._ents
    want = cd[hoff - 5 * hsize:hoff - 4 * hsize]
    got = (hashlib.sha256 if htype == 2 else hashlib.sha1)(xml).digest()[:hsize]
    if want != got:
        self.note('  [kernel] DRG AMFI: launchd: entitlements do not match the code directory, granting none')
        return self._ents
    self._ents = plistlib.loads(xml[8:])
    return self._ents

def ent_bool(self, name):
    """drg_entitlements_bool: the value must be the boolean true."""
    return launchd_entitlements(self).get(name) is True

def ent_string(self, name, value):
    """drg_entitlements_string: equal string, or an array containing it."""
    v = launchd_entitlements(self).get(name)
    return v == value if isinstance(v, str) else (isinstance(v, list) and value in [x for x in v if isinstance(x, str)])


def _iopol_lowspace(self, cmd, scope, policy, arg):
    """iopolicysys_vfs_allow_lowspace_writes: process scope only (EINVAL); GET answers; SET needs the boolean
    entitlement com.apple.private.vfs.allow-low-space-writes (EPERM); policy 1 on / 0 off."""
    if scope != 0: return self.ret(0, EINVAL)
    if cmd == 1:
        self.P.w32(arg + 8, 1 if getattr(self, 'vfs_lowspace', False) else 0); return self.ret(0)
    if not ent_bool(self, 'com.apple.private.vfs.allow-low-space-writes'): return self.ret(0, EPERM)
    if policy == 0: self.vfs_lowspace = False
    elif policy == 1: self.vfs_lowspace = True
    self.note(f'  iopolicysys ALLOW_LOW_SPACE_WRITES set {policy} (entitled)')
    return self.ret(0)

IOPOL[9] = _iopol_lowspace


def _host_set_special_port(self, port, body):
    """host.c host_set_special_port_from_user: launchd's mach_host_self() is host-priv (kern_prot.c
    set_security_token: uid 0 -> host_priv_self(); no DRG MAC hook), so the conversion succeeds.
    id must be in 8..35 (HOST_MAX_SPECIAL_KERNEL_PORT < id <= HOST_MAX_SPECIAL_PORT) else KERN_INVALID_ARGUMENT;
    immovable send -> KERN_DENIED (53); initproc is allowed (no KERN_NO_ACCESS)."""
    import emu27_ipc as IPC
    nm, _, _, disp, typ = struct.unpack_from('<IIHBB', body, 4)
    which = struct.unpack_from('<i', body, 4 + 12 + 8)[0]
    if not (7 < which <= 35): return mig_reply(4)
    if nm:
        t = IPC.send_right_type(self, nm)
        if t is None: raise E.Stop(f'host_set_special_port: no send right {nm:#x}')
        if t != 'KOBJECT' and not IPC.MOVABLE_SEND.get(t, False): return mig_reply(53)
    self.__dict__.setdefault('host_special', {})[which] = nm
    self.note(f'  host_set_special_port({which}) <- {nm:#x}')
    return mig_reply(0)

MIG[413] = _host_set_special_port


def _host_get_io_main(self, port, body):
    """host.c host_get_io_main: a send right to the IOKit main port (IKOT_MAIN_DEVICE)."""
    if not hasattr(self, 'io_main'): self.io_main = new_port(self, obj='iomain')
    return mig_port_reply(self.io_main)

MIG[205] = _host_get_io_main


def _host_get_special_port(self, port, body):
    """host_priv.defs host_get_special_port (412) -> host.c host_get_special_port_from_user: id 0 (SECURITY) or
    outside 0..HOST_MAX_SPECIAL_PORT (35) -> KERN_INVALID_ARGUMENT; launchd is no driver; HOST_PORT / HOST_PRIV_PORT
    -> the host port, HOST_IO_MAIN_PORT -> main_device_port, others -> realhost.special[id] (set by
    host_set_special_port, else MACH_PORT_NULL). Body: NDR, node i, id i."""
    node, which = struct.unpack_from('<ii', body, 8)
    if which <= 0 or which > 35: return mig_reply(4)
    if which in (1, 2): nm = 0x307
    elif which == 3:
        if not hasattr(self, 'io_main'): self.io_main = new_port(self, obj='iomain')
        nm = self.io_main
    else: nm = getattr(self, 'host_special', {}).get(which, 0)
    self.note(f'  host_get_special_port({which}) -> {nm:#x}')
    return mig_port_reply(nm)

MIG[412] = _host_get_special_port


def _io_dt_entry_exists_with_name(self, port, body):
    """device.defs io_device_tree_entry_exists_with_name (2887) -> IOUserClient.cpp: main port only
    (kIOReturnNotPrivileged); "entry:prop" splits off a property name; IODTFindMatchingEntries(root, recursive,
    entry) compares each device-tree entry's name; exists = found && (no prop || propertyExists). Body: NDR,
    io_name_t as MIG c_string (offset u32, count u32, bytes). Reply: NDR, kr, boolean."""
    import emu27_iokit as IOK
    IOK.E = E
    if port != getattr(self, 'io_main', None): return mig_reply(IOK.kIOReturnNotPrivileged)
    cnt = struct.unpack_from('<I', body, 12)[0]
    name = body[16:16 + cnt].split(b'\0')[0].decode(errors='replace')
    ent, _, prop = name.partition(':')
    found = []
    def walk(n):
        if n.name == ent: found.append(n)
        for c in n.children: walk(c)
    walk(IOK.adt_root())
    exists = bool(found) and (not prop or found[0].prop(prop) is not None)
    self.note(f'  io_device_tree_entry_exists_with_name("{name}") -> {exists}')
    return NDR + struct.pack('<ii', 0, int(exists))

MIG[2887] = _io_dt_entry_exists_with_name


def _io_get_matching_service_bin(self, port, body):
    """IOUserClient.cpp internal_io_service_get_matching_service: main port only (kIOReturnNotPrivileged);
    OSUnserializeXML (binary) must give a dictionary (kIOReturnBadArgument); copyMatchingService; none ->
    kIOReturnNotFound. Body: NDR, matchingCnt, bytes."""
    import emu27_iokit as IOK
    IOK.E = E
    if port != getattr(self, 'io_main', None): return mig_reply(IOK.kIOReturnNotPrivileged)
    cnt = struct.unpack_from('<I', body, 8)[0]
    d = IOK.unserialize_binary(body[12:12 + cnt])
    if not isinstance(d, dict): return mig_reply(IOK.kIOReturnBadArgument)
    svc = IOK.copy_matching_service(self, d)
    if svc is None: return mig_reply(IOK.kIOReturnNotFound)
    self.note(f'  IOServiceGetMatchingService({d}) -> {svc["name"]} [{svc["src"]}]')
    return mig_port_reply(IOK.service_port(self, svc))

MIG[2880] = _io_get_matching_service_bin


def _io_add_interest_64(self, port, body):
    """IOUserClient.cpp is_io_service_add_interest_notification_64 -> internal_io_service_add_interest_notification:
    CHECK(IOService) on the target (kIOReturnBadArgument otherwise); referenceCnt <= 8; registerInterest on an
    IOService always returns a notifier -> a new IOServiceMessageUserNotification object (send right)."""
    e = self.space.lookup(port)
    if e is None or not (isinstance(e.get('obj'), tuple) and e['obj'][0] == 'io'):
        raise E.Stop(f'io_service_add_interest_notification_64 on {port:#x}: not an IOKit object in the model')
    wake, _, _, disp, typ = struct.unpack_from('<IIHBB', body, 4)
    off = 16 + 8                                          # after descriptor + NDR
    toff, tcnt = struct.unpack_from('<II', body, off)
    name = body[off + 8:off + 8 + tcnt].split(b'\0')[0].decode()
    self.note(f'  IOServiceAddInterestNotification({e["obj"][1]}, "{name}", wake {wake:#x}) -> notifier')
    n = self.space.add('send', obj=('io', f'notifier:{e["obj"][1]}:{name}'), type='KOBJECT')
    self.__dict__.setdefault('io_interest', []).append((e['obj'][1], name, wake))
    return mig_port_reply(n)

MIG[2869] = _io_add_interest_64


# kern_sysctl.c sysctl_hostname (DRG = XNU_TARGET_OS_OSX branch): the global hostname[MAXHOSTNAMELEN] (bsd_init.c,
# zero at boot) via sysctl_io_string(trunc=1): read = strlen+1 bytes; root may write (< 256 bytes, else EINVAL).
HOSTNAME = [b'']
_plain_answer6 = _sysctl_answer

def _sysctl_answer6(self, key, old, oldlenp, new, newlen):
    if key in ('kern.hostname', (1, 10)):
        cur = HOSTNAME[0] + b'\0'
        have = self.P.r64(oldlenp) if oldlenp else 0
        if old and have and have < len(cur):              # trunc: oldlen-1 bytes + NUL, no ENOMEM
            cur = cur[:have - 1] + b'\0'
        if old and have:
            self.P.wr(old, cur)
        if oldlenp: self.P.w64(oldlenp, len(cur))
        if new and newlen:
            if newlen >= 256: return self.ret(0, EINVAL)
            HOSTNAME[0] = self.P.rd(new, newlen).split(b'\0')[0]
            self.note(f'  kern.hostname <- "{HOSTNAME[0].decode(errors="replace")}"')
        return self.ret(0)
    return _plain_answer6(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer6
SYSCTL['kern.hostname'] = b'\0'


# Network interfaces present at launchd start: lo0 only (bsd/net/if_loop.c loopattach: flags IFF_LOOPBACK|
# IFF_MULTICAST = 0x8008, mtu LOMTU 16384; nothing else is attached on DRG without network drivers).
IFACES = {'lo0': dict(flags=0x8008, mtu=16384, addrs=[])}
_plain_ioctl = _ioctl

def _ioctl_net(self, fd, cmd, arg, *a):
    """sys_generic.c ioctl -> soo_ioctl -> ifioctllocked/ifioctl (bsd/net/if.c) for interface requests on an
    AF_INET socket. struct ifreq: char ifr_name[16]; union at +16."""
    o = self.fileobj(fd)
    if o is None or not o.get('sock'): return _plain_ioctl(self, fd, cmd, arg, *a)
    cmd &= 0xffffffff
    name = self.P.rd(arg, 16).split(b'\0')[0].decode(errors='replace')
    ifp = IFACES.get(name)
    if cmd == 0xc0206911:                                # SIOCGIFFLAGS
        if ifp is None: return self.ret(0, 6)             # ENXIO (ifunit failed)
        self.P.wr(arg + 16, struct.pack('<H', ifp['flags'] & 0xffff))
        self.note(f'  ioctl SIOCGIFFLAGS {name} -> {ifp["flags"]:#x}')
        return self.ret(0)
    if cmd == 0x80206910:                                # SIOCSIFFLAGS: root; ifnet_set_flags(new, ~IFF_CANTCHANGE)
        if ifp is None: return self.ret(0, 6)
        mask = ~0x8a52 & 0xffff                          # IFF_CANTCHANGE = BROADCAST|P2P|RUNNING|OACTIVE|SIMPLEX|MULTICAST|ALLMULTI
        new = struct.unpack_from('<H', self.P.rd(arg + 16, 2))[0]
        old = ifp['flags']
        ifp['flags'] = (new & mask) | (old & ~mask & 0xffff)
        self.note(f'  ioctl SIOCSIFFLAGS {name} {old:#x} -> {ifp["flags"]:#x} (lo_ioctl: no-op)')
        return self.ret(0)
    if cmd == 0x8040691a and o['sock'][0] == 2:          # SIOCAIFADDR (in_aliasreq): in_control, root
        if ifp is None: return self.ret(0, 6)
        sl, fam = self.P.rd(arg + 16, 2)
        if fam != 2 or sl == 0: raise E.Stop(f'SIOCAIFADDR {name} family {fam} len {sl}: not modelled')
        a4 = self.P.rd(arg + 20, 4); m4 = self.P.rd(arg + 52, 4)
        first = not any(x[0] == 2 for x in ifp['addrs'])
        ifp['addrs'].append((2, a4, m4))
        if first: ifp['flags'] |= 0x41                   # in_ifinit -> lo_ioctl(SIOCSIFADDR): IFF_UP|IFF_RUNNING
        self.note(f'  ioctl SIOCAIFADDR {name} {".".join(map(str, a4))}/{".".join(map(str, m4))} -> flags {ifp["flags"]:#x}')
        return self.ret(0)
    if cmd == 0x8080691a and o['sock'][0] == 30:         # SIOCAIFADDR_IN6_64: in6_control (root), in6ctl_aifaddr
        if ifp is None: return self.ret(0, 6)
        sl, fam = self.P.rd(arg + 16, 2)
        a6 = self.P.rd(arg + 24, 16)
        if fam != 30 or sl != 28: return self.ret(0, 47)  # EAFNOSUPPORT
        v4map = bytes(10) + bytes([0xff, 0xff])
        if a6 == bytes(16) or a6[0] == 0xff or a6[:12] == v4map or \
                (a6[:12] == bytes(12) and a6[12:] not in (bytes(4), bytes([0, 0, 0, 1]))):
            return self.ret(0, EINVAL)                   # unspecified / multicast / v4-mapped / v4-compat
        if a6 != bytes(15) + bytes([1]): raise E.Stop(f'SIOCAIFADDR_IN6 {name} {a6.hex()}: only ::1 modelled')
        ifp['addrs'].append((30, a6, self.P.rd(arg + 80, 16)))
        self.note(f'  ioctl SIOCAIFADDR_IN6 {name} ::1/128 (in6_domifattach + in6_update_ifa)')
        return self.ret(0)
    raise E.Stop(f'ioctl socket {o["sock"]} cmd {cmd:#x} ifr_name "{name}" data {self.P.rd(arg + 16, 112).hex()}: not modelled')

_ioctl = _ioctl_net
Syscalls.sys_ioctl = _ioctl_net


# ---- threads (emu27_sched.py) ---------------------------------------------------------------------------------

Syscalls.sys___disable_threadsignal = lambda self, *a: self.ret(0)   # kern_sig.c: sets uu_flag bits, returns 0


def _bsdthread_terminate(self, stackaddr, size, kthport, sem, *a):
    """drg_libpthread kern_support.c _bsdthread_terminate: main thread stack -> REUSABLE + PROT_NONE (trunc page
    of size-1), other threads' stacks deallocated; semaphore signal (not modelled if given); thread ends."""
    P = self.P
    if size and stackaddr:
        if P.cur['kind'] == 'main':
            fs = (size - 1) & ~0x3fff
            if fs: P.mu.mem_protect(stackaddr, fs, 0)
        else:
            P.unmap(stackaddr, stackaddr + size)
    if sem and sem == (sem & 0xffffffff) and (sem & 3) == 3:
        raise E.Stop(f'bsdthread_terminate with semaphore port {sem:#x}: not modelled')
    if sem:                                              # pthread_shims.c: aligned value = ulock joiner address
        P.__dict__.setdefault('joined', set()).add(sem)
        for t in P.threads:
            if t['state'] == 'blocked' and t.get('ulock') == sem:
                raise E.Stop(f'bsdthread_terminate wakes a joiner on {sem:#x}: not modelled')
    P.cur['state'] = 'dead'
    raise E.Switch('terminated (bsdthread_terminate)')

Syscalls.sys_bsdthread_terminate = _bsdthread_terminate
Syscalls.sys___bsdthread_terminate = _bsdthread_terminate


def _bsdthread_create(self, func, funcarg, stack, pthread, flags, *a):
    """drg_libpthread kern_support.c _bsdthread_create: EINVAL unless registered and PTHREAD_START_CUSTOM
    (0x01000000); TSD base = pthread + tsd_offset (TSD_BASE_SET 0x10000000 added to flags); registers
    pc=threadstart x0=pthread x1=port x2=func x3=arg x4=stack x5=flags sp=stack; SUSPENDED (0x20000000) is
    stripped and the thread is not resumed; the port is copied into the TSD slot mach_thread_self_offset."""
    P = self.P
    flags &= 0xffffffff
    if not getattr(self, 'pth', None): return self.ret(0, EINVAL)
    port = self.space.add('send', obj=('thread', P.next_tid), type='KOBJECT')
    if not flags & 0x01000000: return self.ret(0, EINVAL)
    suspended = bool(flags & 0x20000000)
    tsd = self.pth.get('tsd', 0)
    if tsd: flags |= 0x10000000
    flags &= ~0x20000000
    if flags & 0x02000000: raise E.Stop('bsdthread_create PTHREAD_START_SETSCHED: not modelled')
    cur = self.mu.context_save()
    from unicorn.arm64_const import UC_ARM64_REG_FP, UC_ARM64_REG_LR, UC_ARM64_REG_NZCV
    for i in range(29): self.mu.reg_write(X[i], 0)
    for r in (UC_ARM64_REG_FP, UC_ARM64_REG_LR, UC_ARM64_REG_NZCV): self.mu.reg_write(r, 0)
    for i, v in enumerate((pthread, port, func, funcarg, stack, flags)): self.mu.reg_write(X[i], v)
    self.mu.reg_write(UC_ARM64_REG_SP, stack)
    self.mu.reg_write(UC_ARM64_REG_PC, self.pth['threadstart'])
    if tsd: self.mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, pthread + tsd)
    ctx = self.mu.context_save()
    self.mu.context_restore(cur)
    if tsd and self.pth.get('mts'):
        P.w64(pthread + tsd + self.pth['mts'], port)
    t = dict(tid=P.next_tid, kind='pthread', state='suspended' if suspended else 'ready', port=port, ctx=ctx)
    P.next_tid += 1
    P.threads.append(t)
    self.note(f'  bsdthread_create func {P.where(func)} -> thread {t["tid"]} port {port:#x}{" (suspended)" if suspended else ""}')
    return self.ret(pthread)

Syscalls.sys_bsdthread_create = _bsdthread_create


# ---- time: one virtual clock. uptime = host monotonic time since the emulator started + time skipped while
# every thread slept (the scheduler advances it); calendar = kern.boottime + uptime.
import time as _time
_T0 = _time.monotonic()
VSKIP = [0]

def uptime_ns(self=None):
    return int((_time.monotonic() - _T0) * 1e9) + VSKIP[0]


def _clock_get_time(self, port, body):
    """clock_oldops.c clock_get_time: SYSTEM_CLOCK rtclock_gettime (uptime), CALENDAR_CLOCK calend_gettime;
    mach_timespec_t {unsigned tv_sec; int tv_nsec}."""
    e = self.space.lookup(port)
    if not e or not (isinstance(e.get('obj'), tuple) and e['obj'][0] == 'clock'): return mig_reply(4)
    ns = uptime_ns()
    if e['obj'][1] == 1:
        ns += 1796266999 * 10**9
    return mig_reply(0, ns // 10**9 & 0xffffffff, ns % 10**9)

MIG[1000] = _clock_get_time


def _clock_sleep_trap(self):
    """clock_oldops.c clock_sleep_trap: clock 0/NULL = SYSTEM (others KERN_FAILURE); check_time: nsec >= 1e9 ->
    KERN_INVALID_VALUE; relative (TIME_RELATIVE 1) or absolute (TIME_ABSOLUTE 0); already due -> returns now;
    else the thread blocks until the alarm. Wakeup time copied out when not INVALID_ARGUMENT/FAILURE."""
    P = self.P
    name, typ, sec, nsec, wake_addr = [self.arg(i) for i in range(5)]
    name &= 0xffffffff; sec = sec & 0xffffffff; nsec = nsec & 0xffffffff
    if name:
        e = self.space.lookup(name)
        if not e or not (isinstance(e.get('obj'), tuple) and e['obj'][0] == 'clock'): return self.mret(4)
        if e['obj'][1] != 0: return self.mret(5)
    if nsec >= 10**9: return self.mret(18)
    now = uptime_ns()
    due = (now if (typ & 0xffffffff) == 1 else 0) + sec * 10**9 + nsec
    if due <= now:
        P.w32(wake_addr, now // 10**9); P.w32(wake_addr + 4, now % 10**9)
        return self.mret(0)
    P.cur.update(state='blocked', wait=f'clock_sleep until {due / 1e9:.1f}s', wake_ns=due, wake_addr=wake_addr)
    raise E.Switch(f'clock_sleep {(due - now) / 1e9:.1f}s')

Syscalls.mach_clock_sleep_trap = _clock_sleep_trap


def _semwait_signal_nocancel(self, cond, mutex, timeout, relative, tv_sec, tv_nsec, *a):
    """kern_sig.c __semwait_signal_nocancel: mutex 0 + timeout -> semaphore_timedwait_trap_internal; a semaphore
    with count > 0 is taken at once (0); else the thread waits: timeout -> ETIMEDOUT (60). tv_sec beyond 32 bits
    is truncated to 0xffffffff (EINTR on success). Absolute timeouts use nanotime (calendar)."""
    P = self.P
    cond &= 0xffffffff
    semas = self.__dict__.setdefault('semas', {})
    if cond not in semas: raise E.Stop(f'__semwait_signal on {cond:#x}: not a modelled semaphore')
    if mutex & 0xffffffff: raise E.Stop('__semwait_signal with a mutex semaphore: not modelled')
    if semas[cond] > 0:
        semas[cond] -= 1
        return self.ret(0)
    if not timeout: raise E.Stop(f'__semwait_signal without timeout on {cond:#x}: wait forever not modelled')
    sec = 0xffffffff if tv_sec >> 32 else tv_sec
    now = uptime_ns()
    if relative:
        due = now + sec * 10**9 + (tv_nsec & 0xffffffff)
    else:
        cal = now + 1796266999 * 10**9
        due = now + max(0, sec * 10**9 + (tv_nsec & 0xffffffff) - cal)
    P.cur.update(state='blocked', wait=f'semwait {cond:#x} until {due / 1e9:.1f}s', wake_ns=due, wake_addr=None,
                 wake_bsd_err=60, sema=cond)
    raise E.Switch(f'__semwait_signal {cond:#x} for {(due - now) / 1e9:.1f}s')

Syscalls.sys___semwait_signal_nocancel = _semwait_signal_nocancel


def _sigsuspend_nocancel(self, mask, *a):
    """kern_sig.c sigsuspend_nocancel: sets the thread mask, waits until a signal is delivered (EINTR).
    No signal source is modelled yet, so the thread stays blocked."""
    self.P.cur.update(state='blocked', wait='sigsuspend', sigmask=mask & 0xffffffff)
    raise E.Switch('sigsuspend')

Syscalls.sys_sigsuspend_nocancel = _sigsuspend_nocancel


def _host_get_exception_ports(self, port, body):
    """ipc_host.c host_get_exception_ports + host_priv_server.c reply: 32 port descriptors (disp 17), NDR,
    masksCnt, masks[], behaviors[], flavors[] (trimmed to masksCnt). Host exception actions at boot: port NULL,
    behavior 0, flavor 0 (ipc_host.c init); entries with equal (port, behavior, flavor) share a mask."""
    mask = struct.unpack_from('<I', body, 8)[0]
    if mask & ~0x3ffe: return mig_reply(4)                # EXC_MASK_VALID (exceptions 1..13)
    acts = self.__dict__.setdefault('host_exc', {})
    out = []
    for i in range(1, 14):
        if mask & (1 << i):
            a = acts.get(i, (0, 0, 0))
            for o in out:
                if o[1:] == a:
                    o[0] |= 1 << i; break
            else:
                out.append([1 << i, *a])
    b = struct.pack('<I', 32)
    for i in range(32):
        b += struct.pack('<IIHBB', out[i][1] if i < len(out) else 0, 0, 0, 17, 0)
    b += NDR + struct.pack('<I', len(out))
    b += b''.join(struct.pack('<I', o[0]) for o in out)
    b += b''.join(struct.pack('<i', o[2]) for o in out)
    b += b''.join(struct.pack('<i', o[3]) for o in out)
    self.note(f'  host_get_exception_ports({mask:#x}) -> {[(hex(o[0]), o[1]) for o in out]}')
    return (b,)

MIG[415] = _host_get_exception_ports


def _host_set_exception_ports(self, port, body):
    """ipc_host.c host_set_exception_ports: set_exception_ports_validation (mask within EXC_MASK_VALID; for a valid
    port the behavior must be DEFAULT/STATE/STATE_IDENTITY/(STATE_)IDENTITY_PROTECTED and the port a valid
    exception port; flavor ARM_THREAD_STATE etc.; IDENTITY_PROTECTED/BACKTRACE need MACH_EXCEPTION_CODES;
    set_exception_behavior_allowed: protected behaviors pass); no DRG MAC hook."""
    nm, _, _, disp, typ = struct.unpack_from('<IIHBB', body, 4)
    mask, beh, flavor = struct.unpack_from('<IiI', body, 4 + 12 + 8)
    if mask & ~0x3ffe: return mig_reply(4)
    base = beh & ~0xe0000000 & 0xffffffff
    if nm:
        if base not in (1, 2, 3, 4, 5): return mig_reply(4)
        # set_exception_ports_validation(NULL task, ...): ipc_is_valid_exception_port(TASK_NULL) -> true
        # (exception_policy.c: "Host level exception port has separate security policy")
    if flavor not in (0, 1, 2, 6, 7, 8, 9, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28):
        raise E.Stop(f'host_set_exception_ports flavor {flavor}: check VALID_THREAD_STATE_FLAVOR')
    if (base == 4 or beh & 0x20000000) and not beh & 0x80000000: return mig_reply(4)
    acts = self.__dict__.setdefault('host_exc', {})
    for i in range(1, 14):
        if mask & (1 << i): acts[i] = (nm, beh, flavor)
    self.note(f'  host_set_exception_ports({mask:#x}, port {nm:#x}, behavior {beh & 0xffffffff:#x}, flavor {flavor})')
    return mig_reply(0)

MIG[414] = _host_set_exception_ports


def _posix_spawn_probe(self, pidp, path, adesc, argv, envp, *a):
    """Stop with the request decoded (path, argv, _posix_spawn_args_desc sizes) before posix_spawn is modelled."""
    P = self.P
    p = P.cstr(path)
    args = []
    if argv:
        for i in range(32):
            x = P.r64(argv + 8 * i)
            if not x: break
            args.append(P.cstr(x, 256))
    d = P.rd(adesc, 0x90) if adesc else bytes(0x90)
    desc = struct.unpack('<18Q', d)
    names = ['attr', 'file_actions', 'port_actions', 'mac_ext', 'coal', 'persona', 'posix_cred', 'subsys_root', 'conclave']
    parts = {names[i]: (desc[2 * i], desc[2 * i + 1]) for i in range(9) if desc[2 * i]}
    out = [f'posix_spawn("{p}", argv {args}) desc {{{", ".join(f"{k}: {v[0]:#x}" for k, v in parts.items())}}}']
    if 'attr' in parts:
        a = P.rd(parts['attr'][1], 192)
        F = [('flags', '<h', 0), ('sigdefault', '<I', 4), ('sigmask', '<I', 8), ('pgroup', '<i', 12), ('pcontrol', '<i', 32),
             ('apptype', '<i', 36), ('cpumon_pct', '<Q', 40), ('cpumon_int', '<Q', 48), ('jetsam_flags', '<h', 64),
             ('priority', '<i', 68), ('memlimit_act', '<i', 72), ('memlimit_inact', '<i', 76), ('qos_clamp', '<Q', 80),
             ('darwin_role', '<i', 88), ('thread_limit', '<i', 92), ('max_addr', '<Q', 96), ('platform', '<i', 108),
             ('options', '<I', 128), ('port_soft', '<I', 132), ('port_hard', '<I', 136), ('fd_soft', '<I', 140),
             ('fd_hard', '<I', 144), ('crash_behavior', '<I', 148), ('dataless', '<i', 152), ('launch_type', '<B', 168),
             ('sec_flags', '<H', 170), ('kqwl_soft', '<I', 180), ('kqwl_hard', '<I', 184)]
        vals = {n: struct.unpack_from(f, a, o)[0] for n, f, o in F}
        out.append('attr ' + ' '.join(f'{k}={v:#x}' for k, v in vals.items() if v))
        out.append('binprefs ' + a[16:32].hex() + ' subcpu ' + a[112:128].hex() + f' bools {a[104:107].hex()}')
    if 'file_actions' in parts:
        fa = P.rd(parts['file_actions'][1], parts['file_actions'][0])
        alloc, cnt = struct.unpack_from('<ii', fa, 0)
        for i in range(cnt):
            o = 8 + 1040 * i
            typ, fd = struct.unpack_from('<ii', fa, o)
            oflag, mode = struct.unpack_from('<iH', fa, o + 8)
            path_ = fa[o + 16:o + 16 + 1024].split(bytes(1))[0].decode(errors='replace')
            out.append(f'fa[{i}] type {typ} fd {fd} oflag {oflag:#x} mode {mode:#o} newfd/path {struct.unpack_from("<i", fa, o + 8)[0]} "{path_}"')
    raise E.Stop(' | '.join(out) + ': not modelled')

Syscalls.sys_posix_spawn = _posix_spawn_probe


def _replay_shared_region(self, path):
    """A spawned child enters the shared region launchd created (vm_shared_region_enter at exec): the same
    mappings and slid pages. Replays launchd's recorded map_and_slide_2 request (saved by its run)."""
    import pickle
    P = self.P
    d = pickle.load(open(path, 'rb'))
    slide = d['slide']
    to_slide = []
    for r in d['rec']:
        if r[0] == 'anon':
            _, addr, size, initp, data = r
            P.map_anon(addr, size, 3, 'dsc:fd-1 data'); P.wr(addr, data)
            P.mu.mem_protect(addr, (size + 0xfff) & ~0xfff, self.prot(initp & 7) or 1)
            continue
        _, a, size, host, gpath, foff, initp, maxp, slstart, slsize = r
        st_ = os.stat(host)
        P.inodes[(ROOT_DEV, st_.st_ino)] = gpath   # fsgetpath of the region's files
        if size == 0: continue
        if initp & 0x10:
            P.map_anon(a, size, self.prot(initp & 7) or 1, 'dsc:zf')
        else:
            P.map_file(a, size, host, foff, self.prot(initp & 7) or 1, 'dsc:' + gpath.split('/')[-1])
        if maxp & 0x20:
            to_slide.append((a, size, slstart, slsize, initp))
    for a, size, slstart, slsize, initp in to_slide:
        P.mu.mem_protect(a, (size + 0xfff) & ~0xfff, 3)
        self.slide_v5(a, size, P.rd(slstart, slsize), slide)
        P.mu.mem_protect(a, (size + 0xfff) & ~0xfff, self.prot(initp & 7) or 1)
    P.sr_slide = slide
    P.sr_start = E.SR_BASE + slide
    self.load_cache_images()
    self.note(f'  [exec] child enters the shared region (slide {slide:#x}, {len(d["rec"])} mappings)')

Syscalls.replay_shared_region = _replay_shared_region


def _child_fds(self):
    """launchd's boot-task file actions: fds 0, 1, 2 opened on /dev/console (O_NOCTTY)."""
    for fd in (0, 1, 2):
        self.P.fds[fd] = {'path': '/dev/console', 'host': None, 'dir': False, 'pos': 0, 'dev': 'console'}

Syscalls.child_fds = _child_fds


def _kinfo_self(self):
    """user64_kinfo_proc for the calling process: as kinfo_proc_pid1 with this pid and p_comm. All credential
    fields are 0 (root daemons). Readers seen: libsystem_trace p_flag bit 11; CoreFoundation+0xa2324 reads
    offset 0x18c (a uid in kp_eproc) and compares it with its uid (0 = 0)."""
    b = bytearray(kinfo_proc_pid1())
    struct.pack_into('<i', b, 0x28, self.P.a.pid)
    b[0xf3:0xf3 + 17] = bytes(17)
    nm = self.P.a.exe.split('/')[-1].encode()[:16]
    b[0xf3:0xf3 + len(nm)] = nm
    return bytes(b)

_plain_answer7 = _sysctl_answer

def _sysctl_answer7(self, key, old, oldlenp, new, newlen):
    if isinstance(key, tuple) and key[:3] == (1, 14, 1) and len(key) == 4 and key[3] == self.P.a.pid \
            and self.P.a.pid != 1:
        v = _kinfo_self(self)
        if old and oldlenp:
            if self.P.r64(oldlenp) < len(v): return self.ret(0, ENOMEM)
            self.P.wr(old, v)
        if oldlenp: self.P.w64(oldlenp, len(v))
        return self.ret(0)
    return _plain_answer7(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer7


# kern_prot.c gettid: no per-thread override identity (settid never called) -> ESRCH
Syscalls.sys_gettid = lambda self, *a: self.ret(0, ESRCH)


# vfs_syscalls.c sync: flushes every mount, always returns 0
Syscalls.sys_sync = lambda self, *a: self.ret(0)


# IOUserClient.cpp is_io_server_version: IOKIT_SERVER_VERSION (osfmk/device/device_types.h) = 20210810
MIG[2877] = lambda self, port, body: NDR + struct.pack('<iQ', 0, 20210810)


def _io_registry_entry_from_path(self, port, body):
    """IOUserClient.cpp is_io_registry_entry_from_path: main port only; IORegistryEntry::fromPath; a missing
    entry is kIOReturnSuccess with a NULL object (IOTaskRegistryCompatibility applies to compat tasks only).
    Body: NDR, io_string_t as offset/count + chars."""
    import emu27_iokit as IOK
    IOK.E = E
    if port != getattr(self, 'io_main', None): return mig_reply(IOK.kIOReturnNotPrivileged)
    off, cnt = struct.unpack_from('<II', body, 8)
    path = body[16:16 + cnt].split(b'\0')[0].decode(errors='replace')
    node = IOK.adt_lookup(path)
    if node is False: raise E.Stop(f'io_registry_entry_from_path("{path}"): plane not modelled')
    if node is None:
        self.note(f'  IORegistryEntryFromPath("{path}") -> none (not in {IOK.ADT_FILE})')
        return mig_port_reply(0)
    canon = 'IODeviceTree:' + ('/' + '/'.join(c for c in path[len('IODeviceTree:'):].split('/') if c))
    names = self.__dict__.setdefault('io_names', {})
    key = 'adt:' + canon
    if key not in names:
        names[key] = self.space.add('send', obj=('io', key), type='KOBJECT')
    self.note(f'  IORegistryEntryFromPath("{path}") -> ADT node {canon} ({names[key]:#x})')
    return mig_port_reply(names[key])

MIG[2809] = _io_registry_entry_from_path


# Exit status of each child, proven by running that binary offline in this emulator (--exe/--arg). A spawn of
# anything not listed stops the run: run the child first.
CHILD_EXIT = {
    ('/sbin/fsck', ('fsck', '-qL')): (0, 'emu27 --exe /sbin/fsck --arg=-qL: no /filesystems/fstab in the ADT, '
                                          '"Skipping fsck on OS container", exit(0)'),
    ('/sbin/mount', ('mount', '-P', '1')): (0, 'emu27 --exe /sbin/mount --arg=-P --arg=1: no fstab, "data volume missing, '
                                              'but not required"; forks mount_hfs -o rw -o update /dev/emmcroot0 / (exit 0); '
                                              'prints "/dev/emmcroot0 on / (hfs, local, journaled, noatime)", exit(0)'),
    ('/usr/libexec/init_data_protection', ('/usr/libexec/init_data_protection',)): (0,
        'emu27 --exe: no IODeviceTree:/arm-io/sep in the ADT, "No SEP present on this device", exit(0)'),
    ('/usr/libexec/mobile_obliterator', ('mobile_obliterator', '--init')): (0,
        'emu27 --exe: no IODeviceTree:/options (NVRAM) in the ADT, "No obliteration needed, continue booting", exit(0)'),
    ('/sbin/mount', ('mount', '-P', '2')): (0, 'emu27 --exe /sbin/mount --arg=-P --arg=2 --root-rw: execve apfs_boot_util 2 '
        '(same pid); apfs_boot_util: snapshot list EINVAL ignored, no exclaves, no IOMedia for emmcroot0 -> overprovision '
        'setup failed, ignored; exit(0)'),
    ('/usr/libexec/MSUEarlyBootTask', ('/usr/libexec/MSUEarlyBootTask',)): (0, 'emu27 --exe --root-rw: reads '
        '/chosen boot-manifest-hash, "running in normal env", sets up its log folder, exit(0)'),
    ('/usr/libexec/sysstatuscheck', ('/usr/libexec/sysstatuscheck',)): (1, 'emu27 --exe --pid 21 --root-rw: sysctl '
        'vm.ecc.enabled ENOENT (not in the DRG kernel), stat ENOENT, exit(1); boot #9: launchd did not take the '
        'RebootOnSuccess reboot'),
    ('/usr/libexec/launchd_cache_loader', ('/usr/libexec/launchd_cache_loader',)): (0, 'emu27 --exe --pid 23: '
        'registered port 0 = launchd\'s named entry; "Using unsecure cache", "Trying to send bytes to launchd: .. '
        '16384", maps the entry, "Cache sent to launchd successfully", exit(0) (same lines as boot #9); its writes '
        'replay into launchd from /root/emu-shared-0x112000000.bin'),
}


# Boot #9 (logs/klog-boot9.txt): each of these was exec'd and launchd went on to the next boot task (none of the
# RequireSuccess / panic-on-exit flags fired), up to "Early boot complete". Outcome modelled as exit 0, no effects.
# launchd_cache_loader is deliberately absent: it sends launchd the plist cache over Mach (an effect to model).
_B9 = 'boot #9 phone log: exec\'d, launchd continued to the next boot task'
PHONE_OK = {n: _B9 for n in ('MobileAssetEarlyBootTask', 'cc_fips_test', 'keybagd', 'usermanagerd', 'dirs_cleaner',
                             'xpcroleaccountd', 'init_featureflags', 'auearlyboot', 'aidearlyboot', 'tzinit',
                             'FinishRestoreFromBackup', 'finish_demo_restore', 'prng_seedctl',
                             'init_exclavekit', 'seputil')}


def _posix_spawn(self, pidp, path, adesc, argv, envp, *a):
    """kern_exec.c posix_spawn (new process, not SETEXEC): descriptor copyin; file actions size checks
    (>= PSF_ACTIONS_SIZE(1), <= PSF_ACTIONS_SIZE(nofile), count matches: EINVAL); port actions <= PAGE_SIZE;
    persona/cred sizes (ERANGE); apptype DRIVER needs an entitlement (EPERM); crash behavior kept only with
    com.apple.private.spawn-panic-crash-behavior; pid = ++lastpid (skipping used pid/pgid/session ids);
    START_SUSPENDED leaves the child suspended until resumed."""
    P = self.P
    p = P.cstr(path)
    args = []
    if argv:
        for i in range(64):
            x = P.r64(argv + 8 * i)
            if not x: break
            args.append(P.cstr(x, 1024))
    d = P.rd(adesc, 0x90) if adesc else bytes(0x90)
    desc = struct.unpack('<18Q', d)
    asz, aptr, fsz, fptr, psz, pptr, msz, mptr, csz, cptr, persz, perptr, pcsz, pcptr = desc[:14]
    flags = apptype = crash = 0
    if asz:
        attr = P.rd(aptr, 192)
        flags = struct.unpack_from('<H', attr, 0)[0]
        apptype = struct.unpack_from('<i', attr, 36)[0]
        crash = struct.unpack_from('<I', attr, 148)[0]
        jet = struct.unpack_from('<h', attr, 64)[0]
        if flags & 0x40: raise E.Stop('posix_spawn POSIX_SPAWN_SETEXEC: not modelled')
        if flags & ~(0x4 | 0x8 | 0x80 | 0x400 | 0x4000 | 0x2) & 0xffff:
            raise E.Stop(f'posix_spawn flags {flags:#x}: unmodelled bits')
        if jet & 0x8000: raise E.Stop('posix_spawn POSIX_SPAWN_JETSAM_SET: memorystatus path not modelled')
    actions = []
    if fsz:
        if fsz < 8 + 1040 or fsz > 8 + 1040 * 10240: return self.ret(0, EINVAL)
        fa = P.rd(fptr, fsz)
        cnt = struct.unpack_from('<i', fa, 4)[0]
        if cnt <= 0 or 8 + 1040 * cnt != fsz: return self.ret(0, EINVAL)
        for i in range(cnt):
            o = 8 + 1040 * i
            typ, fd = struct.unpack_from('<ii', fa, o)
            if typ == 0:
                oflag, mode = struct.unpack_from('<iH', fa, o + 8)
                actions.append(('open', fd, fa[o + 14:o + 14 + 1024].split(bytes(1))[0].decode(errors='replace'), oflag))
            elif typ == 2:
                actions.append(('dup2', fd, struct.unpack_from('<i', fa, o + 8)[0]))
            elif typ == 1:
                actions.append(('close', fd))
            elif typ == 3:
                actions.append(('inherit', fd))
            else:
                raise E.Stop(f'posix_spawn file action type {typ}: not modelled')
    registered = []
    if psz:
        pa = P.rd(pptr, psz)
        pc = struct.unpack_from('<i', pa, 4)[0]
        acts = [struct.unpack_from('<6i', pa, 8 + 24 * i) for i in range(pc)]
        # kern_exec.c spawn port actions: PSPA_REGISTERED_PORTS at most TASK_PORT_REGISTER_MAX (3), each name
        # copied in as a send right (invalid -> EINVAL); the child's itk_registered gets them in order
        if all(a_[0] == 4 for a_ in acts):
            if len(acts) > 3: return self.ret(0, EINVAL)
            for a_ in acts:
                ent = self.space.lookup(a_[2] & 0xffffffff)
                if ent is None or ent['kind'] != 'send': return self.ret(0, EINVAL)
                registered.append(ent.get('obj'))
            acts = []
    if acts if psz else False:
        raise E.Stop(f'posix_spawn("{p}", {args}) port actions not modelled: '
                     + ', '.join(f'(type {t}, mask {m:#x}, port {n:#x}, behavior {b:#x}, flavor {f}, which {w})' for t, m, n, b, f, w in acts))
    self.spawn_registered = registered
    for o in registered:                               # the child maps launchd's pages: give it their contents
        if isinstance(o, tuple) and o[0] == 'mementry':
            open(SHARED_INIT, 'wb').write(P.rd(o[1], o[2]))
            open(f'/root/emu-shared-init-{o[1]:#x}.bin', 'wb').write(P.rd(o[1], o[2]))
    if msz: raise E.Stop('posix_spawn MAC policy extensions: not modelled')
    if csz and cptr: raise E.Stop('posix_spawn coalition info: not modelled')
    if persz and perptr: raise E.Stop('posix_spawn persona info: not modelled')
    if pcsz and pcptr: raise E.Stop('posix_spawn posix cred info: not modelled')
    if (apptype & 0xf00) == 0x700 and not ent_bool(self, 'com.apple.private.spawn-driver'):
        raise E.Stop('posix_spawn DRIVER apptype: check POSIX_SPAWN_ENTITLEMENT_DRIVER name')
    if crash and not ent_bool(self, 'com.apple.private.spawn-panic-crash-behavior'): crash = 0
    # the image: must exist, be a regular file with an execute bit (exec_activate_image -> namei/EACCES)
    try:
        st_ = os.stat(P.host(p))
    except OSError as e:
        return self.ret(0, e.errno or ENOENT)
    if not st.S_ISREG(st_.st_mode) or not st_.st_mode & 0o111: return self.ret(0, 13)
    for act in actions:
        if act[0] == 'open' and not act[2].startswith('/dev/'):
            try: os.stat(P.host(act[2]))
            except OSError: raise E.Stop(f'posix_spawn file action open("{act[2]}") would fail: child dies')
    key = (p, tuple(args))
    if key not in CHILD_EXIT and os.path.basename(p) in PHONE_OK:
        CHILD_EXIT[key] = (0, PHONE_OK[os.path.basename(p)])
    if key not in CHILD_EXIT:
        _np = getattr(self, 'lastpid', 1) + 1
        save_state(self, _np)
        raise E.Stop(f'posix_spawn("{p}", {args}) flags {flags:#x} crash {crash:#x} actions {actions}: '
                     'run this child offline first (emu27.py --exe ... --arg=...)')
    lastpid = getattr(self, 'lastpid', 1)
    used = {1} | set(getattr(self, 'children', {}))
    pid = lastpid + 1
    while pid in used: pid += 1
    status, why = CHILD_EXIT[key]
    # forkproc: p_idversion = nextpidversion++; exec_handle_sugid: another nextpidversion++
    nv = getattr(self, 'nextpidversion', 2)
    pidversion = nv + 1
    extra = CHILD_INNER.get(key, (0, 0))              # (forks, execs) the child itself performs
    self.nextpidversion = nv + 2 + 2 * extra[0] + extra[1]
    self.lastpid = pid + extra[0]
    self.__dict__.setdefault('children', {})[pid] = dict(start=max(1, uptime_ns() * 12 // 625), path=p, argv=args, suspended=bool(flags & 0x80),
                                                         crash=crash, status=status, why=why, state='running',
                                                         registered=registered)
    if pidp: P.w32(pidp, pid)
    self.children[pid]['pidversion'] = pidversion
    save_state(self, pid)
    self.note(f'  posix_spawn("{p}", {args}) -> pid {pid} pidversion {pidversion}{" (suspended)" if flags & 0x80 else ""}, '
              f'crash behavior {crash:#x}; child outcome: exit {status} [{why}]')
    if crash & 0x2 and status != 0:
        raise E.Stop(f'pid {pid} {p} would exit {status} with PANIC_ON_NON_ZERO_EXIT: kernel panic')
    return self.ret(0)

Syscalls.sys_posix_spawn = _posix_spawn


def child_exits(self, pid):
    """A resumed child runs to its proven outcome (CHILD_EXIT): exit -> zombie (p_xstat), NOTE_EXIT on
    EVFILT_PROC knotes for the pid, SIGCHLD to the parent (EVFILT_SIGNAL knotes for 20 fire)."""
    import emu27_kq as KQ
    c = self.children[pid]
    c['state'] = 'zombie'
    c['end'] = max(c.get('start', 1) + 1, uptime_ns() * 12 // 625)
    eff = CHILD_EFFECTS.get(c['path'])
    if eff: eff(self, c)
    for o in c.get('registered', []):                  # writes the child made through a shared named entry
        if isinstance(o, tuple) and o[0] == 'mementry':
            f = f'/root/emu-shared-{o[1]:#x}.bin'
            if not os.path.exists(f): raise E.Stop(f'pid {pid} shared {o[1]:#x}: run the child offline first ({f})')
            d = open(f, 'rb').read()
            base = open(f'/root/emu-shared-init-{o[1]:#x}.bin', 'rb').read()   # launchd's bytes at the spawn
            runs, i = [], 0                            # shared pages: only the child's own writes land; launchd's
            while i < len(d):                          # writes made meanwhile stay (VM_SHARE, same physical pages)
                if d[i] != base[i]:
                    j = i
                    while j < len(d) and d[j] != base[j]: j += 1
                    runs.append((i, j)); i = j
                else:
                    i += 1
            for i, j in runs: self.P.wr(o[1] + i, d[i:j])
            self.note(f'  [proc] pid {pid}: {sum(j - i for i, j in runs):#x} bytes in {len(runs)} runs it wrote '
                      f'through the named entry applied to launchd at {o[1]:#x}' + (f' (first {o[1] + runs[0][0]:#x}, last end '
                      f'{o[1] + runs[-1][1]:#x})' if runs else ''))
    self.note(f'  [proc] pid {pid} {c["path"]} exits {c["status"]} ({c["why"]})')
    kqs = ([self.kqwq] if getattr(self, 'kqwq', None) else []) + list(getattr(self, 'workloops', {}).values())
    for kq in kqs:
        for k, kn in kq.knotes.items():
            if (kn['filter'] == -5 and kn['ident'] == pid and kn['sfflags'] & 0x80000000) or \
                    (kn['filter'] == -6 and kn['ident'] == 20):
                kn['pending'] = kn.get('pending', 0) | (0x80000000 if kn['filter'] == -5 else 0)
                if kn['filter'] == -6: kn['hook32'] = kn.get('hook32', 0) + 1     # filt_signal: kn_hook32++
                if not kn['disabled'] and k not in kq.active: kq.active.append(k)
    self.__dict__.setdefault('pending_signals', []).append(20)


def _kill(self, pid, sig, posix, *a):
    """kern_sig.c kill: launchd is root (cansignal); sig 0 = existence check; SIGCONT on a START_SUSPENDED (SSTOP)
    child: p_stat SRUN + task_resume_internal; other targets/signals not modelled."""
    pid = pid & 0xffffffff; sig &= 0xffffffff
    if pid & 0x80000000 or pid == 0: raise E.Stop(f'kill({pid:#x}, {sig}) to a group: not modelled')
    if sig >= 32: return self.ret(0, EINVAL)
    ch = getattr(self, 'children', {}).get(pid)
    if pid == self.P.a.pid: raise E.Stop(f'kill(self, {sig}): not modelled')
    if ch is None: return self.ret(0, ESRCH)
    if sig == 0: return self.ret(0)
    if sig == 19:
        if ch['suspended']:
            ch['suspended'] = False
            self.note(f'  kill({pid}, SIGCONT): resumes {ch["path"]} (it exits once the launchd threads wait)')
            ch['state'] = 'running'
        return self.ret(0)
    raise E.Stop(f'kill({pid}, {sig}): not modelled')

Syscalls.sys_kill = _kill


def _reap(self, pid, statusp):
    c = self.children.pop(pid)
    if statusp: self.P.w32(statusp, (c['status'] & 0xff) << 8)    # W_EXITCODE(status, 0)
    self.note(f'  wait4 reaps pid {pid} ({c["path"]}) status {c["status"]}')
    return pid


def _wait4(self, pid, statusp, options, rusage, *a):
    """kern_exit.c wait4: pid > 0 one child (ECHILD if not ours); a zombie is reaped now (status W_EXITCODE,
    returns its pid); WNOHANG (1) returns 0; else the thread sleeps until the child exits."""
    pid = pid & 0xffffffff
    if pid & 0x80000000 and pid != 0xffffffff: raise E.Stop(f'wait4 on a process group: not modelled')
    kids = getattr(self, 'children', {})
    cands = list(kids) if pid == 0xffffffff else ([pid] if pid in kids else [])
    if not cands: return self.ret(0, 10)                             # ECHILD
    if rusage: raise E.Stop('wait4 with rusage: not modelled')
    for c in cands:
        if kids[c]['state'] == 'zombie':
            return self.ret(_reap(self, c, statusp))
    if options & 1: return self.ret(0)
    self.P.cur.update(state='blocked', wait=f'wait4 {pid if pid != 0xffffffff else -1}', wait4=(pid, statusp))
    raise E.Switch(f'wait4({pid if pid != 0xffffffff else -1}) sleeps')

Syscalls.sys_wait4_nocancel = _wait4
Syscalls.sys_wait4 = _wait4


def _wake_wait4(self, pid):
    for t in self.P.threads:
        w = t.get('wait4')
        if t['state'] == 'blocked' and w and w[0] in (pid, 0xffffffff):
            t.pop('wait4'); t.pop('wait', None)
            t['state'] = 'ready'
            t['wake_ret'] = (_reap(self, pid, w[1]), 0)
            return

_orig_child_exits = child_exits

def child_exits(self, pid):
    _orig_child_exits(self, pid)
    _wake_wait4(self, pid)


def makedev_(ma, mi):
    """bsd makedev: (major << 24) | minor"""
    return (ma << 24) | mi


def _getrlimit(self, which, rlp, *a):
    """kern_resource.c getrlimit: _RLIMIT_POSIX_FLAG (0x1000) stripped; which >= RLIM_NLIMITS (9) EINVAL;
    bsd_init.c limit0, inherited unchanged: all RLIM_INFINITY except NOFILE cur NOFILE 256 and NPROC
    maxprocperuid 1333 / maxproc 2000; STACK/DATA/CORE come from vm_initial_limit_* (not modelled yet)."""
    which = which & 0xffffffff & ~0x1000
    if which >= 9: return self.ret(0, EINVAL)
    INF = 0x7fffffffffffffff
    lims = {8: (256, INF), 7: (1333, 2000), 0: (INF, INF), 1: (INF, INF), 5: (INF, INF), 6: (INF, INF)}
    if which not in lims: raise E.Stop(f'getrlimit({which}): vm_initial_limit value not modelled')
    self.P.wr(rlp, struct.pack('<QQ', *lims[which]))
    return self.ret(0)

Syscalls.sys_getrlimit = _getrlimit


# devfs at launchd start: the nodes the DRG kernel provably creates (devfs_vfsops.c devfs_init; drg_emmc.c with
# boot #7 log "emmcroot0 ready, read-write", "BSD root: emmcroot0, major 1, minor 0"). Nodes from other drivers
# (bpf, pty, random, fsevents, dtrace, ...) are omitted: none is a block device, so lookups by block device number
# (devname_r) give the phone's answer. (name, type 'c'/'b', rdev, mode, uid, gid, ino)
DEVFS = [('console', 'c', 0, 0o622, 0, 0, 3), ('tty', 'c', 0x02000000, 0o666, 0, 0, 4),
         ('null', 'c', 0x03000002, 0o666, 0, 0, 5), ('zero', 'c', 0x03000003, 0o666, 0, 0, 6),
         ('emmcroot0', 'b', 0x01000000, 0o640, 0, 5, 20), ('remmcroot0', 'c', None, 0o640, 0, 5, 21)]
DEVFS_FSID = 0x1000013


def devfs_stat(path):
    name = path[5:].strip('/') if path.startswith('/dev/') else ''
    if name == '':
        mode, rdev, ino, uid, gid, nlink = 0o40555, 0, 2, 0, 0, 3
    else:
        e = [d for d in DEVFS if d[0] == name]
        if not e: return None
        n, t, rdev, perm, uid, gid, ino = e[0]
        if rdev is None:
            raise E.Stop(f'stat of /dev/{n}: its major is dynamic (cdevsw_add_with_bdev), not modelled')
        mode, nlink = (0o20000 if t == 'c' else 0o60000) | perm, 1
    b = struct.pack('<iHHQIIi4x', DEVFS_FSID, mode, nlink, ino, uid, gid, rdev)
    b += struct.pack('<qq', 1796266999, 0) * 4
    b += struct.pack('<qqiIIi2q', 0, 0, 0x10000 if name else 4096, 0, 0, 0, 0, 0)
    return b


def _getdirentries64(self, fd, buf, bufsize, basep, *a):
    """vfs_syscalls.c getdirentries64: struct direntry {u64 d_ino, u64 d_seekoff, u16 d_reclen, u16 d_namlen,
    u8 d_type, char d_name[namlen+1]} padded to 4; *basep = position before the read; 0 at the end."""
    P = self.P
    o = self.fileobj(fd)
    if o is None: return self.ret(0, EBADF)
    if not o['dir']: return self.ret(0, ENOTDIR)
    if 'entries' not in o:
        if o.get('devfs'):
            ents = [('.', 4, 2), ('..', 4, 2)] + [(d[0], 2 if d[1] == 'c' else 6, d[6]) for d in DEVFS]
        else:
            ents = [('.', 4, os.stat(o['host']).st_ino), ('..', 4, os.stat(os.path.dirname(o['host'])).st_ino)]
            for nm in sorted(os.listdir(o['host'])):
                hp = os.path.join(o['host'], nm)
                st_ = os.lstat(hp)
                t = 10 if st.S_ISLNK(st_.st_mode) else 4 if st.S_ISDIR(st_.st_mode) else 8
                ents.append((nm, t, st_.st_ino))
        o['entries'] = ents
    pos = o.get('dpos', 0)
    if basep: P.w64(basep, pos)
    out = b''
    while pos < len(o['entries']):
        nm, t, ino = o['entries'][pos]
        nb = nm.encode()
        reclen = (8 + 8 + 2 + 2 + 1 + len(nb) + 1 + 3) & ~3
        if len(out) + reclen > bufsize: break
        rec = struct.pack('<QQHHB', ino, pos + 1, reclen, len(nb), t) + nb + bytes(1)
        out += rec.ljust(reclen, bytes(1))
        pos += 1
    if not out and pos < len(o['entries']): return self.ret(0, EINVAL)
    o['dpos'] = pos
    P.wr(buf, out)
    return self.ret(len(out))

Syscalls.sys_getdirentries64 = _getdirentries64


def statfs_devfs():
    """devfs_statfs / vfs_get_statfs64 for /dev: f_bsize = f_iosize 512, bfree/bavail/ffree 0, f_files =
    devfs_stats.nodes (DEVFS list length here; only a count), fsid (address hash, FT_DEVFS 19), type 19,
    flags = MNT_LOCAL (devfs_mount) | MNT_DONTBROWSE (devfs_kernel_mount) | MNT_MULTILABEL (CONFIG_MACF vfc_flags)."""
    b = struct.pack('<Ii5Q2iIIII', 512, 512, 1, 0, 0, len(DEVFS) + 1, 0, DEVFS_FSID, 19, 0, 19, 0x04101000, 0)
    b += b'devfs'.ljust(16, bytes(1)) + b'/dev'.ljust(1024, bytes(1)) + b'devfs'.ljust(1024, bytes(1)) + bytes(32)
    assert len(b) == 2168
    return b


def _getfsstat64(self, buf, bufsize, flags, *a):
    """vfs_syscalls.c getfsstat64: every mount in mount-list order (root mounted first, then devfs on /dev by
    vfs_mountroot); NULL buffer -> the count; else min(count, bufsize / 2168) records."""
    mounts = [statfs_root(), statfs_devfs()]
    if not buf: return self.ret(len(mounts))
    n = min(len(mounts), bufsize // 2168)
    for i in range(n): self.P.wr(buf + 2168 * i, mounts[i])
    return self.ret(n)

Syscalls.sys_getfsstat64 = _getfsstat64


# Proven outcomes of fork()+exec children, in fork order, keyed by (forking executable, its argv[1:]).
FORK_EXIT = {
    ('/sbin/mount', ('-P', '1')): [
        ('/sbin/mount_hfs', ('-o', 'rw', '-o', 'update', '/dev/emmcroot0', '/'), 0,
         'fork child execs mount_hfs (--fork-as child); mount_hfs: GetMasterBlock EBUSY (logged), '
         'mount(hfs, /, MNT_UPDATE rw) succeeds, exit(0)'),
    ],
}


def _fork(self, *a):
    """kern_fork.c fork: the parent gets (x0 = child pid, x1 = 0), the child (x0 = parent pid, x1 = 1). This
    emulator follows one side per run (--fork-as); the child side stops at execve with the target."""
    P = self.P
    if P.a.fork_as == 'child':
        P.forked = True
        P.a.ppid, P.a.pid = P.a.pid, P.a.pid + 1
        self.mu.reg_write(X[1], 1)
        self.note(f'  fork() -> following the child (pid {P.a.pid})')
        return self.ret(P.a.ppid)
    key = (P.a.exe, tuple(P.a.arg or []))
    n = getattr(self, 'nforks', 0)
    outs = FORK_EXIT.get(key, [])
    if n >= len(outs):
        raise E.Stop(f'fork() #{n + 1} of {key}: run with --fork-as child to see what it execs, then record it')
    self.nforks = n + 1
    path, args, status, why = outs[n]
    pid = P.a.pid + 1 + n
    self.__dict__.setdefault('children', {})[pid] = dict(start=max(1, uptime_ns() * 12 // 625), path=path,
        argv=[path] + list(args), suspended=False, crash=0, status=status, why=why, state='running')
    self.mu.reg_write(X[1], 0)
    self.note(f'  fork() -> child pid {pid}: execs {path} {list(args)}, exits {status} [{why}]')
    return self.ret(pid)

Syscalls.sys_fork = _fork


def _execve(self, path, argv, envp, *a):
    P = self.P
    p = P.cstr(path)
    args = []
    for i in range(64):
        x = P.r64(argv + 8 * i)
        if not x: break
        args.append(P.cstr(x, 1024))
    raise E.Stop(f'execve("{p}", {args}) from pid {P.a.pid}: run this program offline as a child')

Syscalls.sys_execve = _execve


def _mount(self, ftype, path, flags, data, *a):
    """vfs_syscalls.c mount -> __mac_mount -> mount_common. Modelled: MNT_UPDATE of the root (VROOT) by root:
    no snapshot/TYPENAME_OVERRIDE, no DRG MAC remount hook; VFC_VFSLOCALARGS: the device path (first word of the
    args) must name a block device -> f_mntfromname = that path; update: RDONLY dropped (MNTK_WANTRDWR), the
    NOSUID..CPROTECT group replaced by the passed flags. DRG hfs_mount write-upgrade (journal open, flush volume
    header through drg_emmc, boot #7 'emmcroot0 ready, read-write'; the iOS 16 boots remounted rw on this path)."""
    P = self.P
    t = P.cstr(ftype, 16); pth = P.cstr(path); flags &= 0xffffffff
    if not (flags & 0x10000) or pth != '/' or t != 'hfs':
        raise E.Stop(f'mount("{t}", "{pth}", {flags:#x}): only the root update is modelled')
    dev = P.cstr(P.r64(data)) if data else ''
    if dev:
        d = [x for x in DEVFS if '/dev/' + x[0] == dev]
        if not d: return self.ret(0, ENOENT)
        if d[0][1] != 'b': return self.ret(0, 15)        # ENOTBLK
        ROOT_MNT['from'] = dev.encode()
    f = ROOT_MNT['flags']
    if not (flags & 0x1): f &= ~0x1
    group = 0x8 | 0x4 | 0x10 | 0x2 | 0x20 | 0x40 | 0x200000 | 0x100000 | 0x400000 | 0x2000000 | 0x10000000 | 0x80000000 | 0x400 | 0x80
    f = (f & ~group) | (flags & group)
    ROOT_MNT['flags'] = f & 0xffffffff
    self.note(f'  mount(hfs, /, update{" rw" if not flags & 1 else ""}) dev {dev} -> root flags {ROOT_MNT["flags"]:#x}')
    return self.ret(0)

Syscalls.sys_mount = _mount


def _eff_mount_hfs_update(self, c):
    """mount_hfs -o rw -o update /dev/emmcroot0 / (proven in its own run): the root is read-write, mounted from
    /dev/emmcroot0, flags 0x1480d000."""
    if c['argv'][1:] == ['-o', 'rw', '-o', 'update', '/dev/emmcroot0', '/']:
        ROOT_MNT['flags'] = 0x1480d000; ROOT_MNT['from'] = b'/dev/emmcroot0'
        self.note('  [proc] effect: root remounted read-write from /dev/emmcroot0')

def _eff_mount_p1(self, c):
    if c['argv'][1:] == ['-P', '1']:
        _eff_mount_hfs_update(self, dict(argv=['mount_hfs', '-o', 'rw', '-o', 'update', '/dev/emmcroot0', '/']))

SHARED_INIT = '/root/emu-shared-init.bin'   # parent's bytes at map time (written by launchd's run)
CHILD_EFFECTS = {'/sbin/mount_hfs': _eff_mount_hfs_update, '/sbin/mount': _eff_mount_p1}


# hvg_sysctl.c sysctl_vmm_present (arm64): IODTGetDefault("vmm-present") from /defaults; image #7's ADT
# /defaults holds only name, AAPL,phandle, no-effaceable-storage -> 0
SYSCTL['kern.hv_vmm_present'] = struct.pack('<i', 0)


def _adt_chosen(name):
    import emu27_iokit as IOK
    ch = IOK.adt_lookup('IODeviceTree:/chosen')
    return ch.prop(name) if ch else None

# kern_sysctl.c sysctl_bootobjectspath (arm64): /chosen boot-objects-path, else boot-manifest-hash as uppercase hex
# (sysctl_io_string, read-only). Image #7's ADT: no boot-objects-path, 48-byte boot-manifest-hash.
_bop = _adt_chosen('boot-objects-path')
_bmh = _adt_chosen('boot-manifest-hash')
if _bop:
    SYSCTL['kern.bootobjectspath'] = _bop.split(bytes(1))[0] + bytes(1)
elif _bmh:
    SYSCTL['kern.bootobjectspath'] = _bmh.hex().upper().encode() + bytes(1)


def _getattrlistbulk_probe(self, fd, alist, buf, size, opts, *a):
    o = self.fileobj(fd)
    if o is None: return self.ret(0, EBADF)
    if opts & 0x40:
        # FSOPT_LIST_SNAPSHOT: the directory must be a volume root (vnode_isvroot) else EINVAL. On DRG only "/"
        # is a volume root (one HFS volume; /private/var is a plain directory on it).
        if o['path'].rstrip('/') not in ('', '/'):
            return self.ret(0, EINVAL)
        raise E.Stop('getattrlistbulk FSOPT_LIST_SNAPSHOT on / (HFS snapshot dir): not modelled')
    bc, res, common, vol, d, f, fork = struct.unpack('<HHIIIII', self.P.rd(alist, 24))
    # vfs_attrlist.c readdirattr (getattrlistbulk emulation) + getattrlist_internal packing, for the subset:
    # common RETURNED_ATTRS|NAME|DEVID|OBJTYPE|FILEID, file LINKCOUNT, opts FSOPT_PACK_INVAL_ATTRS; regular files
    if common & ~0x8200000b or vol or d or f & ~0x1 or fork or opts & ~0x8 or not (common & 0x80000001) == 0x80000001:
        raise E.Stop(f'getattrlistbulk({o["path"] if o else fd}, common {common:#x} vol {vol:#x} dir {d:#x} file {f:#x} '
                     f'fork {fork:#x}, size {size:#x}, opts {opts:#x}): not modelled')
    if o.get('host') is None or not o['dir']:
        raise E.Stop(f'getattrlistbulk on {o["path"]} (overlay or not a directory): not modelled')
    if 'bulk' not in o:                                # HFS catalog order (names here are plain ASCII)
        o['bulk'] = sorted(n for n in os.listdir(o['host']) if n not in ('.', '..'))
    out, count = b'', 0
    while o['bulk']:
        name = o['bulk'][0]
        st_ = os.lstat(os.path.join(o['host'], name))
        if not st.S_ISREG(st_.st_mode):
            raise E.Stop(f'getattrlistbulk entry {name}: non-regular file not modelled')
        ret = [common | 0x80000000, 0, 0, f, 0]
        fixed = struct.pack('<5I', *ret)
        ref_pos = 4 + len(fixed)                       # attrreference_t of ATTR_CMN_NAME
        fixed += b'\0' * 8
        if common & 0x2: fixed += struct.pack('<I', ROOT_DEV)
        if common & 0x8: fixed += struct.pack('<I', 1)            # VREG
        if common & 0x02000000: fixed += struct.pack('<Q', st_.st_ino)
        if f & 0x1: fixed += struct.pack('<I', st_.st_nlink)
        nb = name.encode() + b'\0'
        var = nb + b'\0' * ((-len(nb)) % 4)
        ent = bytearray(struct.pack('<I', 0) + fixed + var)
        struct.pack_into('<iI', ent, ref_pos, 4 + len(fixed) - ref_pos, len(nb))
        ent += b'\0' * ((-len(ent)) % 8)               # pad_bytes to 8; the length field holds the padded size
        struct.pack_into('<I', ent, 0, len(ent))
        if len(out) + len(ent) > size: break
        out += ent; count += 1; o['bulk'].pop(0)
    if out: self.P.wr(buf, out)
    self.note(f'  getattrlistbulk({o["path"]}) -> {count} entries')
    return self.ret(count)

Syscalls.sys_getattrlistbulk = _getattrlistbulk_probe


# kern_sysctl.c sysctl_exclaves_status -> exclaves_get_status: no CONFIG_EXCLAVES on DRG -> NOT_SUPPORTED 0xff
SYSCTL['kern.exclaves_status'] = struct.pack('<i', 0xff)


# IOPMrootDomain.cpp sysctl_jetsam_properties_product_type: /product jetsam-properties-product-type (absent in image
# #7's ADT) else the service root's target-type (the platform-expert device takes the ADT root properties:
# target-type "N104") via sysctl_io_string
SYSCTL['hw.jetsam_properties_product_type'] = b'N104\0'


# kern_mib.c sysctl_mempath: write by pid 1 only (EPERM), newlen <= PATH_MAX (EOVERFLOW); read needs
# com.apple.private.kernel.mempath-read-only (EPERM), unset -> EIO; read returns the stored bytes + NUL
MEMPATH = [None]
_plain_answer8 = _sysctl_answer

def _sysctl_answer8(self, key, old, oldlenp, new, newlen):
    if key == 'hw.mempath':
        if new:
            if self.P.a.pid != 1: return self.ret(0, EPERM)
            if newlen > 1024: return self.ret(0, 84)
            MEMPATH[0] = self.P.rd(new, newlen) + bytes(1)
            self.note(f'  hw.mempath <- "{MEMPATH[0][:-1].decode(errors="replace")}"')
            return self.ret(0)
        if not ent_bool(self, 'com.apple.private.kernel.mempath-read-only'): return self.ret(0, EPERM)
        if MEMPATH[0] is None: return self.ret(0, 5)
        v = MEMPATH[0]
        if old:
            if self.P.r64(oldlenp) < len(v): return self.ret(0, ENOMEM)
            self.P.wr(old, v)
        if oldlenp: self.P.w64(oldlenp, len(v))
        return self.ret(0)
    return _plain_answer8(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer8
SYSCTL.setdefault('hw.mempath', b'')


# ---- write overlay: what the system creates on the (read-write) root; the root image is never modified --------
UMASK = [0o022]                                          # CMASK for initproc and its children


def ovl_norm(self, path):
    """Canonical guest path: relative paths from cwd, the parent resolved through the root's symlinks."""
    if not path.startswith('/'):
        path = getattr(self.P, 'cwd', '/') + '/' + path
    path = os.path.normpath(path)
    if path == '/': return path
    par, base = os.path.split(path)
    ov = self.__dict__.get('ovl', {})
    if par in ov or par == '/':
        return os.path.join(par, base)
    try:
        hp = self.P.host(par)
        if hp.startswith(self.P.root):
            par = os.path.normpath('/' + os.path.relpath(hp, self.P.root))
    except OSError:
        pass
    if par in ov or par == '/':
        return os.path.join(par, base)
    return os.path.join(ovl_norm(self, par) if par != os.path.dirname(par) else par, base)


def ovl_get(self, path):
    return self.__dict__.setdefault('ovl', {}).get(ovl_norm(self, path))


def ovl_stat(ov):
    b = struct.pack('<iHHQIIi4x', ROOT_DEV, ov['mode'], 2 if ov['type'] == 'dir' else 1, ov['ino'], ov['uid'], ov['gid'], 0)
    b += struct.pack('<qq', 1796266999, 0) * 4
    size = len(ov['data']) if ov['type'] == 'file' else 0
    b += struct.pack('<qqiIIi2q', size, (size + 511) // 512, 4096, 0, 0, 0, 0, 0)
    return b


def path_exists(self, path):
    if ovl_get(self, path) is not None: return True
    try:
        return os.path.lexists(self.P.host(path))
    except OSError:
        return False


def path_isdir(self, path):
    ov = ovl_get(self, path)
    if ov is not None: return ov['type'] == 'dir'
    try:
        return os.path.isdir(self.P.host(path))
    except OSError:
        return False


def parent_gid(self, path):
    par = os.path.dirname(ovl_norm(self, path))
    ov = ovl_get(self, par)
    if ov is not None: return ov['gid']
    return os.stat(self.P.host(par)).st_gid


def _mkdirat(self, dirfd, path, mode, *a):
    """vfs_syscalls.c mkdirat: EEXIST if the name exists, ENOENT/ENOTDIR if the parent is missing/not a dir;
    the directory gets mode & ~umask, uid = euid 0, gid = the parent's (BSD rule). Kept in the overlay."""
    p = self.P.cstr(path)
    if not p.startswith('/') and (dirfd & 0xffffffff) != 0xfffffffe:
        raise E.Stop(f'mkdirat relative to fd {dirfd}: not modelled')
    n = ovl_norm(self, p)
    if path_exists(self, n): return self.ret(0, 17)
    par = os.path.dirname(n)
    if not path_exists(self, par): return self.ret(0, ENOENT)
    if not path_isdir(self, par): return self.ret(0, ENOTDIR)
    ino = 0x7f000000 + len(self.__dict__.setdefault('ovl', {}))
    self.ovl[n] = dict(type='dir', mode=0o40000 | (mode & 0o7777 & ~UMASK[0]), uid=0, gid=parent_gid(self, n), ino=ino)
    self.note(f'  [fs] mkdir {n} {mode & ~UMASK[0] & 0o7777:o}')
    return self.ret(0)

Syscalls.sys_mkdirat = _mkdirat


def _unlink(self, path, *a):
    """vfs_syscalls.c unlink1: ENOENT if missing, EPERM for a directory (VDIR -> EPERM); a file the guest made
    (overlay) is removed. Removing a file of the root image is not modelled (the emulator never changes it)."""
    p = self.P.cstr(path)
    n = ovl_norm(self, p)
    if not path_exists(self, n): return self.ret(0, ENOENT)
    if path_isdir(self, n): return self.ret(0, 1)
    if n in self.__dict__.get('ovl', {}):
        del self.ovl[n]
        self.note(f'  [fs] unlink {n}')
        return self.ret(0)
    raise E.Stop(f'unlink("{n}") of a root-image file: not modelled')

Syscalls.sys_unlink = _unlink


def _coalition(self, op, cidp, flags, *a):
    """sys_coalition.c coalition(): launchd sits in the privileged init coalitions; COALITION_OP_CREATE (1):
    flags within COALITION_CREATE_FLAGS_MASK 0xFF3, type (flags & 0xF0) >> 4 <= COALITION_TYPE_MAX 1 (EINVAL);
    cid = coalition_next_id++ (coalition_init made init + corpse coalitions for resource (1, 2) and jetsam (3, 4),
    so launchd's first is 5); copyout u64 cid."""
    op &= 0xffffffff; flags &= 0xffffffff
    if op != 1: raise E.Stop(f'coalition op {op} flags {flags:#x}: not modelled')
    if flags & ~0xff3 or (flags & 0xf0) >> 4 > 1: return self.ret(0, EINVAL)
    cid = getattr(self, 'next_coalition', 5)
    self.next_coalition = cid + 1
    self.P.w64(cidp, cid)
    self.__dict__.setdefault('coalitions', {})[cid] = dict(type=(flags & 0xf0) >> 4, role=(flags >> 8) & 0xf, flags=flags)
    self.note(f'  coalition create type {(flags & 0xf0) >> 4} role {(flags >> 8) & 0xf} flags {flags:#x} -> cid {cid}')
    return self.ret(0)

Syscalls.sys_coalition = _coalition


def _record_system_event(self, typ, subsystem, event, payload, *a):
    """bsd/kern/sys_record_event.c: EPERM without com.apple.private.record_system_event; event/payload by
    copyinstr into 64/96-byte buffers (ENAMETOOLONG if longer); record_system_event_no_varargs prints the
    "[System Event]" console line the phone log shows."""
    if not ent_bool(self, 'com.apple.private.record_system_event'): return self.ret(0, EPERM)
    out = []
    for addr, mx in ((event, 64), (payload, 96)):
        s = self.P.cstr(addr)
        if len(s.encode()) + 1 > mx: return self.ret(0, 63)
        out.append(s)
    self.note(f'[System Event] type {typ & 0xff} subsystem {subsystem & 0xff} [Event: {out[0]}] {out[1]}')
    return self.ret(0)

Syscalls.sys_sys_record_system_event = _record_system_event
Syscalls.sys_record_system_event = _record_system_event
Syscalls.sys_mkdir = lambda self, path, mode, *a: _mkdirat(self, 0xfffffffe, path, mode)


def _chmod_path(self, n, mode):
    if not path_exists(self, n): return ENOENT
    ov = ovl_get(self, n)
    if ov is not None:
        ov['mode'] = (ov['mode'] & ~0o7777) | (mode & 0o7777)
    else:
        self.__dict__.setdefault('meta', {}).setdefault(n, {})['mode'] = mode & 0o7777
    self.note(f'  [fs] chmod {n} {mode & 0o7777:o}')
    return 0


def _chmod(self, path, mode, *a):
    """vfs_syscalls.c chmod: root may set any mode (incl. sticky on directories)."""
    return self.ret(0, _chmod_path(self, ovl_norm(self, self.P.cstr(path)), mode))


def _chown_path(self, n, uid, gid):
    if not path_exists(self, n): return ENOENT
    ov = ovl_get(self, n)
    tgt = ov if ov is not None else self.__dict__.setdefault('meta', {}).setdefault(n, {})
    if uid != 0xffffffff: tgt['uid'] = uid
    if gid != 0xffffffff: tgt['gid'] = gid
    self.note(f'  [fs] chown {n} {uid if uid != 0xffffffff else "-"}:{gid if gid != 0xffffffff else "-"}')
    return 0


def _chown(self, path, uid, gid, *a):
    """vfs_syscalls.c chown/lchown: root may set owner and group (-1 = unchanged)."""
    return self.ret(0, _chown_path(self, ovl_norm(self, self.P.cstr(path)), uid & 0xffffffff, gid & 0xffffffff))

Syscalls.sys_chmod = _chmod
Syscalls.sys_chown = _chown
Syscalls.sys_lchown = _chown


def _open_dprotected_np(self, path, flags, klass, dpflags, mode, *a):
    """vfs_syscalls.c open_dprotected_np: O_DP_AUTHENTICATE -> EINVAL; raw modes with O_RDWR/O_WRONLY -> EINVAL;
    O_DP_GETRAWUNENCRYPTED needs com.apple.private.security.file-unencrypt-access (EPERM); then open1at with
    FENCRYPTED. DRG HFS: cp_handle_open returns 0 for non-regular files and on a mount without MNT_CPROTECT (the
    root's flags have none), so this is the plain open. O_CREAT with a class: not modelled."""
    flags &= 0xffffffff; dpflags &= 0xffffffff
    if dpflags & 0x4: return self.ret(0, EINVAL)
    if dpflags & 0x3 and flags & 0x3: return self.ret(0, EINVAL)
    if dpflags & 0x2 and not ent_bool(self, 'com.apple.private.security.file-unencrypt-access'): return self.ret(0, EPERM)
    if flags & 0x200: raise E.Stop('open_dprotected_np with O_CREAT: overlay file creation not modelled')
    return self.sys_open(path, flags, mode)

Syscalls.sys_open_dprotected_np = _open_dprotected_np


def _pipe(self, *a):
    """sys_pipe.c pipe: two descriptors (lowest free), read end then write end; returned in x0/x1."""
    pp = dict(buf=bytearray(), readers=1, writers=1)
    r = self.newfd({'path': '<pipe r>', 'host': None, 'dir': False, 'pos': 0, 'pipe': pp, 'end': 'r'})
    w = self.newfd({'path': '<pipe w>', 'host': None, 'dir': False, 'pos': 0, 'pipe': pp, 'end': 'w'})
    self.mu.reg_write(X[1], w)
    return self.ret(r)

Syscalls.sys_pipe = _pipe


def _mig_str(body, off):
    """MIG inline io_name_t: u32 offset, u32 count, chars padded to 4 -> (string, next offset)."""
    cnt = struct.unpack_from('<I', body, off + 4)[0]
    sv = body[off + 8:off + 8 + cnt].split(bytes(1))[0].decode(errors='replace')
    return sv, off + 8 + ((cnt + 3) & ~3)


def serialize_osdata(b):
    """OSSerializeBinary of one OSData: signature 0xd3, key kOSSerializeData | len | end, bytes padded to 4."""
    out = struct.pack('<II', 0xd3, 0x0a000000 | 0x80000000 | len(b)) + b
    return out + bytes(-len(out) % 4)


def _io_get_property_bin_buf(self, port, body):
    """IOUserClient.cpp is_io_registry_entry_get_property_bin_buf: CHECK(IORegistryEntry); no DRG MAC hook;
    property missing -> kIOReturnNotFound; serialize; if buf and len <= bufsize: copyout to buf, bufsize = len,
    no OOL data; else OOL. Device-tree entries: ADT properties are OSData."""
    import emu27_iokit as IOK
    e = self.space.lookup(port)
    obj = e.get('obj') if e else None
    if not (isinstance(obj, tuple) and obj[0] == 'io' and str(obj[1]).startswith('adt:')):
        raise E.Stop(f'get_property_bin_buf on {port:#x} ({obj}): only ADT entries modelled')
    plane, off = _mig_str(body, 8)
    name, off = _mig_str(body, off)
    options, buf, bufsize = struct.unpack_from('<IQQ', body, off)
    if options: raise E.Stop(f'get_property_bin_buf options {options:#x} (recursive): not modelled')
    node = IOK.adt_lookup(obj[1][4:])
    v = node.prop(name) if node is not None else None
    if v is None:
        self.note(f'  IORegistryEntryCreateCFProperty({obj[1][4:]}, "{name}") -> not found')
        return mig_reply(IOK.kIOReturnNotFound)
    ser = serialize_osdata(v)
    if not (buf and len(ser) <= bufsize):
        raise E.Stop('get_property_bin_buf: OOL reply path not modelled')
    self.P.wr(buf, ser)
    self.note(f'  IORegistryEntryCreateCFProperty({obj[1][4:]}, "{name}") -> {len(v)} bytes')
    return (struct.pack('<I', 1) + struct.pack('<QBBBBI', 0, 0, 0, 0, 1, 0) + NDR + struct.pack('<QI', len(ser), 0),)

MIG[2889] = _io_get_property_bin_buf


def ovl_open_write(self, p, flags, mode):
    """vfs open1 for writing/creating, kept in the overlay: O_CREAT|O_EXCL on an existing name EEXIST; missing
    name without O_CREAT ENOENT; parent missing ENOENT / not a dir ENOTDIR; a new file gets mode & ~umask,
    uid 0, the parent's gid; an existing root file is copied into the overlay before the first write; O_TRUNC
    empties it; O_APPEND writes at the end. Returns (fd, 0) or (0, errno)."""
    n = ovl_norm(self, p)
    ov = ovl_get(self, n)
    exists = ov is not None or path_exists(self, n)
    if exists and flags & 0x200 and flags & 0x800: return 0, 17
    if not exists:
        if not flags & 0x200: return 0, ENOENT
        par = os.path.dirname(n)
        if not path_exists(self, par): return 0, ENOENT
        if not path_isdir(self, par): return 0, ENOTDIR
        ov = dict(type='file', mode=0o100000 | (mode & 0o7777 & ~UMASK[0]), uid=0, gid=parent_gid(self, n),
                  ino=0x7f000000 + len(self.__dict__.setdefault('ovl', {})), data=bytearray())
        self.ovl[n] = ov
        self.note(f'  [fs] create {n}')
    elif ov is None:
        hp = self.P.host(n)
        if os.path.isdir(hp): return 0, EISDIR
        st_ = os.stat(hp)
        ov = dict(type='file', mode=st_.st_mode, uid=st_.st_uid, gid=st_.st_gid, ino=st_.st_ino,
                  data=bytearray(open(hp, 'rb').read()))
        self.__dict__.setdefault('ovl', {})[n] = ov
        self.note(f'  [fs] write-open {n} (copied into the overlay)')
    elif ov['type'] == 'dir':
        return 0, EISDIR
    if flags & 0x400: ov['data'] = bytearray()
    fd = self.newfd({'path': n, 'host': None, 'dir': False, 'pos': 0, 'ovlf': ov, 'acc': flags & 3,
                     'append': bool(flags & 0x8), 'oflags': flags})
    return fd, 0


# Processes the boot-task children create themselves (they advance lastpid / nextpidversion like any fork/exec):
# (forks, execs). mount -P 1 forks once and that child execs mount_hfs; mount -P 2 execs apfs_boot_util.
CHILD_INNER = {('/sbin/mount', ('mount', '-P', '1')): (1, 1), ('/sbin/mount', ('mount', '-P', '2')): (0, 1)}


def _task_info(self, port, body):
    """task.c task_info (task_info_from_user, MIG 3405): TASK_AUDIT_TOKEN (15) needs count >= 8 (else
    KERN_INVALID_ARGUMENT): {auid AU_DEFAUDITID -1, euid 0, egid 0, ruid 0, rgid 0, pid, asid
    AU_DEFAUDITSID 0, pidversion} (no setaudit in these processes: the default audit session)."""
    flavor, cnt = struct.unpack_from('<iI', body, 8)
    if port != 0x203: raise E.Stop(f'task_info on {port:#x}: other tasks not modelled')
    if flavor == 15:
        if cnt < 8: return mig_reply(4)
        return mig_reply(0, arr=[-1, 0, 0, 0, 0, self.P.a.pid, 0, self.P.a.pidversion])
    raise E.Stop(f'task_info flavor {flavor} count {cnt}: not modelled')

MIG[3405] = _task_info


def save_state(self, pid):
    """Kernel state a child sees at its spawn (sysctls launchd set, hostname, root mount, mempath, commpage
    dyld flags): /root/emu-state-<pid>.pkl, loaded by a child run with --pid <pid>."""
    import pickle
    st_ = dict(sysctl={k: v for k, v in SYSCTL.items()}, hostname=HOSTNAME[0], root=dict(ROOT_MNT),
               mempath=MEMPATH[0], dyld_flags=self.P.rd(E.COMMPAGE + 0x160, 8),
               registered=getattr(self, 'spawn_registered', []))
    pickle.dump(st_, open(f'/root/emu-state-{pid}.pkl', 'wb'))


def load_state(self, pid):
    import pickle
    try:
        st_ = pickle.load(open(f'/root/emu-state-{pid}.pkl', 'rb'))
    except OSError:
        return False
    SYSCTL.update(st_['sysctl']); HOSTNAME[0] = st_['hostname']; ROOT_MNT.update(st_['root'])
    MEMPATH[0] = st_['mempath']
    self.registered = [self.space.add('send', obj=o) for o in st_.get('registered', [])]
    if self.registered: self.note(f'  [exec] registered ports from launchd: {list(zip(map(hex, self.registered), st_["registered"]))}')
    self.P.mu.mem_protect(E.COMMPAGE, 0x4000, 3); self.P.wr(E.COMMPAGE + 0x160, st_['dyld_flags'])
    self.P.mu.mem_protect(E.COMMPAGE, 0x4000, 1)
    self.note(f'  [exec] child state from launchd at spawn of pid {pid}: root flags {ROOT_MNT["flags"]:#x}')
    return True


# numeric names of string sysctls launchd sets by name (bsd/sys/sysctl.h: KERN_OSVERSION 65)
OID_ALIAS = {(1, 65): 'kern.osversion'}
_plain_answer9 = _sysctl_answer

def _sysctl_answer9(self, key, old, oldlenp, new, newlen):
    if isinstance(key, tuple) and key in OID_ALIAS:
        key = OID_ALIAS[key]
    return _plain_answer9(self, key, old, oldlenp, new, newlen)

_sysctl_answer = _sysctl_answer9
