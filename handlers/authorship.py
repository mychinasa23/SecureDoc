import asyncio
import logging
import os

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, FSInputFile, Message

from config import temp_dir
from crypto import signing
from database import (
    get_document_by_copy, get_registry_by_original, get_registry_chain, get_registry_entry,
)
from crypto.registry import verify_chain
from services import pipeline
from services.certificate import (
    build_certificate, certificate_json, verify_certificate_signature, write_certificate_pdf,
)
from utils import cleanup_files, compute_sha256
from .common import accept_document, esc, reject_photo
from .start import get_main_menu

router = Router()
logger = logging.getLogger(__name__)

class AuthorshipStates(StatesGroup):
    waiting_for_file = State()

@router.callback_query(F.data == 'menu_authorship')
async def start_authorship(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AuthorshipStates.waiting_for_file)
    await callback.message.answer(
        '🏆 <b>Подтверждение авторства</b>\n\n'
        'Отправьте файл <b>как документ</b> — защищённую копию или исходный оригинал. '
        'Найду запись в реестре и, если вы автор, выдам сертификат.',
        parse_mode='HTML',
    )
    await callback.answer()

@router.message(AuthorshipStates.waiting_for_file, F.photo)
async def authorship_photo(message: Message):
    await reject_photo(message)

def _short_key(public_key_hex: str) -> str:
    return signing.key_fingerprint(bytes.fromhex(public_key_hex))

@router.message(AuthorshipStates.waiting_for_file, F.document)
async def check_authorship(message: Message, state: FSMContext):
    accepted = await accept_document(message, 'au')
    if accepted is None:
        await state.clear()
        return
    path, name, ext = accepted
    await message.answer('⏳ Ищу запись в реестре...')
    cert_pdf = None
    try:
        file_sha = await asyncio.to_thread(compute_sha256, path)
        user_id = message.from_user.id

        # 1) по метке внутри файла
        entry = None
        try:
            report = await asyncio.to_thread(pipeline.inspect_file, ext, path)
            if report.copy_id:
                entry = await get_registry_entry(report.copy_id)
        except Exception:
            entry = None

        # 2) по хэшу исходного файла
        originals = await get_registry_by_original(file_sha)
        first = originals[0] if originals else None

        if entry is None and first is None:
            await message.answer(
                '❔ <b>Записей об этом файле нет.</b>\n\n'
                'Он не проходил защиту в этой системе, либо метки удалены, а файл изменён.',
                parse_mode='HTML',
                reply_markup=get_main_menu(),
            )
            return

        lines = ['🏆 <b>Результат</b>', '']
        if entry:
            lines.append(f'Файл содержит метку копии <code>{esc(entry["copy_id"])}</code>.')
            lines.append(f'Зарегистрирована: {esc(entry["created_at"])} UTC')
            lines.append(f'Ключ автора: <code>{esc(_short_key(entry["public_key"]))}</code>')
        if first:
            lines.append('')
            lines.append('Этот файл совпадает с зарегистрированным оригиналом.')
            lines.append(f'Первая регистрация: {esc(first["created_at"])} UTC')
            lines.append(f'Ключ первого регистранта: <code>{esc(_short_key(first["public_key"]))}</code>')

        # сертификат выдаётся только владельцу записи
        own = None
        if entry and entry['owner_id'] == user_id:
            own = entry
        elif first:
            own = next((e for e in originals if e['owner_id'] == user_id), None)

        if own:
            if first and own['id'] == first['id']:
                lines.append('\n✅ Вы — первый, кто зарегистрировал этот файл.')
            elif first:
                lines.append('\nℹ️ Раньше этот файл зарегистрировал другой пользователь.')
        elif first or entry:
            lines.append('\n🔒 Сертификат выдаётся только автору записи.')

        # целостность самого реестра
        ok, bad_id = verify_chain(await get_registry_chain())
        lines.append('\n🔗 Цепочка реестра: ' + ('целостна' if ok else f'нарушена (запись №{bad_id})'))

        await message.answer('\n'.join(lines), parse_mode='HTML', reply_markup=get_main_menu())

        if own:
            record = await get_document_by_copy(own['copy_id'])
            cert = build_certificate(own, record, message.from_user.username or message.from_user.first_name)
            if not verify_certificate_signature(cert):
                await message.answer('⚠️ Подпись в реестре не прошла проверку — сертификат не выдан.')
                return
            cert_pdf = os.path.join(temp_dir, f'cert_{user_id}_{own["copy_id"]}.pdf')
            await asyncio.to_thread(write_certificate_pdf, cert, cert_pdf)
            await message.answer_document(
                FSInputFile(cert_pdf, filename=f'certificate_{own["copy_id"]}.pdf'),
                caption='📄 Сертификат авторства',
            )
            await message.answer_document(
                BufferedInputFile(certificate_json(cert).encode('utf-8'), filename=f'certificate_{own["copy_id"]}.json'),
                caption='🧾 Машиночитаемая версия: проверяется скриптом tools/verify_cli.py без бота',
            )
    except Exception as error:
        logger.exception('Ошибка проверки авторства')
        await message.answer(f'❌ Ошибка: {esc(error)}', parse_mode='HTML', reply_markup=get_main_menu())
    finally:
        cleanup_files(path, cert_pdf)
        await state.clear()
