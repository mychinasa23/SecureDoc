import hashlib
import json

# "нулевой" хэш для первой записи журнала
GENESIS_HASH = '0' * 64

# поля записи, которые входят в хэш
ENTRY_FIELDS = (
    'owner_id',
    'copy_id',
    'original_hash',
    'marked_hash',
    'content_hash',
    'signature',
    'public_key',
    'created_at',
)

# хэш записи = SHA-256 (хэш предыдущей записи + содержимое записи)
def entry_hash(prev_hash: str, entry: dict) -> str:
    data = {key: entry[key] for key in ENTRY_FIELDS}
    blob = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(prev_hash.encode('ascii') + blob).hexdigest()

# проверка всей цепочки: возвращает (всё ли в порядке, id первой испорченной записи)
def verify_chain(entries: list[dict]) -> tuple[bool, int | None]:
    prev = GENESIS_HASH
    for entry in entries:
        if entry['prev_hash'] != prev:
            return False, entry.get('id')
        if entry_hash(prev, entry) != entry['entry_hash']:
            return False, entry.get('id')
        prev = entry['entry_hash']
    return True, None
