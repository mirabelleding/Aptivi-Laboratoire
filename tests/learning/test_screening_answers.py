import sqlite3
from pathlib import Path

import numpy as np
import pytest
from aptivi.automation.learning.semantic_retrieval.corpus import (
    HEADER,
    append_answer,
    parse_answers,
)
from aptivi.automation.learning.semantic_retrieval.embedding import (
    SemanticRetriever,
)

ANSWER = 'I use Python.  Two spaces remain.\n\nSecond paragraph.\n- Exact bullet.'


class FakeEmbedder:
    key = 'fake:v1'
    def __init__(self):
        self.batches = []

    def passages(self, texts):
        self.batches.append(texts)

        return [
            [1, 0] if 'Python' in text else [0, 1]
            for text in texts
        ]

    def query(self, text):
        return [1, 0]


@pytest.fixture
def bank(tmp_path):
    path = tmp_path / 'learning' / 'EXPERIENCE_ANSWERS.md'
    path.parent.mkdir()
    path.write_text(
        append_answer(
            append_answer(
                HEADER,
                'Python',
                'Describe Python experience?',
                ANSWER,
            ),
            'SQL',
            'Describe SQL experience?',
            'My exact SQL answer.',
        ),
    )

    return path


def test_preserves_multiline_and_excludes_reference_notes(bank):
    text = (
        bank.read_text()
        + '\n## Reference notes\n\n- Not an answer.\n'
    )
    entries = parse_answers(text)

    assert len(entries) == 2
    assert entries[0].answer == ANSWER

    assert append_answer(
        text,
        'Python',
        'Describe Python experience?',
        ANSWER,
    ) == text
    with pytest.raises(ValueError, match='different answer'):
        append_answer(
            text,
            'Python',
            'Describe Python experience?',
            'Changed',
        )


def test_dense_ranking_persistent_cache_and_source_edits(
    tmp_path,
    bank,
):
    model = FakeEmbedder()
    search = SemanticRetriever(tmp_path, encoder=model)
    result = search.search('Backend programming skills?')

    assert result['method'] == 'cosine'
    assert result['candidates'][0]['answer'] == ANSWER
    assert len(model.batches) == 1
    second = FakeEmbedder()
    search = SemanticRetriever(tmp_path, encoder=second)

    assert (
        search.search('Backend programming skills?')['candidates'][0]['answer']
        == ANSWER
    )
    assert not second.batches
    bank.write_text(
        bank.read_text().replace(ANSWER, 'Revised exact answer.'),
    )

    assert (
        search.search('Backend programming skills?')['candidates'][0]['answer']
        == 'Revised exact answer.'
    )

    assert not second.batches  # Answer edits don't change the question embedding.
    bank.write_text(
        append_answer(
            HEADER,
            'New Python',
            'Explain Python projects?',
            'New answer.',
        ),
    )

    assert (
        search.search('Backend programming skills?')['candidates'][0]['answer']
        == 'New answer.'
    )
    assert len(second.batches) == 1
    with sqlite3.connect(tmp_path / 'db' / 'memory.db') as db:
        assert (
            db.execute('SELECT COUNT(*) FROM screening_answers').fetchone()[0]
            == 1
        )
    bank.unlink()
    assert (
        search.search('Backend programming skills?')['candidates']
        == []
    )
    with sqlite3.connect(tmp_path / 'db' / 'memory.db') as db:
        assert (
            db.execute('SELECT COUNT(*) FROM screening_answers').fetchone()[0]
            == 0
        )


def test_exact_and_lexical_search_do_not_need_model(tmp_path, bank):
    class Broken(FakeEmbedder):
        def query(self, text):
            raise RuntimeError('private data must not leak')
    search = SemanticRetriever(
        tmp_path,
        encoder=Broken(),
    )

    assert (
        search.search('Describe Python experience?')['candidates'][0]['answer']
        == ANSWER
    )
    result = search.search('Python projects')

    assert result['fallback_reason'] == 'RuntimeError'
    assert result['method'] == 'lexical'

    assert result['candidates'][0]['answer'] == ANSWER
    assert search.search('astronomy')['candidates'] == []
    assert 'private data' not in str(result)


def test_malformed_source_does_not_return_stale_answers(
    tmp_path,
    bank,
):
    search = SemanticRetriever(tmp_path, use_embeddings=False)
    assert search.search('Python')['candidates']
    bank.write_text('### Broken entry\nNo question marker.\n')
    with pytest.raises(ValueError):
        search.search('Python')


def test_model_change_reembeds(tmp_path, bank):
    first = FakeEmbedder()
    SemanticRetriever(tmp_path, encoder=first).search('programming')
    second = FakeEmbedder()
    second.key = 'fake:v2'
    SemanticRetriever(tmp_path, encoder=second).search('programming')

    assert len(second.batches) == 1


def test_mcp_config_for_both_backends(monkeypatch, tmp_path):
    from aptivi.automation.ai.agents.mcp import (
        _make_codex_overrides,
        _make_mcp_config,
    )
    from aptivi.runtime.config import paths as config_paths
    from aptivi.runtime.config import settings as config_settings
    monkeypatch.setattr(config_paths, 'APP_DIR', tmp_path)
    monkeypatch.setattr(config_settings, 'SIMPLIFY_ENABLED', False)
    monkeypatch.setenv('APTIVI_GMAIL_ENABLED', 'false')
    server = _make_mcp_config(9222)['mcpServers']['screening']

    assert server['args'] == [
        '-m',
        'aptivi.automation.integrations.screening_mcp',
    ]
    assert server['env']['APTIVI_DIR'] == str(tmp_path)
    args = _make_codex_overrides(9222)

    assert any('mcp_servers.screening.args=' in arg for arg in args)

    assert any(
        'mcp_servers.screening.env.APTIVI_DIR=' in arg
        for arg in args
    )


def test_mcp_tool_registration(tmp_path):
    pytest.importorskip('mcp')
    from aptivi.automation.integrations.screening_mcp import build_server
    assert build_server(
        SemanticRetriever(tmp_path, use_embeddings=False),
    ) is not None
