from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

from aptivi.runtime.config.loaders import load_profile
from aptivi.runtime.config.paths import (
    GMAIL_CREDENTIALS_PATH,
    GMAIL_DIR,
    GMAIL_TOKEN_PATH,
)
from aptivi.runtime.infrastructure.security import (
    private_directory,
    private_write_text,
)

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly"
]


class GmailAuthorizationRequired(RuntimeError):
    """The dedicated mailbox needs authorization or reauthorization."""


class GmailMailboxMismatch(RuntimeError):
    """The authorized account does not match the configured mailbox."""


def _save_token(credentials) -> None:
    private_directory(GMAIL_DIR)
    private_write_text(
        GMAIL_TOKEN_PATH,
        credentials.to_json(),
    )


def get_gmail_service(*, interactive: bool = False):
    credentials = None

    if GMAIL_TOKEN_PATH.exists():
        try:
            credentials = Credentials.from_authorized_user_file(
                str(GMAIL_TOKEN_PATH),
                SCOPES,
            )

        except (ValueError, OSError):
            if not interactive:
                raise GmailAuthorizationRequired(
                    "Gmail authorization required."
                ) from None

    changed = False

    if not credentials or not credentials.valid:
        if (
            credentials
            and credentials.expired
            and credentials.refresh_token
        ):
            try:
                credentials.refresh(
                    Request(),
                )
                changed = True

            except RefreshError:
                credentials = None

        if not credentials or not credentials.valid:
            if not interactive:
                raise GmailAuthorizationRequired("Gmail authorization required.")
            flow = InstalledAppFlow.from_client_secrets_file(
                str(GMAIL_CREDENTIALS_PATH),
                SCOPES,
            )
            credentials = flow.run_local_server(port=0)
            changed = True

    service = build(
        "gmail",
        "v1",
        credentials=credentials,
        cache_discovery=False,
    )

    expected_email = load_profile()["portal_credentials"]["email"]

    actual_email = (
        service.users()
        .getProfile(userId="me")
        .execute()["emailAddress"]
    )

    if actual_email.casefold() != expected_email.casefold():
        raise GmailMailboxMismatch(
            "Authorized Gmail account does not match portal credentials."
        )

    if changed:
        _save_token(credentials)

    return service


if __name__ == "__main__":
    service = get_gmail_service(interactive=True)

    account = service.users().getProfile(userId="me").execute()
    print(f"Authorized Gmail account: {account['emailAddress']}")
