import json
import logging
from urllib.parse import urlsplit

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from aptivi.automation.ai.llm.factory import get_client
from aptivi.automation.ai.llm.parsing import (
    extract_scraping_json as extract_json,
)
from aptivi.runtime.infrastructure.rate_limit import RateLimited, browser_budget

log = logging.getLogger(__name__)
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _structured_response(
    url,
    status,
    resource_type,
    content_type,
    body,
):
    """Return JSON containers only; URL spelling alone is not evidence of data."""
    from urllib.parse import urlsplit

    if not 200 <= status < 300:
        return None

    if resource_type in {
        "image",
        "font",
        "stylesheet",
        "script",
        "media",
    }:
        return None
    mime = content_type.split(";", 1)[0].strip().lower()

    if mime.startswith(("image/", "audio/", "video/", "font/")) or mime in {
        "text/html",
        "text/css",
        "application/javascript",
        "application/pdf",
        "application/octet-stream",
        "text/javascript",
    }:
        return None
    path = urlsplit(url).path.lower()

    if set(path.split("/")) & {"logo", "logos", "favicon", "favicons"}:
        return None

    if not ("json" in mime or resource_type in {"xhr", "fetch"} or
            "/api/" in path or "graphql" in path or (
                "algolia"
                in url.lower()
            )):
        return None

    try:
        data = json.loads(body)

    except (ValueError, TypeError):
        return None

    return data if isinstance(data, (dict, list)) and data else None


def _unique_structured(responses):
    """Deduplicate exact URL/payload pairs, preserving distinct pagination."""
    import hashlib
    seen = set()

    for response in responses:
        data = response.get("_raw_data")

        if not isinstance(data, (dict, list)) or not data:
            continue

        if not 200 <= response.get("status", 0) < 300:
            continue
        key = (
            response.get("url"),
            hashlib.sha256(
                json.dumps(data, sort_keys=True, ensure_ascii=False).encode(),
            ).digest(),
        )

        if key not in seen:
            seen.add(key)
            yield response


