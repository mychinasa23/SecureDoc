import os
from dotenv import load_dotenv

load_dotenv()

bot_token: str = os.getenv('BOT_TOKEN', '')
if not bot_token:
    raise ValueError('BOT_TOKEN не задан — создайте .env файл и пропишите BOT_TOKEN=ваш_токен')

# мастер-ключ для HMAC-меток (hex-строка из 64 символов = 32 байта)
master_key_hex: str = os.getenv('MASTER_KEY', '')
if len(master_key_hex) != 64:
    raise ValueError('MASTER_KEY не задан или неверной длины — нужна hex-строка из 64 символов (32 байта)')
master_key: bytes = bytes.fromhex(master_key_hex)

db_path: str = os.getenv('DB_PATH', 'bot_database.db')
temp_dir: str = os.getenv('TEMP_DIR', 'temp_files')
max_file_size: int = 20 * 1024 * 1024
max_wm_length: int = 50
history_limit: int = 10
supported_formats: list[str] = ['pdf', 'docx', 'xlsx', 'pptx', 'png', 'jpg', 'jpeg', 'txt']
max_recipients: int = 10
