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
    if cmd in (0x4, 0x8):                              # NOTE_WL_SYNC_WAIT / NOTE_WL_SYNC_WAKE
        if kev['ident'] == kq.ident or not (kev['flags'] & EV_DISABLE) or kn['sfflags'] & 0x20:
            kn['err'] = EINVAL; return False
        udata = None
        if kev['ext'][1]:
            udata = S.P.r64(kev['ext'][1])
            exp = kev['ext'][3]; kev['ext'][3] = udata
            if (udata & kev['ext'][2]) != (exp & kev['ext'][2]):
                kn['err'] = 0 if kn['sfflags'] & 0x100 else 70; return False
        e = wl_owner(S, kq, kev, udata)
        if e:
            kn['err'] = e; return False
        if cmd == 0x4:                                 # kevent_register_wait_prepare: this thread waits
            kn['thread'] = S.P.cur
            kn['block'] = True
        return False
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
    if err:
        kn['err'] = 0 if kn['sfflags'] & 0x100 else err   # IGNORE_ESTALE: attach fails silently
        return False
    err = wl_owner(S, kq, kev, S.P.r64(addr) if addr else None)
    if err:
        kn['err'] = err; return False
    kq.tr_qos = q                                      # KQWL_UTQ_SET_QOS_INDEX: thread request at this QoS
    kn['flags'] |= EV_CLEAR
    if getattr(kq, 'owner', None) is not None:         # fired, but no thread request while owned
        kn['held'] = True
        return False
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


def workloop_touch(S, kq, kn, kev):
    """filt_wltouch -> filt_wlupdate(FILT_WLTOUCH), NOTE_WL_THREAD_REQUEST only (xnu-12377 kern_event.c):
    ext[1] = address, ext[2] = mask, ext[3] = expected value; copyin + compare -> ESTALE (hidden, not activated,
    with NOTE_WL_IGNORE_ESTALE 0x100); a new QoS index updates the thread request; sfflags keep the last update
    bits (NOTE_WL_UPDATES_MASK); a successful touch fires the thread request (FILTER_ACTIVE)."""
    cmd = kev['fflags'] & 0x8000000f
    if cmd in (0x4, 0x8):                              # filt_wlvalidate_kev_flags sync_checks + filt_wlupdate
        if not (kn['sfflags'] & 0xc) or (kev['flags'] & (EV_ENABLE | EV_DELETE)) == EV_ENABLE or \
                (cmd == 0x4 and kev['fflags'] & 0x20) or kev['fflags'] & 0x10:
            kev['flags'] |= EV_ERROR; kev['data'] = EINVAL; return False
        udata = None
        if kev['ext'][1]:
            udata = S.P.r64(kev['ext'][1])
            exp = kev['ext'][3]; kev['ext'][3] = udata
            if (udata & kev['ext'][2]) != (exp & kev['ext'][2]):
                if kev['fflags'] & 0x100: return False
                kev['flags'] |= EV_ERROR; kev['data'] = 70; return False
        e = wl_owner(S, kq, kev, udata)
        if e:
            kev['flags'] |= EV_ERROR; kev['data'] = e; return False
        kn['sfflags'] = (kn['sfflags'] & ~0x1f0) | kev['fflags']
        if kev['fflags'] & 0x8:
            wake_sync(S, kn, 'touch NOTE_WL_SYNC_WAKE')
        elif cmd == 0x4 and not (kn['sfflags'] & 0x8):
            if kn.get('thread') not in (None, S.P.cur):
                kev['flags'] |= EV_ERROR; kev['data'] = 18; return False   # EXDEV
            kn['thread'] = S.P.cur; kn['block'] = True
        return False
    if cmd != 0x1:
        raise E.Stop(f'kevent: EVFILT_WORKLOOP touch command {cmd:#x} not modelled: {desc(kev)}')
    q = _qos(kev['qos'])
    if q == 0:
        kev['flags'] |= EV_ERROR; kev['data'] = ERANGE; return False
    addr = kev['ext'][1]
    udata = None
    if addr:
        try:
            udata = S.P.r64(addr)
        except Exception:
            kev['flags'] |= EV_ERROR; kev['data'] = 14; return False
        exp = kev['ext'][3]
        kev['ext'][3] = udata
        if (udata & kev['ext'][2]) != (exp & kev['ext'][2]):
            if kev['fflags'] & 0x100: return False
            kev['flags'] |= EV_ERROR; kev['data'] = 70; return False
    if q != getattr(kq, 'tr_qos', 0):
        kq.tr_qos = q
    e = wl_owner(S, kq, kev, udata)
    if e:
        kev['flags'] |= EV_ERROR; kev['data'] = e; return False
    kn['sfflags'] = (kn['sfflags'] & ~0x1f0) | kev['fflags']
    wl_fire(S, kq, key_of(kq, kn))
    S.note(f'  kevent touch {kq.kind}: {desc(kev)} -> thread request fires')
    return False


