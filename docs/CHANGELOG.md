# Changelog

A consolidated record of architectural developments, computational
improvements, functional changes, and release history of Aptivi-Laboratoire.

The Git history provides the complete implementation record.

## [0.1.0] — Unreleased

Initial development series under the Aptivi-Laboratoire identity,
consolidating the architectural and computational developments
introduced throughout the Laboratoire's development.

### Architecture

- Restructured the package into cohesive automation, interface, and runtime subsystems.
- Separated vacancy acquisition, application preparation, and browser-driven execution.
- Decomposed application orchestration, worker coordination, session supervision, and backend-specific event processing.
- Replaced global execution state with run-scoped instances.
- Consolidated shared networking, subprocess management, and LLM response parsing infrastructure.
- Introduced strict nested Pydantic configuration validation.

### Vacancy Acquisition and Assessment

- Expanded public ATS discovery, geographic filtering and vacancy availability tracking.
- Consolidated discovery and conditional enrichment into vacancy acquisition.
- Implemented transactional identity reconciliation, physical vacancy deduplication, indexed source provenance and persistent identity holds.
- Consolidated vacancy description storage with explicit completeness tracking.
- Introduced employer-level exclusions and reversible preferences.
- Implemented independent suitability and desirability assessments with configurable weighted aggregation.
- Introduced run-scoped reporting of acquisition, reconciliation, enrichment and scoring results.

### Persistent Knowledge and Semantic Retrieval

- Introduced persistent agent reflection, operational memory, and human-controlled knowledge resolution.
- Established separate authoritative sources for applicant facts and human-authored narrative answers.
- Implemented retrieval-augmented screening with verbatim answer reuse.
- Integrated local pretrained BGE embeddings through FastEmbed and ONNX Runtime.
- Implemented persistent SQLite vector caching, exact cosine similarity ranking, and lexical fallback.
- Exposed screening retrieval through a read-only MCP interface.
- Replaced LLM-driven knowledge consolidation with human-controlled grouping and explicit issue resolution.
- Introduced reward-based experiential learning with attempt-linked acquisition and exposure provenance, context-conditioned Bayesian inference, Thompson sampling, and optional normalized efficiency ranking.
- Added a generated success book and idempotent reconciliation against committed execution telemetry.

### Execution and Reliability

- Refactored inherited Codex support into backend-specific execution protocols alongside Claude Code.
- Extended scoring and extraction provider configuration independently of execution agents.
- Introduced transactional vacancy acquisition, concurrent workers, and ATS-level concurrency constraints.
- Introduced reason-based outcome classification and quota exhaustion handling.
- Implemented suspend-aware execution deadlines, inactivity constraints, and MCP invocation timeouts.
- Introduced runtime-directory locking to prevent concurrent independent application runs.
- Improved subprocess cancellation, resource cleanup, and execution diagnostics.

### Integrations

- Integrated optional Simplify Copilot autofill.
- Delegated autofill detection and activation to deterministic Playwright operations.
- Introduced scoped, read-only recruitment mailbox integration.
- Preserved explicit authorization and human-verification boundaries.

### Telemetry and Evaluation

- Introduced persistent execution telemetry in a dedicated SQLite database.
- Normalized token usage measurements across execution backends.
- Recorded cached and uncached input tokens, output tokens, execution duration, and application outcomes.
- Introduced Git revision-aware execution provenance and local checkout dirty-state detection.
- Introduced run-scoped diagnostics and timestamped tool lifecycle events.
- Documented empirical evaluation methodology and execution performance analysis.

### Configuration and Developer Tooling

- Reorganized runtime configuration, persistent databases, and generated application artifacts.
- Exposed acquisition, evaluation and application execution as independent CLI commands with explicit pipeline composition and optional preparation concurrency.
- Clarified application prompt export and isolated diagnostic operations from pipeline execution.
- Introduced configurable browser dimensions.
- Enabled automated cross-version testing on Python 3.11–3.13.
- Resolved version information from installed package metadata.
- Enhanced sensitive artifact handling and credential redaction.

### Removed

- Completely removed the `tailor`, `cover`, and `pdf` funcationalities due to the insufficient quality of LLM-generated narrative content. Document authoring and rendering are outside Aptivi's scope. ***(Capability does not establish suitability.)***

- Application execution now consumes applicant-supplied résumés and reuses compatible human-authored narrative answers verbatim. Missing mandatory material requires human resolution.
- Removed obsolete pipeline stages, CLI options, configuration, and readiness requirements. Existing generated artifacts and historical database records remain intact but are no longer used.

### Documentation

- Expanded architectural, computational, operational, and security documentation.
- Documented dense semantic retrieval, persistent knowledge, and execution constraints.
- Introduced a static documentation website generated directly from repository Markdown.
- Implemented hierarchical navigation, full-text search, section permalinks, mathematical notation, Mermaid diagrams, and light and dark themes.
- Introduced automated GitHub Pages deployment and local website preview.

### Project Identity

