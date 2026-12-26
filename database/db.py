import aiosqlite
from datetime import datetime, timezone
from config import db_path
from crypto.registry import GENESIS_HASH, entry_hash

# дополнительные столбцы таблицы documents (добавляются к старой базе автоматически)
_DOCUMENT_EXTRA_COLUMNS = {
    'recipient': 'TEXT',
    'mode': "TEXT DEFAULT 'standard'",
    'levels': 'TEXT',
    'content_hash': 'TEXT',
    'original_hash': 'TEXT',
}

# БД
async def init_db() -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "CREATE TABLE IF NOT EXISTS users ("
            "user_id INTEGER PRIMARY KEY, "
            "username TEXT, "
            "registered TEXT DEFAULT (datetime('now'))"
            ")"
        )
        await db.execute(
            "CREATE TABLE IF NOT EXISTS documents ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "user_id INTEGER, "
            "filename TEXT, "
            "file_format TEXT, "
            "upload_date TEXT DEFAULT (datetime('now')), "
            "watermark_text TEXT, "
            "sha256_hash TEXT, "
            "status TEXT, "
            "doc_uuid TEXT UNIQUE"
            ")"
        )
        await db.execute(
            "CREATE TABLE IF NOT EXISTS keys ("
            "user_id INTEGER PRIMARY KEY, "
            "public_key BLOB NOT NULL, "
            "private_enc BLOB NOT NULL, "
            "created_at TEXT DEFAULT (datetime('now'))"
            ")"
        )
        await db.execute(
            "CREATE TABLE IF NOT EXISTS registry ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "owner_id INTEGER, "
            "copy_id TEXT UNIQUE, "
            "original_hash TEXT, "
            "marked_hash TEXT, "
            "content_hash TEXT, "
            "signature TEXT, "
            "public_key TEXT, "
            "created_at TEXT, "
            "prev_hash TEXT, "
            "entry_hash TEXT"
            ")"
        )

        # добавляем новые столбцы, если базы старой версии
        async with db.execute("PRAGMA table_info(documents)") as cursor:
            existing = {row[1] for row in await cursor.fetchall()}
        for column, definition in _DOCUMENT_EXTRA_COLUMNS.items():
            if column not in existing:
                await db.execute(f"ALTER TABLE documents ADD COLUMN {column} {definition}")

        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_user_file "
            "ON documents (user_id, filename)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_uuid "
            "ON documents (doc_uuid)"
        )
        await db.execute(
            "CREATE INDEX IF NOT EXISTS idx_registry_original "
            "ON registry (original_hash)"
        )
        await db.commit()

async def add_user(user_id: int, username: str) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
            (user_id, username),
        )
        await db.commit()

# doc_uuid хранит идентификатор копии (copy_id в hex)
async def save_document(
    user_id: int,
    filename: str,
    file_format: str,
    watermark_text: str,
    sha256_hash: str,
    status: str,
    doc_uuid: str,
    recipient: str | None = None,
    mode: str = 'standard',
    levels: str = '',
    content_hash: str = '',
    original_hash: str = '',
) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT INTO documents "
            "(user_id, filename, file_format, watermark_text, sha256_hash, status, doc_uuid, "
            "recipient, mode, levels, content_hash, original_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, filename, file_format, watermark_text, sha256_hash, status, doc_uuid,
             recipient, mode, levels, content_hash, original_hash),
        )
        await db.commit()

async def get_document(user_id: int, filename: str):
    async with aiosqlite.connect(db_path) as db:
        async with db.execute(
            "SELECT * FROM documents "
            "WHERE user_id = ? AND filename = ? "
            "ORDER BY id DESC LIMIT 1",
            (user_id, filename),
        ) as cursor:
            return await cursor.fetchone()

async def get_document_by_uuid(doc_uuid: str):
    async with aiosqlite.connect(db_path) as db:
        async with db.execute(
            "SELECT user_id, filename, watermark_text, sha256_hash FROM documents "
            "WHERE doc_uuid = ?",
            (doc_uuid,),
        ) as cursor:
            return await cursor.fetchone()