def wl_owner(S, kq, kev, udata):
    """filt_wlupdate phase 1/2 ownership: NOTE_WL_DISCOVER_OWNER translates (udata & ~3) as a thread port name of
    this task (EOWNERDEAD if it is not one); NOTE_WL_END_OWNERSHIP by the owner itself ends it. Returns errno.
    kqworkloop_update_threads_qos: no new thread request while there is an owner; when ownership ends a held
    request is initiated (KQWL_UTQ_REDRIVE_EVENTS)."""
    cur = getattr(kq, 'owner', None); new = cur
    if kev['fflags'] & 0x80 and udata is not None:
        name = udata & 0xffffffff & ~0x3               # low 2 bits borrowed for flags
        if name:
            name |= 0x3                                # ipc_entry_name_mask: | MACH_PORT_MAKE(0, IE_BITS_ROLL_MASK)
            t = next((t for t in S.P.threads if t.get('port') == name and t['state'] != 'dead'), None)
            if t is None: return 105                   # EOWNERDEAD
            new = t
    if kev['fflags'] & 0x20 and new is S.P.cur:
        new = None
    if new is not cur:
        kq.owner = new
        S.note(f'  kevent workloop {kq.ident:#x} owner -> {"thread " + str(new["tid"]) if new else "none"}')
        if new is None and getattr(kq, 'tr_held', None) is not None:
            k = kq.tr_held; kq.tr_held = None
            if k in kq.knotes and not kq.knotes[k]['disabled'] and k not in kq.active: kq.active.append(k)
            S.note(f'  kevent workloop {kq.ident:#x}: held thread request initiated (ownership ended)')
    return 0


def wl_fire(S, kq, k):
    """Thread request knote activation (knote_activate -> kqworkloop_wakeup): held while an owner exists."""
    if getattr(kq, 'owner', None) is not None:
        kq.tr_held = k
        return
    if not kq.knotes[k]['disabled'] and k not in kq.active: kq.active.append(k)


def wake_sync(S, kn, why):
    """filt_wlupdate needs_wake: waitq_wakeup64_thread(kn_thread); the waiter's kevent returns 0 events
    (kevent_register_wait_return without EV_RECEIPT/EV_ERROR)."""
    t = kn.pop('thread', None)
    if t is None: return
    t['state'] = 'ready'; t['wake_ret'] = (0, 0); t.pop('wait', None)
    S.note(f'  [sched] thread {t["tid"]} woken from NOTE_WL_SYNC_WAIT ({why})')


def block_sync(S, kn, kev):
    """kevent_register_wait_block: the registering thread sleeps until a SYNC_WAKE touch or the knote's drop."""
    kn.pop('block', None)
    S.P.cur.update(state='blocked', wait=f'wl sync_wait {kev["ident"]:#x}')
    raise E.Switch(f'kevent NOTE_WL_SYNC_WAIT {kev["ident"]:#x} sleeps')


TOUCH = {-10: user_touch, -17: workloop_touch}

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
        if kn.pop('held', False): kq.tr_held = key
        if kn.get('block'): block_sync(S, kn, kev)
        return kev
    if kev['flags'] & EV_DELETE:
        if (kev['flags'] & EV_ENABLE) == 0 and (kn['flags'] & EV_DISPATCH2) == EV_DISPATCH2 and kn['disabled']:
            kev['flags'] |= EV_ERROR; kev['data'] = 36   # EINPROGRESS (defer delete)
            return kev
        if f == -17 and (kn['sfflags'] & 0xc) == 0x4:  # FILT_WLDROP: un-woken SYNC_WAIT gets SYNC_WAKE
            kn['sfflags'] |= 0x8
            wake_sync(S, kn, 'knote dropped')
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
    if kn.get('block'): block_sync(S, kn, kev)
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


