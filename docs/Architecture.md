# Architecture

Aptivi-Laboratoire separates vacancy acquisition, application preparation,
and browser-driven execution into independently configurable stages. Its
execution architecture combines general-purpose agents, specialized integrations,
and deterministic computational methods.

The distribution is `aptivi-laboratoire`, with the Python namespace
`aptivi`. The console entry point is `aptivi`.
Runtime data is stored under `~/.aptivi/` by default, or under the directory
specified by `APTIVI_DIR`.

## Package Organization

Paths are relative to `aptivi/`.

| Package | Responsibility |
|---|---|
| `agents/` | Agent protocol adapters, command construction, normalized events, and usage accounting |
| `cli/` | Command registration, initialization, and interactive knowledge resolution |
| `config/` | Runtime paths, environment loading, configuration schemas, validation, and provider selection |
| `discovery/` | Vacancy acquisition through ATS, JobSpy, Workday, and SmartExtract providers |
| `enrichment/` | Vacancy content extraction, normalization, and stage-local persistence |
| `execution/` | Application orchestration, claims, prompts, outcome policies, diagnostics, and telemetry |
| `integrations/` | External service implementations and MCP interfaces |
| `llm/` | Independently configured preparation LLM clients and response parsing |
| `memory/` | Persistent knowledge, operational observations, semantic retrieval, and experiential learning |
| `pipeline/` | Preparation stage orchestration |
| `runtime/` | Shared process, browser, network, security, provenance, and résumé input services |
| `ui/` | Terminal and HTML presentation |
| `vacancies/` | Vacancy and employer identity, canonicalization, eligibility, scoring, and relational persistence |

Package directories represent functional responsibilities rather than generic
architectural containers. The package root is reserved for library-wide
interfaces and metadata.

Runtime capability detection resides in `runtime/capabilities.py`.
Preparation LLM clients are constructed lazily by `llm/factory.py`.

`vacancies/queue.py` consolidates canonical work eligibility and target
resolution, while `execution/claims.py` owns the transactional identity,
employer, and ATS concurrency predicates. `vacancies/identity.py` and
`vacancies/employers.py` provide the underlying identity computations.

Workday transport is isolated in `discovery/workday_api.py`; discovery
orchestration and provider-specific persistence remain in `discovery/workday.py`.
Enrichment commits and pending-work selection reside in
`enrichment/persistence.py`.

Applicant-supplied PDF and matching plain-text résumés are imported through
`runtime/resume.py`. Document conversion and rendering are outside the
framework's scope.

## Orchestration Layers

The preparation pipeline and application execution are separate orchestration
layers. Persistent vacancy state provides the boundary between them; application
workers do not need to repeat discovery or scoring when claiming a prepared
vacancy.

```mermaid
flowchart TD
    Config[Validated applicant and search configuration]
    Config --> Discover[Vacancy discovery]
    Discover --> Enrich[Description enrichment]
    Enrich --> Score[Bidirectional fit evaluation]
    Discover --> Jobs[(jobs database)]
    Enrich --> Jobs
    Score --> Jobs
    Jobs --> Scheduler[Transactional vacancy acquisition]
    Config --> Scheduler
    Scheduler --> Workers[Application workers]
    Workers --> Agents[Claude Code / Codex]
    Agents --> Browser[Playwright MCP / worker browser]
    Agents --> Tools[Specialized MCP integrations]
    Tools --> Memory[(Persistent knowledge)]
    Agents --> Reflection[Structured reflection]
    Reflection --> Memory
    Workers --> Outcomes[Outcome classification]
    Outcomes --> Jobs
    Workers --> Telemetry[(Execution telemetry)]
```

The diagram represents functional responsibilities and data dependencies, not a
literal call graph or a mandatory sequence of every stage.

### Preparation Pipeline

`pipeline.runner` coordinates the configured preparation stages, while
`pipeline.stages` defines their execution responsibilities. Stages can be
selected individually or executed as a pipeline; streaming mode permits
concurrent stage execution.

