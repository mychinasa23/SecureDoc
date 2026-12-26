from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from .start import get_main_menu

router = Router()

# любое сообщение, которое не подошло ни под один сценарий
@router.message()
async def fallback(message: Message, state: FSMContext):
    if await state.get_state():
        await message.answer('Жду другое сообщение (файл или текст по шагам). Отменить — /cancel.')
    else:
        await message.answer('Выберите действие в меню:', reply_markup=get_main_menu())
