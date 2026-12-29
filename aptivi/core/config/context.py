import os
from pathlib import Path

from dotenv import load_dotenv

from ..security import ensure_private_directory

PACKAGE_DIR = Path(__file__).resolve().parents[2]
CONFIG_DIR = Path(__file__).resolve().parent

APP_DIR = Path(
    os.environ.get("APTIVI_DIR") or Path.home() / ".aptivi",
)
ENV_PATH = APP_DIR / ".env"
DB_DIR = APP_DIR / "db"
SETTINGS_DIR = APP_DIR / "settings"

PIPELINE_DB_PATH = DB_DIR / "pipeline.db"
MEMORY_DB_PATH = DB_DIR / "memory.db"
TELEMETRY_DB_PATH = DB_DIR / "telemetry.db"

PROFILE_PATH = SETTINGS_DIR / "profile.yaml"
RESUME_PATH = SETTINGS_DIR / "resume.txt"
RESUME_PDF_PATH = SETTINGS_DIR / "resume.pdf"
VACANCY_CONFIG_PATH = SETTINGS_DIR / "vacancy.yaml"
APPLICATION_CONFIG_PATH = SETTINGS_DIR / "application.yaml"

GMAIL_DIR = APP_DIR / "gmail"
GMAIL_CREDENTIALS_PATH = GMAIL_DIR / "credentials.json"
GMAIL_TOKEN_PATH = GMAIL_DIR / "token.json"

LOG_DIR = APP_DIR / "logs"
REVIEW_DIR = APP_DIR / "reviews"

CHROME_WORKER_DIR = APP_DIR / "chrome-workers"
APPLY_WORKER_DIR = APP_DIR / "apply-workers"


def initialize_directories():
    for path in [
        APP_DIR,
        DB_DIR,
        SETTINGS_DIR,
        LOG_DIR,
        CHROME_WORKER_DIR,
        APPLY_WORKER_DIR,
        REVIEW_DIR,
        GMAIL_DIR,
    ]:
        ensure_private_directory(path)


def initialize_runtime() -> None:
    load_dotenv(ENV_PATH)
    initialize_directories()