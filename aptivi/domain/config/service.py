import shutil
from pathlib import Path

import yaml
from dotenv import dotenv_values
from pydantic import BaseModel
from rich.prompt import Confirm, Prompt

from aptivi.cli.console import console, console_config_file_header
from aptivi.core.context import (
    APPLICATION_CONFIG_PATH,
    DOTENV_PATH,
    PROFILE_PATH,
    RESUME_PDF_PATH,
    RESUME_TXT_PATH,
    SOURCES_CONFIG_PATH,
    SOURCES_TEMPLATE_PATH,
    VACANCY_CONFIG_PATH,
    initialize_directories,
)
from aptivi.core.exceptions import ConfigError
from aptivi.core.security import write_private_text_file
from aptivi.domain.config.builders import (
    build_config,
    build_dotenv,
    build_yaml,
)

from .schemas import (
    ApplicationConfig,
    EnvironmentSettings,
    ProfileConfig,
    VacancyConfig,
)


def setup_resume(
    pdf_path: Path,
    txt_path: Path,
) -> None:
    console.print(
        'Supply a résumé PDF for application uploads and '
        'its matching text version for LLM context.'
    )

    for label, destination in (
        ('Résumé (.pdf) path', pdf_path),
        ('Matching résumé (.txt) path', txt_path),
    ):
        configured = destination.is_file()
        label += ' (current: configured)' if configured else ' (required)'

        while True:
            response = Prompt.ask(
                label,
                console=console,
            ).strip()

            if not response:
                if configured:
                    break

                console.print('[red]Field required.[/red]')
                continue

            source = Path(
                response.strip('\'"'),
            ).expanduser().resolve()

            if (
                not source.is_file()
                or source.suffix.lower() != destination.suffix
            ):
                console.print(
                    f'[red]Supply a valid {destination.suffix} file path.[/red]'
                )
                continue

            if source != destination.resolve():
                shutil.copy2(source, destination)

            break


def setup_dotenv(
    path: Path,
    interactive: bool = True,
) -> None:
    if not interactive and path.exists():
        return

    existing = (
        dotenv_values(path, interpolate=False)
        if path.exists()
        else {}
    )

    values = build_config(
        EnvironmentSettings,
        existing,
        by_alias=True,
        interactive=interactive,
    )

    if interactive:
        values = EnvironmentSettings.model_validate(values).model_dump(
            by_alias=True,
        )

    write_private_text_file(
        path,
        build_dotenv(EnvironmentSettings, values),
    )


def setup_yaml(
    path: Path,
    schema: type[BaseModel],
    interactive: bool = True,
) -> None:
    if not interactive and path.exists():
        return

    existing = {}

    if path.exists():
        try:
            existing = yaml.safe_load(
                path.read_text(encoding='utf-8'),
            )

        except yaml.YAMLError:
            raise ConfigError(f'Invalid YAML: {path}') from None

        if existing is None:
            existing = {}

        if not isinstance(existing, dict):
            raise ConfigError(
                f'Expected a configuration mapping: {path}',
            )

    values = build_config(
        schema=schema,
        existing=existing,
        interactive=interactive,
    )

    if interactive:
        values = schema.model_validate(values).model_dump(mode='json')

    write_private_text_file(
        path,
        build_yaml(schema, values),
    )


def setup_sources(path: Path) -> None:
    if path.exists():
        return

    write_private_text_file(
        path,
        SOURCES_TEMPLATE_PATH.read_text(encoding='utf-8'),
    )


def _confirm_reconfiguration(
    path: Path,
    interactive: bool = True,
) -> bool:
    if not path.exists():
        return True

    if not interactive:
        return False

    return Confirm.ask(
        f'file {path.name} already exists. Reconfigure?',
        default=False,
        console=console,
    )


def run_config(
    *,
    src_path: Path = SOURCES_CONFIG_PATH,
    env_path: Path = DOTENV_PATH,
    resume_pdf_path: Path = RESUME_PDF_PATH,
    resume_txt_path: Path = RESUME_TXT_PATH,
    profile_path: Path = PROFILE_PATH,
    vacancy_path: Path = VACANCY_CONFIG_PATH,
    application_path: Path = APPLICATION_CONFIG_PATH,
    interactive: bool = True
) -> None:

    console.print(
        'Configure applicant information, vacancy preferences,\n'
        'application settings and environment variables.\n'
    )

    initialize_directories()
    setup_sources(src_path)

    console_config_file_header('Environment settings')

    if _confirm_reconfiguration(env_path, interactive):
        setup_dotenv(
            env_path,
            interactive,
        )

    if interactive:
        console_config_file_header('Résumé')
        setup_resume(
            resume_pdf_path,
            resume_txt_path,
        )

    for title, path, schema in (
        ('Applicant profile', profile_path, ProfileConfig),
        ('Vacancy configuration', vacancy_path, VacancyConfig),
        ('Application configuration', application_path, ApplicationConfig),
    ):
        console_config_file_header(title)

        if _confirm_reconfiguration(path, interactive):
            setup_yaml(
                path,
                schema,
                interactive,
            )

    console.print('[green]Configuration completed.[/green]')