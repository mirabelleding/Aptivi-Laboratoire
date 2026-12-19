# Preparation Pipeline and Application Execution

Aptivi separates vacancy discovery and application preparation from autonomous application execution. The preparation pipeline consists of modular stages that can be executed sequentially, concurrently, or individually.

| Stage | Description |
|---|---|
| Discover | Multi-source vacancy discovery, canonical deduplication, and availability tracking |
| Enrich | Extraction and consolidation of job descriptions |
| Score | LLM-based evaluation of candidate–position compatibility |
| Apply | Autonomous browser-driven application execution |

Discovery, enrichment, and scoring can be executed independently or combined into an integrated preparation workflow. Application execution is a separate command. Document generation is outside the pipeline's scope.

### Pipeline persistence

The pipeline uses SQLAlchemy Core against `db/pipeline.db`. Source records,
enrichment results, assessments, and application state are stored in `jobs`,
`enrichment`, `scores`, and `applications`, respectively, linked by `job_id`.
The `job_state` projection joins stage data for reads, and the canonical work
queue determines processing eligibility.

Discovery batches commit source and detail records together. ATS snapshots
reconcile availability, enrichment, and board health in one immediate
transaction. Enrichment commits classified outcomes individually, while
scoring commits only successful evaluations. Queue-refresh transactions are
completed before browser or LLM operations.

Application claims and results create or update the corresponding application
row. Claim selection and persistence share an immediate transaction. A claim,
dry run, quota release, or manual result does not increment the attempt
counter; other recorded execution results increment it atomically.
SQLite 3.35 or later is required for statements using `RETURNING`.

### 1. Discover

Discovers vacancies across multiple sources:

- Job boards through JobSpy
- Workday employer portals
- Greenhouse, Lever, and Ashby public APIs
- Direct career sites through SmartExtract

Discovery incorporates canonical vacancy identification, cross-source deduplication, posting freshness assessment, provider-level concurrency controls, and employer board health monitoring.

Original discovery records are retained, while recognized duplicate vacancies share a canonical processing queue for subsequent pipeline stages.

*Unknown posting dates are retained. Failed board requests do not mark vacancies closed. Remote eligibility is inferred from available posting metadata and must still be verified before applying.*

### 2. Enrich

Retrieves complete job descriptions from discovered vacancies through a layered extraction strategy:

1. JSON-LD structured data
2. CSS selector-based extraction
3. LLM-assisted extraction for unrecognized page structures

Enriched descriptions provide the contextual information required for compatibility assessment and application execution.

### 3. Score

Evaluates vacancies against the applicant's résumé, professional experience, skills, and configured preferences using the selected LLM provider.

The model evaluates candidate suitability (1–10) and position desirability (0–10) independently. The aggregate fit score is computed programmatically as the weighted sum of these two values. Weights are configured in `searches.yaml` and must sum to one. A nonzero desirability weight requires candidate preferences.

The minimum score threshold determines eligibility for subsequent processing. Failed LLM invocations remain retryable rather than being interpreted as low-fit evaluations.

### 4. Apply

Executes applications through the configured Claude Code or Codex agent, using Playwright MCP for browser interaction.

The supplied master résumé is reused without modification. Mandatory narrative answers must come from human-authored knowledge; missing documents or unresolved answers require human review.

Application execution encompasses:

- Form navigation and completion
- Document uploads and screening question responses
- Recruitment account registration and session management
- Optional Simplify Copilot and Gmail integrations
- Application submission and outcome classification
- Structured agent reflection and persistent learning

Parallel workers share applicant knowledge, operational lessons, and recruitment account observations across execution sessions.

Application progress, outcomes, and token consumption are displayed through a live terminal dashboard, with persistent measurements retained for historical analysis.

Applications requiring additional information, explicit authorization, or human participation are classified for subsequent review.

See [CLI Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/cli-reference.html) for stage selection and execution options.
