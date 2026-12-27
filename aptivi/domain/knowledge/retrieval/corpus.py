from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256

HEADER = '# Experience & Technical Screening Answers\n'
_HEADING = re.compile(r'^(#{1,3})[ \t]+(.+?)[ \t]*$', re.MULTILINE)
_QUESTION = re.compile(
    r'^\*\*Question:\*\*[ \t]*(.+?)[ \t]*$',
    re.MULTILINE,
)


def digest(text: str) -> str:
    return sha256(
        text.encode('utf-8'),
    ).hexdigest()


def normalize(text: str) -> str:
    return ' '.join(
        text.casefold().split(),
    )


@dataclass(frozen=True)
class CorpusEntry:
    answer_id: str
    category: str
    title: str
    question: str
    answer: str

    @property
    def search_text(self) -> str:
        return f'{self.category}\n{self.title}\n{self.question}'

    @property
    def content_hash(self) -> str:
        return digest(self.search_text + '\0' + self.answer)


def parse_answers(text: str) -> list[CorpusEntry]:
    """Parse H2 categories, H3 entries and one-line **Question:** markers.

    Blank separator lines are structural; all whitespace within the answer
    body is preserved. Reference notes outside H3 entries are not indexed.
    Duplicate reference questions are rejected rather than chosen arbitrarily.
    """
    headings = list(_HEADING.finditer(text))
    category = ''
    entries = []
    seen = set()

    for i, heading in enumerate(headings):
        level, title = heading.groups()

        if level == '##':
            category = title

        if level == '#':
            category = ''

        if level != '###':
            continue
        end = (
            headings[i + 1].start()
            if i + 1 < len(headings)
            else len(text)
        )
        body = text[heading.end():end]
        matches = list(_QUESTION.finditer(body))

        if len(matches) != 1 or body[:matches[0].start()].strip():
            raise ValueError(
                f'Invalid question marker in screening entry: {title}',
            )
        question = matches[0].group(1).strip()
        answer = body[matches[0].end():].strip('\n\r')

        if not question or not answer.strip():
            raise ValueError(f'Empty question or answer: {title}')
        identity = digest(
            normalize(question),
        )

        if identity in seen:
            raise ValueError(
                f'Duplicate screening question: {question}',
            )
        seen.add(identity)
        entries.append(
            CorpusEntry(identity, category, title, question, answer),
        )

    return entries


def append_answer(
    text: str,
    title: str,
    question: str,
    answer: str,
) -> str:
    """Append exactly one approved entry, validating lossless round-trip."""
    existing = parse_answers(text)

    if not all(v.strip() and '\n' not in v and '\r' not in v for v in (
        title,
        question,
    )):
        raise ValueError(
            'Title and question must be nonempty single lines',
        )
    answer = answer.strip('\n\r')
    identity = digest(
        normalize(question),
    )

    for entry in existing:
        if entry.answer_id == identity:
            if entry.answer == answer:
                return text
            raise ValueError(
                'Question already exists with a different answer; edit the bank '
                'explicitly',
            )
    block = f'### {title}\n\n**Question:** {question}\n\n{answer}\n'
    # Keep existing sections, including reference notes, byte-for-byte intact.
    # Only append a new category when the final one is not the resolver category.
    categories = [
        m.group(2)
        for m in _HEADING.finditer(text)
        if m.group(1) == '##'
    ]

    prefix = (
        ''
        if (
            categories
            and categories[-1] == 'Resolved screening answers'
        )
        else '## Resolved screening answers\n\n'
    )

    updated = (
        text + ('\n' if text.endswith('\n') else '\n\n') + prefix
        + block
    )
    parsed = parse_answers(updated)

    if (
        parsed[:-1] != existing
        or parsed[-1].answer != answer
        or parsed[-1].question != question
    ):
        raise ValueError(
            'Answer cannot be represented losslessly in this Markdown format',
        )

    return updated
