from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

from crypto.keystore import get_user_keys
from crypto.signing import key_fingerprint
from .start import get_main_menu
from aiogram.utils.keyboard import InlineKeyboardBuilder

router = Router()

@router.callback_query(F.data == 'menu_keys')
async def show_keys(callback: CallbackQuery):
    _, public_key = await get_user_keys(callback.from_user.id)
    builder = InlineKeyboardBuilder()
    builder.button(text='📥 Скачать открытый ключ', callback_data='keys_export')
    builder.button(text='⬅️ В меню', callback_data='menu_back')
    builder.adjust(1)
    await callback.message.answer(
        '🔑 <b>Ваши ключи подписи (Ed25519)</b>\n\n'
        f'Отпечаток: <code>{key_fingerprint(public_key)}</code>\n'
        f'Открытый ключ:\n<code>{public_key.hex()}</code>\n\n'
        'Закрытый ключ хранится на сервере в зашифрованном виде (AES-256-GCM) и не выдаётся. '
        'Открытым ключом любой человек проверит вашу подпись.',
        parse_mode='HTML',
        reply_markup=builder.as_markup(),
    )
    await callback.answer()

@router.callback_query(F.data == 'keys_export')
async def export_public_key(callback: CallbackQuery):
    _, public_key = await get_user_keys(callback.from_user.id)
    content = (
        f'Ed25519 public key\nfingerprint: {key_fingerprint(public_key)}\nhex: {public_key.hex()}\n'
    ).encode('utf-8')
    await callback.message.answer_document(
        BufferedInputFile(content, filename='public_key.txt'),
        caption='Открытый ключ для проверки подписей',
    )
    await callback.answer()

@router.callback_query(F.data == 'menu_back')
async def back_to_menu(callback: CallbackQuery):
    await callback.message.answer('Выберите действие:', reply_markup=get_main_menu())
    await callback.answer()
