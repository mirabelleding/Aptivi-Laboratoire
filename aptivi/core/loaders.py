import os
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ValidationError

from aptivi.core import context
from aptivi.core.config.schemas import (
    ApplicationConfig,
    EnvironmentSettings,
    ProfileConfig,
    SourcesConfig,
    VacancyConfig,
)
from aptivi.core.exceptions import ConfigError

ConfigT = TypeVar("ConfigT", bound=BaseModel)


def validate_config(
    data: Any, model: type[ConfigT], label: str,
) -> ConfigT:
    try:
        return model.model_validate(data)

    except ValidationError as exc:
        # Pydantic's normal error msg includes input values, potentially credentials.
        details = []

        for error in exc.errors(
            include_url=False,
            include_input=False,
            include_context=False,
        ):
            loc = ".".join(map(str, error["loc"])) or "root"
            details.append(f"{loc}: {error['msg']}")

        raise ConfigError(
            f"{label}: " + "; ".join(details),
        ) from None


def load_text_file(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")

    except FileNotFoundError:
        raise FileNotFoundError(
            f"{path}: file not found. "
            "Run 'aptivi init' to initialize the required files.",
        ) from None


def load_yaml_file(
    path: Path, model: type[ConfigT],
) -> ConfigT:
    try:
        data = yaml.safe_load(load_text_file(path))

    except yaml.YAMLError:
        # PyYAML's native error messages would contain excerpts from the source file, including passwords/credentials
        raise yaml.YAMLError(
            f"{path}: invalid YAML",
        ) from None

    return validate_config(data, model, str(path))


def load_profile() -> ProfileConfig:
    return load_yaml_file(context.PROFILE_PATH, ProfileConfig)


def load_vacancy_config() -> VacancyConfig:
    return load_yaml_file(
        context.VACANCY_CONFIG_PATH, VacancyConfig,
    )


def load_application_config() -> ApplicationConfig:
    return load_yaml_file(
        context.APPLICATION_CONFIG_PATH, ApplicationConfig,
    )


def load_sources() -> SourcesConfig:
    return load_yaml_file(
        context.SOURCES_CONFIG_PATH, SourcesConfig,
    )


def load_env_config() -> EnvironmentSettings:
    keys = (
        field.alias or name
        for name, field
        in EnvironmentSettings.model_fields.items()
    )
    values = {
        key: os.environ[key]
        for key in keys
        if key in os.environ
    }

    return validate_config(
        values,
        EnvironmentSettings,
        str(context.DOTENV_PATH),
    )


def load_resume_text() -> str:
    return load_text_file(context.RESUME_TXT_PATH)