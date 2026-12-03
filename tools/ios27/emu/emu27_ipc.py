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


# ---- message queues ---------------------------------------------------------------------------------------------
NDR = bytes([0, 0, 0, 0, 1, 0, 0, 0])
TRAILER_SIZE = {0: 8, 1: 12, 2: 20, 3: 52, 4: 60, 7: 68}          # REQUESTED_TRAILER_SIZE_NATIVE, else max 68


def trailer(elements, seqno, sec=(0, 1), audit=(0,) * 8, ctx=0):
    """mach_msg_mac_trailer_t prefix of the requested size (kernel sender: KERNEL_SECURITY/AUDIT_TOKEN_VALUE)."""
    size = TRAILER_SIZE.get(elements, 68)
    full = struct.pack('<5I8IQII', 0, size, seqno, sec[0], sec[1], *audit, ctx, 0, 0)
    return full[:size]


def enqueue(S, name, msg):
    """Queue a message on the receive right `name` (msg: bits, id, remote, body, sender, audit) and activate the
    EVFILT_MACHPORT knotes on it or on a port set holding it (filt_machportevent)."""
    e = S.space.lookup(name)
    if e is None or e['kind'] != 'recv':
        raise E.Stop(f'enqueue to {name:#x}: not a receive right in the model')
    e['seq'] = e.get('seq', 0) + 1
    msg['seqno'] = e['seq'] - 1
    e['msgs'].append(msg)
    sets = [n for n, x in S.space.e.items() if x['kind'] == 'pset' and name in x.get('members', [])]
    kqs = []
    if getattr(S, 'kqwq', None): kqs.append(S.kqwq)
    kqs += list(getattr(S, 'workloops', {}).values()) + list(getattr(S, 'kqfiles', {}).values())
    for kq in kqs:
        for k, kn in kq.knotes.items():
            if kn['filter'] == -8 and (kn['ident'] & 0xffffffff) in [name] + sets and not kn['disabled']:
                if k not in kq.active: kq.active.append(k)
                S.note(f'  [ipc] message {msg["id"]:#x} on {name:#x} activates {kq.kind} knote {k}')
    S.note(f'  [ipc] queued message id {msg["id"]:#x} on {name:#x} ({len(e["msgs"])} queued)')


def kernel_notification(S, notify_name, msgid, body):
    """A kernel MIG simpleroutine to a send-once right made from notify_name's receive right: the receiver sees
    msgh_bits = MACH_MSGH_BITS(0, MACH_MSG_TYPE_PORT_SEND_ONCE 18), remote 0, local = notify_name."""
    enqueue(S, notify_name, dict(bits=18 << 8, id=msgid, remote=0, body=body, sec=(0, 1), audit=(0,) * 8))


def copyout_message(S, name, msg, elements):
    """User image of a received message: header (bits, size, remote, local, voucher, id) + body + trailer."""
    size = 24 + len(msg['body'])
    hdr = struct.pack('<IIIIIi', msg['bits'], size, msg['remote'], name, 0, msg['id'])
    return hdr + msg['body'] + trailer(elements, msg['seqno'], msg['sec'], msg['audit']), size


def request_notification(S):
    """_kernelrpc_mach_port_request_notification_trap + mach_port_request_notification (SEND_POSSIBLE /
    DEAD_NAME / NO_SENDERS / PORT_DESTROYED). Returns the kern_return_t."""
    P = S.P
    task, name, msgid, sync, notify, poly, prevp = [S.arg(i) & (0xffffffff if i < 6 else 2**64 - 1) for i in range(7)]
    if task != 0x203: return MACH_SEND_INVALID_DEST
    if poly not in (0x12, 0x15): return MACH_SEND_INVALID_DEST        # copyin type must be PORT_SEND_ONCE
    if notify and notify != 0xffffffff:
        ne = S.space.lookup(notify)
        if ne is None: return 0x10000010 if poly == 0x12 else 0x10000007   # copyin failure (invalid right)
        if poly == 0x15 and ne['kind'] != 'recv': return 0x10000007
        if not CAN_RECEIVE_NOTIFICATIONS.get(ne.get('type'), False):
            raise E.Stop(f'request_notification: notify port {notify:#x} type {ne.get("type")} cannot receive '
                         'notifications (kernel raises EXC_GUARD kGUARD_EXC_INVALID_NOTIFICATION_PORT)')
    if notify == 0xffffffff: return 20                                 # KERN_INVALID_CAPABILITY (IP_DEAD)
    if name == 0 or name == 0xffffffff: return KERN_INVALID_ARGUMENT
    e = S.space.lookup(name)
    if msgid in (0x42, 0x48):                                           # SEND_POSSIBLE / DEAD_NAME
        if e is None: return 15                                         # KERN_INVALID_NAME
        if e['kind'] == 'dead':
            raise E.Stop('request_notification on a dead name: not modelled')
        if e['kind'] not in ('recv', 'send', 'sonce'): return 17        # KERN_INVALID_RIGHT
        if e['kind'] == 'recv' and not e.get('send'): return 17
        prev = e.get('request', 0)
        e['request'] = 0
        if msgid == 0x42 and sync and notify:
            full = e['kind'] == 'recv' and len(e['msgs']) >= e.get('qlimit', 5)
            if not full:                                                # fires immediately
                kernel_notification(S, notify, 0x42, NDR + struct.pack('<I', name))
                P.w32(prevp, prev)
                S.note(f'  mach_port_request_notification({name:#x}, SEND_POSSIBLE, sync) -> sent at once to {notify:#x}')
                return KERN_SUCCESS
        e['request'] = notify
        e.setdefault('requests', []).append(msgid)
        P.w32(prevp, prev)
        S.note(f'  mach_port_request_notification({name:#x}, {msgid:#x}) -> armed, notify {notify:#x}')
        return KERN_SUCCESS
    raise E.Stop(f'mach_port_request_notification id {msgid:#x} on {name:#x}: not modelled')


# ipc_policy_array .pol_can_receive_notifications
CAN_RECEIVE_NOTIFICATIONS = {'PORT': True, 'SERVICE_PORT': True, 'BOOTSTRAP_PORT': True, 'WEAK_SERVICE_PORT': True,
                             'CONNECTION_PORT': True, 'NOTIFICATION_PORT': True}
