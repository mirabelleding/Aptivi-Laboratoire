import json
import logging
import re
import sqlite3
from contextlib import closing
from itertools import groupby
from pathlib import Path
from random import Random

from aptivi.automation.learning.experiential_learning.reward import (
    METRICS,
    efficiency_reward,
    success_reward,
)
from aptivi.automation.learning.experiential_learning.selection import (
    Candidate,
    Posterior,
    rank_candidates,
    thompson_rank,
)

logger = logging.getLogger(__name__)

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS experiences (
        run_id TEXT NOT NULL, attempt_id INTEGER NOT NULL,
        ats TEXT, agent TEXT NOT NULL, model TEXT NOT NULL,
        reasoning_effort TEXT, git_version TEXT, workers INTEGER NOT NULL,
        simplify_enabled INTEGER NOT NULL, dry_run INTEGER NOT NULL,
        started_at TEXT NOT NULL, finished_at TEXT,
        selection_policy TEXT, selection_seed TEXT,
        selection_efficiency INTEGER CHECK(selection_efficiency IN (0, 1)),
        dispatched INTEGER NOT NULL DEFAULT 0 CHECK(dispatched IN (0, 1)),
        reflection_id INTEGER REFERENCES reflections(id),
        terminal_report TEXT,
        evidence_reported INTEGER NOT NULL DEFAULT 0,
        submission_possible INTEGER NOT NULL DEFAULT 1,
        status TEXT, reason TEXT,
        reward INTEGER CHECK(reward IN (0, 1)),
        duration_ms INTEGER, total_tokens INTEGER, tool_calls INTEGER,
        duration_efficiency REAL, token_efficiency REAL, tool_efficiency REAL,
        efficiency_baselines TEXT,
        PRIMARY KEY (run_id, attempt_id))""",
    """CREATE TABLE IF NOT EXISTS lesson_acquisitions (
        category TEXT NOT NULL, observation_key TEXT NOT NULL,
        run_id TEXT NOT NULL, attempt_id INTEGER NOT NULL,
        PRIMARY KEY (category, observation_key, run_id, attempt_id),
        FOREIGN KEY (category, observation_key)
            REFERENCES lessons(category, observation_key),
        FOREIGN KEY (run_id, attempt_id)
            REFERENCES experiences(run_id, attempt_id))""",
    """CREATE TABLE IF NOT EXISTS lesson_exposures (
        run_id TEXT NOT NULL, attempt_id INTEGER NOT NULL,
        category TEXT NOT NULL, observation_key TEXT NOT NULL,
        position INTEGER NOT NULL, observation TEXT NOT NULL,
        occurrences INTEGER NOT NULL,
        PRIMARY KEY (run_id, attempt_id, category, observation_key),
        FOREIGN KEY (category, observation_key)
            REFERENCES lessons(category, observation_key),
        FOREIGN KEY (run_id, attempt_id)
            REFERENCES experiences(run_id, attempt_id))""",
    """CREATE INDEX IF NOT EXISTS idx_experience_pending
       ON experiences(run_id, attempt_id) WHERE finished_at IS NULL""",
    """CREATE INDEX IF NOT EXISTS idx_experience_context
       ON experiences(ats, simplify_enabled, finished_at)""",
    """CREATE INDEX IF NOT EXISTS idx_exposure_lesson
       ON lesson_exposures(category, observation_key)""",
)

_TERMINAL = re.compile(r"^RESULT:([^\s]+)[ \t]*$", re.MULTILINE)
_EVIDENCE = re.compile(r"^EVIDENCE:[ \t]*[^\s]", re.MULTILINE)
_CONTEXT = (
    "ats",
    "agent",
    "model",
    "reasoning_effort",
    "workers",
    "simplify_enabled",
)


def attempt_key(attempt: sqlite3.Row) -> tuple[str, int]:
    return attempt["run_id"], attempt["attempt_id"]


def _telemetry_connection(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        f"{path.resolve().as_uri()}?mode=ro",
        uri=True,
        timeout=2,
    )
    connection.row_factory = sqlite3.Row

    return connection


def read_attempt(
    path: Path,
    attempt_id: int | None,
) -> sqlite3.Row | None:
    if attempt_id is None or not path.is_file():
        return None

    try:
        with closing(
            _telemetry_connection(path),
        ) as connection:
            return connection.execute(
                "SELECT * FROM attempt_usage WHERE attempt_id = ?",
                (attempt_id,),
            ).fetchone()

    except (OSError, sqlite3.Error):
        logger.warning(
            "Could not read experience telemetry",
            exc_info=True,
        )

        return None


def ensure_experience(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
) -> None:
    connection.execute(
        """INSERT INTO experiences (
               run_id, attempt_id, ats, agent, model, reasoning_effort,
               git_version, workers, simplify_enabled, dry_run, started_at
           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(run_id, attempt_id) DO NOTHING""",
        (
            *attempt_key(attempt),
            attempt["ats"],
            attempt["agent"],
            attempt["model"],
            attempt["reasoning_effort"],
            attempt["git_version"],
            attempt["workers"],
            attempt["simplify_enabled"],
            attempt["dry_run"],
            attempt["started_at"],
        ),
    )


def select_lessons(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
    policy: str,
    seed: str,
    *,
    efficiency_enabled: bool,
) -> list[dict]:
    """Rank applicable lessons; historical unscoped observations remain eligible."""

    if policy == "frequency" or attempt["ats"] is None:
        return [dict(row) for row in connection.execute(
            """SELECT category, observation, occurrences FROM lessons
               ORDER BY occurrences DESC, last_seen DESC,
                        observation_key, category LIMIT 20""",
        )]

    # An acquired lesson is applicable to ATSs on which it was observed.
    # Unscoped legacy lessons have no inferred historical context.
    rows = connection.execute(
        """WITH contextual AS (
               SELECT x.category, x.observation_key,
                      SUM(e.reward = 1) AS successes,
                      SUM(e.reward = 0) AS failures
               FROM lesson_exposures AS x JOIN experiences AS e
                   USING (run_id, attempt_id)
               WHERE e.dispatched = 1 AND e.reward IS NOT NULL
                 AND e.ats = ? AND e.simplify_enabled = ?
               GROUP BY x.category, x.observation_key
           ), efficiency AS (
               SELECT x.category, x.observation_key,
                      AVG(e.duration_efficiency) AS duration,
                      AVG(e.token_efficiency) AS tokens,
                      AVG(e.tool_efficiency) AS tools
               FROM lesson_exposures AS x JOIN experiences AS e
                   USING (run_id, attempt_id)
               WHERE ? AND e.dispatched = 1 AND e.reward = 1
                 AND e.ats = ? AND e.agent = ? AND e.model = ?
                 AND e.reasoning_effort IS ? AND e.workers = ?
                 AND e.simplify_enabled = ?
                 AND e.duration_efficiency IS NOT NULL
                 AND e.token_efficiency IS NOT NULL
                 AND e.tool_efficiency IS NOT NULL
               GROUP BY x.category, x.observation_key HAVING COUNT(*) >= 3
           )
           SELECT l.*, COALESCE(c.successes, 0) AS successes,
                  COALESCE(c.failures, 0) AS failures,
                  f.duration, f.tokens, f.tools
           FROM lessons AS l
           LEFT JOIN contextual AS c USING (category, observation_key)
           LEFT JOIN efficiency AS f USING (category, observation_key)
           WHERE NOT EXISTS (
               SELECT 1 FROM lesson_acquisitions AS a
               WHERE a.category = l.category
                 AND a.observation_key = l.observation_key
           ) OR EXISTS (
               SELECT 1 FROM lesson_acquisitions AS a
               JOIN experiences AS e USING (run_id, attempt_id)
               WHERE a.category = l.category
                 AND a.observation_key = l.observation_key AND e.ats = ?
           )
           ORDER BY l.occurrences DESC, l.last_seen DESC,
                    l.observation_key, l.category""",
        (
            attempt["ats"],
            attempt["simplify_enabled"],
            int(efficiency_enabled),
            *(attempt[field] for field in _CONTEXT),
            attempt["ats"],
        ),
    )

    candidates = [
        Candidate(
            row["category"],
            row["observation"],
            row["occurrences"],
            Posterior(row["successes"], row["failures"]),
            (row["duration"], row["tokens"], row["tools"])
            if row["duration"] is not None else None,
        )
        for row in rows
    ]

    if policy == "thompson_sampling":
        ranked = thompson_rank(
            candidates,
            Random(seed),
            efficiency_enabled=efficiency_enabled,
        )

    elif policy == "posterior_mean":
        ranked = rank_candidates(
            candidates,
            [c.posterior.mean for c in candidates],
            efficiency_enabled=efficiency_enabled,
        )

    else:
        raise ValueError(f"Unknown experiential learning policy: {policy}")

    return [c.prompt_record() for c in ranked]


def recorded_lessons(
    connection: sqlite3.Connection,
    key: tuple[str, int],
) -> list[dict]:
    return [dict(row) for row in connection.execute(
        """SELECT category, observation, occurrences FROM lesson_exposures
           WHERE run_id = ? AND attempt_id = ? ORDER BY position""",
        key,
    )]


def record_selection(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
    lessons: list[dict],
    policy: str,
    seed: str,
    *,
    efficiency_enabled: bool = False,
) -> list[dict]:
    """Persist bounded selection once; repeat preparation reuses the snapshot."""
    ensure_experience(connection, attempt)
    key = attempt_key(attempt)
    cursor = connection.execute(
        """UPDATE experiences SET selection_policy = ?, selection_seed = ?,
               selection_efficiency = ?
           WHERE run_id = ? AND attempt_id = ? AND selection_policy IS NULL
             AND finished_at IS NULL""",
        (
            policy,
            seed if policy == "thompson_sampling" else None,
            int(efficiency_enabled and policy != "frequency"),
            *key,
        ),
    )

    if not cursor.rowcount:
        existing = connection.execute(
            """SELECT selection_policy, finished_at FROM experiences
               WHERE run_id = ? AND attempt_id = ?""",
            key,
        ).fetchone()

        if existing["finished_at"] is not None:
            raise ValueError("Cannot select for a finalized attempt")

        return recorded_lessons(connection, key)

    connection.executemany(
        """INSERT INTO lesson_exposures (
               run_id, attempt_id, category, observation_key,
               position, observation, occurrences
           ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            (
                *key,
                lesson["category"],
                " ".join(
                    lesson["observation"].split(),
                ).casefold(),
                i,
                lesson["observation"],
                lesson["occurrences"],
            )
            for i, lesson in enumerate(lessons)
        ),
    )

    return lessons


