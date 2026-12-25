from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Connection,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Text,
    func,
    select,
)

metadata = MetaData()

jobs = Table(
    "jobs",
    metadata,
    Column("job_id", Integer, primary_key=True),
    Column("url", Text, nullable=False, unique=True),
    Column("title", Text),
    Column("salary", Text),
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
    metadata,
    Column(
        "job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("description_complete", Integer, nullable=False, server_default="0"),
    Column("detail_status", Text),
    Column("application_url", Text),
    Column("detail_scraped_at", Text),
    Column("detail_error", Text),
)

scores = Table(
    "scores",
    metadata,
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
    metadata,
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
    metadata,
    Column("source_url", Text, primary_key=True),
    Column(
        "job_id", Integer,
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
    metadata,
    Column("source_url", Text, primary_key=True),
    Column("record", JSON, nullable=False),
    Column("reason", Text, nullable=False),
    Column("first_held_at", Text),
    Column("last_attempted_at", Text),
)

ats_board_health = Table(
    "ats_board_health",
    metadata,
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
    metadata,
    Column("identity", Text, primary_key=True),
    Column("signature", Text, nullable=False),
    Column("fetched_at", Float, nullable=False),
    Column("detail", Text, nullable=False),
)

# A composable read projection, not a second persisted copy of job state.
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


def initialize_schema(conn: Connection) -> None:
    metadata.create_all(conn)
