import base64
import hashlib
import io
import json
import math
import re

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, TextStringObject,
)
from reportlab.pdfgen import canvas

from services.fonts import pdf_font_name
from services.pipeline import (
    LV_ATTACH, LV_META, LV_PDF_TEXT, LV_VISIBLE,
    LevelResult, MarkContext, Marks,
    build_marks, level_from_coded, level_from_struct,
)

LEVELS_STANDARD = [LV_VISIBLE, LV_PDF_TEXT, LV_META]
LEVELS_STRONG = [LV_VISIBLE, LV_PDF_TEXT, LV_META, LV_ATTACH]

# все наши потоки начинаются с этого комментария: так они отделяются от содержимого автора
DG_PREFIX = b'% DOCGUARD'
INFO_KEY = '/DGMark'
INFO_PREFIX = 'dg1:'
ATTACH_NAME = 'docguard.json'
HIDDEN_PREFIX = 'DGM1:'

# работа с потоками страницы
# содержимое страницы: список (ссылка, данные)
def _page_streams(page) -> list[tuple[object, bytes]]:
    raw = page.raw_get('/Contents') if '/Contents' in page else None
    if raw is None:
        return []
    resolved = raw.get_object()
    items = list(resolved) if isinstance(resolved, ArrayObject) else [raw]
    result = []
    for item in items:
        stream = item.get_object()
        try:
            result.append((item, stream.get_data()))
        except Exception:
            result.append((item, b''))
    return result

def _is_dg(data: bytes) -> bool:
    return data.startswith(DG_PREFIX)

# хэш содержимого: страницы, их размеры и потоки автора (наши потоки не учитываются)
def _content_hash(reader: PdfReader) -> bytes:
    h = hashlib.sha256()
    h.update(str(len(reader.pages)).encode())
    for page in reader.pages:
        box = page.mediabox
        h.update(
            f'{float(box.left):.2f},{float(box.bottom):.2f},'
            f'{float(box.width):.2f},{float(box.height):.2f},{int(page.rotation or 0)}'.encode()
        )
        own = [data for _, data in _page_streams(page) if not _is_dg(data)]
        h.update(hashlib.sha256(b'\n'.join(own)).digest())
    return h.digest()

# видимая подложка
# готовая страница-подложка (reportlab) нужного размера
def _overlay_page(text: str, width: float, height: float):
    packet = io.BytesIO()
    pdf = canvas.Canvas(packet, pagesize=(width, height))
    font = pdf_font_name()
    font_size = min(48, max(20, int(width / 10)))
    pdf.setFont(font, font_size)
    pdf.setFillColorRGB(0.5, 0.5, 0.5, alpha=0.35)
    text_width = pdf.stringWidth(text, font, font_size)
    step_x = text_width + font_size * 1.5
    step_y = font_size * 2.5
    diagonal = int(math.hypot(width, height))
    pdf.saveState()
    pdf.translate(width / 2, height / 2)
    pdf.rotate(45)
    y = -diagonal
    while y < diagonal:
        x = -diagonal
        while x < diagonal:
            pdf.drawString(x, y, text)
            x += step_x
        y += step_y
    pdf.restoreState()
    pdf.save()
    packet.seek(0)
    return PdfReader(packet).pages[0]

# перенос ресурсов подложки на страницу с переименованием (/F1 -> /DGF1)
def _import_overlay(writer: PdfWriter, page, overlay) -> bytes:
    ops = overlay.get_contents().get_data()
    overlay_res = overlay['/Resources'].get_object()
    if '/Resources' not in page:
        page[NameObject('/Resources')] = DictionaryObject()
    page_res = page['/Resources'].get_object()

    for category in ('/Font', '/ExtGState', '/XObject'):
        if category not in overlay_res:
            continue
        source = overlay_res[category].get_object()
        if category not in page_res:
            page_res[NameObject(category)] = DictionaryObject()
        target = page_res[category].get_object()
        for key in list(source.keys()):
            new_key = '/DG' + key[1:]
            ops = re.sub(re.escape(key.encode()) + rb'(?![\w])', new_key.encode(), ops)
            target[NameObject(new_key)] = source.raw_get(key).clone(writer)
    return ops


# нанесение
def _hidden_ops(coded: bytes, width: float, height: float, left: float, bottom: float) -> bytes:
    token = (HIDDEN_PREFIX + coded.hex()).encode('ascii').hex()
    lines = []
    for y in (bottom + 6, bottom + height / 2, bottom + height - 12):
        lines.append(f'BT /DGH 6 Tf 3 Tr {left + 6:.2f} {y:.2f} Td <{token}> Tj ET')
    return ('\n'.join(lines) + '\n').encode('ascii')

def _remove_attachment(writer: PdfWriter, name: str) -> None:
    try:
        names = writer._root_object['/Names']['/EmbeddedFiles']['/Names']
    except KeyError:
        return
    for index in range(0, len(names) - 1, 2):
        if str(names[index]) == name:
            del names[index:index + 2]
            return

def embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    reader = PdfReader(input_path)
    if reader.is_encrypted:
        raise ValueError('PDF защищён паролем')
    content_hash = _content_hash(reader)
    marks = build_marks(ctx, content_hash)

    writer = PdfWriter(clone_from=reader)
    helvetica = writer._add_object(DictionaryObject({
        NameObject('/Type'): NameObject('/Font'),
        NameObject('/Subtype'): NameObject('/Type1'),
        NameObject('/BaseFont'): NameObject('/Helvetica'),
    }))
    visible_hex = ' '.join(ctx.visible_text.split()).encode('utf-8').hex()
    overlay_cache: dict = {}

    for page in writer.pages:
        box = page.mediabox
        left, bottom = float(box.left), float(box.bottom)
        width, height = float(box.width), float(box.height)

        # старые наши потоки убираем, потоки автора оставляем как есть
        own_refs = [ref for ref, data in _page_streams(page) if not _is_dg(data)]

        overlay = _overlay_page(ctx.visible_text, width, height)
        overlay_ops = _import_overlay(writer, page, overlay)
        page_res = page['/Resources'].get_object()
        if '/Font' not in page_res:
            page_res[NameObject('/Font')] = DictionaryObject()
        page_res['/Font'].get_object()[NameObject('/DGH')] = helvetica

        pre = DecodedStreamObject()
        pre.set_data(DG_PREFIX + b' pre\nq\n')
        post = DecodedStreamObject()
        post_data = (
            DG_PREFIX + b' post ' + visible_hex.encode('ascii') + b'\nQ\nq\n'
            + f'1 0 0 1 {left:.2f} {bottom:.2f} cm\n'.encode('ascii')
            + overlay_ops + b'\nQ\nq\n'
            + _hidden_ops(marks.coded, width, height, left, bottom) + b'Q\n'
        )
        post.set_data(post_data)

        pre_ref = writer._add_object(pre.flate_encode())
        post_ref = writer._add_object(post.flate_encode())
        page[NameObject('/Contents')] = ArrayObject([pre_ref] + own_refs + [post_ref])

    # метаданные и вложение
    info = {INFO_KEY: INFO_PREFIX + base64.urlsafe_b64encode(marks.coded).decode('ascii')}
    writer.add_metadata(info)
    _remove_attachment(writer, ATTACH_NAME)
    if ctx.strong:
        writer.add_attachment(ATTACH_NAME, marks.struct)

    with open(output_path, 'wb') as f:
        writer.write(f)
    return marks

# извлечение 
def extract(path: str) -> tuple[list[LevelResult], bytes]:
    reader = PdfReader(path)
    if reader.is_encrypted:
        try:
            reader.decrypt('')
        except Exception:
            pass
    content_hash = _content_hash(reader)

    visible_texts = []
    coded_candidates = []
    for page in reader.pages:
        for _, data in _page_streams(page):
            if not _is_dg(data):
                continue
            first_line = data.split(b'\n', 1)[0].decode('latin-1')
            match = re.match(r'% DOCGUARD post ([0-9a-f]*)', first_line)
            if match:
                try:
                    visible_texts.append(bytes.fromhex(match.group(1)).decode('utf-8', 'replace'))
                except ValueError:
                    pass
            for hex_string in re.findall(rb'<([0-9a-fA-F]+)>\s*Tj', data):
                try:
                    text = bytes.fromhex(hex_string.decode('ascii')).decode('ascii')
                except (ValueError, UnicodeDecodeError):
                    continue
                if text.startswith(HIDDEN_PREFIX):
                    try:
                        coded_candidates.append(bytes.fromhex(text[len(HIDDEN_PREFIX):]))
                    except ValueError:
                        pass

    # запасной путь: если потоки переписаны, а текст остался, ищем метку в тексте страниц
    if not coded_candidates:
        for page in reader.pages:
            try:
                text = page.extract_text() or ''
            except Exception:
                continue
            for hex_part in re.findall(HIDDEN_PREFIX + r'([0-9a-f]+)', text):
                try:
                    coded_candidates.append(bytes.fromhex(hex_part))
                except ValueError:
                    pass

    from services.stego_text import recover_coded   # голосование по страницам
    voted = recover_coded(coded_candidates)
    pdf_text = level_from_coded(LV_PDF_TEXT, voted)
    if not pdf_text.found:
        for candidate in coded_candidates:
            attempt = level_from_coded(LV_PDF_TEXT, candidate)
            if attempt.found:
                pdf_text = attempt
                break

    visible = LevelResult(LV_VISIBLE, bool(visible_texts), note=visible_texts[0] if visible_texts else '')

    meta_coded = None
    value = (reader.metadata or {}).get(INFO_KEY) if reader.metadata else None
    if value and str(value).startswith(INFO_PREFIX):
        try:
            meta_coded = base64.urlsafe_b64decode(str(value)[len(INFO_PREFIX):])
        except ValueError:
            meta_coded = None
    meta = level_from_coded(LV_META, meta_coded)

    attach_blob = None
    try:
        files = reader.attachments.get(ATTACH_NAME)
        if files:
            attach_blob = bytes(files[-1])
    except Exception:
        attach_blob = None
    attachment = level_from_struct(LV_ATTACH, attach_blob)

    return [visible, pdf_text, meta, attachment], content_hash
