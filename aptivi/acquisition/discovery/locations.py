import re

_ALIASES = {
    "canada": r"canada|canadian|toronto|ontario|vancouver|british columbia|montreal|montréal|quebec|québec|alberta|ottawa|calgary|waterloo|halifax|winnipeg|saskatchewan|manitoba|new brunswick|nova scotia|newfoundland|pei",
    "united states": (
        'united states(?: of america)?|u\\.?s\\.?a?\\.?|usa|new york|san '
        'francisco|seattle|california|austin|texas|boston|washington dc|chicago|los '
        'angeles|denver|atlanta|florida'
    ),
    "united kingdom": r"united kingdom|u\.?k\.?|great britain|england|scotland|wales|london",
    "australia": r"australia|sydney|melbourne",
    "india": r"india|bengaluru|bangalore|mumbai|hyderabad",
    "germany": r"germany|berlin|munich",
    "france": r"france|paris",
    "ireland": r"ireland|dublin",
    "mexico": r"mexico|méxico",
    "brazil": r"brazil|brasil",
    "netherlands": r"netherlands|amsterdam",
    "singapore": r"singapore",
    "europe": r"europe|emea|eu",
    "asia pacific": r"asia(?: pacific)?|apac",
    "latin america": r"latin america|latam",
}

_NORMAL = {
    "ca":"canada",
    "us":"united states",
    "usa":"united states",
    "uk":"united kingdom",
    "gb":"united kingdom",
}

_REMOTE = re.compile(
    r"\b(remote|distributed|work from home|wfh|worldwide|anywhere)\b",
    re.I,
)

_PHYSICAL = re.compile(
    r"\b(hybrid|on[ -]?site|in[ -]?office)\b",
    re.I,
)

_GLOBAL = re.compile(
    r"\b(worldwide|global(?:ly)?|anywhere|work from anywhere)\b",
    re.I,
)


def _match(text, pattern):
    return re.search(
        r"(?<!\w)(?:" + pattern + r")(?!\w)",
        text,
        re.I,
    ) is not None


def _literal(text, pattern):
    pattern = pattern.strip()

    return bool(pattern) and _match(
        text,
        re.escape(pattern),
    )


def is_fully_remote(location: str | None) -> bool:
    """Recognize explicit fully remote metadata, excluding hybrid/onsite roles."""

    return bool(
        (
            location
            and _REMOTE.search(location)
            and not _PHYSICAL.search(location)
        ),
    )


def location_matches(
    location: str | None,
    search: dict,
    *,
    require_location: bool | None = None,
    filter_physical: bool = True,
) -> bool:
    if require_location is None:
        require_location = search.get("ats_require_location", True)

    if not location or not location.strip():
        return not require_location
    accept = search.get("location_accept") or []
    reject = search.get("location_reject_non_remote") or []
    remote = is_fully_remote(location)

    if remote and not search.get("include_remote", True):
        return False

    if not remote:
        if not filter_physical:
            return True

        # Do not let 'Remote' satisfy an onsite/hybrid location constraint.
        physical = [p for p in accept if not _REMOTE.search(p)]

        return (
            not any(
                _literal(location, pattern)
                for pattern in reject
            )
            and (
                not accept
                or any(
                    _literal(location, pattern)
                    for pattern in physical
                )
            )
        )
    targets = {
        _NORMAL.get(
            c.casefold().strip(),
            c.casefold().strip(),
        )
        for c in search.get("ats_remote_countries", [])
    }

    if not targets:
        if not filter_physical:
            return True

        # Backward compatibility for users without an explicit country policy.
        return (
            not any(
                _literal(location, pattern)
                for pattern in reject
            )
            and (
                not accept
                or any(
                    _literal(location, pattern)
                    for pattern in accept
                )
            )
        )

    for target in targets:
        if _match(
            location,
            (
                r"(?:except|excluding|not\s+available\s+in|no)\s+(?:"
                + _ALIASES.get(
                    target,
                    re.escape(target),
                )
                + r")"
            ),
        ):
            return False

    # Explicit single-country restriction overrides broad remote labels.
    for country, pattern in _ALIASES.items():
        if (
            country not in targets
            and _match(
                location,
                (
                    r"(?:"
                    +pattern
                    +r")\s*[- ]?only|only\s+(?:in\s+)?(?:"
                    +pattern
                    +r")"
                ),
            )
        ):
            return False

    if any(
        _match(
            location,
            _ALIASES.get(
                target,
                re.escape(target),
            ),
        )
        for target in targets
    ):
        return True

    if _match(location, r"north america"):
        return bool(targets & {"canada", "united states", "mexico"})

    if any(
        _match(location, pattern)
        for country, pattern in _ALIASES.items()
        if country not in targets
    ):
        return False

    if _GLOBAL.search(location):
        return True

    # Unknown scope is excluded by default only when a country policy is enabled.
    return search.get("ats_allow_unscoped_remote", False)
