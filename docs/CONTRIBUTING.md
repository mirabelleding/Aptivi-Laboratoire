# Contributing to the Laboratoire

Aptivi-Laboratoire is developed and maintained by MI77-LAB.

Contributions that improve correctness, execution reliability, computational efficiency, security and maintainability are welcome.

## Development Environment

Use Python 3.11 or newer, Git and [uv](https://docs.astral.sh/uv/).

The development environment uses an editable installation.

```bash
git clone https://github.com/mirabelleding/Aptivi-Laboratoire.git
cd Aptivi-Laboratoire

uv sync --locked --all-extras
uv run --no-sync playwright install --with-deps --only-shell chromium
uv run --no-sync aptivi --version
```

On platforms where Playwright's system dependencies are already available, installation with `--only-shell chromium` is sufficient.

JobSpy is optional for development. Refer to the [installation documentation](https://mirabelleding.github.io/Aptivi-Laboratoire/#installation) for dependency considerations.

The console entry point is `aptivi`.

When modifying dependency specifications, regenerate and include the lockfile:

```bash
uv lock
```

## Engineering Guidelines

Contributions should follow the project's [Design Principles](https://mirabelleding.github.io/Aptivi-Laboratoire/#design-principles)
and preserve its architectural separation of responsibilities.

- **Abstraction and composition** — Generalize recurring behaviour through reusable interfaces and composable components. Avoid introducing abstractions without a corresponding implementation requirement.
- **Deterministic execution** — Prefer programmatic methods for operations that can be reliably formulated and executed without agentic reasoning.
- **Computational efficiency** — Evaluate the computational cost, execution overhead and reliability of alternative implementations.
- **Architectural consistency** — Preserve established module responsibilities, dependency boundaries and public interfaces.
- **Data integrity** — Preserve persistent records, configuration compatibility and transactional guarantees. Document deliberate schema or interface migrations.
- **Observability** — Maintain meaningful diagnostics, structured execution outcomes and reproducible performance measurements.
- **Knowledge integrity** — Preserve the distinction between human-confirmed knowledge, authored responses and advisory agent observations.
- **Authorization and security** — Preserve applicant control, human-verification requirements and established security boundaries.

Use descriptive identifiers, appropriate type annotations and explicit interfaces. New dependencies should have a clear functional or computational justification.

Performance and reliability claims should be supported by reproducible measurements where applicable.

## Testing and Validation

Run the complete test suite:

```bash
uv run --no-sync pytest tests/ -v
```

Run targeted tests during development:

```bash
uv run --no-sync pytest tests/test_telemetry.py -v
uv run --no-sync pytest tests/test_config_diagnostics.py -v
```

Run static analysis:

```bash
uv run --no-sync ruff check aptivi/ tests/
```

The continuous integration workflow tests against Python 3.11, 3.12 and 3.13.

Behavioural changes should include corresponding regression tests. Tests should use synthetic data, temporary databases, controlled browser pages and mocked external services where appropriate.

Do not use live employer applications, personal accounts, applicant records or authentication credentials as test fixtures.

For changes involving concurrency, persistence or external integrations, consider failure recovery, partial execution, resource cleanup and unintended side effects.

## Project Organization

Refer to the engineering documentation for component responsibilities, execution boundaries and implementation details.

| Documentation | Scope |
|---|---|
| [Architecture](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Architecture.html) | Package organization, component responsibilities and orchestration layers |
| [Pipeline Reference](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Pipeline.html) | Vacancy acquisition, enrichment, scoring and application preparation |
| [Execution and Diagnostics](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html) | Scheduling, execution lifecycle, outcome classification and telemetry |
| [Persistent Knowledge](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html) | Knowledge authority, operational memory and human-controlled resolution |
| [Dense Semantic Retrieval](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Dense-Semantic-Retrieval.html) | Neural representations, similarity search and persistent vector indexing |
| [Optional Integrations](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Integrations.html) | External services and specialized execution mechanisms |
| [Configuration](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Configuration.html) | Configuration schemas, provider settings and runtime parameters |

Packaged configuration resources reside under `aptivi/config/resources/`. Changes to configuration should follow the existing validation schemas and include corresponding documentation updates.

## Contribution Workflow

1. Create a development branch from `main`.
2. Keep changes focused on a clearly defined responsibility.
3. Include regression tests and documentation updates where applicable.
4. Run the relevant tests and static analysis.
5. Submit a pull request describing the rationale, implementation, expected behavioural changes and validation performed.

For substantial architectural changes, describe the proposed design and its trade-offs before implementation.

Issues and pull requests may be submitted through the [Laboratoire repository](https://github.com/mirabelleding/Aptivi-Laboratoire).

## Security and Privacy

Read [Security and Privacy](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html) before modifying components that process applicant information, credentials, browser sessions, persistent knowledge or external service integrations.

Do not include personal information, authentication details, unredacted logs or private application artifacts in public issues, pull requests or test fixtures.

Report suspected vulnerabilities privately in accordance with the [security reporting guidelines](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html#security-reporting).

## License

By submitting a contribution, contributors agree to license their
contributions under the project's
[AGPL-3.0 License](https://github.com/mirabelleding/Aptivi-Laboratoire/blob/main/LICENSE).