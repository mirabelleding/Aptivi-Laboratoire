from __future__ import annotations

import argparse
import base64
import json
import os
import time
from email import policy
from email.parser import BytesParser

from mcp.server import MCPServer

from aptivi.domain.apply.integrations.gmail import (
    MailboxAuthorizationError,
    MailboxMismatchError,
    get_gmail_service,
)
from aptivi.domain.apply.integrations.recruitment_mail import poll_mailbox

_HEADERS = ("From", "To", "Subject", "Date")
_MAX_BODY_CHARS = 50_000


def mailbox_status() -> dict:
    """Check the authorized recruitment mailbox."""

    try:
        service = get_gmail_service()
        profile = service.users().getProfile(userId="me").execute()

        return {
            "status": "ok",
            "authenticated": True,
            "email": profile["emailAddress"],
        }

    except MailboxAuthorizationError:
        return {
            "status": "gmail_auth_required",
            "authenticated": False,
        }

    except MailboxMismatchError:
        return {
            "status": "gmail_unavailable",
            "authenticated": False,
            "reason": "mailbox_mismatch",
        }

    except Exception:
        return {
            "status": "gmail_unavailable",
            "authenticated": False,
        }


def check_recruitment_email() -> dict:
    """Report recent verification delivery metadata for the current application only.

    No message bodies, subjects, codes, or URLs are returned. The applicant
    must complete any verification challenge themselves.
    """

    try:
        context = json.loads(
            os.environ.get("APTIVI_MAIL_CONTEXT", ""),
        )
        scope, started_at = context["scope"], float(context["started_at"])

        if (
            not isinstance(scope, dict)
            or not (
                {"provider", "tenant", "host", "key"}
                <= scope.keys()
            )
        ):
            raise ValueError("Missing scope")

    except (ValueError, KeyError, TypeError):
        return {
            "status": "ambiguous_verification",
            "matching_messages": 0,
        }

    try:
        service = get_gmail_service()
        mailbox = (
            service
            .users()
            .getProfile(userId="me")
            .execute()
        )["emailAddress"]

        return poll_mailbox(service, scope, mailbox, started_at)

    except MailboxAuthorizationError:
        return {
            "status": "gmail_auth_required",
            "matching_messages": 0,
        }

    except MailboxMismatchError:
        return {
            "status": "gmail_unavailable",
            "matching_messages": 0,
            "reason": "mailbox_mismatch",
        }

    except Exception:
        return {
            "status": "gmail_unavailable",
            "matching_messages": 0,
        }


def check_test_email() -> dict:
    """Check for a recent synthetic Aptivi test email."""
    service = get_gmail_service()
    messages = service.users().messages()

    result = messages.list(
        userId="me",
        # handling of employer's email in spam
        q='from:me to:me subject:"Aptivi MCP Test" newer_than:1d -in:trash',
        includeSpamTrash=True,
        maxResults=20,
    ).execute()
    count = 0

    for item in result.get("messages", []):
        message = messages.get(
            userId="me",
            id=item["id"],
            format="metadata",
            metadataHeaders=["Subject"],
        ).execute()

        headers = {
            h["name"].lower(): h["value"]
            for h in message["payload"]["headers"]
        }

        age = time.time() - int(message["internalDate"]) / 1000

        if (
            headers.get("subject") == "Aptivi MCP Test"
            and 0 <= age <= 3600
        ):
            count += 1

    return {
        "received": count == 1 and not result.get("nextPageToken"),
        "matching_messages": count,
    }


def _require_correspondence_context() -> None:
    if "APTIVI_MAIL_CONTEXT" in os.environ:
        raise RuntimeError(
            "The correspondence reader is not an application-agent tool.",
        )


def _mail_service():
    _require_correspondence_context()

    return get_gmail_service()


def _decode_message(raw: str) -> dict:
    """Decode a MIME message without opening links or returning attachments."""
    encoded = raw.encode("ascii")
    decoded = base64.urlsafe_b64decode(
        encoded + b"=" * (-len(encoded) % 4),
    )
    message = BytesParser(policy=policy.default).parsebytes(decoded)
    result = {
        "headers": {
            name.lower(): str(
                message.get(name, ""),
            )
            for name in _HEADERS
        },
    }

    for kind in ("plain", "html"):
        part = message.get_body(preferencelist=(kind,))
        body = part.get_content() if part is not None else ""

        if not isinstance(body, str):
            body = ""

        result[kind] = body[:_MAX_BODY_CHARS]
        result[f"{kind}_truncated"] = len(body) > _MAX_BODY_CHARS

    return result


def search_emails(
    query: str,
    limit: int = 20,
    page_token: str | None = None,
) -> dict:
    """Search the authorized mailbox using Gmail search syntax for correspondence review."""

    if not 1 <= limit <= 50:
        raise ValueError("limit must be between 1 and 50.")

    messages = _mail_service().users().messages()
    params = {
        "userId": "me",
        "q": query,
        "maxResults": limit,
    }

    if page_token:
        params["pageToken"] = page_token

    response = messages.list(**params).execute()
    results = []

    for item in response.get("messages", []):
        message = messages.get(
            userId="me",
            id=item["id"],
            format="metadata",
            metadataHeaders=list(_HEADERS),
        ).execute()

        headers = {
            header["name"].lower(): header["value"]
            for header in message.get("payload", {}).get(
                "headers",
                [],
            )
        }

        results.append({
            "id": item["id"],
            "thread_id": item.get("threadId"),
            "headers": headers,
        })

    return {
        "messages": results,
        "next_page_token": response.get("nextPageToken"),
    }


def read_email(message_id: str) -> dict:
    """Read the selected correspondence message; return inert plain text and HTML."""

    if not message_id.strip():
        raise ValueError("message_id must not be empty.")

    response = _mail_service().users().messages().get(
        userId="me",
        id=message_id,
        format="raw",
    ).execute()

    return {
        "id": response["id"],
        "thread_id": response.get("threadId"),
        **_decode_message(response["raw"]),
    }


def build_server(*, correspondence: bool = False) -> MCPServer:
    """Register only the tools authorized for the selected execution context."""

    if correspondence:
        _require_correspondence_context()

    server = MCPServer("Aptivi Gmail")
    server.tool()(mailbox_status)
    server.tool()(check_test_email)

    if correspondence:
        server.tool()(search_emails)
        server.tool()(read_email)

    else:
        server.tool()(check_recruitment_email)

    return server


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Aptivi read-only Gmail MCP",
    )
    parser.add_argument(
        "--correspondence",
        action="store_true",
        help="Enable full-message reading for a user-supervised client only.",
    )
    args = parser.parse_args(argv)
    build_server(correspondence=args.correspondence).run(transport="stdio")


if __name__ == "__main__":
    main()
