import hmac
import os
from dataclasses import dataclass
from config import master_key
from crypto.signing import derive_key, hmac_tag
from crypto.ecc import rs_encode, rs_decode

VERSION = 1
COPY_ID_LEN = 8
MAC_LEN = 8
RAW_LEN = 1 + COPY_ID_LEN + MAC_LEN  # 17 байт

# отдельный ключ только для меток
_mac_key = derive_key(master_key, b'payload-mac')

@dataclass
class Payload:
    version: int
    copy_id: bytes
    mac: bytes

    @property
    def copy_id_hex(self) -> str:
        return self.copy_id.hex()

# новый идентификатор копии (уникален для каждой выданной копии)
def new_copy_id() -> bytes:
    return os.urandom(COPY_ID_LEN)

# MAC считается от версии, идентификатора копии и хэша содержимого
def _mac(version: int, copy_id: bytes, content_hash: bytes) -> bytes:
    message = bytes([version]) + copy_id + content_hash
    return hmac_tag(_mac_key, message)[:MAC_LEN]

# сборка метки в сыром виде (17 байт)
def build_payload(copy_id: bytes, content_hash: bytes) -> bytes:
    mac = _mac(VERSION, copy_id, content_hash)
    return bytes([VERSION]) + copy_id + mac

# разбор сырой метки
def parse_payload(raw: bytes) -> Payload | None:
    if len(raw) != RAW_LEN:
        return None
    return Payload(
        version=raw[0],
        copy_id=raw[1:1 + COPY_ID_LEN],
        mac=raw[1 + COPY_ID_LEN:],
    )

# проверка подлинности метки по хэшу содержимого
def verify_payload(payload: Payload, content_hash: bytes) -> bool:
    expected = _mac(payload.version, payload.copy_id, content_hash)
    return hmac.compare_digest(payload.mac, expected)

# метка с защитой от повреждений (33 байта) — то, что прячется в файлах
def encode_payload(raw: bytes) -> bytes:
    return rs_encode(raw)

# восстановление метки из повреждённых данных
def decode_payload(coded: bytes) -> Payload | None:
    raw = rs_decode(coded)
    if raw is None:
        return None
    return parse_payload(raw)
