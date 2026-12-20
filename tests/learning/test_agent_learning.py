import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from aptivi.automation.learning.memory import Memory
from aptivi.automation.learning.reflection import parse_reflection

PROFILE = {
    "portal_credentials": {
        "email": "applicant@example.com",
        "password": "test-only",
    },
    "screening_answers": {
        "Python professional experience": 3,
        "Python total experience": 6,
        "Require sponsorship": False,
    },
}

ISSUE = {
    "id": "python-professional-experience",
    "category": "applicant_knowledge",
    "title": "Python professional experience",
    "detail": "Clarify commercial Python experience.",
}

ACCOUNT = {
    "portal_id": "https://example.wd1.myworkdayjobs.com/tenant",
    "employer": "Example",
    "event": "registered",
}


def output(**fields):
    return f"EVIDENCE: confirmation observed\nREFLECTION: {json.dumps(fields)}\nRESULT:APPLIED"


def test_parser_and_bounds():
    assert not parse_reflection("REFLECTION:invalid")["issues"]
    assert not parse_reflection(
        'REFLECTION:{"issues":[{"id":"../bad"}]}',
    )["issues"]
    assert (
        parse_reflection(
            output(issues=[ISSUE]),
        )["issues"]
        == [ISSUE]
    )

    assert "mappings" not in parse_reflection(
        output(mappings=[{}]),
    )
    assert "resolved" not in parse_reflection(
        output(resolved=[{}]),
    )

    for invalid in (
        "https://user:password@example.com",
        "https://example.com?token=secret",
        "http://example.com",
        "https://example.com/#secret",
    ):
        assert not parse_reflection(
            output(accounts=[ACCOUNT | {"portal_id": invalid}]),
        )["accounts"]


def test_accounts_persist_across_outcomes_and_identities(tmp_path):
    memory = Memory(tmp_path)
    memory.record(
        output(accounts=[ACCOUNT]),
        "needs_review:missing_screening_answer",
        PROFILE,
    )

    memory.record(
        output(accounts=[ACCOUNT | {"event": "login_confirmed"}]),
        "failed",
        PROFILE,
    )

    memory.record(
        output(accounts=[ACCOUNT | {"event": "login_failed"}]),
        "failed",
        PROFILE,
    )

    memory.record(
        output(accounts=[ACCOUNT | {"event": "verification_pending"}]),
        "human_required:email_verification",
        PROFILE,
    )

    context = json.loads(
        Memory(tmp_path).context(PROFILE),
    )

    assert len(context["accounts"]) == 1
    assert context["accounts"][0]["status"] == "confirmed"
    assert context["accounts"][0]["last_login_at"]
    assert context["accounts"][0]["created_at"]
    assert not json.loads(
        memory.context({}),
    )["accounts"]
    assert not json.loads(
        memory.context(
            PROFILE | {
                "portal_credentials": {"email": "other@example.com"},
            },
        ),
    )["accounts"]
    assert "test-only" not in memory.memory.read_text()
    assert ACCOUNT["portal_id"] in Memory(tmp_path).context(PROFILE)
    assert ACCOUNT["portal_id"] in memory.memory.read_text()


def test_unknown_failed_login_does_not_create_account(tmp_path):
    memory = Memory(tmp_path)
    memory.record(
        output(accounts=[ACCOUNT | {"event": "login_failed"}]),
        "failed",
        PROFILE,
    )

    assert not json.loads(
        memory.context(PROFILE),
    )["accounts"]


def test_tenant_isolation_and_job_relevance(tmp_path):
    memory = Memory(tmp_path)
    other = ACCOUNT | {
        "portal_id": "https://other.wd1.myworkdayjobs.com/tenant",
        "employer": "Other",
    }
    tenant = ACCOUNT | {"portal_id": ACCOUNT["portal_id"] + "-other"}
    memory.record(
        output(accounts=[ACCOUNT, other, tenant]),
        "dry_run",
        PROFILE,
        dry_run=True,
    )

    accounts = json.loads(
        memory.context(
            PROFILE,
            {"url": other["portal_id"] + "/job/123"},
        ),
    )["accounts"]

    assert (
        accounts
        == [
            {
                "portal_id": other["portal_id"],
                "employer": "Other",
                "status": "registered",
            },
        ]
    )

    assert len(
        json.loads(
            memory.context(PROFILE),
        )["accounts"],
    ) == 3

    assert all(
        record["portal_id"] in memory.memory.read_text()
        for record in (ACCOUNT, other, tenant)
    )

    localized = {
        "application_url": "https://example.wd1.myworkdayjobs.com/en-US/tenant/job/123",
    }

    assert (
        [
            a["portal_id"]
            for a in json.loads(
                memory.context(PROFILE, localized),
            )["accounts"]
        ]
        == [ACCOUNT["portal_id"]]
    )

    assert not json.loads(
        memory.context(
            PROFILE,
            {
                "url": ACCOUNT["portal_id"] + "-unrelated/job/123",
                "company": "Example",
            },
        ),
    )["accounts"]


