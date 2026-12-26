import html
import os

from aiogram.types import Message

from config import max_file_size, supported_formats, temp_dir
from utils import get_ext, safe_filename
from .start import get_main_menu

FORMATS_TEXT = ', '.join(fmt.upper() for fmt in supported_formats)

def esc(value) -> str:
    return html.escape(str(value), quote=False)

# проверка и загрузка документа; возвращает (путь, имя, расширение) или None
async def accept_document(message: Message, prefix: str):
    doc = message.document
    if doc.file_size and doc.file_size > max_file_size:
        await message.answer(
            f'❌ Файл слишком большой. Максимум {max_file_size // (1024 * 1024)} МБ.',
            reply_markup=get_main_menu(),
        )
        return None

    name = safe_filename(doc.file_name or 'file')
    ext = get_ext(name)
    if ext not in supported_formats:
        await message.answer(
            f'❌ Формат .{esc(ext)} не поддерживается.\nПоддерживаются: {FORMATS_TEXT}.',
            reply_markup=get_main_menu(),
        )
        return None

    os.makedirs(temp_dir, exist_ok=True)
    path = os.path.join(temp_dir, f'{prefix}_{message.from_user.id}_{doc.file_unique_id}_{name}')
    await message.bot.download(doc, destination=path, timeout=120)
    return path, name, ext

# изображения, отправленные как «фото», Telegram сжимает и стирает метаданные
async def reject_photo(message: Message) -> None:
    await message.answer(
        '📎 Отправьте изображение <b>как файл</b> (скрепка → «Файл»), а не как фото: '
        'при отправке фото Telegram пережимает картинку и уничтожает метки.',
        parse_mode='HTML',
    )
