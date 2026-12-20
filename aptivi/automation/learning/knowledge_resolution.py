from __future__ import annotations

import difflib
import os
import shlex
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import typer

from aptivi.automation.learning.memory import Memory
from aptivi.automation.learning.semantic_retrieval.corpus import (
    append_answer,
    parse_answers,
)
from aptivi.runtime.config import loaders as config_loaders


@dataclass(frozen=True)
class Resolution:
    indices: tuple[int, ...]
    kind: str
    title: str = ''
    question: str = ''
    answer: str = ''


def _visible(value: str) -> str:
    return ''.join(c for c in value if c.isprintable() or c in '\n\t')


def _edit_text(initial: str) -> str | None:
    """Edit a private temporary Markdown file, without relying on Typer internals."""
    editor = os.environ.get('VISUAL') or os.environ.get('EDITOR')

    if not editor:
        editor = 'notepad' if os.name == 'nt' else 'vi'

    try:
        command = shlex.split(editor, posix=os.name != 'nt')

        if not command:
            raise ValueError('Empty editor command')
        with tempfile.TemporaryDirectory(prefix='aptivi-edit-') as directory:
            path = Path(directory) / 'answer.md'
            path.write_bytes(
                initial.encode('utf-8'),
            )
            subprocess.run(
                [*command, str(path)],
                check=True,
            )
            edited = path.read_bytes().decode('utf-8')

    except (OSError, ValueError, subprocess.SubprocessError):
        typer.echo(
            'Could not open or read the editor. Check VISUAL or EDITOR and retry.',
            err=True,
        )

        return None

    return edited if edited != initial else None


def select_issues(raw: str, available: set[int]) -> tuple[int, ...]:
    """The user selects groups; no model may add or omit issue identities."""

    try:
        numbers = tuple(
            int(part.strip())
            for part in raw.split(',')
        )

    except ValueError:
        raise ValueError('Enter comma-separated issue numbers') from None

    if (
        not numbers
        or len(set(numbers)) != len(numbers)
        or not set(numbers) <= available
    ):
        raise ValueError(
            'Select distinct, currently available issue numbers',
        )

    return numbers


def append_fact(knowledge: str, item: Resolution) -> str:
    """Add an explicitly confirmed clarification; never rewrite unrelated facts."""
    block = f'### {item.title}\n\n**Question:** {item.question}\n\n**Answer:**\n\n{item.answer.strip(chr(10) + chr(13))}\n'

    if block in knowledge:
        return knowledge

    return (
        (
            knowledge + ('\n' if knowledge.endswith('\n') else '\n\n')
            + '## Human-confirmed clarification\n\n'
        )
        + block
    )


def _build_changes(
    knowledge: str,
    bank: str,
    decisions: list[Resolution],
) -> tuple[str, str]:
    for item in decisions:
        if item.kind == 'narrative':
            bank = append_answer(
                bank,
                item.title,
                item.question,
                item.answer,
            )

        elif item.kind == 'fact':
            knowledge = append_fact(knowledge, item)

    return knowledge, bank


def _diff(old: str, new: str, name: str) -> None:
    delta = ''.join(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=f'{name} (current)',
            tofile=f'{name} (proposed)',
        ),
    )

    if delta:
        typer.echo(
            _visible(delta),
        )


