import os
import re

from aptivi.runtime.config.environ import load_env


def _size_setting(name: str, default: str, separator: str) -> str:
    value = os.getenv(name, default).strip()

    if not re.fullmatch(
        rf"[1-9][0-9]*{re.escape(separator)}[1-9][0-9]*",
        value,
    ):
        raise ValueError(
            f"{name} must be specified as width{separator}height "
            "using positive integers"
        )

    return value


load_env()

_simplify_enabled = (
    os
    .getenv("APTIVI_SIMPLIFY_ENABLED", "false")
    .strip()
    .lower()
)

if _simplify_enabled not in {"true", "false"}:
    raise ValueError(
        "APTIVI_SIMPLIFY_ENABLED must be true or false",
    )

SIMPLIFY_ENABLED = _simplify_enabled == "true"

EXPERIENCE_POLICY = os.getenv(
    "APTIVI_EXPERIENCE_POLICY",
    "thompson_sampling",
).strip()

if EXPERIENCE_POLICY not in {
    "frequency",
    "posterior_mean",
    "thompson_sampling",
}:
    raise ValueError(
        "APTIVI_EXPERIENCE_POLICY must be frequency, posterior_mean "
        "or thompson_sampling",
    )

_experience_efficiency = os.getenv(
    "APTIVI_EXPERIENCE_EFFICIENCY",
    "false",
).strip().lower()

if _experience_efficiency not in {"true", "false"}:
    raise ValueError(
        "APTIVI_EXPERIENCE_EFFICIENCY must be true or false",
    )

EXPERIENCE_EFFICIENCY = _experience_efficiency == "true"

DEFAULTS = {
    "min_score": 7,
    "max_apply_attempts": 3,
    "poll_interval": 60,
    "window_size": _size_setting(
        "APTIVI_WINDOW_SIZE",
        "1024,768",
        ",",
    ),
    "viewport": _size_setting(
        "APTIVI_VIEWPORT_SIZE",
        "1280x900",
        "x",
    ),
    "apply_timeout": 600,
    "inactivity_timeout": 120,
    "tool_timeout": 90,
    "max_tool_calls": 120,
}
