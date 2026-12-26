import logging
import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, Message

from config import max_recipients, max_wm_length
from services.protector import protect_file
from utils import cleanup_files, compute_sha256
from .common import accept_document, esc, reject_photo
from .start import get_main_menu

router = Router()
logger = logging.getLogger(__name__)

class RecipientStates(StatesGroup):
    waiting_for_file = State()
    waiting_for_text = State()
    waiting_for_names = State()

@router.callback_query(F.data == 'menu_recipients')
async def start_recipients(callback: CallbackQuery, state: FSMContext):
    await state.set_state(RecipientStates.waiting_for_file)
    await callback.message.answer(
        '👥 <b>Копии для получателей</b>\n\n'
        'Каждый получатель получит файл со своей уникальной меткой. '
        'Если документ утечёт, проверка покажет, чья это копия.\n\n'
        'Отправьте файл <b>как документ</b>.',
        parse_mode='HTML',
    )
    await callback.answer()

@router.message(RecipientStates.waiting_for_file, F.photo)
async def receive_photo(message: Message):
    await reject_photo(message)

@router.message(RecipientStates.waiting_for_file, F.document)
async def receive_file(message: Message, state: FSMContext):
    accepted = await accept_document(message, 'rc')
    if accepted is None:
        await state.clear()
        return
    path, name, ext = accepted
    await state.update_data(file_path=path, file_name=name, file_ext=ext)
    await state.set_state(RecipientStates.waiting_for_text)
    await message.answer(f'✅ Файл получен. Введите текст видимой метки (до {max_wm_length} символов).')

@router.message(RecipientStates.waiting_for_text, F.text)
async def receive_text(message: Message, state: FSMContext):
    text = ' '.join(message.text.split())
    if not text or len(text) > max_wm_length:
        await message.answer(f'❌ Текст должен быть от 1 до {max_wm_length} символов.')
        return
    await state.update_data(text=text)
    await state.set_state(RecipientStates.waiting_for_names)
    await message.answer(
        f'Перечислите получателей — по одному в строке (до {max_recipients}).\n'
        'Например:\nИванов\nПетрова\nОтдел продаж'
    )

def _parse_names(raw: str) -> list[str]:
    names = []
    for part in re.split(r'[\n;,]+', raw):
        name = ' '.join(part.split())[:40]
        if name and name not in names:
            names.append(name)
    return names

@router.message(RecipientStates.waiting_for_names, F.text)
async def receive_names(message: Message, state: FSMContext):
    names = _parse_names(message.text)
    if not names:
        await message.answer('❌ Не нашла ни одного имени. Введите получателей по одному в строке.')
        return
    if len(names) > max_recipients:
        await message.answer(f'❌ Слишком много получателей ({len(names)}). Максимум — {max_recipients}.')
        return

    data = await state.get_data()
    await message.answer(f'⏳ Готовлю копий: {len(names)}...')
    original_hash = compute_sha256(data['file_path'])
    done = []
    try:
        for name in names:
            result = None
            try:
                result = await protect_file(
                    user_id=message.from_user.id,
                    input_path=data['file_path'],
                    original_name=data['file_name'],
                    ext=data['file_ext'],
                    visible_text=data['text'],
                    strong=True,
                    recipient=name,
                    original_hash=original_hash,
                )
                await message.answer_document(
                    FSInputFile(result.output_path, filename=result.output_name),
                    caption=f'👤 Копия для: <b>{esc(name)}</b>\n🆔 <code>{result.copy_id}</code>',
                    parse_mode='HTML',
                )
                done.append(name)
            except Exception as error:
                logger.exception('Ошибка выдачи копии')
                await message.answer(f'❌ Копия для «{esc(name)}» не создана: {esc(error)}', parse_mode='HTML')
            finally:
                if result:
                    cleanup_files(result.output_path)
        await message.answer(
            f'Готово: {len(done)} из {len(names)}.\n'
            'Если файл окажется в открытом доступе, отправьте его в «Проверить документ».',
            reply_markup=get_main_menu(),
        )
    finally:
        cleanup_files(data.get('file_path'))
        await state.clear()
