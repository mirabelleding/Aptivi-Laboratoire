import re


def title_excluded(title: str | None, patterns: list[str]) -> bool:
    return any(
        re.search(rf"\b{re.escape(p)}\b", title or "", re.IGNORECASE)
        for p in patterns
        if p.strip()
    )
