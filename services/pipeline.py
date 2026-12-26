import base64
import importlib
import json
from dataclasses import dataclass, field
from crypto import payload as pl
from crypto import signing

# префикс сообщения, которое подписывается Ed25519
SIG_PREFIX = b'DG1'

# названия уровней (внутренние имена)
LV_VISIBLE = 'visible'
LV_ZW = 'zero_width'
LV_ZW_STRUCT = 'zw_struct'
LV_CORE = 'core_props'
LV_XML = 'custom_xml'
LV_PIXELS = 'pixels'
LV_META = 'meta'
LV_TRAILER = 'trailer'
LV_PDF_TEXT = 'pdf_text'
LV_ATTACH = 'attachment'
LV_HIDDEN_SHEET = 'hidden_sheet'

LEVEL_TITLES = {
    LV_VISIBLE: 'Видимый знак',
    LV_ZW: 'Скрытая метка в тексте (нулевая ширина)',
    LV_ZW_STRUCT: 'Скрытый служебный блок в конце файла',
    LV_CORE: 'Свойства документа',
    LV_XML: 'Пользовательская XML-часть с подписью',
    LV_PIXELS: 'Скрытая метка в пикселях изображения',
    LV_META: 'Метаданные файла',
    LV_TRAILER: 'Служебный блок с подписью в конце файла',
    LV_PDF_TEXT: 'Невидимый текст на страницах PDF',
    LV_ATTACH: 'Вложенный файл с подписью',
    LV_HIDDEN_SHEET: 'Скрытый лист с подписью',
}

# итоговые выводы проверки
VERDICT_TEXT = {
    'intact': 'Метка цела, документ не изменялся',
    'partial': 'Метка найдена, но часть уровней удалена',
    'modified': 'Метка найдена, но содержимое изменено или метка подделана',
    'conflict': 'Уровни содержат разные метки — вмешательство',
    'removed': 'Скрытые уровни удалены, остался только видимый знак',
    'none': 'Метки не найдены',
}

# расширения, для которых есть модуль, и имена модулей
_MODULES = {
    'pdf': 'services.wm_pdf',
    'docx': 'services.wm_docx',
    'xlsx': 'services.wm_ooxml',
    'pptx': 'services.wm_ooxml',
    'png': 'services.wm_image',
    'jpg': 'services.wm_image',
    'jpeg': 'services.wm_image',
    'txt': 'services.wm_text',
}

class UnsupportedFormat(Exception):
    pass

@dataclass
class MarkContext:
    copy_id: bytes          # идентификатор этой копии
    visible_text: str       # текст видимого знака
    owner_private: bytes    # закрытый ключ владельца (Ed25519)
    owner_public: bytes     # открытый ключ владельца
    strong: bool = False    # усиленный режим: все уровни, включая подпись в файле

@dataclass
class Marks:
    coded: bytes            # метка с кодом Рида–Соломона (33 байта)
    struct: bytes           # служебный блок (JSON): метка, подпись, открытый ключ
    signature: bytes        # подпись Ed25519
    content_hash: bytes     # хэш содержимого, к которому привязана метка

@dataclass
class LevelResult:
    name: str
    found: bool
    payload: pl.Payload | None = None
    struct: dict | None = None
    note: str = ''

@dataclass
class VerifyReport:
    fmt: str
    content_hash: bytes
    levels: list[LevelResult]
    expected: list[str]
    verdict: str = 'none'
    copy_id: str | None = None
    mac_ok: bool | None = None
    sig_ok: bool | None = None
    public_key: bytes | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def verdict_text(self) -> str:
        return VERDICT_TEXT[self.verdict]

    @property
    def found_levels(self) -> list[str]:
        return [lv.name for lv in self.levels if lv.found]

    @property
    def missing_levels(self) -> list[str]:
        found = set(self.found_levels)
        return [name for name in self.expected if name not in found]

# сборка всех меток по хэшу содержимого
def build_marks(ctx: MarkContext, content_hash: bytes) -> Marks:
    raw = pl.build_payload(ctx.copy_id, content_hash)
    coded = pl.encode_payload(raw)
    signature = signing.sign(ctx.owner_private, SIG_PREFIX + ctx.copy_id + content_hash)
    struct = json.dumps(
        {
            'v': 1,
            'copy': ctx.copy_id.hex(),
            'coded': base64.b64encode(coded).decode('ascii'),
            'sig': base64.b64encode(signature).decode('ascii'),
            'pub': base64.b64encode(ctx.owner_public).decode('ascii'),
        },
        separators=(',', ':'),
    ).encode('ascii')
    return Marks(coded=coded, struct=struct, signature=signature, content_hash=content_hash)

# разбор служебного блока; при любой ошибке возвращает None
def parse_struct(blob: bytes) -> dict | None:
    try:
        data = json.loads(blob.decode('ascii'))
        return {
            'copy_id': bytes.fromhex(data['copy']),
            'coded': base64.b64decode(data['coded']),
            'signature': base64.b64decode(data['sig']),
            'public_key': base64.b64decode(data['pub']),
        }
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        return None

