from __future__ import annotations

import re
from dataclasses import asdict
from pathlib import Path

import numpy as np

from aptivi.config.paths import memory_db_path
from aptivi.domain.knowledge.retrieval.corpus import (
    digest,
    normalize,
    parse_answers,
)
from aptivi.domain.knowledge.retrieval.encoder import (
    EmbeddingEncoder,
    LocalEmbeddingEncoder,
    _normalize_embedding,
)
from aptivi.domain.knowledge.retrieval.vector_index import (
    KnowledgeSourceChanged,
    VectorIndex,
)

_STOP_WORDS = set(
    (
        "a an the of to in for with and or is are do did does "
        "have has you your me my i what how which describe tell "
        "about can could"
    ).split()
)


def _tokens(text: str) -> set[str]:
    return (
        set(
            re.findall(
                r"[\w+#]+",
                text.casefold(),
            ),
        )
        - _STOP_WORDS
    )


def _lexical_similarity(question: str, reference: str) -> float:
    query_tokens = _tokens(question)
    reference_tokens = _tokens(reference)

    return (
        len(query_tokens & reference_tokens)
        / (len(query_tokens) * len(reference_tokens)) ** .5
        if query_tokens and reference_tokens
        else 0.
    )


class SemanticRetriever:
    def __init__(
        self,
        app_dir: Path,
        *,
        encoder: EmbeddingEncoder | None = None,
        use_embeddings: bool = True,
    ):
        self.index = VectorIndex(
            memory_db_path(app_dir),
            app_dir / "learning" / "EXPERIENCE_ANSWERS.md",
        )
        self.cache = app_dir / "screening-models"
        self.encoder = encoder
        self.use_embeddings = use_embeddings
        self.fallback_reason = None

    def _dense_retrieval(self, question: str, entries):
        if self.encoder is None:
            self.encoder = LocalEmbeddingEncoder(self.cache)

        encoder = self.encoder
        query_vector = _normalize_embedding(
            encoder.query(question),
        )
        cached = self.index.cached(encoder.key)
        vectors = {}
        missing = []

        for entry in entries:
            key = digest(entry.search_text)
            raw = cached.get(key)

            if raw is not None:
                try:
                    value = _normalize_embedding(
                        np.frombuffer(raw, dtype="<f4")
                    )

                    if value.shape == query_vector.shape:
                        vectors[key] = value.tobytes()
                        continue

                except ValueError:
                    pass

            missing.append(entry)

        if missing:
            generated = list(
                encoder.passages(
                    [entry.search_text for entry in missing]
                ),
            )

            if len(generated) != len(missing):
                raise ValueError("Unexpected embedding count")

            for entry, raw in zip(missing, generated):
                value = _normalize_embedding(raw)

                if value.shape != query_vector.shape:
                    raise ValueError(
                        "Unexpected embedding dimensions",
                    )

                vectors[digest(entry.search_text)] = value.tobytes()

        scores = [
            float(
                np.clip(
                    np.dot(
                        query_vector,
                        np.frombuffer(
                            vectors[digest(entry.search_text)],
                            dtype="<f4",
                        ),
                    ),
                    -1,
                    1,
                ),
            )
            for entry in entries
        ]

        return scores, encoder.key, vectors

    def search(self, question: str, limit: int = 3) -> dict:
        """Rank candidate answers without asserting suitability."""

        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > 4000
        ):
            raise ValueError(
                "Question must contain 1–4000 characters",
            )

        if not isinstance(limit, int) or not 1 <= limit <= 5:
            raise ValueError("Limit must be between 1 and 5")

        for _ in range(2):
            snapshot = self.index.read_source()
            entries = parse_answers(snapshot)
            method, model, vectors = "lexical", None, {}
            reason = self.fallback_reason

            scores = [
                _lexical_similarity(question, entry.search_text)
                for entry in entries
            ]

            # Exact matches require no neural inference.
            exact = [
                normalize(question) == normalize(entry.question)
                for entry in entries
            ]

            if (
                entries
                and self.use_embeddings
                and not any(exact)
                and reason is None
            ):
                try:
                    scores, model, vectors = self._dense_retrieval(
                        question,
                        entries,
                    )
                    method = "cosine"

                except Exception as exc:
                    # Exclude applicant text and provider diagnostics.
                    reason = self.fallback_reason = type(exc).__name__

            try:
                self.index.sync(snapshot, entries, model, vectors)

                if self.index.read_source() != snapshot:
                    raise KnowledgeSourceChanged(
                        "Screening answer bank changed during retrieval"
                    )

            except KnowledgeSourceChanged:
                continue

            order = sorted(
                range(
                    len(entries),
                ),
                key=lambda i: (
                    not exact[i],
                    -scores[i],
                    entries[i].answer_id,
                ),
            )

            candidates = [
                asdict(entries[i]) | {
                    "similarity": round(
                        1. if exact[i] else scores[i],
                        6,
                    ),
                    "exact_question": exact[i],
                }
                for i in order
                if exact[i] or scores[i] > 0
            ][:limit]

            return {
                "method": method,
                "fallback_reason": reason,
                "candidates": candidates,
                "note": (
                    "Scores rank candidates; they are not "
                    "suitability probabilities. "
                    "Reject incompatible answers."
                ),
            }

        raise KnowledgeSourceChanged(
            "Screening answer bank changed repeatedly; retry"
        )