def resolve_interactively(memory: Memory | None = None) -> None:
    """Stage user-authored changes, review both files, then close selected issues."""
    memory = memory or Memory()
    profile = config_loaders.load_profile()
    knowledge, issues = memory.resolution_snapshot(profile)
    bank = memory.read_screening_answers()

    if not issues:
        typer.echo('No unresolved applicant knowledge issues.')

        return
    decisions: list[Resolution] = []
    typer.echo(
        f'{len(issues)} unresolved applicant knowledge issues.',
    )
    typer.echo(
        'Select issue numbers to group them yourself. /back, /done, /quit',
    )

    try:
        while True:
            available = (
                set(
                    range(
                        1,
                        len(issues) + 1,
                    ),
                )
                - {
                    i
                    for d in decisions
                    for i in d.indices
                }
            )

            if not available:
                break

            for i in sorted(available):
                issue = issues[i - 1]
                typer.echo(
                    _visible(
                        f'[{i}] {issue["title"]}: {issue["detail"]}',
                    ),
                )
            selection = typer.prompt(
                'Group (e.g. 1,3)',
                default=str(min(available)),
            ).strip()

            if selection == '/quit':
                return

            if selection == '/done':
                break

            if selection == '/back':
                if decisions:
                    decisions.pop()
                continue

            if selection == '/skip':
                decisions.append(
                    Resolution(
                        (min(available),),
                        'skip',
                    ),
                )
                continue

            try:
                indices = select_issues(selection, available)

            except ValueError as exc:
                typer.echo(
                    str(exc),
                    err=True,
                )
                continue
            # The user, not a language model, authors the reusable question.
            title = typer.prompt(
                'Topic',
                default=issues[indices[0] - 1]['title'],
            ).strip()

            question = typer.prompt(
                'Reference question',
                default=(
                    issues[indices[0] - 1]['detail']
                    if len(indices) == 1
                    else ''
                ),
            ).strip()

            if not title or not question:
                typer.echo(
                    'A topic and reference question are required; group remains open.',
                )
                continue
            answer = typer.prompt(
                'Answer (/editor for multiline, /skip, /back, /done, /quit)',
                default='',
                show_default=False,
            )

            if answer == '/quit':
                return

            if answer == '/done':
                break

            if answer == '/back':
                if decisions:
                    decisions.pop()
                continue

            if answer == '/editor':
                answer = _edit_text('') or ''

            if not answer.strip() or answer == '/skip':
                decisions.append(
                    Resolution(indices, 'skip'),
                )
                continue

            while True:
                kind = typer.prompt(
                    'Store response as 1 (reusable screening answer) or 2 (factual '
                    'knowledge)',
                    default='1',
                ).strip()

                if kind in (
                    '1',
                    '2',
                    '/skip',
                    '/back',
                    '/done',
                    '/quit',
                ):
                    break
                typer.echo('Choose 1 or 2.')

            if kind == '/quit':
                return

            if kind == '/done':
                break

            if kind == '/back':
                continue

            if kind == '/skip':
                decisions.append(
                    Resolution(indices, 'skip'),
                )
                continue
            item = Resolution(
                indices,
                'narrative' if kind == '1' else 'fact',
                title,
                question,
                answer,
            )

            try:
                _build_changes(knowledge, bank, [*decisions, item])

            except ValueError as exc:
                typer.echo(
                    _visible(
                        str(exc),
                    ),
                    err=True,
                )

                typer.echo(
                    'Group remains open. Edit the source bank explicitly if replacing an '
                    'existing answer.',
                )
                continue
            decisions.append(item)
        accepted = [item for item in decisions if item.kind != 'skip']

        if not accepted:
            typer.echo('No answers supplied; nothing changed.')

            return
        updated_knowledge, updated_bank = _build_changes(
            knowledge,
            bank,
            accepted,
        )
        # Explicit opt-in to edit existing facts, especially superseded consent or dates.
        # No LLM consolidation or conflict resolution is performed.
        if any(item.kind == 'fact' for item in accepted):
            if typer.confirm(
                'Edit proposed KNOWLEDGE.md to replace outdated or conflicting facts?',
                default=False,
            ):
                edited = _edit_text(updated_knowledge)

                if edited is not None:
                    if not edited.strip():
                        raise ValueError(
                            'Refusing an empty knowledge document',
                        )
                    updated_knowledge = edited
        parse_answers(updated_bank)
        _diff(knowledge, updated_knowledge, 'KNOWLEDGE.md')
        _diff(bank, updated_bank, 'EXPERIENCE_ANSWERS.md')
        resolved = [
            issues[i - 1]['id']
            for item in accepted
            for i in item.indices
        ]

        typer.echo(
            'Proposed issue closures (verify every selected issue is answered):',
        )

        for item in accepted:
            for i in item.indices:
                typer.echo(
                    _visible(f'- {issues[i - 1]["title"]}'),
                )

        if not typer.confirm(
            'Save these changes and close the selected issues?',
            default=False,
        ):
            typer.echo('No changes saved.')

            return
        count = memory.commit_resolution(
            profile,
            knowledge,
            updated_knowledge,
            issues,
            resolved,
            answer_snapshot=bank,
            updated_answers=updated_bank,
        )

        typer.echo(
            f'Changes saved; {count} issue(s) resolved. Screening index refreshes on next search.',
        )

        if count != len(resolved):
            typer.echo(
                'Some issues changed during review and remain open.',
            )

    except (EOFError, KeyboardInterrupt, typer.Abort):
        typer.echo('\nResolution cancelled; no changes saved.')
