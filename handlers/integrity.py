import asyncio
import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database import get_document_by_copy, get_document_by_sha256
from services import pipeline
from utils import cleanup_files, compute_sha256
from .common import accept_document, esc, reject_photo
from .start import get_main_menu

router = Router()
logger = logging.getLogger(__name__)

class IntegrityStates(StatesGroup):
    waiting_for_file = State()

@router.callback_query(F.data == 'menu_integrity')
async def start_integrity(callback: CallbackQuery, state: FSMContext):
    await state.set_state(IntegrityStates.waiting_for_file)
    await callback.message.answer(
        '🔒 <b>Контроль целостности</b>\n\n'
        'Отправьте файл <b>как документ</b>. Бот сравнит SHA-256 с тем, что был сохранён при защите.',
        parse_mode='HTML',
    )
    await callback.answer()

@router.message(IntegrityStates.waiting_for_file, F.photo)
async def integrity_photo(message: Message):
    await reject_photo(message)

@router.message(IntegrityStates.waiting_for_file, F.document)
async def check_integrity(message: Message, state: FSMContext):
    accepted = await accept_document(message, 'ig')
    if accepted is None:
        await state.clear()
        return
    path, name, ext = accepted
    await message.answer('⏳ Вычисляю SHA-256...')
    try:
        current = await asyncio.to_thread(compute_sha256, path)

        # 1) файл совпадает с выданной копией до байта
        exact = await get_document_by_sha256(current)
        if exact:
            await message.answer(
                '✅ <b>Целостность подтверждена!</b>\n\n'
                f'SHA-256: <code>{current}</code>\n'
                f'Копия: <code>{esc(exact["doc_uuid"])}</code>\n\n'
                'Файл не изменялся после защиты.',
                parse_mode='HTML',
                reply_markup=get_main_menu(),
            )
            return

        # 2) хэш не найден, но по меткам можно определить, какая это была копия
        saved = None
        try:
            report = await asyncio.to_thread(pipeline.inspect_file, ext, path)
            if report.copy_id:
                saved = await get_document_by_copy(report.copy_id)
        except Exception:
            saved = None

        if saved:
            await message.answer(
                '⚠️ <b>Целостность нарушена!</b>\n\n'
                f'Текущий хэш: <code>{current}</code>\n'
                f'Сохранённый хэш: <code>{esc(saved["sha256_hash"])}</code>\n'
                f'Копия: <code>{esc(saved["doc_uuid"])}</code>\n\n'
                'Файл был изменён после защиты.',
                parse_mode='HTML',
                reply_markup=get_main_menu(),
            )
        else:
            await message.answer(
                '❌ <b>Файл не найден в базе.</b>\n\n'
                f'SHA-256: <code>{current}</code>\n'
                'Он не проходил защиту в этой системе, сравнение невозможно.',
                parse_mode='HTML',
                reply_markup=get_main_menu(),
            )
    except Exception as error:
        logger.exception('Ошибка контроля целостности')
        await message.answer(f'❌ Ошибка: {esc(error)}', parse_mode='HTML', reply_markup=get_main_menu())
    finally:
        cleanup_files(path)
        await state.clear()
