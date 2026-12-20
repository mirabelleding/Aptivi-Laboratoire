from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from aptivi.automation.learning.semantic_retrieval.corpus import (
    CorpusEntry,
    digest,
)

_SCHEMA = '''CREATE TABLE IF NOT EXISTS screening_answers (
    answer_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    embedding_hash TEXT NOT NULL,
    embedding_model TEXT,
    embedding BLOB
)'''


class StaleSourceError(RuntimeError):
    """The human-authored source changed while retrieval was in progress."""


class VectorIndex:
    def __init__(self, database: Path, source: Path):
        self.database = database
        self.source = source

    def read_source(self) -> str:
        try:
            return self.source.read_text(encoding='utf-8')

        except FileNotFoundError:
            return ''

    def _connect(self):
        self.database.parent.mkdir(
            parents=True,
            exist_ok=True,
            mode=0o700,
        )
        connection = sqlite3.connect(self.database, timeout=30)
        connection.execute(_SCHEMA)

        return connection

    def cached(self, model: str) -> dict[str, bytes]:
        with closing(
            self._connect(),
        ) as connection:
            return dict(
                connection.execute(
                    'SELECT embedding_hash, embedding FROM screening_answers '
                    'WHERE embedding_model=? AND embedding IS NOT NULL',
                    (model,),
                ),
            )

    def sync(
        self,
        snapshot: str,
        entries: list[CorpusEntry],
        model: str | None,
        vectors: dict[str, bytes],
    ) -> None:
        """Synchronize under a short transaction, never during model inference."""
        with closing(
            self._connect(),
        ) as connection, connection:
            connection.execute('BEGIN IMMEDIATE')

            if self.read_source() != snapshot:
                raise StaleSourceError(
                    'Screening answer bank changed during retrieval',
                )
            present = {entry.answer_id for entry in entries}
            old = {
                row[0]
                for row in connection.execute(
                    'SELECT answer_id FROM screening_answers',
                )
            }
            connection.executemany(
                'DELETE FROM screening_answers WHERE answer_id=?',
                [(i,) for i in old - present],
            )

            for entry in entries:
                key = digest(entry.search_text)
                vector = vectors.get(key)
                connection.execute('''INSERT INTO screening_answers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(answer_id) DO UPDATE SET category=excluded.category,
                    title=excluded.title, question=excluded.question, answer=excluded.answer,
                    content_hash=excluded.content_hash, embedding_hash=excluded.embedding_hash,
                    embedding_model=CASE WHEN excluded.embedding IS NOT NULL THEN excluded.embedding_model
                        WHEN screening_answers.embedding_hash=excluded.embedding_hash THEN screening_answers.embedding_model END,
                    embedding=CASE WHEN excluded.embedding IS NOT NULL THEN excluded.embedding
                        WHEN screening_answers.embedding_hash=excluded.embedding_hash THEN screening_answers.embedding END''',
                    (
                        entry.answer_id,
                        entry.category,
                        entry.title,
                        entry.question,
                        entry.answer,
                        entry.content_hash,
                        key,
                        model if vector is not None else None,
                        vector,
                    ))
