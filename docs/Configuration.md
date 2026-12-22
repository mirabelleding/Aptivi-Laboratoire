# Configuration

User configuration is initialized through `aptivi init`:

### `profile.json`

Structured applicant information, including contact details, work authorization,
compensation, experience, skills, demographic disclosure preferences, consent
preferences, and application-specific instructions.

Configuration is validated using strict nested Pydantic models. Unknown
schema fields and invalid types are rejected, while explicitly extensible
mappings remain supported.

Validation preserves the original configuration values without implicit
coercion or mutation.

See [`examples/profile.example.json`](../examples/profile.example.json) for
the supported profile structure.

### `searches.yaml`
Job search queries, target titles, locations, and discovery providers. Configuration is validated before execution.

#### Discovery Request Budgets

The optional `discovery` section of `settings/searches.yaml` controls discovery
concurrency, request pacing, retry limits, JobSpy result limits and Workday detail
cache lifetime. See the packaged `searches.default.yaml` for defaults.

`aptivi run discover enrich score -w 4` uses at most the configured discovery
worker count (default 1) and four enrichment workers. Explicit
`--discovery-workers` and `--enrichment-workers` override those stage counts,
without disabling the direct HTTP request budgets.

Direct Workday and public ATS requests honour Retry-After (including HTTP dates),
use bounded backoff, and defer further provider requests when the rate limit
cannot be safely retried. Partial results remain stored. JobSpy is invoked
separately per board; logged errors are treated as incomplete searches and a
logged 429 defers that board for the remainder of the run. JobSpy controls its
internal HTTP calls, so the outer scheduler cannot enforce per-request limits
or read swallowed response headers. SmartExtract paces top-level navigation
and filters non-JSON resources before the LLM judge; it does not control all
subresource requests. Browser navigation 429s defer the affected host.
Enrichment shares known provider cooldowns; deferred jobs remain pending
and are not retried in streaming mode during the same pipeline run.

Cooldowns are process-local; do not immediately restart a rate-limited crawl.
Workday caches successful details for 24 hours by default, invalidating on
listing title/location changes. Cache entries are stored in the existing jobs
database. A zero cache lifetime disables cache reads and writes.


#### Scoring weights

When supplied, both weights must be finite numbers in the interval [0, 1]
and sum to one. A positive desirability weight requires nonblank candidate
preferences. When the weights section is omitted, suitability has weight
1 and desirability has weight 0. The packaged search template specifies equal
weights and placeholder preferences; replace those preferences before use.

```yaml
scoring:
  weights:
    suitability: 0.6
    desirability: 0.4
  candidate_preferences: |
    Computational library development and machine learning implementation.
```

Both component scores remain authoritative when weights change. The weighted
fit score is not stored in the pipeline database.

#### Migration of existing scores

Back up `db/pipeline.db` before upgrading. On opening a legacy database,
Aptivi removes the `scores.fit_score` column if all previously stored
aggregate scores have both component assessments. Existing scores, reasoning,
and application state are preserved. If a legacy aggregate lacks either
component, migration stops before dropping the column. Inspect those rows
before deciding whether to backfill from authoritative records or discard
the legacy aggregate and rescore the vacancy.

```sql
SELECT job_id, fit_score, suitability_score, desirability_score
FROM scores
WHERE fit_score IS NOT NULL
  AND (suitability_score IS NULL OR desirability_score IS NULL);
```

The migration does not infer two independent assessments from one aggregate.
Historical weighted scores already recorded in application telemetry remain
available; new attempts do not persist an aggregate score.

#### Locations and proxy

All discovery providers use the same location decision mechanism in
`discovery/locations.py`. Physical acceptance and rejection patterns,
explicit remote eligibility, recognized remote country scopes and unknown
location handling are evaluated according to the configured policy.
The existing `ats_remote_countries` and `ats_allow_unscoped_remote` keys
also govern remote location decisions by non-ATS providers.
`ats_require_location` controls public ATS records, and
`workday_location_filter` controls Workday physical location filtering.

A configured proxy must use `host:port` or `host:port:user:pass`.
JobSpy, Workday and Playwright detail enrichment use a shared parser.
Workday constructs a request opener for the current invocation; an
unconfigured Workday proxy uses a direct opener rather than inheriting a
previous invocation's proxy or environment proxy. Enrichment browser launch
parameters are likewise passed explicitly.

### `.env`

Runtime configuration, LLM providers, model selection, and application preferences.

