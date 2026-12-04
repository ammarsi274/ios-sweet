"""Threads for emu27: one Unicorn CPU, cooperative switching at syscalls (a valid schedule of the real 4-core
run). Workqueue threads follow the DRG kernel: bsd/pthread/pthread_workqueue.c (request choice, upcall flags)
and bsd/pthread/drg_libpthread/kern/kern_support.c (stack layout, registers, kevent copy onto the stack).

Thread states: run (current), ready, blocked (waiting on something), parked (idle workqueue thread), dead.
"""
import struct
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_TPIDRRO_EL0, UC_ARM64_REG_X0

E = None
KQ = None

PAGE = 0x4000
PTH_DEFAULT_STACKSIZE = 512 * 1024
PTHREAD_T_OFFSET = 12 * 1024
WQ_KEVENT_LIST_LEN, WQ_KEVENT_DATA_SIZE = 16, 32 * 1024
WQ = dict(PRIO_QOS=0x4000, OVERCOMMIT=0x10000, REUSE=0x20000, NEWSPI=0x40000, KEVENT=0x80000,
          EVENT_MANAGER=0x100000, TSD_BASE_SET=0x200000, WORKLOOP=0x400000)


def init(P, S):
    import emu27_kq, emu27_sys
    global KQ, E
    KQ = emu27_kq
    E = emu27_sys.E
    KQ.E = E
    P.threads = [dict(tid=1, kind='main', state='run', port=0x103)]
    P.cur = P.threads[0]
    P.next_tid = 2


def log(S, msg):
    S.note(f'  [sched] {msg}')


def resume(P, t):
    P.mu.context_restore(t['ctx'])
    t['state'] = 'run'
    P.cur = t
    return P.mu.reg_read(UC_ARM64_REG_PC)


def _qos(pp):
    return KQ._qos(pp)


def pick_request(P, S):
    """workq_threadreq_select order: manager first (a workq-kq knote whose qos carries
    _PTHREAD_PRIORITY_EVENT_MANAGER_FLAG), then the highest QoS among workloop thread requests, other active
    workq-kq knotes and plain REQTHREADS requests."""
    cands = []
    kqwq = getattr(S, 'kqwq', None)
    if kqwq is not None:
        act = [k for k in kqwq.active if k not in getattr(kqwq, 'suppressed', set())]
        mgr = [k for k in act if kqwq.knotes[k]['qos'] & 0x02000000]
        if mgr:
            return ('manager', kqwq, mgr)
        if act:
            q = max(_qos(kqwq.knotes[k]['qos']) for k in act)
            cands.append((q, ('kqwq', kqwq, [k for k in act if _qos(kqwq.knotes[k]['qos']) == q])))
    for wid, wl in getattr(S, 'workloops', {}).items():
        act = [k for k in wl.active if k not in getattr(wl, 'suppressed', set())]
        if act and getattr(wl, 'servicer', None) is None:   # any active knote makes a workloop thread request
            q = max([getattr(wl, 'tr_qos', 0)] + [_qos(wl.knotes[k]['qos']) for k in act])
            cands.append((q, ('workloop', wl, None)))
    for i, (n, pri) in enumerate(getattr(S, 'reqthreads', [])):
        if n > 0:
            cands.append((_qos(pri), ('plain', i, pri)))
    if not cands:
        return None
    cands.sort(key=lambda c: -c[0])
    return cands[0][1]


def deliver(P, S, kq, keys, addr, maxn, ctx=None):
    """kqueue_scan for the bound kq: process up to maxn active knotes, copy kevent_qos_s records to addr."""
    n = 0
    for key in list(keys):
        if n >= maxn:
            break
        kn = kq.knotes.get(key)
        if kn is None:
            continue
        proc = KQ.PROCESS.get(kn['filter'])
        if proc is None:
            raise E.Stop(f'kevent: process of filter {KQ.FILTERS.get(kn["filter"], kn["filter"])} not modelled')
        kev = proc(S, kq, kn, ctx) if kn['filter'] == -8 else proc(S, kq, kn)
        if key in kq.active and not kn.get('hook32', 1) and kn['filter'] == -10:
            kq.active.remove(key)
        if kev is None:
            continue
        P.wr(addr + 72 * n, KQ.pack(kev))
        log(S, f'deliver {kq.kind} {KQ.desc(kev)}')
        n += 1
        if kn['flags'] & KQ.EV_ONESHOT:
            del kq.knotes[key]
            if key in kq.active: kq.active.remove(key)
        elif kn['flags'] & KQ.EV_DISPATCH:
            kn['disabled'] = True
            if key in kq.active: kq.active.remove(key)
        elif key in kq.active:
            kq.__dict__.setdefault('suppressed', set()).add(key)   # until the servicer returns
    return n


