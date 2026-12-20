# Aptivi-Laboratoire

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?style=flat-square)](https://www.python.org/downloads/)
&nbsp;
[![License](https://img.shields.io/badge/License-AGPL--3.0-green?style=flat-square)](LICENSE)
&nbsp;
[![Derived from ApplyPilot](https://img.shields.io/badge/Derived%20from-ApplyPilot-lightgrey?style=flat-square&logo=github)](https://github.com/Pickle-Pixel/ApplyPilot)
<br>
[![Tests](https://img.shields.io/github/actions/workflow/status/mirabelleding/Aptivi-Laboratoire/tests.yml?branch=main&style=flat-square&label=Tests)](https://github.com/mirabelleding/Aptivi-Laboratoire/actions/workflows/tests.yml)

An agentic automation framework integrating machine learning, semantic retrieval, and deterministic execution, with an emphasis on reliability, adaptability, and computational efficiency.

## About the Laboratoire ☕️

The Laboratoire is dedicated to the exploration and development
of computational architectures for autonomous systems.

Aptivi provides a practical automation framework through which
computational methods and agentic mechanisms are implemented,
evaluated, and refined.

The framework separates vacancy acquisition, application preparation,
and browser-driven execution into independently configurable stages.
Its execution architecture combines general-purpose agents, specialized
integrations, and deterministic computational methods.

### Architectural Foundations

- **Hybrid execution architecture** — Integration of agentic reasoning with deterministic computational and browser automation mechanisms.
- **Persistent knowledge** — Structured agent reflection, shared advisory observations, and human-controlled knowledge resolution.
- **Experiential learning** — Cross-agent experiential learning through deterministic reward evaluation, contextual experience selection, and empirical estimation of operational utility, without modifying underlying model parameters.
- **Semantic retrieval** — Pretrained neural representations and retrieval-augmented screening with verbatim reuse of human-authored responses.
- **Vacancy intelligence** — Multi-source discovery, canonical deduplication, availability tracking, and bidirectional job-fit evaluation.
- **Execution orchestration** — Concurrent workers, transactional vacancy acquisition, provider-level scheduling, suspend-aware execution constraints, and reason-based outcome classification.
- **Computational observability** — Persistent, Git revision-aware telemetry for execution diagnostics, token economics, and empirical performance evaluation.


## Installation

### Requirements

| Component | Required for |
|---|---|
| Python 3.11+ | Core runtime |
| LLM provider | Scoring and LLM-assisted extraction |
| Node.js 18+ | Playwright MCP browser interaction |
| Chrome/Chromium | Application browser sessions |
| Claude Code or Codex CLI | Agent-driven application execution |

Preparation providers and application agents are configured independently. Supported preparation providers are Gemini, OpenAI, Codex, and local OpenAI-compatible endpoints. See [Configuration](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Configuration.html) for settings.

Install directly from GitHub:

```bash
pip install "aptivi-laboratoire @ git+https://github.com/mirabelleding/Aptivi-Laboratoire.git"
```

Optional integrations and local neural screening:

```bash
pip install "aptivi-laboratoire[gmail,simplify,screening] @ git+https://github.com/mirabelleding/Aptivi-Laboratoire.git"
```

The `screening` extra enables local neural embeddings. Without it, the screening index can fall back to lexical retrieval.

For JobSpy discovery, install separately to avoid its restrictive dependency constraints:

```bash
pip install --no-deps python-jobspy
pip install pydantic tls-client requests markdownify regex
```

Use the `aptivi` CLI. If also using upstream ApplyPilot, install it in a separate environment and use a separate runtime directory.

## Getting Started

```bash
aptivi init                         # Initialize applicant profile and search configuration
aptivi doctor                       # Verify runtime and dependencies
aptivi run discover enrich score    # Discover and evaluate vacancies
aptivi status                       # Inspect pipeline results
aptivi apply --dry-run --limit 1    # Review a bounded application attempt
```

Configure applicant information, search criteria and authorized agent access before executing live applications. Review dry-run results and applicable site requirements before enabling final submission.

> **Security:** A dry run suppresses intended final submission but may still create accounts or save form state. Agent prompts are not a technical sandbox. Use an isolated environment, protect applicant data, and handle required human verification directly. See [Security and Privacy](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html).

## Architecture and Execution

The preparation pipeline and application execution are independent orchestration layers. Preparation stages may run individually or as an integrated pipeline, including streaming execution. Application workers consume eligible vacancies from the persisted queue.

```mermaid
flowchart TD
    D[Discover] --> E[Enrich] --> S[Score]
    S --> Q[(Vacancy and application state)]
    Q --> A[Application workers]
    A --> B[Agent reasoning and browser interaction]
    B --> I[Specialized MCP integrations]
    B --> O[Outcome classification]
    I --> O
    O --> Q
    B --> K[(Shared knowledge and screening index)]
    O --> M[(Execution telemetry)]
```

*Conceptual data flow; not a literal call graph. Optional integrations depend on configuration.*

### Preparation Pipeline

| Stage | Responsibility |
|---|---|
| `discover` | Acquire vacancies from JobSpy, Workday, public ATS APIs and direct career sites; canonicalize duplicate records. |
| `enrich` | Extract job descriptions using structured data, selectors and LLM-assisted fallback. |
| `score` | Evaluate suitability and desirability independently and aggregate scores using configured weights. |
| `apply` | Separate execution command for eligible applications, browser interaction, outcome classification and reflection. |

Application execution uses the applicant-supplied master résumé. Document authoring and rendering are outside Aptivi's scope. Mandatory narrative answers are reused verbatim from human-authored knowledge or held for human resolution.

Unknown posting dates are retained; failed discovery requests do not establish that vacancies are closed. See [Pipeline Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Pipeline.html).

### Bidirectional Job-Fit Evaluation

The model evaluates two distinct dimensions:

- **Suitability** (`1–10`): the applicant's compatibility with position requirements.
- **Desirability** (`0–10`): the position's compatibility with applicant-defined preferences.

The aggregate fit score is computed deterministically:

$$
S_{\mathrm{fit}} = w_s S_{\mathrm{suitability}} + w_d S_{\mathrm{desirability}}
$$

subject to

$$
w_s + w_d = 1, \qquad w_s, w_d \geq 0
$$

Weights are configured in `searches.yaml`. Individual assessments and the combined score are persisted. Failed model invocations remain retryable rather than being interpreted as low-fit evaluations.

### Application Execution

Workers claim vacancies transactionally and execute agent sessions against the configured browser environment. Provider-specific streams are translated into normalized events for monitoring, execution limits, cancellation and telemetry.

The execution layer separates application state from diagnostic events. Outcome classification distinguishes technical failures, ineligible vacancies, unresolved information, and workflows requiring human participation. Runtime-directory locking prevents concurrent independent application runs against the same runtime resources.

#### Execution Constraints

Agent execution is governed by independent temporal and computational constraints,
enforced programmatically rather than through agent instructions.

| Constraint | Default |
|---|---:|
| Absolute execution deadline | 600s |
| Inactivity timeout | 120s |
| Individual MCP invocation timeout | 90s |
| MCP tool-call budget | 120 |

Platform-specific, suspend-aware elapsed-time clocks account for system
suspension where supported. Independent watchdog monitoring prevents stalled
agent subprocesses and unresponsive MCP invocations from indefinitely blocking
application workers.

On macOS, idle system sleep may suspend ongoing execution even when computational
processes are active. To inhibit idle sleep during unattended application runs:

```bash
caffeinate -i aptivi apply
```

See [Execution Constraints](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html#execution-constraints)
for deadline enforcement, platform-specific clock selection and timeout
classification.

See [Architecture](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Architecture.html) for package responsibilities and execution boundaries, and [Execution and Diagnostics](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html) for outcome classification, retry policies and monitoring.

## Persistent Knowledge and Learning

Application workers share persistent operational memory and applicant knowledge. The human-maintained knowledge sources and generated memory views have distinct authority.

| Runtime artifact | Responsibility |
|---|---|
| `settings/profile.json` | Structured applicant facts and configuration; takes precedence over conflicting Markdown facts. |
| `learning/KNOWLEDGE.md` | Human-confirmed supplementary facts and preferences. |
| `learning/EXPERIENCE_ANSWERS.md` | Human-authored narrative question-answer pairs. |
| `learning/MEMORY.md` | Generated advisory lessons and account observations. |
| `learning/OPEN_ISSUES.md` | Generated backlog of unresolved issues. |
| `learning/SUCCESS_BOOK.md` | Generated index of successful, evaluable experiences and acquired lessons. |
| `db/memory.db` | Reflections, lessons, experience rewards, exposure and acquisition provenance, accounts, issues and rebuildable retrieval index. |

### Retrieval-Augmented Screening

> **Agents shall employ retrieval-augmented screening with verbatim answer reuse, rather than retrieval-augmented text generation.** *(they are not great at it)*
>
>The distinction is important: the LLM should identify the appropriate answer, not compose it.

Semantic matching is separated from narrative composition. Reference questions and their category/title context are encoded locally using the pretrained BERT-based `BAAI/bge-small-en-v1.5` model via FastEmbed and ONNX Runtime. Normalized 384-dimensional vectors are cached in SQLite and ranked by exact cosine similarity. Answer bodies are not embedded.

The agent retrieves candidate answers through a read-only screening MCP interface and is instructed to reuse compatible answers verbatim. Similarity does not establish suitability; unmatched mandatory narrative questions require human review. Verbatim entry remains an agent policy, not a deterministic browser-fill guarantee. Lexical fallback is available when neural inference is disabled or unavailable.

```bash
aptivi --agent-open-issues
aptivi --agent-resolve
```

Knowledge resolution is human-controlled: issue grouping, response authoring and closure are reviewed without LLM rewriting or automatic issue closure.

See [Persistent Knowledge](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html) and [Dense Semantic Retrieval](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Dense-Semantic-Retrieval.html).

### Reward-Based Experiential Learning

Operational lessons originate in structured agent reflections. Finalized
execution telemetry supplies deterministic binary rewards for evaluable
attempts; unresolved authorization, verification, eligibility, and uncertain
submission outcomes are not treated as failures. Acquisition provenance is
distinct from subsequent lesson exposure.

A context-conditioned Beta–Bernoulli estimator models success following
lesson exposure. Frequency-based selection, posterior-mean ranking, and
Thompson sampling are available within the existing prompt budget. Optional
context-normalized efficiency ranking considers duration, token expenditure,
and tool calls without treating missing measurements as zero.

The subsystem learns an external selection policy shared across execution
backends. It does not modify model parameters, replay raw execution logs,
or establish causal lesson effectiveness. No additional LLM inference is
required.

See [Reward-Based Experiential Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Experiential-Learning.html)
for the reward formulation, statistical assumptions, persistence semantics,
configuration, and limitations.

## Execution Telemetry

Execution measurements are persisted independently of vacancy and application state in `~/.aptivi/db/telemetry.db`.

| Measurement | Purpose |
|---|---|
| Outcome and reason | Distinguish application success, exclusions, failures and review requirements. |
| Execution duration and browser tool calls | Evaluate operational efficiency and interaction overhead. |
| Input, cached input and output tokens | Measure inference expenditure and cache utilization. |
| Git revision and agent configuration | Associate observations with a specific implementation and runtime configuration. |

Usage is normalized across agent backends; missing provider measurements are not treated as zero. The live terminal dashboard presents worker activity and aggregate outcomes. Historical data is available through SQLite views, including `run_usage` and `attempt_usage`.

See [Execution and Diagnostics](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html#execution-telemetry) for metric definitions, provenance, SQL examples and quota exhaustion behaviour.

## Optional Integrations

### Gmail

Optional read-only Gmail access provides scoped recruitment email delivery diagnostics. Application workers do not receive general mailbox correspondence, message bodies, verification codes or authentication links. A separate supervised correspondence mode is available. Required human verification remains manual.

See [Optional Integrations](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Integrations.html) for installation, authorization, configuration, and implementation details.

### Simplify Copilot

Aptivi-Laboratoire integrates the [Simplify Copilot](https://chromewebstore.google.com/detail/simplify-copilot-autofill/pbanhockgagggenencehbnadejlgchfc) browser extension as an optional autofill provider. The application agent handles remaining fields and application-specific questions.

#### Design rationale

General-purpose agents can perform specialized tasks, but their accuracy and efficiency do not necessarily match those of domain-specific systems. Delegating initial form completion reduces the agent's repetitive interactions and reserves contextual reasoning for tasks that require it.

#### Implementation

The initial integration used agent-driven visual detection and coordinate-based activation. Detection, enabled-state checks and activation were subsequently delegated to Python/Playwright through a dedicated MCP interface, improving observed execution reliability and reducing interaction overhead. Visual fallback remains available. Tool invocation is currently agent-driven; moving invocation into the deterministic execution pipeline is a future development direction.

## Configuration and CLI

Configuration is validated through strict nested schemas. Unknown schema fields and invalid types are rejected where the schema is closed; explicitly extensible mappings remain supported. Settings and persistent databases have separate canonical runtime locations.

| Runtime configuration | Purpose |
|---|---|
| `settings/profile.json` | Applicant information, factual constraints, credentials and instructions. |
| `settings/searches.yaml` | Vacancy sources, preferences, scoring weights, exclusion rules and discovery request budgets. |
| `settings/.env` | Model providers, application agents and runtime options. |

```bash
aptivi run --help
aptivi apply --help
aptivi status --help
aptivi dashboard
```

See [Configuration](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Configuration.html) and [CLI Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/CLI-Reference.html) for full configuration and command examples.


## Design Philosophy

Aptivi is developed around the principles of agent adaptability,
execution reliability, computational efficiency, and human–agent
interaction.

The selection of computational methods should be informed by the nature of the problem, execution reliability, computational cost, and empirical performance. Machine learning and agentic reasoning should be employed where uncertainty, contextual interpretation, or generalization warrants their use, rather than as substitutes for reliable programmatic execution.

> Everything that can be deterministic should be made deterministic. <br>
> *Capability does not establish suitability.*
>
> — mirabelleding

Autonomous systems should evolve through experience, reduce
repetitive human intervention, and accommodate individual
preferences without introducing unnecessary computational or
architectural complexity.

## Project Resources

| User and Operational Documentation | Engineering Documentation |
|---|---|
| [Configuration](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Configuration.html) | [Architecture](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Architecture.html) |
| [CLI Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/CLI-Reference.html) | [Pipeline Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Pipeline.html) |
| [Optional Integrations](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Integrations.html) | [Persistent Knowledge](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html) |
| [Security and Privacy](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html) | [Dense Semantic Retrieval](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Dense-Semantic-Retrieval.html) |
| | [Execution and Diagnostics](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html) |
| | [Reward-Based Experiential Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Experiential-Learning.html) |

## Attribution and License

The Aptivi-Laboratoire is maintained under MI77-LAB and derives from an
unreleased Codex-support branch of a fork of
[ApplyPilot](https://github.com/Pickle-Pixel/ApplyPilot).

Upstream attribution and development history are preserved in the
[historical release notes](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/CHANGELOG.html)
and Git history.

Licensed under the [GNU Affero General Public License v3.0](LICENSE).

---

AGPL-3.0 License © MI77-LAB