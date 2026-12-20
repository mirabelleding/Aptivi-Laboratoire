import os
from pathlib import Path

from aptivi.runtime.infrastructure.security import private_directory

APP_DIR = Path(
    os.environ.get("APTIVI_DIR") or Path.home() / ".aptivi",
)
DB_DIR = APP_DIR / "db"
SETTINGS_DIR = APP_DIR / "settings"

PIPELINE_DB_PATH = DB_DIR / "pipeline.db"
MEMORY_DB_PATH = DB_DIR / "memory.db"
TELEMETRY_DB_PATH = DB_DIR / "telemetry.db"

PROFILE_PATH = SETTINGS_DIR / "profile.json"
RESUME_PATH = SETTINGS_DIR / "resume.txt"
RESUME_PDF_PATH = SETTINGS_DIR / "resume.pdf"
RESUME_TEX_PATH = SETTINGS_DIR / "resume.tex"
SEARCH_CONFIG_PATH = SETTINGS_DIR / "searches.yaml"
ENV_PATH = SETTINGS_DIR / ".env"

GMAIL_DIR = APP_DIR / "gmail"
GMAIL_CREDENTIALS_PATH = GMAIL_DIR / "credentials.json"
GMAIL_TOKEN_PATH = GMAIL_DIR / "token.json"

LOG_DIR = APP_DIR / "logs"
REVIEW_DIR = APP_DIR / "reviews"

CHROME_WORKER_DIR = APP_DIR / "chrome-workers"
APPLY_WORKER_DIR = APP_DIR / "apply-workers"
PACKAGE_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(__file__).parent / "resources"


def memory_db_path(app_dir: Path) -> Path:
    return app_dir / "db" / MEMORY_DB_PATH.name


def ensure_dirs():
    """Create all required directories."""

    for d in [
        APP_DIR,
        DB_DIR,
        SETTINGS_DIR,
        LOG_DIR,
        CHROME_WORKER_DIR,
        APPLY_WORKER_DIR,
        REVIEW_DIR,
        GMAIL_DIR,
    ]:
        private_directory(d)
