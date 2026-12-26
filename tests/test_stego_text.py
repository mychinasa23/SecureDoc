from crypto import payload
from services import stego_text as st

PARAS = [
    'Первый абзац документа, достаточно длинный для размещения метки.',
    'Второй абзац содержит другой текст и тоже подходит для метки.',
    'Короткий',
    'Третий абзац нужен для проверки устойчивости при частичном удалении.',
    'Четвёртый абзац завершает тестовый документ и тоже получает метку.',
]

def _make_coded(paragraphs):
    chash = st.canonical_hash(paragraphs)
    copy_id = payload.new_copy_id()
    coded = payload.encode_payload(payload.build_payload(copy_id, chash))
    return copy_id, coded

def test_zw_roundtrip():
    data = b'\x00\xff\x10\xab'
    block = st.bytes_to_zw(data)
    assert st.zw_to_bytes(block[1:-1]) == data

def test_embed_and_extract():
    copy_id, coded = _make_coded(PARAS)
    marked, count = st.embed_in_paragraphs(PARAS, coded)
    assert count == 4                       # короткий абзац пропущен
    p = st.extract_payload(marked)
    assert p is not None
    assert p.copy_id == copy_id
    assert payload.verify_payload(p, st.canonical_hash(marked))

def test_text_looks_the_same():
    _, coded = _make_coded(PARAS)
    marked, _ = st.embed_in_paragraphs(PARAS, coded)
    assert [st.strip_zw(p) for p in marked] == PARAS
    assert st.canonical_hash(marked) == st.canonical_hash(PARAS)

def test_survives_partial_removal():
    copy_id, coded = _make_coded(PARAS)
    marked, _ = st.embed_in_paragraphs(PARAS, coded)
    marked[0] = st.strip_zw(marked[0])      # убрали метку из двух абзацев
    marked[1] = st.strip_zw(marked[1])
    p = st.extract_payload(marked)
    assert p is not None and p.copy_id == copy_id

def test_survives_damaged_block():
    copy_id, coded = _make_coded(PARAS)
    marked, _ = st.embed_in_paragraphs(PARAS, coded)
    # удаляем один невидимый символ из блока в первом абзаце
    marked[0] = marked[0].replace(st.ZW0, '', 1)
    p = st.extract_payload(marked)
    assert p is not None and p.copy_id == copy_id

def test_all_removed():
    _, coded = _make_coded(PARAS)
    marked, _ = st.embed_in_paragraphs(PARAS, coded)
    cleaned = [st.strip_zw(p) for p in marked]
    assert st.extract_payload(cleaned) is None

def test_edited_text_detected():
    _, coded = _make_coded(PARAS)
    marked, _ = st.embed_in_paragraphs(PARAS, coded)
    marked[1] = marked[1].replace('другой', 'изменённый')
    p = st.extract_payload(marked)
    assert p is not None                    # метка на месте...
    assert not payload.verify_payload(p, st.canonical_hash(marked))  # ...но не сходится с текстом

def test_reembed_does_not_duplicate():
    _, coded = _make_coded(PARAS)
    marked, _ = st.embed_in_paragraphs(PARAS, coded)
    marked_again, _ = st.embed_in_paragraphs(marked, coded)
    assert len(st.extract_candidates('\n'.join(marked_again))) == 4
