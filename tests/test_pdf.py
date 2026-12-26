import io
import os
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from crypto import payload, signing
from services import pipeline, wm_pdf
from services.fonts import pdf_font_name
from services.pipeline import MarkContext

def _ctx(strong=True):
    private, public = signing.generate_keypair()
    return MarkContext(payload.new_copy_id(), 'Конфиденциально', private, public, strong)

def _make_source(tmp_path, pages=2):
    path = os.path.join(str(tmp_path), 'src.pdf')
    pdf = canvas.Canvas(path, pagesize=(595, 842))
    font = pdf_font_name()
    for i in range(pages):
        pdf.setFont(font, 14)
        pdf.drawString(72, 760, f'Страница {i + 1}. Договор поставки, пункт первый.')
        pdf.drawString(72, 740, 'Второй пункт договора содержит дополнительный текст.')
        pdf.showPage()
    pdf.save()
    return path

def _protect(tmp_path, strong=True, pages=2):
    src = _make_source(tmp_path, pages)
    out = os.path.join(str(tmp_path), 'out.pdf')
    ctx = _ctx(strong)
    pipeline.protect('pdf', src, out, ctx)
    return src, out, ctx

def test_pdf_intact_strong(tmp_path):
    _, out, ctx = _protect(tmp_path)
    report = pipeline.inspect_file('pdf', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert report.sig_ok is True
    assert set(report.found_levels) == {'visible', 'pdf_text', 'meta', 'attachment'}

def test_pdf_intact_standard(tmp_path):
    _, out, _ = _protect(tmp_path, strong=False)
    report = pipeline.inspect_file('pdf', out)
    assert report.verdict == 'intact'
    assert set(report.found_levels) == {'visible', 'pdf_text', 'meta'}

def test_pdf_visible_text_extracted(tmp_path):
    _, out, _ = _protect(tmp_path)
    levels, _ = pipeline._module('pdf').extract(out)
    visible = next(l for l in levels if l.name == 'visible')
    assert visible.found and visible.note == 'Конфиденциально'

def test_pdf_original_text_still_readable(tmp_path):
    _, out, _ = _protect(tmp_path)
    text = PdfReader(out).pages[0].extract_text()
    assert 'Договор поставки' in text

def test_pdf_clean_file(tmp_path):
    src = _make_source(tmp_path)
    assert pipeline.inspect_file('pdf', src).verdict == 'none'

def test_pdf_page_count_and_size_kept(tmp_path):
    src, out, _ = _protect(tmp_path, pages=3)
    a, b = PdfReader(src), PdfReader(out)
    assert len(a.pages) == len(b.pages) == 3
    assert float(a.pages[0].mediabox.width) == float(b.pages[0].mediabox.width)

def test_pdf_reprotect(tmp_path):
    _, out, _ = _protect(tmp_path)
    out2 = os.path.join(str(tmp_path), 'out2.pdf')
    ctx2 = _ctx()
    pipeline.protect('pdf', out, out2, ctx2)
    report = pipeline.inspect_file('pdf', out2)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx2.copy_id.hex()

def test_attack_remove_overlay(tmp_path):
    _, out, _ = _protect(tmp_path)
    reader = PdfReader(out)
    writer = PdfWriter(clone_from=reader)
    from pypdf.generic import ArrayObject, NameObject
    for page in writer.pages:
        kept = [ref for ref, data in wm_pdf._page_streams(page) if not wm_pdf._is_dg(data)]
        page[NameObject('/Contents')] = ArrayObject(kept)
    with open(out, 'wb') as f:
        writer.write(f)
    report = pipeline.inspect_file('pdf', out, expected=['visible', 'pdf_text', 'meta', 'attachment'])
    assert report.verdict == 'partial'
    assert 'visible' in report.missing_levels and 'pdf_text' in report.missing_levels
    assert report.mac_ok and 'meta' in report.found_levels

def test_attack_strip_metadata_and_attachment(tmp_path):
    _, out, _ = _protect(tmp_path)
    reader = PdfReader(out)
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)           # новый документ без метаданных и вложений
    with open(out, 'wb') as f:
        writer.write(f)
    report = pipeline.inspect_file('pdf', out, expected=['visible', 'pdf_text', 'meta', 'attachment'])
    assert set(report.missing_levels) == {'meta', 'attachment'}
    assert report.verdict == 'partial'
    assert report.mac_ok

def test_attack_edit_page_content(tmp_path):
    _, out, _ = _protect(tmp_path)
    reader = PdfReader(out)
    writer = PdfWriter(clone_from=reader)
    page = writer.pages[0]
    from pypdf.generic import DecodedStreamObject
    extra = DecodedStreamObject()
    extra.set_data(b'0 0 100 100 re f\n')
    ref = writer._add_object(extra)
    contents = page['/Contents'].get_object()
    contents.insert(1, ref)               # дорисовали прямоугольник в содержимое страницы
    with open(out, 'wb') as f:
        writer.write(f)
    report = pipeline.inspect_file('pdf', out)
    assert report.verdict == 'modified'
    assert report.sig_ok is False
