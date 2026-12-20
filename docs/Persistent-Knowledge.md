# Persistent Knowledge

Application workers share applicant knowledge and operational memory across
execution sessions. The knowledge subsystem separates human-confirmed facts,
human-authored narrative answers, agent-derived observations, and unresolved
issues according to their respective authority and intended use.

All workers share `~/.aptivi/db/memory.db` (relative to the configured runtime
root). Persistent learning refers to the acquisition and reuse of external
knowledge; it does not involve model training, fine-tuning, or parameter updates.

## Knowledge Architecture

Human-maintained sources and generated views reside in `~/.aptivi/learning/`.

| Artifact | Authority and responsibility |
|---|---|
| `settings/profile.json` | Structured applicant facts, preferences, and permissions |
| `learning/KNOWLEDGE.md` | Human-confirmed factual clarifications and preferences; included in application context |
| `learning/EXPERIENCE_ANSWERS.md` | Human-authored narrative question-answer pairs; retrieved on demand |
| `learning/MEMORY.md` | Generated advisory operational lessons and recruitment account observations |
| `learning/OPEN_ISSUES.md` | Generated backlog of unresolved knowledge, instruction, and technical issues |
| `db/memory.db` | Persistent reflections, lessons, account observations, issue lifecycle, and rebuildable screening index |

Paths in the table are relative to the runtime root.

```mermaid
flowchart TD
    Profile[profile.json] --> Context[Application context]
    Facts[KNOWLEDGE.md] --> Context
    Memory[(memory.db)] --> Lessons[Bounded operational lessons and account hints]
    Lessons --> Context
    Memory --> Views[MEMORY.md / OPEN_ISSUES.md]
    Context --> Agent[Application agent]
    Answers[EXPERIENCE_ANSWERS.md] --> Index[Rebuildable screening index]
    Index --> Retrieval[Read-only screening MCP]
    Retrieval --> Agent
    Agent --> Reflection[Structured reflection]
    Reflection --> Memory
    Views --> Resolution[Human-controlled resolution]
    Resolution --> Facts
    Resolution --> Answers
    Resolution --> Memory
```

The answer corpus remains authoritative even though its derived index is stored
in the same database as operational memory. Generated views are not independent
sources of applicant facts.

## Knowledge Authority and Precedence

Structured `profile.json` values take precedence over conflicting Markdown
facts. `KNOWLEDGE.md` supplements the structured profile with human-confirmed
clarifications; `EXPERIENCE_ANSWERS.md` preserves the original authored wording
of narrative responses.

Operational observations are advisory and may be incomplete or stale. They do
not establish applicant qualifications, identity, authorization, consent, or
permissions. Retrieved narrative answers must remain compatible with current
applicant facts and the question's requirements.

The unresolved-issue backlog is not included in application context.
It remains persisted for human resolution and diagnostics.
Only bounded reusable lessons and relevant account hints are supplied to agents.

## Structured Agent Reflection

Application agents are instructed to produce a structured `REFLECTION` object
containing the execution conclusion, reusable operational lessons, unresolved
issues, and recruitment account observations.

Reflection persists information across application attempts independently of the
final application outcome. It provides a mechanism for retaining operational
experience without expanding every subsequent prompt with the complete history.
An interrupted session that does not produce a reflection may lose observations
from that session.

## Operational Memory

Reusable lessons record observations about application workflows and browser
interaction. These observations inform later execution but remain subject to
current application context, instructions, and authorization requirements.

`MEMORY.md` exposes the persisted advisory observations as a human-readable view.
`OPEN_ISSUES.md` exposes unresolved issues; deleting the file does not resolve
its entries. The database maintains issue state. Checking an issue in the
existing Markdown view can acknowledge resolution, while the interactive
resolver supports explicit grouping and knowledge updates.

### Experiential Learning

Tracked operational lessons are admitted after outcome finalization.
A successful originating attempt does not constitute evidence of subsequent
lesson usefulness. Exact bounded lesson exposures and their evaluable
outcomes supply the empirical evidence for adaptive selection.
`SUCCESS_BOOK.md` is a generated diagnostic view, not a knowledge source.

See [Reward-Based Experiential Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Experiential-Learning.html).

## Recruitment Account Registry

Agents record observed registration, pending verification, and successful login
for the configured portal email. Account observations are saved even when a
later application step fails, including dry runs that perform actual registration.
Existing accounts are used for sign-in before registration is considered; a
failed login does not establish account absence.

Records are keyed by a hash of the configured email and the actual HTTPS account
realm (origin plus a stable tenant/site path when needed). Passwords and raw email
addresses are not stored in the registry. Accounts are not inferred from an
unknown-identity session or an unconfirmed registration attempt.

Application prompts receive compact job-relevant hints matched by HTTPS host
and tenant path, or by explicit employer name on a separate origin. The complete
registry for the configured identity remains visible in `MEMORY.md`. Unknown
redirects and unmatched realms may produce no hints; absence of a hint does not
establish absence of an account. Human verification and site restrictions remain
applicable.

