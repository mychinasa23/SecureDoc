import os
from crypto import payload, signing
from services import pipeline, stego_text as st
from services.pipeline import MarkContext

SOURCE = (
    'Договор поставки\n'
    '\n'
    'Первый пункт договора содержит достаточно длинный текст для метки.\n'
    'Второй пункт договора тоже достаточно длинный, чтобы получить метку.\n'
    'Короткая строка\n'
    'Третий пункт договора завершает документ и содержит метку нулевой ширины.\n'
)

def _ctx(strong=False):
    private, public = signing.generate_keypair()
    return MarkContext(payload.new_copy_id(), 'Конфиденциально', private, public, strong)

def _write(tmp_path, name, text):
    path = os.path.join(str(tmp_path), name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path

def test_txt_intact_standard(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    out = os.path.join(str(tmp_path), 'a_wm.txt')
    ctx = _ctx()
    pipeline.protect('txt', src, out, ctx)
    report = pipeline.inspect_file('txt', out)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx.copy_id.hex()
    assert report.mac_ok

def test_txt_intact_strong_with_signature(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    out = os.path.join(str(tmp_path), 'a_wm.txt')
    ctx = _ctx(strong=True)
    pipeline.protect('txt', src, out, ctx)
    report = pipeline.inspect_file('txt', out)
    assert report.verdict == 'intact'
    assert report.sig_ok is True
    assert report.public_key == ctx.owner_public

def test_txt_edit_detected(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    out = os.path.join(str(tmp_path), 'a_wm.txt')
    pipeline.protect('txt', src, out, _ctx(strong=True))
    with open(out, encoding='utf-8') as f:
        text = f.read()
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text.replace('Второй', 'Изменённый'))
    report = pipeline.inspect_file('txt', out)
    assert report.verdict == 'modified'
    assert report.sig_ok is False

def test_txt_banner_removed_is_partial(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    out = os.path.join(str(tmp_path), 'a_wm.txt')
    pipeline.protect('txt', src, out, _ctx())
    with open(out, encoding='utf-8') as f:
        lines = [l for l in f.read().splitlines() if not l.startswith('[DocGuard]')]
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    report = pipeline.inspect_file('txt', out)
    assert report.verdict == 'partial'
    assert 'visible' in report.missing_levels

def test_txt_invisible_removed_is_removed(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    out = os.path.join(str(tmp_path), 'a_wm.txt')
    pipeline.protect('txt', src, out, _ctx())
    with open(out, encoding='utf-8') as f:
        text = st.strip_zw(f.read())
    with open(out, 'w', encoding='utf-8') as f:
        f.write(text)
    report = pipeline.inspect_file('txt', out)
    assert report.verdict == 'removed'

def test_txt_clean_file_has_no_marks(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    report = pipeline.inspect_file('txt', src)
    assert report.verdict == 'none'

def test_txt_reprotect_does_not_stack(tmp_path):
    src = _write(tmp_path, 'a.txt', SOURCE)
    out1 = os.path.join(str(tmp_path), 'a1.txt')
    out2 = os.path.join(str(tmp_path), 'a2.txt')
    pipeline.protect('txt', src, out1, _ctx())
    ctx2 = _ctx()
    pipeline.protect('txt', out1, out2, ctx2)
    report = pipeline.inspect_file('txt', out2)
    assert report.verdict == 'intact'
    assert report.copy_id == ctx2.copy_id.hex()

def test_txt_cp1251_input(tmp_path):
    path = os.path.join(str(tmp_path), 'old.txt')
    with open(path, 'wb') as f:
        f.write(SOURCE.encode('cp1251'))
    out = os.path.join(str(tmp_path), 'old_wm.txt')
    pipeline.protect('txt', path, out, _ctx())
    assert pipeline.inspect_file('txt', out).verdict == 'intact'
