import shutil
from pathlib import Path

from aptivi.config import paths as config_paths


def load_resume_text() -> str:
    return config_paths.RESUME_PATH.read_text(encoding="utf-8")