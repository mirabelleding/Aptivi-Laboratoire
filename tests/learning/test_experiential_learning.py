import json
import sqlite3
from contextlib import closing
from random import Random

import pytest
from aptivi.automation.learning.experiential_learning import (
    experience_store as store,
)
from aptivi.automation.learning.experiential_learning.reward import (
    efficiency_reward,
    success_reward,
)
from aptivi.automation.learning.experiential_learning.selection import (
    Candidate,
    Posterior,
    rank_candidates,
    thompson_rank,
)

LESSON = {
    "category": "form_validation",
    "observation": "Select an institution from the available options.",
}

_TELEMETRY_SCHEMA = """CREATE TABLE attempt_usage (
    run_id TEXT, attempt_id INTEGER, ats TEXT, agent TEXT, model TEXT,
    reasoning_effort TEXT, git_version TEXT, workers INTEGER,
    simplify_enabled INTEGER, dry_run INTEGER, started_at TEXT,
    finished_at TEXT, status TEXT, reason TEXT, duration_ms INTEGER,
    total_tokens INTEGER, tool_calls INTEGER, usage_complete INTEGER,
    PRIMARY KEY(run_id, attempt_id))"""


@pytest.fixture
def db():
    with closing(
        sqlite3.connect(":memory:"),
    ) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript("""
            CREATE TABLE reflections (
                id INTEGER PRIMARY KEY, outcome TEXT, payload TEXT);
            CREATE TABLE lessons (
                category TEXT, observation_key TEXT, observation TEXT,
                occurrences INTEGER DEFAULT 1,
                last_seen TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(category, observation_key));
        """)

        for statement in store.SCHEMA:
            connection.execute(statement)

        yield connection


def attempt(i, **overrides):
    values = {
        "run_id": "run-a",
        "attempt_id": i,
        "ats": "workday",
        "agent": "codex",
        "model": "model-a",
        "reasoning_effort": None,
        "git_version": "revision",
        "workers": 1,
        "simplify_enabled": 0,
        "dry_run": 0,
        "started_at": f"2026-12-10T00:{i:02d}:00+00:00",
        "finished_at": f"2026-12-10T00:{i:02d}:01+00:00",
        "status": "applied",
        "reason": None,
        "duration_ms": 100,
        "total_tokens": 200,
        "tool_calls": 10,
        "usage_complete": 1,
    } | overrides

    return values


def make_telemetry(path, *attempts):
    path.parent.mkdir(parents=True, exist_ok=True)

    with closing(
        sqlite3.connect(path),
    ) as connection, connection:
        connection.execute(_TELEMETRY_SCHEMA)
        connection.executemany(
            "INSERT INTO attempt_usage VALUES ("
            + ",".join("?" for _ in attempts[0]) + ")",
            [tuple(a.values()) for a in attempts],
        )


def reflect(db, row, lessons=(), *, dispatched=True, output=None):
    status, reason = row["status"], row["reason"]
    result = f"{status}:{reason}" if reason else status

    if output is None:
        terminal = (
            f"RESULT:{status.upper()}:{reason}"
            if reason else f"RESULT:{status.upper()}"
        )
        output = "EVIDENCE:confirmation observed\n" + terminal

    selected = store.select_lessons(
        db,
        row,
        "frequency",
        "test",
        efficiency_enabled=False,
    )
    store.record_selection(db, row, selected, "frequency", "test")

    if dispatched:
        store.mark_dispatched(
            db,
            store.attempt_key(row),
        )

    cursor = db.execute(
        "INSERT INTO reflections (outcome, payload) VALUES (?, ?)",
        (result, json.dumps({"lessons": list(lessons)})),
    )

    store.link_reflection(
        db,
        row,
        cursor.lastrowid,
        output,
        result,
        submission_possible=False,
    )


@pytest.mark.parametrize(
    ("status", "reason", "changes", "expected"),
    [
        ("applied", None, {}, 1),
        ("applied", None, {"evidence_reported": False}, None),
        ("applied", None, {"terminal_report": False}, None),
        ("applied", None, {"dispatched": False}, None),
        ("applied", None, {"dry_run": True}, None),
        ("failed", "field_interaction_error", {}, 0),
        ("failed", "network_error", {"submission_possible": True}, None),
        ("failed", "unsafe_permissions", {}, None),
        ("failed", "rate_limited", {}, None),
        ("needs_review", "execution_timeout", {}, None),
        ("needs_review", "tool_call_limit", {}, None),
        ("needs_review", "submission_uncertain", {}, None),
        ("needs_review", "consent_required", {}, None),
        ("excluded", "already_applied", {}, None),
        ("human_required", "captcha", {}, None),
        ("usage_exhausted", None, {}, None),
        ("dry_run", None, {"dry_run": True}, None),
    ],
)
def test_reward(status, reason, changes, expected):
    options = {
        "dry_run": False,
        "terminal_report": True,
        "evidence_reported": True,
        "submission_possible": False,
        "dispatched": True,
    } | changes

    assert success_reward(status, reason, **options) == expected