def test_account_hints_match_direct_origins_not_shared_roots(
    tmp_path
):
    memory = Memory(tmp_path)
    accounts = [
        ACCOUNT | {"portal_id": "https://careers.example.com"},
        ACCOUNT | {
            "portal_id": "https://jobs.lever.co",
            "employer": "Provider",
        },
        ACCOUNT | {"portal_id": "https://jobs.lever.co/example"},
        ACCOUNT | {
            "portal_id": "https://jobs.lever.co/other",
            "employer": "Other",
        },
    ]

    memory.record(
        output(accounts=accounts),
        "failed",
        PROFILE,
    )

    def hints(job):
        return [
            a["portal_id"]
            for a in json.loads(
                memory.context(PROFILE, job),
            )["accounts"]
        ]

    assert (
        hints({"url": "https://careers.example.com/job/123"})
        == [accounts[0]["portal_id"]]
    )

    assert (
        hints({"url": "https://jobs.lever.co/example/job/123"})
        == [accounts[2]["portal_id"]]
    )

    assert not hints({
        "url": "https://jobs.lever.co/example-other/job/123",
    })
    assert not hints({
        "url": "https://grnh.se/short-link",
        "site": "Example",
    })

    assert set(
        hints({
            "url": "https://grnh.se/short-link",
            "company": "Example",
        }),
    ) == {
        a["portal_id"] for a in accounts if a["employer"] == "Example"
    }

    assert not hints({
        "url": "https://careers.example.com:8443/job/123",
    })


def test_application_context_excludes_backlog_without_losing_it(
    tmp_path
):
    memory = Memory(tmp_path)
    lesson = {
        "category": "form_validation",
        "observation": "A mandatory field has a numeric format.",
    }

    memory.record(
        output(issues=[ISSUE], lessons=[lesson]),
        "applied",
        PROFILE,
    )

    data = json.loads(
        memory.context(
            PROFILE,
            {"url": "https://example.com/job"},
        ),
    )

    assert set(data) == {"accounts", "lessons"}
    assert data["lessons"][0]["observation"] == lesson["observation"]
    assert ISSUE["id"] in memory.open_issues.read_text()

    assert (
        memory.resolution_snapshot(PROFILE)[1][0]["id"]
        == ISSUE["id"]
    )

    diagnostic = json.loads(
        memory.context(PROFILE),
    )

    assert set(diagnostic) == {"accounts", "lessons", "open_issues"}
    assert any(
        i["id"] == ISSUE["id"]
        for i in diagnostic["open_issues"]
    )


def test_lessons_require_success(tmp_path):
    memory = Memory(tmp_path)
    lesson = {
        "category": "form_validation",
        "observation": "A mandatory field has a numeric format.",
    }

    memory.record(
        output(lessons=[lesson]),
        "failed",
        PROFILE,
    )

    assert not json.loads(
        memory.context(PROFILE),
    )["lessons"]
    memory.record(
        output(lessons=[lesson]),
        "applied",
        PROFILE,
    )

    assert (
        json.loads(
            memory.context(PROFILE),
        )["lessons"][0]["observation"]
        == lesson["observation"]
    )


def test_issue_lifecycle_concurrent_workers(tmp_path):
    def record(_):
        Memory(tmp_path).record(
            output(issues=[ISSUE]),
            "needs_review:missing_screening_answer",
            PROFILE,
        )

    with ThreadPoolExecutor(max_workers=4) as workers:
        list(
            workers.map(
                record,
                range(12),
            ),
        )

    memory = Memory(tmp_path)

    assert "observations: 12" in memory.open_issues.read_text()
    assert (
        len(
            json.loads(
                memory.context(PROFILE),
            )["open_issues"],
        )
        == 1
    )
    memory.open_issues.unlink()
    memory.context(PROFILE)

    assert memory.open_issues.exists()
    original, issues = memory.resolution_snapshot(PROFILE)

    assert memory.commit_resolution(
        PROFILE,
        original,
        "# Applicant Knowledge\n- Three years of commercial Python.\n",
        issues,
        [ISSUE["id"]],
    ) == 1
    assert not memory.open_issues.exists()
    assert "Three years" in memory.read_knowledge()
    record(None)
    assert memory.open_issues.exists()
    memory.open_issues.write_text(
        memory.open_issues.read_text().replace(
            "- [ ]",
            "- [x]",
        ),
    )
    memory.context(PROFILE)

    assert not memory.open_issues.exists()