Vacancy identity is maintained independently of discovery source. Original
observations are retained, while canonical identities provide a shared work
queue for subsequent processing. Employer exclusions are evaluated against
normalized identities and explicit aliases rather than destructive deletion of
historical records. Discovery rejects known excluded employers early; enrichment
can resolve additional identity information.

The scoring model evaluates candidate suitability and position desirability.
The aggregate is computed programmatically using configurable weights rather
than delegated to the model. Application execution consumes the master résumé
supplied by the applicant. Document authoring and rendering are external to the
pipeline; missing mandatory documents or narrative answers require human resolution.

See [Preparation Pipeline](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Pipeline.html) for stage semantics and
[Configuration](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Configuration.html) for discovery policies and scoring settings.

### Application Execution

The application execution layer acquires eligible vacancies from persistent
state and coordinates worker-specific browser sessions, agent invocation,
outcome classification, and telemetry. The preparation LLM provider is
configured independently of the application agent.

## Application Execution Architecture

Paths below are relative to `execution/`.

| Module | Responsibility |
|---|---|
| `runner.py` | Run initialization and coordination of workers, dashboard, browser manager, and telemetry |
| `lifecycle.py` | Run lifecycle and runtime-directory execution constraints |
| `control.py` | Shared run control and cancellation coordination |
| `worker.py` | Worker lifecycle, vacancy acquisition, attempt execution, and persistence |
| `claims.py` | Transactional vacancy claims, eligibility predicates, and result persistence |
| `session.py` | Execution of an individual application session |
| `chrome.py` | Browser lifecycle and worker browser management |
| `stream.py` | Consumption of agent events, execution limits, and telemetry updates |
| `diagnostics.py` | Redacted run and worker logs, and review artifacts |
| `telemetry.py` | Persistent run and application-attempt measurements |

```mermaid
sequenceDiagram
    participant R as Run coordinator
    participant W as Worker
    participant Q as Vacancy scheduler
    participant S as Application session
    participant A as Agent adapter
    participant T as Telemetry
    R->>W: Initialize worker
    W->>Q: Acquire eligible vacancy
    Q-->>W: Transactionally claimed vacancy
    W->>S: Execute attempt
    S->>A: Invoke configured agent
    A-->>S: Normalized execution events
    S->>T: Execution measurements
    S-->>W: Session result
    W->>Q: Persist classified outcome
    W->>T: Record attempt outcome
```

### Transactional Acquisition and Concurrency

Vacancy acquisition uses SQLAlchemy Core and SQLite `BEGIN IMMEDIATE` to
evaluate eligibility and persist the claim within one write transaction.
A successful claim inserts or updates the corresponding `applications` row
by `job_id`, recording the worker identity, acquisition timestamp, and
`in_progress` state before the worker proceeds to execution.

Batch selection filters the canonical work queue by the configured fit threshold,
retry eligibility, and applicable exclusions. Eligible vacancies are selected
using SQLAlchemy's `func.random()` rather than a fixed ordering by fit score
or employer.

Application eligibility is evaluated through Python functions registered
as SQLite predicates on the active database connection. These functions
are invoked directly within the SQLAlchemy query to determine whether:

- The vacancy has already been submitted or claimed through another source.
- Another worker is currently applying through the same ATS provider.
- Concurrent applications within the same identified employer scope
  are prevented when recruitment-mail integration is enabled to reduce
  ambiguity in associating verification emails with applications.

Guard evaluation, vacancy selection, and claim persistence occur within
the same database transaction, preventing race conditions between workers.
These constraints coordinate Aptivi's own workers rather than guarantee
external provider availability or complete employer identification.

### Agent Protocol Abstraction

`agents/` adapts Claude Code and Codex execution protocols to the
application layer. Provider-specific streams are translated into normalized
execution events by `aptivi.agents.events`. The application stream
consumer owns execution limits, cancellation, dashboard updates, and telemetry.
Provider-specific quota and tool-count semantics remain distinct where required.

