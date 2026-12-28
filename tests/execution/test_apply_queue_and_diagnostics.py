from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aptivi.config import loaders as config_loaders
from aptivi.config import paths as config_paths
from aptivi.config import settings as config_settings
from aptivi.domain.apply import claims as scheduling
from aptivi.domain.apply import manual as management


def test_previously_manual_domain_is_acquired(seed_job, read_job):
    tcs = "https://ibegin.tcsapps.com/careers/job/123"
    legacy = "https://ibegin.tcsapps.com/careers/job/456"
    other = "https://jobs.example.invalid/careers/job/789"

    seed_job(tcs)
    seed_job(legacy, application={"apply_status": "manual"})
    seed_job(other)

    job = scheduling.acquire_job(target_url=tcs)
    assert job is not None and job["url"] == tcs

    scheduling.mark_result(tcs, "applied")
    next_job = scheduling.acquire_job()

    assert (
        next_job is not None
        and next_job["url"]
    ) == other
    assert read_job(legacy)["apply_status"] == "manual"


def test_application_results(seed_job, read_job):
    url = "https://example.com/job"
    seed_job(url)
    job = scheduling.acquire_job(target_url=url, worker_id=2)

    assert job["apply_status"] is None
    assert "job_id" not in job

    state = read_job(url)

    assert state["apply_status"] == "in_progress"
    assert state["agent_id"] == "worker-2"
    assert state["apply_attempts"] == 0
    assert state["last_attempted_at"]

    scheduling.mark_result(
        url,
        "dry_run",
        duration_ms=100,
        task_id="dry",
    )
    state = read_job(url)

    assert state["apply_status"] == "dry_run"
    assert state["apply_attempts"] == 0

    assert state["agent_id"] is None
    assert state["applied_at"] is None
    assert state["apply_duration_ms"] == 100
    assert state["apply_task_id"] == "dry"
    assert scheduling.acquire_job(dry_run=True) is None

    assert scheduling.acquire_job() is not None
    scheduling.mark_result(url, "failed", error="test")
    state = read_job(url)

    assert state["apply_status"] == "failed"
    assert state["apply_attempts"] == 1
    assert state["apply_error"] == "test"
    assert scheduling.acquire_job() is None

    assert scheduling.acquire_job(target_url=url) is not None
    scheduling.mark_result(
        url,
        "applied",
        duration_ms=200,
        task_id="live",
    )
    state = read_job(url)

    assert state["applied_at"]
    assert state["apply_status"] == "applied"
    assert state["apply_attempts"] == 2
    assert state["apply_error"] is None
    assert state["agent_id"] is None

    assert state["apply_duration_ms"] == 200
    assert state["apply_task_id"] == "live"
    assert scheduling.acquire_job(target_url=url) is None


def test_quota_release_and_uncertain_submission(seed_job, read_job):
    url = "https://example.com/job"
    previous = {
        "apply_status": "failed",
        "last_attempted_at": "2020-01-01T00:00:00+00:00",
        "apply_error": "test",
        "apply_attempts": 2,
    }
    seed_job(url, application=previous)
    job = scheduling.acquire_job(target_url=url)
    scheduling.release_quota_job(job)

    state = read_job(url)

    for key, value in previous.items():
        assert state[key] == value
    assert state["agent_id"] is None

    job = scheduling.acquire_job(target_url=url)
    scheduling.release_quota_job(
        job,
        submission_uncertain=True,
    )
    state = read_job(url)

    assert state["apply_status"] == "needs_review"
    assert state["apply_error"] == "submission_uncertain"
    assert state["apply_attempts"] == 2
    assert state["agent_id"] is None
    assert scheduling.acquire_job(target_url=url) is None

    scheduling.release_lock(url)
    scheduling.release_quota_job(job)
    assert read_job(url)["apply_status"] == "needs_review"


def test_manual_results_and_reset(seed_job, read_job):
    manual = "https://example.com/manual"
    failed = "https://example.com/failed"
    absent = "https://example.com/absent"
    seed_job(manual)
    seed_job(failed)

    management.mark_job(manual, "applied")
    scheduling.mark_result(failed, "failed")
    management.mark_job(absent, "failed")
    scheduling.mark_result(absent, "applied")

    assert read_job(manual)["apply_attempts"] == 0
    assert read_job(manual)["applied_at"]
    assert read_job(failed)["apply_attempts"] == 1
    assert read_job(failed)["apply_error"] == "unknown"

    assert management.reset_failed() == 1
    state = read_job(failed)

    assert state["apply_status"] is None
    assert state["apply_error"] is None
    assert state["apply_attempts"] == 0
    assert read_job(manual)["apply_status"] == "applied"

    assert scheduling.acquire_job(target_url=failed)
    scheduling.release_lock(failed)
    state = read_job(failed)

    assert state["apply_status"] is None
    assert state["agent_id"] is None


