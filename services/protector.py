import asyncio
import os
from dataclasses import dataclass

from config import temp_dir
from crypto.keystore import get_user_keys
from crypto.payload import new_copy_id
from database import append_registry, save_document
from services import pipeline
from services.pipeline import MarkContext
from utils import compute_sha256, safe_filename

@dataclass
class ProtectResult:
    output_path: str
    output_name: str
    copy_id: str
    sha256: str
    levels: list[str]
    mode: str
    registry_entry: dict

# полный цикл защиты одного файла: метки, запись в БД и в реестр авторства
async def protect_file(
    user_id: int,
    input_path: str,
    original_name: str,
    ext: str,
    visible_text: str,
    strong: bool,
    recipient: str | None = None,
    original_hash: str | None = None,
) -> ProtectResult:
    private_key, public_key = await get_user_keys(user_id)
    copy_id = new_copy_id()
    original_hash = original_hash or compute_sha256(input_path)

    stem, suffix = os.path.splitext(safe_filename(original_name))
    tag = ''
    if recipient:
        tag = '_' + safe_filename(recipient).replace(' ', '_')[:20]
    output_name = f'wm_{stem}{tag}{suffix}'
    output_path = os.path.join(temp_dir, f'{user_id}_{copy_id.hex()}_{output_name}')

    ctx = MarkContext(copy_id, visible_text, private_key, public_key, strong)
    marks = await asyncio.to_thread(pipeline.protect, ext, input_path, output_path, ctx)

    sha256 = compute_sha256(output_path)
    levels = pipeline.expected_levels(ext, strong)
    mode = 'strong' if strong else 'standard'

    await save_document(
        user_id=user_id,
        filename=output_name,
        file_format=ext,
        watermark_text=visible_text,
        sha256_hash=sha256,
        status='watermarked',
        doc_uuid=copy_id.hex(),
        recipient=recipient,
        mode=mode,
        levels=','.join(levels),
        content_hash=marks.content_hash.hex(),
        original_hash=original_hash,
    )
    entry = await append_registry(
        owner_id=user_id,
        copy_id=copy_id.hex(),
        original_hash=original_hash,
        marked_hash=sha256,
        content_hash=marks.content_hash.hex(),
        signature=marks.signature.hex(),
        public_key=public_key.hex(),
    )
    return ProtectResult(output_path, output_name, copy_id.hex(), sha256, levels, mode, entry)
