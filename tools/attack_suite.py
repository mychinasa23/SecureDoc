#!/usr/bin/env python3
"""Автоматический эксперимент: атаки на маркировку.

Для каждого формата создаётся образец, на него наносится усиленная защита, затем
применяются типовые атаки на метки. Результат — таблица «атака × что уцелело»."""

import argparse
import csv
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('BOT_TOKEN', 'experiment')
os.environ.setdefault('MASTER_KEY', '00' * 32)

import numpy as np                                    # noqa: E402
from PIL import Image, ImageFilter                    # noqa: E402

from crypto import payload, signing                   # noqa: E402
from services import pipeline, stego_text as st       # noqa: E402
from services.fonts import pdf_font_name              # noqa: E402
from services.pipeline import MarkContext             # noqa: E402
from tools.metrics import psnr                        # noqa: E402

VERDICT_RU = {
    'intact': 'цела',
    'partial': 'часть удалена',
    'modified': 'изменена/подделана',
    'conflict': 'конфликт',
    'removed': 'остался только видимый знак',
    'none': 'не найдена',
}
LEVEL_RU = {
    'visible': 'видимый', 'zero_width': 'нулевая ширина', 'core_props': 'свойства',
    'custom_xml': 'XML-часть', 'pixels': 'пиксели', 'meta': 'метаданные',
    'trailer': 'хвост файла', 'pdf_text': 'текст PDF', 'attachment': 'вложение',
    'hidden_sheet': 'скрытый лист', 'zw_struct': 'скрытая строка',
}

# образцы
def make_samples(folder: str) -> dict[str, str]:
    samples = {}

    from docx import Document
    doc = Document()
    doc.add_heading('Договор поставки', level=1)
    doc.add_paragraph('Первый пункт договора содержит достаточно длинный текст для размещения метки.')
    doc.add_paragraph('Второй пункт договора тоже достаточно длинный, чтобы получить скрытую метку.')
    table = doc.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = 'Ячейка таблицы с достаточно длинным текстом для метки.'
    table.rows[0].cells[1].text = 'Вторая ячейка'
    samples['docx'] = os.path.join(folder, 'sample.docx')
    doc.save(samples['docx'])

    from reportlab.pdfgen import canvas
    samples['pdf'] = os.path.join(folder, 'sample.pdf')
    pdf = canvas.Canvas(samples['pdf'], pagesize=(595, 842))
    for i in range(3):
        pdf.setFont(pdf_font_name(), 14)
        pdf.drawString(72, 760, f'Страница {i + 1}. Договор поставки, пункт первый.')
        pdf.drawString(72, 740, 'Второй пункт договора содержит дополнительный текст.')
        pdf.showPage()
    pdf.save()

    rng = np.random.default_rng(7)
    base = np.zeros((600, 800, 3), dtype=np.uint8)
    for c in range(3):
        base[:, :, c] = np.linspace(20 + 30 * c, 220 - 20 * c, 800, dtype=np.uint8)[None, :]
    base = np.clip(base.astype(int) + rng.integers(-8, 9, base.shape), 0, 255).astype(np.uint8)
    for ext in ('png', 'jpg'):
        samples[ext] = os.path.join(folder, f'sample.{ext}')
        Image.fromarray(base).save(samples[ext])

    samples['txt'] = os.path.join(folder, 'sample.txt')
    with open(samples['txt'], 'w', encoding='utf-8') as f:
        f.write('Договор поставки\n\nПервый пункт договора содержит достаточно длинный текст для метки.\n'
                'Второй пункт договора тоже достаточно длинный, чтобы получить метку.\n'
                'Третий пункт завершает документ и содержит скрытую метку нулевой ширины.\n')

    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws['A1'] = 'Бюджет проекта на следующий квартал'
    ws['A2'] = 'Аренда помещения под офис компании'
    ws['B2'] = 1200
    wb.create_sheet('Второй')['A1'] = 'Дополнительные заметки к бюджету проекта'
    samples['xlsx'] = os.path.join(folder, 'sample.xlsx')
    wb.save(samples['xlsx'])

    from pptx import Presentation
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = 'План работы на год'
    slide.placeholders[1].text = 'Первый пункт плана содержит достаточно длинный текст.'
    prs.slides.add_slide(prs.slide_layouts[5]).shapes.title.text = 'Второй слайд презентации о проекте'
    samples['pptx'] = os.path.join(folder, 'sample.pptx')
    prs.save(samples['pptx'])
    return samples

