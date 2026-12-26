import asyncio
import os
from crypto import keystore, registry
import database.db as dbmodule
from database import db as database_db

def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmodule, 'db_path', os.path.join(str(tmp_path), 'test.db'))
    asyncio.run(database_db.init_db())

def test_keys_created_once_and_stable(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)

    async def run():
        first = await keystore.get_user_keys(1001)
        second = await keystore.get_user_keys(1001)
        other = await keystore.get_user_keys(1002)
        return first, second, other

    first, second, other = asyncio.run(run())
    assert first == second
    assert first[1] != other[1]

def test_private_key_not_stored_plain(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)

    async def run():
        private, _ = await keystore.get_user_keys(1001)
        row = await database_db.get_keys_row(1001)
        return private, row

    private, row = asyncio.run(run())
    assert private not in bytes(row['private_enc'])

def test_encrypted_key_bound_to_user(tmp_path, monkeypatch):
    private = os.urandom(32)
    blob = keystore.encrypt_private(1, private)
    assert keystore.decrypt_private(1, blob) == private
    try:
        keystore.decrypt_private(2, blob)       # чужой пользователь
        assert False, 'должна быть ошибка'
    except Exception as e:
        assert not isinstance(e, AssertionError)

def test_registry_chain_in_db(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)

    async def run():
        for i in range(3):
            await database_db.append_registry(
                7, f'copy{i}', 'orighash', f'mark{i}', f'content{i}', f'sig{i}', 'pub')
        return await database_db.get_registry_chain(), await database_db.get_registry_by_original('orighash')

    chain, same_original = asyncio.run(run())
    ok, bad = registry.verify_chain(chain)
    assert ok and bad is None
    assert [e['copy_id'] for e in same_original] == ['copy0', 'copy1', 'copy2']

def test_registry_tamper_detected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)

    async def run():
        for i in range(3):
            await database_db.append_registry(7, f'c{i}', 'o', f'm{i}', f'h{i}', f's{i}', 'p')
        chain = await database_db.get_registry_chain()
        chain[1]['owner_id'] = 999
        return chain

    ok, bad = registry.verify_chain(asyncio.run(run()))
    assert not ok

def test_document_roundtrip_and_migration(tmp_path, monkeypatch):
    import sqlite3
    path = os.path.join(str(tmp_path), 'old.db')
    monkeypatch.setattr(dbmodule, 'db_path', path)
    # старая база без новых столбцов
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, filename TEXT, "
                "file_format TEXT, upload_date TEXT DEFAULT (datetime('now')), watermark_text TEXT, "
                "sha256_hash TEXT, status TEXT, doc_uuid EXT UNIQUE)")
    con.commit(); con.close()

    async def run():
        await database_db.init_db()
        await database_db.add_user(5, 'tester')
        await database_db.save_document(5, 'wm_a.docx', 'docx', 'Метка', 'h', 'watermarked', 'abcd1234abcd1234',
                                        recipient='Иванов', mode='strong', levels='visible,zero_width',
                                        content_hash='c', original_hash='o')
        return (await database_db.get_document_by_copy('abcd1234abcd1234'),
                await database_db.get_document(5, 'wm_a.docx'),
                await database_db.get_copies_of_original(5, 'o'))

    row, old_style, copies = asyncio.run(run())
    assert row['recipient'] == 'Иванов' and row['owner_name'] == 'tester'
    assert old_style[5] == 'Метка' and old_style[6] == 'h'     # индексы как в старых обработчиках
    assert len(copies) == 1
