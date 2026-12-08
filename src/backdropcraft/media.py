import hashlib
import json
from urllib.parse import quote

from .errors import AppError
from .storage import display_name, read_import


def registered_media(store, media_id: str, download: bool = False):
    with store.connect() as connection:
        row = connection.execute("SELECT * FROM output_media WHERE id = ?", (media_id,)).fetchone()
    if row is None:
        if download:
            raise AppError("INVALID_REQUEST", "输入缩略图不提供成品下载，请等待处理完成。", 422)
        data = store.read_media(media_id)
        return data, {
            "ETag": '"' + hashlib.sha256(data).hexdigest() + '"',
            "Content-Disposition": "inline",
        }
    metadata = json.loads(row["metadata"])
    if download and row["kind"] != "output_content":
        raise AppError("INVALID_REQUEST", "仅完整成品可另存副本。", 422)
    maximum = store.settings.output_pixels * 5 + 1024 * 1024
    try:
        data, _, identity = read_import(
            row["path"], min(metadata["bytes"], maximum), with_identity=True
        )
        if (
            identity != {"device": metadata["device"], "inode": metadata["inode"]}
            or len(data) != metadata["bytes"]
            or hashlib.sha256(data).hexdigest() != metadata["sha256"]
        ):
            raise AppError("MEDIA_UNAVAILABLE", "登记的图片已改变或被移除，历史记录仍保留。", 410)
    except (AppError, OSError) as error:
        raise AppError(
            "MEDIA_UNAVAILABLE", "登记的图片已改变或被移除，历史记录仍保留。", 410
        ) from error
    disposition = "inline"
    if download:
        name = quote(display_name(metadata.get("filename")), safe="")
        disposition = f"attachment; filename=output.png; filename*=UTF-8''{name}"
    return data, {"ETag": '"' + metadata["sha256"] + '"', "Content-Disposition": disposition}