def new_wq_thread(P, S):
    """workq_create_threadstack: guard + 512 KiB + round_page(pthsize + 12 KiB), VM_FLAGS_ANYWHERE from the
    stack address hint; the guard page (lowest) is VM_PROT_NONE. Thread port: a new send right (pinned)."""
    pth = S.pth
    pthread_size = (pth['pthsize'] + PTHREAD_T_OFFSET + PAGE - 1) & ~(PAGE - 1)
    alloc = PAGE + PTH_DEFAULT_STACKSIZE + pthread_size
    stackaddr = P.find_free(alloc)
    P.map_anon(stackaddr, alloc, 3, f'wq thread stack')
    P.mu.mem_protect(stackaddr, PAGE, 0)
    t = dict(tid=P.next_tid, kind='wq', state='ready', stackaddr=stackaddr,
             port=S.space.add('send', obj=('thread', P.next_tid), type='KOBJECT'), first=True)
    P.next_tid += 1
    P.threads.append(t)
    return t


def setup_wq_thread(P, S, t, req):
    """workq_setup_and_run + workq_setup_thread + workq_set_register_state."""
    kind = req[0]
    self_ = t['stackaddr'] + PTH_DEFAULT_STACKSIZE + PAGE + PTHREAD_T_OFFSET
    top = self_ & ~15
    bottom = t['stackaddr'] + PAGE
    flags = WQ['NEWSPI']
    kev_list, nkev = 0, 0
    if kind == 'manager':
        flags |= WQ['EVENT_MANAGER'] | WQ['KEVENT']
        qos = 0
    elif kind == 'kqwq':
        flags |= WQ['KEVENT']
        qos = _qos(req[1].knotes[req[2][0]]['qos'])
    elif kind == 'workloop':
        wl = req[1]
        trk = [k for k in wl.knotes if wl.knotes[k]['filter'] == -17]
        if trk and wl.knotes[trk[0]]['qos'] & 0x80000000:
            flags |= WQ['OVERCOMMIT']
        flags |= WQ['WORKLOOP'] | WQ['KEVENT']
        qos = wl.tr_qos
    else:
        i, pri = req[1], req[2]
        n, _ = S.reqthreads[i]
        S.reqthreads[i] = (n - 1, pri)
        if pri & 0x80000000:
            flags |= WQ['OVERCOMMIT']
        qos = _qos(pri)
    if not t.get('first'):
        flags |= WQ['REUSE']
    flags |= qos | WQ['PRIO_QOS']
    if t.get('first') and S.pth.get('tsd'):
        P.mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, self_ + S.pth['tsd'])
        t['tsd_base'] = self_ + S.pth['tsd']
        flags |= WQ['TSD_BASE_SET']
    elif t.get('tsd_base'):
        P.mu.reg_write(UC_ARM64_REG_TPIDRRO_EL0, t['tsd_base'])
    if flags & WQ['KEVENT']:
        kev_list = self_ - WQ_KEVENT_LIST_LEN * 72
        data_buf = kev_list - WQ_KEVENT_DATA_SIZE
        avail = WQ_KEVENT_DATA_SIZE
        if kind == 'workloop':
            wl = req[1]
            P.w64(kev_list - 8, wl.ident)               # KEVENT_FLAG_KERNEL: copyout kqwl_dynamicid first
            avail -= 8
            wl.servicer = t['tid']
            t['bound_kq'] = wl
            wl.tr_qos = 0                               # the thread request is bound to this thread
            S.bound_wl = wl.ident
            t['bound_wl'] = wl.ident
            ctx = dict(out=data_buf, resid=avail)
            nkev = deliver(P, S, wl, list(wl.active), kev_list, WQ_KEVENT_LIST_LEN, ctx)
        else:
            ctx = dict(out=data_buf, resid=avail)
            t['bound_kq'] = req[1]
            nkev = deliver(P, S, req[1], req[2], kev_list, WQ_KEVENT_LIST_LEN, ctx)
        top = (data_buf + ctx['resid']) & ~15            # workq_thread_set_top_addr(data_buf + data_available)
        if nkev == 0:
            kev_list = 0
    t['first'] = False
    regs = [self_, t['port'], bottom, kev_list, flags, nkev]
    for i in range(29):                                  # thread_set_wq_state64: a fresh arm_thread_state64
        P.mu.reg_write(UC_ARM64_REG_X0 + i, 0)
    from unicorn.arm64_const import UC_ARM64_REG_FP, UC_ARM64_REG_LR, UC_ARM64_REG_NZCV
    for r in (UC_ARM64_REG_FP, UC_ARM64_REG_LR, UC_ARM64_REG_NZCV):
        P.mu.reg_write(r, 0)
    for i, v in enumerate(regs):
        P.mu.reg_write(UC_ARM64_REG_X0 + i, v)
    P.mu.reg_write(UC_ARM64_REG_SP, top)
    P.mu.reg_write(UC_ARM64_REG_PC, S.pth['wqthread'])
    t['state'] = 'run'
    P.cur = t
    log(S, f'thread {t["tid"]} {kind} upcall flags {flags:#x} kevents {nkev} self {self_:#x}')
    return S.pth['wqthread']