# атаки
def _libreoffice(src: str, dst: str, target: str):
    exe = shutil.which('soffice') or shutil.which('libreoffice')
    if not exe:
        return None
    work = tempfile.mkdtemp()
    subprocess.run([exe, '--headless', '--convert-to', target, '--outdir', work, src],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
    produced = os.path.join(work, os.path.splitext(os.path.basename(src))[0] + '.' + target)
    if not os.path.exists(produced):
        return None
    shutil.copy(produced, dst)
    return True

def _docx_edit(path, fn):
    from docx import Document
    doc = Document(path)
    fn(doc)
    doc.save(path)

def atk_docx_remove_headers(src, dst):
    shutil.copy(src, dst)
    from docx.oxml.ns import qn

    def work(doc):
        for section in doc.sections:
            for item in (section.header, section.footer):
                for p in item.paragraphs:
                    for run in list(p._p.findall(qn('w:r'))):
                        p._p.remove(run)
    _docx_edit(dst, work)

def atk_docx_strip_zw(src, dst):
    shutil.copy(src, dst)
    from docx.oxml.ns import qn

    def work(doc):
        for t in doc.element.body.iter(qn('w:t')):
            if t.text:
                t.text = st.strip_zw(t.text)
    _docx_edit(dst, work)

def atk_docx_strip_meta(src, dst):
    shutil.copy(src, dst)
    from services import wm_docx

    def work(doc):
        doc.core_properties.identifier = ''
        wm_docx._drop_old_custom_xml(doc)
    _docx_edit(dst, work)

def atk_docx_edit(src, dst):
    shutil.copy(src, dst)

    def work(doc):
        for p in doc.paragraphs:
            for r in p.runs:
                r.text = r.text.replace('Второй', 'Другой')
    _docx_edit(dst, work)

def atk_docx_copy_text(src, dst):
    from docx import Document
    old, new = Document(src), Document()
    for p in old.paragraphs:
        new.add_paragraph(p.text)
    new.save(dst)

def atk_docx_libreoffice(src, dst):
    return _libreoffice(src, dst, 'docx')

def _pdf_rewrite(src, dst, keep_dg=True, keep_meta=True):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import ArrayObject, NameObject
    from services import wm_pdf
    reader = PdfReader(src)
    if keep_meta:
        writer = PdfWriter(clone_from=reader)
    else:
        writer = PdfWriter()
        for page in reader.pages:
            writer.add_page(page)
    if not keep_dg:
        for page in writer.pages:
            kept = [ref for ref, data in wm_pdf._page_streams(page) if not wm_pdf._is_dg(data)]
            page[NameObject('/Contents')] = ArrayObject(kept)
    with open(dst, 'wb') as f:
        writer.write(f)

def atk_pdf_remove_overlay(src, dst):
    _pdf_rewrite(src, dst, keep_dg=False)

def atk_pdf_strip_meta(src, dst):
    _pdf_rewrite(src, dst, keep_meta=False)

def atk_pdf_strip_all(src, dst):
    _pdf_rewrite(src, dst, keep_dg=False, keep_meta=False)

def atk_pdf_resave(src, dst):
    _pdf_rewrite(src, dst)

def atk_pdf_edit(src, dst):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject
    writer = PdfWriter(clone_from=PdfReader(src))
    extra = DecodedStreamObject()
    extra.set_data(b'0 0 100 100 re f\n')
    ref = writer._add_object(extra)
    writer.pages[0]['/Contents'].get_object().insert(1, ref)
    with open(dst, 'wb') as f:
        writer.write(f)

def atk_pdf_libreoffice(src, dst):
    return _libreoffice(src, dst, 'pdf')

def _img(src):
    return Image.open(src).convert('RGB')

def atk_img_resave(src, dst):
    _img(src).save(dst)

def _jpeg_atk(quality):
    def run(src, dst):
        _img(src).save(dst, 'JPEG', quality=quality)
    return run

def atk_img_resize(src, dst):
    image = _img(src)
    image.resize((image.width // 2, image.height // 2)).save(dst)

def atk_img_crop(src, dst):
    image = _img(src)
    image.crop((16, 16, image.width, image.height)).save(dst)

def atk_img_blur(src, dst):
    _img(src).filter(ImageFilter.GaussianBlur(1.2)).save(dst)

def atk_txt_strip_zw(src, dst):
    with open(src, encoding='utf-8') as f:
        text = st.strip_zw(f.read())
    with open(dst, 'w', encoding='utf-8') as f:
        f.write(text)

def atk_txt_remove_banner(src, dst):
    with open(src, encoding='utf-8') as f:
        lines = [l for l in f.read().splitlines() if not l.startswith('[DocGuard]')]
    with open(dst, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

def atk_txt_edit(src, dst):
    with open(src, encoding='utf-8') as f:
        text = f.read().replace('Второй', 'Другой')
    with open(dst, 'w', encoding='utf-8') as f:
        f.write(text)

def atk_txt_clean_copy(src, dst):
    with open(src, encoding='utf-8') as f:
        lines = [st.strip_zw(l) for l in f.read().splitlines() if not l.startswith('[DocGuard]')]
    with open(dst, 'w', encoding='utf-8') as f:
        f.write('\n'.join(l for l in lines if l.strip()))

def atk_xlsx_strip_meta(src, dst):
    from openpyxl import load_workbook
    wb = load_workbook(src)
    if 'DG_META' in wb.sheetnames:
        del wb['DG_META']
    wb.properties.identifier = ''
    wb.save(dst)

def atk_xlsx_strip_zw(src, dst):
    from openpyxl import load_workbook
    wb = load_workbook(src)
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == 's' and isinstance(cell.value, str):
                    cell.value = st.strip_zw(cell.value)
    wb.save(dst)

def atk_xlsx_edit(src, dst):
    from openpyxl import load_workbook
    wb = load_workbook(src)
    wb['Второй']['A1'] = 'Совсем другой текст заметок к проекту'
    wb.save(dst)

def atk_xlsx_libreoffice(src, dst):
    return _libreoffice(src, dst, 'xlsx')

def atk_pptx_remove_shape(src, dst):
    from pptx import Presentation
    prs = Presentation(src)
    for slide in prs.slides:
        for shape in list(slide.shapes):
            if shape.name == 'DG_WM':
                shape._element.getparent().remove(shape._element)
    prs.save(dst)

def atk_pptx_strip_zw(src, dst):
    from pptx import Presentation
    prs = Presentation(src)
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    for r in p.runs:
                        r.text = st.strip_zw(r.text)
    prs.save(dst)

def atk_pptx_strip_meta(src, dst):
    from pptx import Presentation
    from services import wm_ooxml
    prs = Presentation(src)
    prs.core_properties.identifier = ''
    wm_ooxml._pptx_drop_old_custom_xml(prs)
    prs.save(dst)

def atk_pptx_edit(src, dst):
    from pptx import Presentation
    prs = Presentation(src)
    prs.slides[1].shapes.title.text_frame.paragraphs[0].runs[0].text = 'Совсем другой заголовок слайда'
    prs.save(dst)

def atk_pptx_libreoffice(src, dst):
    return _libreoffice(src, dst, 'pptx')

ATTACKS = {
    'docx': [
        ('удаление колонтитулов с подложкой', atk_docx_remove_headers),
        ('удаление невидимых символов', atk_docx_strip_zw),
        ('очистка свойств и XML-части', atk_docx_strip_meta),
        ('правка текста', atk_docx_edit),
        ('копирование текста в новый документ', atk_docx_copy_text),
        ('пересохранение в LibreOffice', atk_docx_libreoffice),
    ],
    'pdf': [
        ('пересохранение без изменений', atk_pdf_resave),
        ('удаление подложки и скрытого текста', atk_pdf_remove_overlay),
        ('очистка метаданных и вложений', atk_pdf_strip_meta),
        ('удаление всех слоёв защиты', atk_pdf_strip_all),
        ('правка содержимого страницы', atk_pdf_edit),
        ('пересохранение в LibreOffice', atk_pdf_libreoffice),
    ],
    'png': [
        ('пересохранение (стирание служебных блоков)', atk_img_resave),
        ('сжатие JPEG, качество 90', _jpeg_atk(90)),
        ('сжатие JPEG, качество 75', _jpeg_atk(75)),
        ('сжатие JPEG, качество 50', _jpeg_atk(50)),
        ('размытие', atk_img_blur),
        ('уменьшение вдвое', atk_img_resize),
        ('обрезка на 16 пикселей', atk_img_crop),
    ],
    'jpg': [
        ('пересохранение, качество 95', _jpeg_atk(95)),
        ('пересохранение, качество 75', _jpeg_atk(75)),
        ('пересохранение, качество 50', _jpeg_atk(50)),
        ('размытие', atk_img_blur),
        ('уменьшение вдвое', atk_img_resize),
        ('обрезка на 16 пикселей', atk_img_crop),
    ],
    'txt': [
        ('удаление невидимых символов', atk_txt_strip_zw),
        ('удаление заголовков', atk_txt_remove_banner),
        ('правка текста', atk_txt_edit),
        ('чистая копия текста', atk_txt_clean_copy),
    ],
    'xlsx': [
        ('очистка свойств и скрытого листа', atk_xlsx_strip_meta),
        ('удаление невидимых символов', atk_xlsx_strip_zw),
        ('правка текста', atk_xlsx_edit),
        ('пересохранение в LibreOffice', atk_xlsx_libreoffice),
    ],
    'pptx': [
        ('удаление подложки', atk_pptx_remove_shape),
        ('удаление невидимых символов', atk_pptx_strip_zw),
        ('очистка свойств и XML-части', atk_pptx_strip_meta),
        ('правка текста', atk_pptx_edit),
        ('пересохранение в LibreOffice', atk_pptx_libreoffice),
    ],
}

def run(out_prefix: str) -> None:
    work = tempfile.mkdtemp(prefix='dg_attack_')
    samples = make_samples(work)
    rows = []          # строки таблицы атак
    quality = []       # строки таблицы метрик

    for ext in ('docx', 'pdf', 'xlsx', 'pptx', 'png', 'jpg', 'txt'):
        private, public = signing.generate_keypair()
        ctx = MarkContext(payload.new_copy_id(), 'Конфиденциально', private, public, strong=True)
        protected = os.path.join(work, f'protected.{ext}')

        started = time.perf_counter()
        pipeline.protect(ext, samples[ext], protected, ctx)
        elapsed = time.perf_counter() - started
        expected = pipeline.expected_levels(ext, True)

        # исходное состояние
        base = pipeline.inspect_file(ext, protected, expected)
        extra = ''
        if ext in ('png', 'jpg'):
            original = np.array(Image.open(samples[ext]).convert('RGB'))
            marked = np.array(Image.open(protected).convert('RGB'))
            extra = f'{psnr(original, marked):.1f} дБ'
        quality.append((ext, f'{os.path.getsize(samples[ext]) / 1024:.1f}',
                        f'{os.path.getsize(protected) / 1024:.1f}', f'{elapsed:.2f}', extra or '—',
                        VERDICT_RU[base.verdict]))
        rows.append((ext, 'без атаки', VERDICT_RU[base.verdict], base.found_levels,
                     base.copy_id == ctx.copy_id.hex()))

        for name, attack in ATTACKS[ext]:
            attacked = os.path.join(work, f'attacked_{abs(hash(name))}.{ext}')
            try:
                done = attack(protected, attacked)
                if done is None and not os.path.exists(attacked):
                    rows.append((ext, name, 'пропущено (нет LibreOffice)', [], None))
                    continue
                report = pipeline.inspect_file(ext, attacked, expected)
                rows.append((ext, name, VERDICT_RU[report.verdict], report.found_levels,
                             report.copy_id == ctx.copy_id.hex()))
            except Exception as error:
                rows.append((ext, name, f'ошибка: {error}', [], False))

    # вывод
    with open(out_prefix + '.csv', 'w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(['формат', 'атака', 'вердикт', 'уцелевшие уровни', 'идентификатор копии восстановлен'])
        for ext, name, verdict, levels, recovered in rows:
            writer.writerow([ext, name, verdict, ', '.join(LEVEL_RU.get(l, l) for l in levels),
                             {True: 'да', False: 'нет', None: '—'}[recovered]])

    lines = ['# Результаты эксперимента: атаки на маркировку\n']
    lines.append('## Качество, размер и время\n')
    lines.append('| Формат | Размер до, КБ | Размер после, КБ | Время нанесения, с | PSNR | Вердикт без атаки |')
    lines.append('|---|---|---|---|---|---|')
    for row in quality:
        lines.append('| ' + ' | '.join(row) + ' |')
    current = None
    for ext, name, verdict, levels, recovered in rows:
        if ext != current:
            current = ext
            lines.append(f'\n## {ext.upper()}\n')
            lines.append('| Атака | Вердикт | Уцелевшие уровни | Копия определена |')
            lines.append('|---|---|---|---|')
        lines.append(
            f'| {name} | {verdict} | {", ".join(LEVEL_RU.get(l, l) for l in levels) or "—"} | '
            f'{ {True: "да", False: "нет", None: "—"}[recovered] } |'
        )
    attacks = [r for r in rows if r[1] != 'без атаки' and r[4] is not None]
    recovered = sum(1 for r in attacks if r[4])
    lines.append(f'\n**Итог:** идентификатор копии определён после {recovered} из {len(attacks)} атак '
                 f'({100 * recovered / max(len(attacks), 1):.0f} %).')
    with open(out_prefix + '.md', 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    shutil.rmtree(work, ignore_errors=True)

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='attack_results', help='префикс выходных файлов')
    run(parser.parse_args().out)