def mark_dispatched(
    connection: sqlite3.Connection,
    key: tuple[str, int],
) -> None:
    connection.execute(
        """UPDATE experiences SET dispatched = 1
           WHERE run_id = ? AND attempt_id = ?
             AND selection_policy IS NOT NULL AND finished_at IS NULL""",
        key,
    )


def link_reflection(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
    reflection_id: int,
    output: str,
    outcome: str,
    *,
    submission_possible: bool,
) -> None:
    ensure_experience(connection, attempt)
    reports = list(_TERMINAL.finditer(output))
    terminal = (
        len(reports) == 1 and reports[0][1].lower() == outcome
    )
    evidence = terminal and bool(
        _EVIDENCE.search(
            output[:reports[0].start()],
        ),
    )

    connection.execute(
        """UPDATE experiences SET reflection_id = ?, terminal_report = ?,
               evidence_reported = ?, submission_possible = ?
           WHERE run_id = ? AND attempt_id = ? AND reflection_id IS NULL
             AND finished_at IS NULL""",
        (
            reflection_id,
            outcome if terminal else None,
            int(evidence),
            int(submission_possible),
            *attempt_key(attempt),
        ),
    )


def _acquire_lessons(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
    reflection_id: int,
) -> None:
    payload = connection.execute(
        "SELECT payload FROM reflections WHERE id = ?",
        (reflection_id,),
    ).fetchone()[0]

    lessons = {
        (
            item["category"],
            " ".join(
                item["observation"].split(),
            ).casefold(),
        ):
        item["observation"]
        for item in json.loads(payload)["lessons"]
    }

    for (category, key), observation in sorted(
        lessons.items(),
    ):
        connection.execute(
            """INSERT INTO lessons (category, observation_key, observation)
               VALUES (?, ?, ?) ON CONFLICT(category, observation_key)
               DO UPDATE SET occurrences = lessons.occurrences + 1,
                             last_seen = CURRENT_TIMESTAMP""",
            (category, key, observation),
        )

        connection.execute(
            """INSERT INTO lesson_acquisitions VALUES (?, ?, ?, ?)""",
            (category, key, *attempt_key(attempt)),
        )


