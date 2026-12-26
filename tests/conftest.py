import os
import sys

# корень проекта в пути импорта, чтобы работал и обычный запуск pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# тестовые значения, если .env не заполнен (настоящий .env не перезаписывается)
os.environ.setdefault('BOT_TOKEN', 'test-token')
os.environ.setdefault('MASTER_KEY', '00' * 32)
