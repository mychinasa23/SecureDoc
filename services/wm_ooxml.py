import base64
import os
import re
import zipfile

from lxml import etree
from openpyxl import load_workbook
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.opc.package import Part as PptxPart
from pptx.opc.packuri import PackURI as PptxPackURI
from pptx.util import Pt

from services import stego_text as st
from services.pipeline import (
    LV_CORE, LV_HIDDEN_SHEET, LV_VISIBLE, LV_XML, LV_ZW,
    LevelResult, MarkContext, Marks,
    build_marks, level_from_coded, level_from_struct,
)

# уровни для XLSX и PPTX
LEVELS = {
    'xlsx': ([LV_VISIBLE, LV_ZW], [LV_VISIBLE, LV_ZW, LV_CORE, LV_HIDDEN_SHEET]),
    'pptx': ([LV_VISIBLE, LV_ZW], [LV_VISIBLE, LV_ZW, LV_CORE, LV_XML]),
}

def levels_for(ext: str, strong: bool) -> list[str]:
    standard, strong_levels = LEVELS[ext]
    return strong_levels if strong else standard

MIN_TEXT_LEN = 20
CORE_PREFIX = 'dg1:'
XLSX_BANNER = 'DocGuard: '
HIDDEN_SHEET_NAME = 'DG_META'
PPTX_SHAPE_NAME = 'DG_WM'
NS_DG = 'urn:docguard:1'
RT_CUSTOM_XML = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml'
RT_CUSTOM_XML_PROPS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXmlProps'
CT_CUSTOM_XML_PROPS = 'application/vnd.openxmlformats-officedocument.customXmlProperties+xml'

def _ext(path: str) -> str:
    return os.path.splitext(path)[1].lower().lstrip('.')

def _core_value(coded: bytes) -> str:
    return CORE_PREFIX + base64.urlsafe_b64encode(coded).decode('ascii')

def _coded_from_core(value: str | None) -> bytes | None:
    if value and value.startswith(CORE_PREFIX):
        try:
            return base64.urlsafe_b64decode(value[len(CORE_PREFIX):])
        except ValueError:
            return None
    return None

# общее: пользовательская XML-часть из zip (для PPTX)
def _read_custom_xml(path: str) -> bytes | None:
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if name.startswith('customXml/') and name.endswith('.xml') and 'Props' not in name:
                data = archive.read(name)
                if NS_DG.encode() not in data:
                    continue
                try:
                    root = etree.fromstring(data)
                    return base64.b64decode((root.text or '').strip())
                except (etree.XMLSyntaxError, ValueError):
                    return None
    return None


# === XLSX ===
# все текстовые ячейки книги (без формул и без нашего скрытого листа)
def _xlsx_cells(workbook):
    cells = []
    for sheet in workbook.worksheets:
        if sheet.title == HIDDEN_SHEET_NAME:
            continue
        for row in sheet.iter_rows():
            for cell in row:
                if cell.data_type == 's' and isinstance(cell.value, str) and not cell.value.startswith('='):
                    cells.append(cell)
    return cells

def _xlsx_embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    workbook = load_workbook(input_path)
    if HIDDEN_SHEET_NAME in workbook.sheetnames:
        del workbook[HIDDEN_SHEET_NAME]

    cells = _xlsx_cells(workbook)
    content_hash = st.canonical_hash([c.value for c in cells])
    marks = build_marks(ctx, content_hash)

    # скрытая метка в текстовых ячейках
    block = st.bytes_to_zw(marks.coded)
    for cell in cells:
        if len(st.strip_zw(cell.value).strip()) >= MIN_TEXT_LEN:
            cell.value = st.insert_block(cell.value, block)

    # видимый знак: верхний и нижний колонтитулы печатной страницы
    banner = XLSX_BANNER + ' '.join(ctx.visible_text.split())
    for sheet in workbook.worksheets:
        if sheet.title == HIDDEN_SHEET_NAME:
            continue
        for part in (sheet.oddHeader.center, sheet.oddFooter.center):
            part.text = banner
            part.size = 14
            part.font = 'Times New Roman,Bold'

    workbook.properties.identifier = ''
    if ctx.strong:
        workbook.properties.identifier = _core_value(marks.coded)
        sheet = workbook.create_sheet(HIDDEN_SHEET_NAME)
        sheet['A1'] = base64.b64encode(marks.struct).decode('ascii')
        sheet.sheet_state = 'veryHidden'

    workbook.save(output_path)
    return marks

def _xlsx_extract(path: str) -> tuple[list[LevelResult], bytes]:
    workbook = load_workbook(path)
    cells = _xlsx_cells(workbook)
    content_hash = st.canonical_hash([c.value for c in cells])

    visible_text = None
    for sheet in workbook.worksheets:
        text = sheet.oddHeader.center.text or ''
        if text.startswith(XLSX_BANNER):
            visible_text = text[len(XLSX_BANNER):]
            break
    visible = LevelResult(LV_VISIBLE, visible_text is not None, note=visible_text or '')

    payload = st.extract_payload([c.value for c in cells])
    zero_width = LevelResult(LV_ZW, payload is not None, payload)

    core = level_from_coded(LV_CORE, _coded_from_core(workbook.properties.identifier))

    blob = None
    if HIDDEN_SHEET_NAME in workbook.sheetnames:
        raw = workbook[HIDDEN_SHEET_NAME]['A1'].value
        try:
            blob = base64.b64decode(raw) if raw else None
        except ValueError:
            blob = None
    hidden = level_from_struct(LV_HIDDEN_SHEET, blob)
    return [visible, zero_width, core, hidden], content_hash