# ---- f_process: build the delivered kevent (knote_fill_kevent_with_sdata: the saved kevent, xflags 0) -------

def _fill(kn, data=None):
    kev = dict(ident=kn['ident'], filter=kn['filter'], flags=kn['flags'], qos=kn['qos'], udata=kn['udata'],
               fflags=kn.get('fflags_cur', 0), xflags=0, data=kn['sdata'] if data is None else data,
               ext=list(kn['ext']))
    return kev


def user_process(S, kq, kn):
    """filt_userprocess: if hook32: kevent with sdata, fflags = sfflags; EV_CLEAR resets hook32."""
    if not kn.get('hook32'):
        return None
    kev = _fill(kn)
    kev['fflags'] = kn['sfflags']
    if kn['flags'] & EV_CLEAR:
        kn['hook32'] = 0
    return kev


def workloop_process(S, kq, kn):
    """filt_wlprocess (thread request knote, no owner): kevent with data 0, fflags = sfflags; EV_CLEAR (set at
    attach) consumes the activation."""
    kev = _fill(kn, 0)
    kev['fflags'] = kn['sfflags']
    if key_of(kq, kn) in kq.active:
        kq.active.remove(key_of(kq, kn))
    return kev


def key_of(kq, kn):
    for k, v in kq.knotes.items():
        if v is kn:
            return k
    return None


PROCESS = {-10: user_process, -17: workloop_process}


def machport_process(S, kq, kn, ctx=None):
    """filt_machportprocess: kevent from the knote with data 0, ext[3] 0. MACH_RCV_MSG in sfflags: receive the
    first message now (never wait); with ext[1] == 0 the buffer is the kevent data area (STACK_DATA: carved from
    the top down, ext[0] = its address). ext[1] = size + trailer, fflags = MACH_MSG_SUCCESS, data 0.
    Without MACH_RCV_MSG: data = the receiving port's name (MACH_RCV_LARGE probe)."""
    import emu27_ipc as IPC
    kev = _fill(kn, 0)
    kev['ext'][3] = 0
    if kev['flags'] & EV_EOF:
        return kev
    name = kn['ident'] & 0xffffffff
    ent = S.space.lookup(name)
    src = None
    if ent and ent['kind'] == 'recv' and ent['msgs']:
        src = name
    elif ent and ent['kind'] == 'pset':
        for m in ent.get('members', []):
            me = S.space.lookup(m)
            if me and me['msgs']:
                src = m; break
    if src is None:
        k = key_of(kq, kn)
        if k in kq.active: kq.active.remove(k)
        return None                                       # MACH_RCV_TIMED_OUT: no event
    se = S.space.lookup(src)
    if not (kn['sfflags'] & 0x2):
        kev['data'] = src
        return kev
    msg = se['msgs'][0]
    img, size = IPC.copyout_message(S, src, msg, (kn['sfflags'] >> 24) & 0xf)
    addr, maxsz = kn['ext'][0], kn['ext'][1]
    if maxsz == 0:
        if ctx is None: raise E.Stop('machport direct receive outside a workq kevent: not modelled')
        maxsz = ctx['resid']
    if len(img) > maxsz:
        raise E.Stop(f'machport receive of {len(img)} bytes > {maxsz}: MACH_RCV_TOO_LARGE path not modelled')
    se['msgs'].pop(0)
    if kn['ext'][1] == 0:
        ctx['resid'] -= len(img)
        addr = ctx['out'] + ctx['resid']
    S.P.wr(addr, img)
    kev['ext'][0], kev['ext'][1], kev['ext'][2] = addr, len(img), 0
    kev['fflags'], kev['data'] = 0, 0
    if not se['msgs']:
        k = key_of(kq, kn)
        if k in kq.active: kq.active.remove(k)
    S.note(f'  [ipc] received message id {msg["id"]:#x} from {src:#x} into {addr:#x} ({len(img)} bytes)')
    return kev


PROCESS[-8] = machport_process


