import json
import logging
import urllib.request

from aptivi.runtime.network import build_proxy_opener
from aptivi.runtime.rate_limit import budget_for

log = logging.getLogger(__name__)


def _urlopen(req, timeout=30, *, opener=None):
    """Pace Workday across all employer tenants, respecting server cooldowns."""
    open_request = (opener or build_proxy_opener(None)).open

    return budget_for("workday").call(
        lambda: open_request(req, timeout=timeout),
    )


# -- Workday API -------------------------------------------------------------

def workday_search(
    employer: dict,
    search_text: str,
    limit: int = 20,
    offset: int = 0,
    *,
    opener=None,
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

    with _urlopen(req, timeout=30, opener=opener) as resp:
        return json.loads(
            resp.read(),
        )


def workday_detail(employer: dict, external_path: str, *, opener=None) -> dict:
    """Fetch full job detail via Workday CXS API."""
    url = f"{employer['base_url']}/wday/cxs/{employer['tenant']}/{employer['site_id']}{external_path}"

    req = urllib.request.Request(url)
    req.add_header("Accept", "application/json")
    req.add_header(
        "User-Agent",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    )

    with _urlopen(req, timeout=30, opener=opener) as resp:
        return json.loads(
            resp.read(),
        )
