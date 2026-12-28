import logging

from bs4 import BeautifulSoup

from aptivi.domain.acquire.discovery.smartextract.cleaning import clean_page_html
from aptivi.domain.acquire.discovery.smartextract.strategy import ask_llm
from aptivi.ml.llm.parsing import (
    extract_scraping_json as extract_json,
)
from aptivi.vacancies.employers import employer_name

log = logging.getLogger(__name__)


FULL_PAGE_SELECTOR_PROMPT = """You are a senior web scraping engineer. Below is the cleaned HTML of a job listings page.

Your task:
1. Find the repeating HTML elements that represent individual job listings
2. Generate CSS selectors to extract data from them

Return a JSON object:
- "job_card": CSS selector matching each job card (MUST match ALL cards on the page)
- "title": selector RELATIVE to the card for the job title
- "salary": selector relative to card for salary, or null
- "description": selector relative to card for description snippet, or null
- "location": selector relative to card for location, or null
- "employer": selector relative to card for the explicitly named hiring employer, or null
- "url": selector relative to card for the link (<a> tag) to the job detail page

Selector rules:
- SIMPLEST wins. A single attribute selector like [data-testid="job-card"] is better than a multi-level path like li > div > [data-testid="job-card"]. Do NOT add parent/ancestor selectors unless the target is ambiguous without them.
- For data-testid/data-id with DYNAMIC values (e.g. data-testid="card-123"), use prefix matching: [data-testid^="card-"]
- For data-testid with STATIC values (e.g. data-testid="job-card"), use exact: [data-testid="job-card"]
- Prefer semantic HTML: article, section, h2, h3 over div
- NEVER use hashed/generated classes: sc-*, css-*, random 5-8 char strings like "fJyWhK"
- Max 2 levels deep. One level is best.
- The "url" selector should target an <a> element (we extract its href attribute)
- If the page has NO job listings visible, return {{"error": "no job listings found"}}

Return ONLY valid JSON, no explanation, no markdown.

PAGE HTML:
{page_html}"""


def resolve_json_path_raw(data, path: str):
    """Navigate a JSON path and return whatever is there (including lists/dicts)."""

    if not path or not data:
        return None

    try:
        current = data

        for part in path.replace("[", ".[").split("."):
            if not part:
                continue

            if part.startswith("[") and part.endswith("]"):
                idx = int(part[1:-1])
                current = current[idx]

            else:
                current = current[part]

        return current

    except (KeyError, IndexError, TypeError):
        return None


def resolve_json_path(data, path: str):
    """Simple JSON path resolver with type coercion for display."""

    if not path or not data:
        return None

    try:
        current = data

        for part in path.replace("[", ".[").split("."):
            if not part:
                continue

            if part.startswith("[") and part.endswith("]"):
                idx = int(part[1:-1])
                current = current[idx]

            else:
                current = current[part]

        if isinstance(current, (str, int, float)):
            return (
                str(current)
                if not isinstance(current, str)
                else current
            )

        elif isinstance(current, dict):
            return current.get(
                "name",
                current.get(
                    "text",
                    str(current)[:100],
                ),
            )

        elif isinstance(current, list):
            if current and isinstance(current[0], dict):
                return ", ".join(
                    str(
                        item.get(
                            "name",
                            item.get("text", ""),
                        ),
                    )
                    for item in current[:3]
                )

            return ", ".join(str(x) for x in current[:3])

        return str(current) if current else None

    except (KeyError, IndexError, TypeError):
        return None


