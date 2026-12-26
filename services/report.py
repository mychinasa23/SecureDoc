import html
from crypto.signing import key_fingerprint
from services.pipeline import LEVEL_TITLES, VerifyReport

VERDICT_ICON = {
    'intact': '✅',
    'partial': '⚠️',
    'modified': '❌',
    'conflict': '🚨',
    'removed': '🚨',
    'none': '❔',
}

def _e(value) -> str:
    return html.escape(str(value), quote=False)

# текст отчёта проверки (HTML для Telegram)
# record — запись о копии из БД, entry — запись реестра; viewer_is_owner — смотрит владелец копии
def format_report(
    report: VerifyReport,
    record: dict | None = None,
    entry: dict | None = None,
    viewer_is_owner: bool = False,
    file_sha256: str | None = None,
) -> str:
    icon = VERDICT_ICON.get(report.verdict, '❔')
    lines = [f'{icon} <b>{_e(report.verdict_text)}</b>', '']

    # уровни защиты
    shown = report.expected + [lv.name for lv in report.levels if lv.found and lv.name not in report.expected]
    lines.append('<b>Уровни защиты:</b>')
    found = set(report.found_levels)
    for name in shown:
        mark = '✅' if name in found else '❌'
        lines.append(f'{mark} {_e(LEVEL_TITLES.get(name, name))}')
    lines.append('')

    if report.copy_id:
        lines.append(f'🆔 Копия: <code>{_e(report.copy_id)}</code>')
    if report.mac_ok is not None:
        lines.append('🔐 HMAC метки: ' + ('верен' if report.mac_ok else 'не совпадает с содержимым'))
    if report.sig_ok is not None:
        lines.append('✍️ Подпись Ed25519: ' + ('верна' if report.sig_ok else 'не сходится'))

    if entry:
        lines.append(f'📅 Зарегистрирована: {_e(entry["created_at"])} UTC')
        if entry.get('public_key'):
            lines.append(f'🔑 Ключ автора: <code>{_e(key_fingerprint(bytes.fromhex(entry["public_key"])))}</code>')
    if record and file_sha256:
        if file_sha256 == record.get('sha256_hash'):
            lines.append('📎 Файл совпадает с выданной копией до байта.')
        else:
            lines.append('📎 Файл отличается от выданной копии.')

    # персональные сведения видит только владелец
    if record and viewer_is_owner:
        lines.append('')
        lines.append('<b>Сведения для владельца:</b>')
        if record.get('recipient'):
            lines.append(f'👤 Получатель копии: <b>{_e(record["recipient"])}</b>')
        lines.append(f'💧 Видимая метка: <i>{_e(record.get("watermark_text") or "")}</i>')
        lines.append(f'🛡 Режим: {_e(record.get("mode") or "standard")}')

    if report.verdict == 'none':
        lines.append('')
        lines.append(
            'ℹ️ Метки не найдены ни на одном уровне, поэтому определить режим защиты '
            '(стандартный или усиленный) и копию невозможно. Показаны все уровни, которые проверялись.'
        )

    for note in report.notes:
        lines.append(f'• {_e(note)}')
    return '\n'.join(lines)