def test_batch_eligibility_and_target_override(seed_job, monkeypatch):
    url = "https://example.com/retry"
    old = (
        datetime.now(timezone.utc) - timedelta(minutes=31)
    ).isoformat()
    seed_job(
        url,
        application={
            "apply_status": "failed",
            "last_attempted_at": old,
        },
    )
    job = scheduling.acquire_job()

    assert job and job["url"] == url
    scheduling.release_lock(url)
    management.mark_job(url, "applied")

    limited = "https://example.com/limited"
    max_attempts = config_settings.DEFAULTS["max_apply_attempts"]
    seed_job(
        limited,
        application={
            "apply_status": "failed",
            "apply_attempts": max_attempts,
            "last_attempted_at": old,
        },
    )
    low = "https://example.com/low"
    blocked = "https://example.com/blocked"
    blocked_pattern = "https://example.com/pattern"
    seed_job(low, score=6)
    seed_job(blocked, site="Blocked")
    seed_job(blocked_pattern)

    monkeypatch.setattr(
        config_loaders,
        "load_blocked_sites",
        lambda: ({"Blocked"}, ["%/pattern"]),
    )

    assert scheduling.acquire_job() is None

    for target in (limited, low, blocked, blocked_pattern):
        job = scheduling.acquire_job(target_url=target)
        assert job and job["url"] == target
        scheduling.release_quota_job(job)


def test_claim_rolls_back_on_failure(seed_job, read_job, monkeypatch):
    url = "https://example.com/job"
    seed_job(url)
    upsert = scheduling.upsert_application

    def fail(*args, **kwargs):
        upsert(*args, **kwargs)
        raise RuntimeError("synthetic claim failure")

    with monkeypatch.context() as patch:
        patch.setattr(scheduling, "upsert_application", fail)

        with pytest.raises(
            RuntimeError,
            match="synthetic claim failure",
        ):
            scheduling.acquire_job(target_url=url)

    state = read_job(url)

    assert state["apply_status"] is None
    assert state["agent_id"] is None
    assert state["last_attempted_at"] is None
    assert scheduling.acquire_job(target_url=url) is not None


def test_diagnostic_export_omits_password_and_restores_claim(
    monkeypatch,
    tmp_path,
):
    job = {
        "url": "https://example.invalid/job",
        "title": "../Unsafe/title",
        "site": "../Test/site",
    }

    profile = {
        "portal_credentials": {
            "email": "example@example.invalid",
            "password": "test-secret-password",
        },
    }
    released = []
    monkeypatch.setattr(
        management,
        "acquire_job",
        lambda **kwargs: job,
    )

    monkeypatch.setattr(
        management,
        "release_quota_job",
        released.append,
    )
    monkeypatch.setattr(config_paths, "APP_DIR", tmp_path)
    monkeypatch.setattr(config_paths, "LOG_DIR", tmp_path)
    monkeypatch.setattr(config_paths, "ensure_dirs", lambda: None)

    monkeypatch.setattr(
        config_loaders,
        "load_profile",
        lambda: profile,
    )

    monkeypatch.setattr(
        management,
        "_build_mcp_config",
        lambda port: {},
    )

    def build_prompt(**kwargs):
        assert (
            kwargs["profile"]["portal_credentials"]["password"]
            == ""
        )
        assert kwargs["dry_run"] is True

        return "A repeated value: test-secret-password"

    monkeypatch.setattr(
        management.prompt_mod,
        "build_prompt",
        build_prompt,
    )
    path = management.export_application_prompt(job["url"], dry_run=True)

    assert isinstance(path, Path) and path.parent == tmp_path
    assert (
        "test-secret-password"
        not in path.read_text(encoding="utf-8")
    )

    assert (
        profile["portal_credentials"]["password"]
        == "test-secret-password"
    )
    assert released == [job]

    def fail(**kwargs):
        raise RuntimeError("synthetic build failure")

    monkeypatch.setattr(management.prompt_mod, "build_prompt", fail)
    with pytest.raises(RuntimeError, match="synthetic build failure"):
        management.export_application_prompt(job["url"])
    assert released == [job, job]
