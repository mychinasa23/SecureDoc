import base64
import re
import zipfile
from xml.sax.saxutils import escape

from docx import Document
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from lxml import etree

from services import stego_text as st
from services.pipeline import (
    LV_CORE, LV_VISIBLE, LV_XML, LV_ZW,
    LevelResult, MarkContext, Marks,
    build_marks, level_from_coded, level_from_struct,
)

LEVELS_STANDARD = [LV_VISIBLE, LV_ZW]
LEVELS_STRONG = [LV_VISIBLE, LV_ZW, LV_CORE, LV_XML]

# минимальная длина абзаца, в который прячется метка
MIN_PARAGRAPH_LEN = 20

# пространства имён и типы связей
NS_DG = 'urn:docguard:1'
NS_VML = 'urn:schemas-microsoft-com:vml'
NS_OFFICE = 'urn:schemas-microsoft-com:office:office'
NS_WORD10 = 'urn:schemas-microsoft-com:office:word'
NS_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
RT_CUSTOM_XML = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml'
RT_CUSTOM_XML_PROPS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXmlProps'
CT_CUSTOM_XML_PROPS = 'application/vnd.openxmlformats-officedocument.customXmlProperties+xml'

# метка в свойстве «идентификатор» документа
CORE_PREFIX = 'dg1:'
WATERMARK_ID_PREFIX = 'DG_WM_'

# регулярное выражение блока метки нулевой ширины
_BLOCK_RE = re.compile(st.ZW_MARK + '([' + st.ZW0 + st.ZW1 + ']+)' + st.ZW_MARK)

# обход абзацев
# все абзацы тела документа в порядке следования, включая таблицы
def _iter_paragraphs(parent_element, parent):
    for child in parent_element.iterchildren():
        if child.tag == qn('w:p'):
            yield Paragraph(child, parent)
        elif child.tag == qn('w:tbl'):
            for row in child.findall(qn('w:tr')):
                for cell in row.findall(qn('w:tc')):
                    yield from _iter_paragraphs(cell, parent)


# уровень 1: видимый знак (VML-подложка в колонтитулах)
_SHAPETYPE = (
    '<v:shapetype id="_x0000_t136" coordsize="21600,21600" o:spt="136" adj="10800" '
    'path="m@7,l@8,m@5,21600l@6,21600e">'
    '<v:formulas>'
    '<v:f eqn="sum #0 0 10800"/><v:f eqn="prod #0 2 1"/><v:f eqn="sum 21600 0 @1"/>'
    '<v:f eqn="sum 0 0 @2"/><v:f eqn="sum 21600 0 @3"/><v:f eqn="if @0 @3 0"/>'
    '<v:f eqn="if @0 21600 @1"/><v:f eqn="if @0 0 @2"/><v:f eqn="if @0 @4 21600"/>'
    '<v:f eqn="mid @5 @6"/><v:f eqn="mid @8 @5"/><v:f eqn="mid @7 @8"/>'
    '<v:f eqn="mid @6 @7"/><v:f eqn="sum @6 0 @5"/>'
    '</v:formulas>'
    '<v:path textpathok="t" o:connecttype="custom" o:connectlocs="@9,0;@10,10800;@11,21600;@12,10800" '
    'o:connectangles="270,180,90,0"/>'
    '<v:textpath on="t" fitshape="t"/>'
    '<v:handles><v:h position="#0,bottomRight" xrange="6629,14971"/></v:handles>'
    '<o:lock v:ext="edit" text="t" shapetype="t"/>'
    '</v:shapetype>'
)

# готовый элемент w:r с подложкой
def _watermark_run(text: str, number: int):
    width = 468
    height = max(40, min(150, int(width / max(len(text), 1) * 1.9)))
    safe_text = escape(text, {'"': '&quot;'})
    xml = (
        f'<w:r xmlns:w="{NS_W}" xmlns:v="{NS_VML}" xmlns:o="{NS_OFFICE}" xmlns:w10="{NS_WORD10}">'
        '<w:rPr><w:noProof/></w:rPr><w:pict>'
        + _SHAPETYPE +
        f'<v:shape id="{WATERMARK_ID_PREFIX}{number}" o:spid="_x0000_s{2048 + number}" type="#_x0000_t136" '
        f'style="position:absolute;margin-left:0;margin-top:0;width:{width}pt;height:{height}pt;'
        'rotation:315;z-index:-251658752;mso-position-horizontal:center;'
        'mso-position-horizontal-relative:margin;mso-position-vertical:center;'
        'mso-position-vertical-relative:margin" o:allowincell="f" fillcolor="silver" stroked="f">'
        '<v:fill opacity=".5"/>'
        f'<v:textpath style="font-family:&quot;Times New Roman&quot;;font-size:1pt" string="{safe_text}"/>'
        '<w10:wrap anchorx="margin" anchory="margin"/>'
        '</v:shape></w:pict></w:r>'
    )
    return parse_xml(xml)

# все колонтитулы документа, в которых нужно разместить знак
def _header_footer_parts(doc):
    result = []
    for index, section in enumerate(doc.sections):
        candidates = [section.header, section.footer]
        if section.different_first_page_header_footer:
            candidates += [section.first_page_header, section.first_page_footer]
        if doc.settings.odd_and_even_pages_header_footer:
            candidates += [section.even_page_header, section.even_page_footer]
        for item in candidates:
            if item.is_linked_to_previous:
                if index > 0:
                    continue          # наследуется от предыдущего раздела
                item.is_linked_to_previous = False   # создаём собственный колонтитул
            result.append(item)
    return result

