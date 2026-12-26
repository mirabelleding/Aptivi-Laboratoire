# Security and Privacy

Aptivi-Laboratoire processes personal information and operates an authenticated
browser on the applicant's behalf. Use it only for applications you are authorized
to submit, with truthful applicant information and the account owner's consent.
A dedicated operating-system account or isolated environment, dedicated Chrome
profile and separate recruitment mailbox are strongly recommended.

## Local data and permissions

The default data directory is `~/.aptivi/`. If `APTIVI_DIR` is set, use a
**dedicated, private application directory**, not a shared directory, a home
folder or a repository root. On POSIX systems, application-managed directories
created or initialized by the application are restricted to mode `0700`.
Sensitive configuration files written by the initialization wizard, OAuth token
files, generated diagnostic prompts, MCP configuration files and application
logs are written with mode `0600`. Review images are restricted before archival.
The directory restriction also protects files produced by browsers and other
components that do not use the private-file helpers.

These permissions are not encryption and do not protect data from the same OS
user, privileged processes, backups, or the services receiving the data. On
Windows, use appropriate per-user directory ACLs; POSIX mode bits are not an
equivalent Windows access-control mechanism. Existing files and nested artifacts
are not recursively rewritten; review their permissions and remove or restrict
old exports, logs, credentials and browser copies. Do not place sensitive data in
version control or shared/cloud-synchronized directories.

| Artifact | Sensitive contents |
|---|---|
| `settings/profile.json`, `settings/.env` | Applicant facts, portal credentials, provider credentials |
| `settings/resume.*`, legacy `tailored_resumes/` and `cover_letters/` | Personal application documents |
| `gmail/` | OAuth client credentials and refresh/access tokens |
| `chrome-workers/`, `apply-workers/` | Browser sessions, cookies, working documents and agent artifacts |
| `logs/`, `reviews/` | Agent messages, diagnostic prompts, page screenshots and application details |
| `learning/`, `db/` | Applicant knowledge, account observations, vacancy and execution history |

## Diagnostic Exports and Logs

`aptivi apply --export-prompt --url URL` exports a diagnostic prompt with
portal passwords omitted and known configured credentials redacted.
Applicant information, application instructions and document paths
may remain.

Application worker logs redact exact known secrets, including common
JSON-escaped representations. Redaction is best-effort and does not
constitute comprehensive PII filtering.

Browser logs, screenshots, agent-provider transcripts and third-party
artifacts are not subject to comprehensive redaction. Review all
diagnostic artifacts before disclosure.

## Agent Execution and Trust Boundaries

Claude Code and Codex launchers operate with broad execution permissions.
Prompt-level constraints do not constitute a technical sandbox.
The current implementation does not guarantee filesystem, network
or subprocess isolation.

External content and persistent memory entries represent potential
prompt-injection surfaces. Execution in an isolated, least-privilege
environment is recommended.

The application agent, preparation LLM provider, Simplify Copilot
and employer portals constitute external trust boundaries and are
subject to their respective privacy and data-retention policies.

## Authorization and Human Participation

CAPTCHA, identity verification and other interactions requiring
direct human participation must be resolved by the applicant.
Access controls must not be circumvented, including through the
optional inherited CapSolver integration.

Gmail integration uses read-only OAuth authorization. Application
workers receive scoped delivery diagnostics rather than unrestricted
mailbox access. Supervised correspondence operates as a separate mode.

Dry-run execution prevents intended final submission but does not
preclude external side effects, including account registration and
persisted form state. Uncertain submission states require review
before retrying.

## Security Reporting

Report suspected security vulnerabilities privately to the maintainer.

Reports should include a minimal reproduction using synthetic or
appropriately anonymized data. Credentials, applicant information,
and sensitive diagnostic artifacts must not be disclosed publicly.