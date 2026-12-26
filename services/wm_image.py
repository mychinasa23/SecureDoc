import base64
import hashlib
import io
import math
import os
import struct
import zlib

import numpy as np
from PIL import Image, ImageDraw

from config import master_key
from crypto.ecc import NSYM
from crypto.payload import RAW_LEN
from crypto.signing import derive_key, hmac_tag
from services.fonts import pil_font
from services.pipeline import (
    LV_META, LV_PIXELS, LV_TRAILER,
    LevelResult, MarkContext, Marks,
    build_marks, level_from_coded, level_from_struct,
)

# уровни: у PNG и JPEG одинаковые
# (видимый знак на изображении автоматически не распознаётся, поэтому в список не входит)
LEVELS_STANDARD = [LV_PIXELS, LV_META]
LEVELS_STRONG = [LV_PIXELS, LV_META, LV_TRAILER]

def levels_for(ext: str, strong: bool) -> list[str]:
    return LEVELS_STRONG if strong else LEVELS_STANDARD

# размер метки с кодом Рида–Соломона и её длина в битах
CODED_LEN = RAW_LEN + NSYM
CODED_BITS = CODED_LEN * 8

# параметры встраивания в пиксели (QIM по коэффициенту ДКП блока 8x8)
BLOCK = 8
COEF_U, COEF_V = 2, 3       # какой коэффициент блока используется
DELTA = 28.0                # шаг квантования: больше — устойчивее, но заметнее
MAX_REPEAT = 40             # сколько раз повторяется вся метка
_pos_key = derive_key(master_key, b'pixel-positions')

# служебные теги
PNG_SIG = b'\x89PNG\r\n\x1a\n'
PNG_CHUNK = b'dgWm'
META_TAG = b'DG1'
JPEG_APP15 = 0xEF
JPEG_TAG = b'DGWM\x00'
TRAILER_TAG = b'DGTR1'

def _dct_matrix(n: int = 8) -> np.ndarray:
    d = np.zeros((n, n))
    for k in range(n):
        for i in range(n):
            d[k, i] = math.cos(math.pi * (2 * i + 1) * k / (2 * n))
    d *= math.sqrt(2.0 / n)
    d[0, :] /= math.sqrt(2)
    return d

_DCT = _dct_matrix(BLOCK)
_BASIS = np.outer(_DCT[COEF_U], _DCT[COEF_V])      # базисная функция выбранного коэффициента
_LUMA = np.array([0.299, 0.587, 0.114])


# хэш "содержимого" изображения: размеры (пиксели меняются самой меткой)
def _content_hash(width: int, height: int) -> bytes:
    return hashlib.sha256(f'image:{width}x{height}'.encode()).digest()