- Renamed the project and distribution to Aptivi-Laboratoire.
- Established a new release version sequence.
- Updated project metadata, repository references, and documentation branding.
- Preserved upstream attribution, Git history, and AGPL-3.0 licensing.


# Historical Release Notes — ApplyPilot

The Laboratoire derives from an unreleased Codex-support branch
in a fork of [ApplyPilot](https://github.com/Pickle-Pixel/ApplyPilot) authored by [haroldxie](https://github.com/mirabelleding/Aptivi-Laboratoire/commits?author=haroldxie2308), project created by [Pickle-Pixel](https://github.com/Pickle-Pixel).

The inherited Git history includes
[Codex provider support (`4e685c1`)](https://github.com/mirabelleding/Aptivi-Laboratoire/commit/4e685c1778b3db39b1e24615b15a1b34ca1c86a7)
and its corresponding
[unreleased changelog entry (`e51589c`)](https://github.com/mirabelleding/Aptivi-Laboratoire/commit/e51589c5ef50fd9390805fc6be0302b79d6f1bce).

The following inherited branch and upstream release notes are
retained for historical reference and do not describe the current
implementation of Aptivi.

## [Unreleased] — Inherited Codex-support branch

### Added
- **Codex provider support** - added Codex as an LLM provider option for scoring, tailoring,
  cover letters, and apply-time automation

## [0.2.0] - 2026-02-17

### Added
- **Parallel workers for discovery/enrichment** - `applypilot run --workers N` enables
  ThreadPoolExecutor-based parallelism for Workday scraping, smart extract, and detail
  enrichment. Default is sequential (1); power users can scale up.
- **Apply utility modes** - `--gen` (generate prompt for manual debugging), `--mark-applied`,
  `--mark-failed`, `--reset-failed` flags on `applypilot apply`
- **Dry-run mode** - `applypilot apply --dry-run` fills forms without clicking Submit
- **5 new tracking columns** - `agent_id`, `last_attempted_at`, `apply_duration_ms`,
  `apply_task_id`, `verification_confidence` for better apply-stage observability
- **Manual ATS detection** - `manual_ats` list in `config/sites.yaml` skips sites with
  unsolvable CAPTCHAs (e.g. TCS iBegin)
- **Qwen3 `/no_think` optimization** - automatically saves tokens when using Qwen models
- **`config.DEFAULTS`** - centralized dict for magic numbers (`min_score`, `max_apply_attempts`,
  `poll_interval`, `apply_timeout`, `viewport`)

### Fixed
- **Config YAML not found after install** - moved `config/` into the package at
  `src/applypilot/config/` so YAML files (employers, sites, searches) ship with `pip install`
- **Search config format mismatch** - wizard wrote `searches:` key but discovery code
  expected `queries:` with tier support. Aligned wizard output and example config
- **JobSpy install isolation** - removed python-jobspy from package dependencies due to
  broken numpy==1.26.3 exact pin in jobspy metadata. Installed separately with `--no-deps`
- **Scoring batch limit** - default limit of 50 silently left jobs unscored across runs.
  Changed to no limit (scores all pending jobs in one pass)
- **Missing logging output** - added `logging.basicConfig(INFO)` so per-job progress for
  scoring, tailoring, and cover letters is visible during pipeline runs

### Changed
- **Blocked sites externalized** - moved from hardcoded sets in launcher.py to
  `config/sites.yaml` under `blocked:` key
- **Site base URLs externalized** - moved from hardcoded dict in detail.py to
  `config/sites.yaml` under `base_urls:` key
- **SSO domains externalized** - moved from hardcoded list in prompt.py to
  `config/sites.yaml` under `blocked_sso:` key
- **Prompt improvements** - screening context uses `target_role` from profile,
  salary section includes `currency_conversion_note` and dynamic hourly rate examples
- **`acquire_job()` fixed** - writes `agent_id` and `last_attempted_at` to proper columns
  instead of misusing `apply_error`
- **`profile.example.json`** - added `currency_conversion_note` and `target_role` fields

## [0.1.0] - 2026-02-17

### Added
- 6-stage pipeline: discover, enrich, score, tailor, cover letter, apply
- Multi-source job discovery: Indeed, LinkedIn, Glassdoor, ZipRecruiter, Google Jobs
- Workday employer portal support (46 preconfigured employers)
- Direct career site scraping (28 preconfigured sites)
- 3-tier job description extraction cascade (JSON-LD, CSS selectors, AI fallback)
- AI-powered job scoring (1-10 fit scale with rationale)
- Resume tailoring with factual preservation (no fabrication)
- Cover letter generation per job
- Autonomous browser-based application submission via Playwright
- Interactive setup wizard (`applypilot init`)
- Cross-platform Chrome/Chromium detection (Windows, macOS, Linux)
- Multi-provider LLM support (Gemini, OpenAI, local models via OpenAI-compatible endpoints)
- Pipeline stats and HTML results dashboard
- YAML-based configuration for employers, career sites, and search queries
- Job deduplication across sources
- Configurable score threshold filtering
- Safety limits for maximum applications per run
- Detailed application results logging
