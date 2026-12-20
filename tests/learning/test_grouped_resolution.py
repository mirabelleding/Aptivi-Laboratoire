import pytest
import typer
from aptivi.automation.learning.knowledge_resolution import (
    resolve_interactively,
    select_issues,
)
from aptivi.automation.learning.semantic_retrieval.corpus import (
    HEADER,
    parse_answers,
)
from aptivi.runtime.config import loaders as config_loaders

ISSUES = [
    {
        'id': 'go-experience',
        'title': 'Go experience',
        'detail': 'Go duration',
        'category': 'applicant_knowledge',
    },
    {
        'id': 'go-production',
        'title': 'Production Go',
        'detail': 'Production experience',
        'category': 'applicant_knowledge',
    },
    {
        'id': 'notice-period',
        'title': 'Notice period',
        'detail': 'Notice duration',
        'category': 'applicant_knowledge',
    },
]


class FakeMemory:
    def __init__(self):
        self.committed = None

    def resolution_snapshot(self, profile):
        return '# Applicant Knowledge\n', ISSUES

    def read_screening_answers(self):
        return HEADER

    def commit_resolution(
        self,
        profile,
        original,
        updated,
        snapshot,
        resolved,
        *,
        answer_snapshot,
        updated_answers,
    ):
        assert snapshot == ISSUES
        self.committed = (updated, updated_answers, resolved)

        return len(resolved)


@pytest.mark.parametrize('invalid', ['1,1', '4', '0', 'x', '', '1,'])
def test_invalid_group(invalid):
    with pytest.raises(ValueError):
        select_issues(invalid, {1, 2, 3})


def test_user_groups_and_skips(monkeypatch):
    memory = FakeMemory()
    monkeypatch.setattr(config_loaders, 'load_profile', lambda: {})
    responses = iter([
        '1,2',
        'Go',
        'Describe Go experience?',
        'No direct experience.',
        '1',
        '/skip',
    ])

    monkeypatch.setattr(
        typer,
        'prompt',
        lambda *a, **k: next(responses),
    )
    monkeypatch.setattr(typer, 'confirm', lambda *a, **k: True)
    resolve_interactively(memory)
    knowledge, bank, resolved = memory.committed

    assert knowledge == '# Applicant Knowledge\n'
    assert parse_answers(bank)[0].answer == 'No direct experience.'
    assert resolved == ['go-experience', 'go-production']


def test_back_undoes_group(monkeypatch):
    memory = FakeMemory()
    monkeypatch.setattr(config_loaders, 'load_profile', lambda: {})
    responses = iter([
        '1,2',
        'Go',
        'Describe Go?',
        'Old answer',
        '1',
        '/back',
        '2',
        'Production Go',
        'Go production?',
        'No direct production experience.',
        '1',
        '/done',
    ])

    monkeypatch.setattr(
        typer,
        'prompt',
        lambda *a, **k: next(responses),
    )
    monkeypatch.setattr(typer, 'confirm', lambda *a, **k: True)
    resolve_interactively(memory)

    assert memory.committed[2] == ['go-production']
    assert 'Old answer' not in memory.committed[1]