def test_posterior_and_reproducible_sampling():
    posterior = Posterior(8, 2)

    assert posterior.mean == .75
    assert posterior.variance == pytest.approx(27 / (144 * 13))
    assert Posterior().mean == .5

    candidates = [
        Candidate(
            "form_validation",
            str(i),
            1,
            Posterior(i, 10 - i),
        )
        for i in range(10)
    ]

    first = thompson_rank(
        candidates,
        Random("run:1"),
    )

    assert first == thompson_rank(
        candidates,
        Random("run:1"),
    )
    assert set(first) == set(candidates)


def test_efficiency_secondary_only():
    slow = Candidate(
        "form_validation",
        "A",
        1,
        Posterior(),
        (.2, .3, .4),
    )

    fast = Candidate(
        "form_validation",
        "B",
        1,
        Posterior(),
        (.9, .8, .7),
    )

    unknown = Candidate(
        "form_validation",
        "C",
        1,
        Posterior(),
    )
    candidates = [slow, unknown, fast]

    assert rank_candidates(candidates, [.8, .8, .8]) == candidates
    assert rank_candidates(
        candidates,
        [.801, .8, .799],
        efficiency_enabled=True,
    ) == [fast, unknown, slow]

    assert rank_candidates(
        candidates,
        [.9, .8, .7],
        efficiency_enabled=True,
    ) == candidates


def test_acquisition_and_exposure_are_distinct(db):
    row = attempt(1)
    reflect(db, row, [LESSON, LESSON])

    assert db.execute("SELECT COUNT(*) FROM lessons").fetchone()[0] == 0
    assert store.finalize(db, row)
    assert not store.finalize(db, row)
    assert db.execute("SELECT occurrences FROM lessons").fetchone()[0] == 1
    assert db.execute(
        "SELECT COUNT(*) FROM lesson_exposures",
    ).fetchone()[0] == 0
    assert db.execute(
        "SELECT COUNT(*) FROM lesson_acquisitions",
    ).fetchone()[0] == 1

    for i, status, reason in [
        (2, "applied", None),
        (3, "failed", "field_interaction_error"),
    ]:
        row = attempt(i, status=status, reason=reason)
        reflect(db, row)
        assert store.finalize(db, row)

    assert [r[0] for r in db.execute(
        """SELECT e.reward FROM lesson_exposures AS x
           JOIN experiences AS e USING (run_id, attempt_id)
           ORDER BY e.attempt_id""",
    )] == [1, 0]
    assert LESSON["observation"] in store.success_book(db)


@pytest.mark.parametrize(
    ("dispatched", "output"),
    [
        (False, "EVIDENCE:confirmation\nRESULT:APPLIED"),
        (True, "RESULT:APPLIED"),
        (True, "RESULT:APPLIED\nEVIDENCE:confirmation"),
        (True, "EVIDENCE:confirmation\nRESULT:APPLIED\nRESULT:APPLIED"),
        (True, "EVIDENCE:confirmation\nRESULT:DRY_RUN"),
    ],
)
def test_unverified_attempt_cannot_acquire(db, dispatched, output):
    row = attempt(1)
    reflect(db, row, [LESSON], dispatched=dispatched, output=output)
    store.finalize(db, row)

    assert db.execute("SELECT reward FROM experiences").fetchone()[0] is None
    assert db.execute("SELECT COUNT(*) FROM lessons").fetchone()[0] == 0


def test_valid_dry_run_acquires_without_reward(db):
    row = attempt(1, dry_run=1, status="dry_run")
    reflect(db, row, [LESSON], output="RESULT:DRY_RUN")
    store.finalize(db, row)

    assert db.execute("SELECT reward FROM experiences").fetchone()[0] is None
    assert db.execute("SELECT COUNT(*) FROM lessons").fetchone()[0] == 1


def test_contextual_ranking(db):
    row = attempt(1)
    reflect(db, row, [LESSON])
    store.finalize(db, row)
    other = LESSON | {"observation": "Choose a document type."}
    row = attempt(2, ats="ashby")

    reflect(db, row, [other])
    store.finalize(db, row)
    legacy = LESSON | {"observation": "Legacy observation."}
    db.execute(
        "INSERT INTO lessons (category, observation_key, observation) "
        "VALUES (?, ?, ?)",
        (
            legacy["category"],
            legacy["observation"].casefold(),
            legacy["observation"],
        ),
    )
    row = attempt(3)

    store.record_selection(
        db,
        row,
        [LESSON | {"occurrences": 1}],
        "posterior_mean",
        "test",
    )

    store.mark_dispatched(
        db,
        store.attempt_key(row),
    )

    cursor = db.execute(
        "INSERT INTO reflections (outcome, payload) VALUES (?, ?)",
        ("applied", '{"lessons": []}'),
    )

    store.link_reflection(
        db,
        row,
        cursor.lastrowid,
        "EVIDENCE:confirmation\nRESULT:APPLIED",
        "applied",
        submission_possible=False,
    )
    store.finalize(db, row)
    selected = store.select_lessons(
        db,
        attempt(4),
        "posterior_mean",
        "test",
        efficiency_enabled=False,
    )

    assert [item["observation"] for item in selected] == [
        LESSON["observation"],
        legacy["observation"],
    ]


