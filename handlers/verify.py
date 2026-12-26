import asyncio
import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from database import get_document_by_copy, get_registry_by_original, get_registry_entry
from services import pipeline
from services.pipeline import UnsupportedFormat
from services.report import format_report
from utils import cleanup_files, compute_sha256
from .common import accept_document, esc, reject_photo
from .start import get_main_menu

router = Router()
logger = logging.getLogger(__name__)

class VerifyStates(StatesGroup):
    waiting_for_file = State()

@router.callback_query(F.data == 'menu_verify')
async def start_verify(callback: CallbackQuery, state: FSMContext):
    await state.set_state(VerifyStates.waiting_for_file)
    await callback.message.answer(
        '🔍 <b>Проверка документа</b>\n\n'
        'Отправьте файл <b>как документ</b> — покажу, какие уровни защиты сохранились, '
        'менялось ли содержимое и чья это копия.',
        parse_mode='HTML',
    )
    await callback.answer()

@router.message(VerifyStates.waiting_for_file, F.photo)
async def verify_photo(message: Message):
    await reject_photo(message)

@router.message(VerifyStates.waiting_for_file, F.document)
async def verify_file(message: Message, state: FSMContext):
    accepted = await accept_document(message, 'vf')
    if accepted is None:
        await state.clear()
        return
    path, name, ext = accepted
    await message.answer('⏳ Проверяю файл...')
    try:
        report = await asyncio.to_thread(pipeline.inspect_file, ext, path)
        record = entry = None
        if report.copy_id:
            record = await get_document_by_copy(report.copy_id)
            entry = await get_registry_entry(report.copy_id)
            if record and record.get('levels'):
                # сравниваем с тем набором уровней, который был нанесён на самом деле
                report = pipeline.reanalyze(report, record['levels'].split(','))

        file_sha = compute_sha256(path)
        is_owner = bool(record and record['user_id'] == message.from_user.id)
        text = format_report(report, record, entry, is_owner, file_sha)

        # метки нет, но файл может быть исходным (незащищённым) оригиналом из реестра
        if report.verdict == 'none':
            originals = await get_registry_by_original(file_sha)
            if originals:
                first = originals[0]
                text += (
                    '\n\n📌 Этот файл совпадает с оригиналом, зарегистрированным '
                    f'{esc(first["created_at"])} UTC. Выдано защищённых копий: {len(originals)}.'
                )
        await message.answer(text, parse_mode='HTML', reply_markup=get_main_menu())
    except UnsupportedFormat:
        await message.answer('❌ Этот формат пока не поддерживается.', reply_markup=get_main_menu())
    except Exception as error:
        logger.exception('Ошибка проверки')
        await message.answer(
            f'❌ Не удалось проверить файл: {esc(error)}',
            parse_mode='HTML',
            reply_markup=get_main_menu(),
        )
    finally:
        cleanup_files(path)
        await state.clear()
