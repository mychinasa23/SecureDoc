from collections import Counter
from reedsolo import RSCodec, ReedSolomonError

# число проверочных байт: исправляется до NSYM // 2 повреждённых байт
NSYM = 16
_rs = RSCodec(NSYM)

# кодирование данных кодом Рида–Соломона
def rs_encode(data: bytes) -> bytes:
    return bytes(_rs.encode(data))

# декодирование; если повреждений слишком много, возвращает None
def rs_decode(coded: bytes) -> bytes | None:
    try:
        decoded = _rs.decode(coded)
    except ReedSolomonError:
        return None
    # в новых версиях reedsolo возвращается кортеж (данные, данные+чётность, позиции)
    if isinstance(decoded, tuple):
        decoded = decoded[0]
    return bytes(decoded)

# голосование по нескольким извлечённым копиям одной метки (все одной длины)
def majority_vote(copies: list[bytes]) -> bytes | None:
    if not copies:
        return None
    length = len(copies[0])
    copies = [c for c in copies if len(c) == length]
    result = bytearray()
    for i in range(length):
        most_common = Counter(c[i] for c in copies).most_common(1)[0][0]
        result.append(most_common)
    return bytes(result)
