import os
from PIL import ImageFont

# папка fonts/ рядом с проектом: сюда можно положить свой TTF-шрифт с кириллицей
_PROJECT_FONTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'fonts')

_CANDIDATES = [
    os.path.join(_PROJECT_FONTS, 'font.ttf'),
    'C:/Windows/Fonts/times.ttf',
    'C:/Windows/Fonts/Times New Roman.ttf',
    'C:/Windows/Fonts/arial.ttf',
    '/System/Library/Fonts/Supplemental/Times New Roman.ttf',
    '/Library/Fonts/Arial.ttf',
    '/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
]

_font_path_cache: str | None = None
_font_path_checked = False
_pdf_font_name: str | None = None
_pil_cache: dict = {}

# путь к первому найденному шрифту с кириллицей
def font_path() -> str | None:
    global _font_path_cache, _font_path_checked
    if not _font_path_checked:
        _font_path_checked = True
        for path in _CANDIDATES:
            if os.path.exists(path):
                _font_path_cache = path
                break
    return _font_path_cache

# имя шрифта для reportlab (регистрируется один раз); запасной вариант — Helvetica
def pdf_font_name() -> str:
    global _pdf_font_name
    if _pdf_font_name is not None:
        return _pdf_font_name
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    path = font_path()
    if path:
        try:
            pdfmetrics.registerFont(TTFont('DGFont', path))
            _pdf_font_name = 'DGFont'
            return _pdf_font_name
        except Exception:
            pass
    _pdf_font_name = 'Helvetica'
    return _pdf_font_name

# шрифт для Pillow
def pil_font(size: int):
    if size in _pil_cache:
        return _pil_cache[size]
    font = None
    path = font_path()
    if path:
        try:
            font = ImageFont.truetype(path, size)
        except Exception:
            font = None
    if font is None:
        try:
            font = ImageFont.load_default(size=size)
        except TypeError:
            font = ImageFont.load_default()
    _pil_cache[size] = font
    return font
