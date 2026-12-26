#!/usr/bin/env python3
"Показывает, какие уровни маркировки есть в файле и где именно они лежат."
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# 1) Подхватываем .env из корня проекта ДО импорта services.
#    Это критично: иначе pipeline возьмёт заглушку MASTER_KEY и HMAC не сойдётся.
try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, '.env'))
except Exception as e:
    print(f'[!] Не удалось загрузить .env: {e}', file=sys.stderr)

# 2) Заглушки — только если ключа реально нет в окружении.
os.environ.setdefault('BOT_TOKEN', 'demo')
if not os.environ.get('MASTER_KEY'):
    print('[!] MASTER_KEY не найден в .env — используется тестовый ключ-заглушка. '
          'HMAC и подпись могут не сходиться.', file=sys.stderr)
    os.environ['MASTER_KEY'] = '00' * 32

from crypto.signing import key_fingerprint   # noqa: E402
from services import pipeline                # noqa: E402
from services.pipeline import LEVEL_TITLES   # noqa: E402

# Русские названия уровней (для читаемого вывода на видео)
LEVEL_RU = {
    'visible': 'Видимый знак',
    'zero_width': 'Скрытая метка в тексте (нулевая ширина)',
    'core_props': 'Свойства документа (identifier)',
    'custom_xml': 'XML-часть (customXml)',
    'pixels': 'Скрытая метка в пикселях изображения',
    'meta': 'Метаданные файла',
    'trailer': 'Хвост файла',
    'pdf_text': 'Невидимый текст на страницах PDF',
    'attachment': 'Вложенный файл',
    'hidden_sheet': 'Скрытый лист',
    'zw_struct': 'Скрытая строка',
}

WHERE = {
    'visible': {
        'docx': 'колонтитулы: word/header*.xml, фигура DG_WM_*',
        'pdf': 'отдельный поток на каждой странице (подложка поверх содержимого)',
        'xlsx': 'верхний и нижний колонтитулы листов',
        'pptx': 'фигура DG_WM на каждом слайде',
        'txt': 'строки «[DocGuard] …» в начале и в конце файла',
    },
    'zero_width': {
        'docx': 'тексты абзацев и ячеек: невидимые символы U+200B / U+200C / U+200D',
        'xlsx': 'тексты ячеек: невидимые символы',
        'pptx': 'тексты на слайдах: невидимые символы',
        'txt': 'строки текста: невидимые символы',
    },
    'core_props': {
        'docx': 'docProps/core.xml, поле identifier',
        'xlsx': 'docProps/core.xml, поле identifier',
        'pptx': 'docProps/core.xml, поле identifier',
    },
    'custom_xml': {
        'docx': 'customXml/dgitem1.xml (метка и подпись)',
        'pptx': 'customXml/dgitem1.xml (метка и подпись)',
    },
    'hidden_sheet': {'xlsx': 'скрытый лист DG_META, ячейка A1'},
    'pdf_text': {'pdf': 'невидимый текст на страницах (режим отрисовки 3)'},
    'meta': {
        'pdf': 'метаданные документа, поле /DGMark',
        'png': 'служебный блок dgWm',
        'jpg': 'сегмент APP15 и комментарий JPEG',
    },
    'attachment': {'pdf': 'вложенный файл docguard.json'},
    'pixels': {
        'png': 'сами пиксели: блоки 8x8, квантование коэффициента ДКП',
        'jpg': 'сами пиксели: блоки 8x8, квантование коэффициента ДКП',
    },
    'trailer': {
        'png': 'после конца файла, маркер DGTR1',
        'jpg': 'после конца файла, маркер DGTR1',
    },
    'zw_struct': {'txt': 'последняя строка файла из невидимых символов'},
}

def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    for path in sys.argv[1:]:
        print('=' * 72)
        if not os.path.isfile(path):
            print(f'Файл не найден: {path}')
            continue

        ext = os.path.splitext(path)[1].lstrip('.').lower()
        try:
            report = pipeline.inspect_file(ext, path)
        except Exception as e:
            print(f'Ошибка при обработке {path}: {e}')
            continue

        print(f'Файл: {os.path.basename(path)}   формат: {ext.upper()}')
        print(f'Вердикт: {report.verdict_text}')
        if report.copy_id:
            print(f'Копия: {report.copy_id}')
            if report.mac_ok is not None:
                print('HMAC метки:', 'верен' if report.mac_ok else 'НЕ совпадает с содержимым')
            if report.sig_ok is not None:
                print('Подпись Ed25519:', 'верна' if report.sig_ok else 'НЕ сходится')
            if report.public_key:
                print('Ключ автора (отпечаток):', key_fingerprint(report.public_key))

        print()
        print('Уровни и где они лежат:')
        expected = getattr(report, 'expected', None) or []
        found = set(getattr(report, 'found_levels', []) or [])

        names = expected + [n for n in found if n not in expected]
        for name in names:
            mark = '[OK]' if name in found else '[--]'
            title = LEVEL_RU.get(name) or LEVEL_TITLES.get(name, name)
            where = WHERE.get(name, {}).get(ext, '')
            print(f' {mark} {title}')
            if where:
                print(f'       где: {where}')

        for note in getattr(report, 'notes', []) or []:
            print(f'* {note}')

    return 0

if __name__ == '__main__':
    sys.exit(main())