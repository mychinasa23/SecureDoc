import os
from crypto import ecc, signing, payload

# код Рида–Соломона
def test_rs_roundtrip():
    data = os.urandom(17)
    assert ecc.rs_decode(ecc.rs_encode(data)) == data

def test_rs_fixes_errors():
    data = os.urandom(17)
    coded = bytearray(ecc.rs_encode(data))
    for i in range(0, 8):          # 8 повреждённых байт — предел для NSYM=16
        coded[i * 4] ^= 0xFF
    assert ecc.rs_decode(bytes(coded)) == data

def test_rs_too_many_errors():
    data = os.urandom(17)
    coded = bytearray(ecc.rs_encode(data))
    for i in range(0, 14):
        coded[i * 2] ^= 0xFF
    assert ecc.rs_decode(bytes(coded)) != data

def test_majority_vote():
    a = b'\x01\x02\x03'
    b = b'\x01\x02\x03'
    c = b'\xff\x02\x03'
    assert ecc.majority_vote([a, b, c]) == a

# метка
def test_payload_roundtrip():
    cid = payload.new_copy_id()
    chash = os.urandom(32)
    coded = payload.encode_payload(payload.build_payload(cid, chash))
    p = payload.decode_payload(coded)
    assert p is not None
    assert p.copy_id == cid
    assert payload.verify_payload(p, chash)

def test_payload_wrong_content():
    cid = payload.new_copy_id()
    coded = payload.encode_payload(payload.build_payload(cid, b'a' * 32))
    p = payload.decode_payload(coded)
    assert not payload.verify_payload(p, b'b' * 32)

def test_payload_forged_copy_id():
    chash = os.urandom(32)
    raw = bytearray(payload.build_payload(payload.new_copy_id(), chash))
    raw[3] ^= 0x01                 # подмена идентификатора копии
    p = payload.parse_payload(bytes(raw))
    assert not payload.verify_payload(p, chash)

def test_payload_survives_damage():
    cid = payload.new_copy_id()
    chash = os.urandom(32)
    coded = bytearray(payload.encode_payload(payload.build_payload(cid, chash)))
    for i in range(6):
        coded[i * 5] ^= 0xAA
    p = payload.decode_payload(bytes(coded))
    assert p is not None and p.copy_id == cid and payload.verify_payload(p, chash)

# Ed25519
def test_ed25519():
    priv, pub = signing.generate_keypair()
    sig = signing.sign(priv, b'document hash')
    assert signing.verify(pub, b'document hash', sig)
    assert not signing.verify(pub, b'other hash', sig)

def test_ed25519_other_key():
    priv, _ = signing.generate_keypair()
    _, other_pub = signing.generate_keypair()
    sig = signing.sign(priv, b'x')
    assert not signing.verify(other_pub, b'x', sig)