## Interactive Knowledge Resolution

```bash
aptivi --agent-open-issues
aptivi --agent-resolve
```

The resolution workflow is human-controlled. No LLM groups issues, rewrites
answers, asks follow-up questions, or determines issue closure.

The applicant selects an issue number or manually groups related issues using
comma-separated numbers (e.g. `1,3`), supplies a topic and reference question,
and authors the response. The storage destination is selected explicitly:

| Selection | Behaviour |
|---|---|
| `1` — Reusable screening answer | Append the reference question and original answer to `EXPERIENCE_ANSWERS.md` |
| `2` — Factual knowledge | Append a human-confirmed clarification to `KNOWLEDGE.md` |

| Input | Behaviour |
|---|---|
| `/skip` | Leave the next available issue or selected group unresolved, depending on the prompt |
| `/back` | Undo the last staged group at group selection |
| `/editor` | Enter a multiline response in the configured editor (`VISUAL`, `EDITOR`, or platform fallback) |
| `/done` | Proceed to review at group selection |
| `/quit` | Cancel at group selection without saving |

Factual clarifications can be edited to replace superseded or conflicting facts
without rewriting unrelated knowledge. Narrative answers are retained as authored.
Duplicate normalized reference questions with different answers require explicit
editing of the corpus rather than silent replacement.

Proposed Markdown changes and issue closures are displayed for review before
confirmation. Cancellation before confirmation leaves the knowledge sources
unchanged. Technical and instruction issues may remain unresolved for manual
investigation.

## Retrieval-Augmented Screening

> **Agents shall employ retrieval-augmented screening with verbatim answer reuse, rather than retrieval-augmented text generation.** *(they are not great at it)*
>
>The distinction is important: the LLM should identify the appropriate answer, not compose it.

Narrative responses are maintained separately from factual applicant knowledge.
The application agent retrieves candidate answers by reference-question similarity
through a read-only screening MCP interface. Compatible answers are reused as
written rather than regenerated from summarized facts.

A minimal corpus entry is structured as follows:

```markdown
## Software Engineering

### Backend development

**Question:** Describe your backend engineering experience.

Human-authored narrative answer.
```

Mandatory narrative questions without compatible answers are retained for human
resolution; unmatched optional narrative fields may be left blank. Numeric and
factual questions continue to use confirmed applicant information. Retrieval
scores rank candidates but do not establish answer suitability or authorize
additional disclosures.

Candidate selection and field entry remain agent-mediated. Verbatim reuse is a
prompt-level policy, not a deterministic browser-fill guarantee.

See [Dense Semantic Retrieval](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Dense-Semantic-Retrieval.html) for corpus parsing,
pretrained representations, mathematical formulation, persistent vector indexing,
lexical fallback, configuration, and retrieval evaluation.

## Persistence and Synchronization

`memory.db` retains the operational records and issue lifecycle across sessions.
The human-maintained Markdown sources retain their independent authority. The
screening index is synchronized on demand; changes to the corpus are reflected
in subsequent retrieval, and removed entries are deleted from the derived index.

The knowledge resolver checks both source snapshots before saving; changes to
issues during resolution leave the affected issues unresolved. Stop application
workers before running interactive resolution or manually editing knowledge.
These checks reduce conflicts but do not establish general multi-process editing
support or an atomic transaction spanning all Markdown files and SQLite state.

Existing reflections, lessons, and issues are retained. Historical question
and mapping tables are left untouched but are not used by current agents.
Import of obsolete pending-question JSON files is no longer supported.

## Implementation Reference

Paths are relative to `aptivi/`.

| Module | Responsibility |
|---|---|
| `memory/store.py` | Persistent memory and issue management |
| `memory/reflection.py` | Structured agent reflection |
| `memory/accounts.py` | Recruitment account identity and scoped observations |
| `memory/knowledge.py` | Human-confirmed knowledge and answer-bank consistency |
| `memory/views.py` | Derived Markdown views |
| `cli/resolve.py` | Interactive issue grouping and confirmation |
| `memory/retrieval/` | Corpus representation, embedding inference, and persistent vector indexing |
| `integrations/screening_mcp.py` | Read-only screening answer retrieval interface |

## Limitations and Data Handling

Persistent memory does not guarantee that subsequent agents follow recorded
lessons or that observations remain valid. Human-confirmed facts and narrative
answers require maintenance when applicant circumstances change. The resolver
operates without sending issue descriptions, knowledge, or responses to an LLM,
but retrieved answers and contextual knowledge may be transmitted to the
configured application agent during execution.

Do not store credentials or other secrets in knowledge or narrative sources.
Generated views and SQLite databases may contain personal information; local
storage is not equivalent to encryption or complete processing isolation.
See [Security and Privacy](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html) for data-handling requirements and trust
boundaries.
