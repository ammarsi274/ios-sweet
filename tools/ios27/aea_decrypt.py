#!/usr/bin/env python3
"""
Our AEA1 (Apple Encrypted Archive) decryptor, profile 1 (symmetric key), for iOS restore images.
Key schedule found by MAC (aea_probe.py, 2026-11-29) and checked on every block:
  main key      = HKDF-SHA256(archive key, salt = key-derivation salt, info = "AEA_AMK" + profile bytes 4..8)
  root header   = HKDF(main, "AEA_RHEK", 80) -> mac 0:32 | aes-ctr key 32:64 | iv 64:80
  MAC           = HMAC-SHA256(k, salt || data || u64le(len(salt)))
  root MAC salt = first cluster header MAC || auth data
Cluster/segment keys and MAC salts: the forms below are tried on the first cluster/segment and the one whose
MAC verifies is kept; every segment's SHA-256 (from the cluster header) is checked after decompression.
  aea_decrypt.py IPSW MEMBER KEY.pem OUT.dmg [LIBLZFSE]
"""
import ctypes, hashlib, hmac, json, base64, struct, sys, zipfile

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

sys.path.insert(0, __file__.rsplit('/', 1)[0])
from aea_unwrap import open_key  # noqa: E402


def hkdf(ikm, salt, info, n):
    prk = hmac.new(salt if salt else b'\0' * 32, ikm, hashlib.sha256).digest()
    out, t, c = b'', b'', 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([c]), hashlib.sha256).digest()
        out += t
        c += 1
    return out[:n]


def amac(k, data, salt):
    return hmac.new(k, salt + data + struct.pack('<Q', len(salt)), hashlib.sha256).digest()


def ctr(k, iv, data):
    return Cipher(algorithms.AES(k), modes.CTR(iv)).decryptor().update(data)


def read_exact(f, n):
    b = f.read(n)
    if len(b) != n:
        raise EOFError(f'wanted {n}, got {len(b)}')
    return b


def main():
    ipsw, member, keyfile, outpath = sys.argv[1:5]
    lib = ctypes.CDLL(sys.argv[5] if len(sys.argv) > 5 else '/root/ios27/liblzfse.so')
    lib.lzfse_decode_buffer.restype = ctypes.c_size_t
    lib.lzfse_decode_buffer.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
    z = zipfile.ZipFile(ipsw)
    f = z.open(member)
    pro = read_exact(f, 12)
    assert pro[:4] == b'AEA1' and pro[4] == 1, pro
    auth = read_exact(f, struct.unpack_from('<I', pro, 8)[0])
    ad, i = {}, 0
    while i + 4 <= len(auth):
        l = struct.unpack_from('<I', auth, i)[0]
        if l < 4 or i + l > len(auth):
            break
        k, _, v = auth[i + 4:i + l].partition(b'\0')
        ad[k.decode()] = v
        i += l
    r = json.loads(ad['com.apple.wkms.fcs-response'])
    key = open_key(open(keyfile, 'rb').read(), base64.b64decode(r['enc-request']), base64.b64decode(r['wrapped-key']))
    salt, rh_mac, rh_enc, cl_mac = (read_exact(f, 32), read_exact(f, 32), read_exact(f, 48), read_exact(f, 32))
    mk = hkdf(key, salt, b'AEA_AMK' + pro[4:8], 32)
    km = hkdf(mk, b'', b'AEA_RHEK', 80)
    assert amac(km[:32], rh_enc, cl_mac + auth) == rh_mac, 'root header MAC'
    rh = ctr(km[32:64], km[64:80], rh_enc)
    raw, cont, seg, spc = struct.unpack_from('<QQII', rh, 0)
    comp, cks = rh[24], rh[25]
    print(f'root header: raw {raw} container {cont} segment {seg} segments/cluster {spc} compression {chr(comp)} checksum {cks}',
          flush=True)
    assert cks == 2, 'only SHA-256 segment checksums handled'
    scratch = ctypes.create_string_buffer(1 << 20)
    out = open(outpath, 'wb')
    written, ci = 0, 0
    ch_form = seg_form = None
    outbuf = ctypes.create_string_buffer(seg + 4096)
    while written < raw:
        ck = hkdf(mk, b'', b'AEA_CK' + struct.pack('<I', ci), 32)
        chk = hkdf(ck, b'', b'AEA_CHEK', 80)
        ch_enc = read_exact(f, spc * 40)
        next_mac = read_exact(f, 32)
        seg_macs = read_exact(f, spc * 32)
        forms = {'next+segs': next_mac + seg_macs, 'segs+next': seg_macs + next_mac, 'segs': seg_macs,
                 'next': next_mac, 'none': b''}
        if ch_form is None:
            ch_form = next((n for n, s in forms.items() if amac(chk[:32], ch_enc, s) == cl_mac), None)
            print('cluster header MAC salt form:', ch_form, flush=True)
            assert ch_form, 'no cluster header MAC form verified'
        assert amac(chk[:32], ch_enc, forms[ch_form]) == cl_mac, f'cluster {ci} header MAC'
        ch = ctr(chk[32:64], chk[64:80], ch_enc)
        for j in range(spc):
            osz, csz = struct.unpack_from('<II', ch, j * 40)
            sha = ch[j * 40 + 8:j * 40 + 40]
            if osz == 0:
                continue
            sk = hkdf(ck, b'', b'AEA_SK' + struct.pack('<I', j), 80)
            data = read_exact(f, csz)
            want = seg_macs[j * 32:j * 32 + 32]
            if seg_form is None:
                cands = {'none': b'', 'next': next_mac}
                seg_form = next((n for n, s in cands.items() if amac(sk[:32], data, s) == want), None)
                print('segment MAC salt form:', seg_form, flush=True)
                assert seg_form, 'no segment MAC form verified'
            assert amac(sk[:32], data, b'' if seg_form == 'none' else next_mac) == want, f'segment {ci}/{j} MAC'
            plain = ctr(sk[32:64], sk[64:80], data)
            if csz < osz:
                n = lib.lzfse_decode_buffer(outbuf, osz, plain, csz, scratch)
                assert n == osz, f'segment {ci}/{j}: lzfse gave {n} of {osz}'
                plain = outbuf.raw[:osz]
            assert hashlib.sha256(plain).digest() == sha, f'segment {ci}/{j} SHA-256'
            out.write(plain)
            written += osz
        cl_mac = next_mac
        ci += 1
        print(f'cluster {ci}: {written / 1e9:.2f} of {raw / 1e9:.2f} GB', flush=True)
    out.close()
    print(f'done: {written} bytes, every segment MAC and SHA-256 verified')


if __name__ == '__main__':
    main()
