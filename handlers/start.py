from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import history_limit, max_file_size, max_wm_length
from database import add_user

router = Router()

# главное меню
def get_main_menu():
    builder = InlineKeyboardBuilder()
    builder.button(text='💧 Защитить документ', callback_data='menu_watermark')
    builder.button(text='👥 Выдать копии получателям', callback_data='menu_recipients')
    builder.button(text='🔍 Проверить документ', callback_data='menu_verify')
    builder.button(text='🏆 Доказать авторство', callback_data='menu_authorship')
    builder.button(text='🔒 Контроль целостности', callback_data='menu_integrity')
    builder.button(text='📋 Мои документы', callback_data='menu_history')
    builder.button(text='🔑 Мои ключи', callback_data='menu_keys')
    builder.button(text='❓ Справка', callback_data='menu_help')
    builder.adjust(1)
    return builder.as_markup()

# /start
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await add_user(
        user_id=message.from_user.id,
        username=message.from_user.username or message.from_user.first_name,
    )
    await message.answer(
        f'👋 Привет, {message.from_user.first_name}!\n\n'
        'Я защищаю документы многоуровневой маркировкой и помогаю доказать авторство.\n\n'
        '<b>Что умею:</b>\n'
        '💧 Наносить видимые и скрытые метки в PDF, DOCX, XLSX, PPTX, PNG, JPG, TXT\n'
        '👥 Выдавать каждому получателю копию с уникальной меткой (поиск источника утечки)\n'
        '🔍 Проверять документ: какие уровни целы, не изменён ли он\n'
        '🏆 Выдавать сертификат авторства с цифровой подписью\n'
        '🔒 Контролировать целостность файла по SHA-256\n\n'
        'Выберите действие:',
        parse_mode='HTML',
        reply_markup=get_main_menu(),
    )

# /cancel — выйти из любого сценария
@router.message(Command('cancel'))
async def cmd_cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer('Отменено. Выберите действие:', reply_markup=get_main_menu())

# /help и кнопка «Справка»
@router.message(Command('help'))
@router.callback_query(F.data == 'menu_help')
async def show_help(event: Message | CallbackQuery):
    text = (
        '📖 <b>Помощь</b>\n\n'
        '💧 <b>Защитить документ</b>\n'
        '├ Отправьте файл (как документ, не как фото)\n'
        '├ Выберите режим: стандартный или усиленный\n'
        f'├ Введите текст видимой метки (до {max_wm_length} символов)\n'
        '└ Получите защищённую копию\n\n'
        '<b>Режимы:</b>\n'
        '• Стандартный — видимый знак и скрытая метка\n'
        '• Усиленный — плюс служебные слои и подпись Ed25519 внутри файла\n\n'
        '👥 <b>Выдать копии получателям</b>\n'
        '└ Для каждого получателя создаётся своя копия: если файл утечёт, '
        'проверка покажет, чья это копия\n\n'
        '🔍 <b>Проверить документ</b>\n'
        '└ Покажет, какие уровни защиты сохранились и менялся ли документ\n\n'
        '🏆 <b>Доказать авторство</b>\n'
        '└ Найдёт запись в реестре и выдаст сертификат (PDF и JSON)\n\n'
        '🔒 <b>Контроль целостности</b>\n'
        '└ Сравнит SHA-256 файла с сохранённым\n\n'
        f'📦 Максимальный размер файла: {max_file_size // (1024 * 1024)} МБ\n'
        '↩️ Команда /cancel отменяет текущее действие'
    )
    if isinstance(event, CallbackQuery):
        await event.message.answer(text, parse_mode='HTML', reply_markup=get_main_menu())
        await event.answer()
    else:
        await event.answer(text, parse_mode='HTML', reply_markup=get_main_menu())
