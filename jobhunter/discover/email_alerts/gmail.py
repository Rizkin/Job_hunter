"""Read-only Gmail API import of portal job-alert emails.

Setup (once): create an OAuth client of type "Desktop app" in Google Cloud Console with the
Gmail API enabled, download its JSON to `config/gmail_client_secret.json`, then run
`jh discover gmail --auth`. The browser asks you to allow read-only access; the token is
stored in `data/gmail_token.json` (git-ignored, never logged).

Only the `gmail.readonly` scope is requested. Nothing is sent, labeled or deleted.
"""

from __future__ import annotations

import base64
import email
import email.policy
import json
import secrets
import time
import webbrowser
from collections.abc import Callable, Iterator
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from jobhunter import paths
from jobhunter.config import JHError
from jobhunter.discover.email_alerts import PORTALS
from jobhunter.logging import get_logger

log = get_logger("discover")

SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"


def client_secret_path() -> Path:
    return paths.home() / "config" / "gmail_client_secret.json"


def token_path() -> Path:
    return paths.data_dir() / "gmail_token.json"


def alert_query(days: int) -> str:
    senders = sorted({s for spec in PORTALS.values() for s in spec["senders"]})  # type: ignore
    return "from:(" + " OR ".join(senders) + f") newer_than:{days}d"


def _load_client() -> dict[str, str]:
    path = client_secret_path()
    if not path.exists():
        raise JHError(
            f"Missing {paths.rel(path)}: create a 'Desktop app' OAuth client with the Gmail API"
            " enabled in Google Cloud Console and save its JSON there. Or export alerts as .eml /"
            " .mbox and use: uv run jh discover import-mail <path>"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("installed") or data.get("web") or data


def authorize(client: httpx.Client, open_browser: Callable[[str], object] = webbrowser.open,
              port: int = 0) -> Path:
    """Loopback OAuth flow: opens the consent page, catches the code on 127.0.0.1."""
    cfg = _load_client()
    state = secrets.token_urlsafe(16)
    result: dict[str, str] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            qs = parse_qs(urlsplit(self.path).query)
            if qs.get("state", [""])[0] == state and "code" in qs:
                result["code"] = qs["code"][0]
                body = b"job-hunter: Gmail access granted (read-only). You can close this tab."
            else:
                body = b"job-hunter: authorization failed."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            return

    server = HTTPServer(("127.0.0.1", port), Handler)
    redirect = f"http://127.0.0.1:{server.server_address[1]}/"
    url = AUTH_URL + "?" + urlencode({
        "client_id": cfg["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state,
    })
    open_browser(url)
    server.timeout = 300
    server.handle_request()
    server.server_close()
    if "code" not in result:
        raise JHError("Gmail authorization did not complete")
    resp = client.post(TOKEN_URL, data={
        "code": result["code"], "client_id": cfg["client_id"],
        "client_secret": cfg.get("client_secret", ""), "redirect_uri": redirect,
        "grant_type": "authorization_code",
    })
    resp.raise_for_status()
    token = resp.json()
    token["obtained_at"] = time.time()
    save_token(token)
    log.info("gmail authorized (read-only); token saved")
    return token_path()


def save_token(token: dict) -> None:
    path = token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(token), encoding="utf-8")


def access_token(client: httpx.Client) -> str:
    path = token_path()
    if not path.exists():
        raise JHError("Gmail is not authorized yet: uv run jh discover gmail --auth")
    token = json.loads(path.read_text(encoding="utf-8"))
    fresh = time.time() < token.get("obtained_at", 0) + token.get("expires_in", 0) - 60
    if fresh and token.get("access_token"):
        return token["access_token"]
    if not token.get("refresh_token"):
        raise JHError("Gmail token expired and has no refresh token: jh discover gmail --auth")
    cfg = _load_client()
    resp = client.post(TOKEN_URL, data={
        "client_id": cfg["client_id"], "client_secret": cfg.get("client_secret", ""),
        "refresh_token": token["refresh_token"], "grant_type": "refresh_token",
    })
    resp.raise_for_status()
    new = resp.json()
    token.update(new)
    token["obtained_at"] = time.time()
    save_token(token)
    return token["access_token"]


def fetch_alert_messages(client: httpx.Client, days: int = 7,
                         max_messages: int = 200) -> Iterator[EmailMessage]:
    headers = {"Authorization": f"Bearer {access_token(client)}"}
    page_token = None
    count = 0
    while True:
        params = {"q": alert_query(days), "maxResults": 100}
        if page_token:
            params["pageToken"] = page_token
        resp = client.get(f"{API}/messages", params=params, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        for item in data.get("messages", []):
            if count >= max_messages:
                return
            raw = client.get(f"{API}/messages/{item['id']}", params={"format": "raw"},
                             headers=headers)
            raw.raise_for_status()
            blob = base64.urlsafe_b64decode(raw.json()["raw"] + "==")
            count += 1
            yield email.message_from_bytes(blob, policy=email.policy.default)  # type: ignore
        page_token = data.get("nextPageToken")
        if not page_token:
            return
