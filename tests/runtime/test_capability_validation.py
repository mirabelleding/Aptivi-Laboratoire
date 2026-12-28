from types import SimpleNamespace

import pytest

from aptivi.config import selection
from aptivi.config.schemas import ConfigError, SearchConfig, validate_config
from aptivi.ml.agents.backends import get_agent_backend
from aptivi.ml.llm import providers
from aptivi.runtime import capabilities


@pytest.mark.parametrize("value", ["", "codx", "automatic"])
def test_invalid_explicit_backend_does_not_fall_back(monkeypatch, value):
    monkeypatch.setenv("APTIVI_AGENT", value)
    monkeypatch.setattr(selection, "load_env", lambda: None)
    monkeypatch.setattr(selection.shutil, "which", lambda _: "/bin/claude")

    with pytest.raises(ConfigError):
        selection.get_agent_backend_name()

    monkeypatch.setenv("APTIVI_AGENT", "claude")

    with pytest.raises(ConfigError):
        get_agent_backend(value)


@pytest.mark.parametrize("value", ["", "gpt", "cluade"])
def test_invalid_provider_does_not_fall_back(monkeypatch, value):
    monkeypatch.setenv("LLM_PROVIDER", value)
    monkeypatch.setenv("OPENAI_API_KEY", "configured")

    with pytest.raises(ConfigError):
        providers.provider_name()


def test_capabilities_share_codex_login_probe(monkeypatch):
    probes = []
    monkeypatch.setattr(capabilities.config_environment, "load_env", lambda: None)
    monkeypatch.setenv("LLM_PROVIDER", "codex")
    monkeypatch.setenv("APTIVI_AGENT", "codex")
    monkeypatch.setattr(
        capabilities.shutil,
        "which",
        lambda name: None if name == "npx" else f"/bin/{name}",
    )
    monkeypatch.setattr(
        capabilities.runtime_browser,
        "get_chrome_path",
        lambda: "/bin/chrome",
    )

    def login(*args, **kwargs):
        probes.append(args)

        return SimpleNamespace(returncode=0, stdout="Logged in", stderr="")

    monkeypatch.setattr(capabilities.subprocess, "run", login)
    report = capabilities.assess_capabilities()

    assert report.preparation.available
    assert len(probes) == 1
    assert report.tier == 2
    assert not next(check for check in report.application if "npx" in check.name).available

    with pytest.raises(SystemExit):
        capabilities.check_tier(3, "apply")


@pytest.mark.parametrize("weights", [
    {"suitability": 0.4, "desirability": 0.4},
    {"suitability": 1.1, "desirability": -0.1},
    {"suitability": 1.0},
    {"suitability": True, "desirability": 0.0},
])
def test_weight_validation_at_yaml_boundary(weights):
    with pytest.raises(ConfigError):
        validate_config(
            {"scoring": {"weights": weights, "candidate_preferences": "Python"}},
            SearchConfig,
            "searches.yaml",
        )


def test_explicit_chrome_path_does_not_fall_back(monkeypatch, tmp_path):
    from aptivi.runtime import browser

    monkeypatch.setenv("CHROME_PATH", str(tmp_path))
    monkeypatch.setattr(browser.shutil, "which", lambda _: "/bin/chrome")

    with pytest.raises(FileNotFoundError, match="CHROME_PATH"):
        browser.get_chrome_path()
