import json
import logging
import time

from aptivi.automation.ai.llm.factory import get_client
from aptivi.vacancies.enrichment.cleaning import (
    clean_description,
    extract_main_content,
)

log = logging.getLogger(__name__)


def collect_detail_intelligence(page) -> dict:
    """Collect signals from a detail page. Lighter than discovery -- no API interception."""
    intel: dict = {
        "json_ld": [],
        "page_title": "",
        "final_url": "",
    }

    intel["page_title"] = page.title()
    intel["final_url"] = page.url

    for el in page.query_selector_all(
        'script[type="application/ld+json"]',
    ):
        try:
            data = json.loads(
                el.inner_text(),
            )
            intel["json_ld"].append(data)

        except Exception:
            pass

    return intel


def extract_from_json_ld(intel: dict) -> dict | None:
    """Extract description and apply URL from JSON-LD JobPosting.
    Returns {"full_description": str, "application_url": str|None} or None."""

    def find_job_posting(data):
        if isinstance(data, dict):
            if data.get("@type") == "JobPosting":
                return data

            if "@graph" in data and isinstance(data["@graph"], list):
                for item in data["@graph"]:
                    result = find_job_posting(item)

                    if result:
                        return result

        elif isinstance(data, list):
            for item in data:
                result = find_job_posting(item)

                if result:
                    return result

        return None

    for ld in intel.get("json_ld", []):
        posting = find_job_posting(ld)

        if not posting:
            continue

        desc = posting.get("description", "")

        if not desc:
            continue

        desc_clean = clean_description(desc)

        if len(desc_clean) < 50:
            continue

        apply_url = None

        if posting.get("directApply"):
            apply_url = posting.get("url")

        if not apply_url:
            contact = posting.get("applicationContact")

            if isinstance(contact, dict):
                apply_url = contact.get("url")

        if not apply_url:
            apply_url = posting.get("url")

        return {
            "full_description": desc_clean,
            "application_url": apply_url,
        }

    return None


APPLY_SELECTORS = [
    'a[href*="apply"]',
    'a[data-testid*="apply"]',
    'a[class*="apply"]',
    'a[aria-label*="pply"]',
    'button[data-testid*="apply"]',
    'a#apply_button',
    '.postings-btn-wrapper a',
    'a.ashby-job-posting-apply-button',
    '#grnhse_app a[href*="apply"]',
    'a[data-qa="btn-apply"]',
    'a[class*="btn-apply"]',
    'a[class*="apply-btn"]',
    'a[class*="apply-button"]',
]


DESCRIPTION_SELECTORS = [
    '#job-description',
    '#job_description',
    '#jobDescriptionText',
    '.job-description',
    '.job_description',
    '[class*="job-description"]',
    '[class*="jobDescription"]',
    '[data-testid*="description"]',
    '[data-testid="job-description"]',
    '.posting-page .posting-categories + div',
    '#content .posting-page',
    '#app_body .content',
    '#grnhse_app .content',
    '.ashby-job-posting-description',
    '[class*="posting-description"]',
    '[class*="job-detail"]',
    '[class*="jobDetail"]',
    '[class*="job-content"]',
    '[class*="job-body"]',
    '[role="main"] article',
    'main article',
    'article[class*="job"]',
    '.job-posting-content',
]


def extract_apply_url_deterministic(page) -> str | None:
    """Try known CSS patterns for apply buttons/links."""

    for sel in APPLY_SELECTORS:
        try:
            el = page.query_selector(sel)

            if el:
                href = el.get_attribute("href")

                if href and href != "#":
                    return href
                tag = el.evaluate("el => el.tagName.toLowerCase()")

                if tag == "button":
                    parent_href = el.evaluate(
                        "el => el.parentElement?.querySelector('a')?.href || null",
                    )

                    if parent_href:
                        return parent_href

                    return page.url

        except Exception:
            continue

    try:
        links = page.query_selector_all("a")

        for link in links:
            text = link.inner_text().strip().lower()

            if "apply" in text and len(text) < 50:
                href = link.get_attribute("href")

                if href and href != "#" and "javascript:" not in href:
                    return href

    except Exception:
        pass

    return None


def extract_description_deterministic(page) -> str | None:
    """Try known CSS patterns for the job description block."""

    for sel in DESCRIPTION_SELECTORS:
        try:
            el = page.query_selector(sel)

            if el:
                text = el.inner_text().strip()

                if len(text) >= 100:
                    return clean_description(text)

        except Exception:
            continue

    return None


DETAIL_EXTRACT_PROMPT = """You are extracting job details from a single job posting page.

PAGE URL: {url}
PAGE TITLE: {title}

Find TWO things in the HTML below:
1. The full job description text (responsibilities, requirements, etc.)
2. The URL of the "Apply" button/link

Rules:
- For description: extract the FULL text. Include all sections (About, Responsibilities, Requirements, etc.)
- For apply URL: find the href of the link/button that starts the application process
- If you cannot find one, set it to null

Return ONLY valid JSON:
{{"full_description": "the complete job description text here", "application_url": "https://..." or null}}

No explanation, no markdown. Keep reasoning under 20 words.

HTML:
{content}"""


def extract_with_llm(page, url: str) -> dict:
    """Send focused HTML to LLM for extraction. Fallback tier."""
    content = extract_main_content(page)

    if not content:
        return {
            "full_description": None,
            "application_url": None,
        }

    title = ""

    try:
        title = page.title()

    except Exception:
        pass

    prompt = DETAIL_EXTRACT_PROMPT.format(
        url=url,
        title=title,
        content=content[:30000],
    )

    try:
        client = get_client()
        t0 = time.time()
        raw = client.ask(prompt, temperature=0.0, max_tokens=4096)
        elapsed = time.time() - t0

        log.info(
            "LLM: %d chars in, %.1fs",
            len(prompt),
            elapsed,
        )

        from aptivi.automation.ai.llm.parsing import (
            extract_scraping_json as extract_json,
        )
        result = extract_json(raw)
        desc = result.get("full_description")
        apply_url = result.get("application_url")

        if desc:
            desc = clean_description(desc)

        return {
            "full_description": desc,
            "application_url": apply_url,
        }

    except Exception as e:
        log.error("LLM ERROR: %s", e)

        return {
            "full_description": None,
            "application_url": None,
        }
