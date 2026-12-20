# Reward-Based Experiential Learning

Cross-agent experiential learning through deterministic reward evaluation,
contextual experience selection, and empirical estimation of operational
utility, without modifying underlying model parameters.

## Design Rationale

Operational reflections provide a compact representation of discoveries made
while executing applications. Reflection frequency does not establish utility;
repeatedly reported observations need not improve later execution. Aptivi
therefore separates knowledge acquisition from the empirical evaluation of
subsequent knowledge exposure.

The learning policy operates outside the execution models. Codex and Claude
can acquire and consume the same operational lessons without exchanging model
parameters, conversation histories, or raw execution transcripts. No additional
LLM invocation, embedding inference, or machine learning dependency is required.

Applicant knowledge, narrative answers, and recruitment account observations
retain their existing authority and resolution policies. Experiential learning
selects advisory operational lessons only. It cannot authorize submission,
resolve missing applicant facts, establish eligibility, grant consent, or
supersede human verification and external service restrictions.

## Learning Architecture

```mermaid
flowchart TD
    C[Execution context] --> S[Bounded lesson selection]
    M[(memory.db)] --> S
    S --> P[Prompt dispatch]
    P --> A[Execution agent]
    S --> X[Selection snapshot]
    P --> X
    A --> F[Structured reflection]
    A --> T[(telemetry.db)]
    T --> R[Deterministic reward evaluation]
    F --> M
    X --> M
    R --> M
    M --> B[Contextual posterior estimation]
    B --> S
    M --> V[Generated success book]
```

| Module | Responsibility |
|---|---|
| `memory/experience/store.py` | Persistent experiences, acquisition and exposure provenance, contextual selection, reconciliation, and generated diagnostic views |
| `memory/experience/reward.py` | Outcome evaluability, binary reward, and normalized efficiency measurements |
| `memory/experience/selection.py` | Beta–Bernoulli posterior statistics, primary/secondary ranking, and context-conditioned Thompson sampling |

The data path begins before the browser session and terminates after the
worker has finalized the attempt. Reflection is collected in the existing
session protocol. Its outcome declaration is not used as the finalized
application outcome.

## Experience Representation and Provenance

An experience is keyed by the pair `(run_id, attempt_id)` from committed
telemetry. It retains execution context, Git revision, dry-run status,
selection policy and seed, dispatch status, reflection reference, outcome,
reward and available efficiency measurements. The complete reflection remains
in the existing `reflections` table. No new raw logs or application-page
transcripts are stored in the experience tables.

| Record in `memory.db` | Meaning |
|---|---|
| `experiences` | Tracked execution contexts and finalized empirical feedback |
| `lesson_acquisitions` | Originating observations linked to attempts and existing lessons |
| `lesson_exposures` | Ordered snapshot of selected lessons, including prompt occurrence counts |
| `lessons` | Existing reusable operational observations |
| `reflections` | Existing structured agent reports |

The two lesson relationships are distinct. An acquisition records where an
observation originated; an exposure records the inclusion of a lesson in a
subsequent prompt. An acquisition does not automatically constitute a
successful exposure. A previously acquired lesson may be both exposed and
reported again during an attempt, with separate provenance for each event.

The existing limit of 20 candidate lessons and the existing 2,000-character
lesson budget are retained. The snapshot is recorded after truncation and
reused if the same attempt prepares its context again. A successful stdin
write and close, together with equality between the dispatched prompt's
lesson records and the stored snapshot, establishes dispatch. It does not
establish that the agent read, understood, or acted on a particular lesson.

Existing historical lessons are retained without assigning historical
exposure rewards. Production execution without usable telemetry does not
admit untracked new lessons; reflection, issue and account persistence
remain independent of this restriction. Direct legacy `Memory.record`
callers without attempt provenance retain their existing admission semantics.

## Reward Formulation and Outcome Evaluability

For an attempt $i$, define the primary reward

$$
R_i = \begin{cases}
1 & \text{evaluable successful submission}, \\
0 & \text{evaluable pre-submission technical failure}, \\
\varnothing & \text{otherwise}.
\end{cases}
$$

