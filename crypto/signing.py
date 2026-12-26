import hashlib
import hmac
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

# получение отдельного ключа под каждую задачу из мастер-ключа
def derive_key(master_key: bytes, label: bytes) -> bytes:
    return hmac.new(master_key, b'derive:' + label, hashlib.sha256).digest()

# HMAC-SHA-256 метка
def hmac_tag(key: bytes, message: bytes) -> bytes:
    return hmac.new(key, message, hashlib.sha256).digest()

# сравнение меток без утечки по времени
def hmac_check(key: bytes, message: bytes, tag: bytes) -> bool:
    return hmac.compare_digest(hmac_tag(key, message), tag)

# генерация пары ключей Ed25519: (закрытый, открытый), оба по 32 байта
def generate_keypair() -> tuple[bytes, bytes]:
    private = Ed25519PrivateKey.generate()
    private_raw = private.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    public_raw = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return private_raw, public_raw

# подпись сообщения закрытым ключом
def sign(private_raw: bytes, message: bytes) -> bytes:
    return Ed25519PrivateKey.from_private_bytes(private_raw).sign(message)

# проверка подписи открытым ключом
def verify(public_raw: bytes, message: bytes, signature: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(public_raw).verify(signature, message)
        return True
    except (InvalidSignature, ValueError):
        return False

# короткий отпечаток открытого ключа (для показа пользователю)
def key_fingerprint(public_raw: bytes) -> str:
    return hashlib.sha256(public_raw).hexdigest()[:16]
