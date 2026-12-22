import os
import shutil
from urllib.parse import urlsplit

from aptivi.config.schemas import ConfigError


def _detect_provider() -> tuple[str, str, str, str]:
    """
    Return (provider, base_url, model, api_key) from environment variables.

    Read the environment at call time so configuration loaded during
    runtime initialization is available.
    """
    provider = provider_name()
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    openai_key = os.environ.get("OPENAI_API_KEY", "")
    local_url = os.environ.get("LLM_URL", "")
    model_override = os.environ.get("LLM_MODEL", "")

    if provider == "codex":
        codex_bin = shutil.which("codex")

        if not codex_bin:
            raise ConfigError(
                "LLM_PROVIDER=codex is set, but the Codex CLI was not found on PATH."
            )

        return (
            "codex",
            codex_bin,
            model_override or "gpt-5.4-mini",
            "",
        )

    if provider == "gemini":
        if not gemini_key:
            raise ConfigError(
                "LLM_PROVIDER=gemini is set, but GEMINI_API_KEY is missing.",
            )

        return (
            "gemini",
            "https://generativelanguage.googleapis.com/v1beta/openai",
            model_override or "gemini-2.0-flash",
            gemini_key,
        )

    if provider == "openai":
        if not openai_key:
            raise ConfigError(
                "LLM_PROVIDER=openai is set, but OPENAI_API_KEY is missing.",
            )

        return (
            "openai",
            "https://api.openai.com/v1",
            model_override or "gpt-4o-mini",
            openai_key,
        )

    if provider == "local":
        if not local_url:
            raise ConfigError(
                "LLM_PROVIDER=local is set, but LLM_URL is missing.",
            )

        try:
            address = urlsplit(local_url)
            valid = (
                address.scheme in {"http", "https"}
                and bool(address.hostname)
                and (address.port is None or 1 <= address.port <= 65535)
            )

        except ValueError:
            valid = False

        if not valid:
            raise ConfigError("LLM_URL must be a valid HTTP or HTTPS URL.")

        return (
            "local",
            local_url.rstrip("/"),
            model_override or "local-model",
            os.environ.get("LLM_API_KEY", ""),
        )

    raise ConfigError(
        "No LLM provider configured. "
        "Set LLM_PROVIDER=codex or provide GEMINI_API_KEY, OPENAI_API_KEY, or LLM_URL."
    )


def provider_name() -> str:
    configured = os.environ.get("LLM_PROVIDER", "").strip().lower()

    if "LLM_PROVIDER" in os.environ:
        if configured not in {"gemini", "openai", "local", "codex"}:
            raise ConfigError("LLM_PROVIDER must be gemini, openai, local, or codex")

        return configured

    if (
        os.environ.get("GEMINI_API_KEY")
        and not os.environ.get("LLM_URL")
    ):
        return "gemini"

    if (
        os.environ.get("OPENAI_API_KEY")
        and not os.environ.get("LLM_URL")
    ):
        return "openai"

    if os.environ.get("LLM_URL"):
        return "local"

    return ""
