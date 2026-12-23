from __future__ import annotations

import json
import threading
from pathlib import Path
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"
DEFAULT_DOWNLOAD_DIR = BASE_DIR / "downloads"

CONFIG_FILE = DATA_DIR / "config.json"
HISTORY_FILE = DATA_DIR / "history.json"
COOKIES_FILE = DATA_DIR / "cookies.txt"

DATA_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


class AppConfig(BaseModel):
    download_dir: str = str(DEFAULT_DOWNLOAD_DIR)
    max_concurrent: int = Field(default=2, ge=1, le=5)
    use_login_when_available: bool = True


_config_lock = threading.Lock()
_cached_config: AppConfig | None = None


def load_config() -> AppConfig:
    global _cached_config
    with _config_lock:
        if _cached_config is not None:
            return _cached_config.model_copy()
        if CONFIG_FILE.exists():
            try:
                raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                cfg = AppConfig(**raw)
            except Exception:
                cfg = AppConfig()
        else:
            cfg = AppConfig()
        # Ensure configured download dir exists (fallback to default if invalid)
        try:
            Path(cfg.download_dir).mkdir(parents=True, exist_ok=True)
        except Exception:
            cfg.download_dir = str(DEFAULT_DOWNLOAD_DIR)
            DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
        _cached_config = cfg
        return cfg.model_copy()


def save_config(cfg: AppConfig) -> AppConfig:
    global _cached_config
    target_dir = Path(cfg.download_dir).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    cfg.download_dir = str(target_dir.resolve())
    with _config_lock:
        tmp = CONFIG_FILE.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(cfg.model_dump(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp.replace(CONFIG_FILE)
        _cached_config = cfg.model_copy()
        return cfg.model_copy()
