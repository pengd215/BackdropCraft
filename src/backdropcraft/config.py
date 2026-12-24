from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    port: int = 8765
    upload_bytes: int = 25 * 1024 * 1024
    input_pixels: int = 24_000_000
    output_pixels: int = 48_000_000
    session_seconds: int = 86_400
    bootstrap_seconds: int = 300
    model_selection: str | None = None
    model_dir: Path | None = None
    acknowledge_experimental: bool = False
    frontend_dir: Path | None = None
    show_model_setup: bool = False

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"
