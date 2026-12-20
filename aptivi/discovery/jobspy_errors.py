from __future__ import annotations

import logging
import re
from contextlib import contextmanager


class _ProviderErrors(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.failed = False
        self.limited = False

    def emit(self, record):
        name = record.name.casefold()

        if not (name == "jobspy" or name.startswith(
            ("jobspy.", "jobspy:", "jobspy "),
        )):
            return
        limited = bool(
            re.search(
                r"\b429\b|too many requests|rate.limit",
                record.getMessage(),
                re.I,
            ),
        )
        self.failed |= limited or record.levelno >= logging.ERROR
        self.limited |= limited


@contextmanager
def capture_provider_errors():
    """JobSpy searches run serially, one provider per invocation.

    Attach to the namespace and existing legacy non-propagating loggers.
    New standard child loggers propagate to the namespace/root.
    """
    handler = _ProviderErrors()
    targets = {logging.getLogger(), logging.getLogger("jobspy")}

    for name, logger in list(
        logging.Logger.manager.loggerDict.items(),
    ):
        if (
            isinstance(logger, logging.Logger)
            and name.casefold().startswith("jobspy")
        ):
            targets.add(logger)

    for logger in targets:
        logger.addHandler(handler)

    try:
        yield handler

    finally:
        for logger in targets:
            logger.removeHandler(handler)
