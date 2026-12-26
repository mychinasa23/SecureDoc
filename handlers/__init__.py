from .start import router as start_router
from .keys import router as keys_router
from .history import router as history_router
from .watermark import router as watermark_router
from .recipients import router as recipients_router
from .verify import router as verify_router
from .authorship import router as authorship_router
from .integrity import router as integrity_router
from .fallback import router as fallback_router

# порядок важен: общий обработчик (fallback) подключается последним
all_routers = [
    start_router,
    keys_router,
    history_router,
    watermark_router,
    recipients_router,
    verify_router,
    authorship_router,
    integrity_router,
    fallback_router,
]