def test_efficiency_baseline_and_incomplete_usage(db):
    assert efficiency_reward(10, [10] * 19) == (None, None, 19)
    assert efficiency_reward(10, [0] * 20) == (None, 0., 20)
    assert efficiency_reward(5, [10] * 20) == (2 / 3, 10., 20)

    for i in range(1, 22):
        row = attempt(
            i,
            usage_complete=int(i != 21),
        )
        reflect(db, row)
        store.finalize(db, row)

    row = db.execute(
        "SELECT * FROM experiences WHERE attempt_id = 21",
    ).fetchone()

    assert row["duration_efficiency"] == .5
    assert row["tool_efficiency"] == .5
    assert row["total_tokens"] is None
    assert row["token_efficiency"] is None
    assert json.loads(row["efficiency_baselines"])["duration_ms"] == {
        "median": 100.,
        "observations": 20,
    }


def test_reconcile_committed_telemetry(db, tmp_path):
    row = attempt(1)
    reflect(db, row, [LESSON])
    path = tmp_path / "telemetry.db"
    make_telemetry(path, row)

    assert store.read_attempt(path, 1)["run_id"] == "run-a"
    store.reconcile(db, path)
    store.reconcile(db, path)

    assert db.execute("SELECT reward FROM experiences").fetchone()[0] == 1
    assert db.execute("SELECT occurrences FROM lessons").fetchone()[0] == 1


def test_selection_snapshot_is_reused(db):
    first = attempt(1)
    reflect(db, first, [LESSON])
    store.finalize(db, first)
    second = attempt(2)

    selected = store.select_lessons(
        db,
        second,
        "posterior_mean",
        "test",
        efficiency_enabled=False,
    )

    assert store.record_selection(
        db,
        second,
        selected,
        "posterior_mean",
        "test",
    ) == selected
    db.execute("UPDATE lessons SET occurrences = 9")

    assert store.record_selection(
        db,
        second,
        [],
        "frequency",
        "different-seed",
    ) == selected

    assert store.recorded_lessons(
        db,
        store.attempt_key(second),
    ) == selected

    assert db.execute(
        "SELECT selection_policy FROM experiences WHERE attempt_id = 2",
    ).fetchone()[0] == "posterior_mean"


def test_memory_integration(tmp_path, monkeypatch):
    from aptivi.automation.learning.memory import Memory
    from aptivi.runtime.config import settings

    memory = Memory(tmp_path)
    profile = {}
    job = {"url": "https://example.com/job/1"}
    monkeypatch.setattr(
        settings,
        "EXPERIENCE_POLICY",
        "posterior_mean",
    )

    make_telemetry(
        memory.telemetry,
        attempt(1, status="in_progress", finished_at=None),
        attempt(2, status="in_progress", finished_at=None),
    )

    def finish(i: int) -> None:
        with closing(
            sqlite3.connect(memory.telemetry),
        ) as db, db:
            db.execute(
                "UPDATE attempt_usage SET finished_at = ?, status = ? "
                "WHERE attempt_id = ?",
                (attempt(i)["finished_at"], "applied", i),
            )
        memory.finalize_experience(i, profile)

    memory.begin_experience(1)
    assert json.loads(
        memory.context(profile, job, 1),
    )["lessons"] == []
    memory.mark_dispatched(1, [])
    payload = json.dumps({"lessons": [LESSON]})

    output = (
        f"EVIDENCE:confirmation\nREFLECTION:{payload}\nRESULT:APPLIED"
    )
    memory.record(output, "applied", profile, attempt_id=1)
    memory.record(output, "applied", profile, attempt_id=1)
    finish(1)
    memory.finalize_experience(1, profile)

    memory.begin_experience(2)
    selected = json.loads(
        memory.context(profile, job, 2),
    )["lessons"]

    assert [lesson["observation"] for lesson in selected] == [
        LESSON["observation"],
    ]
    memory.mark_dispatched(2, [])

    with closing(
        sqlite3.connect(memory.database),
    ) as connection:
        assert connection.execute(
            "SELECT dispatched FROM experiences WHERE attempt_id = 2",
        ).fetchone()[0] == 0

    memory.mark_dispatched(2, selected)
    memory.record(output, "applied", profile, attempt_id=2)
    finish(2)

    with closing(
        sqlite3.connect(memory.database),
    ) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM reflections",
        ).fetchone()[0] == 2
        assert connection.execute(
            "SELECT observation FROM lesson_exposures",
        ).fetchall() == [(LESSON["observation"],)]
        assert connection.execute(
            "SELECT occurrences FROM lessons",
        ).fetchone()[0] == 2

    assert LESSON["observation"] in memory.success_book.read_text()
