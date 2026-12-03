"""Port-right table for emu27: what the task's IPC space holds (osfmk/ipc, xnu-12377 + DRG patches).

launchd's space policy: ipc_policy_for_task() -> TFRO_PLATFORM (DRG AMFI: CS_PLATFORM_BINARY) gives
IPC_SPACE_POLICY_PLATFORM | IPC_POLICY_ENHANCED_VMAX, so ipc_should_apply_policy(policy, ENHANCED_V1) is true.
Kernel = DEVELOPMENT (kernel.development.drg): mach_port_construct_check_service_port skips the initproc check.
"""
import struct

E = None

KERN_SUCCESS, KERN_INVALID_ARGUMENT, KERN_INVALID_VALUE, KERN_DENIED = 0, 4, 18, 53
KERN_MEMORY_ERROR, MACH_SEND_INVALID_DEST = 10, 0x10000003
MPO = dict(CONTEXT_AS_GUARD=0x1, QLIMIT=0x2, TEMPOWNER=0x4, IMPORTANCE_RECEIVER=0x8, INSERT_SEND_RIGHT=0x10,
           STRICT=0x20, DENAP_RECEIVER=0x40, IMMOVABLE_RECEIVE=0x80, FILTER_MSG=0x100, TG_BLOCK_TRACKING=0x200,
           ENFORCE_REPLY_PORT_SEMANTICS=0x2000)
MPO_OPTIONS_MASK = 0x23ff
MPO_PORT_TYPE_MASK = 0x1dc00
PORT_TYPES = {0x0: 'PORT', 0x400: 'SERVICE_PORT', 0x800: 'CONNECTION_PORT', 0x1000: 'REPLY_PORT',
              0x4000: 'WEAK_REPLY_PORT', 0x4400: 'NOTIFICATION_PORT', 0x8000: 'EXCEPTION_PORT',
              0x10000: 'CONNECTION_PORT_WITH_PORT_ARRAY'}
MACH_PORT_QLIMIT_MAX = 1024
XPC_DOMAIN_PORT = 7


class Space:
    def __init__(self, S):
        self.S = S
        self.next = 0x1003                        # emu27 name counter (+0x100 per name)
        self.e = {0x203: dict(kind='send', obj='task'), 0x103: dict(kind='send', obj='thread'),
                  0x307: dict(kind='send', obj='host')}

    def new_name(self):
        self.next += 0x100
        return self.next

    def add(self, kind, **kw):
        n = self.new_name()
        self.e[n] = dict(kind=kind, msgs=[], **kw)
        return n

    def lookup(self, name):
        return self.e.get(name)


def construct(S, opts_addr, context):
    """mach_port_construct (+ _kernelrpc_mach_port_construct_trap copyin of 24-byte mach_port_options_t)."""
    P = S.P
    try:
        o = P.rd(opts_addr, 24)
    except Exception:
        return KERN_MEMORY_ERROR, None            # mach_copyin failure
    flags, qlimit = struct.unpack_from('<II', o, 0)
    u64 = struct.unpack_from('<Q', o, 8)[0]
    u32 = struct.unpack_from('<I', o, 8)[0]
    if flags & ~(MPO_OPTIONS_MASK | MPO_PORT_TYPE_MASK) & 0xffffffff:
        return KERN_INVALID_ARGUMENT, None
    pt = flags & MPO_PORT_TYPE_MASK
    if pt not in PORT_TYPES:
        return KERN_INVALID_ARGUMENT, None
    typ = PORT_TYPES[pt]
    svc = None
    if typ == 'SERVICE_PORT':
        if not u64: return KERN_INVALID_ARGUMENT, None
        try:
            spi = P.rd(u64, 256)
        except Exception:
            return KERN_MEMORY_ERROR, None
        nm = spi[:255]
        if b'\0' not in nm: return KERN_INVALID_ARGUMENT, None
        if (flags & MPO['CONTEXT_AS_GUARD']) and not (flags & MPO['STRICT']): return KERN_INVALID_ARGUMENT, None
        svc = (nm.split(b'\0')[0].decode(errors='replace'), spi[255])
        io = 'BOOTSTRAP_PORT' if spi[255] == XPC_DOMAIN_PORT else (
            'SERVICE_PORT' if flags & MPO['ENFORCE_REPLY_PORT_SEMANTICS'] else 'WEAK_SERVICE_PORT')
    elif typ == 'CONNECTION_PORT':
        if not u32: return KERN_INVALID_ARGUMENT, None
        raise E.Stop(f'mach_port_construct CONNECTION_PORT (service {u32:#x}): label derivation not modelled')
    else:
        io = typ                                   # REPLY_PORT stays IOT_REPLY_PORT: platform space applies ENHANCED_V1
    if typ in ('WEAK_REPLY_PORT', 'CONNECTION_PORT_WITH_PORT_ARRAY'):
        raise E.Stop(f'mach_port_construct {typ}: pol_construct_entitlement check not modelled (flags {flags:#x})')
    if flags & MPO['QLIMIT'] and qlimit > MACH_PORT_QLIMIT_MAX:
        return KERN_INVALID_VALUE, None
    if flags & MPO['TG_BLOCK_TRACKING']:
        raise E.Stop('mach_port_construct MPO_TG_BLOCK_TRACKING: task role check not modelled')
    name = S.space.add('recv', type=io, flags=flags, svc=svc, send=1 if flags & MPO['INSERT_SEND_RIGHT'] else 0,
                       guard=context if flags & MPO['CONTEXT_AS_GUARD'] else None, context=context,
                       qlimit=qlimit if flags & MPO['QLIMIT'] else 5)
    S.note(f'  mach_port_construct {typ}{" svc " + repr(svc) if svc else ""} flags {flags:#x} -> {name:#x} ({io})')
    return KERN_SUCCESS, name


# ipc_policy.c ipc_policy_array: pol_movable_send per port type (kobjects: false)
MOVABLE_SEND = {'PORT_SET': False, 'PORT': True, 'SERVICE_PORT': True, 'BOOTSTRAP_PORT': True,
                'WEAK_SERVICE_PORT': True, 'CONNECTION_PORT': False, 'CONNECTION_PORT_WITH_PORT_ARRAY': True,
                'NOTIFICATION_PORT': False, 'EXCEPTION_PORT': True, 'TIMER_PORT': True, 'REPLY_PORT': False,
                'SPECIAL_REPLY_PORT': False, 'WEAK_REPLY_PORT': True}


def send_right_type(S, name):
    """Port type behind a send right the task holds (None: no send right under that name)."""
    e = S.space.lookup(name)
    if e is None: return None
    if e['kind'] == 'recv': return e.get('type') if e.get('send') else None
    if e['kind'] in ('send', 'sonce'): return e.get('type', 'KOBJECT')
    return None
