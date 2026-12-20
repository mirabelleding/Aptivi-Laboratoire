import shutil
from pathlib import Path

from aptivi.config import paths as config_paths


def load_resume_text() -> str:
    return config_paths.RESUME_PATH.read_text(encoding="utf-8")


def ingest_resume_source(src: Path) -> dict[str, Path]:
    src = Path(src).expanduser().resolve()

    if not src.is_file():
        raise FileNotFoundError(src)
    suffix = src.suffix.lower()

    if suffix == ".txt":
        name, destination = "resume_txt", config_paths.RESUME_PATH

    elif suffix == ".pdf":
        name, destination = "resume_pdf", config_paths.RESUME_PDF_PATH

    else:
        raise ValueError("Unsupported resume format. Use .txt or .pdf.")

    if src != destination.resolve():
        shutil.copy2(src, destination)

    return {name: destination}
