import os
import shutil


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
            raise RuntimeError(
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
            raise RuntimeError(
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
            raise RuntimeError(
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
            raise RuntimeError(
                "LLM_PROVIDER=local is set, but LLM_URL is missing.",
            )

        return (
            "local",
            local_url.rstrip("/"),
            model_override or "local-model",
            os.environ.get("LLM_API_KEY", ""),
        )

    raise RuntimeError(
        "No LLM provider configured. "
        "Set LLM_PROVIDER=codex or provide GEMINI_API_KEY, OPENAI_API_KEY, or LLM_URL."
    )


def provider_name() -> str:
    configured = os.environ.get("LLM_PROVIDER", "").strip().lower()

    if configured in {"gemini", "openai", "local", "codex"}:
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
