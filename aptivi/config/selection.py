import os
import shutil

from aptivi.config.environ import load_env
from aptivi.config.schemas import ConfigError

AGENT_BACKENDS = ("claude", "codex")
LLM_PROVIDERS = ("gemini", "openai", "local", "codex")


def get_llm_provider() -> str:
    """Return the configured preparation provider without probing credentials."""
    load_env()
    from aptivi.ml.llm.providers import provider_name

    return provider_name()


def get_agent_backend_name() -> str:
    """Return the configured auto-apply agent backend.

    The backend can be pinned via APTIVI_AGENT. If unset, Claude is
    preferred when available; otherwise Codex is used when installed.
    """
    load_env()

    configured = (
        os.environ
        .get("APTIVI_AGENT", "")
        .strip()
        .lower()
    )

    if "APTIVI_AGENT" in os.environ:
        if configured not in AGENT_BACKENDS:
            raise ConfigError("APTIVI_AGENT must be claude or codex")

        return configured

    if shutil.which("claude"):
        return "claude"

    if shutil.which("codex"):
        return "codex"

    return "claude"
