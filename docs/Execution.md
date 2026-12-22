# Execution and Diagnostics

## Application Outcomes and Error Classification

Application outcomes are classified according to their underlying causes
rather than represented as a binary success or failure.

### Application Outcomes

| Status | Description |
|---|---|
| `applied` | Application submitted with explicit confirmation |
| `dry_run` | Application prepared without final submission |
| `failed` | Technical execution failure eligible for retry under the configured policy |
| `excluded` | Explicitly ineligible, expired, duplicate, or inapplicable vacancy |
| `needs_review` | Unresolved information, authorization, execution, or submission state requiring review |
| `human_required` | Requires direct human participation or involves a restricted workflow |

Application status and its associated reason are persisted separately,
allowing outcomes to be analyzed at different levels of granularity.

### Reason-Based Classification

The application launcher normalizes agent-reported outcomes according
to their underlying reasons.

| Classification | Representative Reasons |
|---|---|
| Eligibility | `not_eligible_location`, `not_eligible_salary`, `not_eligible_work_auth`, `not_eligible_employment_type`, `not_eligible_work_schedule` |
| Vacancy availability | `expired`, `already_applied`, `not_a_job_application` |
| Applicant knowledge and consent | `missing_screening_answer`, `missing_referral_source`, `consent_required`, `ambiguous_location` |
| Account access | `login_issue`, `account_required`, `sso_required`, `authentication_or_account_access` |
| Recruitment correspondence | `gmail_unavailable`, `gmail_auth_required`, `ambiguous_verification`, `email_delivery_timeout` |
| Human verification | `captcha`, `email_verification`, `mobile_verification`, `mfa_required`, `identity_verification` |
| Restricted workflows | `unsafe_verification`, `unsafe_permissions` |
| Access restrictions | `site_blocked`, `cloudflare`-related restrictions |
| Execution uncertainty | `submission_uncertain`, `no_result_line`, `execution_timeout`, `tool_call_limit` |
| Technical interaction | `field_interaction_error` |

Reason-based classification takes precedence over certain agent-reported
statuses. For example, an expired vacancy is classified as `excluded`,
while an unresolved login issue is classified as `needs_review`.

The listed reasons are representative rather than exhaustive.

### Retry Policy

Unprocessed vacancies and retry-eligible failed applications are selected
for autonomous execution, subject to the configured selection criteria.

Applications completed in dry-run mode remain eligible for subsequent
submission in live execution mode.

Automatic retries are subject to an attempt limit and retry interval.
Excluded applications and applications requiring review or human
participation are not automatically retried.

### Browser Interaction Diagnostics

Failed MCP tool calls are classified independently of application-level
outcomes to support granular execution diagnostics.

| Category | Description |
|---|---|
| `pointer_intercepted` | Another element intercepts pointer events |
| `element_not_visible` | Target element is hidden or not visible |
| `element_not_enabled` | Target element is disabled |
| `element_not_stable` | Target element is not sufficiently stable for interaction |
| `element_detached` | Target element has been detached from the DOM |
| `strict_mode_violation` | Locator resolves ambiguously |
| `stale_reference` | Element reference is no longer valid in the current snapshot |
| `browser_disconnected` | Browser or target connection has been lost |
| `cdp_protocol_error` | Chrome DevTools Protocol interaction failure |
| `file_upload_error` | File input or file chooser interaction failure |
| `approval_required` | Tool execution requires approval |
| `timeout` | Tool operation exceeds its permitted duration |
| `unknown_error` | Unclassified tool failure |

Individual tool failures do not necessarily constitute application
failures. Agents may recover from interaction errors during execution.

### Execution Constraints

Each agent subprocess is subject to independent execution constraints:

| Constraint | Default | Review reason |
|---|---:|---|
| Inactivity | 120 s | `inactivity_timeout` |
| Individual observed MCP invocation | 90 s | `tool_timeout` |
| Absolute elapsed execution | 600 s | `execution_timeout` |
| MCP tool-call count | 120 | `tool_call_limit` |

The inactivity deadline is refreshed by observable agent messages,
reasoning completion, tool lifecycle events, and usage reports; raw pipe
output and unrecognized events do not refresh it. Tool deadlines are
tracked independently by invocation ID, including overlapping calls.
The absolute deadline cannot be extended by progress. If several deadlines
are exceeded simultaneously, the absolute deadline takes precedence,
followed by tool timeout and inactivity timeout. A tool deadline requires
an observable start event and matching invocation ID; otherwise the
inactivity and absolute deadlines still apply.

Deadline enforcement is independent of blocking subprocess output.
The monitor uses suspend-aware elapsed clocks on macOS, Linux and Windows;
other platforms fall back to wall-clock time. Deadlines include system
suspension and are enforced at the first scheduling opportunity after
resume. The deadline covers the agent subprocess, not upstream vacancy
acquisition, browser startup, prompt preparation or final cleanup.

