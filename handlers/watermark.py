import logging
import os
from datetime import datetime

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import max_wm_length
from services.pipeline import LEVEL_TITLES
from services.protector import protect_file
from utils import cleanup_files
from .common import accept_document, esc, reject_photo
from .start import get_main_menu

router = Router()
logger = logging.getLogger(__name__)

class WatermarkStates(StatesGroup):
    waiting_for_file = State()
    choosing_mode = State()
    waiting_for_text = State()

# запуск сценария
@router.callback_query(F.data == 'menu_watermark')
async def start_watermark(callback: CallbackQuery, state: FSMContext):
    await state.set_state(WatermarkStates.waiting_for_file)
    await callback.message.answer(
        '💧 <b>Защита документа</b>\n\n'
        'Отправьте файл (PDF, DOCX, XLSX, PPTX, PNG, JPG, TXT) <b>как документ</b>.',
        parse_mode='HTML',
    )
    await callback.answer()

@router.message(WatermarkStates.waiting_for_file, F.photo)
async def receive_photo(message: Message):
    await reject_photo(message)

@router.message(WatermarkStates.waiting_for_file, F.document)
async def receive_file(message: Message, state: FSMContext):
    accepted = await accept_document(message, 'wm')
    if accepted is None:
        await state.clear()
        return
    path, name, ext = accepted
    await state.update_data(file_path=path, file_name=name, file_ext=ext)
    await state.set_state(WatermarkStates.choosing_mode)

    builder = InlineKeyboardBuilder()
    builder.button(text='Стандартный', callback_data='mode_standard')
    builder.button(text='Усиленный (с подписью внутри файла)', callback_data='mode_strong')
    builder.adjust(1)
    await message.answer(
        '✅ Файл получен. Выберите режим защиты:',
        reply_markup=builder.as_markup(),
    )

@router.callback_query(WatermarkStates.choosing_mode, F.data.in_({'mode_standard', 'mode_strong'}))
async def choose_mode(callback: CallbackQuery, state: FSMContext):
    await state.update_data(strong=callback.data == 'mode_strong')
    await state.set_state(WatermarkStates.waiting_for_text)
    await callback.message.answer(
        f'Введите текст видимой метки (не более {max_wm_length} символов).\n'
        'Например: <i>Конфиденциально</i> или название организации.',
        parse_mode='HTML',
    )
    await callback.answer()

@router.message(WatermarkStates.waiting_for_text, F.text)
async def receive_text(message: Message, state: FSMContext):
    text = ' '.join(message.text.split())
    if not text:
        await message.answer('❌ Текст не может быть пустым. Попробуйте ещё раз.')
        return
    if len(text) > max_wm_length:
        await message.answer(f'❌ Слишком длинный текст ({len(text)} сим.). Максимум — {max_wm_length}.')
        return

    data = await state.get_data()
    await message.answer('⏳ Обрабатываю файл, подождите...')
    result = None
    try:
        result = await protect_file(
            user_id=message.from_user.id,
            input_path=data['file_path'],
            original_name=data['file_name'],
            ext=data['file_ext'],
            visible_text=text,
            strong=data.get('strong', False),
        )
        levels = '\n'.join(f'• {esc(LEVEL_TITLES.get(name, name))}' for name in result.levels)
        await message.answer_document(
            FSInputFile(result.output_path, filename=result.output_name),
            caption=(
                f'✅ Документ защищён: <b>«{esc(text)}»</b>\n\n'
                f'🆔 Копия: <code>{result.copy_id}</code>\n'
                f'🛡 Режим: {"усиленный" if result.mode == "strong" else "стандартный"}\n'
                f'<b>Уровни:</b>\n{levels}\n\n'
                f'📅 {datetime.now().strftime("%d.%m.%Y %H:%M:%S")}'
            ),
            parse_mode='HTML',
        )
        await message.answer('Что дальше?', reply_markup=get_main_menu())
    except Exception as error:
        logger.exception('Ошибка защиты файла')
        await message.answer(
            f'❌ Не удалось обработать файл: {esc(error)}\nПроверьте, что файл не повреждён и не защищён паролем.',
            reply_markup=get_main_menu(),
        )
    finally:
        cleanup_files(data.get('file_path'), result.output_path if result else None)
        await state.clear()
