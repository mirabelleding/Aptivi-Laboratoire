import logging

from aptivi.llm.client import LLMClient
from aptivi.llm.codex import CodexLLMClient
from aptivi.llm.providers import _detect_provider

log = logging.getLogger(__name__)


_instance: LLMClient | CodexLLMClient | None = None


def get_client() -> LLMClient | CodexLLMClient:
    """Return (or create) the module-level LLMClient singleton."""
    global _instance

    if _instance is None:
        provider, base_url, model, api_key = _detect_provider()
        log.info("LLM provider: %s  model: %s", provider, model)

        if provider == "codex":
            _instance = CodexLLMClient(model)

        else:
            _instance = LLMClient(base_url, model, api_key)

    return _instance
