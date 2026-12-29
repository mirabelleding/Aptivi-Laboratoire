import os
import stat
from io import StringIO
from unittest.mock import Mock

import pytest
import yaml
from aptivi.core.config import context
from aptivi.core.config.schemas import (
    ApplicationConfig,
    EnvironmentSettings,
    ProfileConfig,
    VacancyConfig,
)
from aptivi.core.exceptions import ConfigError
from aptivi.domain.init import config, services
from dotenv import dotenv_values
from pydantic import BaseModel, Field


class _Contact(BaseModel):
    name: str = Field(description="Full name")
    email: str | None = Field(default=None, description="Email")


class _Settings(BaseModel):
    contact: _Contact | None = None
    retries: int = Field(default=3, description="Maximum retries")
    enabled: bool = Field(default=False, description="Enable feature")
    tags: list[str] = Field(
        default_factory=list,
        description="Tags",
    )


@pytest.fixture
def runtime_dir(tmp_path, monkeypatch):
    original_root = context.APP_DIR
    root = tmp_path / "runtime"

    for name in (
        "APP_DIR",
        "DB_DIR",
        "SETTINGS_DIR",
        "LOG_DIR",
        "CHROME_WORKER_DIR",
        "APPLY_WORKER_DIR",
        "REVIEW_DIR",
        "GMAIL_DIR",
        "ENV_PATH",
        "PROFILE_PATH",
        "VACANCY_CONFIG_PATH",
        "APPLICATION_CONFIG_PATH",
        "RESUME_PATH",
        "RESUME_PDF_PATH",
    ):
        original = getattr(context, name)
        path = root / original.relative_to(original_root)
        monkeypatch.setattr(context, name, path)

        if hasattr(services, name):
            monkeypatch.setattr(services, name, path)

    return root


@pytest.fixture
def settings_dir(runtime_dir):
    context.initialize_directories()

    return context.SETTINGS_DIR


@pytest.fixture
def no_prompts(monkeypatch):
    prompt = Mock(side_effect=AssertionError("Unexpected prompt"))
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    return prompt


def test_profile_path_uses_yaml_extension():
    assert context.PROFILE_PATH.suffix in {".yaml", ".yml"}


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (_Contact, _Contact),
        (_Contact | None, _Contact),
        (str | None, None),
        (list[_Contact], None),
        (dict[str, _Contact], None),
    ],
)
def test_get_nested_model_type(annotation, expected):
    assert config.get_nested_model_type(annotation) is expected


def test_schema_defaults_include_required_placeholders():
    assert config.get_schema_defaults(_Settings) == {
        "contact": {
            "name": None,
            "email": None,
        },
        "retries": 3,
        "enabled": False,
        "tags": [],
    }


def test_schema_defaults_preserve_nested_factory_values():
    class _Config(BaseModel):
        contact: _Contact = Field(
            default_factory=lambda: _Contact(name="Default contact"),
        )

    assert config.get_schema_defaults(_Config) == {
        "contact": {
            "name": "Default contact",
            "email": None,
        },
    }


@pytest.mark.parametrize(
    ("text", "annotation", "expected"),
    [
        ("120000", str, "120000"),
        ("120000", str | None, "120000"),
        ("120000", int, 120000),
        ("0", int, 0),
        ("false", bool, False),
        ("true", bool, True),
        ('["Python", "SQL"]', list[str], ["Python", "SQL"]),
        ('{"Python": 3}', dict[str, int], {"Python": 3}),
        ("two weeks", str | int | None, "two weeks"),
    ],
)
def test_parse_input_preserves_type(text, annotation, expected):
    result = config.parse_input(text, annotation)

    assert result == expected
    assert type(result) is type(expected)


def test_required_prompt_rejects_blank_input(monkeypatch):
    prompt = Mock(side_effect=["", "   ", "Example Applicant"])
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    result = config.prompt_field(
        "name", _Contact.model_fields["name"], None,
    )

    assert result == "Example Applicant"
    assert prompt.call_count == 3


