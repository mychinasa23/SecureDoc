#!/usr/bin/env python3
"Проверка подписи и сертификата авторства без бота."
import argparse
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
# заглушки: настройки бота здесь не нужны
os.environ.setdefault('BOT_TOKEN', 'cli')
os.environ.setdefault('MASTER_KEY', '00' * 32)

from crypto import signing                                   # noqa: E402
from services import pipeline                                # noqa: E402
from services.certificate import verify_certificate_signature  # noqa: E402

def main() -> int:
    parser = argparse.ArgumentParser(description='Проверка сертификата авторства DocGuard')
    parser.add_argument('file', help='проверяемый файл')
    parser.add_argument('certificate', help='сертификат в формате JSON')
    args = parser.parse_args()

    with open(args.certificate, encoding='utf-8') as f:
        cert = json.load(f)

    ext = os.path.splitext(args.file)[1].lstrip('.').lower()
    ok_all = True

    # 1) подпись из сертификата
    cert_ok = verify_certificate_signature(cert)
    print(f'[{"OK" if cert_ok else "ОШИБКА"}] подпись Ed25519 в сертификате')
    print(f'      отпечаток ключа автора: {cert.get("key_fingerprint")}')
    ok_all &= cert_ok

    # 2) файл побайтно совпадает с копией из сертификата
    with open(args.file, 'rb') as f:
        file_sha = hashlib.sha256(f.read()).hexdigest()
    same = file_sha == cert.get('marked_hash')
    print(f'[{"OK" if same else "--"}] файл совпадает с копией, указанной в сертификате (SHA-256)')

    # 3) содержимое файла соответствует подписанному хэшу
    try:
        module = pipeline._module(ext)
        levels, content_hash = module.extract(args.file)
        content_ok = content_hash.hex() == cert.get('content_hash')
        print(f'[{"OK" if content_ok else "ОШИБКА"}] содержимое соответствует подписанному хэшу')
        ok_all &= content_ok or not same

        # 4) служебный блок внутри файла (если есть) согласован с сертификатом
        struct = next((lv.struct for lv in levels if lv.found and lv.struct), None)
        if struct:
            inside_ok = signing.verify(
                struct['public_key'],
                pipeline.SIG_PREFIX + struct['copy_id'] + content_hash,
                struct['signature'],
            )
            same_key = struct['public_key'].hex() == cert.get('public_key')
            print(f'[{"OK" if inside_ok else "ОШИБКА"}] подпись внутри файла верна')
            print(f'[{"OK" if same_key else "ОШИБКА"}] ключ в файле совпадает с ключом в сертификате')
            ok_all &= inside_ok and same_key
        else:
            print('[--] подписи внутри файла нет (стандартный режим или она удалена)')
    except Exception as error:
        print(f'[ОШИБКА] не удалось разобрать файл: {error}')
        ok_all = False

    print('\nИТОГ:', 'сертификат подтверждён' if ok_all else 'подтвердить не удалось')
    return 0 if ok_all else 1

if __name__ == '__main__':
    sys.exit(main())
