import csv
import json
from textwrap import fill, wrap
from types import UnionType
from typing import Any, Union, get_args, get_origin

import yaml
from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic.fields import FieldInfo
from rich.prompt import Confirm, Prompt

from aptivi.cli.console import console, console_section_header


class ConfigDumper(yaml.SafeDumper):
    """
    The subclass enforces indentation of block sequences relative to their parent mappings.

    PyYAML's `indent` parameter controls indentation width but does not prevent indentless
    sequences. Override `increase_indent()` disables that behaviour and maintain a consistent
    visual hierarchy in generated configuration files.
    """
    def increase_indent(
        self,
        flow: bool = False,
        indentless: bool = False,
    ) -> None:
        super().increase_indent(flow, indentless=False)


def _get_nested_model_type(
    annotation: Any,
) -> type[BaseModel] | None:
    candidates = (
        get_args(annotation)
        if get_origin(annotation) in (UnionType, Union)
        else (annotation,)
    )

    return next(
        (
            candidate for candidate in candidates
            if isinstance(candidate, type)
            and issubclass(candidate, BaseModel)
        ),
        None,
    )


def _get_schema_defaults(
    schema: type[BaseModel],
    *,
    by_alias: bool = False,
) -> dict:
    values = {}

    for name, field in schema.model_fields.items():
        key = (
            (field.serialization_alias or name)
            if by_alias else name
        )

        value = (
            None
            if field.is_required()
            else field.get_default(
                call_default_factory=True
            )
        )

        if isinstance(value, BaseModel):
            value = value.model_dump(by_alias=by_alias)

        values[key] = value

    return values


def parse_input(text: str, annotation: Any) -> Any:
    if (
        annotation is str
        or set(get_args(annotation)) == {str, type(None)}
    ):
        return text

    if get_origin(annotation) is list:
        if text.lstrip().startswith("["):
            return json.loads(text)

        return [
            value.strip()
            for value in next(
                csv.reader(
                    [text],
                    skipinitialspace=True,
                    strict=True,
                )
            )
        ]

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def prompt_field(
    name: str,
    field: FieldInfo,
    default: Any,
    *,
    from_existing: bool = False,
) -> Any:
    label = fill(
        (
            field.description
            or name.replace("_", " ").capitalize()
        ),
        width=80,
        break_long_words=False,
        break_on_hyphens=False,
    )

    required = (
        field.is_required()
        and default is None
    )
    sensitive = (
        not field.repr
        or name.endswith(
            ("password", "_key", "_token")
        )
    )

    if default is not None:
        display = (
            "configured"
            if sensitive
            else json.dumps(
                default,
                ensure_ascii=False,
            )
        )
        value_label = "current" if from_existing else "default"

        label += f" ({value_label}: {display})"

    elif required:
        label += " (required)"

    adapter = TypeAdapter(field.rebuild_annotation())

    while True:
        response = Prompt.ask(
            label,
            password=sensitive,
            default="",
            show_default=False,
            console=console,
        )

        try:
            value = (
                parse_input(response, field.annotation)
                if response.strip()
                else default
            )

            return adapter.validate_python(value, strict=True)

        except ValidationError as exc:
            for error in exc.errors(include_input=False):
                print(error["msg"])

        except (ValueError, csv.Error):
            print("Invalid input format.")


def build_config(
    schema: type[BaseModel],
    existing: dict | None = None,
    *,
    defaults: dict | None = None,
    by_alias: bool = False,
    interactive: bool = True,
) -> dict:
    existing = existing or {}

    defaults = (
        _get_schema_defaults(schema, by_alias=by_alias)
        if defaults is None
        else defaults
    )

    values = {
        key: existing.get(key, default)
        for key, default in defaults.items()
    }

    for name, field in schema.model_fields.items():
        key = (
            (field.serialization_alias or name)
            if by_alias else name
        )

        model = _get_nested_model_type(field.annotation)
        value = values[key]

        if model is not None:
            if interactive:
                console_section_header(
                    field.description
                    or name.replace("_", " ").capitalize()
                )

            nullable = type(None) in get_args(field.annotation)

            if nullable and interactive:
                if not Confirm.ask(
                    f"Configure {key.replace('_', ' ')}?",
                    default=value is not None,
                    console=console,
                ):
                    values[key] = None
                    continue

                if value is None:
                    value = {}

            if value is None and nullable:
                continue

            values[key] = build_config(
                model,
                existing=existing.get(key),
                defaults=(
                    _get_schema_defaults(model, by_alias=by_alias)
                    | (defaults.get(key) or {})
                ),
                by_alias=by_alias,
                interactive=interactive,
            )
            continue

        if interactive:
            values[key] = prompt_field(
                name,
                field,
                value,
                from_existing=key in existing,
            )

    return values


def build_dotenv(
    schema: type[BaseModel],
    values: dict[str, str | None],
) -> str:
    descriptions = {
        field.serialization_alias or name: field.description
        for name, field in schema.model_fields.items()
        if field.description
    }

    lines: list[str] = []

    for key, value in values.items():
        if description := descriptions.get(key):
            if lines and lines[-1]:
                lines.append("")

            lines.extend(
                f"# {line}" for line in description.splitlines()
            )

        if value is None:
            lines.append(f"# {key}=")

        else:
            escaped = value.replace("\\", "\\\\").replace("'", "\\'")
            lines.append(f"{key}='{escaped}'")

    return "\n".join(lines) + "\n"


def build_yaml(
    schema: type[BaseModel],
    values: dict,
    *,
    level: int = 0,
) -> str:
    lines: list[str] = []
    indent = " " * level

    for name, value in values.items():
        field = schema.model_fields.get(name)
        model = (
            _get_nested_model_type(field.annotation)
            if field else None
        )

        if model and lines:
            lines.append("")

        if field and field.description:
            lines.extend(
                f"{indent}# {line}"
                for line in wrap(
                    field.description,
                    width=80 - level - 2,
                    break_long_words=False,
                    break_on_hyphens=False,
                )
            )

        if model and isinstance(value, dict) and value:
            lines.append(f"{indent}{name}:")
            lines.extend(
                build_yaml(
                    model,
                    value,
                    level=level + 2,
                ).splitlines()
            )

        else:
            content = yaml.dump(
                {name: value},
                Dumper=ConfigDumper,
                sort_keys=False,
                allow_unicode=True,
                indent=2,
            )

            lines.extend(
                indent + line
                for line
                in content.rstrip().splitlines()
            )

    return (
        "\n".join(lines) + "\n"
        if lines
        else f"{indent}{{}}\n"
    )