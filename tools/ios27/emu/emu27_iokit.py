"""IOKit model for emu27: only services proven to exist in the DRG xnu-12377 kernel, matched the way
IOService::copyMatchingService does for the keys launchd uses. Unknown keys or services stop the run.

Sources: iokit/KernelConfigTables.cpp (built-in personalities), iokit/Kernel/arm/Drg*.cpp (DRG drivers).
"""
import struct

E = None

kIOReturnSuccess, kIOReturnNotFound, kIOReturnBadArgument = 0, 0xe00002f0, 0xe00002c2
kIOReturnNotPrivileged, kIOReturnUnsupported = 0xe00002c1, 0xe00002c7

# Registry entries (class chain from the OSDefineMetaClassAndStructors of each driver).
SERVICES = [
    dict(name='AppleKeyStore', classes=['AppleKeyStore', 'IOService', 'IORegistryEntry', 'OSObject'],
         provider='IOResources',
         props={'IOClass': 'AppleKeyStore', 'IOProviderClass': 'IOResources', 'IOMatchCategory': 'AppleKeyStore',
                'IOUserClientClass': 'AppleKeyStoreUserClient'},
         src='iokit/Kernel/arm/DrgKeyStore.cpp (KernelConfigTables.cpp personality, registerService in start)'),
]


def unserialize_binary(buf):
    """libkern/c++/OSSerializeBinary.cpp OSUnserializeBinary (non-indexed): container + pending dict key +
    stack, as the kernel loop does. Symbols/strings become str. Returns None on any format error."""
    if len(buf) < 4 or buf[:4] != bytes([0xd3, 0, 0, 0]):
        return None
    pos, objs, stack = 4, [], []
    result, cur, sym = None, None, None
    while True:
        if pos + 4 > len(buf): return None
        key = struct.unpack_from('<I', buf, pos)[0]; pos += 4
        ln, end, typ = key & 0x00ffffff, bool(key & 0x80000000), key & 0x7f000000
        wl = (ln + 3) >> 2
        coll = False
        if typ == 0x01000000: o = {}; coll = ln != 0
        elif typ == 0x02000000: o = []; coll = ln != 0
        elif typ == 0x03000000: o = []; coll = ln != 0
        elif typ == 0x0c000000:
            if ln >= len(objs): return None
            o = objs[ln]
        elif typ == 0x04000000:
            if pos + 8 > len(buf): return None
            o = struct.unpack_from('<Q', buf, pos)[0]; pos += 8
        elif typ in (0x08000000, 0x09000000, 0x0a000000):
            if pos + 4 * wl > len(buf): return None
            raw = bytes(buf[pos:pos + ln]); pos += 4 * wl
            if typ == 0x08000000:
                if not raw or raw[-1] != 0: return None
                o = raw[:-1].decode(errors='replace')
            elif typ == 0x09000000:
                o = raw.decode(errors='replace')
            else:
                o = raw
        elif typ == 0x0b000000:
            o = bool(ln)
        else:
            return None
        if typ != 0x0c000000: objs.append(o)
        if isinstance(cur, dict):
            if sym is not None:
                cur[sym] = o; sym = None
            else:
                if not isinstance(o, str): return None
                sym = o
        elif isinstance(cur, list):
            cur.append(o)
        elif result is None:
            result = o
        else:
            return None
        # kernel: `end` closes the current container (parent = NULL); a new collection pushes the parent
        # (NULL when `end` was set) and clears `end`; on `end`, pop until a non-NULL parent, else done.
        if end:
            cur = None
        if coll:
            stack.append(cur); cur, sym, end = o, None, False
        if end:
            p = None
            while stack:
                p = stack.pop()
                if p is not None: break
            if p is None: break
            cur, sym = p, None
    return result


def copy_matching_service(S, d):
    """IOService::copyMatchingService for the keys modelled: IOProviderClass (class chain)."""
    keys = set(d) - {'IOProviderClass'}
    if keys:
        raise E.Stop(f'IOKit matching keys {sorted(keys)} not modelled: {d}')
    want = d.get('IOProviderClass')
    for s in SERVICES:
        if want in s['classes']:
            return s
    raise E.Stop(f'IOKit: no modelled service for {d} (prove whether the DRG kernel has one)')


def service_port(S, svc):
    """Send right for a registry object; the same object keeps the same name in the task's space."""
    names = S.__dict__.setdefault('io_names', {})
    if svc['name'] not in names:
        names[svc['name']] = S.space.add('send', obj=('io', svc['name']), type='KOBJECT')
    return names[svc['name']]