Unevaluable rewards are persisted as SQL `NULL` and do not contribute to
Bernoulli counts. The following conditions apply to live attempts with a
recorded dispatch and one consistent terminal `RESULT` report.

| Finalized outcome | Reward |
|---|---|
| `applied`, with a preceding nonempty `EVIDENCE` line | 1 |
| `failed` with an allowlisted ordinary technical reason and no observed submission risk | 0 |
| `applied` without sufficient report or dispatch evidence | NULL |
| Unknown, conflicting, interrupted, or uncertain submission outcomes | NULL |
| Eligibility exclusions, missing knowledge or consent, human verification, unsafe actions, rate limits, or quota exhaustion | NULL |
| Execution or tool-call limits and watchdog timeouts | NULL |
| Dry runs | NULL |

The technical failure allowlist consists of `network_error`,
`connection_timeout`, `navigation_timeout`, `service_unavailable`,
`page_error`, `field_interaction_error`, and `stuck`. The reason must agree
with the finalized status and reason. Submission risk is conservatively
inferred from the existing execution stream; possible external side effects
preclude a negative reward. Unlisted failure reasons remain unevaluable.

The reward does not measure overall decision quality. Correct exclusions,
verification requirements, or refusal to provide unauthorized information
must not be penalized for preventing submission.

A positive reward uses finalized telemetry together with agent-reported
submission evidence. The presence of an `EVIDENCE` marker is not an
independent verification of the employer's confirmation. The reward
mechanism does not change application status or retry behaviour.

New operational lessons are admitted on a positive reward or a consistent,
properly dispatched dry run that reaches the finalized `dry_run` outcome.
Dry-run acquisition retains the existing practice of collecting observations
about form interaction without claiming submission success.

## Contextual Applicability

The initial binary-reward context is

$$
c_i = (\mathrm{ATS}_i,\ \mathrm{simplify\_enabled}_i).
$$

ATS identity is obtained from canonical vacancy identification and persisted
in telemetry. It is a coarse proxy for the actual employer workflow.
Bayesian ranking and Thompson sampling restrict candidates to lessons acquired
on the current ATS, together with legacy lessons for which no acquisition
context is known. A lesson acquired across multiple ATSs is applicable to
those recorded ATSs. Historical unscoped lessons become scoped when new
acquisition provenance is recorded. Applicability does not establish truth or
suitability in the current form.

Contexts pool binary exposure observations across execution agents and models.
An unobserved lesson–context pair starts with the prior distribution, rather
than borrowing success counts from an unrelated ATS. Unknown ATSs use the
existing frequency policy; no ATS context is inferred from an ambiguous
identifier. The effective policy is retained in the experience record.

## Bayesian Posterior Estimation

For lesson $l$ and context $c$, let $x_{i,l}=1$ denote recorded dispatch
of that lesson. The exposure counts exclude unevaluable outcomes:

$$
s_{l,c} = \sum_i \mathbf{1}[c_i=c,\ x_{i,l}=1,\ R_i=1],
\qquad
f_{l,c} = \sum_i \mathbf{1}[c_i=c,\ x_{i,l}=1,\ R_i=0].
$$

Under a Beta–Bernoulli marginal model with a uniform prior,

$$
\theta_{l,c}\sim\mathrm{Beta}(1,1),
\qquad
\theta_{l,c}\mid\mathcal D\sim
\mathrm{Beta}(\alpha_{l,c},\beta_{l,c}),
$$

where

$$
\alpha_{l,c}=1+s_{l,c},\qquad \beta_{l,c}=1+f_{l,c}.
$$

The posterior mean and variance are

$$
\mathrm{E}[\theta_{l,c}\mid\mathcal D]
=\frac{\alpha_{l,c}}{\alpha_{l,c}+\beta_{l,c}},
$$

$$
\mathrm{Var}[\theta_{l,c}\mid\mathcal D]
=\frac{\alpha_{l,c}\beta_{l,c}}
{(\alpha_{l,c}+\beta_{l,c})^2(\alpha_{l,c}+\beta_{l,c}+1)}.
$$