def collect_page_intelligence(
    url: str,
    headless: bool = True,
) -> dict:
    """Load a page with Playwright and collect every signal a scraping engineer
    would look at in DevTools. Returns a structured intelligence report."""
    intel: dict = {
        "url": url,
        "json_ld": [],
        "api_responses": [],
        "data_testids": [],
        "page_title": "",
        "dom_stats": {},
        "card_candidates": [],
    }

    captured_responses: list[dict] = []

    host = urlsplit(url).hostname
    budget = browser_budget(url)
    intel["rate_limited"] = False

    def on_response(response):
        ct = response.headers.get("content-type", "")
        rurl = response.url
        kind = response.request.resource_type

        if kind in {"image", "font", "stylesheet", "script", "media"}:
            return

        if response.status == 429:
            if urlsplit(rurl).hostname == host and kind in {
                "document",
                "xhr",
                "fetch",
            }:
                intel["rate_limited"] = True

            return

        if not 200 <= response.status < 300:
            return
        mime = ct.split(";", 1)[0].strip().lower()

        if mime.startswith(("image/", "audio/", "video/", "font/")) or mime in {
            "text/html",
            "text/css",
            "application/javascript",
            "application/pdf",
            "application/octet-stream",
            "text/javascript",
        }:
            return

        if not ("json" in mime or kind in {"xhr", "fetch"} or
                "/api/" in rurl or "algolia" in rurl or "graphql" in rurl):
            return

        try:
            body = response.text()
            data = _structured_response(
                rurl,
                response.status,
                kind,
                ct,
                body,
            )

            if data is not None:
                captured_responses.append({
                    "url": rurl,
                    "status": response.status,
                    "size": len(body),
                    "data": data,
                })

        except Exception:
            pass

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page(user_agent=UA)
        page.on("response", on_response)

        with budget.slot():
            response = page.goto(url, timeout=60000)

            if response and response.status == 429:
                budget.defer()
                browser.close()
                raise RateLimited(
                    f"{host}: main page returned HTTP 429",
                )

            try:
                page.wait_for_load_state("networkidle", timeout=15000)

            except PlaywrightTimeoutError:
                log.debug(
                    "%s: networkidle timed out; inspecting available content",
                    host,
                )

            finally:
                if intel["rate_limited"]:
                    budget.defer()

        intel["page_title"] = page.title()

        # 1. JSON-LD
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

        # 2. __NEXT_DATA__
        next_data = page.query_selector("script#__NEXT_DATA__")

        if next_data:
            try:
                intel["next_data"] = json.loads(
                    next_data.inner_text(),
                )

            except Exception:
                pass

        # 3. data-testid attributes
        intel["data_testids"] = page.evaluate("""
            () => {
                const els = document.querySelectorAll('[data-testid]');
                const results = [];
                els.forEach(el => {
                    results.push({
                        testid: el.getAttribute('data-testid'),
                        tag: el.tagName.toLowerCase(),
                        text: el.innerText?.slice(0, 80) || ''
                    });
                });
                return results.slice(0, 50);
            }
        """)

        # 4. DOM stats
        intel["dom_stats"] = page.evaluate("""
            () => {
                const body = document.body;
                return {
                    total_elements: body.querySelectorAll('*').length,
                    links: body.querySelectorAll('a[href]').length,
                    headings: body.querySelectorAll('h1,h2,h3,h4').length,
                    lists: body.querySelectorAll('ul,ol').length,
                    tables: body.querySelectorAll('table').length,
                    articles: body.querySelectorAll('article').length,
                    has_data_ids: body.querySelectorAll('[data-id]').length,
                };
            }
        """)

        # 5. Find repeating card-like elements
        intel["card_candidates"] = page.evaluate("""
            () => {
                const candidates = [];
                const allParents = document.querySelectorAll('*');

                for (const parent of allParents) {
                    const children = Array.from(parent.children);
                    if (children.length < 3) continue;

                    const tagCounts = {};
                    children.forEach(c => {
                        const key = c.tagName;
                        tagCounts[key] = (tagCounts[key] || 0) + 1;
                    });

                    const dominant = Object.entries(tagCounts).sort((a,b) => b[1]-a[1])[0];
                    if (!dominant || dominant[1] < 3) continue;

                    const repeatingChildren = children.filter(c => c.tagName === dominant[0]);
                    const withText = repeatingChildren.filter(c => c.innerText?.trim().length > 20);
                    if (withText.length < 3) continue;

                    const withLinks = withText.filter(c => c.querySelector('a[href]'));
                    const score = withLinks.length * 2 + withText.length;

                    const parentId = parent.id ? '#' + parent.id : '';
                    const parentClasses = Array.from(parent.classList).filter(c => c.length < 30).slice(0, 3).join('.');
                    const parentTag = parent.tagName.toLowerCase();
                    const parentSelector = parentTag + (parentId || (parentClasses ? '.' + parentClasses : ''));

                    const childTag = dominant[0].toLowerCase();
                    const sampleChild = withText[0];
                    const childClasses = Array.from(sampleChild.classList).filter(c => c.length < 30).slice(0, 3).join('.');
                    const childSelector = childTag + (childClasses ? '.' + childClasses : '');

                    const examples = withText.slice(0, 3).map(c => {
                        const clone = c.cloneNode(true);
                        clone.querySelectorAll('script,style,svg,noscript').forEach(el => el.remove());
                        const html = clone.outerHTML;
                        return html.length > 5000 ? html.slice(0, 5000) + '...' : html;
                    });

                    candidates.push({
                        parent_selector: parentSelector,
                        child_selector: childSelector,
                        child_tag: childTag,
                        total_children: repeatingChildren.length,
                        with_text: withText.length,
                        with_links: withLinks.length,
                        score: score,
                        examples: examples,
                    });
                }

                candidates.sort((a,b) => b.score - a.score);
                return candidates.slice(0, 3);
            }
        """)

        # Capture full rendered HTML
        intel["full_html"] = page.content()

        browser.close()

    # Process API responses
    for resp in captured_responses:
        summary: dict = {
            "url": resp["url"],
            "status": resp["status"],
            "size": resp["size"],
            "_raw_data": resp.get("data"),
        }
        data = resp.get("data")

        if data:
            if isinstance(data, list) and data:
                summary["type"] = f"array[{len(data)}]"

                if isinstance(data[0], dict):
                    summary["first_item_keys"] = list(data[0].keys())[:20]
                    summary["first_item_sample"] = {
                        k: str(v)[:100]
                        for k, v in list(data[0].items())[:8]
                    }

            elif isinstance(data, dict):
                summary["type"] = "object"
                summary["keys"] = list(data.keys())[:20]

                def _explore_nested(obj, path_prefix, depth=0):
                    if depth > 3 or not isinstance(obj, dict):
                        return

                    for key in list(obj.keys())[:15]:
                        val = obj[key]
                        path = (
                            f"{path_prefix}.{key}"
                            if path_prefix
                            else key
                        )

                        if (
                            isinstance(val, list)
                            and len(val) > 0
                            and isinstance(val[0], dict)
                        ):
                            info = {
                                "count": len(val),
                                "first_item_keys": list(val[0].keys())[:20],
                                "first_item_sample": {
                                    k: str(v)[:200]
                                    for k, v in list(val[0].items())[:8]
                                },
                            }

                            for subkey in list(val[0].keys())[:10]:
                                subval = val[0][subkey]

                                if (
                                    isinstance(subval, list)
                                    and len(subval) > 0
                                    and isinstance(subval[0], dict)
                                ):
                                    info[f"first_item.{subkey}"] = {
                                        "count": len(subval),
                                        "first_item_keys": list(
                                            subval[0].keys(),
                                        )[:15],
                                        "first_item_sample": {
                                            k: str(v)[:100]
                                            for k, v in list(
                                                subval[0].items(),
                                            )[:8]
                                        },
                                    }

                                elif isinstance(subval, dict):
                                    info[f"first_item.{subkey}"] = {
                                        "type": "object",
                                        "keys": list(subval.keys())[:15],
                                        "sample": {
                                            k: str(v)[:150]
                                            for k, v in list(
                                                subval.items(),
                                            )[:8]
                                        },
                                    }
                            summary[f"nested_{path}"] = info

                        elif isinstance(val, dict) and depth < 3:
                            _explore_nested(val, path, depth + 1)
                _explore_nested(data, "")
        intel["api_responses"].append(summary)

    intel["api_responses"] = list(
        _unique_structured(intel["api_responses"]),
    )

    return intel


