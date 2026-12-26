import os
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from pptx.util import Inches
from crypto import payload, signing
from services import pipeline, stego_text as st
from services.pipeline import MarkContext

def _ctx(strong=True):
    private, public = signing.generate_keypair()
    return MarkContext(payload.new_copy_id(), 'Конфиденциально', private, public, strong)

# XLSX
def _make_xlsx(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Бюджет'
    ws['A1'] = 'Бюджет проекта на следующий квартал'
    ws['A2'] = 'Статья расходов'
    ws['B2'] = 'Сумма'
    ws['A3'] = 'Аренда помещения под офис компании'
    ws['B3'] = 1200
    ws['B4'] = '=B3*2'
    ws2 = wb.create_sheet('Второй')
    ws2['A1'] = 'Дополнительные заметки к бюджету проекта'
    path = os.path.join(str(tmp_path), 'src.xlsx')
    wb.save(path)
    return path

def _protect_xlsx(tmp_path, strong=True):
    src = _make_xlsx(tmp_path)
    out = os.path.join(str(tmp_path), 'out.xlsx')
    ctx = _ctx(strong)
    pipeline.protect('xlsx', src, out, ctx)
    return src, out, ctx

def test_xlsx_intact_strong(tmp_path):
    _, out, ctx = _protect_xlsx(tmp_path)
    report = pipeline.inspect_file('xlsx', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert report.sig_ok is True
    assert set(report.found_levels) == {'visible', 'zero_width', 'core_props', 'hidden_sheet'}

def test_xlsx_standard(tmp_path):
    _, out, _ = _protect_xlsx(tmp_path, strong=False)
    report = pipeline.inspect_file('xlsx', out)
    assert report.verdict == 'intact'
    assert set(report.found_levels) == {'visible', 'zero_width'}

def test_xlsx_values_and_formulas_kept(tmp_path):
    _, out, _ = _protect_xlsx(tmp_path)
    ws = load_workbook(out)['Бюджет']
    assert ws['B3'].value == 1200
    assert ws['B4'].value == '=B3*2'
    assert st.strip_zw(ws['A3'].value) == 'Аренда помещения под офис компании'

def test_xlsx_hidden_sheet_is_very_hidden(tmp_path):
    _, out, _ = _protect_xlsx(tmp_path)
    assert load_workbook(out)['DG_META'].sheet_state == 'veryHidden'

def test_xlsx_edit_detected(tmp_path):
    _, out, _ = _protect_xlsx(tmp_path)
    wb = load_workbook(out)
    wb['Второй']['A1'] = 'Совсем другой текст заметок к проекту'
    wb.save(out)
    report = pipeline.inspect_file('xlsx', out)
    assert report.verdict == 'modified'

def test_xlsx_remove_hidden_sheet_partial(tmp_path):
    _, out, _ = _protect_xlsx(tmp_path)
    wb = load_workbook(out)
    del wb['DG_META']
    wb.properties.identifier = ''
    wb.save(out)
    report = pipeline.inspect_file('xlsx', out, expected=['visible', 'zero_width', 'core_props', 'hidden_sheet'])
    assert report.verdict == 'partial'
    assert set(report.missing_levels) == {'core_props', 'hidden_sheet'}

def test_xlsx_clean(tmp_path):
    assert pipeline.inspect_file('xlsx', _make_xlsx(tmp_path)).verdict == 'none'

def test_xlsx_reprotect(tmp_path):
    _, out, _ = _protect_xlsx(tmp_path)
    out2 = os.path.join(str(tmp_path), 'out2.xlsx')
    ctx2 = _ctx()
    pipeline.protect('xlsx', out, out2, ctx2)
    report = pipeline.inspect_file('xlsx', out2)
    assert report.verdict == 'intact' and report.copy_id == ctx2.copy_id.hex()

# PPTX
def _make_pptx(tmp_path):
    prs = Presentation()
    layout = prs.slide_layouts[1]
    slide = prs.slides.add_slide(layout)
    slide.shapes.title.text = 'План работы на год'
    slide.placeholders[1].text = 'Первый пункт плана содержит достаточно длинный текст.'
    slide2 = prs.slides.add_slide(prs.slide_layouts[5])
    slide2.shapes.title.text = 'Второй слайд презентации о проекте'
    path = os.path.join(str(tmp_path), 'src.pptx')
    prs.save(path)
    return path

def _protect_pptx(tmp_path, strong=True):
    src = _make_pptx(tmp_path)
    out = os.path.join(str(tmp_path), 'out.pptx')
    ctx = _ctx(strong)
    pipeline.protect('pptx', src, out, ctx)
    return src, out, ctx

def test_pptx_intact_strong(tmp_path):
    _, out, ctx = _protect_pptx(tmp_path)
    report = pipeline.inspect_file('pptx', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert report.sig_ok is True
    assert set(report.found_levels) == {'visible', 'zero_width', 'core_props', 'custom_xml'}

def test_pptx_standard(tmp_path):
    _, out, _ = _protect_pptx(tmp_path, strong=False)
    report = pipeline.inspect_file('pptx', out)
    assert report.verdict == 'intact'

def test_pptx_text_unchanged_visually(tmp_path):
    src, out, _ = _protect_pptx(tmp_path)
    a = [p.text for s in Presentation(src).slides for sh in s.shapes if sh.has_text_frame for p in sh.text_frame.paragraphs]
    b = [st.strip_zw(p.text) for s in Presentation(out).slides for sh in s.shapes
         if sh.has_text_frame and sh.name != 'DG_WM' for p in sh.text_frame.paragraphs]
    assert a == b

def test_pptx_remove_watermark_shape_partial(tmp_path):
    _, out, _ = _protect_pptx(tmp_path)
    prs = Presentation(out)
    for slide in prs.slides:
        for shape in list(slide.shapes):
            if shape.name == 'DG_WM':
                shape._element.getparent().remove(shape._element)
    prs.save(out)
    report = pipeline.inspect_file('pptx', out, expected=['visible', 'zero_width', 'core_props', 'custom_xml'])
    assert report.verdict == 'partial'
    assert report.missing_levels == ['visible']
    assert report.mac_ok

def test_pptx_edit_detected(tmp_path):
    _, out, _ = _protect_pptx(tmp_path)
    prs = Presentation(out)
    prs.slides[1].shapes.title.text_frame.paragraphs[0].runs[0].text = 'Совсем другой заголовок слайда'
    prs.save(out)
    assert pipeline.inspect_file('pptx', out).verdict == 'modified'

def test_pptx_clean(tmp_path):
    assert pipeline.inspect_file('pptx', _make_pptx(tmp_path)).verdict == 'none'

def test_pptx_reprotect(tmp_path):
    _, out, _ = _protect_pptx(tmp_path)
    out2 = os.path.join(str(tmp_path), 'out2.pptx')
    ctx2 = _ctx()
    pipeline.protect('pptx', out, out2, ctx2)
    report = pipeline.inspect_file('pptx', out2)
    assert report.verdict == 'intact' and report.copy_id == ctx2.copy_id.hex()