The posterior mean is 0.5 without observations. Eight successful and two
unsuccessful evaluable exposures yield `Beta(9, 3)` with mean 0.75.
Statistics are derived from persistent exposure records, not maintained as
independent mutable counters. This model estimates success conditional on
exposure and context, not causal incremental utility.

## Adaptive Selection Policy

Three selection policies are implemented.

| Policy | Selection mechanism |
|---|---|
| `frequency` | Existing occurrence-based ranking; experimental control |
| `posterior_mean` | Deterministic ranking by context-conditioned posterior mean |
| `thompson_sampling` | Rank by a sample from each context-conditioned posterior |

For Thompson sampling,

$$
\widetilde\theta_{l,c}\sim
\mathrm{Beta}(\alpha_{l,c},\beta_{l,c}),
\qquad S(l,c)=\widetilde\theta_{l,c}.
$$

Contextual applicability determines the candidate set before scoring.
Candidates are ranked by descending score, then restricted by the existing
lesson count and prompt budget. Independent samples permit exploration of
less-observed candidates and exploitation of accumulated evidence. The
run/attempt identifier seeds the local random generator. Seed, effective policy,
secondary-ranking flag, and final selection snapshot are persisted. A seed
alone does not reproduce a selection from a different history or candidate set.

This is a combinatorial contextual-bandit heuristic with aggregate feedback:
multiple lessons can be supplied together, and the reward is an attempt-level
measurement. The marginal Beta models do not infer interactions between lessons
or provide a guarantee of optimal selection. No model weights are updated.

If all applicable lessons fit the budget, selection mainly affects ordering;
there is no controlled omission of a lesson. The policies do not implement a
randomized treatment/control trial or causal attribution.

## Multi-Objective Efficiency Evaluation

Binary submission effectiveness remains the primary objective. Additional
metrics are computed separately for successful evaluable attempts and are
not fed into the Bernoulli posterior.

For a nonnegative measurement $m_i$, let $\widetilde m_{c'}$ be the median
of available measurements among up to 200 prior successful experiences in
the efficiency context

$$
c'_i = (\mathrm{ATS}_i,\ \mathrm{agent}_i,\ \mathrm{model}_i,
\ \mathrm{reasoning\ effort}_i,\ \mathrm{workers}_i,
\ \mathrm{simplify\_enabled}_i).
$$

Only experiences finalized earlier than the current attempt are used. At least
20 available measurements and a strictly positive median are required for each
metric. The normalized efficiency reward is