JUDGE_PROMPT = """You are filtering intercepted API responses from a job listings website.
Decide if this API response contains actual job listing data (titles, companies, locations, etc).

API Response Summary:
  URL: {url}
  Status: {status}
  Size: {size} chars
  Type: {type}
  Keys/Fields: {fields}
  Sample: {sample}

Is this job listing data? Answer in under 10 words. Return ONLY valid JSON:
{{"relevant": true, "reason": "job objects with title/company"}}
or
{{"relevant": false, "reason": "auth endpoint"}}

No explanation, no markdown, no thinking."""


def judge_api_responses(api_responses: list[dict]) -> list[dict]:
    """Use the LLM to filter API responses, keeping only job-relevant ones."""

    api_responses = list(_unique_structured(api_responses))

    if not api_responses:
        return []

    client = get_client()
    relevant: list[dict] = []

    for resp in api_responses:
        fields = ""
        sample = ""
        resp_type = resp.get("type", "unknown")

        if "first_item_keys" in resp:
            fields = str(resp["first_item_keys"])
            sample = json.dumps(
                resp.get("first_item_sample", {}),
                indent=2,
            )[:500]

        elif "keys" in resp:
            fields = str(resp["keys"])

            for k, v in resp.items():
                if k.startswith("nested_"):
                    fields += f"\n  .{k.replace('nested_', '')}: {v.get('count', '?')} items, keys={v.get('first_item_keys', '?')}"
                    sample = json.dumps(
                        v.get("first_item_sample", {}),
                        indent=2,
                    )[:500]

        else:
            fields = "no structured data"

        prompt = JUDGE_PROMPT.format(
            url=resp.get("url", "?")[:200],
            status=resp.get("status", "?"),
            size=resp.get("size", "?"),
            type=resp_type,
            fields=fields,
            sample=sample or "n/a",
        )

        try:
            raw = client.ask(prompt, temperature=0.0, max_tokens=1024)
            verdict = extract_json(raw)
            is_relevant = verdict.get("relevant", False)
            reason = verdict.get("reason", "?")

            log.info(
                "Judge: %s -> %s (%s)",
                resp.get("url", "?")[:80],
                "KEEP" if is_relevant else "DROP",
                reason,
            )

            if is_relevant:
                relevant.append(resp)

        except Exception as e:
            log.warning(
                "Judge ERROR for %s: %s -- keeping",
                resp.get("url", "?")[:80],
                e,
            )
            relevant.append(resp)

    return relevant
