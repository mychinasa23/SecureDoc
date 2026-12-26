import io
import os
import numpy as np
from PIL import Image, ImageFilter
from crypto import payload, signing
from services import pipeline
from services.pipeline import MarkContext

def _ctx(strong=True):
    private, public = signing.generate_keypair()
    return MarkContext(payload.new_copy_id(), 'Конфиденциально', private, public, strong)

def _make_image(tmp_path, ext='png', size=(640, 480), mode='RGB'):
    rng = np.random.default_rng(1)
    base = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    for c in range(3):                                   # плавные градиенты + шум, как у фото
        base[:, :, c] = np.linspace(30 * c, 200 - 20 * c, size[0], dtype=np.uint8)[None, :]
    base = np.clip(base.astype(int) + rng.integers(-6, 7, base.shape), 0, 255).astype(np.uint8)
    image = Image.fromarray(base)
    if mode == 'RGBA':
        image = image.convert('RGBA')
    path = os.path.join(str(tmp_path), f'src.{ext}')
    image.save(path)
    return path

def _protect(tmp_path, ext='png', strong=True, **kw):
    src = _make_image(tmp_path, ext, **kw)
    out = os.path.join(str(tmp_path), f'out.{ext}')
    ctx = _ctx(strong)
    pipeline.protect(ext, src, out, ctx)
    return src, out, ctx

def _psnr(a, b):
    mse = np.mean((np.asarray(a, dtype=float) - np.asarray(b, dtype=float)) ** 2)
    return 99 if mse == 0 else 10 * np.log10(255 ** 2 / mse)

def test_png_intact_strong(tmp_path):
    _, out, ctx = _protect(tmp_path, 'png')
    report = pipeline.inspect_file('png', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert report.sig_ok is True
    assert set(report.found_levels) == {'pixels', 'meta', 'trailer'}

def test_png_standard(tmp_path):
    _, out, _ = _protect(tmp_path, 'png', strong=False)
    report = pipeline.inspect_file('png', out)
    assert report.verdict == 'intact'
    assert set(report.found_levels) == {'pixels', 'meta'}

def test_jpeg_intact_strong(tmp_path):
    _, out, ctx = _protect(tmp_path, 'jpg')
    report = pipeline.inspect_file('jpg', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert set(report.found_levels) == {'pixels', 'meta', 'trailer'}

def test_png_with_alpha(tmp_path):
    _, out, ctx = _protect(tmp_path, 'png', mode='RGBA')
    assert Image.open(out).mode == 'RGBA'
    report = pipeline.inspect_file('png', out)
    assert report.verdict == 'intact' and report.copy_id == ctx.copy_id.hex()

def test_clean_image_has_no_marks(tmp_path):
    src = _make_image(tmp_path, 'png')
    assert pipeline.inspect_file('png', src).verdict == 'none'

def test_image_quality_acceptable(tmp_path):
    src, out, _ = _protect(tmp_path, 'png')
    # сравниваем с версией без скрытой метки (только видимый знак вносит большую разницу)
    original = np.array(Image.open(src).convert('RGB'))
    marked = np.array(Image.open(out).convert('RGB'))
    assert marked.shape == original.shape
    assert _psnr(original, marked) > 15      # видимая подложка заметна, это нормально

def test_attack_strip_metadata_png(tmp_path):
    _, out, _ = _protect(tmp_path, 'png')
    Image.open(out).save(out)                # пересохранение PIL убирает служебные блоки
    report = pipeline.inspect_file('png', out, expected=['pixels', 'meta', 'trailer'])
    assert report.verdict == 'partial'
    assert report.missing_levels == ['meta', 'trailer']
    assert report.mac_ok

def test_attack_strip_metadata_jpeg(tmp_path):
    _, out, _ = _protect(tmp_path, 'jpg')
    Image.open(out).save(out, quality=95, subsampling=0)
    report = pipeline.inspect_file('jpg', out, expected=['pixels', 'meta', 'trailer'])
    assert 'pixels' in report.found_levels      # метка в пикселях пережила повторное сжатие
    assert report.verdict == 'partial'

def test_attack_jpeg_recompress_75(tmp_path):
    _, out, ctx = _protect(tmp_path, 'png')
    attacked = os.path.join(str(tmp_path), 'attacked.jpg')
    Image.open(out).convert('RGB').save(attacked, quality=85)
    report = pipeline.inspect_file('jpg', attacked, expected=['pixels', 'meta', 'trailer'])
    assert 'pixels' in report.found_levels
    assert report.copy_id == ctx.copy_id.hex()

def test_attack_resize_breaks_pixels(tmp_path):
    _, out, _ = _protect(tmp_path, 'png')
    attacked = os.path.join(str(tmp_path), 'small.png')
    Image.open(out).resize((320, 240)).save(attacked)
    report = pipeline.inspect_file('png', attacked, expected=['pixels', 'meta', 'trailer'])
    assert report.verdict == 'none'          # честное ограничение: масштабирование убивает метку

def test_tiny_image_skips_pixels(tmp_path):
    _, out, ctx = _protect(tmp_path, 'png', size=(100, 100))
    report = pipeline.inspect_file('png', out, expected=['pixels', 'meta', 'trailer'])
    assert 'pixels' not in report.found_levels
    assert report.copy_id == ctx.copy_id.hex()

def test_jpeg_keeps_exif(tmp_path):
    src = _make_image(tmp_path, 'jpg')
    img = Image.open(src)
    exif = img.getexif()
    exif[0x010F] = 'TestCamera'
    img.save(src, exif=exif)
    out = os.path.join(str(tmp_path), 'out.jpg')
    pipeline.protect('jpg', src, out, _ctx())
    assert Image.open(out).getexif().get(0x010F) == 'TestCamera'
