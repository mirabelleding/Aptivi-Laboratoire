import logging

from aptivi.ml.llm.client import LLMClient
from aptivi.ml.llm.codex import CodexLLMClient
from aptivi.ml.llm.providers import _detect_provider

log = logging.getLogger(__name__)


_instance: LLMClient | CodexLLMClient | None = None
_configuration: tuple[str, str, str, str] | None = None


def get_client() -> LLMClient | CodexLLMClient:
    """Return (or create) the module-level LLMClient singleton."""
    global _instance, _configuration

    configuration = _detect_provider()

    if _instance is None or configuration != _configuration:
        provider, base_url, model, api_key = configuration
        log.info("LLM provider: %s  model: %s", provider, model)

        if provider == "codex":
            _instance = CodexLLMClient(model)

        else:
            _instance = LLMClient(base_url, model, api_key)

        _configuration = configuration

    return _instance