This separates provider protocol handling from application outcome policies
and operational presentation. The normalized interface does not imply that
providers expose identical usage measurements or execution capabilities.

### Outcome and Lifecycle Management

Application-level outcomes are classified separately from individual browser
interaction errors. A failed tool call may be recoverable within a session;
reason-based classification determines whether a vacancy is retryable, excluded,
or requires review or direct human participation.

Quota exhaustion is a run-level condition rather than an ordinary vacancy
failure. Claims may be released for later execution; uncertain submission states
are retained for review rather than automatically retried.

See [Execution and Diagnostics](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html) for outcome definitions, retry
policies, execution constraints, and telemetry queries.

## Hybrid Execution Boundaries

The application agent handles contextual interpretation, task sequencing, and
interaction with heterogeneous application forms. Deterministic components
handle operations whose semantics can be specified programmatically.

| Operation | Execution mechanism |
|---|---|
| Configuration validation | Strict Pydantic schemas |
| Vacancy identity and acquisition | Canonicalization, database predicates, and transactions |
| Candidate suitability and desirability | LLM evaluation of independent components; deterministic fit derivation at selection and reporting |
| Narrative answer retrieval | Exact matching, local neural embedding inference, and similarity ranking |
| Narrative compatibility and field entry | Agent-mediated selection and browser interaction |
| Simplify control inspection and activation | Dedicated Python/Playwright MCP integration |
| Recruitment email diagnostics | Scoped read-only Gmail MCP integration |
| Outcome classification and persistence | Programmatic policies and database operations |
| Execution telemetry | Provider event normalization and persistent measurements |

Tool invocation may remain agent-mediated even when the invoked operation is
implemented programmatically. In particular, semantic retrieval does not ensure
that the agent selects a compatible answer or enters it verbatim. Similarly,
programmatic browser control detection does not guarantee that an external
extension or employer portal completes its intended operation.

See [Dense Semantic Retrieval](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Dense-Semantic-Retrieval.html) and
[Optional Integrations](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Integrations.html) for implementation details.

## Persistent State

The default runtime directory contains distinct configuration, knowledge,
execution, and diagnostic artifacts.

| Location | Responsibility |
|---|---|
| `settings/` | Applicant profile, search configuration, provider settings, and runtime inputs |
| `db/pipeline.db` | Vacancy records, application state, and discovery-related persistence |
| `db/memory.db` | Operational reflections, lessons, experience rewards, lesson exposures and acquisition provenance, account observations, issues, and the rebuildable answer index |
| `db/telemetry.db` | Run and attempt measurements, agent usage, and source provenance |
| `learning/` | Human-maintained knowledge and narrative answers; generated operational views |
| `logs/`, `reviews/` | Run diagnostics, browser output, and optional review artifacts |
| `apply-workers/`, `chrome-workers/` | Worker-specific execution and browser artifacts |

The separation of application state, knowledge, and telemetry permits different
persistence and interpretation policies. Telemetry is not the authority for
application status; operational memory is not the authority for applicant facts
or consent; the semantic index is not the authority for narrative answer text.

See [Persistent Knowledge](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html) for knowledge authority and
synchronization semantics. See [Experiential Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Experiential-Learning.html)
for the feedback loop between finalized telemetry and advisory lesson selection.

## Runtime Isolation and Security

Chrome cleanup is limited to processes owned by the execution run. An occupied
CDP port is reported rather than treated as evidence that the process belongs
to the runner. Separate runtime directories alone do not guarantee port or
browser-profile isolation.

The current agent launchers use broad execution permissions. Prompt policies impose behavioural rather than programmatically enforced constraints, and externally retrieved content must be treated as untrusted. Application execution should use an isolated, least-privilege environment with dedicated browser profiles and no unrelated credentials. A dry run prevents the intended final submission but can still produce side effects such as account registration or saved form state. Review uncertain submission states before retrying.

See [Security and Privacy](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html) for trust boundaries, data handling,
and human-verification requirements.