# === PPTX ===
def _pptx_frames(shapes):
    for shape in shapes:
        if shape.name == PPTX_SHAPE_NAME:
            continue
        if shape.shape_type == 6:                       # группа фигур
            yield from _pptx_frames(shape.shapes)
            continue
        if shape.has_text_frame:
            yield shape.text_frame
        if getattr(shape, 'has_table', False) and shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    yield cell.text_frame

def _pptx_paragraphs(presentation):
    result = []
    for slide in presentation.slides:
        for frame in _pptx_frames(slide.shapes):
            result.extend(frame.paragraphs)
    return result

def _pptx_add_visible(presentation, text: str) -> None:
    for slide in presentation.slides:
        for shape in list(slide.shapes):
            if shape.name == PPTX_SHAPE_NAME:
                shape._element.getparent().remove(shape._element)
        width, height = presentation.slide_width, presentation.slide_height
        box = slide.shapes.add_textbox(int(width * 0.05), int(height * 0.35), int(width * 0.9), int(height * 0.3))
        box.name = PPTX_SHAPE_NAME
        box.rotation = -25
        frame = box.text_frame
        frame.word_wrap = True
        run = frame.paragraphs[0].add_run()
        run.text = text
        run.font.size = Pt(54)
        run.font.bold = True
        run.font.color.rgb = RGBColor(190, 190, 190)
        # полупрозрачность
        color = run._r.rPr.find('.//{http://schemas.openxmlformats.org/drawingml/2006/main}srgbClr')
        if color is not None:
            alpha = etree.SubElement(color, '{http://schemas.openxmlformats.org/drawingml/2006/main}alpha')
            alpha.set('val', '50000')
        # отправляем подложку на задний план
        tree = slide.shapes._spTree
        tree.remove(box._element)
        tree.insert(2, box._element)

def _pptx_drop_old_custom_xml(presentation) -> None:
    for rel_id, rel in list(presentation.part.rels.items()):
        if rel.reltype == RT_CUSTOM_XML and not rel.is_external:
            if NS_DG.encode() in rel.target_part.blob:
                presentation.part.drop_rel(rel_id)

def _pptx_add_custom_xml(presentation, struct_blob: bytes) -> None:
    package = presentation.part.package
    body = base64.b64encode(struct_blob).decode('ascii')
    item_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<dg:mark xmlns:dg="{NS_DG}">{body}</dg:mark>'
    )
    props_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<ds:datastoreItem ds:itemID="{6B1F1F6E-0D4A-4C55-9E55-3C1D5A7E0D62}" '
        'xmlns:ds="http://schemas.openxmlformats.org/officeDocument/2006/customXml">'
        '<ds:schemaRefs><ds:schemaRef ds:uri="' + NS_DG + '"/></ds:schemaRefs>'
        '</ds:datastoreItem>'
    )
    item = PptxPart(PptxPackURI('/customXml/dgitem1.xml'), 'application/xml', package, item_xml.encode('utf-8'))
    props = PptxPart(PptxPackURI('/customXml/dgitemProps1.xml'), CT_CUSTOM_XML_PROPS, package,
                     props_xml.encode('utf-8'))
    item.relate_to(props, RT_CUSTOM_XML_PROPS)
    presentation.part.relate_to(item, RT_CUSTOM_XML)

def _pptx_embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    presentation = Presentation(input_path)
    paragraphs = _pptx_paragraphs(presentation)
    texts = [p.text for p in paragraphs]
    content_hash = st.canonical_hash(texts)
    marks = build_marks(ctx, content_hash)

    block = st.bytes_to_zw(marks.coded)
    for paragraph, text in zip(paragraphs, texts):
        if len(st.strip_zw(text).strip()) < MIN_TEXT_LEN:
            continue
        for run in paragraph.runs:
            if run.text.strip():
                run.text = st.insert_block(run.text, block)
                break

    _pptx_add_visible(presentation, ' '.join(ctx.visible_text.split()))

    _pptx_drop_old_custom_xml(presentation)
    presentation.core_properties.identifier = ''
    if ctx.strong:
        presentation.core_properties.identifier = _core_value(marks.coded)
        _pptx_add_custom_xml(presentation, marks.struct)

    presentation.save(output_path)
    return marks

def _pptx_extract(path: str) -> tuple[list[LevelResult], bytes]:
    presentation = Presentation(path)
    texts = [p.text for p in _pptx_paragraphs(presentation)]
    content_hash = st.canonical_hash(texts)

    visible_text = None
    for slide in presentation.slides:
        for shape in slide.shapes:
            if shape.name == PPTX_SHAPE_NAME and shape.has_text_frame:
                visible_text = shape.text_frame.text
                break
        if visible_text is not None:
            break
    visible = LevelResult(LV_VISIBLE, visible_text is not None, note=visible_text or '')

    payload = st.extract_payload(texts)
    zero_width = LevelResult(LV_ZW, payload is not None, payload)

    core = level_from_coded(LV_CORE, _coded_from_core(presentation.core_properties.identifier))
    custom = level_from_struct(LV_XML, _read_custom_xml(path))
    return [visible, zero_width, core, custom], content_hash


# === общий вход ===
def embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    ext = _ext(output_path)
    if ext == 'xlsx':
        return _xlsx_embed(input_path, output_path, ctx)
    if ext == 'pptx':
        return _pptx_embed(input_path, output_path, ctx)
    raise ValueError(f'неподдерживаемый формат: {ext}')

def extract(path: str) -> tuple[list[LevelResult], bytes]:
    ext = _ext(path)
    if ext == 'xlsx':
        return _xlsx_extract(path)
    if ext == 'pptx':
        return _pptx_extract(path)
    raise ValueError(f'неподдерживаемый формат: {ext}')
