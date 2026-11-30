#!/usr/bin/env python3
"""
Stage 2 probe: find the AEA1 profile-1 (symmetric) key schedule by checking the root header MAC.
Nothing is assumed proven until the HMAC over the encrypted root header matches the stored one.
  aea_probe.py HEAD.bin ARCHIVE_KEY_HEX
Layout tried: prologue(12) | auth data | salt(32) | root header MAC(32) | encrypted root header(48) |
first cluster header MAC(32) ...
"""
import hashlib, hmac, itertools, struct, sys


def hkdf(ikm, salt, info, n):
    prk = hmac.new(salt if salt else b'\0' * 32, ikm, hashlib.sha256).digest()
    out, t, c = b'', b'', 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([c]), hashlib.sha256).digest()
        out += t
        c += 1
    return out[:n]


h = open(sys.argv[1], 'rb').read()
key = bytes.fromhex(sys.argv[2])
n = struct.unpack_from('<I', h, 8)[0]
pro, auth = h[:12], h[12:12 + n]
o = 12 + n
salt, rh_mac, rh_enc, c0_mac = h[o:o + 32], h[o + 32:o + 64], h[o + 64:o + 112], h[o + 112:o + 144]

amk_infos = {
    'AMK': b'AEA_AMK',
    'AMK+prof4': b'AEA_AMK' + pro[4:8],
    'AMK+prof3': b'AEA_AMK' + pro[4:7],
    'AMK+prologue': b'AEA_AMK' + pro,
    'AMK+0': b'AEA_AMK\0',
}
salts_for_mac = {
    'none': b'',
    'c0': c0_mac,
    'c0+auth': c0_mac + auth,
    'auth': auth,
    'auth+c0': auth + c0_mac,
}


def macs(k, data, s):
    yield 'plain(data|s)', hmac.new(k, data + s, hashlib.sha256).digest()
    yield 's|data|len', hmac.new(k, s + data + struct.pack('<Q', len(s)), hashlib.sha256).digest()
    yield 'data|s|len', hmac.new(k, data + s + struct.pack('<Q', len(s)), hashlib.sha256).digest()
    yield 's|data', hmac.new(k, s + data, hashlib.sha256).digest()


found = 0
for (an, ai), msalt in itertools.product(amk_infos.items(), (salt, b'')):
    mk = hkdf(key, msalt, ai, 32)
    for rinfo in (b'AEA_RHEK', b'AEA_RHEK\0'):
        km = hkdf(mk, b'', rinfo, 80)
        for macpos in (0, 32, 48):
            mk_ = km[macpos:macpos + 32] if macpos != 48 else km[48:80]
            for sn, s in salts_for_mac.items():
                for mn, m in macs(mk_, rh_enc, s):
                    if m == rh_mac:
                        print('MATCH: main info', an, 'main salt', 'salt' if msalt else 'none', 'rhek', rinfo,
                              'mac key at', macpos, 'mac salt', sn, 'mac form', mn)
                        found += 1
print('matches:', found)
