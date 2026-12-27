from __future__ import annotations

import json
import re
import time
from email.utils import getaddresses

from aptivi.vacancies.employers import (
    ATS_DOMAINS,
    domain_matches,
    resolve_employer_scope,
)

_VERIFICATION = re.compile(
    r"""
    \b
    (?:
        verif(?:y|ication)
        | confirm(?:ation)?
        | security\ code
        | one.time\ code
        | passcode
    )
    \b
    """,
    re.IGNORECASE | re.VERBOSE,
)

def build_mail_context(job: dict) -> str:
    """
    Scope the MCP subprocess to the current application without accepting
    agent-supplied search parameters.
    """
    scope = resolve_employer_scope(
        job.get("url"),
        job.get("application_url"),
        job.get("site"),
    )

    return (
        json.dumps(
            {
                "scope": scope,
                "started_at": time.time(),
            }
        )
        if scope
        else ""
    )


def _tenant_matches(value: str, tenant: str) -> bool:
    # Compare words or consecutive words, allowing spaces in board names.
    words = re.findall(
        r"[a-z0-9]+",
        value.casefold(),
    )

    target = "".join(
        re.findall(
            r"[a-z0-9]+",
            tenant.casefold(),
        ),
    )

    if len(target) < 3:
        return target in words

    return any(
        "".join(words[i:j]) == target
        for i in range(
            len(words),
        )
        for j in range(
            i + 1,
            min(
                i + 5,
                len(words) + 1,
            ),
        )
    )


def classify_metadata(
    message: dict,
    scope: dict,
    mailbox: str,
    started_at: float,
    now: float,
) -> str:
    try:
        received = int(message["internalDate"]) / 1000

    except (KeyError, ValueError, TypeError):
        return "ignored"

    if not started_at <= received <= now or now - received > 600:
        return "ignored"

    if {"SENT", "TRASH", "DRAFT"} & set(
        message.get("labelIds", []),
    ):
        return "ignored"

    headers = {
        h["name"].casefold(): h["value"]
        for h in message.get(
            "payload",
            {},
        ).get("headers", [])
    }
    subject = headers.get("subject", "")

    if not _VERIFICATION.search(subject):
        return "ignored"

    recipients = getaddresses([
        headers.get("to", ""),
        headers.get("delivered-to", ""),
    ])

    if mailbox.casefold() not in {
        address.casefold()
        for _, address in recipients
    }:
        return "ignored"

    senders = getaddresses([headers.get("from", "")])

    if len(senders) != 1 or "@" not in senders[0][1]:
        return "ignored"

    display, address = senders[0]
    sender_host = address.rsplit("@", 1)[1].casefold()

    if scope["provider"] == "direct":
        return (
            "match"
            if domain_matches(scope["host"], sender_host)
            else "ignored"
        )

    tenant = scope["tenant"]
    provider_sender = any(
        domain_matches(sender_host, d)
        for d in ATS_DOMAINS.get(scope["provider"], ())
    )
    tenant_sender = _tenant_matches(sender_host, tenant)

    if (
        tenant_sender
        or (
            provider_sender and _tenant_matches(
                f"{display} {subject}",
                tenant,
            )
        )
    ):
        return "match"

    if provider_sender:
        return "ambiguous"

    return "ignored"


def scan_mailbox(
    service,
    scope: dict,
    mailbox: str,
    started_at: float,
    *,
    now: float | None = None,
) -> dict:
    now = time.time() if now is None else now

    if not 0 <= now - started_at <= 600:
        return {
            "status": "email_delivery_timeout",
            "matching_messages": 0,
        }
    messages = service.users().messages()
    query = (
        f"after:{int(started_at)} "
        "{"
        "subject:verify "
        "subject:verification "
        "subject:confirm "
        "subject:confirmation "
        "subject:code"
        "} -in:trash"
    )

    result = (
        messages
        .list(
            userId="me",
            q=query,
            includeSpamTrash=True,
            maxResults=50,
        )
        .execute()
    )
    matched = ambiguous = 0

    for item in result.get("messages", []):
        message = messages.get(
            userId="me",
            id=item["id"],
            format="metadata",
            metadataHeaders=["From", "To", "Delivered-To", "Subject"],
        ).execute()

        classification = classify_metadata(
            message,
            scope,
            mailbox,
            started_at,
            now,
        )
        matched += classification == "match"
        ambiguous += classification == "ambiguous"

    if matched > 1 or ambiguous or result.get("nextPageToken"):
        return {
            "status": "ambiguous_verification",
            "matching_messages": matched,
        }

    return {
        "status": "received" if matched else "pending",
        "matching_messages": matched,
    }


def poll_mailbox(
    service,
    scope: dict,
    mailbox: str,
    started_at: float,
) -> dict:
    for attempt in range(4):
        result = scan_mailbox(service, scope, mailbox, started_at)

        if result["status"] != "pending":
            return result

        if attempt < 3:
            time.sleep(4)

    return {
        "status": "email_delivery_timeout",
        "matching_messages": 0,
    }