# запись о копии по её идентификатору, вместе с именем владельца (словарь)
async def get_document_by_copy(copy_id: str) -> dict | None:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT d.*, u.username AS owner_name FROM documents d "
            "LEFT JOIN users u ON u.user_id = d.user_id "
            "WHERE d.doc_uuid = ?",
            (copy_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

# все копии одного оригинала, выданные пользователем (для режима получателей)
async def get_copies_of_original(user_id: int, original_hash: str) -> list[dict]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM documents WHERE user_id = ? AND original_hash = ? ORDER BY id",
            (user_id, original_hash),
        ) as cursor:
            return [dict(row) for row in await cursor.fetchall()]

async def get_user_documents(user_id: int, limit: int = 10) -> list:
    async with aiosqlite.connect(db_path) as db:
        async with db.execute(
            "SELECT filename, file_format, upload_date, watermark_text, status "
            "FROM documents "
            "WHERE user_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ) as cursor:
            return await cursor.fetchall()

# документ по хэшу файла (для контроля целостности)
async def get_document_by_sha256(sha256_hash: str) -> dict | None:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM documents WHERE sha256_hash = ? ORDER BY id DESC LIMIT 1",
            (sha256_hash,),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

# история пользователя с полными данными (словари)
async def get_user_documents_full(user_id: int, limit: int = 10) -> list[dict]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM documents WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ) as cursor:
            return [dict(row) for row in await cursor.fetchall()]

# ключи пользователей
async def get_keys_row(user_id: int) -> dict | None:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT user_id, public_key, private_enc, created_at FROM keys WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

async def save_keys_row(user_id: int, public_key: bytes, private_enc: bytes) -> None:
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "INSERT OR IGNORE INTO keys (user_id, public_key, private_enc) VALUES (?, ?, ?)",
            (user_id, public_key, private_enc),
        )
        await db.commit()

# реестр авторства (журнал с цепочкой хэшей)
# добавление записи в реестр; возвращает сохранённую запись
async def append_registry(
    owner_id: int,
    copy_id: str,
    original_hash: str,
    marked_hash: str,
    content_hash: str,
    signature: str,
    public_key: str,
) -> dict:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        # блокируем запись, чтобы две вставки не взяли один и тот же prev_hash
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT entry_hash FROM registry ORDER BY id DESC LIMIT 1"
        ) as cursor:
            last = await cursor.fetchone()
        prev = last['entry_hash'] if last else GENESIS_HASH

        entry = {
            'owner_id': owner_id,
            'copy_id': copy_id,
            'original_hash': original_hash,
            'marked_hash': marked_hash,
            'content_hash': content_hash,
            'signature': signature,
            'public_key': public_key,
            'created_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        }
        current = entry_hash(prev, entry)
        await db.execute(
            "INSERT INTO registry (owner_id, copy_id, original_hash, marked_hash, content_hash, "
            "signature, public_key, created_at, prev_hash, entry_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (owner_id, copy_id, original_hash, marked_hash, content_hash, signature,
             public_key, entry['created_at'], prev, current),
        )
        await db.commit()
        entry['prev_hash'] = prev
        entry['entry_hash'] = current
        return entry

async def get_registry_entry(copy_id: str) -> dict | None:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM registry WHERE copy_id = ?", (copy_id,)) as cursor:
            row = await cursor.fetchone()
            return dict(row) if row else None

# все записи об одном оригинале в порядке регистрации (кто был первым)
async def get_registry_by_original(original_hash: str) -> list[dict]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM registry WHERE original_hash = ? ORDER BY id",
            (original_hash,),
        ) as cursor:
            return [dict(row) for row in await cursor.fetchall()]

# весь журнал целиком (для проверки цепочки)
async def get_registry_chain() -> list[dict]:
    async with aiosqlite.connect(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM registry ORDER BY id") as cursor:
            return [dict(row) for row in await cursor.fetchall()]