def _efficiency(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
    values: tuple[int | None, ...],
) -> tuple[list[float | None], dict]:
    scores, baselines = [], {}

    if attempt["ats"] is None:
        return [None] * len(METRICS), baselines

    history = list(connection.execute(
        """SELECT duration_ms, total_tokens, tool_calls FROM experiences
           WHERE reward = 1 AND finished_at < ?
             AND ats = ? AND agent = ? AND model = ?
             AND reasoning_effort IS ? AND workers = ?
             AND simplify_enabled = ?
           ORDER BY finished_at DESC, run_id, attempt_id DESC LIMIT 200""",
        (attempt["finished_at"], *(attempt[field] for field in _CONTEXT)),
    ))

    for metric, value in zip(METRICS, values, strict=True):
        score, baseline, n = efficiency_reward(
            value,
            [r[metric] for r in history if r[metric] is not None],
        )
        scores.append(score)
        baselines[metric] = {
            "median": baseline,
            "observations": n,
        }

    return scores, baselines


def finalize(
    connection: sqlite3.Connection,
    attempt: sqlite3.Row,
) -> bool:
    """Finalize exactly once from committed telemetry, not agent claims alone."""

    if attempt["finished_at"] is None:
        return False

    ensure_experience(connection, attempt)
    key = attempt_key(attempt)
    experience = connection.execute(
        "SELECT * FROM experiences WHERE run_id = ? AND attempt_id = ?",
        key,
    ).fetchone()

    if experience["finished_at"] is not None:
        return False

    reward = success_reward(
        attempt["status"],
        attempt["reason"],
        dry_run=bool(attempt["dry_run"]),
        terminal_report=(
            experience["terminal_report"] == (
                f"{attempt['status']}:{attempt['reason']}"
                if attempt["reason"] else attempt["status"]
            )
        ),
        evidence_reported=bool(experience["evidence_reported"]),
        submission_possible=bool(experience["submission_possible"]),
        dispatched=bool(experience["dispatched"]),
    )

    values = (
        attempt["duration_ms"],
        attempt["total_tokens"] if attempt["usage_complete"] else None,
        attempt["tool_calls"],
    )

    scores, baselines = (
        _efficiency(connection, attempt, values)
        if reward == 1 else ([None] * len(METRICS), {})
    )

    connection.execute(
        """UPDATE experiences SET finished_at = ?, status = ?, reason = ?,
               reward = ?, duration_ms = ?, total_tokens = ?, tool_calls = ?,
               duration_efficiency = ?, token_efficiency = ?,
               tool_efficiency = ?, efficiency_baselines = ?
           WHERE run_id = ? AND attempt_id = ?""",
        (
            attempt["finished_at"],
            attempt["status"],
            attempt["reason"],
            reward,
            *values,
            *scores,
            json.dumps(baselines),
            *key,
        ),
    )

    valid_dry_run = (
        attempt["dry_run"] and attempt["status"] == "dry_run"
        and experience["terminal_report"] == "dry_run"
        and experience["dispatched"]
    )

    if experience["reflection_id"] is not None and (
        reward == 1 or valid_dry_run
    ):
        _acquire_lessons(
            connection,
            attempt,
            experience["reflection_id"],
        )

    return True