def next_thread(P, S, why):
    cur = P.cur
    cur['ctx'] = P.mu.context_save()
    log(S, f'thread {cur["tid"]} ({cur["kind"]}) {why}')
    for t in P.threads:
        if t['state'] == 'ready' and 'ctx' in t:
            pc = resume(P, t)
            if 'wake_ret' in t:                          # result of the syscall it slept in
                v, err = t.pop('wake_ret')
                S.ret(v, err)
            return pc
    KQ.fire_timers(S)
    req = pick_request(P, S)
    if req is None:                                      # resumed children finish while launchd waits
        import emu27_sys
        for pid, c in list(getattr(S, 'children', {}).items()):
            if c['state'] == 'running' and not c['suspended']:
                emu27_sys.child_exits(S, pid)
        for t in P.threads:
            if t['state'] == 'ready' and 'ctx' in t:
                pc = resume(P, t)
                if 'wake_ret' in t:
                    v, err = t.pop('wake_ret')
                    S.ret(v, err)
                log(S, f'thread {t["tid"]} wakes')
                return pc
        req = pick_request(P, S)
    if req is None:
        sleepers = [t for t in P.threads if t['state'] == 'blocked' and 'wake_ns' in t]
        nt = KQ.next_timer(S)
        first_sleep = min([t['wake_ns'] for t in sleepers]) if sleepers else None
        if nt is not None and (first_sleep is None or nt * 625 // 12 < first_sleep):
            import emu27_sys
            now = emu27_sys.uptime_ns()
            if nt * 625 // 12 > now:
                emu27_sys.VSKIP[0] += nt * 625 // 12 - now + 1
            log(S, f'clock advanced to the next timer ({nt * 625 // 12 / 1e9:.1f}s)')
            KQ.fire_timers(S)
            req = pick_request(P, S)
    if req is None:
        if sleepers:                                     # nothing else can run: advance the clock to the alarm
            import emu27_sys
            t = min(sleepers, key=lambda t: t['wake_ns'])
            now = emu27_sys.uptime_ns()
            if t['wake_ns'] > now:
                emu27_sys.VSKIP[0] += t['wake_ns'] - now
            pc = resume(P, t)
            if t.get('wake_addr'):
                P.w32(t['wake_addr'], t['wake_ns'] // 10**9); P.w32(t['wake_addr'] + 4, t['wake_ns'] % 10**9)
            if t.get('wake_bsd_err'):
                S.ret(0, t['wake_bsd_err'])              # BSD syscall error return (x0 = errno, carry set)
            else:
                P.mu.reg_write(UC_ARM64_REG_X0, 0)
            log(S, f'thread {t["tid"]} wakes ({t["wait"]})')
            for k in ('wake_ns', 'wake_addr', 'wait', 'wake_bsd_err', 'sema'): t.pop(k, None)
            return pc
        waits = ', '.join(f'{t["tid"]}:{t["state"]}{"(" + t.get("wait", "") + ")" if t.get("wait") else ""}'
                          for t in P.threads)
        raise E.Stop(f'idle: no runnable thread and no thread request (threads {waits})')
    parked = [t for t in P.threads if t['state'] == 'parked']
    t = parked[0] if parked else new_wq_thread(P, S)
    if parked:
        P.mu.context_restore(t['ctx'])
    return setup_wq_thread(P, S, t, req)


def thread_return(P, S, op, eventlist, nevents):
    """workq_thread_return: EINVAL for non-workqueue threads; a bound (kevent) thread first applies its change
    list (kevent_workq_internal with KEVENT_FLAG_PARKING), the kq ends processing (suppressed knotes return);
    if the kq still has events the same thread is re-run at once (REUSE), else it parks
    (workq_select_threadreq_or_park_and_unlock)."""
    t = P.cur
    if t['kind'] != 'wq':
        return 22
    kq = t.get('bound_kq')
    if eventlist and nevents and kq is None:
        return 22
    if kq is not None:
        for i in range(nevents):
            kev = KQ.unpack(P.rd(eventlist + 72 * i, 72))
            kev = KQ.register(S, kq, kev)
            if kev['flags'] & KQ.EV_ERROR and kev['data']:
                raise E.Stop(f'thread return change failed ({kev["data"]}): {KQ.desc(kev)}')
        kq.__dict__['suppressed'] = set()
        if kq.kind == 'workloop':
            kq.servicer = None
            S.bound_wl = None
        t.pop('bound_kq', None)
        log(S, f'thread {t["tid"]} returns ({nevents} changes) to {kq.kind}')
    t['state'] = 'parked'
    raise E.Switch(f'parked (workq_kernreturn {op:#x})')