# уровень, найденный по служебному блоку (используется модулями форматов)
def level_from_struct(name: str, blob: bytes | None) -> LevelResult:
    if not blob:
        return LevelResult(name, False)
    struct = parse_struct(blob)
    if struct is None:
        return LevelResult(name, False, note='блок повреждён')
    return LevelResult(name, True, pl.decode_payload(struct['coded']), struct)

# уровень, найденный по сырой метке (33 байта)
def level_from_coded(name: str, coded: bytes | None) -> LevelResult:
    if not coded:
        return LevelResult(name, False)
    payload = pl.decode_payload(coded)
    if payload is None:
        return LevelResult(name, False, note='метка повреждена')
    return LevelResult(name, True, payload)

# анализ найденных уровней и итоговый вывод
def analyze(fmt: str, levels: list[LevelResult], content_hash: bytes, expected: list[str]) -> VerifyReport:
    report = VerifyReport(fmt=fmt, content_hash=content_hash, levels=levels, expected=expected)

    visible_found = any(lv.name == LV_VISIBLE and lv.found for lv in levels)
    carriers = [lv for lv in levels if lv.name != LV_VISIBLE and lv.found]
    payloads = [lv.payload for lv in carriers if lv.payload is not None]
    struct = next((lv.struct for lv in carriers if lv.struct), None)

    # идентификаторы копий, найденные на разных уровнях
    copy_ids = {p.copy_id for p in payloads}
    if struct:
        copy_ids.add(struct['copy_id'])

    if not carriers:
        report.verdict = 'removed' if visible_found else 'none'
        if report.verdict == 'removed':
            report.notes.append('скрытые уровни не найдены — возможна попытка удаления метки')
        return report

    if len(copy_ids) != 1:
        report.verdict = 'conflict'
        report.notes.append('на разных уровнях разные идентификаторы копий')
        return report

    report.copy_id = next(iter(copy_ids)).hex()
    report.mac_ok = any(pl.verify_payload(p, content_hash) for p in payloads)

    if struct:
        report.public_key = struct['public_key']
        report.sig_ok = signing.verify(
            struct['public_key'],
            SIG_PREFIX + struct['copy_id'] + content_hash,
            struct['signature'],
        )

    if not report.mac_ok:
        report.verdict = 'modified'
        report.notes.append('HMAC метки не совпадает с содержимым документа')
    elif report.missing_levels:
        report.verdict = 'partial'
        report.notes.append('отсутствуют уровни: ' + ', '.join(report.missing_levels))
    else:
        report.verdict = 'intact'

    if report.sig_ok is False:
        report.notes.append('подпись Ed25519 не сходится с содержимым')
    return report

def _module(ext: str):
    name = _MODULES.get(ext)
    if name is None:
        raise UnsupportedFormat(ext)
    module = importlib.import_module(name)
    if not hasattr(module, 'embed') or not hasattr(module, 'extract'):
        raise UnsupportedFormat(ext)
    return module

# какие форматы уже поддерживает конвейер
def supported_extensions() -> list[str]:
    result = []
    for ext in _MODULES:
        try:
            _module(ext)
            result.append(ext)
        except UnsupportedFormat:
            continue
    return result

# нанесение всех уровней защиты; возвращает метки (для сохранения в БД и реестр)
def protect(ext: str, input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    return _module(ext).embed(input_path, output_path, ctx)

# какие уровни ожидаются у файла данного формата и режима
def expected_levels(ext: str, strong: bool) -> list[str]:
    return _levels_for(_module(ext), ext, strong)

def _levels_for(module, ext: str, strong: bool) -> list[str]:
    # модуль может поддерживать несколько форматов с разными уровнями
    if hasattr(module, 'levels_for'):
        return list(module.levels_for(ext, strong))
    return list(module.LEVELS_STRONG if strong else module.LEVELS_STANDARD)

# повторный анализ с другим списком ожидаемых уровней (например, из записи БД)
def reanalyze(report: VerifyReport, expected: list[str]) -> VerifyReport:
    return analyze(report.fmt, report.levels, report.content_hash, expected)

# проверка файла: извлечение со всех уровней и анализ
# expected — список уровней, которые должны быть (из записи БД); если None, определяется по файлу
def inspect_file(ext: str, path: str, expected: list[str] | None = None) -> VerifyReport:
    module = _module(ext)
    levels, content_hash = module.extract(path)
    if expected is None:
        has_struct = any(lv.struct for lv in levels if lv.found)
        # если не найдено ни одного скрытого уровня, режим защиты неизвестен:
        # показываем все возможные уровни, чтобы было видно, что проверялось
        nothing_found = not any(lv.found for lv in levels if lv.name != LV_VISIBLE)
        expected = _levels_for(module, ext, has_struct or nothing_found)
    return analyze(ext, levels, content_hash, expected)