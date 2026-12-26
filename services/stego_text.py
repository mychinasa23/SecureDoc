import hashlib
import re
import unicodedata
from collections import Counter
from crypto.ecc import majority_vote
from crypto.payload import Payload, decode_payload

# символы нулевой ширины: 0, 1 и маркер начала/конца блока
ZW0 = '\u200b'
ZW1 = '\u200c'
ZW_MARK = '\u200d'

# все невидимые символы, которые игнорируются при подсчёте хэша текста
_ZW_ALL = ZW0 + ZW1 + ZW_MARK + '\u2060' + '\ufeff'
_ZW_RE = re.compile('[' + _ZW_ALL + ']')

# блок метки: маркер + биты + маркер
_BLOCK_RE = re.compile(ZW_MARK + '([' + ZW0 + ZW1 + ']+)' + ZW_MARK)

# байты -> строка из невидимых символов
def bytes_to_zw(data: bytes) -> str:
    bits = ''.join(f'{b:08b}' for b in data)
    body = bits.replace('0', ZW0).replace('1', ZW1)
    return ZW_MARK + body + ZW_MARK

# строка из невидимых символов (без маркеров) -> байты
def zw_to_bytes(body: str) -> bytes | None:
    bits = ''.join('1' if ch == ZW1 else '0' for ch in body)
    if not bits or len(bits) % 8 != 0:
        return None
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))

# удаление всех невидимых символов из текста
def strip_zw(text: str) -> str:
    return _ZW_RE.sub('', text)

# хэш содержимого: не зависит ни от меток, ни от лишних пробелов
def canonical_hash(paragraphs: list[str]) -> bytes:
    parts = []
    for p in paragraphs:
        text = unicodedata.normalize('NFC', strip_zw(p))
        text = ' '.join(text.split())
        if text:
            parts.append(text)
    return hashlib.sha256('\n'.join(parts).encode('utf-8')).digest()

# вставка блока после первого слова абзаца
def _insert_block(text: str, block: str) -> str:
    text = _BLOCK_RE.sub('', text)  # убираем старую метку, если она уже была
    match = re.search(r'\S+', text)
    pos = match.end() if match else len(text)
    return text[:pos] + block + text[pos:]

# публичная версия вставки блока (для модулей форматов)
def insert_block(text: str, block: str) -> str:
    return _insert_block(text, block)

# вставка метки в каждый достаточно длинный абзац
# возвращает (новые абзацы, сколько блоков вставлено)
def embed_in_paragraphs(
    paragraphs: list[str],
    coded: bytes,
    min_len: int = 20,
) -> tuple[list[str], int]:
    block = bytes_to_zw(coded)
    result = []
    count = 0
    for p in paragraphs:
        if len(strip_zw(p).strip()) >= min_len:
            result.append(_insert_block(p, block))
            count += 1
        else:
            result.append(p)
    return result, count

# поиск всех блоков меток в тексте
def extract_candidates(text: str) -> list[bytes]:
    found = []
    for body in _BLOCK_RE.findall(text):
        data = zw_to_bytes(body)
        if data:
            found.append(data)
    return found

# восстановление метки: берём самую частую длину и голосуем по байтам
def recover_coded(candidates: list[bytes]) -> bytes | None:
    if not candidates:
        return None
    common_length = Counter(len(c) for c in candidates).most_common(1)[0][0]
    same_length = [c for c in candidates if len(c) == common_length]
    return majority_vote(same_length)

# полное извлечение метки из абзацев документа
def extract_payload(paragraphs: list[str]) -> Payload | None:
    candidates = extract_candidates('\n'.join(paragraphs))
    if not candidates:
        return None

    # сначала пробуем результат голосования
    voted = recover_coded(candidates)
    if voted is not None:
        result = decode_payload(voted)
        if result is not None:
            return result

    # если не вышло — пробуем каждый блок по отдельности
    for candidate in candidates:
        result = decode_payload(candidate)
        if result is not None:
            return result
    return None