Timeouts are persisted as distinct `needs_review` reasons. An interrupted
application attempt is recorded as `needs_review:interrupted`, including
termination by a requested interruption where the subprocess does not return
a negative exit code. It is excluded from automatic retry and failed-job
reset. A claim released before dispatch restores its prior state. When submission may have
occurred, the worker log records submission uncertainty. Existing duration
and token-usage telemetry semantics are unchanged. Tool start and finish
timestamps and elapsed durations are written to worker logs without
recording tool arguments or reasoning content.

#### macOS system sleep

A long-running application process does not inherently prevent system
sleep. macOS may suspend execution during idle sleep or maintenance sleep,
even on AC power. Python's ordinary monotonic clock on macOS excludes
system suspension; historical active execution durations can therefore be
substantially shorter than elapsed wall-clock durations.

For unattended runs, inhibit idle system sleep for the lifetime of the
application command:

```bash
caffeinate -i aptivi apply
```

This does not keep the display awake or prevent every form of sleep
(e.g. closing a laptop lid or explicitly sleeping the system). Diagnose
suspension using `pmset -g log` and inspect active assertions using
`pmset -g assertions`. *(No global power settings are modified.)*

### Success Rate

The live terminal dashboard displays worker activity, application outcomes,
and aggregate execution statistics.

The autonomous submission success rate is calculated as:

```
applied / (processed - excluded)
```

Historical `manual` records are retained for review; no new manual ATS
status is assigned by domain. Explicitly excluded vacancies are omitted from the denominator.
The success rate is not calculated during dry-run execution.

## Execution Diagnostics

- Timestamped execution logs are stored under `~/.aptivi/logs/`.
- `pipeline.log` records run-level diagnostics even when the queue is empty;
  `worker-N.log` is initialized before job acquisition and includes worker
  lifecycle events and agent transcripts. `chrome-N.log` captures browser output.
- Application runs acquire an advisory lock scoped to their runtime directory.
  A second runner is rejected before creating a run directory; the lock is
  released on process exit. Do not delete `.apply.lock` while a run is active.
- Final application review screenshots can be archived under `~/.aptivi/reviews/` using `--save-page`.
- Terminal logging is enabled explicitly with `--show-log`.

Application agents receive relevant recruitment account observations
rather than the complete account registry. Account hints are scoped to
the identified authentication realm, employer, and configured portal
identity, reducing unnecessary prompt context.

See [Shared Agent Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html) for implementation
details and knowledge resolution behaviour.

## Execution Telemetry

Aptivi maintains persistent execution telemetry independently of
application state, enabling historical analysis of application outcomes,
computational expenditure, and execution efficiency.

Telemetry is stored in `~/.aptivi/db/telemetry.db`.

| Table / View | Description |
|---|---|
| `runs` | Execution sessions, agent configuration, timestamps, and Git versions |
| `application_attempts` | Individual application attempts and execution measurements |
| `run_usage` | Aggregated execution and token usage statistics per run |
| `attempt_usage` | Detailed execution and token usage statistics per application attempt |

Recorded measurements include application outcomes, execution duration,
browser tool calls, model usage, reasoning tokens when available, and
provider-reported costs.

Experiential learning references committed attempt measurements using the
run and attempt identifiers. Rewards and lesson exposures are persisted in
`memory.db`, not in the vacancy state or telemetry database. See
[Experiential Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Experiential-Learning.html) for evaluability and
reconciliation semantics.

### Token Economics

The live application dashboard displays cumulative model usage across
workers.

| Metric | Description |
|---|---|
| Input tokens | Total cumulative input tokens across model invocations |
| Cached input tokens | Input tokens served from the provider's prompt cache |
| Uncached input tokens | Input tokens not served from the read cache |
| Output tokens | Tokens generated by the model |
| Cache hit rate | Proportion of input tokens served from the cache |

Usage is normalized across supported agent backends. Missing or incomplete
provider measurements are tracked separately rather than assumed to be zero.

Cache utilization measures computational reuse, not information relevance
or application quality. Execution efficiency should be evaluated alongside
application outcomes, duration, and token expenditure.

### Historical Analysis

```sql
SELECT *
FROM run_usage
ORDER BY started_at DESC;
```

```sql
SELECT
    status,
    reason,
    COUNT(*) AS attempts,
    AVG(duration_ms) / 1000.0 AS avg_duration_seconds,
    SUM(input_tokens) AS input_tokens,
    SUM(output_tokens) AS output_tokens
FROM attempt_usage
GROUP BY status, reason
ORDER BY attempts DESC;
```

Source provenance is recorded as the full Git commit hash, with a `-dirty`
suffix for modified local checkouts. Git installations use the resolved
commit in PEP 610 distribution metadata. The revision remains unknown if
neither source is available; the current remote HEAD is never substituted.

Underlying timestamps are stored in UTC. The `run_usage` view presents
timestamps in the querying system's local timezone.

### Usage Exhaustion

When the configured agent reports quota exhaustion, Aptivi stops
application execution across workers without treating quota exhaustion
as an ordinary application failure.

Interrupted jobs are released for subsequent execution. Applications
with uncertain submission states are retained for manual review to
avoid duplicate submissions.

Execution terminates with exit code `75` when agent usage exhaustion
is detected, allowing external orchestration to distinguish exhausted
usage allowances from ordinary execution failures.
