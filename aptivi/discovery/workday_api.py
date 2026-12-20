import json
import logging
import urllib.request

from aptivi.runtime.rate_limit import budget_for

log = logging.getLogger(__name__)


# -- Proxy -------------------------------------------------------------------

_opener = None


def setup_proxy(proxy_str: str | None) -> None:
    """Configure a global urllib opener with proxy support."""
    global _opener

    if not proxy_str:
        _opener = urllib.request.build_opener()

        return

    parts = proxy_str.split(":")

    if len(parts) == 4:
        host, port, user, passwd = parts
        proxy_url = f"http://{user}:{passwd}@{host}:{port}"

    elif len(parts) == 2:
        proxy_url = f"http://{parts[0]}:{parts[1]}"

    else:
        log.warning(
            "Proxy format not recognized: %s (expected host:port:user:pass or host:port)",
            proxy_str,
        )
        _opener = urllib.request.build_opener()

        return

    proxy_handler = urllib.request.ProxyHandler({
        "http": proxy_url,
        "https": proxy_url,
    })
    _opener = urllib.request.build_opener(proxy_handler)
    log.info("Proxy configured: %s:%s", parts[0], parts[1])


def _urlopen(req, timeout=30):
    """Pace Workday across all employer tenants, respecting server cooldowns."""
    opener = _opener.open if _opener else urllib.request.urlopen

    return budget_for("workday").call(
        lambda: opener(req, timeout=timeout),
    )


# -- Workday API -------------------------------------------------------------

def workday_search(
    employer: dict,
    search_text: str,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    """Search jobs via Workday CXS API. Returns JSON with total + jobPostings."""
    url = f"{employer['base_url']}/wday/cxs/{employer['tenant']}/{employer['site_id']}/jobs"
    payload = json.dumps({
        "appliedFacets": {},
        "limit": limit,
        "offset": offset,
        "searchText": search_text,
    }).encode()

    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Accept", "application/json")
    req.add_header(
        "User-Agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    )

    with _urlopen(req, timeout=30) as resp:
        return json.loads(
            resp.read(),
        )


def workday_detail(employer: dict, external_path: str) -> dict:
    """Fetch full job detail via Workday CXS API."""
    url = f"{employer['base_url']}/wday/cxs/{employer['tenant']}/{employer['site_id']}{external_path}"

    req = urllib.request.Request(url)
    req.add_header("Accept", "application/json")
    req.add_header(
        "User-Agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    )

    with _urlopen(req, timeout=30) as resp:
        return json.loads(
            resp.read(),
        )
