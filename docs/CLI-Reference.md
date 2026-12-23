# CLI Reference
The `aptivi` command exposes the following CLI operations.

### General

```bash
aptivi --version                # Display the installed version
aptivi init                     # Initialize configuration
aptivi doctor                   # Validate environment and configuration
aptivi doctor --check-boards    # Check public ATS employer boards
```

### Pipeline

#### Stage Selection

```bash
aptivi run                         # Execute all preparation stages
aptivi run acquire score   # Execute selected stages
aptivi run --dry-run               # Preview stages without database or provider access
```

Available preparation stages: `acquire`, `score`.
Acquisition encompasses discovery, conditional enrichment and deduplication.
The former `discover` and `enrich` stage names are no longer accepted.

#### Discovery Providers

```bash
# Select a single discovery provider
aptivi run acquire --source greenhouse

# Select multiple discovery providers
aptivi run acquire --source greenhouse --source lever --source ashby
```

Available discovery sources: `jobspy`, `workday`, `greenhouse`,
`lever`, `ashby`, `smartextract`.

Without `--source`, the default discovery sequence is used.
Disabled ATS providers remain skipped.

The discovery summary reports new and existing records, errors,
attempts, elapsed time, and execution status (`ok`, `partial`,
`failed`, or `skipped`). A partial result indicates that some
discovery operations failed while others succeeded.

#### Execution and Concurrency

```bash
aptivi run --workers 4   # Shared worker count, subject to discovery cap
aptivi run --stream      # Execute stages concurrently

# Configure discovery and enrichment concurrency independently
aptivi run acquire score \
    --discovery-workers 2 \
    --enrichment-workers 4
```

### Application Execution

```bash
aptivi apply                    # Execute eligible applications
aptivi apply --limit 10         # Limit the number of application attempts
aptivi apply --workers 3        # Set browser worker concurrency
aptivi apply --min-score 8      # Set the minimum fit score
aptivi apply --agent auto       # Automatically resolve the agent backend
aptivi apply --agent codex      # Select Codex
aptivi apply --agent claude     # Select Claude Code
aptivi apply --model MODEL      # Override the agent model
aptivi apply --dry-run          # Execute without final submission
aptivi apply --continuous       # Poll continuously for eligible vacancies
aptivi apply --headless         # Run browsers in headless mode
aptivi apply --show-log         # Enable terminal logging
aptivi apply --save-page        # Archive the final application review page
aptivi apply --url URL          # Target a specific vacancy
```

Options can be combined:

```bash
aptivi apply \
    --limit 10 \
    --workers 2 \
    --min-score 7 \
    --agent codex \
    --model MODEL \
    --save-page
```

Without `--limit`, application attempts are unlimited. Batch execution terminates when the application queue is exhausted; `--continuous` polls for newly available jobs.

Terminal logging is disabled by default. Detailed execution logs remain available under `~/.aptivi/logs/`.
Diagnostic exports, logs and review screenshots may contain personal data.
See [Security and Privacy](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Security.html) before sharing these artifacts.

### Agent Learning

```bash
aptivi --agent-open-issues      # Display unresolved agent issues
aptivi --agent-resolve          # Resolve applicant knowledge gaps interactively
```

The pipeline status includes the number of unresolved agent issues.

Learning data is shared across workers and retained between execution sessions. See [Shared Agent Learning](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Persistent-Knowledge.html).

See [Execution and Diagnostics](https://mirabelleding.github.io/Aptivi-Laboratoire/docs/Execution.html#execution-diagnostics) for logs, locks and account context.

### Application Management

```bash
aptivi apply --mark-applied URL                     # Record a manual submission
aptivi apply --mark-failed URL                      # Record a manual failure
aptivi apply --mark-failed URL --fail-reason REASON  # Record a failure with its reason
aptivi apply --reset-failed                         # Reset failed applications and attempt counts
aptivi apply --gen --url URL                        # Export a private diagnostic prompt
```

### Monitoring

```bash
aptivi status                   # Display pipeline statistics and score distributions
aptivi status --show-sources    # Include discovery source statistics
aptivi status --min-score 8     # Set the application readiness threshold
aptivi dashboard                # Open the HTML dashboard
```

Application readiness is based on vacancy eligibility and the configured fit threshold, not the existence of generated documents.
