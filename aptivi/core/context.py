import os
from pathlib import Path

from dotenv import load_dotenv

from .security import ensure_private_directory

PACKAGE_DIR = Path(__file__).resolve().parents[1]
PACKAGE_CONFIG_DIR = PACKAGE_DIR / "core" / "config"

APP_DIR = Path(
    os.environ.get("APTIVI_DIR") or Path.home() / ".aptivi",
)
DOTENV_PATH = APP_DIR / ".env"
DB_DIR = APP_DIR / "db"
RUNTIME_CONFIG_DIR = APP_DIR / "config"

PIPELINE_DB_PATH = DB_DIR / "pipeline.db"
MEMORY_DB_PATH = DB_DIR / "memory.db"
TELEMETRY_DB_PATH = DB_DIR / "telemetry.db"

SOURCES_TEMPLATE_PATH = PACKAGE_CONFIG_DIR / "sources.yaml"
SOURCES_CONFIG_PATH = RUNTIME_CONFIG_DIR / SOURCES_TEMPLATE_PATH.name

PROFILE_PATH = RUNTIME_CONFIG_DIR / "profile.yaml"
RESUME_TXT_PATH = RUNTIME_CONFIG_DIR / "resume.txt"
RESUME_PDF_PATH = RUNTIME_CONFIG_DIR / "resume.pdf"
VACANCY_CONFIG_PATH = RUNTIME_CONFIG_DIR / "vacancy.yaml"
APPLICATION_CONFIG_PATH = RUNTIME_CONFIG_DIR / "application.yaml"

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
        RUNTIME_CONFIG_DIR,
        LOG_DIR,
        CHROME_WORKER_DIR,
        APPLY_WORKER_DIR,
        REVIEW_DIR,
        GMAIL_DIR,
    ]:
        ensure_private_directory(path)


def initialize_runtime() -> None:
    load_dotenv(DOTENV_PATH, interpolate=False)
    initialize_directories()