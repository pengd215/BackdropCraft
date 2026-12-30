import argparse
import hashlib
import http.client
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from .errors import AppError
from .paths import checked_local_path
from .storage import read_import

_COMMON = {
    "adapter_version": "rembg-2.0.89",
    "upstream_license": "Apache-2.0",
    "license_evidence": "https://github.com/xuebinqin/U-2-Net/issues/208#issuecomment-847883906",
    "license_url": "https://github.com/xuebinqin/U-2-Net/blob/ac7e1c817ecab7c7dff5ce6b1abba61cd213ff29/LICENSE",
    "conversion_provenance": "incomplete",
    "sha256_provenance": "locally-computed-after-upstream-md5-and-size-verification",
    "experimental_only": True,
    "input_size": [320, 320],
    "input_shape": [1, 3, 320, 320],
    "output_shape": [1, 1, 320, 320],
    "normalize_mean": [0.485, 0.456, 0.406],
    "normalize_std": [0.229, 0.224, 0.225],
    "postprocess": "minmax",
    "threads": 1,
    "installer_payload": True,
}

U2NETP = {
    "model_id": "u2netp-rembg-v0.0.0",
    "selection": "u2netp",
    "filename": "u2netp.onnx",
    "bytes": 4574861,
    "sha256": "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8",
    "upstream_md5": "8e83ca70e441ab06c318d82300c84806",
    "source_url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
    "asset_api_url": "https://api.github.com/repos/danielgatis/rembg/releases/assets/85857953",
    **_COMMON,
}

U2NET = {
    "model_id": "u2net-rembg-v0.0.0",
    "selection": "u2net",
    "filename": "u2net.onnx",
    "bytes": 175997641,
    "sha256": "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491",
    "upstream_md5": "60024c5c889badc19c04ad937298a77b",
    "source_url": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx",
    "asset_api_url": "https://api.github.com/repos/danielgatis/rembg/releases/assets/85857932",
    **_COMMON,
}

BIREFNET_LITE = {
    "model_id": "birefnet-lite-rembg-v0.0.0",
    "selection": "birefnet-lite",
    "filename": "BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx",
    "bytes": 224005088,
    "sha256": "5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333",
    "upstream_md5": "4fab47adc4ff364be1713e97b7e66334",
    "source_url": (
        "https://github.com/danielgatis/rembg/releases/download/v0.0.0/"
        "BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx"
    ),
    "asset_api_url": "https://api.github.com/repos/danielgatis/rembg/releases/assets/188373238",
    "upstream_license": "MIT",
    "license_evidence": "https://github.com/ZhengPeng7/BiRefNet#commercial-use-of-the-released-weights",
    "license_url": "https://github.com/ZhengPeng7/BiRefNet/blob/main/LICENSE",
    "license_notice": "BiRefNet (MIT): https://github.com/ZhengPeng7/BiRefNet",
    "conversion_provenance": "rembg-release-onnx",
    "sha256_provenance": "locally-computed-after-upstream-md5-and-size-verification",
    "experimental_only": True,
    "input_size": [1024, 1024],
    "input_shape": [1, 3, 1024, 1024],
    "output_shape": [1, 1, 1024, 1024],
    "normalize_mean": [0.485, 0.456, 0.406],
    "normalize_std": [0.229, 0.224, 0.225],
    "postprocess": "sigmoid_minmax",
    "threads": 4,
    "installer_payload": False,
}

MODEL_SPECS: dict[str, dict] = {
    "u2netp": U2NETP,
    "u2net": U2NET,
    "birefnet-lite": BIREFNET_LITE,
}
# Ordered as the launcher presents them: best quality first, fastest last.
MODEL_SELECTIONS: tuple[str, ...] = ("u2net", "birefnet-lite", "u2netp")


def model_spec(selection: str) -> dict:
    try:
        spec = MODEL_SPECS[selection]
    except KeyError:
        raise AppError(
            "MODEL_NOT_SUPPORTED",
            "只支持显式选择本机已核验的模型 u2net、birefnet-lite 或 u2netp，不自动回退。",
            422,
        ) from None
    return dict(spec)


def matches_spec(model_dir: Path, selection: str) -> bool:
    """Stream-hash a candidate file; a mismatch never raises into the launcher path."""
    spec = model_spec(selection)
    try:
        target = checked_local_path(Path(model_dir) / spec["filename"], must_exist=False)
    except AppError:
        return False
    if not target.is_file():
        return False
    try:
        if target.stat().st_size != spec["bytes"]:
            return False
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == spec["sha256"]


def available_models(model_dir: Path) -> list[str]:
    return [name for name in MODEL_SELECTIONS if matches_spec(model_dir, name)]