def reconcile(connection: sqlite3.Connection, path: Path) -> None:
    """Recover pending experiences after a crash between database commits."""
    pending = connection.execute(
        "SELECT run_id, attempt_id FROM experiences WHERE finished_at IS NULL",
    ).fetchall()

    if not pending or not path.is_file():
        return

    try:
        with closing(
            _telemetry_connection(path),
        ) as telemetry:
            completed = []

            for key in pending:
                attempt = telemetry.execute(
                    """SELECT * FROM attempt_usage WHERE run_id = ?
                       AND attempt_id = ? AND finished_at IS NOT NULL""",
                    tuple(key),
                ).fetchone()

                if attempt is not None:
                    completed.append(attempt)

    except (OSError, sqlite3.Error):
        logger.warning(
            "Could not reconcile experience telemetry",
            exc_info=True,
        )

        return

    for attempt in sorted(completed, key=lambda a: a["finished_at"]):
        finalize(connection, attempt)


def success_book(connection: sqlite3.Connection) -> str:
    """Render a bounded diagnostic index without replaying agent transcripts."""
    lines = [
        "# Success Book",
        "",
        "Generated from finalized experiences with agent-reported submission "
        "evidence. Not independent submission verification. Latest 100.",
        "",
    ]

    rows = connection.execute(
        """WITH recent AS (
               SELECT run_id, attempt_id, ats, agent, model, git_version,
                      finished_at, reflection_id, duration_ms
               FROM experiences WHERE reward = 1
               ORDER BY finished_at DESC, run_id, attempt_id DESC LIMIT 100
           )
           SELECT r.*, l.category, l.observation FROM recent AS r
           LEFT JOIN lesson_acquisitions AS a USING (run_id, attempt_id)
           LEFT JOIN lessons AS l USING (category, observation_key)
           ORDER BY r.finished_at DESC, r.run_id, r.attempt_id DESC,
                    l.category, l.observation_key""",
    )

    def safe(value: object) -> str:
        text = " ".join(
            str(value or "unknown").split(),
        )

        return re.sub(r"([\\`*_<>\[\]#|])", r"\\\1", text)

    for _, group in groupby(rows, key=attempt_key):
        row = next(group)
        lines.extend(
            (
                f"## {safe(row['run_id'])} / {row['attempt_id']}",
                "",
                f"- ATS: {safe(row['ats'])}; backend: {safe(row['agent'])}; "
                f"model: {safe(row['model'])}",
                f"- Revision: {safe(row['git_version'])}; "
                f"completed: {safe(row['finished_at'])}",
                f"- Reflection ID: {row['reflection_id']}; "
                f"duration (ms): {row['duration_ms']}",
                "",
            ),
        )

        if row["observation"] is not None:
            lines.append(
                f"- {safe(row['category'])}: {safe(row['observation'])}",
            )

            for lesson in group:
                lines.append(
                    f"- {safe(lesson['category'])}: "
                    f"{safe(lesson['observation'])}",
                )

        lines.append("")

    return "\n".join(lines) + "\n"
