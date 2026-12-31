from sqlalchemy import (
    JSON,
    REAL,
    CheckConstraint,
    Column,
    CreateView,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Table,
    Text,
    case,
    func,
    select,
    text,
)

# ---- Jobs ----

jobs_metadata = MetaData()

jobs = Table(
    "jobs",
    jobs_metadata,
    Column("job_id", Integer, primary_key=True),
    Column("url", Text, nullable=False, unique=True),
    Column("title", Text),
    Column("compensation", Text),
    Column("description", Text),
    Column("location", Text),
    Column("site", Text),
    Column("employer", Text),
    Column("strategy", Text),
    Column("discovered_at", Text),
    Column("ats_provider", Text),
    Column("ats_board", Text),
    Column("ats_job_key", Text),
    Column("posted_at", Text),
    Column("source_updated_at", Text),
    Column("last_seen_at", Text),
    Column("last_checked_at", Text),
    Column("closed_at", Text),
    Column("source_content_hash", Text),
    Column("is_active", Integer, nullable=False, server_default="1"),
    Column(
        "ats_missing_count",
        Integer,
        nullable=False,
        server_default="0",
    ),
    CheckConstraint("is_active IN (0, 1)"),
    CheckConstraint("ats_missing_count >= 0"),
    sqlite_autoincrement=True,
)

enrichment = Table(
    "enrichment",
    jobs_metadata,
    Column(
        "job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "description_complete",
        Integer,
        nullable=False,
        server_default="0",
    ),
    Column("detail_status", Text),
    Column("application_url", Text),
    Column("detail_scraped_at", Text),
    Column("detail_error", Text),
)