# ---- EVFILT_TIMER (filt_timervalidate / filt_timerattach / filt_timertouch / filt_timerprocess) -------------
def ticks_now():
    import emu27_sys
    return max(1, emu27_sys.uptime_ns() * 12 // 625)      # timebase 625/12


def _timer_params(kev):
    unit = kev['fflags'] & (0x1 | 0x2 | 0x4 | 0x100)
    mult = {0x1: 10**9, 0x2: 10**3, 0x4: 1, 0x100: 0, 0: 10**6}.get(unit)
    if mult is None:
        return EINVAL, None
    data = kev['data'] & (2**64 - 1)
    now = ticks_now()
    if kev['fflags'] & 0x8:                               # NOTE_ABSOLUTE
        if mult == 0:
            deadline = data
        else:
            cal_ns = data * mult
            now_cal = now * 625 // 12 + 1796266999 * 10**9
            deadline = now + max(0, cal_ns - now_cal) * 12 // 625
        return 0, dict(deadline=deadline, interval=0)
    interval = data if mult == 0 else data * mult * 12 // 625
    return 0, dict(deadline=now + interval, interval=interval)


def timer_attach(S, kq, kn, kev):
    err, prm = _timer_params(kev)
    if err:
        kn['err'] = err; return False
    kn.update(prm)
    kn['flags'] |= EV_CLEAR
    if kn['sfflags'] & 0x8:
        kn['flags'] |= EV_ONESHOT
    kn['fired'] = 0
    return kn['deadline'] <= ticks_now()


def timer_touch(S, kq, kn, kev):
    """filt_timertouch: new parameters (EV_ERROR on invalid), re-armed; fflags/data replaced."""
    err, prm = _timer_params(kev)
    if err:
        kev['flags'] |= EV_ERROR; kev['data'] = err; return False
    kn['sfflags'], kn['sdata'] = kev['fflags'], kev['data']
    kn.update(prm)
    kn['fired'] = 0
    return kn['deadline'] <= ticks_now()


def timer_process(S, kq, kn, ctx=None):
    """filt_timerprocess: data = number of expirations (1 for a one-shot)."""
    now = ticks_now()
    if kn['deadline'] > now:
        return None
    n = 1 + ((now - kn['deadline']) // kn['interval'] if kn['interval'] else 0)
    kev = _fill(kn, n)
    if kn['interval']:
        kn['deadline'] += n * kn['interval']
    return kev


ATTACH[-7] = timer_attach
TOUCH[-7] = timer_touch
PROCESS[-7] = timer_process


def fire_timers(S):
    """Activate timer knotes whose deadline has passed (filt_timerexpire)."""
    now = ticks_now()
    kqs = ([S.kqwq] if getattr(S, 'kqwq', None) else []) + list(getattr(S, 'workloops', {}).values())
    for kq in kqs:
        for k, kn in kq.knotes.items():
            if kn['filter'] == -7 and not kn['disabled'] and kn['deadline'] <= now and k not in kq.active:
                kq.active.append(k)
                S.note(f'  [time] timer fires: {kq.kind} {desc(kn)}')


def next_timer(S):
    kqs = ([S.kqwq] if getattr(S, 'kqwq', None) else []) + list(getattr(S, 'workloops', {}).values())
    ds = [kn['deadline'] for kq in kqs for k, kn in kq.knotes.items()
          if kn['filter'] == -7 and not kn['disabled'] and k not in kq.active]
    return min(ds) if ds else None


def signal_attach(S, kq, kn, kev):
    """kern_sig.c filt_sigattach: attaches to the current process only, EV_CLEAR is forced, incoming data is
    ignored; edge-triggered, so never active at attach."""
    kn['flags'] |= EV_CLEAR
    kn['sdata'] = 0
    kn['hook32'] = 0
    return False


def signal_touch(S, kq, kn, kev):
    """filt_signaltouch: nothing saved; active iff it already fired (kn_hook32 > 0)."""
    return bool(kn.get('hook32'))


def signal_process(S, kq, kn, ctx=None):
    """filt_signalprocess: if fired, kevent with data = kn_hook32 (signals since last), then reset."""
    if not kn.get('hook32'):
        return None
    kev = _fill(kn, kn['hook32'])
    kn['hook32'] = 0
    return kev


ATTACH[-6] = signal_attach
TOUCH[-6] = signal_touch
PROCESS[-6] = signal_process