# уровень: видимый знак (плитка из повёрнутых надписей)
def _watermark_layer(width: int, height: int, text: str) -> Image.Image:
    font_size = max(18, min(width, height) // 15)
    font = pil_font(font_size)
    probe = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    bbox = probe.textbbox((0, 0), text, font=font)
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]

    pad = 4
    cell = Image.new('RGBA', (text_w + 2 * pad + 2, text_h + 2 * pad + 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(cell)
    draw.text((pad - bbox[0] + 1, pad - bbox[1] + 1), text, font=font, fill=(0, 0, 0, 50))
    draw.text((pad - bbox[0], pad - bbox[1]), text, font=font, fill=(128, 128, 128, 102))

    angle = 30
    rotated = cell.rotate(angle, expand=True, resample=Image.BICUBIC)
    rw, rh = rotated.size

    step_x = cell.width + font_size * 2
    step_y = cell.height + font_size * 2
    theta = math.radians(angle)
    ux = (step_x * math.cos(theta), -step_x * math.sin(theta))
    uy = (step_y * math.sin(theta), step_y * math.cos(theta))

    layer = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    cx, cy = width / 2, height / 2
    span = int(math.hypot(width, height) / min(step_x, step_y)) + 2
    for i in range(-span, span + 1):
        for j in range(-span, span + 1):
            x = cx + i * ux[0] + j * uy[0] - rw / 2
            y = cy + i * ux[1] + j * uy[1] - rh / 2
            if -rw < x < width and -rh < y < height:
                layer.paste(rotated, (int(x), int(y)), rotated)
    return layer

# уровень: метка в пикселях
# сколько повторов метки помещается в изображение (0 — изображение слишком маленькое)
def _repeats(height: int, width: int) -> int:
    blocks = (height // BLOCK) * (width // BLOCK)
    repeats = min(MAX_REPEAT, blocks // CODED_BITS)
    return repeats if repeats >= 3 else 0

# какие блоки используются: выбор зависит от секретного ключа и размеров
def _block_indices(height: int, width: int, count: int) -> np.ndarray:
    blocks = (height // BLOCK) * (width // BLOCK)
    seed = int.from_bytes(hmac_tag(_pos_key, f'{width}x{height}'.encode())[:8], 'big')
    rng = np.random.default_rng(seed)
    return rng.choice(blocks, size=count, replace=False)

def _qim(value: float, bit: int) -> float:
    offset = bit * DELTA / 2
    return DELTA * round((value - offset) / DELTA) + offset

def _embed_pixels(rgb: np.ndarray, coded: bytes) -> np.ndarray | None:
    height, width, _ = rgb.shape
    repeats = _repeats(height, width)
    if repeats == 0:
        return None
    bits = np.unpackbits(np.frombuffer(coded, dtype=np.uint8))
    bits = np.tile(bits, repeats)
    indices = _block_indices(height, width, len(bits))
    blocks_per_row = width // BLOCK

    out = rgb.copy()
    for index, bit in zip(indices, bits):
        row, col = divmod(int(index), blocks_per_row)
        y0, x0 = row * BLOCK, col * BLOCK
        block = rgb[y0:y0 + BLOCK, x0:x0 + BLOCK, :].astype(np.float64)
        coefficient = float((block @ _LUMA * _BASIS).sum())
        delta = _qim(coefficient, int(bit)) - coefficient
        changed = block + delta * _BASIS[:, :, None]       # одинаковая добавка к R, G, B
        out[y0:y0 + BLOCK, x0:x0 + BLOCK, :] = np.clip(np.rint(changed), 0, 255).astype(np.uint8)
    return out

def _extract_pixels(rgb: np.ndarray) -> bytes | None:
    height, width, _ = rgb.shape
    repeats = _repeats(height, width)
    if repeats == 0:
        return None
    indices = _block_indices(height, width, repeats * CODED_BITS)
    blocks_per_row = width // BLOCK

    votes = np.zeros(len(indices), dtype=np.uint8)
    for k, index in enumerate(indices):
        row, col = divmod(int(index), blocks_per_row)
        y0, x0 = row * BLOCK, col * BLOCK
        block = rgb[y0:y0 + BLOCK, x0:x0 + BLOCK, :].astype(np.float64)
        coefficient = float((block @ _LUMA * _BASIS).sum())
        d0 = abs(coefficient - _qim(coefficient, 0))
        d1 = abs(coefficient - _qim(coefficient, 1))
        votes[k] = 1 if d1 < d0 else 0
    bits = (votes.reshape(repeats, CODED_BITS).mean(axis=0) > 0.5).astype(np.uint8)
    return np.packbits(bits).tobytes()


# служебные блоки PNG
def _png_make_chunk(chunk_type: bytes, data: bytes) -> bytes:
    return (struct.pack('>I', len(data)) + chunk_type + data
            + struct.pack('>I', zlib.crc32(chunk_type + data) & 0xFFFFFFFF))

# список блоков PNG: (тип, данные, начало, конец)
def _png_chunks(data: bytes) -> list[tuple[bytes, bytes, int, int]]:
    chunks = []
    pos = len(PNG_SIG)
    while pos + 8 <= len(data):
        length = struct.unpack('>I', data[pos:pos + 4])[0]
        chunk_type = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            break
        chunks.append((chunk_type, data[pos + 8:pos + 8 + length], pos, end))
        pos = end
        if chunk_type == b'IEND':
            break
    return chunks

def _png_insert(data: bytes, chunk_type: bytes, payload: bytes) -> bytes:
    for kind, _, start, _ in _png_chunks(data):
        if kind == b'IEND':
            return data[:start] + _png_make_chunk(chunk_type, payload) + data[start:]
    return data

# служебные блоки JPEG
def _jpeg_segments(data: bytes) -> list[tuple[int, bytes, int, int]]:
    segments = []
    pos = 2
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xDA:          # начало данных изображения
            break
        if marker == 0xD8 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            pos += 2
            continue
        length = struct.unpack('>H', data[pos + 2:pos + 4])[0]
        end = pos + 2 + length
        segments.append((marker, data[pos + 4:end], pos, end))
        pos = end
    return segments

def _jpeg_segment(marker: int, payload: bytes) -> bytes:
    return b'\xff' + bytes([marker]) + struct.pack('>H', len(payload) + 2) + payload

def _jpeg_insert(data: bytes, coded: bytes) -> bytes:
    # вставляем после JFIF/Exif в начале файла
    pos = 2
    for marker, _, start, end in _jpeg_segments(data):
        if marker in (0xE0, 0xE1) and start == pos:
            pos = end
        else:
            break
    comment = b'dg1:' + base64.urlsafe_b64encode(coded)
    extra = _jpeg_segment(JPEG_APP15, JPEG_TAG + coded) + _jpeg_segment(0xFE, comment)
    return data[:pos] + extra + data[pos:]

# нанесение
def _trailer(struct_blob: bytes) -> bytes:
    return TRAILER_TAG + struct.pack('>I', len(struct_blob)) + struct_blob

def embed(input_path: str, output_path: str, ctx: MarkContext) -> Marks:
    ext = os.path.splitext(output_path)[1].lower().lstrip('.')
    image = Image.open(input_path)
    image.load()
    exif = image.info.get('exif')

    has_alpha = ext == 'png' and (
        image.mode in ('RGBA', 'LA') or (image.mode == 'P' and 'transparency' in image.info)
    )
    base = image.convert('RGBA' if has_alpha else 'RGB')
    width, height = base.size
    marks = build_marks(ctx, _content_hash(width, height))

    # видимый знак
    layer = _watermark_layer(width, height, ctx.visible_text)
    if has_alpha:
        base = Image.alpha_composite(base, layer)
    else:
        base.paste(layer, (0, 0), layer)

    # метка в пикселях
    pixels = np.array(base)
    embedded = _embed_pixels(pixels[:, :, :3], marks.coded)
    if embedded is not None:
        pixels[:, :, :3] = embedded
    result = Image.fromarray(pixels)

    buffer = io.BytesIO()
    if ext == 'png':
        result.save(buffer, 'PNG', compress_level=6)
        data = _png_insert(buffer.getvalue(), PNG_CHUNK, META_TAG + marks.coded)
    else:
        options = {'quality': 95, 'subsampling': 0}
        if exif:
            options['exif'] = exif
        result.save(buffer, 'JPEG', **options)
        data = _jpeg_insert(buffer.getvalue(), marks.coded)

    if ctx.strong:
        data += _trailer(marks.struct)

    with open(output_path, 'wb') as f:
        f.write(data)
    return marks


# извлечение
def _read_meta(data: bytes) -> bytes | None:
    if data.startswith(PNG_SIG):
        for kind, payload, _, _ in _png_chunks(data):
            if kind == PNG_CHUNK and payload.startswith(META_TAG):
                return payload[len(META_TAG):]
    elif data.startswith(b'\xff\xd8'):
        for marker, payload, _, _ in _jpeg_segments(data):
            if marker == JPEG_APP15 and payload.startswith(JPEG_TAG):
                return payload[len(JPEG_TAG):]
            if marker == 0xFE and payload.startswith(b'dg1:'):
                try:
                    return base64.urlsafe_b64decode(payload[4:])
                except ValueError:
                    continue
    return None

def _read_trailer(data: bytes) -> bytes | None:
    pos = data.rfind(TRAILER_TAG)
    if pos < 0:
        return None
    start = pos + len(TRAILER_TAG)
    if start + 4 > len(data):
        return None
    length = struct.unpack('>I', data[start:start + 4])[0]
    blob = data[start + 4:start + 4 + length]
    return blob if len(blob) == length else None

def extract(path: str) -> tuple[list[LevelResult], bytes]:
    with open(path, 'rb') as f:
        data = f.read()
    image = Image.open(io.BytesIO(data))
    image.load()
    width, height = image.size
    rgb = np.array(image.convert('RGB'))

    pixel_coded = _extract_pixels(rgb)
    pixels = level_from_coded(LV_PIXELS, pixel_coded)
    if pixel_coded is None:
        pixels.note = 'изображение слишком маленькое для скрытой метки'

    meta = level_from_coded(LV_META, _read_meta(data))
    trailer = level_from_struct(LV_TRAILER, _read_trailer(data))
    return [pixels, meta, trailer], _content_hash(width, height)
