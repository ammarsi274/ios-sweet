"""kqueue / kevent model for emu27 (bsd/kern/kern_event.c, xnu-12377 + DRG patches).

Only what launchd reaches is modelled; every filter attach and every flag path follows the kernel source, and
anything not modelled stops the run (no guessed answers).
struct kevent_qos_s (72 bytes): u64 ident; i16 filter; u16 flags; i32 qos; u64 udata; u32 fflags; u32 xflags;
i64 data; u64 ext[4].
"""
import struct

E = None   # emu27 module (Stop)

EV_ADD, EV_DELETE, EV_ENABLE, EV_DISABLE = 0x1, 0x2, 0x4, 0x8
EV_ONESHOT, EV_CLEAR, EV_RECEIPT, EV_DISPATCH = 0x10, 0x20, 0x40, 0x80
EV_UDATA_SPECIFIC, EV_VANISHED, EV_ERROR, EV_EOF = 0x100, 0x200, 0x4000, 0x8000
EV_DISPATCH2 = EV_DISPATCH | EV_UDATA_SPECIFIC
KEVENT_FLAG_IMMEDIATE, KEVENT_FLAG_ERROR_EVENTS = 0x1, 0x2
KEVENT_FLAG_WORKQ, KEVENT_FLAG_WORKLOOP = 0x20, 0x400
FILTERS = {-1: 'READ', -2: 'WRITE', -3: 'AIO', -4: 'VNODE', -5: 'PROC', -6: 'SIGNAL', -7: 'TIMER', -8: 'MACHPORT',
           -9: 'FS', -10: 'USER', -12: 'VM', -13: 'SOCK', -14: 'MEMORYSTATUS', -15: 'EXCEPT', -16: 'NW_CHANNEL',
           -17: 'WORKLOOP', -18: 'EXCLAVES_NOTIFICATION'}
KEV = struct.Struct('<QhHiQIIq4Q')
ENOENT, EINVAL, ENOTSUP, EBADF, ERANGE = 2, 22, 45, 9, 34


def unpack(b):
    i, f, fl, q, u, ff, xf, d, e0, e1, e2, e3 = KEV.unpack(b)
    return dict(ident=i, filter=f, flags=fl, qos=q, udata=u, fflags=ff, xflags=xf, data=d, ext=[e0, e1, e2, e3])


def pack(k):
    return KEV.pack(k['ident'], k['filter'], k['flags'] & 0xffff, k['qos'], k['udata'], k['fflags'] & 0xffffffff,
                    k['xflags'] & 0xffffffff, k['data'], *k['ext'])


def desc(k):
    return (f"{FILTERS.get(k['filter'], k['filter'])} ident {k['ident']:#x} flags {k['flags']:#x} qos {k['qos']:#x} "
            f"udata {k['udata']:#x} fflags {k['fflags']:#x} data {k['data']:#x} ext {[hex(x) for x in k['ext']]}")


class Kq:
    def __init__(self, kind, ident=None):
        self.kind, self.ident = kind, ident      # 'workq' | 'file' | 'workloop'
        self.knotes = {}                          # key -> knote dict
        self.active = []                          # keys with a pending event

    def key(self, kev):
        k = (kev['filter'], kev['ident'])
        return k + (kev['udata'],) if kev['flags'] & EV_UDATA_SPECIFIC else k

    def find(self, kev):
        # kq_find_knote_and_kq_lock: match filter+ident, and udata for EV_UDATA_SPECIFIC knotes
        for k, kn in self.knotes.items():
            if k[0] == kev['filter'] and k[1] == kev['ident']:
                if kn['flags'] & EV_UDATA_SPECIFIC:
                    if (kev['flags'] & EV_UDATA_SPECIFIC) and kn['udata'] == kev['udata']:
                        return k, kn
                elif not (kev['flags'] & EV_UDATA_SPECIFIC):
                    return k, kn
        return None, None


# ---- filters: attach(S, kq, kn, kev) -> active bool, or sets kn['err'] -------------------------------------

def user_attach(S, kq, kn, kev):
    """filt_userattach: active iff NOTE_TRIGGER (0x01000000) is in the saved fflags; kn_hook32 records it."""
    kn['hook32'] = 1 if kn['sfflags'] & 0x01000000 else 0
    return bool(kn['hook32'])


def memorystatus_attach(S, kq, kn, kev):
    """filt_memorystatusattach: EV_CLEAR forced, sdata/ext cleared; memorystatus_knote_register: ENOTSUP unless
    sfflags is within EVFILT_MEMORYSTATUS_ALL_MASK (0xf000003f). Never active at attach."""
    kn['flags'] |= EV_CLEAR; kn['sdata'] = 0; kn['ext'] = [0, 0, 0, 0]
    if kn['sfflags'] & ~0xf000003f & 0xffffffff:
        kn['err'] = ENOTSUP
    return False