$$
R_i^{(m)}=\frac{1}{1+m_i/\widetilde m_{c'}}.
$$

The three metrics are worker attempt duration in milliseconds, normalized total
input plus output tokens, and recorded browser/MCP tool calls. Token totals
are accepted only when telemetry marks usage complete. Missing values or
insufficient baseline evidence yield `NULL`, not zero. The baseline median
and sample count are stored alongside the normalized scores. Git revision is
retained as provenance; the efficiency baseline is not restricted by revision.

Optional secondary ranking uses means of the normalized metrics from at least
three successful exposures in the same efficiency context for which all three
scores are available. Candidates are grouped into primary-score bands rounded
to two decimal places. Within a band, candidates with complete efficiency
measurements are ordered lexicographically by duration, token, then tool-call
efficiency, with unmeasured candidates retaining their positions. This allows
at most a one-percentage-point difference in the primary selection score to
be traded for secondary efficiency. Frequency selection ignores efficiency.

The baseline window, minimum sample thresholds, uniform prior, and band
width are initial engineering choices, not calibrated hyperparameters.
Duration, token and tool metrics remain imperfect workload proxies: the
number and complexity of application pages are not currently measured.

## Persistence, Concurrency, and Reconciliation

Experience data is additive to the existing memory database. The telemetry
and vacancy databases retain their existing roles and schemas. Memory writes
are serialized by its existing `BEGIN IMMEDIATE` transaction. Local foreign
keys connect experience records, reflections and lessons. Cross-database
references use `(run_id, attempt_id)` rather than SQLite cross-file foreign keys.

The worker commits the final telemetry status before finalizing the experience.
Acquisition and reward finalization occur in one memory transaction. Duplicate
finalization and duplicate tracked reflections do not increment empirical
counts. Subsequent context construction reconciles pending experiences against
committed telemetry, including attempts interrupted between those database
commits. Attempts without committed final telemetry remain pending; an outcome
is never manufactured from their absence. If all instrumentation for an
attempt fails, its learning record may be absent.

Dispatch tracking is conservative under partial writes, interrupted dispatch,
and instrumentation failures. SQLite cannot atomically commit a database write
and a subprocess pipe write; a crash in that interval can leave an actual
exposure uncredited. The learning subsystem must not change the application's
outcome or cause a retry because experience persistence fails.

`learning/SUCCESS_BOOK.md` is a generated diagnostic index of the latest 100
positively rewarded experiences, including attempt and reflection identifiers,
execution context, duration, and acquired operational lessons. The database
retains successful and unsuccessful observations, not only the success book.
The file is not an applicant knowledge source and is not injected into prompts.

## Configuration

Settings follow the runtime `.env` convention:

```dotenv
APTIVI_EXPERIENCE_POLICY=thompson_sampling
APTIVI_EXPERIENCE_EFFICIENCY=false
```

`APTIVI_EXPERIENCE_POLICY` accepts `frequency`, `posterior_mean`, or
`thompson_sampling`. Invalid values are rejected. Efficiency ranking is opt-in;
its normalized measurements are computed even when secondary ranking is off.
The prior, budget, thresholds, and context dimensions are implementation
constants. Frequency selection remains available for baseline comparisons.
No database reset or retrospective reward generation is required.

## Diagnostics

```sql
SELECT ats, selection_policy, reward, COUNT(*) AS attempts
FROM experiences
WHERE finished_at IS NOT NULL
GROUP BY ats, selection_policy, reward;
```

```sql
SELECT x.category, x.observation_key, e.ats, e.simplify_enabled,
       SUM(e.reward = 1) AS successes,
       SUM(e.reward = 0) AS failures,
       (1.0 + SUM(e.reward = 1)) / (2 + COUNT(e.reward)) AS posterior_mean
FROM lesson_exposures AS x
JOIN experiences AS e USING (run_id, attempt_id)
WHERE e.dispatched = 1 AND e.reward IS NOT NULL
GROUP BY x.category, x.observation_key, e.ats, e.simplify_enabled;
```

These queries operate on `memory.db`; run and attempt identifiers refer to
`telemetry.db`. Missing measurements are not zeros. Policy comparisons are
observational unless the assignment of policies is independently controlled.

## Limitations

### Reflection-Based Learning

The agent determines what the system has an opportunity to learn. An agent
may discover a technically valuable recovery method but omit it from its
reflection. Conversely, it may report an incorrect, redundant, stale, or
inconsequential observation. A reflection is a semantic interpretation of the
execution rather than a complete representation of observed behaviour.

Bayesian estimation and adaptive selection can evaluate reported observations
only after they are exposed. They cannot recover an unreported discovery or
independently validate the technical correctness of a reported lesson. Even
an observation with a high posterior mean may be irrelevant to the outcome.
The advisory status of reflections and current-form validation requirements
therefore remain necessary regardless of empirical scores.

### Exposure-Based Credit Assignment

An attempt can receive multiple lessons, and the aggregate reward does not
identify which lesson was used or contributed to success. The marginal models
share attempt outcomes, so their posterior uncertainties should not be
interpreted as independent causal estimates. Selection-induced confounding,
context heterogeneity, changing model behaviour, and implementation changes
can influence apparent effectiveness. A context-matched randomized inclusion
or omission experiment among safe advisory lessons would be required for a
stronger estimate of incremental utility.

### Event- and Trajectory-Based Learning (Potential Extension)

Raw logs remain diagnostic evidence and are not mined by this implementation.
A complementary acquisition mechanism could analyze structured execution events
rather than rely on an agent to recognize and report useful behaviour. Examples
include repeated failed tool operations, stale-reference recovery, redundant
navigation, and successful validation sequences.

Such event-based analysis would require a defined event representation and
state/action provenance, explicit privacy boundaries, and evaluation against
comparable workflows. Trajectory-based policy optimization would additionally
require sequential credit assignment. Both are distinct development directions,
not implemented features of the current reflection-based learning subsystem.
