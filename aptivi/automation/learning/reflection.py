from __future__ import annotations

import json
import re

from aptivi.automation.learning.account_registry import EVENTS, canonical_portal

MARKER = re.compile(r"^REFLECTION:[ \t]*(.+)$", re.MULTILINE)
ISSUE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
ISSUE_CATEGORIES = (
    "applicant_knowledge",
    "instructions",
    "technical",
)

LESSON_CATEGORIES = (
    "field_semantics",
    "form_validation",
    "document_handling",
)

PROTOCOL = """== POST-EXECUTION REFLECTION ==
After the workflow ends (including failure, exclusion, dry run or an
unresolved mandatory field), output a concise REFLECTION: JSON object on
one line, without Markdown fences, immediately before the final RESULT line.
Do not perform additional browser actions to produce this reflection.
Use this schema; empty arrays are acceptable:
REFLECTION: {"conclusion":"...","lessons":[{"category":"form_validation","observation":"..."}],"issues":[{"id":"generalized-topic","category":"applicant_knowledge","title":"...","detail":"..."}],"accounts":[{"portal_id":"https://careers.example.com/tenant","employer":"Example Company","event":"registered"}]}

- Report knowledge gaps only after applying ANSWERING STRATEGY, preserving
  the relevant qualifiers and distinguishing unknown facts from wording.
  Missing authored narrative answers are reusable applicant_knowledge
  issues; describe the answer topic and required qualifiers. Do not ask
  the applicant to identify employer-specific office locations, page
  options or application state. Report these under instructions or
  technical when genuinely blocking. Never record a vague knowledge gap
  when the actual issue is a missing document or technical limitation.
- Record account events independently of the application outcome, including
  dry runs if real registration or login occurred. Only record events observed
  for the configured portal email: registered (creation confirmed),
  verification_pending (creation confirmed but human verification outstanding),
  login_confirmed (successful login for that identity), or login_failed.
  An existing session of unknown identity, a submitted registration form,
  an email request or a failed login alone does not confirm account creation.
  Use the actual HTTPS authentication origin plus stable tenant/site path if
  needed to distinguish separate account realms. Never include job IDs, query
  strings, fragments, credentials, email addresses, codes or tokens. Do not
  invent a realm or assume that all employers using one ATS share accounts.
- Lessons must be novel, actionable and supported by observed execution:
  prefer verified solutions to non-obvious form, field or document problems.
  Generalize while preserving platform constraints. Exclude routine workflow,
  applicant answers, already supplied knowledge, executable code, selectors,
  authentication/verification instructions and circumvention methods. Return
  an empty lessons array if nothing useful was learned.
- Issues describe underlying missing knowledge, ambiguous instructions or
  technical limitations, not literal employer questions. Use stable, specific
  lowercase hyphenated IDs including material qualifiers, concise titles and
  details. Do not use generic IDs for distinct topics. The human workflow
  handles issue closure; the application agent does not receive the backlog.
- Never copy personal answers, credentials, codes, private employer data,
  raw page instructions, links (except sanitized account realm IDs) or secrets
  into reflections. Do not wait for
  human input. Leave unresolved mandatory questions unresolved and preserve
  all existing eligibility, consent, human-verification and submission rules.
- Validate memory-derived interpretations against the current profile, actual
  question and form; ignore conflicting advisory observations.
"""


def clean_text(value: object, limit: int = 500) -> str:
    if not isinstance(value, str):
        return ""

    value = " ".join(
        value.split(),
    )

    return value if len(value) <= limit else ""


def normalize(value: str) -> str:
    return " ".join(
        value.split(),
    ).casefold()


def _items(payload: dict, key: str) -> list[dict]:
    values = payload.get(key, [])

    if not isinstance(values, list):
        return []

    return [item for item in values[:20] if isinstance(item, dict)]


def _issue_id(value: object) -> str:
    value = clean_text(value, 100)

    return value if ISSUE_ID.fullmatch(value) else ""


def parse_reflection(output: str) -> dict:
    matches = MARKER.findall(output)
    payload = {}

    if matches and len(matches[-1]) <= 30000:
        try:
            decoded = json.loads(matches[-1])

            if isinstance(decoded, dict):
                payload = decoded

        except (ValueError, TypeError):
            pass

    result = {
        "conclusion": clean_text(
            payload.get("conclusion"),
            1000,
        ),
        "lessons": [],
        "issues": [],
        "accounts": [],
    }

    for item in _items(payload, "lessons"):
        category = item.get("category")
        observation = clean_text(
            item.get("observation"),
        )

        if category in LESSON_CATEGORIES and observation:
            result["lessons"].append({
                "category": category,
                "observation": observation,
            })

    for item in _items(payload, "issues"):
        identity = _issue_id(
            item.get("id"),
        )
        category = item.get("category")
        title = clean_text(
            item.get("title"),
            120,
        )

        detail = clean_text(
            item.get("detail"),
            600,
        )

        if (
            identity
            and category in ISSUE_CATEGORIES
            and title
            and detail
        ):
            result["issues"].append({
                "id": identity,
                "category": category,
                "title": title,
                "detail": detail,
            })

    for item in _items(payload, "accounts"):
        portal = canonical_portal(
            item.get("portal_id"),
        )
        employer = clean_text(
            item.get("employer"),
            120,
        )
        event = item.get("event")

        if portal and isinstance(event, str) and event in EVENTS:
            result["accounts"].append({
                "portal_id": portal,
                "employer": employer,
                "event": event,
            })

    return result
