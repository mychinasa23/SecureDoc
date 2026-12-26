import json
from datetime import datetime, timezone

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from crypto import signing
from services.fonts import pdf_font_name
from services.pipeline import SIG_PREFIX

CERT_VERSION = 1

# сертификат авторства (словарь, который сохраняется как JSON)
def build_certificate(entry: dict, record: dict | None, owner_name: str | None) -> dict:
    return {
        'version': CERT_VERSION,
        'issued_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'copy_id': entry['copy_id'],
        'format': (record or {}).get('file_format'),
        'owner': owner_name,
        'visible_text': (record or {}).get('watermark_text'),
        'original_hash': entry['original_hash'],
        'marked_hash': entry['marked_hash'],
        'content_hash': entry['content_hash'],
        'public_key': entry['public_key'],
        'key_fingerprint': signing.key_fingerprint(bytes.fromhex(entry['public_key'])),
        'signature': entry['signature'],
        'registered_at': entry['created_at'],
        'registry_prev_hash': entry['prev_hash'],
        'registry_entry_hash': entry['entry_hash'],
    }

# проверка подписи из сертификата: она подписывает идентификатор копии и хэш содержимого
def verify_certificate_signature(cert: dict) -> bool:
    try:
        message = SIG_PREFIX + bytes.fromhex(cert['copy_id']) + bytes.fromhex(cert['content_hash'])
        return signing.verify(bytes.fromhex(cert['public_key']), message, bytes.fromhex(cert['signature']))
    except (KeyError, ValueError):
        return False

def certificate_json(cert: dict) -> str:
    return json.dumps(cert, ensure_ascii=False, indent=2, sort_keys=True)

# печатная форма сертификата (PDF)
def write_certificate_pdf(cert: dict, path: str) -> None:
    font = pdf_font_name()
    pdf = canvas.Canvas(path, pagesize=A4)
    width, height = A4
    y = height - 60

    pdf.setFont(font, 20)
    pdf.drawString(50, y, 'Сертификат авторства документа')
    y -= 30
    pdf.setFont(font, 10)
    pdf.drawString(50, y, f'Выдан: {cert["issued_at"]} UTC')
    y -= 30

    rows = [
        ('Идентификатор копии', cert['copy_id']),
        ('Формат файла', cert.get('format') or '—'),
        ('Владелец', cert.get('owner') or '—'),
        ('Видимая метка', cert.get('visible_text') or '—'),
        ('Зарегистрирован в реестре', f'{cert["registered_at"]} UTC'),
        ('Отпечаток ключа автора', cert['key_fingerprint']),
        ('SHA-256 оригинала', cert['original_hash']),
        ('SHA-256 защищённой копии', cert['marked_hash']),
        ('Хэш содержимого', cert['content_hash']),
        ('Хэш записи реестра', cert['registry_entry_hash']),
        ('Хэш предыдущей записи', cert['registry_prev_hash']),
    ]
    for title, value in rows:
        pdf.setFont(font, 9)
        pdf.drawString(50, y, title + ':')
        y -= 13
        pdf.setFont(font, 8)
        text = str(value)
        for i in range(0, len(text), 95):
            pdf.drawString(60, y, text[i:i + 95])
            y -= 11
        y -= 5

    pdf.setFont(font, 9)
    pdf.drawString(50, y, 'Открытый ключ и подпись Ed25519 (hex):')
    y -= 13
    pdf.setFont(font, 7)
    for label, value in (('ключ', cert['public_key']), ('подпись', cert['signature'])):
        text = f'{label}: {value}'
        for i in range(0, len(text), 110):
            pdf.drawString(60, y, text[i:i + 110])
            y -= 10
    y -= 12

    pdf.setFont(font, 8)
    note = (
        'Подпись можно проверить без бота: tools/verify_cli.py <файл> <сертификат.json>. '
        'Запись реестра защищена цепочкой хэшей: изменение любой записи нарушает все следующие.'
    )
    for i in range(0, len(note), 110):
        pdf.drawString(50, y, note[i:i + 110])
        y -= 11
    pdf.save()
