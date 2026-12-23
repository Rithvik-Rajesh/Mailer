"""Sends through the Gmail API using OAuth. Only the `gmail.send` scope is
requested: the app can send mail as you but cannot read your inbox."""
from __future__ import annotations

import base64
import json
import logging
import socket
from pathlib import Path

from ..models import OutgoingEmail, SendResult
from .base import build_mime

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]
RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded", "backendError"}


class NotConnected(Exception):
    pass


def load_credentials(credentials_path: Path, token_path: Path, interactive: bool):
    """Return valid credentials, refreshing the saved token when needed.
    With interactive=True, opens the browser for Google sign-in if there is
    no usable token yet."""
    from google.auth.exceptions import TransportError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            token_path.write_text(creds.to_json())
            return creds
        except TransportError:  # offline: the sign-in itself may be fine
            raise
        except Exception as e:  # revoked or expired refresh token
            log.warning("Token refresh failed: %s", e)
            if not interactive:
                raise NotConnected("Gmail access expired. Use 'Connect Gmail…' or run `mailer auth`.") from e
    if not interactive:
        raise NotConnected("Gmail is not connected yet. Use 'Connect Gmail…' or run `mailer auth`.")
    if not credentials_path.exists():
        raise NotConnected(
            f"Missing {credentials_path}. Download your OAuth client JSON from Google Cloud "
            "and save it there (see README, 'Connect Gmail')."
        )
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True,
                                  success_message="Mailer is connected to Gmail. You can close this tab.")
    token_path.write_text(creds.to_json())
    token_path.chmod(0o600)
    return creds


class GmailTransport:
    def __init__(self, credentials_path: Path, token_path: Path):
        self.credentials_path = credentials_path
        self.token_path = token_path
        self._service = None

    def _get_service(self):
        from googleapiclient.discovery import build

        # The client refreshes the access token on its own once built, so we
        # only build it once. reset() forces a rebuild after reconnecting.
        if self._service is None:
            creds = load_credentials(self.credentials_path, self.token_path, interactive=False)
            self._service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        return self._service

    def reset(self) -> None:
        self._service = None

    def send(self, msg: OutgoingEmail) -> SendResult:
        from google.auth.exceptions import RefreshError, TransportError
        from googleapiclient.errors import HttpError
        from httplib2 import ServerNotFoundError

        try:
            service = self._get_service()
        except NotConnected as e:
            # Needs the user to reconnect; the email waits in the queue.
            return SendResult(ok=False, error=str(e), needs_auth=True)
        except TransportError as e:
            return SendResult(ok=False, error=f"No connection: {e}", offline=True)

        raw = base64.urlsafe_b64encode(build_mime(msg).as_bytes()).decode()
        try:
            resp = service.users().messages().send(userId="me", body={"raw": raw}).execute()
            return SendResult(ok=True, message_id=resp.get("id"))
        except HttpError as e:
            status = e.resp.status
            reason = ""
            try:
                reason = json.loads(e.content)["error"]["errors"][0].get("reason", "")
            except Exception:
                pass
            if status == 401:
                self.reset()
                return SendResult(ok=False, needs_auth=True, error=f"Gmail rejected the sign-in (401): {e.reason}")
            retryable = status in (401, 429) or status >= 500 or (status == 403 and reason in RATE_REASONS)
            return SendResult(ok=False, error=f"Gmail API {status} {reason}: {e.reason}".strip(),
                              retryable=retryable)
        except RefreshError as e:
            # Sign-in expired (7 days in Testing mode) or access was revoked.
            self.reset()
            return SendResult(ok=False, needs_auth=True,
                              error=f"Gmail access expired. Use 'Connect Gmail…' or run `mailer auth`. ({e})")
        except (TransportError, ServerNotFoundError, socket.gaierror) as e:
            # Failed looking up the server or refreshing the token, before the email was handed over.
            return SendResult(ok=False, error=f"No connection: {e}", offline=True)
        except (OSError, TimeoutError) as e:  # network trouble
            return SendResult(ok=False, error=f"Network error: {e}", retryable=True)
