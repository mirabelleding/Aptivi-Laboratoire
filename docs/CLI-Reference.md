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

Each stage can execute independently:

```bash
aptivi acquire                     # Discover, reconcile and enrich vacancies
aptivi score                       # Evaluate eligible vacancies
aptivi apply                       # Execute eligible applications
```

The `pipe` command composes explicitly selected stages:

```bash
aptivi pipe acquire score
aptivi pipe acquire apply
aptivi pipe score apply
aptivi pipe acquire score apply
```

Select stages at most once, in `acquire score apply` order. Omitted stages
are not executed. Application execution requires an explicit `apply` stage
and consumes the persisted eligible queue, not only the vacancies acquired
or evaluated during the current invocation.

Acquisition options require `acquire`; application options require `apply`.
A dry run applies only to application execution. For example,
`aptivi pipe acquire score apply --dry-run` executes acquisition and scoring
normally, then operates browsers without intended final submission.

#### Discovery Providers

```bash
# Select a single discovery provider
aptivi acquire --source greenhouse

# Select multiple discovery providers
aptivi acquire --source greenhouse --source lever --source ashby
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
aptivi acquire --workers 4
aptivi pipe --concurrent acquire score
aptivi pipe -c acquire -w 4 score apply -w 2 --dry-run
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

Application execution options are also available through `pipe` when `apply` is selected; use `--apply-workers` instead of `--workers` for application concurrency.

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

These management and diagnostic options require standalone `apply` invocations.

```bash
aptivi apply --mark-applied URL                     # Record a manual submission
aptivi apply --mark-failed URL                      # Record a manual failure
aptivi apply --mark-failed URL --fail-reason REASON  # Record a failure with its reason
aptivi apply --reset-failed                         # Reset failed applications and attempt counts
aptivi apply --export-prompt --url URL              # Export a private diagnostic prompt
```

The prompt export writes the assembled application prompt with known credentials redacted and prints a command for manual debugging. The exported file still contains personal data and should remain private.

### Monitoring

```bash
aptivi status                   # Display pipeline statistics and score distributions
aptivi status --show-sources    # Include discovery source statistics
aptivi status --min-score 8     # Set the application readiness threshold
aptivi dashboard                # Open the HTML dashboard
```

Application readiness is based on vacancy eligibility and the configured fit threshold, not the existence of generated documents.
