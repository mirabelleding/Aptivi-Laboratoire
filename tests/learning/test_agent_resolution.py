import json
import shlex
import sys

import pytest
import typer
from aptivi.automation.learning import knowledge_resolution
from aptivi.automation.learning.knowledge_resolution import (
    resolve_interactively,
)
from aptivi.automation.learning.memory import Memory
from aptivi.automation.learning.semantic_retrieval.corpus import parse_answers
from aptivi.runtime.config import loaders as config_loaders

ISSUE = {
    'id': 'notice-period',
    'category': 'applicant_knowledge',
    'title': 'Notice period',
    'detail': 'Required employment notice period.',
}
PROFILE = {'screening_answers': {}}
UPDATED = '# Applicant Knowledge\n\n- Notice period: two weeks.\n'


def prepare(tmp_path, monkeypatch):
    monkeypatch.setattr(
        config_loaders,
        'load_profile',
        lambda: PROFILE,
    )
    memory = Memory(tmp_path)
    memory.record(
        'REFLECTION: ' + json.dumps({'issues': [ISSUE]}),
        'failed',
        PROFILE,
    )

    return memory


def responses(monkeypatch, inputs, confirmations):
    inputs, confirmations = iter(inputs), iter(confirmations)
    monkeypatch.setattr(typer, 'prompt', lambda *a, **k: next(inputs))
    monkeypatch.setattr(
        typer,
        'confirm',
        lambda *a, **k: next(confirmations),
    )


def test_interactive_confirmation(tmp_path, monkeypatch):
    memory = prepare(tmp_path, monkeypatch)
    responses(
        monkeypatch,
        [
            '1',
            'Notice period',
            'What is your notice period?',
            'Two weeks',
            '2',
        ],
        [False, True],
    )
    resolve_interactively(memory)

    assert 'Two weeks' in memory.read_knowledge()
    assert not memory.open_issues.exists()
    assert not memory.screening_answers.exists()


def test_decline_does_not_save(tmp_path, monkeypatch):
    memory = prepare(tmp_path, monkeypatch)
    responses(
        monkeypatch,
        [
            '1',
            'Notice period',
            'Describe notice requirements?',
            'Two weeks',
            '1',
        ],
        [False],
    )
    resolve_interactively(memory)

    assert not memory.knowledge.exists()
    assert not memory.screening_answers.exists()
    assert memory.open_issues.exists()


def test_quit_does_not_save(tmp_path, monkeypatch):
    memory = prepare(tmp_path, monkeypatch)
    responses(monkeypatch, ['/quit'], [])
    resolve_interactively(memory)

    assert not memory.knowledge.exists()
    assert memory.open_issues.exists()


def test_verbatim_editor_answer(tmp_path, monkeypatch):
    memory = prepare(tmp_path, monkeypatch)
    original = 'First sentence.  Exact spacing.\n\nSecond paragraph.'
    responses(
        monkeypatch,
        [
            '1',
            'Notice period',
            'Describe your notice period?',
            '/editor',
            '1',
        ],
        [True],
    )

    monkeypatch.setattr(
        knowledge_resolution,
        '_edit_text',
        lambda *a, **k: original,
    )
    resolve_interactively(memory)

    assert (
        parse_answers(
            memory.read_screening_answers(),
        )[0].answer
        == original
    )
    assert not memory.knowledge.exists()
    assert not memory.open_issues.exists()


def test_stale_knowledge_cannot_be_overwritten(tmp_path, monkeypatch):
    memory = prepare(tmp_path, monkeypatch)
    original, issues = memory.resolution_snapshot(PROFILE)
    memory.knowledge.write_text(
        '# Applicant Knowledge\n- New fact.\n',
    )
    with pytest.raises(ValueError):
        memory.commit_resolution(
            PROFILE,
            original,
            UPDATED,
            issues,
            [ISSUE['id']],
        )

    assert 'New fact' in memory.read_knowledge()
    assert memory.open_issues.exists()


def test_stale_answer_bank_cannot_be_overwritten(
    tmp_path,
    monkeypatch,
):
    memory = prepare(tmp_path, monkeypatch)
    original, issues = memory.resolution_snapshot(PROFILE)
    bank = memory.read_screening_answers()
    memory.screening_answers.write_text('# Changed independently\n')
    with pytest.raises(ValueError, match='Answer bank changed'):
        memory.commit_resolution(
            PROFILE,
            original,
            UPDATED,
            issues,
            [ISSUE['id']],
            answer_snapshot=bank,
            updated_answers=bank,
        )

    assert not memory.knowledge.exists()
    assert memory.open_issues.exists()


def test_reopened_issue_is_not_closed_by_stale_snapshot(
    tmp_path,
    monkeypatch,
):
    memory = prepare(tmp_path, monkeypatch)
    original, issues = memory.resolution_snapshot(PROFILE)
    memory.record(
        'REFLECTION: ' + json.dumps({'issues': [ISSUE]}),
        'failed',
        PROFILE,
    )

    assert memory.commit_resolution(
        PROFILE,
        original,
        UPDATED,
        issues,
        [ISSUE['id']],
    ) == 0
    assert memory.open_issues.exists()


def test_editor_preserves_multiline_text(tmp_path, monkeypatch):
    script = tmp_path / 'fake editor.py'
    original = 'First sentence.  Exact spacing.\n\nSecond paragraph.'
    script.write_text(
        (
            (
                'import sys\nfrom pathlib import Path\nPath(sys.argv[1]).write_bytes('
                + repr(original.encode('utf-8'))
            )
            + ')\n'
        ),
        encoding='utf-8',
    )

    monkeypatch.setenv(
        'VISUAL',
        shlex.join([sys.executable, str(script)]),
    )

    assert knowledge_resolution._edit_text('') == original
    assert knowledge_resolution._edit_text(original) is None


def test_editor_failure_is_handled(monkeypatch):
    monkeypatch.setenv(
        'VISUAL',
        'aptivi-nonexistent-editor-0d08b7',
    )

    assert knowledge_resolution._edit_text('existing text') is None