scores = Table(
    "scores",
    jobs_metadata,
    Column(
        "job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("suitability_score", Integer),
    Column("desirability_score", Integer),
    Column("score_reasoning", Text),
    Column("scored_at", Text),
)

applications = Table(
    "applications",
    jobs_metadata,
    Column(
        "job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("applied_at", Text),
    Column("apply_status", Text),
    Column("apply_error", Text),
    Column(
        "apply_attempts",
        Integer,
        nullable=False,
        server_default="0",
    ),
    Column("agent_id", Text),
    Column("last_attempted_at", Text),
    Column("apply_duration_ms", Integer),
    Column("apply_task_id", Text),
    Column("verification_confidence", Text),
    CheckConstraint("apply_attempts >= 0"),
)

job_sources = Table(
    "job_sources",
    jobs_metadata,
    Column("source_url", Text, primary_key=True),
    Column(
        "job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("site", Text),
    Column("employer", Text),
    Column("strategy", Text),
    Column("source_key", Text, index=True),
    Column("application_url", Text),
    Column("application_key", Text, index=True),
    Column("first_seen_at", Text),
    Column("last_seen_at", Text),
    Column("merged_state", JSON),
)

identity_holds = Table(
    "identity_holds",
    jobs_metadata,
    Column("source_url", Text, primary_key=True),
    Column("record", JSON, nullable=False),
    Column("reason", Text, nullable=False),
    Column("first_held_at", Text),
    Column("last_attempted_at", Text),
)

ats_board_health = Table(
    "ats_board_health",
    jobs_metadata,
    Column("provider", Text, primary_key=True),
    Column("board", Text, primary_key=True),
    Column("company", Text),
    Column("last_checked_at", Text, nullable=False),
    Column("last_success_at", Text),
    Column("status", Text, nullable=False),
    Column(
        "consecutive_failures",
        Integer,
        nullable=False,
        server_default="0",
    ),
    Column("postings", Integer),
    Column("error", Text),
)

workday_detail_cache = Table(
    "workday_detail_cache",
    jobs_metadata,
    Column("identity", Text, primary_key=True),
    Column("signature", Text, nullable=False),
    Column("fetched_at", Float, nullable=False),
    Column("detail", Text, nullable=False),
)

# Shared projection over the four job tables.
job_state = (
    select(
        jobs,
        *[c for c in enrichment.c if c.name != "job_id"],
        *[c for c in scores.c if c.name != "job_id"],
        *[
            c for c in applications.c
            if c.name not in {"job_id", "apply_attempts"}
        ],
        func.coalesce(applications.c.apply_attempts, 0)
        .label("apply_attempts"),
    )
    .outerjoin(enrichment, jobs.c.job_id == enrichment.c.job_id)
    .outerjoin(scores, jobs.c.job_id == scores.c.job_id)
    .outerjoin(applications, jobs.c.job_id == applications.c.job_id)
    .subquery("job_state")
)

# ---- Memory ----

memory_metadata = MetaData()

# Preserve SQLite primary key declarations that omit an explicit NOT NULL.

reflections = Table(
    "reflections",
    memory_metadata,
    Column("id", Integer, primary_key=True, nullable=True),
    Column("outcome", Text, nullable=False),
    Column("payload", Text, nullable=False),
    Column(
        "created_at",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
)

lessons = Table(
    "lessons",
    memory_metadata,
    Column("category", Text, primary_key=True),
    Column("observation_key", Text, primary_key=True),
    Column("observation", Text, nullable=False),
    Column(
        "occurrences",
        Integer,
        nullable=False,
        server_default=text("1"),
    ),
    Column(
        "last_seen",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
)

issues = Table(
    "issues",
    memory_metadata,
    Column("id", Text, primary_key=True, nullable=True),
    Column("category", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("detail", Text, nullable=False),
    Column(
        "occurrences",
        Integer,
        nullable=False,
        server_default=text("1"),
    ),
    Column(
        "resolved",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "last_seen",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
)

accounts = Table(
    "accounts",
    memory_metadata,
    Column("identity", Text, primary_key=True),
    Column("portal_id", Text, primary_key=True),
    Column("employer", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("created_at", Text),
    Column("last_login_at", Text),
    Column(
        "last_seen",
        Text,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP"),
    ),
)

experiences = Table(
    "experiences",
    memory_metadata,
    Column("run_id", Text, primary_key=True),
    Column("attempt_id", Integer, primary_key=True),
    Column("ats", Text),
    Column("agent", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("reasoning_effort", Text),
    Column("git_version", Text),
    Column("workers", Integer, nullable=False),
    Column("simplify_enabled", Integer, nullable=False),
    Column("dry_run", Integer, nullable=False),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
    Column("selection_policy", Text),
    Column("selection_seed", Text),
    Column("selection_efficiency", Integer),
    Column(
        "dispatched",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    Column("reflection_id", Integer, ForeignKey("reflections.id")),
    Column("terminal_report", Text),
    Column(
        "evidence_reported",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "submission_possible",
        Integer,
        nullable=False,
        server_default=text("1"),
    ),
    Column("status", Text),
    Column("reason", Text),
    Column("reward", Integer),
    Column("duration_ms", Integer),
    Column("total_tokens", Integer),
    Column("tool_calls", Integer),
    Column("duration_efficiency", REAL),
    Column("token_efficiency", REAL),
    Column("tool_efficiency", REAL),
    Column("efficiency_baselines", Text),
    CheckConstraint("selection_efficiency IN (0, 1)"),
    CheckConstraint("dispatched IN (0, 1)"),
    CheckConstraint("reward IN (0, 1)"),
)

lesson_acquisitions = Table(
    "lesson_acquisitions",
    memory_metadata,
    Column("category", Text, primary_key=True),
    Column("observation_key", Text, primary_key=True),
    Column("run_id", Text, primary_key=True),
    Column("attempt_id", Integer, primary_key=True),
    ForeignKeyConstraint(
        ["category", "observation_key"],
        ["lessons.category", "lessons.observation_key"],
    ),
    ForeignKeyConstraint(
        ["run_id", "attempt_id"],
        ["experiences.run_id", "experiences.attempt_id"],
    ),
)

lesson_exposures = Table(
    "lesson_exposures",
    memory_metadata,
    Column("run_id", Text, primary_key=True),
    Column("attempt_id", Integer, primary_key=True),
    Column("category", Text, primary_key=True),
    Column("observation_key", Text, primary_key=True),
    Column("position", Integer, nullable=False),
    Column("observation", Text, nullable=False),
    Column("occurrences", Integer, nullable=False),
    ForeignKeyConstraint(
        ["category", "observation_key"],
        ["lessons.category", "lessons.observation_key"],
    ),
    ForeignKeyConstraint(
        ["run_id", "attempt_id"],
        ["experiences.run_id", "experiences.attempt_id"],
    ),
)

screening_answers = Table(
    "screening_answers",
    memory_metadata,
    Column("answer_id", Text, primary_key=True, nullable=True),
    Column("category", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("question", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("content_hash", Text, nullable=False),
    Column("embedding_hash", Text, nullable=False),
    Column("embedding_model", Text),
    Column("embedding", LargeBinary),
)

Index(
    "idx_experience_pending",
    experiences.c.run_id,
    experiences.c.attempt_id,
    sqlite_where=experiences.c.finished_at.is_(None),
)

Index(
    "idx_experience_context",
    experiences.c.ats,
    experiences.c.simplify_enabled,
    experiences.c.finished_at,
)

Index(
    "idx_exposure_lesson",
    lesson_exposures.c.category,
    lesson_exposures.c.observation_key,
)

# ---- Telemetry ----

telemetry_metadata = MetaData()

runs = Table(
    "runs",
    telemetry_metadata,
    Column("run_id", Text, primary_key=True, nullable=True),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
    Column("agent", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("reasoning_effort", Text),
    Column("workers", Integer, nullable=False),
    Column("dry_run", Integer, nullable=False),
    Column("simplify_enabled", Integer, nullable=False),
    Column("git_version", Text),
    CheckConstraint("workers > 0"),
    CheckConstraint("dry_run IN (0, 1)"),
    CheckConstraint("simplify_enabled IN (0, 1)"),
)

application_attempts = Table(
    "application_attempts",
    telemetry_metadata,
    Column("attempt_id", Integer, primary_key=True, nullable=True),
    Column("run_id", Text, ForeignKey("runs.run_id"), nullable=False),
    Column("worker_id", Integer, nullable=False),
    Column("job_url", Text, nullable=False),
    Column("job_title", Text),
    Column("source", Text),
    Column("ats", Text),
    Column("fit_score", Integer),
    Column("started_at", Text, nullable=False),
    Column("finished_at", Text),
    Column("duration_ms", Integer),
    Column(
        "status",
        Text,
        nullable=False,
        server_default=text("'in_progress'"),
    ),
    Column("reason", Text),
    Column("tool_calls", Integer),
    Column("input_tokens", Integer),
    Column("cached_input_tokens", Integer),
    Column("output_tokens", Integer),
    Column("reasoning_tokens", Integer),
    Column("cost_usd", REAL),
    Column(
        "usage_reports",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "incomplete_usage_reports",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "terminal_usage_reported",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    Column(
        "usage_complete",
        Integer,
        nullable=False,
        server_default=text("0"),
    ),
    CheckConstraint("duration_ms >= 0"),
    CheckConstraint("tool_calls >= 0"),
    CheckConstraint("input_tokens >= 0"),
    CheckConstraint("cached_input_tokens >= 0"),
    CheckConstraint("output_tokens >= 0"),
    CheckConstraint("reasoning_tokens >= 0"),
    CheckConstraint("cost_usd >= 0"),
    CheckConstraint("cached_input_tokens <= input_tokens"),
    CheckConstraint("usage_complete IN (0, 1)"),
    CheckConstraint("terminal_usage_reported IN (0, 1)"),
)

Index(
    "idx_attempts_run",
    application_attempts.c.run_id,
    application_attempts.c.worker_id,
)

Index("idx_attempts_job", application_attempts.c.job_url)


def _attempt_usage():
    a = application_attempts.c
    r = runs.c
    complete = a.incomplete_usage_reports == 0

    return (
        select(
            application_attempts,
            r.agent,
            r.model,
            r.reasoning_effort,
            r.git_version,
            r.workers,
            r.dry_run,
            r.simplify_enabled,
            case(
                (complete, a.input_tokens - a.cached_input_tokens),
            ).label("uncached_input_tokens"),
            case(
                (
                    complete,
                    1.0 * a.cached_input_tokens / func.nullif(a.input_tokens, 0),
                ),
            ).label("cache_hit_rate"),
            case(
                (complete, a.input_tokens + a.output_tokens),
            ).label("total_tokens"),
        )
        .select_from(application_attempts.join(runs))
    )


def _run_usage():
    a = application_attempts.c
    r = runs.c
    complete = a.incomplete_usage_reports == 0
    measured = complete & a.cached_input_tokens.is_not(None)

    cached = func.sum(case((measured, a.cached_input_tokens)))
    inputs = func.sum(case((measured, a.input_tokens)))
    uncached = case((complete, a.input_tokens - a.cached_input_tokens))

    return (
        select(
            r.run_id,
            func.datetime(r.started_at, "localtime").label("started_at"),
            func.datetime(r.finished_at, "localtime").label("finished_at"),
            r.agent,
            r.model,
            r.reasoning_effort,
            r.git_version,
            r.workers,
            r.dry_run,
            r.simplify_enabled,
            func.count(a.attempt_id).label("attempts"),
            func.count(case((a.status == "applied", 1))).label("applied"),
            func.count(a.input_tokens).label("usage_records"),
            func.count(case((a.usage_complete == 1, 1))).label(
                "complete_usage_records",
            ),
            func.sum(a.input_tokens).label("input_tokens"),
            func.sum(a.cached_input_tokens).label("cached_input_tokens"),
            func.sum(uncached).label("uncached_input_tokens"),
            func.sum(a.output_tokens).label("output_tokens"),
            func.sum(a.reasoning_tokens).label("reasoning_tokens"),
            func.sum(a.cost_usd).label("cost_usd"),
            (1.0 * cached / func.nullif(inputs, 0)).label("cache_hit_rate"),
        )
        .select_from(runs.outerjoin(application_attempts))
        .group_by(r.run_id)
    )


_attempt_view = CreateView(
    _attempt_usage(),
    "attempt_usage",
    metadata=telemetry_metadata,
    sqlite_if_not_exists=True,
)

_run_view = CreateView(
    _run_usage(),
    "run_usage",
    metadata=telemetry_metadata,
    sqlite_if_not_exists=True,
)