```dotenv
# LLM configuration for scoring and LLM-assisted extraction
LLM_PROVIDER=codex
LLM_MODEL=MODEL

# Browser automation backend
APTIVI_AGENT=codex
```
| Variable | Description |
|---|---|
| `LLM_PROVIDER` | LLM provider: `gemini`, `openai`, `local`, or `codex` |
| `LLM_MODEL` | Model used for LLM-powered preparation stages |
| `APTIVI_AGENT` | Application agent backend: `claude` or `codex` |
| `APTIVI_MODEL` | Model used for application execution |
| `APTIVI_GMAIL_ENABLED` | Enable recruitment mailbox integration. Defaults to `false`. |
| `APTIVI_SIMPLIFY_ENABLED` | Enable Simplify Copilot integration. Defaults to `false`. |
| `APTIVI_EXPERIENCE_POLICY` | Advisory lesson selection: `frequency`, `posterior_mean`, or `thompson_sampling` (default). |
| `APTIVI_EXPERIENCE_EFFICIENCY` | Enable secondary context-normalized efficiency ranking. Defaults to `false`. |
| `APTIVI_WINDOW_SIZE` | Chrome window dimensions in `width,height` format. Defaults to `1024,768`. |
| `APTIVI_VIEWPORT_SIZE` | Playwright viewport dimensions in `widthxheight` format. Defaults to `1280x900`. |
| `CHROME_PATH` | Override the browser executable path |
| `APTIVI_DIR` | Override the application data directory. Defaults to `~/.aptivi/`. |

An explicitly configured provider, application backend or browser path must
be valid. Automatic provider/backend detection applies only when the
corresponding setting is absent, not when it is blank or invalid.
`aptivi doctor` and the scoring/application gates share local capability
checks. HTTP-based preparation providers are checked for configuration,
not for remote credential validity or model availability. Codex login
status is checked locally; application prerequisites are independent of
preparation provider readiness.

See [examples/.env.example](../examples/.env.example) for an example
environment configuration.

### Applicant-Supplied Documents

During `aptivi init`, provide the paths to an existing résumé PDF and
its corresponding plain-text résumé. Aptivi imports these
files into the runtime directory:

- `settings/resume.pdf` — document used for application submission.
- `settings/resume.txt` — textual source used
  for vacancy evaluation and application context.

Document authoring, tailoring, and rendering are outside the scope
of Aptivi. Résumé documents must be prepared independently using
external document tools. Both files are applicant-supplied; Aptivi does not
extract text from LaTeX or PDF sources.

### Packaged Configuration
- `config/resources/employers.yaml` - Workday employer registry
- `config/resources/greenhouse.yaml`, `config/resources/lever.yaml`, `config/resources/ashby.yaml` - Public ATS employer registries; optional overrides in `~/.aptivi/settings/`
- `config/resources/sites.yaml` - Direct career site configurations, blocked sites, base URLs, manual ATS domains
- [`searches.default.yaml`](../aptivi/config/resources/searches.default.yaml) - Default search configuration, complete example and initialization template

### Employer Exclusions

In `~/.aptivi/settings/searches.yaml`, configure hiring employers to skip:

```yaml
exclude_employers:
  - Example Company
  - ExampleCo  # Explicit alias, if needed
```

Matching is case-insensitive with whitespace, punctuation and common corporate
suffix normalization. It is not substring matching. Corporate ATS boards are
skipped before fetching; aggregator and SmartExtract results are filtered when
an employer is known. A separate employer column preserves identity without
confusing job boards with employers. Enrichment can resolve employer identity
from structured JobPosting metadata. Canonical aliases are checked when selecting
pending work or claiming applications, including targeted applications. Previously
stored rows and application history are retained. Removing a name restores
eligibility subject to all other filters and statuses. Legacy aggregator rows
without reliable employer metadata cannot be deterministically excluded until
rediscovery or enrichment resolves the name; an explicit conflict encountered
on a live posting is held for review rather than submitting an application.

### Runtime Layout

```text
~/.aptivi/
  settings/       # .env, profile.json, searches.yaml, resume files, ATS overrides
  db/             # pipeline.db, telemetry.db, memory.db, database backups
  learning/       # human-editable knowledge and generated Markdown views
  logs/
  reviews/
  apply-workers/
  chrome-workers/
  gmail/
  dashboard.html
```

The settings and database directories are the canonical runtime locations.
Generated document directories are created only as needed.
Set `APTIVI_DIR` to a separate data directory if using both Laboratoire
and upstream ApplyPilot.
