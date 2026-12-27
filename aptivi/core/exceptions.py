class ConfigError(ValueError):
    pass


class ChromeStartupError(RuntimeError):
    pass


class ApplicationLockError(RuntimeError):
    """Another application run holds the lock for this runtime directory."""


class ExecutionTimeoutError(TimeoutError):
    """Agent execution, inactivity or a tool invocation exceeded its time limit."""


class MailboxAuthorizationError(RuntimeError):
    """The configured mailbox requires authorization or reauthorization."""


class MailboxMismatchError(RuntimeError):
    """The authorized mailbox differs from the configured mailbox."""


class KnowledgeSourceChanged(RuntimeError):  # StaleSourceError
    """The authoritative knowledge source changed during retrieval."""


class RateLimited(RuntimeError):
    """Rate limiting prevents further requests to this provider during the run."""


class JobReconciliationError(RuntimeError):
    """Job records could not be reconciled."""


class TokenExhaustedError(RuntimeError):
    """Application agent token budget is exhausted."""