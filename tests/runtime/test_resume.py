import pytest

from aptivi.config import paths as config_paths
from aptivi.runtime.resume import ingest_resume_source, load_resume_text


@pytest.fixture
def resume_paths(tmp_path, monkeypatch):
    settings = tmp_path / "settings"
    settings.mkdir()
    text = settings / "resume.txt"
    pdf = settings / "resume.pdf"
    monkeypatch.setattr(config_paths, "RESUME_PATH", text)
    monkeypatch.setattr(config_paths, "RESUME_PDF_PATH", pdf)

    return text, pdf


@pytest.mark.parametrize(
    ("suffix", "key", "content"),
    [
        (".txt", "resume_txt", b"Applicant\n\nExperience\n"),
        (".pdf", "resume_pdf", b"%PDF-1.4\n"),
    ],
)
def test_import_preserves_source(
    tmp_path, resume_paths, suffix, key, content,
):
    text, pdf = resume_paths
    source = tmp_path / f"applicant{suffix}"
    source.write_bytes(content)
    destination = text if suffix == ".txt" else pdf

    assert ingest_resume_source(source) == {key: destination}
    assert destination.read_bytes() == content
    assert ingest_resume_source(destination) == {key: destination}


def test_load_text_without_conversion(resume_paths):
    text, pdf = resume_paths
    pdf.write_bytes(b"%PDF-1.4\n")
    text.with_suffix(".tex").write_text("Obsolete LaTeX")

    with pytest.raises(FileNotFoundError):
        load_resume_text()

    content = "Applicant\n\n\nExperience\n"
    text.write_text(content, encoding="utf-8")
    assert load_resume_text() == content


def test_reject_latex_source(tmp_path, resume_paths):
    source = tmp_path / "applicant.tex"
    source.write_text("LaTeX source", encoding="utf-8")

    with pytest.raises(ValueError, match=r"Use \.txt or \.pdf"):
        ingest_resume_source(source)

    assert not any(path.exists() for path in resume_paths)


def test_reject_missing_source(tmp_path, resume_paths):
    with pytest.raises(FileNotFoundError):
        ingest_resume_source(tmp_path / "missing.txt")
