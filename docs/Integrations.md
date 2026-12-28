# Optional Integrations

## Gmail Integration (Optional)

Aptivi supports read-only Gmail access for authorized recruitment
portal registration workflows. A dedicated Gmail account is recommended
to isolate automated account registration from personal correspondence.

### Google OAuth Setup

1. Create a project in the [Google Cloud Console](https://console.cloud.google.com/).
2. Enable the Gmail API.
3. Configure the OAuth consent screen with an External audience
   and add your dedicated Gmail account as a test user.
4. Create an OAuth client ID of type **Desktop app**.
5. Configure the following OAuth scope:

   ```
   https://www.googleapis.com/auth/gmail.readonly
   ```

6. Download the OAuth client credentials and save them to:

   ```
   ~/.aptivi/gmail/credentials.json
   ```

Refer to the [official Gmail API quickstart](https://developers.google.com/workspace/gmail/api/quickstart/python)
for detailed Google Cloud configuration instructions.

### Configuration

Ensure Aptivi-Laboratoire is installed with the `gmail` extra.
See [Installation](https://mirabelleding.github.io/Aptivi-Laboratoire/#installation).

Configure the recruitment portal credentials in `profile.json`:

```json
"portal_credentials": {
  "email": "your-dedicated-account@gmail.com",
  "password": "your-portal-password"
}
```

The portal password is not your Gmail password. Your professional
contact email remains separately configured under `personal.email`.

### Authorization

Run the following command to initiate OAuth authorization:

```bash
python -m aptivi.domain.apply.integrations.gmail
```

Authorize the dedicated Gmail account in the browser.
The resulting OAuth token is stored locally at
`~/.aptivi/gmail/token.json`.

Enable the integration in `.env`:

```bash
APTIVI_GMAIL_ENABLED=true
```

> **Note:** OAuth refresh tokens issued while the Google Cloud
> application is in Testing mode expire after seven days.
> Reauthorization may be required.

### Recruitment email diagnostics

Run `aptivi check` to check the authorized mailbox. Both Codex and
Claude receive the scoped Gmail MCP integration when enabled.
The mailbox tool checks recent employer-related verification delivery
metadata only, not message bodies, codes, or authentication links.
Concurrent workers cannot acquire jobs for the same identified employer
while another application is in progress.

Applications requiring human verification are recorded for manual review.
Workers close their browser normally and continue processing eligible jobs;
no timed intervention window is required.

### Supervised correspondence

The same Gmail MCP module also supports a user-supervised correspondence
mode with read-only email search and message-body retrieval:

```bash
python -m aptivi.domain.apply.integrations.gmail_mcp --correspondence
```

Use this mode only with a supervised MCP client. Application workers retain
the default scoped tools and cannot select correspondence mode while their
application context is present. Existing `gmail_reader_mcp` configurations
remain compatible through a forwarding entry point.

### Security and Privacy

- Gmail access is restricted to read-only OAuth permissions.
- Use a dedicated mailbox rather than your personal email account.
- Never commit OAuth credentials or tokens to version control.
- Verification requiring direct human participation remains manual.


## Simplify Copilot Integration (Optional)

Aptivi-Laboratoire integrates the [Simplify Copilot](https://chromewebstore.google.com/detail/simplify-copilot-autofill/pbanhockgagggenencehbnadejlgchfc) browser extension as an optional autofill provider.

When enabled, Simplify Copilot performs initial form completion, while the application agent addresses outstanding fields, validation requirements, and application-specific questions.

### Configuration

Ensure Aptivi-Laboratoire is installed with the `simplify` extra.
See [Installation](https://mirabelleding.github.io/Aptivi-Laboratoire/#installation).

The required MCP dependency is also included in the `gmail` extra.

Install and configure the Simplify Copilot extension in the Chrome
profile used by Aptivi.

Enable the integration in `.env`:

```dotenv
APTIVI_SIMPLIFY_ENABLED=true
```

When disabled, Aptivi uses native agent-driven form completion
without requiring an external autofill extension.

*Defaults to `false`.*

### Design Rationale

General-purpose agents are capable of performing a wide range of tasks, but their execution accuracy and efficiency on specialized tasks do not necessarily match those of domain-specific systems.

In observed application runs, delegating initial form completion to Simplify Copilot reduced repetitive browser interactions and allowed the application agent to concentrate on tasks requiring contextual reasoning, interpretation, and decision-making.

### Implementation

The initial integration relied on agent-driven visual detection and activation through coordinate-based browser interactions, resulting in inconsistent execution and additional inference overhead.

Delegating control detection, availability checks, and activation to deterministic Python/Playwright automation through a dedicated MCP tool substantially improved execution reliability while reducing unnecessary browser snapshots and model invocations. Agent-driven visual interaction remains available as a fallback.

Future development may further **decouple tool invocation from agent reasoning** by integrating it directly into the deterministic execution pipeline.

### Design Principles

The ability of an agent to perform a task does not necessarily justify its use. The selection of computational methods should be informed by the nature of the problem, execution reliability, resource consumption, and empirical performance.

Machine learning and agentic reasoning should be employed where uncertainty, contextual interpretation, or generalization warrants their use, rather than as substitutes for reliable programmatic execution.

> Everything that can be deterministic should be made deterministic.  
> *Capability does not establish suitability.*
>
> — mirabelleding

## Module Path Migration

MCP launch commands now use `aptivi.domain.apply.integrations` rather than
`aptivi.automation.integrations`. Update any independently configured MCP
servers to use the new paths. Existing credentials, tokens, and runtime data
remain at their configured locations.
