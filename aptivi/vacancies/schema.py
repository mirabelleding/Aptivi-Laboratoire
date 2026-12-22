from sqlalchemy import (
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
    inspect,
    select,
)
from sqlalchemy.dialects.sqlite import insert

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
    Column("full_description", Text),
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

canonical_vacancies = Table(
    "canonical_vacancies",
    metadata,
    Column("canonical_id", Text, primary_key=True),
    Column(
        "representative_job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    ),
    Column("is_active", Integer, nullable=False),
    Column("alias_count", Integer, nullable=False),
    CheckConstraint("is_active IN (0, 1)"),
    CheckConstraint("alias_count > 0"),
)

job_aliases = Table(
    "job_aliases",
    metadata,
    Column(
        "job_id",
        Integer,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "canonical_id",
        Text,
        ForeignKey(
            "canonical_vacancies.canonical_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    ),
)

canonical_sync = Table(
    "canonical_sync",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("dirty", Integer, nullable=False),
    CheckConstraint("id = 1"),
    CheckConstraint("dirty IN (0, 1)"),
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
    """Initialize a fresh pipeline schema within a caller-owned transaction."""
    metadata.create_all(conn)

    # Preserve existing component assessments. Legacy aggregate-only scores
    # cannot be decomposed without a user decision.
    column_names = {
        column["name"]
        for column in inspect(conn).get_columns("scores")
    }

    if "fit_score" in column_names:
        incomplete = conn.exec_driver_sql(
            """
            SELECT COUNT(*) FROM scores
            WHERE fit_score IS NOT NULL
              AND (suitability_score IS NULL OR desirability_score IS NULL)
            """,
        ).scalar_one()

        if incomplete:
            raise RuntimeError(
                "Legacy aggregate-only scores must be backfilled or cleared "
                "before migrating the scores table; see Configuration.md.",
            )

        conn.exec_driver_sql("DROP TRIGGER IF EXISTS canonical_dirty_scores_update")
        conn.exec_driver_sql("ALTER TABLE scores DROP COLUMN fit_score")
        conn.exec_driver_sql("UPDATE canonical_sync SET dirty=1 WHERE id=1")

    conn.execute(
        insert(canonical_sync)
        .values(
            id=1,
            dirty=1,
        )
        .on_conflict_do_nothing(
            index_elements=[canonical_sync.c.id],
        ),
    )

    # Changes affecting identity or representative selection invalidate the
    # derived canonical index, including insertion or removal of stage rows.
    for table, columns in (
        (
            jobs,
            "url, ats_provider, is_active, last_checked_at, "
            "discovered_at",
        ),
        (enrichment, "application_url, full_description"),
        (scores, "suitability_score, desirability_score"),
        (
            applications,
            "apply_status, applied_at, apply_attempts, apply_error",
        ),
    ):
        for operation, clause in (
            ("insert", "INSERT"),
            ("delete", "DELETE"),
            ("update", f"UPDATE OF {columns}"),
        ):
            conn.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS "
                f"canonical_dirty_{table.name}_{operation} "
                f"AFTER {clause} ON {table.name} "
                "BEGIN UPDATE canonical_sync SET dirty=1 WHERE id=1; END"
            )
