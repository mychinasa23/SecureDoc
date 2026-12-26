from services import stego_text as st
from services.pipeline import (
    LV_VISIBLE, LV_ZW, LV_ZW_STRUCT,
    LevelResult, MarkContext, Marks,
    build_marks, level_from_struct,
)

LEVELS_STANDARD = [LV_VISIBLE, LV_ZW]
LEVELS_STRONG = [LV_VISIBLE, LV_ZW, LV_ZW_STRUCT]

# строки-заголовки видимого знака
BANNER_PREFIX = '[DocGuard] '
# ограничитель служебной строки из невидимых символов
STRUCT_MARK = '\u2060'

# чтение текста: сначала UTF-8, затем Windows-1251
def _read(path: str) -> str:
    with open(path, 'rb') as f:
        data = f.read()
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('cp1251')

# служебная строка: заголовок знака или скрытый блок
def _is_service_line(line: str) -> bool:
    if line.startswith(BANNER_PREFIX):
        return True
    return STRUCT_MARK in line and st.strip_zw(line) == ''

# служебный блок -> строка из невидимых символов
def _struct_line(blob: bytes) -> str:
    return STRUCT_MARK + st.bytes_to_zw(blob)[1:-1] + STRUCT_MARK

def _struct_from_line(line: str) -> bytes | None:
    body = line.strip(STRUCT_MARK)
    return st.zw_to_bytes(body)

# нанесение меток на текстовый файл
def embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    text = _read(input_path)
    # исходные строки без прежних меток
    lines = [st.strip_zw(line) for line in text.splitlines() if not _is_service_line(line)]
    content_hash = st.canonical_hash(lines)
    marks = build_marks(ctx, content_hash)

    marked, _ = st.embed_in_paragraphs(lines, marks.coded)
    visible = ' '.join(ctx.visible_text.split())
    banner = BANNER_PREFIX + visible

    result = [banner, ''] + marked + ['', banner]
    if ctx.strong:
        result.append(_struct_line(marks.struct))

    with open(output_path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('\n'.join(result) + '\n')
    return marks

# извлечение меток: возвращает (результаты по уровням, хэш содержимого)
def extract(path: str) -> tuple[list[LevelResult], bytes]:
    lines = _read(path).splitlines()
    content = [line for line in lines if not _is_service_line(line)]
    content_hash = st.canonical_hash(content)

    banners = [line for line in lines if line.startswith(BANNER_PREFIX)]
    visible = LevelResult(
        LV_VISIBLE,
        bool(banners),
        note=banners[0][len(BANNER_PREFIX):] if banners else '',
    )

    payload = st.extract_payload(content)
    zw = LevelResult(LV_ZW, payload is not None, payload)

    struct_blob = None
    for line in lines:
        if STRUCT_MARK in line and st.strip_zw(line) == '':
            struct_blob = _struct_from_line(line)
    zw_struct = level_from_struct(LV_ZW_STRUCT, struct_blob)

    return [visible, zw, zw_struct], content_hash