# удаление прежних подложек DocGuard
def _remove_old_watermarks(doc) -> None:
    for item in _header_footer_parts(doc):
        root = item._element
        for shape in list(root.iter('{%s}shape' % NS_VML)):
            if (shape.get('id') or '').startswith(WATERMARK_ID_PREFIX):
                run = shape.getparent().getparent()   # w:r -> w:pict -> v:shape
                if run.tag == qn('w:r') and run.getparent() is not None:
                    run.getparent().remove(run)

def _add_visible(doc, text: str) -> None:
    number = 1
    for item in _header_footer_parts(doc):
        paragraphs = item.paragraphs
        paragraph = paragraphs[0] if paragraphs else item.add_paragraph()
        paragraph._p.append(_watermark_run(text, number))
        number += 1


# уровень 2: метка нулевой ширины в тексте
# вставка блока в первый непустой текстовый элемент абзаца (рисунки и поля не затрагиваются)
def _insert_zw(paragraph, block: str) -> bool:
    runs = paragraph.runs
    for run in runs:                      # убираем старые блоки
        for t in run._r.findall(qn('w:t')):
            if t.text:
                t.text = _BLOCK_RE.sub('', t.text)
    for run in runs:
        for t in run._r.findall(qn('w:t')):
            if t.text and t.text.strip():
                match = re.search(r'\S+', t.text)
                t.text = t.text[:match.end()] + block + t.text[match.end():]
                t.set(qn('xml:space'), 'preserve')
                return True
    return False

# уровни 3–4: свойства документа и XML-часть
def _drop_old_custom_xml(doc) -> None:
    for rel_id, rel in list(doc.part.rels.items()):
        if rel.reltype == RT_CUSTOM_XML and not rel.is_external:
            if NS_DG.encode() in rel.target_part.blob:
                doc.part.drop_rel(rel_id)

def _add_custom_xml(doc, struct_blob: bytes) -> None:
    package = doc.part.package
    body = base64.b64encode(struct_blob).decode('ascii')
    item_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<dg:mark xmlns:dg="{NS_DG}">{body}</dg:mark>'
    )
    props_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<ds:datastoreItem ds:itemID="{6B1F1F6E-0D4A-4C55-9E55-3C1D5A7E0D61}" '
        'xmlns:ds="http://schemas.openxmlformats.org/officeDocument/2006/customXml">'
        '<ds:schemaRefs><ds:schemaRef ds:uri="' + NS_DG + '"/></ds:schemaRefs>'
        '</ds:datastoreItem>'
    )
    item = Part(PackURI('/customXml/dgitem1.xml'), 'application/xml', item_xml.encode('utf-8'), package)
    props = Part(PackURI('/customXml/dgitemProps1.xml'), CT_CUSTOM_XML_PROPS, props_xml.encode('utf-8'), package)
    item.relate_to(props, RT_CUSTOM_XML_PROPS)
    doc.part.relate_to(item, RT_CUSTOM_XML)

# нанесение
def embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    doc = Document(input_path)
    paragraphs = list(_iter_paragraphs(doc.element.body, doc))
    texts = [p.text for p in paragraphs]
    content_hash = st.canonical_hash(texts)
    marks = build_marks(ctx, content_hash)

    # уровень 1: видимая подложка в колонтитулах
    _remove_old_watermarks(doc)
    _add_visible(doc, ctx.visible_text)

    # уровень 2: метка нулевой ширины в абзацах
    block = st.bytes_to_zw(marks.coded)
    for paragraph, text in zip(paragraphs, texts):
        if len(st.strip_zw(text).strip()) >= MIN_PARAGRAPH_LEN:
            _insert_zw(paragraph, block)

    # уровни 3–4 (усиленный режим)
    _drop_old_custom_xml(doc)
    if (doc.core_properties.identifier or '').startswith(CORE_PREFIX):
        doc.core_properties.identifier = ''
    if ctx.strong:
        doc.core_properties.identifier = CORE_PREFIX + base64.urlsafe_b64encode(marks.coded).decode('ascii')
        _add_custom_xml(doc, marks.struct)

    doc.save(output_path)
    return marks


# извлечение
# видимый знак: ищем подложки DocGuard во всех колонтитулах
def _read_visible(path: str) -> LevelResult:
    texts = []
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if re.fullmatch(r'word/(header|footer)\d*\.xml', name):
                try:
                    root = etree.fromstring(archive.read(name))
                except etree.XMLSyntaxError:
                    continue
                for shape in root.iter('{%s}shape' % NS_VML):
                    if (shape.get('id') or '').startswith(WATERMARK_ID_PREFIX):
                        textpath = shape.find('{%s}textpath' % NS_VML)
                        if textpath is not None:
                            texts.append(textpath.get('string') or '')
    return LevelResult(LV_VISIBLE, bool(texts), note=texts[0] if texts else '')

# служебный блок из пользовательской XML-части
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

def extract(path: str) -> tuple[list[LevelResult], bytes]:
    doc = Document(path)
    texts = [p.text for p in _iter_paragraphs(doc.element.body, doc)]
    content_hash = st.canonical_hash(texts)

    visible = _read_visible(path)

    payload = st.extract_payload(texts)
    zero_width = LevelResult(LV_ZW, payload is not None, payload)

    identifier = doc.core_properties.identifier or ''
    coded = None
    if identifier.startswith(CORE_PREFIX):
        try:
            coded = base64.urlsafe_b64decode(identifier[len(CORE_PREFIX):])
        except ValueError:
            coded = None
    core = level_from_coded(LV_CORE, coded)

    custom = level_from_struct(LV_XML, _read_custom_xml(path))
    return [visible, zero_width, core, custom], content_hash