@pytest.mark.parametrize(
    ("name", "default", "display"),
    [
        ("retries", 3, "3"),
        ("enabled", False, "false"),
        ("tags", [], "[]"),
    ],
)
def test_prompt_preserves_default(
    monkeypatch, name, default, display,
):
    prompt = Mock(return_value="")
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    result = config.prompt_field(
        name, _Settings.model_fields[name], default,
    )

    assert result == default
    assert f"(default: {display})" in str(prompt.call_args.args[0])


def test_credential_prompt_hides_existing_secret(monkeypatch):
    secret = "synthetic-private-api-key"
    prompt = Mock(return_value="")
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    result = config.prompt_field(
        "llm_api_key",
        EnvironmentSettings.model_fields["llm_api_key"],
        secret,
    )

    assert result == secret
    assert prompt.call_args.kwargs["password"] is True
    assert secret not in str(prompt.call_args)


def test_build_config_recursively_prompts_and_parses(monkeypatch):
    prompt = Mock(side_effect=[
        "Example Applicant",
        "",
        "5",
        "true",
        '["Python", "SQL"]',
    ])
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    values = config.build_config(_Settings)

    assert values == {
        "contact": {
            "name": "Example Applicant",
            "email": None,
        },
        "retries": 5,
        "enabled": True,
        "tags": ["Python", "SQL"],
    }


def test_build_config_preserves_nested_existing_values(no_prompts):
    values = config.build_config(
        _Settings,
        {
            "contact": {"name": "Existing Applicant"},
            "retries": 0,
            "enabled": False,
            "tags": [],
        },
        interactive=False,
    )

    assert values == {
        "contact": {
            "name": "Existing Applicant",
            "email": None,
        },
        "retries": 0,
        "enabled": False,
        "tags": [],
    }

def test_required_prompt_rejects_json_null(monkeypatch):
    class _Required(BaseModel):
        amount: int

    prompt = Mock(side_effect=["null", "0"])
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    assert config.prompt_field(
        "amount", _Required.model_fields["amount"], None,
    ) == 0
    assert prompt.call_count == 2


def test_preserve_invalid_nested_value_for_runtime_validation(no_prompts):
    values = config.build_config(
        _Settings,
        {"contact": "invalid"},
        interactive=False,
    )

    assert values["contact"] == "invalid"


def test_environment_aliases_and_round_trip(no_prompts):
    existing = {
        "LLM_API_KEY": "test'key\\with\\escapes",
        "SSL_CERT_FILE": "",
        "CUSTOM_SETTING": "custom value",
    }

    values = config.build_config(
        EnvironmentSettings,
        existing,
        by_alias=True,
        interactive=False,
    )
    content = config.build_dotenv(EnvironmentSettings, values)

    assert values["CAPSOLVER_API_KEY"] is None
    assert "# CAPSOLVER_API_KEY=" in content
    assert "# Aptivi configuration" not in content

    description = (
        EnvironmentSettings.model_fields["llm_api_key"].description
    )
    assert description is not None
    assert description in content

    assert dotenv_values(
        stream=StringIO(content),
        interpolate=False,
    ) == {
        key: value for key, value in values.items()
        if value is not None
    }


@pytest.mark.parametrize(
    "schema",
    [ProfileConfig, VacancyConfig, ApplicationConfig],
)
def test_yaml_config_round_trip(schema, no_prompts):
    values = config.build_config(schema, interactive=False)
    content = config.build_yaml(schema, values)

    assert yaml.safe_load(content) == values


def test_yaml_includes_nested_descriptions():
    values = config.get_schema_defaults(_Settings)
    content = config.build_yaml(_Settings, values)

    assert "  # Full name" in content
    assert "# Maximum retries" in content
    assert yaml.safe_load(content) == values


