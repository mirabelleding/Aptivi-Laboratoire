import json
from types import UnionType
from typing import Any, Union, get_args, get_origin

import yaml
from pydantic import BaseModel
from pydantic.fields import FieldInfo
from rich.prompt import Prompt


def get_nested_model_type(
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


def get_schema_defaults(
    schema: type[BaseModel],
    *,
    by_alias: bool = False,
) -> dict:
    values = {}

    for name, field in schema.model_fields.items():
        key = (field.serialization_alias or name) if by_alias else name

        value = (
            None
            if field.is_required()
            else field.get_default(call_default_factory=True)
        )

        if isinstance(value, BaseModel):
            value = value.model_dump(by_alias=by_alias)

        elif value is None and (model := get_nested_model_type(field.annotation)):
            value = get_schema_defaults(model, by_alias=by_alias)

        values[key] = value

    return values


def parse_input(text: str, annotation: Any) -> Any:
    if (
        annotation is str
        or set(get_args(annotation)) == {str, type(None)}
    ):
        return text

    try:
        return json.loads(text)

    except json.JSONDecodeError:
        return text


def prompt_field(
    name: str,
    field: FieldInfo,
    default: Any,
) -> Any:
    label = field.description or name.replace("_", " ").capitalize()
    required = field.is_required() and default is None
    sensitive = (
        not field.repr
        or name.endswith(("password", "_key", "_token"))
    )

    if default is not None:
        display = (
            "configured"
            if sensitive
            else json.dumps(default, ensure_ascii=False)
        )
        label += f" (default: {display})"

    elif required:
        label += " (required)"

    while True:
        response = Prompt.ask(
            label,
            password=sensitive,
            default="",
            show_default=False,
        )

        if response.strip():
            value = parse_input(response, field.annotation)

            if not required or value is not None:
                return value

        elif not required:
            return default

        print("A value is required.")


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
        get_schema_defaults(schema, by_alias=by_alias)
        if defaults is None
        else defaults
    )
    values = defaults | existing

    for name, field in schema.model_fields.items():
        key = (field.serialization_alias or name) if by_alias else name

        model = get_nested_model_type(field.annotation)
        value = values[key]

        if model and isinstance(defaults[key], dict):
            if value is None or isinstance(value, dict):
                values[key] = build_config(
                    model,
                    existing.get(key),
                    defaults=defaults[key],
                    by_alias=by_alias,
                    interactive=interactive,
                )
            continue

        if interactive:
            values[key] = prompt_field(name, field, value)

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

        if field and field.description:
            if lines and lines[-1]:
                lines.append("")

            lines.extend(
                f"{indent}# {line}"
                for line in field.description.splitlines()
            )

        model = get_nested_model_type(field.annotation) if field else None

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
            content = yaml.safe_dump(
                {name: value},
                sort_keys=False,
                allow_unicode=True,
            )

            lines.extend(
                indent + line
                for line in content.rstrip().splitlines()
            )

    return "\n".join(lines) + "\n" if lines else f"{indent}{{}}\n"