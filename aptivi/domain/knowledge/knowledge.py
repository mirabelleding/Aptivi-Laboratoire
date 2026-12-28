from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from aptivi.domain.knowledge.retrieval.corpus import (
    HEADER,
    append_answer,
    parse_answers,
)
from aptivi.domain.knowledge.views import _atomic_write

if TYPE_CHECKING:
    from aptivi.domain.knowledge.store import Memory


_CHECKED = re.compile(
    r"^- \[[xX]\].*<!-- issue:([a-z0-9-]+) -->[ \t]*$",
    re.MULTILINE,
)


def acknowledge_checked(
    path: Path, connection: sqlite3.Connection,
) -> None:
    if not path.exists():
        return

    for identity in _CHECKED.findall(
        path.read_text(encoding="utf-8"),
    ):
        connection.execute(
            "UPDATE issues SET resolved=1 WHERE id=?",
            (identity,),
        )


def read_knowledge(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")

    except FileNotFoundError:
        return "# Applicant Knowledge\n"


def read_screening_answers(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")

    except FileNotFoundError:
        return HEADER


def resolution_snapshot(
    memory: Memory,
    profile: dict,
) -> tuple[
    str,
    list[dict],
]:
    with memory._transaction() as connection:
        memory._read_checked(connection)
        memory._render(connection, profile)
        knowledge = memory.read_knowledge()
        issues = [
            item
            for item in memory._issues(connection)
            if item["category"] == "applicant_knowledge"
        ]

    return knowledge, issues


def commit_resolution(
    memory: Memory,
    profile: dict,
    original: str,
    updated: str,
    snapshot: list[dict],
    resolved: list[str],
    *,
    answer_snapshot: str | None = None,
    updated_answers: str | None = None,
) -> int:
    """Save human-approved sources, then close only unchanged applicant issues."""

    if (answer_snapshot is None) != (updated_answers is None):
        raise ValueError(
            "Both answer-bank snapshots are required",
        )

    if updated_answers is not None:
        parse_answers(updated_answers)
    expected = {
        item["id"]: item
        for item in snapshot
        if item["category"] == "applicant_knowledge"
    }

    if not set(resolved) <= expected.keys():
        raise ValueError("Invalid issue closure")

    with memory._transaction() as connection:
        if memory.read_knowledge() != original:
            raise ValueError(
                "Knowledge changed during review; retry",
            )

        if (
            answer_snapshot is not None
            and memory.read_screening_answers() != answer_snapshot
        ):
            raise ValueError(
                "Answer bank changed during review; retry",
            )

        memory._read_checked(connection)
        current = {
            item["id"]: item
            for item in memory._issues(connection)
        }
        eligible = [
            identity
            for identity in resolved
            if current.get(identity) == expected[identity]
        ]

        if updated != original:
            _atomic_write(memory.knowledge, updated)

        if (
            updated_answers is not None
            and updated_answers != answer_snapshot
        ):
            _atomic_write(memory.screening_answers, updated_answers)
        connection.executemany(
            "UPDATE issues SET resolved=1 WHERE id=?",
            ((i,) for i in eligible),
        )
        memory._render(connection, profile)

    return len(eligible)


@dataclass(frozen=True)
class Resolution:
    indices: tuple[int, ...]
    kind: str
    title: str = ''
    question: str = ''
    answer: str = ''


def append_fact(knowledge: str, item: Resolution) -> str:
    """Add an explicitly confirmed clarification; never rewrite unrelated facts."""
    block = (
        f'### {item.title}\n\n'
        f'**Question:** {item.question}\n\n'
        f'**Answer:**\n\n{item.answer.strip(chr(10) + chr(13))}\n'
    )

    if block in knowledge:
        return knowledge

    return (
        (
            knowledge + ('\n' if knowledge.endswith('\n') else '\n\n')
            + '## Human-confirmed clarification\n\n'
        )
        + block
    )


def build_changes(
    knowledge: str,
    bank: str,
    decisions: list[Resolution],
) -> tuple[str, str]:
    for item in decisions:
        if item.kind == 'narrative':
            bank = append_answer(
                bank, item.title, item.question,
                item.answer,
            )

        elif item.kind == 'fact':
            knowledge = append_fact(knowledge, item)

    return knowledge, bank
