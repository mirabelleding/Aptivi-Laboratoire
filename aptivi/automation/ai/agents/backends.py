from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from aptivi.runtime.config import environ as config_environment
from aptivi.runtime.config import selection as config_selection
from aptivi.runtime.infrastructure import capabilities as runtime_capabilities


@dataclass(frozen=True)
class AgentBackend:
    """Execution backend for the auto-apply agent."""

    name: str
    binary: str
    model: str


def get_agent_backend(
    preferred: str | None = None,
    model: str | None = None,
) -> AgentBackend:
    config_environment.load_env()

    configured_backend = config_selection.get_agent_backend_name()
    backend = (preferred or configured_backend).strip().lower()

    if backend not in config_selection.AGENT_BACKENDS:
        backend = configured_backend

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


def codex_login_ok() -> tuple[bool, str]:
    """Check Codex login status."""

    return runtime_capabilities.codex_login_status()