def machport_attach(S, kq, kn, kev):
    """filt_machportattach (osfmk/ipc/ipc_pset.c): EV_EOF and ext[3] cleared; name lookup fails -> ENOENT;
    port set -> filt_psetattach (active iff a member has a message); receive right -> filt_portattach
    (special reply port -> ENOTSUP; active iff a message is queued); any other right -> ENOTSUP."""
    kn['flags'] &= ~EV_EOF; kn['ext'][3] = 0
    ent = S.space.lookup(kev['ident'] & 0xffffffff)
    if ent is None or ent['kind'] in ('dead',):
        kn['err'] = ENOENT; return False
    if ent['kind'] == 'pset':
        kn['obj'] = ('pset', kev['ident'])
        return any(S.space.lookup(m) and S.space.lookup(m)['msgs'] for m in ent['members'])
    if ent['kind'] == 'recv':
        if ent.get('type') == 'SPECIAL_REPLY_PORT':
            kn['err'] = ENOTSUP; return False
        kn['obj'] = ('port', kev['ident'])
        return bool(ent['msgs'])
    kn['err'] = ENOTSUP
    return False


def _qos(pp):
    """_pthread_priority_thread_qos"""
    pp &= 0xffffffff
    if (pp & (0x20000000 | 0x02000000)) or not (pp & 0x3f00):
        return 0
    v = (pp & 0x3f00) >> 8
    return (v & -v).bit_length()


def workloop_attach(S, kq, kn, kev):
    """filt_wlattach + filt_wlupdate(FILT_WLATTACH), NOTE_WL_THREAD_REQUEST only (others stop the run)."""
    if kq.kind != 'workloop':
        kn['err'] = ENOTSUP; return False
    cmd = kn['sfflags'] & 0x8000000f
    if cmd != 0x1:
        raise E.Stop(f'kevent: EVFILT_WORKLOOP command {cmd:#x} not modelled: {desc(kev)}')
    if kev['ident'] != kq.ident:
        kn['err'] = EINVAL; return False
    q = _qos(kev['qos'])
    if q == 0:
        kn['err'] = ERANGE; return False
    if getattr(kq, 'tr_qos', 0):
        kn['err'] = 37; return False                  # EALREADY: one thread request per workloop
    err = 0
    addr = kev['ext'][1]
    if addr:
        try:
            udata = S.P.r64(addr)
        except Exception:
            kn['err'] = 14; return False               # EFAULT after retries
        kev['ext'][3] = udata
        if (udata & kev['ext'][2]) != (kn['ext'][3] & kev['ext'][2]):
            err = 70                                   # ESTALE
        elif kev['fflags'] & 0x80:
            raise E.Stop('kevent: NOTE_WL_DISCOVER_OWNER not modelled')
    if err:
        kn['err'] = 0 if kn['sfflags'] & 0x100 else err   # IGNORE_ESTALE: attach fails silently
        return False
    kq.tr_qos = q                                      # KQWL_UTQ_SET_QOS_INDEX: thread request at this QoS
    kn['flags'] |= EV_CLEAR
    return True                                        # attaching the thread request fires it


def user_touch(S, kq, kn, kev):
    """filt_usertouch: NOTE_FF* control op on sfflags, sdata = data, NOTE_TRIGGER -> active."""
    ctl, ff = kev['fflags'] & 0xc0000000, kev['fflags'] & 0x00ffffff
    if ctl == 0x40000000: kn['sfflags'] &= ff
    elif ctl == 0x80000000: kn['sfflags'] |= ff
    elif ctl == 0xc0000000: kn['sfflags'] = ff
    kn['sdata'] = kev['data']
    if kev['fflags'] & 0x01000000: kn['hook32'] = 1
    return bool(kn['hook32'])


TOUCH = {-10: user_touch}

ATTACH = {-10: user_attach, -14: memorystatus_attach, -8: machport_attach, -17: workloop_attach}


