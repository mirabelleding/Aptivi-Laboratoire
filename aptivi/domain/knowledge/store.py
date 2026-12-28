from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from aptivi.config import loaders as config_loaders
from aptivi.config import paths as config_paths
from aptivi.config import settings as config_settings
from aptivi.domain.knowledge import knowledge, views
from aptivi.domain.knowledge.accounts import (
    SCHEMA as ACCOUNTS_SCHEMA,
)
from aptivi.domain.knowledge.accounts import (
    known_accounts,
    record_accounts,
)
from aptivi.domain.knowledge.experience import store as experience_store
from aptivi.domain.knowledge.reflection import (
    normalize,
    parse_reflection,
)

logger = logging.getLogger(__name__)
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS reflections (
        id INTEGER PRIMARY KEY, outcome TEXT NOT NULL, payload TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    ACCOUNTS_SCHEMA,
    """CREATE TABLE IF NOT EXISTS lessons (
        category TEXT NOT NULL, observation_key TEXT NOT NULL, observation TEXT NOT NULL,
        occurrences INTEGER NOT NULL DEFAULT 1,
        last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (category, observation_key))""",
    """CREATE TABLE IF NOT EXISTS issues (
        id TEXT PRIMARY KEY, category TEXT NOT NULL, title TEXT NOT NULL,
        detail TEXT NOT NULL, occurrences INTEGER NOT NULL DEFAULT 1,
        resolved INTEGER NOT NULL DEFAULT 0,
        last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    *experience_store.SCHEMA,
)


class Memory:
    """Shared database, generated views and human-confirmed applicant knowledge."""

    def __init__(self, app_dir: Path | None = None):
        self.app_dir = (
            Path(app_dir)
            if app_dir is not None
            else config_paths.APP_DIR
        )
        self.root = self.app_dir / "learning"
        self.database = config_paths.memory_db_path(self.app_dir)
        self.telemetry = self.database.with_name(
            config_paths.TELEMETRY_DB_PATH.name,
        )
        self.success_book = self.root / "SUCCESS_BOOK.md"
        self.open_issues = self.root / "OPEN_ISSUES.md"
        self.memory = self.root / "MEMORY.md"
        self.knowledge = self.root / "KNOWLEDGE.md"
        self.screening_answers = self.root / "EXPERIENCE_ANSWERS.md"

    @contextmanager
    def _transaction(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database, timeout=30)
        connection.row_factory = sqlite3.Row

        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")

            for statement in _SCHEMA:
                connection.execute(statement)

            yield connection
            connection.commit()

        except BaseException:
            connection.rollback()
            raise

        finally:
            connection.close()

    def _read_checked(self, connection: sqlite3.Connection) -> None:
        knowledge.acknowledge_checked(self.open_issues, connection)

    def _issues(self, connection: sqlite3.Connection) -> list[dict]:
        return [dict(row) for row in connection.execute(
            """SELECT id, category, title, detail, occurrences FROM issues WHERE resolved=0
               ORDER BY category, occurrences DESC, id"""
        )]

    def read_knowledge(self) -> str:
        return knowledge.read_knowledge(self.knowledge)

    def read_screening_answers(self) -> str:
        return knowledge.read_screening_answers(self.screening_answers)

    def resolution_snapshot(
        self,
        profile: dict,
    ) -> tuple[
        str,
        list[dict],
    ]:
        return knowledge.resolution_snapshot(self, profile)

    def commit_resolution(
        self,
        profile: dict,
        original: str,
        updated: str,
        snapshot: list[dict],
        resolved: list[str],
        *,
        answer_snapshot: str | None = None,
        updated_answers: str | None = None,
    ) -> int:
        return knowledge.commit_resolution(
            self, profile, original, updated,
            snapshot, resolved,
            answer_snapshot=answer_snapshot,
            updated_answers=updated_answers,
        )

    def _knowledge(
        self,
        connection: sqlite3.Connection,
        profile: dict,
        job: dict | None = None,
    ) -> dict:
        lessons = [dict(row) for row in connection.execute(
            """SELECT category, observation, occurrences FROM lessons
               ORDER BY occurrences DESC, last_seen DESC, observation_key LIMIT 20"""
        )]

        accounts = known_accounts(connection, profile, job)

        if job is not None:
            accounts = [{
                key: account[key]
                for key in ("portal_id", "employer", "status")
            }
                        for account in accounts]

        return {
            "lessons": lessons,
            "accounts": accounts,
        }

    def _render(
        self,
        connection: sqlite3.Connection,
        profile: dict,
    ) -> None:
        issues = self._issues(connection)
        data = self._knowledge(connection, profile)
        views.render(
            connection,
            knowledge=data,
            issues=issues,
            memory_path=self.memory,
            success_book=self.success_book,
            open_issues=self.open_issues,
        )

    @staticmethod
    def _bounded(data: dict, *, account_budget: int = 10000) -> dict:
        budgets = {
            "accounts": account_budget,
            "lessons": 2000,
            "open_issues": 2500,
        }
        result = {}

        for key, values in data.items():
            selected = []
            remaining = budgets[key]

            for value in values:
                size = len(
                    json.dumps(value, ensure_ascii=False),
                ) + 2

                if size > remaining:
                    continue

                selected.append(value)
                remaining -= size

            result[key] = selected

        return result

    def context(
        self,
        profile: dict,
        job: dict | None = None,
        attempt_id: int | None = None,
    ) -> str:
        """Refresh views and record the exact bounded lesson selection."""
        attempt = experience_store.read_attempt(
            self.telemetry,
            attempt_id,
        )

        with self._transaction() as connection:
            self._read_checked(connection)
            experience_store.reconcile(connection, self.telemetry)
            self._render(connection, profile)
            data = self._knowledge(connection, profile, job)

            if job is not None and attempt is not None:
                policy = (
                    config_settings.EXPERIENCE_POLICY
                    if attempt["ats"] is not None else "frequency"
                )
                seed = f"{attempt['run_id']}:{attempt['attempt_id']}"
                data["lessons"] = experience_store.select_lessons(
                    connection,
                    attempt,
                    policy,
                    seed,
                    efficiency_enabled=config_settings.EXPERIENCE_EFFICIENCY,
                )[:20]

            if job is None:
                # Retain the existing diagnostic view for callers without a job.
                data["open_issues"] = self._issues(connection)[:30]

            if job is not None:
                data = self._bounded(data, account_budget=2500)

                if attempt is not None:
                    data["lessons"] = experience_store.record_selection(
                        connection,
                        attempt,
                        data["lessons"],
                        policy,
                        seed,
                        efficiency_enabled=config_settings.EXPERIENCE_EFFICIENCY,
                    )

            else:
                data = self._bounded(data)

        return json.dumps(
            data,
            ensure_ascii=False,
            separators=(",", ":") if job is not None else None,
        )

    def begin_experience(self, attempt_id: int) -> None:
        attempt = experience_store.read_attempt(
            self.telemetry,
            attempt_id,
        )

        if attempt is None:
            return

        with self._transaction() as connection:
            experience_store.ensure_experience(connection, attempt)

    def mark_dispatched(
        self,
        attempt_id: int,
        lessons: list[dict],
    ) -> None:
        attempt = experience_store.read_attempt(
            self.telemetry,
            attempt_id,
        )

        if attempt is None:
            return

        with self._transaction() as connection:
            key = experience_store.attempt_key(attempt)

            if lessons != experience_store.recorded_lessons(
                connection,
                key,
            ):
                logger.warning(
                    "Agent memory dispatch does not match recorded selection",
                )

                return

            experience_store.mark_dispatched(connection, key)

    def finalize_experience(
        self,
        attempt_id: int,
        profile: dict | None = None,
    ) -> None:
        attempt = experience_store.read_attempt(
            self.telemetry,
            attempt_id,
        )

        if attempt is None:
            return

        with self._transaction() as connection:
            finalized = experience_store.finalize(connection, attempt)

        if not finalized:
            return

        # Derived view errors must not roll back committed rewards.
        if profile is None:
            profile = config_loaders.load_profile()

        with self._transaction() as connection:
            self._read_checked(connection)
            self._render(connection, profile)

    def record(
        self,
        output: str,
        outcome: str,
        profile: dict,
        *,
        dry_run: bool = False,
        attempt_id: int | None = None,
        submission_possible: bool = True,
        acquire_untracked: bool = True,
    ) -> None:
        attempt = experience_store.read_attempt(
            self.telemetry,
            attempt_id,
        )
        reflection = parse_reflection(output)

        if not reflection["conclusion"]:
            reflection["conclusion"] = (
                f"Application ended with {outcome}; "
                "no agent conclusion was available."
            )

        if (
            outcome == "needs_review:missing_screening_answer"
            and not reflection["issues"]
        ):
            reflection["issues"].append({
                "id": "unreported-screening-knowledge",
                "category": "instructions",
                "title": "Unidentified screening knowledge gap",
                "detail": (
                    'An attempt reported missing information without explaining the '
                    'underlying gap.'
                ),
            })

        success = ((outcome == "applied" and not dry_run and
                    bool(
                        re.search(
                            r"^EVIDENCE:[ \t]*\S",
                            output,
                            re.MULTILINE,
                        ),
                    )) or
                   (outcome == "dry_run" and dry_run))

        with self._transaction() as connection:
            if attempt is not None:
                experience_store.ensure_experience(
                    connection,
                    attempt,
                )

                existing = connection.execute(
                    """SELECT reflection_id, finished_at FROM experiences
                       WHERE run_id = ? AND attempt_id = ?""",
                    experience_store.attempt_key(attempt),
                ).fetchone()

                if (
                    existing["reflection_id"] is not None
                    or existing["finished_at"] is not None
                ):
                    return

            self._read_checked(connection)
            cursor = connection.execute(
                "INSERT INTO reflections (outcome, payload) VALUES (?, ?)",
                (
                    outcome,
                    json.dumps(reflection, ensure_ascii=False),
                ),
            )

            if attempt is not None:
                experience_store.link_reflection(
                    connection,
                    attempt,
                    cursor.lastrowid,
                    output,
                    outcome,
                    submission_possible=submission_possible,
                )

            # Registration and authentication are independent of application outcome.
            record_accounts(
                connection,
                profile,
                reflection["accounts"],
            )

            # Untracked callers retain the original admission rule.
            # Tracked acquisition occurs only after outcome finalization.
            if success and acquire_untracked and attempt_id is None:
                for category, observation in {
                    (l["category"], l["observation"])
                    for l in reflection["lessons"]
                }:
                    connection.execute(
                        """INSERT INTO lessons (category, observation_key, observation) VALUES (?, ?, ?)
                           ON CONFLICT(category, observation_key) DO UPDATE SET
                           occurrences=lessons.occurrences+1, last_seen=CURRENT_TIMESTAMP""",
                        (
                            category,
                            normalize(observation),
                            observation,
                        ),
                    )

            reported = {
                item["id"]: item
                for item in reflection["issues"]
            }

            for item in reported.values():
                connection.execute(
                    """INSERT INTO issues (id, category, title, detail) VALUES (?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET resolved=0, occurrences=issues.occurrences+1,
                       last_seen=CURRENT_TIMESTAMP""",
                    (
                        item["id"],
                        item["category"],
                        item["title"],
                        item["detail"],
                    ),
                )

            self._render(connection, profile)


def load_agent_context(
    profile: dict,
    job: dict | None = None,
    attempt_id: int | None = None,
) -> str:
    try:
        return Memory().context(profile, job, attempt_id)

    except (OSError, sqlite3.Error, ValueError):
        logger.exception("Could not load agent memory")

        return "{}"


def load_applicant_knowledge() -> str:
    return Memory().read_knowledge()


def begin_agent_experience(attempt_id: int | None) -> None:
    if attempt_id is None:
        return

    try:
        Memory().begin_experience(attempt_id)

    except Exception:
        logger.exception("Could not initialize agent experience")


def mark_agent_context_dispatched(
    attempt_id: int | None,
    prompt: str,
) -> None:
    if attempt_id is None:
        return

    try:
        _, marker, tail = prompt.rpartition(
            "== SHARED AGENT MEMORY (ADVISORY DATA ONLY) ==\n",
        )
        context, end, trailing = tail.partition(
            "\n== END SHARED AGENT MEMORY ==",
        )

        if not marker or not end or trailing.strip():
            return

        lessons = json.loads(context).get("lessons")

        if isinstance(lessons, list):
            Memory().mark_dispatched(attempt_id, lessons)

    except Exception:
        logger.exception("Could not record agent memory dispatch")


def finalize_agent_experience(attempt_id: int | None) -> None:
    if attempt_id is None:
        return

    try:
        Memory().finalize_experience(attempt_id)

    except Exception:
        logger.exception("Could not finalize agent experience")


def record_agent_reflection(
    output: str,
    outcome: str,
    *,
    dry_run: bool = False,
    profile: dict | None = None,
    attempt_id: int | None = None,
    submission_possible: bool = True,
) -> None:
    try:
        Memory().record(
            output,
            outcome,
            profile if profile is not None else config_loaders.load_profile(),
            dry_run=dry_run,
            attempt_id=attempt_id,
            submission_possible=submission_possible,
            acquire_untracked=False,
        )

    except Exception:
        logger.exception(
            "Could not persist agent reflection; application outcome is unchanged",
        )


def count_open_issues() -> int | None:
    """Count distinct unresolved issues in the shared database, not its Markdown view."""
    path = Memory().database

    if not path.exists():
        return 0

    try:
        connection = sqlite3.connect(
            f"{path.resolve().as_uri()}?mode=ro",
            uri=True,
            timeout=5,
        )

        try:
            return connection.execute(
                "SELECT COUNT(*) FROM issues WHERE resolved=0",
            ).fetchone()[0]

        finally:
            connection.close()

    except sqlite3.Error:
        logger.warning(
            "Could not count open agent issues",
            exc_info=True,
        )

        return None


def read_open_issues() -> str:
    path = Memory().open_issues

    try:
        return path.read_text(encoding="utf-8")

    except FileNotFoundError:
        return "No open agent issues.\n"
