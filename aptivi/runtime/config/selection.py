import os
import shutil

from aptivi.runtime.config.environ import load_env

AGENT_BACKENDS = ("claude", "codex")
LLM_PROVIDERS = ("gemini", "openai", "local", "codex")


def get_llm_provider() -> str:
    """Return the configured preparation provider without probing credentials."""
    load_env()
    from aptivi.automation.ai.llm.providers import provider_name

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

    if configured in AGENT_BACKENDS:
        return configured

    if shutil.which("claude"):
        return "claude"

    if shutil.which("codex"):
        return "codex"

    return "claude"
