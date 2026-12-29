from pathlib import Path

import pytest
import yaml
from aptivi.core import context, loaders
from aptivi.core.config.schemas import (
    ApplicationConfig,
    EnvironmentSettings,
    ProfileConfig,
    SourcesConfig,
    VacancyConfig,
)
from aptivi.core.exceptions import ConfigError


@pytest.fixture
def source_config():
    return {
        "workday": {
            "example": {
                "name": "Example",
                "tenant": "example",
                "site_id": "External",
                "base_url": "https://example.wd1.myworkdayjobs.com",
            },
        },
        "greenhouse": {
            "example": {"name": "Example"},
            "disabled": {"name": "Disabled", "enabled": False},
        },
        "lever": {},
        "ashby": {},
        "smartextract": [
            {
                "name": "Example",
                "url": "https://example.org/jobs",
                "type": "static",
            },
        ],
        "blocked": {
            "sites": ["example.org"],
            "url_patterns": ["%example.org/out%"],
        },
        "blocked_sso": ["login.example.org"],
        "base_urls": {"Example": "https://example.org"},
    }


@pytest.fixture
def clean_environment(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    monkeypatch.setattr(context, "DOTENV_PATH", path)

    for name, field in EnvironmentSettings.model_fields.items():
        monkeypatch.delenv(field.alias or name, raising=False)

    return path


def test_validate_config_returns_typed_model():
    result = loaders.validate_config(
        {"discovery": {"workers": 4}},
        VacancyConfig,
        "vacancy.yaml",
    )

    assert type(result) is VacancyConfig
    assert result.discovery.workers == 4
    assert result.discovery.max_retries == 2


def test_validate_config_reports_nested_errors_without_inputs():
    secret = "synthetic-secret-password"
    data = {
        "portal_credentials": {
            "password": [secret],
        },
        "personal": {
            "full_name": "Example",
            "email": [secret],
        },
    }

    with pytest.raises(ConfigError) as err:
        loaders.validate_config(data, ProfileConfig, "profile.yaml")

    message = str(err.value)

    assert "profile.yaml:" in message
    assert "portal_credentials.password:" in message
    assert "personal.email:" in message

    assert secret not in message
    assert err.value.__suppress_context__


@pytest.mark.parametrize("data", [None, [], "not a mapping"])
def test_validate_config_reports_root_error(data):
    with pytest.raises(ConfigError, match="profile.yaml: root:"):
        loaders.validate_config(data, ProfileConfig, "profile.yaml")


def test_load_text_file_preserves_content(tmp_path):
    path = tmp_path / "resume.txt"
    text = "Résumé\nPython and SQL\n"
    path.write_text(text, encoding="utf-8")

    assert loaders.load_text_file(path) == text


def test_load_text_file_reports_missing_file(tmp_path):
    path = tmp_path / "missing.txt"

    with pytest.raises(FileNotFoundError) as err:
        loaders.load_text_file(path)

    assert str(path) in str(err.value)
    assert "aptivi init" in str(err.value)


@pytest.mark.parametrize(
    "error_type", [PermissionError, IsADirectoryError, OSError],
)
def test_load_text_file_preserves_filesystem_error(
    tmp_path, monkeypatch, error_type,
):
    path = tmp_path / "restricted.txt"
    failure = error_type("Cannot read file")

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(Path, "read_text", fail)

    with pytest.raises(error_type) as err:
        loaders.load_text_file(path)

    assert err.value is failure


def test_load_text_file_preserves_decode_error(tmp_path):
    path = tmp_path / "invalid.txt"
    path.write_bytes(b"\xff")

    with pytest.raises(UnicodeDecodeError):
        loaders.load_text_file(path)


@pytest.mark.parametrize(
    ("attribute", "loader", "model", "data"),
    [
        (
            "PROFILE_PATH",
            loaders.load_profile,
            ProfileConfig,
            {
                "personal": {
                    "full_name": "Example Applicant",
                    "email": "applicant@example.org",
                },
            },
        ),
        (
            "VACANCY_CONFIG_PATH",
            loaders.load_vacancy_config,
            VacancyConfig,
            {
                "queries": [
                    {"query": "Software engineer", "tier": 1},
                ],
                "discovery": {"workers": 3},
            },
        ),
        (
            "APPLICATION_CONFIG_PATH",
            loaders.load_application_config,
            ApplicationConfig,
            {"execution": {"min_score": 8, "max_apply_attempts": 2}},
        ),
    ],
)
def test_runtime_configuration_loaders(
    tmp_path, monkeypatch, attribute, loader, model, data,
):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    monkeypatch.setattr(context, attribute, path)
    loaded = loader()

    assert type(loaded) is model
    assert loaded == model.model_validate(data)


def test_load_yaml_file_rejects_malformed_yaml(tmp_path):
    path = tmp_path / "profile.yaml"
    secret = "synthetic-secret-password"
    path.write_text(
        f"portal_credentials: [{secret}\n",
        encoding="utf-8",
    )

    with pytest.raises(yaml.YAMLError) as err:
        loaders.load_yaml_file(path, ProfileConfig)

    message = str(err.value)

    assert str(path) in message
    assert "invalid YAML" in message
    assert secret not in message
    assert err.value.__suppress_context__


@pytest.mark.parametrize("content", ["", "[]", "null", "scalar"])
def test_load_yaml_file_rejects_non_mapping(tmp_path, content):
    path = tmp_path / "vacancy.yaml"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ConfigError, match="root:"):
        loaders.load_yaml_file(path, VacancyConfig)