def execute_json_ld(intel: dict, plan: dict) -> list[dict]:
    """Extract jobs from JSON-LD JobPosting entries."""
    ext = plan["extraction"]
    jobs: list[dict] = []

    for entry in intel["json_ld"]:
        if (
            not isinstance(entry, dict)
            or entry.get("@type") != "JobPosting"
        ):
            continue
        job: dict = {}

        for field in [
            "title",
            "salary",
            "description",
            "location",
            "url",
            "employer",
        ]:
            path = ext.get(field)

            if not path or path == "null":
                job[field] = None
                continue
            job[field] = resolve_json_path(entry, path)
        job["employer"] = (
            employer_name(
                entry.get("hiringOrganization"),
            )
            or job.get("employer")
        )
        job["description_complete"] = bool(
            job.get("description")
            and ext.get("description") == "description"
        )
        if entry.get("directApply") is True:
            job["application_url"] = entry.get("url")

        jobs.append(job)

    return jobs


def execute_api_response(intel: dict, plan: dict) -> list[dict]:
    """Extract jobs from intercepted API response data."""
    ext = plan["extraction"]
    url_pattern = ext.get("url_pattern", "")

    target_data = None

    for resp in intel["api_responses"]:
        if url_pattern in resp.get("url", ""):
            target_data = resp.get("_raw_data")
            break

    if not target_data:
        log.warning(
            "Could not find stored API response matching: %s",
            url_pattern,
        )

        return []

    items_path = ext.get("items_path", "")
    items = resolve_json_path_raw(target_data, items_path)

    if not isinstance(items, list):
        log.warning(
            "items_path '%s' did not resolve to a list (got %s)",
            items_path,
            type(items).__name__,
        )

        return []

    jobs: list[dict] = []

    for item in items:
        if not isinstance(item, dict):
            continue
        job: dict = {}

        for field in [
            "title",
            "salary",
            "description",
            "location",
            "url",
            "employer",
        ]:
            path = ext.get(field)

            if not path or path == "null":
                job[field] = None
                continue
            job[field] = resolve_json_path(item, path)
        jobs.append(job)

    return jobs


def execute_css_selectors(intel: dict) -> tuple[dict, list[dict]]:
    """Phase 2: Send full cleaned page HTML to LLM for card detection + selector generation.
    Returns (selectors, jobs)."""
    full_html = intel.get("full_html", "")

    if not full_html:
        log.warning("No page HTML captured")

        return {}, []

    cleaned = clean_page_html(full_html)
    log.info(
        "Page HTML: %s -> %s chars",
        f"{len(full_html):,}",
        f"{len(cleaned):,}",
    )

    prompt = FULL_PAGE_SELECTOR_PROMPT.format(page_html=cleaned)

    try:
        raw, elapsed, meta = ask_llm(prompt)

    except Exception as e:
        log.error("LLM_ERROR in Phase 2: %s", e)

        return {}, []

    log.info(
        "Phase 2 LLM: %d chars, %.1fs",
        meta['response_chars'],
        elapsed,
    )

    try:
        selectors = extract_json(raw)

    except Exception as e:
        log.error(
            "PARSE_ERROR in Phase 2: %s | raw: %s",
            e,
            raw[:500],
        )

        return {}, []

    if "error" in selectors:
        log.warning("LLM: %s", selectors["error"])

        return selectors, []

    log.info("Selectors: %s", selectors)

    # Apply selectors to the ORIGINAL full_html
    soup = BeautifulSoup(full_html, "html.parser")
    card_sel = selectors.get("job_card", "NONE")

    try:
        cards = soup.select(card_sel)

    except Exception as e:
        log.error("Invalid card selector '%s': %s", card_sel, e)

        return selectors, []

    log.info(
        "Matched %d cards",
        len(cards),
    )

    jobs: list[dict] = []

    for card in cards:
        job: dict = {}

        for field in [
            "title",
            "salary",
            "description",
            "location",
            "url",
            "employer",
        ]:
            sel = selectors.get(field)

            if not sel or sel == "null":
                job[field] = None
                continue

            try:
                el = card.select_one(sel)

            except Exception:
                job[field] = None
                continue

            if el:
                job[field] = (
                    el.get("href")
                    if field == "url"
                    else el.get_text(strip=True)
                )

            else:
                job[field] = None
        jobs.append(job)

    return selectors, jobs
