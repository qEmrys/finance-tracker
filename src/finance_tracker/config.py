"""Settings from `.env` in the project root; environment variables take precedence."""

import logging
import os
import sys
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_NAME = "finance.sqlite3"
LOG_NAME = "finance-tracker.log"
RULES_NAME = "category_rules.toml"
LOG_MAX_BYTES = 1_000_000
LOG_BACKUPS = 3


@dataclass(frozen=True)
class Settings:
    mono_token: str
    data_dir: Path
    rules_path: Path | None
    """None when no rules file is configured and the default one does not exist."""

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_NAME


def load_settings(root: Path = PROJECT_ROOT) -> Settings:
    env = _read_env_file(root / ".env") | os.environ
    data_dir = root / (env.get("DATA_DIR") or "data")
    configured_rules = env.get("CATEGORY_RULES")
    rules_path = root / configured_rules if configured_rules else data_dir / RULES_NAME
    if not configured_rules and not rules_path.exists():
        rules_path = None
    return Settings(mono_token=env.get("MONO_TOKEN", ""), data_dir=data_dir, rules_path=rules_path)


def setup_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(data_dir / LOG_NAME, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8")
    ]
    # pythonw.exe, used by the scheduled task, has no stderr.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    # httpx logs full URLs at INFO, and statement URLs contain account ids.
    logging.getLogger("httpx").setLevel(logging.WARNING)


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    # utf-8-sig: Notepad may save the file with a BOM.
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, separator, value = line.strip().partition("=")
        if separator and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("\"'")
    return values
