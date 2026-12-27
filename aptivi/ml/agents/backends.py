from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from aptivi.config import environ as config_environment
from aptivi.config import selection as config_selection
from aptivi.config.schemas import ConfigError
from aptivi.runtime import capabilities as runtime_capabilities


@dataclass(frozen=True)
class AgentBackend:
    name: str
    binary: str
    model: str


def get_agent_backend(
    preferred: str | None = None,
    model: str | None = None,
) -> AgentBackend:
    config_environment.load_env()

    configured_backend = config_selection.get_agent_backend_name()
    backend = (
        configured_backend
        if preferred is None
        else preferred.strip().lower()
    )

    if backend not in config_selection.AGENT_BACKENDS:
        raise ConfigError("Agent backend must be claude or codex")

    if model is None and backend == configured_backend:
        model = os.environ.get("APTIVI_MODEL")

    if backend == "codex":
        binary = shutil.which("codex") or "codex"
        resolved_model = model or "gpt-5.4-mini"

    else:
        binary = shutil.which("claude") or "claude"
        resolved_model = model or "haiku"

    return AgentBackend(
        name=backend,
        binary=binary,
        model=resolved_model,
    )


def codex_login_status() -> tuple[bool, str]:
    return runtime_capabilities.codex_login_status()