def test_setup_resume_copies_files_without_modification(
    settings_dir,
    tmp_path,
    monkeypatch,
):
    source_pdf = tmp_path / "applicant.pdf"
    source_text = tmp_path / "applicant.txt"

    pdf_content = b"%PDF-1.4\nSynthetic test document\n"
    text_content = b"Example Applicant\n\nExperience\n"

    source_pdf.write_bytes(pdf_content)
    source_text.write_bytes(text_content)

    prompt = Mock(side_effect=[
        str(tmp_path / "missing.pdf"),
        str(source_pdf),
        str(source_text),
    ])
    monkeypatch.setattr(services.Prompt, "ask", prompt)

    services.setup_resume()

    assert prompt.call_count == 3

    assert (settings_dir / "resume.pdf").read_bytes() == pdf_content
    assert (settings_dir / "resume.txt").read_bytes() == text_content

    assert source_pdf.read_bytes() == pdf_content
    assert source_text.read_bytes() == text_content


def test_setup_resume_skipping_preserves_files(
    settings_dir, monkeypatch,
):
    contents = {
        "resume.pdf": b"%PDF-1.4\nExisting document",
        "resume.txt": b"Existing resume\n",
    }

    for name, content in contents.items():
        (settings_dir / name).write_bytes(content)

    monkeypatch.setattr(services.Prompt, "ask", Mock(return_value=""))

    services.setup_resume()

    assert {
        name: (settings_dir / name).read_bytes()
        for name in contents
    } == contents


def test_setup_resume_accepts_existing_destination(
    settings_dir, monkeypatch,
):
    context.RESUME_PDF_PATH.write_bytes(b"%PDF-1.4\n")
    context.RESUME_PATH.write_text("Applicant", encoding="utf-8")

    copy = Mock(side_effect=AssertionError("Unnecessary copy"))

    monkeypatch.setattr(
        services.Prompt, "ask",
        lambda *args, **kwargs: kwargs["default"],
    )
    monkeypatch.setattr(services.shutil, "copy2", copy)

    services.setup_resume()

    copy.assert_not_called()


@pytest.mark.parametrize(
    "content",
    ["broken: [", "- not\n- a mapping\n"],
)
def test_setup_yaml_rejects_invalid_existing_file(
    settings_dir, monkeypatch, content,
):
    path = settings_dir / "application.yaml"
    path.write_text(content, encoding="utf-8")
    prompt = Mock(side_effect=AssertionError("Prompted"))

    monkeypatch.setattr(config.Prompt, "ask", prompt)

    with pytest.raises(ConfigError):
        services.setup_yaml(path, ApplicationConfig)

    assert path.read_text(encoding="utf-8") == content
    prompt.assert_not_called()


@pytest.mark.parametrize(
    ("content", "retries"),
    [("", 3), ("retries: 9\n", 9)],
)
def test_setup_yaml_accepts_existing_mapping(
    settings_dir, monkeypatch, content, retries,
):
    path = settings_dir / "test.yaml"
    path.write_text(content, encoding="utf-8")

    monkeypatch.setattr(
        config.Prompt,
        "ask",
        Mock(side_effect=["Example Applicant", "", "", "", ""]),
    )

    services.setup_yaml(path, _Settings)

    values = yaml.safe_load(path.read_text(encoding="utf-8"))

    assert values["contact"]["name"] == "Example Applicant"
    assert values["retries"] == retries


def test_setup_env_merges_existing_configuration(
    settings_dir, monkeypatch,
):
    context.ENV_PATH.write_text(
        "LLM_API_KEY='existing-key'\nCUSTOM_SETTING='preserved'\n",
        encoding="utf-8",
    )
    prompt = Mock(side_effect=["", "test-capsolver-key", ""])
    monkeypatch.setattr(config.Prompt, "ask", prompt)

    services.setup_dotenv()

    assert dotenv_values(context.ENV_PATH, interpolate=False) == {
        "LLM_API_KEY": "existing-key",
        "CAPSOLVER_API_KEY": "test-capsolver-key",
        "CUSTOM_SETTING": "preserved",
    }
    assert "existing-key" not in str(prompt.call_args_list)


@pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX symlink semantics",
)
def test_setup_resume_refuses_destination_symlink(
    settings_dir, tmp_path, monkeypatch,
):
    source = tmp_path / "applicant.pdf"
    victim = tmp_path / "outside.pdf"

    source.write_bytes(b"New document")
    victim.write_bytes(b"Unchanged")

    context.RESUME_PDF_PATH.symlink_to(victim)

    monkeypatch.setattr(
        services.Prompt, "ask", Mock(return_value=str(source)),
    )

    with pytest.raises(OSError, match="symlink"):
        services.setup_resume()

    assert victim.read_bytes() == b"Unchanged"
    assert context.RESUME_PDF_PATH.is_symlink()


def test_noninteractive_wizard_creates_configuration_templates(
    runtime_dir, no_prompts, monkeypatch,
):
    resume = Mock(side_effect=AssertionError("Requested resume"))
    monkeypatch.setattr(services, "setup_resume", resume)

    services.run_init(interactive=False)

    paths = {
        context.ENV_PATH,
        context.PROFILE_PATH,
        context.VACANCY_CONFIG_PATH,
        context.APPLICATION_CONFIG_PATH,
    }
    assert {
        path for path in runtime_dir.rglob("*") if path.is_file()
    } == paths

    for path, schema in (
        (context.PROFILE_PATH, ProfileConfig),
        (context.VACANCY_CONFIG_PATH, VacancyConfig),
        (context.APPLICATION_CONFIG_PATH, ApplicationConfig),
    ):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))

        assert data == config.get_schema_defaults(schema)

    environment = config.get_schema_defaults(
        EnvironmentSettings, by_alias=True,
    )
    assert dotenv_values(context.ENV_PATH, interpolate=False) == {
        key: value
        for key, value
        in environment.items()
        if value is not None
    }
    assert not context.RESUME_PATH.exists()
    assert not context.RESUME_PDF_PATH.exists()
    assert context.DB_DIR.is_dir()

    if os.name == "posix":
        for path in paths:
            assert stat.S_IMODE(path.stat().st_mode) == 0o600

        assert stat.S_IMODE(runtime_dir.stat().st_mode) == 0o700

    no_prompts.assert_not_called()
    resume.assert_not_called()


def test_noninteractive_init_not_rewriting_existing_files(
    settings_dir, monkeypatch,
):
    contents = {
        context.ENV_PATH: (
            b"# User comment\nCUSTOM_SETTING='preserved'\n"
        ),
        context.PROFILE_PATH: b"personal: null\n",
        context.VACANCY_CONFIG_PATH: b"intentionally malformed: [\n",
        context.APPLICATION_CONFIG_PATH: b"# Comment\nagent: null\n",
    }

    for path, content in contents.items():
        path.write_bytes(content)

    fail = Mock(
        side_effect=AssertionError("Existing configuration accessed"),
    )

    for target, name in (
        (config.Prompt, "ask"),
        (services, "setup_resume"),
        (services, "dotenv_values"),
        (services.yaml, "safe_load"),
        (services, "write_private_text_file"),
    ):
        monkeypatch.setattr(target, name, fail)

    services.run_init(interactive=False)

    assert {
        path: path.read_bytes() for path in contents
    } == contents
    fail.assert_not_called()


def test_interactive_init_runs_resume_setup(
    runtime_dir, monkeypatch,
):
    resume = Mock()
    env = Mock()
    yaml_setup = Mock()

    for name, replacement in {
        "setup_resume": resume,
        "setup_env": env,
        "setup_yaml": yaml_setup,
    }.items():
        monkeypatch.setattr(services, name, replacement)

    services.run_init()

    env.assert_called_once_with(interactive=True)
    resume.assert_called_once_with()

    assert [call.args for call in yaml_setup.call_args_list] == [
        (context.PROFILE_PATH, ProfileConfig),
        (context.VACANCY_CONFIG_PATH, VacancyConfig),
        (context.APPLICATION_CONFIG_PATH, ApplicationConfig),
    ]
    assert all(
        call.kwargs == {"interactive": True}
        for call in yaml_setup.call_args_list
    )
