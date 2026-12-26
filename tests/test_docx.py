import os
import zipfile
from docx import Document
from docx.oxml.ns import qn
from crypto import payload, signing
from services import pipeline, stego_text as st, wm_docx
from services.pipeline import MarkContext

def _ctx(strong=True):
    private, public = signing.generate_keypair()
    return MarkContext(payload.new_copy_id(), 'Конфиденциально', private, public, strong)

def _make_source(tmp_path, name='src.docx'):
    doc = Document()
    doc.add_heading('Договор поставки', level=1)
    doc.add_paragraph('Первый пункт договора содержит достаточно длинный текст для метки.')
    doc.add_paragraph('Второй пункт договора тоже достаточно длинный, чтобы получить метку.')
    doc.add_paragraph('Коротко')
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = 'Ячейка таблицы с достаточно длинным текстом для метки.'
    table.rows[0].cells[1].text = 'Вторая ячейка'
    doc.sections[0].header.paragraphs[0].text = 'Мой колонтитул'
    path = os.path.join(str(tmp_path), name)
    doc.save(path)
    return path

def _protect(tmp_path, strong=True):
    src = _make_source(tmp_path)
    out = os.path.join(str(tmp_path), 'out.docx')
    ctx = _ctx(strong)
    pipeline.protect('docx', src, out, ctx)
    return src, out, ctx

def test_docx_intact_strong(tmp_path):
    _, out, ctx = _protect(tmp_path)
    report = pipeline.inspect_file('docx', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert report.sig_ok is True
    assert set(report.found_levels) == {'visible', 'zero_width', 'core_props', 'custom_xml'}

def test_docx_intact_standard(tmp_path):
    _, out, _ = _protect(tmp_path, strong=False)
    report = pipeline.inspect_file('docx', out)
    assert report.verdict == 'intact'
    assert set(report.found_levels) == {'visible', 'zero_width'}

def test_docx_keeps_user_header_and_text(tmp_path):
    src, out, _ = _protect(tmp_path)
    doc = Document(out)
    assert doc.sections[0].header.paragraphs[0].text == 'Мой колонтитул'
    original = [p.text for p in Document(src).paragraphs]
    marked = [st.strip_zw(p.text) for p in doc.paragraphs]
    assert marked == original


def test_docx_visible_text_extracted(tmp_path):
    _, out, _ = _protect(tmp_path)
    levels, _ = pipeline._module('docx').extract(out)
    visible = next(l for l in levels if l.name == 'visible')
    assert visible.found and visible.note == 'Конфиденциально'

def test_docx_clean_file(tmp_path):
    src = _make_source(tmp_path)
    assert pipeline.inspect_file('docx', src).verdict == 'none'

def _rewrite_zip(path, transform):
    tmp = path + '.tmp'
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = transform(item.filename, zin.read(item.filename))
            if data is not None:
                zout.writestr(item, data)
    os.replace(tmp, path)

def test_attack_remove_headers(tmp_path):
    _, out, _ = _protect(tmp_path)
    doc = Document(out)
    for section in doc.sections:
        for item in (section.header, section.footer):
            for p in item.paragraphs:
                for run in list(p._p.findall('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}r')):
                    p._p.remove(run)
    doc.save(out)
    report = pipeline.inspect_file('docx', out, expected=['visible', 'zero_width', 'core_props', 'custom_xml'])
    assert report.verdict == 'partial'
    assert 'visible' in report.missing_levels
    assert report.mac_ok

def test_attack_strip_metadata(tmp_path):
    _, out, _ = _protect(tmp_path)
    doc = Document(out)
    doc.core_properties.identifier = ''
    wm_docx._drop_old_custom_xml(doc)          # чистка пользовательской XML-части
    doc.save(out)
    report = pipeline.inspect_file('docx', out, expected=['visible', 'zero_width', 'core_props', 'custom_xml'])
    assert report.verdict == 'partial'
    assert set(report.missing_levels) == {'core_props', 'custom_xml'}
    assert report.mac_ok

def test_attack_strip_zero_width(tmp_path):
    _, out, _ = _protect(tmp_path)
    doc = Document(out)
    for t in doc.element.body.iter(qn('w:t')):    # убираем невидимые символы везде, включая таблицы
        if t.text:
            t.text = st.strip_zw(t.text)
    doc.save(out)
    report = pipeline.inspect_file('docx', out, expected=['visible', 'zero_width', 'core_props', 'custom_xml'])
    assert report.verdict == 'partial'
    assert report.missing_levels == ['zero_width']
    assert report.mac_ok

def test_zero_width_in_table_alone_is_enough(tmp_path):
    _, out, ctx = _protect(tmp_path)
    doc = Document(out)
    for p in doc.paragraphs:                      # убрали только из обычных абзацев
        for r in p.runs:
            r.text = st.strip_zw(r.text)
    doc.save(out)
    report = pipeline.inspect_file('docx', out)
    assert report.verdict == 'intact'             # метка в таблице уцелела
    assert report.copy_id == ctx.copy_id.hex()

def test_attack_edit_text(tmp_path):
    _, out, _ = _protect(tmp_path)
    doc = Document(out)
    for p in doc.paragraphs:
        for r in p.runs:
            r.text = r.text.replace('Второй', 'Другой')
    doc.save(out)
    report = pipeline.inspect_file('docx', out)
    assert report.verdict == 'modified'
    assert report.sig_ok is False

def test_attack_copy_text_to_new_doc(tmp_path):
    _, out, ctx = _protect(tmp_path)
    old = Document(out)
    new = Document()
    for p in old.paragraphs:
        new.add_paragraph(p.text)             # копирование вместе с невидимыми символами
    path = os.path.join(str(tmp_path), 'copy.docx')
    new.save(path)
    report = pipeline.inspect_file('docx', path, expected=['visible', 'zero_width', 'core_props', 'custom_xml'])
    assert report.copy_id == ctx.copy_id.hex()
    assert report.verdict in ('partial', 'modified')
    assert 'zero_width' in report.found_levels

def test_docx_reprotect_replaces_marks(tmp_path):
    _, out, _ = _protect(tmp_path)
    out2 = os.path.join(str(tmp_path), 'out2.docx')
    ctx2 = _ctx()
    pipeline.protect('docx', out, out2, ctx2)
    report = pipeline.inspect_file('docx', out2)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx2.copy_id.hex()
    with zipfile.ZipFile(out2) as z:
        assert len([n for n in z.namelist() if n.startswith('customXml/dgitem') and 'Props' not in n]) == 1

def test_docx_reopens_in_python_docx(tmp_path):
    _, out, _ = _protect(tmp_path)
    doc = Document(out)          # файл корректно открывается
    assert len(doc.paragraphs) >= 3
