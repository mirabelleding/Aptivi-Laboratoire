# Preparation Pipeline and Application Execution

Aptivi separates vacancy acquisition and assessment from browser-driven application execution. Acquisition and scoring may execute sequentially, concurrently, or individually.

| Stage | Description |
|---|---|
| Acquire | Multi-source vacancy acquisition, conditional enrichment, identity reconciliation, and availability tracking |
| Score | LLM-based evaluation of candidate–position compatibility |
| Apply | Autonomous browser-driven application execution |


### Execution modes

Acquisition, scoring and application execution are independently executable
CLI commands. `aptivi pipe acquire score apply` composes the selected
stages; omitted stages do not execute.

Acquisition and scoring execute sequentially by default, or concurrently
with `--concurrent`. Scoring consumes eligible records committed during
acquisition and terminates after acquisition completes and its queue is
exhausted. Application execution begins after selected preparation stages
finish and consumes the persisted eligible vacancy queue. Failed or
interrupted preparation prevents application execution; partial results
remain available subject to vacancy eligibility requirements.

`--dry-run` applies only to application execution, whether invoked directly
or through `pipe`. Acquisition and scoring execute normally when selected.

Concurrent stages record their own monotonic execution durations. Interruption
signals all active stages to stop acquiring further work, then waits for their
workers to finish and release resources. An already-running provider, browser,
or inference operation may finish before cancellation takes effect; committed
results remain available. Interrupted stages are reported as interrupted rather
than successful.

### Pipeline persistence

| Table | Responsibility |
|---|---|
| `jobs` | One resolved vacancy per known identity; one description field |
| `job_sources` | Observed source and destination URLs, indexed identities, source metadata and merged historical assessments/outcomes |
| `identity_holds` | Unresolved source observations, hold reasons and reconciliation attempt timestamps |
| `enrichment` | Application destination, description completeness, detail attempt and status |
| `scores` | Component assessments |
| `applications` | Application claims and outcomes |

The `job_state` projection joins the persisted vacancy and its stage state.
Acquisition deduplicates each normalized batch by source URL in memory and
resolves strong identifiers against indexed source records in a writer
transaction. Successfully reconciled observations are persisted directly in
`jobs` and `job_sources`. Only unresolved observations are written to
`identity_holds`; they retain their payload and reason for review or retry.
Successful reconciliation removes an existing hold in the same transaction.
Merges blocked by an active application claim are retried during acquisition.

### 1. Acquire

Vacancy acquisition consists of discovery, identity reconciliation and
conditional detail retrieval.

- Job boards through JobSpy
- Workday employer portals
- Greenhouse, Lever, and Ashby public APIs
- Direct career sites through SmartExtract

```mermaid
flowchart TD
    D[Discover postings] --> S[Deduplicate normalized batch in memory]
    S --> I[Reconcile known source and destination identities]
    I --> V{Description complete and destination available?}
    V -->|Yes| P[Publish eligible vacancy]
    V -->|No| Q[Persist incomplete vacancy]
    Q --> E[Retrieve missing fields only]
    E --> R[Reconcile newly learned destination]
    R --> V2{Required fields resolved?}
    V2 -->|Yes| P
    V2 -->|No| F[Retain pending or unavailable status]
    I -->|Ambiguous identity| H[Persist identity hold]
    R -->|Ambiguous identity| H
    P --> Score[Score]
```

Discovery records may originate from listing or detail endpoints. A
description is considered complete when the provider returns a complete
description field or detail extraction succeeds, not when its character
count exceeds a threshold. An absent or invalid application destination
requires separate retrieval regardless of description availability.

Detail retrieval uses JSON-LD, known DOM selectors, and then LLM-assisted
extraction only for the outstanding fields. Workday additionally uses its
native detail API and request cache for posting-level metadata. Completed
fields are reused; a previous attempt timestamp does not establish
completion. Retryable and partial outcomes remain pending for a subsequent
run; permanently unavailable detail pages are not repeatedly requested.

Identity reconciliation uses recognized ATS and vacancy-specific URL
identifiers. Generic career pages, titles and employer similarity alone do
not prove duplicate identity. URL aliases are retained without retaining
a second vacancy or description.

Unknown posting dates are retained. Failed board requests do not mark
vacancies closed. Remote eligibility is inferred from available posting
metadata and must still be verified before applying.


### 2. Score

Evaluates vacancies against the applicant's résumé, professional experience, skills, and configured preferences using the selected LLM provider.

The model evaluates candidate suitability (1–10) and position desirability
(0–10) independently. Only the component assessments and their supporting
reasoning are persisted. Application selection and status reporting derive
the fit score from the current weights:

$$
s_{\mathrm{fit}} = \left\lfloor
w_s s_{\mathrm{suitability}} + w_d s_{\mathrm{desirability}} + 0.5
\right\rfloor, \qquad w_s + w_d = 1.
$$

Both component assessments must be present. Changing the weights in
`searches.yaml` changes selection and score distributions immediately without
another LLM invocation. Weights and candidate preferences are validated
when the YAML configuration is loaded.

The minimum fit score threshold determines application eligibility. Failed LLM invocations remain retryable rather than being interpreted as low-fit evaluations.

### 3. Apply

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

See [CLI Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/CLI-Reference.html) for stage selection and execution options.
