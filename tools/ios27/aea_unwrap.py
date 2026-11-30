#!/usr/bin/env python3
"""
Stage 1 of our AEA (Apple Encrypted Archive) decryptor: open the archive key.

The AEA1 auth data carries com.apple.wkms.fcs-response = {"enc-request": b64, "wrapped-key": b64}; the
matching private key comes from com.apple.wkms.fcs-key-url (Apple's key server). The wrapped key is sealed
with HPKE base mode (RFC 9180): DHKEM(P-256, HKDF-SHA256), HKDF-SHA256, AES-256-GCM, empty info and aad
(these suite and info/aad choices are what this script tries; the GCM tag confirms or refutes them).
Our own code on the `cryptography` primitives.
  aea_unwrap.py ARCHIVE.aea KEY.pem   -> prints the archive key (hex)
"""
import base64, hashlib, hmac, json, struct, sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def auth_data(path):
    with open(path, 'rb') as f:
        h = f.read(1 << 16)
    assert h[:4] == b'AEA1', h[:4]
    n = struct.unpack_from('<I', h, 8)[0]
    a, out, i = h[12:12 + n], {}, 0
    while i + 4 <= len(a):
        l = struct.unpack_from('<I', a, i)[0]
        if l < 4 or i + l > len(a):
            break
        k, _, v = a[i + 4:i + l].partition(b'\0')
        out[k.decode()] = v
        i += l
    return h, out


def hkdf_extract(salt, ikm):
    return hmac.new(salt or b'\0' * 32, ikm, hashlib.sha256).digest()


def hkdf_expand(prk, info, n):
    out, t, c = b'', b'', 1
    while len(out) < n:
        t = hmac.new(prk, t + info + bytes([c]), hashlib.sha256).digest()
        out += t
        c += 1
    return out[:n]


# RFC 9180 labels
KEM_ID, KDF_ID, AEAD_ID = 0x0010, 0x0001, 0x0002     # DHKEM(P-256, HKDF-SHA256), HKDF-SHA256, AES-256-GCM
SUITE_KEM = b'KEM' + struct.pack('>H', KEM_ID)
SUITE = b'HPKE' + struct.pack('>HHH', KEM_ID, KDF_ID, AEAD_ID)


def labeled_extract(suite, salt, label, ikm):
    return hkdf_extract(salt, b'HPKE-v1' + suite + label + ikm)


def labeled_expand(suite, prk, label, info, n):
    return hkdf_expand(prk, struct.pack('>H', n) + b'HPKE-v1' + suite + label + info, n)


def open_key(priv_pem, enc, ct, info=b'', aad=b''):
    sk = serialization.load_pem_private_key(priv_pem, password=None)
    assert isinstance(sk, ec.EllipticCurvePrivateKey) and sk.curve.name == 'secp256r1', sk
    pke = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), enc)
    dh = sk.exchange(ec.ECDH(), pke)
    pkr = sk.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    kem_ctx = enc + pkr
    eae = labeled_extract(SUITE_KEM, b'', b'eae_prk', dh)
    shared = labeled_expand(SUITE_KEM, eae, b'shared_secret', kem_ctx, 32)
    psk_id_hash = labeled_extract(SUITE, b'', b'psk_id_hash', b'')
    info_hash = labeled_extract(SUITE, b'', b'info_hash', info)
    ctx = b'\x00' + psk_id_hash + info_hash                       # mode 0 = base
    secret = labeled_extract(SUITE, shared, b'secret', b'')
    key = labeled_expand(SUITE, secret, b'key', ctx, 32)
    nonce = labeled_expand(SUITE, secret, b'base_nonce', ctx, 12)
    return AESGCM(key).decrypt(nonce, ct, aad)                   # raises InvalidTag if anything is wrong


if __name__ == '__main__':
    _, ad = auth_data(sys.argv[1])
    r = json.loads(ad['com.apple.wkms.fcs-response'])
    k = open_key(open(sys.argv[2], 'rb').read(), base64.b64decode(r['enc-request']), base64.b64decode(r['wrapped-key']))
    print(k.hex())
