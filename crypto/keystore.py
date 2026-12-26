import os
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from config import master_key
from crypto.signing import derive_key, generate_keypair, key_fingerprint
from database import get_keys_row, save_keys_row

# ключ шифрования закрытых ключей пользователей (получен из мастер-ключа)
_storage_key = derive_key(master_key, b'keystore')

# привязка шифротекста к пользователю: чужую запись нельзя подменить
def _aad(user_id: int) -> bytes:
    return f'user:{user_id}'.encode()

# шифрование закрытого ключа (AES-256-GCM): nonce(12) + шифротекст
def encrypt_private(user_id: int, private_raw: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(_storage_key).encrypt(nonce, private_raw, _aad(user_id))

def decrypt_private(user_id: int, blob: bytes) -> bytes:
    nonce, ciphertext = blob[:12], blob[12:]
    return AESGCM(_storage_key).decrypt(nonce, ciphertext, _aad(user_id))

# пара ключей пользователя (закрытый, открытый); при первом обращении создаётся
async def get_user_keys(user_id: int) -> tuple[bytes, bytes]:
    row = await get_keys_row(user_id)
    if row is None:
        private_raw, public_raw = generate_keypair()
        await save_keys_row(user_id, public_raw, encrypt_private(user_id, private_raw))
        row = await get_keys_row(user_id)
    return decrypt_private(user_id, row['private_enc']), bytes(row['public_key'])

async def get_public_key(user_id: int) -> bytes:
    _, public_raw = await get_user_keys(user_id)
    return public_raw

# отпечаток открытого ключа для показа пользователю
async def get_fingerprint(user_id: int) -> str:
    return key_fingerprint(await get_public_key(user_id))
