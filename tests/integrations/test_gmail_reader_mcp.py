import base64
from email.message import EmailMessage
from unittest.mock import Mock

import pytest

pytest.importorskip("mcp")
pytest.importorskip("googleapiclient")

from aptivi.domain.apply.integrations import gmail_mcp as reader


def _raw_message() -> str:
    message = EmailMessage()
    message["From"] = "recruiting@example.com"
    message["Subject"] = "Interview invitation"
    message.set_content("Can we arrange an interview?")

    message.add_alternative(
        "<p>Can we arrange an interview?</p>",
        subtype="html",
    )

    message.add_attachment(
        b"private document",
        maintype="application",
        subtype="octet-stream",
    )

    return (
        base64
        .urlsafe_b64encode(
            message.as_bytes(),
        )
        .decode()
        .rstrip("=")
    )


def test_decode_multipart_message():
    result = reader._decode_message(
        _raw_message(),
    )

    assert result["headers"]["subject"] == "Interview invitation"
    assert "arrange an interview" in result["plain"]
    assert "<p>" in result["html"]
    assert "private document" not in str(result)


def test_read_email(monkeypatch):
    monkeypatch.delenv("APTIVI_MAIL_CONTEXT", raising=False)
    service = Mock()
    messages = service.users.return_value.messages.return_value
    messages.get.return_value.execute.return_value = {
        "id": "message-1",
        "threadId": "thread-1",
        "raw": _raw_message(),
    }
    monkeypatch.setattr(reader, "get_gmail_service", lambda: service)

    result = reader.read_email("message-1")

    assert result["id"] == "message-1"
    assert result["thread_id"] == "thread-1"
    messages.get.assert_called_once_with(
        userId="me",
        id="message-1",
        format="raw",
    )


def test_search_emails(monkeypatch):
    monkeypatch.delenv("APTIVI_MAIL_CONTEXT", raising=False)
    service = Mock()
    messages = service.users.return_value.messages.return_value
    messages.list.return_value.execute.return_value = {
        "messages": [
            {
                "id": "message-1",
                "threadId": "thread-1",
            },
        ],
        "nextPageToken": "next",
    }

    messages.get.return_value.execute.return_value = {
        "payload": {
            "headers": [
                {
                    "name": "Subject",
                    "value": "Interview invitation",
                },
            ],
        },
    }
    monkeypatch.setattr(reader, "get_gmail_service", lambda: service)
    result = reader.search_emails("subject:interview", limit=5)

    assert (
        result["messages"][0]["headers"]["subject"]
        == "Interview invitation"
    )

    assert result["next_page_token"] == "next"
    messages.list.assert_called_once_with(
        userId="me",
        q="subject:interview",
        maxResults=5,
    )


def test_application_context_rejected(monkeypatch):
    monkeypatch.setenv("APTIVI_MAIL_CONTEXT", "{}")
    with pytest.raises(
        RuntimeError,
        match="not an application-agent tool",
    ):
        reader._mail_service()


@pytest.mark.parametrize("context", ["", "{}", "invalid"])
def test_correspondence_mode_rejects_application_context(
    monkeypatch,
    context,
):
    monkeypatch.setenv("APTIVI_MAIL_CONTEXT", context)

    with pytest.raises(
        RuntimeError,
        match="not an application-agent tool",
    ):
        reader.build_server(correspondence=True)

    with pytest.raises(
        RuntimeError,
        match="not an application-agent tool",
    ):
        reader.read_email("message-1")

    with pytest.raises(
        RuntimeError,
        match="not an application-agent tool",
    ):
        reader.search_emails("subject:interview")


@pytest.mark.parametrize(
    "correspondence, expected",
    [
        (
            False,
            {
                "mailbox_status",
                "check_test_email",
                "check_recruitment_email",
            },
        ),
        (
            True,
            {
                "mailbox_status",
                "check_test_email",
                "search_emails",
                "read_email",
            },
        ),
    ],
)
def test_mode_specific_tool_registration(
    monkeypatch,
    correspondence,
    expected,
):
    monkeypatch.delenv("APTIVI_MAIL_CONTEXT", raising=False)
    server = Mock()
    monkeypatch.setattr(reader, "MCPServer", lambda _: server)
    assert (
        reader.build_server(correspondence=correspondence)
        is server
    )

    registered = {
        call.args[0].__name__
        for call in server.tool.return_value.call_args_list
    }

    assert registered == expected


def test_default_mode_with_empty_application_context(monkeypatch):
    monkeypatch.setenv("APTIVI_MAIL_CONTEXT", "")
    server = Mock()
    monkeypatch.setattr(reader, "MCPServer", lambda _: server)
    reader.main([])

    registered = {
        call.args[0].__name__
        for call in server.tool.return_value.call_args_list
    }

    assert (
        registered
        == {
            "mailbox_status",
            "check_test_email",
            "check_recruitment_email",
        }
    )
    server.run.assert_called_once_with(transport="stdio")
