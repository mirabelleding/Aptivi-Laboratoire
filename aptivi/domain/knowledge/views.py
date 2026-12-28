from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from pathlib import Path

from aptivi.domain.knowledge.experience import store as experience_store


def _markdown(value: str) -> str:
    return re.sub(r"([\\`*_<>\[\]#|])", r"\\\1", value)


def _atomic_write(path: Path, text: str) -> None:
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return

    temporary = None

    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=".learning-",
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(
                stream.fileno(),
            )

        os.replace(temporary, path)

    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def render(
    connection: sqlite3.Connection,
    *,
    knowledge: dict,
    issues: list[dict],
    memory_path: Path,
    success_book: Path,
    open_issues: Path,
) -> None:
    lines = [
        "# Agent Memory", "",
        "Advisory observations; verify against current authoritative information.",
        "",
        "## Registered Accounts",
        "",
    ]

    if not knowledge["accounts"]:
        lines.append(
            "No accounts recorded for the configured portal identity.",
        )

    for account in knowledge["accounts"]:
        employer = _markdown(account["employer"] or "Unknown employer")
        lines.append(
            f"- {employer} — {_markdown(account['portal_id'])} — "
            f"{account['status']}",
        )

    lines.extend(("", "## Lessons", ""))

    for lesson in knowledge["lessons"]:
        lines.append(
            f"- {_markdown(lesson['category'])}: "
            f"{_markdown(lesson['observation'])}",
        )

    _atomic_write(memory_path, "\n".join(lines) + "\n")
    _atomic_write(
        success_book, experience_store.success_book(connection),
    )

    if not issues:
        open_issues.unlink(missing_ok=True)

        return

    lines = [
        "# Open Issues", "",
        "Run `aptivi knowledge` for applicant knowledge; "
        "resolve other issues offline in the instructions or code. "
        "Check an item to acknowledge resolution; unresolved issues can reopen. "
        "Deleting this file alone does not resolve issues.",
    ]
    categories = {
        "applicant_knowledge": "Applicant knowledge",
        "instructions": "Instructions",
        "technical": "Technical limitations",
    }

    for category, label in categories.items():
        matching = [
            item
            for item in issues
            if item["category"] == category
        ]

        if not matching:
            continue

        lines.extend(("", f"## {label}", ""))

        for item in matching:
            lines.append(
                f"- [ ] **{_markdown(item['title'])}** — "
                f"{_markdown(item['detail'])} "
                f"(observations: {item['occurrences']}) "
                f"<!-- issue:{item['id']} -->",
            )

    _atomic_write(open_issues, "\n".join(lines) + "\n")
