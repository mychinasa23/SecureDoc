from aiogram import F, Router
from aiogram.types import CallbackQuery

from config import history_limit
from database import get_user_documents_full
from .common import esc
from .start import get_main_menu

router = Router()

STATUS_ICONS = {
    'watermarked': '💧',
    'verified': '🔍',
    'error': '❌',
}

@router.callback_query(F.data == 'menu_history')
async def show_history(callback: CallbackQuery):
    records = await get_user_documents_full(callback.from_user.id, limit=history_limit)

    if not records:
        await callback.message.answer(
            '📋 <b>История документов</b>\n\n'
            'У вас пока нет защищённых документов.\n'
            'Воспользуйтесь кнопкой «Защитить документ».',
            parse_mode='HTML',
            reply_markup=get_main_menu(),
        )
        await callback.answer()
        return

    lines = [f'📋 <b>Последние {len(records)} документов:</b>\n']
    for number, record in enumerate(records, start=1):
        icon = STATUS_ICONS.get(record.get('status'), '📄')
        date = (record.get('upload_date') or '—')[:10]
        mode = 'усиленный' if record.get('mode') == 'strong' else 'стандартный'
        line = (
            f'{number}. {icon} <b>{esc(record["filename"])}</b>\n'
            f'Формат: {esc((record.get("file_format") or "").upper())} | Дата: {date} | {mode}\n'
            f'Метка: <i>{esc(record.get("watermark_text") or "")}</i>\n'
            f'Копия: <code>{esc(record.get("doc_uuid") or "")}</code>\n'
        )
        if record.get('recipient'):
            line += f'Получатель: {esc(record["recipient"])}\n'
        lines.append(line)

    await callback.message.answer('\n'.join(lines), parse_mode='HTML', reply_markup=get_main_menu())
    await callback.answer()
