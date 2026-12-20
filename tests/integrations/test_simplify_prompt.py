import json
import subprocess
import sys

import pytest
from aptivi.automation.apply.prompt import builder as prompt
from aptivi.runtime.config import loaders as config_loaders
from aptivi.runtime.config import paths as config_paths
from aptivi.runtime.config import settings as config_settings


def _read_configuration(*, ignore_dotenv: bool = False):
    code = (
        "import json\n"
        "import dotenv\n"
        + ("dotenv.load_dotenv = lambda *a, **k: None\n"
           if ignore_dotenv else "")
        + "from aptivi.runtime.config import paths, settings\n"
        "print(json.dumps([str(paths.APP_DIR), "
        "str(paths.PIPELINE_DB_PATH), "
        "settings.SIMPLIFY_ENABLED, "
        "str(paths.MEMORY_DB_PATH), str(paths.TELEMETRY_DB_PATH)]))\n"
    )

    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "value, expected",
    [(None, False), ("true", True), ("false", False), (" TRUE ", True)],
)
def test_simplify_configuration(
    monkeypatch,
    tmp_path,
    value,
    expected,
):
    monkeypatch.setenv(
        "APTIVI_DIR",
        str(tmp_path),
    )
    monkeypatch.delenv("APTIVI_SIMPLIFY_ENABLED", raising=False)

    if value is not None:
        monkeypatch.setenv("APTIVI_SIMPLIFY_ENABLED", value)
    result = _read_configuration(ignore_dotenv=True)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [
        str(tmp_path),
        str(tmp_path / "db/pipeline.db"),
        expected,
        str(tmp_path / "db/memory.db"),
        str(tmp_path / "db/telemetry.db"),
    ]


def test_simplify_invalid_configuration(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "APTIVI_DIR",
        str(tmp_path),
    )
    monkeypatch.setenv("APTIVI_SIMPLIFY_ENABLED", "yes")
    result = _read_configuration(ignore_dotenv=True)

    assert result.returncode != 0
    assert "APTIVI_SIMPLIFY_ENABLED must be true or false" in result.stderr


def test_simplify_configuration_from_dotenv(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "APTIVI_DIR",
        str(tmp_path),
    )
    monkeypatch.delenv("APTIVI_SIMPLIFY_ENABLED", raising=False)
    (tmp_path / "settings").mkdir(parents=True)
    (tmp_path / "settings" / ".env").write_text(
        "APTIVI_SIMPLIFY_ENABLED=true\n",
        encoding="utf-8",
    )
    result = _read_configuration()

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)[2] is True


def test_environment_overrides_dotenv(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "APTIVI_DIR",
        str(tmp_path),
    )
    monkeypatch.setenv("APTIVI_SIMPLIFY_ENABLED", "false")
    (tmp_path / "settings").mkdir(parents=True)
    (tmp_path / "settings" / ".env").write_text(
        "APTIVI_SIMPLIFY_ENABLED=true\n",
        encoding="utf-8",
    )
    result = _read_configuration()

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)[2] is False


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("dry_run", [False, True])
def test_prompt_selects_completion_workflow(
    monkeypatch,
    tmp_path,
    enabled,
    dry_run,
):
    monkeypatch.setattr(config_settings, "SIMPLIFY_ENABLED", enabled)
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: {},
    )

    monkeypatch.setattr(
        config_loaders,
        "load_blocked_sso",
        lambda: [],
    )
    monkeypatch.setattr(prompt, "load_agent_context", lambda *_: "{}")
    monkeypatch.setattr(
        prompt,
        "load_applicant_knowledge",
        lambda: "",
    )
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n")

    resume_text = tmp_path / "resume.txt"
    resume_text.write_text("Resume text", encoding="utf-8")
    monkeypatch.setattr(config_paths, "RESUME_PATH", resume_text)
    monkeypatch.setattr(config_paths, "RESUME_PDF_PATH", resume)

    job = {
        "title": "Software Engineer",
        "url": "https://example.com/job",
        "tailored_resume_path": str(tmp_path / "obsolete.pdf"),
        "cover_letter_path": str(tmp_path / "obsolete-cover.pdf"),
    }

    profile = {
        "personal": {
            "full_name": "Example Applicant",
            "email": "applicant@example.com",
            "phone": "5550100",
        },
        "work_authorization": {},
        "compensation": {"salary_expectation": 100000},
    }

    text = prompt.build_prompt(
        job,
        worker_dir=tmp_path / "worker",
        dry_run=dry_run,
        profile=profile,
    )

    assert "== FORM COMPLETION POLICY ==" in text
    assert "Complete ONLY outstanding mandatory fields" in text
    assert (
        "Do not verify, audit, compare, rewrite or reconstruct"
        in text
    )

    assert "Once readiness is established, proceed directly" in text
    assert "without a separate audit" in text
    assert "Preserve existing attachments" in text
    assert (
        "Do not generate, tailor, rename, reconstruct or convert documents"
        in text
    )

    assert "Do not compose a cover letter." in text
    assert "Resume text" in text
    assert "obsolete" not in text
    assert "Do not manufacture a new document" in text

    assert "If identity\n  cannot be established" not in text
    assert "PRIMARY AUTOFILL AND COMPLETION" not in text

    if dry_run:
        assert "DRY RUN: Never trigger final submission" in text
        assert "NORMAL MODE: Submit" not in text

    else:
        assert (
            "NORMAL MODE: Submit only when permitted and authorized"
            in text
        )
        assert "DRY RUN: Never trigger final submission" not in text

    if enabled:
        assert "== SIMPLIFY AUTOFILL ==" in text
        assert "simplify/autofill" in text
        assert "SIMPLIFY:<STATUS>" in text
        assert "Autofill This Page" in text
        assert "submission-readiness control" in text
        assert (
            "screenshot is mandatory before native completion"
            in text
        )

        assert (
            "If visual readiness is established, follow step 2"
            in text
        )
        assert "== NATIVE FORM COMPLETION ==" not in text

    else:
        assert "== NATIVE FORM COMPLETION ==" in text
        assert "simplify" not in text.casefold()
        assert "Autofill This Page" not in text
        assert "browser_wait_for" not in text
