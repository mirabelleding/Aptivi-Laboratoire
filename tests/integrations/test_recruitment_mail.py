import json
from unittest.mock import Mock

import pytest
from aptivi.automation.integrations import recruitment_mail as mail
from aptivi.vacancies.storage._database import pipeline_connection
from aptivi.vacancies.storage.schema import applications
from sqlalchemy import func, select

AFFIRM = "https://job-boards.greenhouse.io/affirm/jobs/123"
AFFIRM_OTHER = "https://boards.greenhouse.io/affirm/jobs/456"
OTHER = "https://job-boards.greenhouse.io/other/jobs/123"
MAILBOX = "recruitment@example.com"
NOW = 1_800_000_000
START = NOW - 60


def message(
    subject="Affirm email verification 123456",
    sender="Affirm <no-reply@greenhouse.io>",
    recipient=MAILBOX,
    received=NOW - 1,
    labels=None,
):
    return {
        "internalDate": str(received * 1000),
        "labelIds": labels or [],
        "payload": {
            "headers": [
                {
                    "name": "From",
                    "value": sender,
                },
                {
                    "name": "To",
                    "value": recipient,
                },
                {
                    "name": "Subject",
                    "value": subject,
                },
            ],
        },
    }


def test_resolve_employer_scope_normalizes_ats_aliases():
    assert (
        mail.resolve_employer_scope(AFFIRM, None)["key"]
        == mail.resolve_employer_scope(AFFIRM_OTHER, None)["key"]
    )

    assert (
        mail.resolve_employer_scope(AFFIRM, None)["key"]
        != mail.resolve_employer_scope(OTHER, None)["key"]
    )

    assert (
        mail.resolve_employer_scope(
            "https://www.linkedin.com/jobs/view/123",
            AFFIRM,
        )["key"]
        == mail.resolve_employer_scope(AFFIRM, None)["key"]
    )

    assert mail.resolve_employer_scope(
        "https://www.linkedin.com/jobs/view/123",
        None,
    ) is None


def test_workday_scope_groups_jobs_and_sites():
    first = "https://example.wd3.myworkdayjobs.com/Careers/job/Toronto/Engineer_R1"
    second = "https://example.wd3.myworkdayjobs.com/External/job/Ottawa/Developer_R2"
    assert (
        mail.resolve_employer_scope(first, None)["key"]
        == mail.resolve_employer_scope(second, None)["key"]
    )


def test_employer_guard_uses_current_claims(seed_job):
    seed_job(
        AFFIRM,
        site="Affirm",
        application={"apply_status": "in_progress"},
    )

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        mail.register_employer_claim_predicate(conn, enabled=True)

        for url, expected in [(AFFIRM_OTHER, 0), (OTHER, 1)]:
            assert conn.scalar(
                select(
                    func.unique_employer_candidate(url, None, ""),
                ),
            ) == expected

        mail.register_employer_claim_predicate(conn, enabled=False)
        assert conn.scalar(
            select(
                func.unique_employer_candidate(
                    AFFIRM_OTHER,
                    None,
                    "",
                ),
            ),
        ) == 1

        conn.execute(
            applications.update()
            .values(apply_status="human_required"),
        )

    with pipeline_connection() as conn, conn.begin():
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        mail.register_employer_claim_predicate(conn, enabled=True)

        assert conn.scalar(
            select(
                func.unique_employer_candidate(
                    AFFIRM_OTHER,
                    None,
                    "",
                ),
            ),
        ) == 1


@pytest.mark.parametrize(
    "kwargs,expected",
    [
        ({}, "match"),
        (
            {
                "sender": "Greenhouse <no-reply@greenhouse.io>",
                "subject": "Your security code",
            },
            "ambiguous",
        ),
        ({"sender": "Unrelated <sender@example.net>"}, "ignored"),
        ({"recipient": "other@example.com"}, "ignored"),
        ({"received": START - 1}, "ignored"),
        ({"received": NOW + 1}, "ignored"),
        ({"labels": ["TRASH"]}, "ignored"),
        ({"labels": ["SENT"]}, "ignored"),
        ({"subject": "Interview scheduled"}, "ignored"),
    ],
)
def test_metadata_classification(kwargs, expected):
    assert (
        mail.classify_metadata(
            message(**kwargs),
            mail.resolve_employer_scope(AFFIRM, None),
            MAILBOX,
            START,
            NOW,
        )
        == expected
    )


def fake_service(messages, more=False):
    service = Mock()
    endpoint = (
        service.users
        .return_value.messages
        .return_value
    )

    (
        endpoint.list.return_value
        .execute.return_value
    ) = {
        "messages": [
            {
                "id": str(i)
            }
            for i in range(
                len(messages),
            )
        ],
        **(
            {"nextPageToken": "more"}
            if more else {}
        ),
    }

    endpoint.get.side_effect = [
        Mock(**{"execute.return_value": msg})
        for msg in messages
    ]

    return service, endpoint


@pytest.mark.parametrize(
    "messages,more,expected",
    [
        (
            [message()],
            False,
            "received",
        ),
        (
            [message(), message()],
            False,
            "ambiguous_verification",
        ),
        (
            [
                message(
                    sender="Greenhouse <no-reply@greenhouse.io>",
                    subject="Your security code",
                )
            ],
            False,
            "ambiguous_verification",
        ),
        (
            [message()],
            True,
            "ambiguous_verification",
        ),
        (
            [],
            False,
            "pending",
        ),
    ],
)
def test_scan_returns_only_metadata_status(messages, more, expected):
    service, endpoint = fake_service(messages, more)
    result = mail.scan_mailbox(
        service,
        mail.resolve_employer_scope(AFFIRM, None),
        MAILBOX,
        START,
        now=NOW,
    )

    assert result["status"] == expected
    assert set(result) == {"status", "matching_messages"}
    assert "123456" not in json.dumps(result)

    for call in endpoint.get.call_args_list:
        assert call.kwargs["format"] == "metadata"
        assert (
            call.kwargs["metadataHeaders"]
            == ["From", "To", "Delivered-To", "Subject"]
        )


def test_poll_is_bounded(monkeypatch):
    scan = Mock(
        return_value={
            "status": "pending",
            "matching_messages": 0,
        },
    )
    sleep = Mock()
    monkeypatch.setattr(mail, "scan_mailbox", scan)
    monkeypatch.setattr(mail.time, "sleep", sleep)

    result = mail.poll_mailbox(
        Mock(),
        mail.resolve_employer_scope(AFFIRM, None),
        MAILBOX,
        START,
    )

    assert result["status"] == "email_delivery_timeout"
    assert scan.call_count == 4
    assert sleep.call_count == 3


def test_poll_stops_on_delivery(monkeypatch):
    scan = Mock(
        return_value={
            "status": "received",
            "matching_messages": 1,
        },
    )
    monkeypatch.setattr(mail, "scan_mailbox", scan)

    assert (
        mail.poll_mailbox(
            Mock(),
            mail.resolve_employer_scope(AFFIRM, None),
            MAILBOX,
            START,
        )["status"]
        == "received"
    )
    assert scan.call_count == 1


def test_context_bound_to_job(monkeypatch):
    monkeypatch.setattr(mail.time, "time", lambda: NOW)
    context = json.loads(
        mail.build_mail_context({
            "url": AFFIRM,
            "site": "Affirm",
        })
    )

    assert context["scope"]["tenant"] == "affirm"
    assert context["started_at"] == NOW
    assert (
        mail.build_mail_context({
            "url": "https://www.linkedin.com/jobs/view/123",
        })
        == ""
    )
