from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class DiscoveryResult:
    source: str
    new: int = 0
    existing: int = 0
    errors: int = 0
    attempted: int = 0

    status: str = "ok"
    elapsed: float = 0.0
    detail: str = ""
    failed: int = 0
    partial: int = 0

    @classmethod
    def from_provider(cls, source, result, elapsed=0.0):
        result = result or {}
        new = int(
            result.get(
                "new",
                result.get("total_new", 0),
            ),
        )

        existing = int(
            result.get(
                "existing",
                result.get("total_existing", 0),
            ),
        )

        errors = int(
            result.get("errors", 0),
        )
        attempted = int(
            result.get(
                "attempted",
                result.get(
                    "queries",
                    result.get("total", 0),
                ),
            ),
        )

        failed = int(
            result.get("failed", 0),
        )

        if source == "smartextract":
            errors = int(
                result.get(
                    "errors",
                    attempted - result.get("passed", 0),
                ),
            )

            failed = int(
                result.get("failed", errors),
            )
        status = result.get("status", "ok")

        if (
            status == "skipped"
            or (attempted == 0 and not (new or existing or errors))
        ):
            status = "skipped"

        elif (
            status in {"failed", "error"}
            or (attempted and failed >= attempted)
        ):
            status = "failed"

        elif errors or status == "partial":
            # A partial response can contain no matching jobs yet still have successful requests.
            status = "partial"

        else:
            status = "ok"

        if status == "failed" and not failed:
            failed = attempted
        detail = (f"{result['deferred_queries']} query rounds deferred"
                  if result.get("deferred_queries") else "")

        return cls(
            source,
            new,
            existing,
            errors,
            attempted,
            status,
            elapsed,
            detail,
            failed,
            max(0, errors - failed),
        )

    def as_dict(self):
        return asdict(self)


def summarize(results):
    executed = [row for row in results if row.status != "skipped"]

    if not executed:
        status = "skipped"

    elif all(row.status == "failed" for row in executed):
        status = "failed"

    elif any(row.status != "ok" for row in executed):
        status = "partial"

    else:
        status = "ok"

    return {
        "status": status,
        "sources": [r.as_dict() for r in results],
        **{
            key: sum(getattr(r, key) for r in results)
            for key in (
                "new",
                "existing",
                "errors",
                "attempted",
                "failed",
                "partial",
            )
        },
    }