def test_load_yaml_file_rejects_incorrect_field_type(tmp_path):
    path = tmp_path / "application.yaml"
    path.write_text(
        "execution:\n  max_apply_attempts: '3'\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ConfigError, match=r"execution\.max_apply_attempts:",
    ):
        loaders.load_yaml_file(path, ApplicationConfig)


def test_load_yaml_file_preserves_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="aptivi init"):
        loaders.load_yaml_file(
            tmp_path / "missing.yaml", VacancyConfig,
        )


def test_packaged_sources_validate():
    result = loaders.load_yaml_file(
        context.SOURCES_TEMPLATE_PATH, SourcesConfig,
    )

    assert type(result) is SourcesConfig
    assert all(
        getattr(result, provider)
        for provider in ("workday", "greenhouse", "lever", "ashby")
    )


def test_load_sources_uses_runtime_registry(
    tmp_path, monkeypatch, source_config,
):
    packaged = tmp_path / "packaged.yaml"
    runtime = tmp_path / "runtime.yaml"
    packaged.write_text(
        yaml.safe_dump(source_config), encoding="utf-8",
    )

    source_config["blocked_sso"] = ["custom.example.org"]
    runtime.write_text(
        yaml.safe_dump(source_config), encoding="utf-8",
    )

    for name, path in (
        ("SOURCES_TEMPLATE_PATH", packaged),
        ("SOURCES_CONFIG_PATH", runtime),
    ):
        monkeypatch.setattr(context, name, path)

    loaded = loaders.load_sources()

    assert type(loaded) is SourcesConfig
    assert loaded == SourcesConfig.model_validate(source_config)
    assert not loaded.greenhouse["disabled"].enabled


def test_load_sources_does_not_fall_back_to_template(
    tmp_path, monkeypatch, source_config,
):
    packaged = tmp_path / "packaged.yaml"
    packaged.write_text(
        yaml.safe_dump(source_config), encoding="utf-8",
    )

    for name, path in (
        ("SOURCES_TEMPLATE_PATH", packaged),
        ("SOURCES_CONFIG_PATH", tmp_path / "missing.yaml"),
    ):
        monkeypatch.setattr(context, name, path)

    with pytest.raises(FileNotFoundError, match="aptivi init"):
        loaders.load_sources()


def test_load_env_config_uses_schema_defaults(clean_environment):
    assert loaders.load_env_config() == EnvironmentSettings()


def test_load_env_config_reads_effective_environment(
    clean_environment, monkeypatch,
):
    for key, value in {
        "LLM_API_KEY": "synthetic-api-key",
        "CAPSOLVER_API_KEY": "synthetic-capsolver-key",
        "SSL_CERT_FILE": "/example/cert.pem",
        "UNRELATED_KEY": "ignored",
    }.items():
        monkeypatch.setenv(key, value)

    result = loaders.load_env_config()

    assert type(result) is EnvironmentSettings
    assert result == EnvironmentSettings(
        llm_api_key="synthetic-api-key",
        capsolver_api_key="synthetic-capsolver-key",
        ssl_cert_file="/example/cert.pem",
    )


def test_load_env_config_does_not_reload_dotenv(
    clean_environment, monkeypatch,
):
    clean_environment.write_text(
        "LLM_API_KEY='synthetic-file-key'\n"
        "CAPSOLVER_API_KEY='synthetic-file-only-key'\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LLM_API_KEY", "synthetic-environment-key")

    result = loaders.load_env_config()

    assert result.llm_api_key == "synthetic-environment-key"
    assert result.capsolver_api_key is None


def test_load_resume_text_uses_runtime_path(tmp_path, monkeypatch):
    path = tmp_path / "resume.txt"
    text = "Scientific software engineer\nPython\n"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(context, "RESUME_TXT_PATH", path)

    assert loaders.load_resume_text() == text