def register(S, kq, kev):
    """kevent_register: returns kev with EV_ERROR/data set on failure."""
    f = kev['filter']
    if not (f < 0 and f + 18 >= 0):
        kev['flags'] |= EV_ERROR; kev['data'] = EINVAL; return kev
    if (kev['flags'] & EV_VANISHED) and (kev['flags'] & (EV_ADD | EV_DISPATCH2)) != (EV_ADD | EV_DISPATCH2):
        kev['flags'] |= EV_ERROR; kev['data'] = EINVAL; return kev
    orig = kev['flags']
    if kev['flags'] & EV_DELETE: kev['flags'] &= ~EV_ADD
    if kev['flags'] & EV_DISABLE: kev['flags'] &= ~EV_ENABLE
    key, kn = kq.find(kev)
    if kq.kind == 'workloop' and not (kev['flags'] & (EV_DISABLE | EV_DELETE)):
        q = kn['qos'] if kn else kev['qos']
        if (q & (0x20000000 | 0x02000000)) or not (q & 0x3f00):
            kev['flags'] |= EV_ERROR; kev['data'] = ERANGE; return kev
    if kn is None and not (kev['flags'] & EV_ADD):
        if not ((orig & EV_ADD) and (orig & EV_DELETE) and kq.kind == 'workloop'):
            kev['flags'] |= EV_ERROR; kev['data'] = ENOENT
        return kev
    if kn is None:
        att = ATTACH.get(f)
        if att is None:
            raise E.Stop(f'kevent: attach of filter {FILTERS.get(f, f)} not modelled: {desc(kev)}')
        kn = dict(kev); kn['ext'] = list(kev['ext']); kn['sfflags'] = kev['fflags']; kn['sdata'] = kev['data']
        kn['disabled'] = bool(kev['flags'] & EV_DISABLE)
        active = att(S, kq, kn, kev)
        if 'err' in kn:                               # knote_set_error: attach failed (data may be 0), knote dropped
            kev['flags'] |= EV_ERROR; kev['data'] = kn['err']
            if kn['err'] == 0: kev['flags'] &= ~EV_ERROR
            S.note(f'  kevent attach {kq.kind}: {desc(kev)} -> error {kn["err"]}')
            return kev
        key = kq.key(kev)
        kq.knotes[key] = kn
        S.note(f'  kevent attach {kq.kind}: {desc(kev)} -> {"active" if active else "ok"}')
        if active and not kn['disabled']: kq.active.append(key)
        return kev
    if kev['flags'] & EV_DELETE:
        if (kev['flags'] & EV_ENABLE) == 0 and (kn['flags'] & EV_DISPATCH2) == EV_DISPATCH2 and kn['disabled']:
            kev['flags'] |= EV_ERROR; kev['data'] = 36   # EINPROGRESS (defer delete)
            return kev
        del kq.knotes[key]
        if key in kq.active: kq.active.remove(key)
        S.note(f'  kevent delete {kq.kind}: {desc(kev)}')
        return kev
    # touch (kevent_register "Regular update of a knote"), then knote_apply_touch
    tch = TOUCH.get(f)
    if tch is None:
        raise E.Stop(f'kevent: touch of filter {FILTERS.get(f, f)} not modelled: {desc(kev)}')
    active = tch(S, kq, kn, kev)
    if kev['flags'] & EV_ERROR:
        return kev
    if not (kn['flags'] & EV_UDATA_SPECIFIC):
        kn['udata'] = kev['udata']
    if kev['flags'] & EV_DISABLE and not kn['disabled']:
        kn['disabled'] = True
        if key in kq.active: kq.active.remove(key)
    if kev['flags'] & EV_ENABLE and kn['disabled']:
        kn['disabled'] = False
    if active and not kn['disabled'] and key not in kq.active:
        kq.active.append(key)
    S.note(f'  kevent touch {kq.kind}: {desc(kev)} -> {"active" if active else "ok"}')
    return kev


def kevent_internal(S, kq, changelist, nchanges, eventlist, nevents, flags):
    """kevent_internal (modern): returns (error, noutputs)."""
    P = S.P
    error = noutputs = 0
    while nchanges > 0 and error == 0:
        kev = unpack(P.rd(changelist, 72)); changelist += 72
        kev = register(S, kq, kev)
        if noutputs < nevents and kev['flags'] & (EV_ERROR | EV_RECEIPT):
            if not kev['flags'] & EV_ERROR:
                kev['flags'] |= EV_ERROR; kev['data'] = 0
            P.wr(eventlist, pack(kev)); eventlist += 72; noutputs += 1
        elif kev['flags'] & EV_ERROR:
            error = kev['data']
        nchanges -= 1
    if not (flags & KEVENT_FLAG_ERROR_EVENTS) and nevents > 0 and noutputs == 0 and error == 0:
        if kq.active:
            raise E.Stop(f'kevent: scan with active knotes not modelled ({kq.kind})')
        if not (flags & KEVENT_FLAG_IMMEDIATE):
            raise E.Stop(f'kevent: blocking scan on {kq.kind} kq (thread would wait): needs the scheduler')
    return error, noutputs
