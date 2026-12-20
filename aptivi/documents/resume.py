from __future__ import annotations

import logging
import re
import shutil
import subprocess
from pathlib import Path

from aptivi.runtime.config import paths as config_paths

log = logging.getLogger(__name__)


def _normalize_text(text: str) -> str:
    """Collapse excessive whitespace while preserving paragraph breaks."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


def extract_text_from_latex(tex: str) -> str:
    """
    Best-effort LaTeX to plain-text conversion.

    Uses pandoc when available. Falls back to a lightweight regex-based
    stripper so AI stages still have a usable resume text file.
    """
    pandoc = shutil.which("pandoc")

    if pandoc:
        try:
            proc = subprocess.run(
                [pandoc, "-f", "latex", "-t", "plain", "--wrap=none"],
                input=tex,
                text=True,
                capture_output=True,
                check=True,
            )

            return _normalize_text(proc.stdout)

        except subprocess.CalledProcessError:
            log.debug("pandoc LaTeX extraction failed", exc_info=True)

    text = tex
    text = re.sub(r"(?m)^%.*$", "", text)
    text = re.sub(
        r"\\documentclass(?:\[[^\]]*\])?\{[^}]*\}",
        "",
        text,
    )
    text = re.sub(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\}", "", text)

    text = re.sub(
        r"\\begin\{(?:document|center|flushleft|flushright)\}",
        "\n",
        text,
    )

    text = re.sub(
        r"\\end\{(?:document|center|flushleft|flushright)\}",
        "\n",
        text,
    )
    text = re.sub(r"\\section\*?\{([^}]*)\}", r"\n\1\n", text)
    text = re.sub(r"\\subsection\*?\{([^}]*)\}", r"\n\1\n", text)
    text = re.sub(r"\\subsubsection\*?\{([^}]*)\}", r"\n\1\n", text)
    text = re.sub(r"\\textbf\{([^}]*)\}", r"\1", text)

    text = re.sub(r"\\textit\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\emph\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\href\{[^}]*\}\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\url\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\item\s*", "\n- ", text)

    text = re.sub(r"\\begin\{(?:itemize|enumerate)\}", "\n", text)
    text = re.sub(r"\\end\{(?:itemize|enumerate)\}", "\n", text)
    text = re.sub(r"\\\\", "\n", text)
    text = re.sub(
        r"\\[a-zA-Z@]+(?:\[[^\]]*\])?(?:\{[^}]*\})*",
        "",
        text,
    )
    text = re.sub(r"\$[^$]*\$", "", text)
    text = re.sub(r"[{}]", "", text)

    return _normalize_text(text)


def load_resume_text() -> str:
    """
    Load the base resume text for AI stages.

    Prefers `resume.txt`, then falls back to a LaTeX source by extracting
    plain text from it.
    """

    if config_paths.RESUME_PATH.is_file():
        return config_paths.RESUME_PATH.read_text(encoding="utf-8")

    if config_paths.RESUME_TEX_PATH.is_file():
        return extract_text_from_latex(
            config_paths.RESUME_TEX_PATH.read_text(encoding="utf-8"),
        )

    raise FileNotFoundError(
        "Resume not found. Expected "
        f"{config_paths.RESUME_PATH} or {config_paths.RESUME_TEX_PATH}."
    )

def ingest_resume_source(src: Path) -> dict[str, Path]:
    """
    Copy a source resume into the Aptivi profile directory.

    Returns a mapping of artifact name to written path.
    """
    src = Path(src).expanduser().resolve()

    if not src.is_file():
        raise FileNotFoundError(src)

    artifacts: dict[str, Path] = {}
    suffix = src.suffix.lower()

    if suffix == ".txt":
        if src != config_paths.RESUME_PATH.resolve():
            shutil.copy2(src, config_paths.RESUME_PATH)
        artifacts["resume_txt"] = config_paths.RESUME_PATH

    elif suffix == ".pdf":
        if src != config_paths.RESUME_PDF_PATH.resolve():
            shutil.copy2(src, config_paths.RESUME_PDF_PATH)
        artifacts["resume_pdf"] = config_paths.RESUME_PDF_PATH

    elif suffix == ".tex":
        if src != config_paths.RESUME_TEX_PATH.resolve():
            shutil.copy2(src, config_paths.RESUME_TEX_PATH)
        artifacts["resume_tex"] = config_paths.RESUME_TEX_PATH

        extracted = extract_text_from_latex(
            src.read_text(encoding="utf-8"),
        )
        config_paths.RESUME_PATH.write_text(
            extracted + "\n",
            encoding="utf-8",
        )
        artifacts["resume_txt"] = config_paths.RESUME_PATH

    else:
        raise ValueError(
            "Unsupported resume format. Use .txt, .pdf, or .tex.",
        )

    return artifacts
