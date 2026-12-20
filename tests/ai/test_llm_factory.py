import pytest
from aptivi.automation.ai.llm import factory


@pytest.mark.parametrize("provider", ["codex", "openai"])
def test_get_client_constructs_once(monkeypatch, provider):
    constructed = []
    client = object()

    def create(*args):
        constructed.append(args)

        return client

    monkeypatch.setattr(factory, "_instance", None)
    monkeypatch.setattr(
        factory,
        "_detect_provider",
        lambda: (
            provider,
            "base-url",
            "model",
            "key",
        ),
    )
    monkeypatch.setattr(factory, "CodexLLMClient", create)
    monkeypatch.setattr(factory, "LLMClient", create)

    assert factory.get_client() is client
    assert factory.get_client() is client
    assert constructed == [
        ("model",) if provider == "codex" else ("base-url", "model", "key"),
    ]
