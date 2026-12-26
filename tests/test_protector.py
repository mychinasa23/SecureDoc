import asyncio
import os
from docx import Document
import database.db as dbmodule
from crypto import registry
from database import (
    get_document_by_copy, get_registry_chain, get_registry_entry, init_db,
)
from services import pipeline, protector
from services.certificate import build_certificate, verify_certificate_signature

def _setup(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmodule, 'db_path', os.path.join(str(tmp_path), 'test.db'))
    temp = os.path.join(str(tmp_path), 'temp')
    os.makedirs(temp)
    monkeypatch.setattr(protector, 'temp_dir', temp)
    asyncio.run(init_db())

def _source(tmp_path):
    doc = Document()
    doc.add_paragraph('Первый пункт договора содержит достаточно длинный текст для метки.')
    path = os.path.join(str(tmp_path), 'договор.docx')
    doc.save(path)
    return path

def test_protect_file_saves_everything(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    src = _source(tmp_path)

    async def run():
        result = await protector.protect_file(7, src, 'договор.docx', 'docx', 'Метка', True)
        record = await get_document_by_copy(result.copy_id)
        entry = await get_registry_entry(result.copy_id)
        chain = await get_registry_chain()
        return result, record, entry, chain

    result, record, entry, chain = asyncio.run(run())
    assert os.path.exists(result.output_path)
    assert record['sha256_hash'] == result.sha256 and record['mode'] == 'strong'
    assert record['levels'].split(',') == result.levels
    assert entry['marked_hash'] == result.sha256
    assert registry.verify_chain(chain)[0]
    assert pipeline.inspect_file('docx', result.output_path, result.levels).verdict == 'intact'

def test_recipients_get_different_copies(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    src = _source(tmp_path)

    async def run():
        a = await protector.protect_file(7, src, 'договор.docx', 'docx', 'Метка', True, recipient='Иванов')
        b = await protector.protect_file(7, src, 'договор.docx', 'docx', 'Метка', True, recipient='Петрова')
        return a, b, await get_document_by_copy(a.copy_id)

    a, b, record = asyncio.run(run())
    assert a.copy_id != b.copy_id and a.sha256 != b.sha256
    assert record['recipient'] == 'Иванов'
    report = pipeline.inspect_file('docx', b.output_path, b.levels)
    assert report.copy_id == b.copy_id

def test_certificate_signature_valid_and_tamper_detected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    src = _source(tmp_path)

    async def run():
        result = await protector.protect_file(7, src, 'договор.docx', 'docx', 'Метка', True)
        return await get_registry_entry(result.copy_id), await get_document_by_copy(result.copy_id)

    entry, record = asyncio.run(run())
    cert = build_certificate(entry, record, 'tester')
    assert verify_certificate_signature(cert)
    cert['content_hash'] = '00' * 32
    assert not verify_certificate_signature(cert)