def test_cannot_resolve_technical_issue_interactively(tmp_path):
    memory = Memory(tmp_path)
    memory.record(
        output(issues=[ISSUE | {"category": "technical"}]),
        "failed",
        PROFILE,
    )
    _, issues = memory.resolution_snapshot(PROFILE)

    assert not issues
    assert memory.open_issues.exists()


def test_retired_question_storage_is_not_migrated(tmp_path):
    memory = Memory(tmp_path)
    old = tmp_path / "pending_questions.json"
    raw = json.dumps([{"question": "Historical question"}])
    old.write_text(raw, encoding="utf-8")
    memory.context(PROFILE)

    with sqlite3.connect(memory.database) as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE name = 'legacy_questions'",
        ).fetchone() is None
        connection.execute(
            "CREATE TABLE legacy_questions (payload TEXT PRIMARY KEY)",
        )
        connection.execute(
            "INSERT INTO legacy_questions VALUES (?)",
            (raw,),
        )

    memory.record(
        output(issues=[ISSUE]),
        "failed",
        PROFILE,
    )
    _, issues = memory.resolution_snapshot(PROFILE)
    diagnostic = json.loads(
        memory.context(PROFILE),
    )

    assert issues[0]["id"] == ISSUE["id"]
    assert set(diagnostic) == {"accounts", "lessons", "open_issues"}
    assert old.read_text(encoding="utf-8") == raw

    with sqlite3.connect(memory.database) as connection:
        assert connection.execute(
            "SELECT payload FROM legacy_questions",
        ).fetchall() == [(raw,)]


def test_missing_reflection_not_silent(tmp_path):
    memory = Memory(tmp_path)
    memory.record(
        "",
        "needs_review:missing_screening_answer",
        PROFILE,
    )

    assert (
        "Unidentified screening knowledge gap"
        in memory.open_issues.read_text()
    )

    with sqlite3.connect(memory.database) as connection:
        payload = json.loads(
            connection.execute("SELECT payload FROM reflections").fetchone()[0],
        )

    assert "no agent conclusion" in payload["conclusion"]


def test_generated_prompt_uses_scoped_context_and_stable_prefix(
    tmp_path,
    monkeypatch,
):
    from aptivi.automation.apply.prompt import builder as prompt
    from aptivi.runtime.config import loaders as config_loaders
    from aptivi.runtime.config import paths as config_paths
    from aptivi.runtime.config import settings as config_settings

    monkeypatch.setattr(config_paths, "APP_DIR", tmp_path)
    monkeypatch.setattr(config_settings, "SIMPLIFY_ENABLED", True)
    monkeypatch.setattr(
        config_loaders,
        "load_search_config",
        lambda: {},
    )

    monkeypatch.setattr(
        config_loaders,
        "load_blocked_sso",
        lambda: [],
    )
    memory = Memory(tmp_path)
    other = ACCOUNT | {
        "portal_id": "https://other.wd1.myworkdayjobs.com/tenant",
        "employer": "Other",
    }

    memory.record(
        output(accounts=[ACCOUNT, other], issues=[ISSUE]),
        "failed",
        PROFILE,
    )

    memory.knowledge.write_text(
        "# Applicant Knowledge\n- Confirmed applicant fact.\n",
    )
    profile = PROFILE | {
        "personal": {
            "full_name": "Example Applicant",
            "email": "applicant@example.com",
            "phone": "5550100",
        },
        "work_authorization": {},
        "compensation": {"salary_expectation": 100000},
    }
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(config_paths, "RESUME_PDF_PATH", resume)

    monkeypatch.setattr(
        prompt,
        "load_resume_text",
        lambda: "Resume text",
    )

    job = {
        "title": "Software Engineer",
        "url": ACCOUNT["portal_id"] + "/job/123",
    }

    first = prompt.build_prompt(
        job,
        profile=profile,
        worker_dir=tmp_path / "worker",
        dry_run=True,
    )

    second = prompt.build_prompt(
        job | {"url": other["portal_id"] + "/job/456"},
        profile=profile,
        worker_dir=tmp_path / "worker",
        dry_run=True,
    )

    assert first.split("== JOB ==")[0] == second.split("== JOB ==")[0]
    assert (
        "Confirmed applicant fact." in first
        and "Resume text" in first.split("== JOB ==")[0]
    )

    assert (
        ACCOUNT["portal_id"]
        in first.split("== SHARED AGENT MEMORY")[1]
    )
    assert other["portal_id"] not in first
    assert ISSUE["id"] not in first
    assert "simplify/autofill" in first
    assert "DRY RUN: Never trigger final submission" in first