def verified_model_bytes(model_dir: Path, selection: str) -> bytes:
    spec = model_spec(selection)
    root = checked_local_path(model_dir, must_exist=False)
    try:
        content, _ = read_import(str(root / spec["filename"]), spec["bytes"])
    except AppError as error:
        code = "MODEL_NOT_READY" if error.code == "PATH_NOT_FOUND" else "MODEL_INTEGRITY_FAILED"
        raise AppError(code, "实验模型缺失或无法安全读取，请使用独立安装命令核验。", 503) from error
    if len(content) != spec["bytes"] or hashlib.sha256(content).hexdigest() != spec["sha256"]:
        raise AppError(
            "MODEL_INTEGRITY_FAILED", "模型摘要与固定版本不符，不会加载或自动下载替代。", 503
        )
    return content


def _download_response(spec):
    """Prefer the public release link. Fall back only before receiving a file."""
    headers = {
        "Accept": "application/octet-stream",
        "User-Agent": "BackdropCraft-local-model-installer",
    }
    try:
        return urllib.request.urlopen(
            urllib.request.Request(spec["source_url"], headers=headers), timeout=30
        )
    except urllib.error.HTTPError as error:
        error.close()
        if error.code not in (403, 404, 429, 500, 502, 503, 504):
            raise
    headers["X-GitHub-Api-Version"] = "2022-11-28"
    return urllib.request.urlopen(
        urllib.request.Request(spec["asset_api_url"], headers=headers), timeout=30
    )


def install_model(
    model_dir: Path,
    selection: str,
    *,
    acknowledge_experimental: bool,
    progress: Callable[[int], None] | None = None,
    before_publish: Callable[[], None] | None = None,
) -> dict:
    spec = model_spec(selection)
    if not acknowledge_experimental:
        raise AppError(
            "MODEL_ACKNOWLEDGEMENT_REQUIRED",
            "该 ONNX 转换链尚未完整核验，仅供本地实验，需明确确认。",
            422,
        )
    root = checked_local_path(model_dir, must_exist=False)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise AppError("MODEL_INSTALL_FAILED", "无法创建本地模型目录。", 503) from error
    checked_local_path(root)
    target = checked_local_path(root / spec["filename"], must_exist=False)
    if target.exists():
        verified_model_bytes(root, selection)
        return {**spec, "already_installed": True}
    temporary = checked_local_path(
        root / f".{spec['filename']}.{uuid4().hex}.download", must_exist=False
    )
    written = False
    identity = None
    try:
        with _download_response(spec) as response:
            if not response.url.startswith("https://"):
                raise AppError("MODEL_DOWNLOAD_FAILED", "模型下载必须保持 HTTPS。", 503)
            digest = hashlib.sha256()
            written_bytes = 0
            with temporary.open("xb") as stream:
                written = True
                info = os.fstat(stream.fileno())
                identity = (info.st_dev, info.st_ino)
                while written_bytes <= spec["bytes"]:
                    chunk = response.read(min(64 * 1024, spec["bytes"] + 1 - written_bytes))
                    if not chunk:
                        break
                    digest.update(chunk)
                    written_bytes += len(chunk)
                    stream.write(chunk)
                    if progress:
                        progress(written_bytes)
                stream.flush()
                os.fsync(stream.fileno())
        if written_bytes != spec["bytes"] or digest.hexdigest() != spec["sha256"]:
            raise AppError("MODEL_INTEGRITY_FAILED", "下载结果与固定模型摘要不符，未安装。", 503)
        checked_local_path(root)
        checked_local_path(temporary)
        checked_local_path(target, must_exist=False)
        if before_publish:
            before_publish()
        os.link(temporary, target)
        verified_model_bytes(root, selection)
        return {**spec, "already_installed": False}
    except FileExistsError as error:
        raise AppError(
            "MODEL_INSTALL_CONFLICT", "模型位置已被占用，未覆盖，请重新核验。", 409
        ) from error
    except (urllib.error.URLError, TimeoutError, http.client.HTTPException) as error:
        raise AppError(
            "MODEL_DOWNLOAD_FAILED", "模型下载失败，请检查网络后重试，或选择本机已有的模型。", 503
        ) from error
    except OSError as error:
        raise AppError(
            "MODEL_INSTALL_FAILED", "模型无法安全写入本地目录，未覆盖既有文件。", 503
        ) from error
    finally:
        if written:
            try:
                checked_local_path(temporary)
                info = temporary.lstat()
                if identity == (info.st_dev, info.st_ino):
                    temporary.unlink()
            except (OSError, AppError):
                pass


def main() -> None:
    parser = argparse.ArgumentParser(description="显式安装/核验实验模型；推理本身从不自动下载")
    parser.add_argument("action", choices=["install", "check"])
    parser.add_argument("--model", required=True, choices=list(MODEL_SELECTIONS))
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--acknowledge-experimental", action="store_true")
    args = parser.parse_args()
    try:
        directory = args.model_dir.absolute()
        if args.action == "install":
            result = install_model(
                directory, args.model, acknowledge_experimental=args.acknowledge_experimental
            )
        else:
            verified_model_bytes(directory, args.model)
            result = {**model_spec(args.model), "integrity_verified": True}
        print(json.dumps(result, ensure_ascii=False))
    except AppError as error:
        print(json.dumps(error.payload(f"req_{uuid4().hex}"), ensure_ascii=False), file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
