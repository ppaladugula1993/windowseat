"""Email and calendar connections: Microsoft Graph (Outlook) or Google (Gmail + Calendar).

Optional, off until set up. Sign-in happens on Microsoft's or Google's own page in the browser
(OAuth with PKCE and a localhost redirect). Tokens go to Credential Manager, never a file.
Read and draft access come first; send access is added only when connections.allow_send is true.

You register the app once (it's yours, not shared):
- Microsoft: Entra admin center > App registrations > New. "Mobile and desktop" redirect
  http://localhost. Put its Application (client) ID in connections.microsoft_client_id.
  Work mailboxes usually need IT to approve it.
- Google: Cloud console > APIs > Credentials > OAuth client ID > Desktop app. Enable the Gmail
  and Calendar APIs. Put the client ID in connections.google_client_id; `windowseat connect google`
  asks for the client secret and keeps it in Credential Manager.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from email.message import EmailMessage

import httpx

from . import keys

ACCOUNT = "connections"
MS_AUTH = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
GRAPH = "https://graph.microsoft.com/v1.0"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
GCAL = "https://www.googleapis.com/calendar/v3/calendars/primary"


class NotConnected(Exception):
    pass


def scopes(provider: str, allow_send: bool) -> list[str]:
    if provider == "microsoft":
        s = ["offline_access", "User.Read", "Mail.ReadWrite", "Calendars.ReadWrite"]
        return s + (["Mail.Send"] if allow_send else [])
    s = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/calendar.events"]
    return s + ["https://www.googleapis.com/auth/gmail.compose"]  # compose = drafts; sending is gated in code


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return verifier, challenge


def _wait_for_code(server: http.server.HTTPServer, state: str, timeout: int = 300) -> str:
    box: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = query.get("state", [""])[0] == state and "code" in query
            if ok:
                box["code"] = query["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<p>Signed in. You can close this tab and go back to Windowseat.</p>" if ok else
                              "<p>Sign-in did not finish. Try again from Windowseat.</p>").encode())

        def log_message(self, *a):
            pass

    server.RequestHandlerClass = Handler
    server.timeout = 1
    end = time.monotonic() + timeout
    while "code" not in box and time.monotonic() < end:
        server.handle_request()
    server.server_close()
    if "code" not in box:
        raise NotConnected("Sign-in timed out.")
    return box["code"]


def sign_in(provider: str, cfg: dict) -> None:
    """Open the provider's sign-in page, catch the redirect on localhost, store the tokens."""
    allow_send = bool(cfg.get("allow_send"))
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
    redirect = f"http://localhost:{server.server_address[1]}"
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    if provider == "microsoft":
        client = cfg.get("microsoft_client_id") or _missing("connections.microsoft_client_id")
        base = MS_AUTH.format(tenant=cfg.get("microsoft_tenant", "common"))
        url = f"{base}/authorize?" + urllib.parse.urlencode({
            "client_id": client, "response_type": "code", "redirect_uri": redirect, "response_mode": "query",
            "scope": " ".join(scopes(provider, allow_send)), "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"})
        token_url, data = f"{base}/token", {"client_id": client}
    else:
        client = cfg.get("google_client_id") or _missing("connections.google_client_id")
        secret = keys.get(ACCOUNT, "google_client_secret") or _missing("the Google client secret")
        url = GOOGLE_AUTH + "?" + urllib.parse.urlencode({
            "client_id": client, "response_type": "code", "redirect_uri": redirect, "access_type": "offline",
            "prompt": "consent", "scope": " ".join(scopes(provider, allow_send)), "state": state,
            "code_challenge": challenge, "code_challenge_method": "S256"})
        token_url, data = GOOGLE_TOKEN, {"client_id": client, "client_secret": secret}
    threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    code = _wait_for_code(server, state)
    response = httpx.post(token_url, data={**data, "grant_type": "authorization_code", "code": code,
                                           "redirect_uri": redirect, "code_verifier": verifier}, timeout=30)
    if response.status_code != 200:
        raise NotConnected(f"Sign-in failed ({response.status_code}).")
    _store(provider, response.json())


def _missing(what: str):
    raise NotConnected(f"Set {what} first. See `windowseat connect --help`.")


def _store(provider: str, token: dict) -> None:
    old = json.loads(keys.get_large(ACCOUNT, provider) or "{}")
    token["refresh_token"] = token.get("refresh_token") or old.get("refresh_token")
    token["expires_at"] = time.time() + int(token.get("expires_in", 3600)) - 60
    keys.save_large(ACCOUNT, provider, json.dumps(token))


def sign_out(provider: str) -> None:
    keys.remove_large(ACCOUNT, provider)


def connected(provider: str) -> bool:
    return bool(keys.get_large(ACCOUNT, provider))


def _access_token(provider: str, cfg: dict) -> str:
    raw = keys.get_large(ACCOUNT, provider)
    if not raw:
        raise NotConnected(f"Not connected. Run: windowseat connect {provider}")
    token = json.loads(raw)
    if time.time() < token.get("expires_at", 0):
        return token["access_token"]
    if provider == "microsoft":
        base = MS_AUTH.format(tenant=cfg.get("microsoft_tenant", "common"))
        url, data = f"{base}/token", {"client_id": cfg.get("microsoft_client_id"),
                                      "scope": " ".join(scopes(provider, bool(cfg.get("allow_send"))))}
    else:
        url, data = GOOGLE_TOKEN, {"client_id": cfg.get("google_client_id"),
                                   "client_secret": keys.get(ACCOUNT, "google_client_secret")}
    response = httpx.post(url, data={**data, "grant_type": "refresh_token",
                                     "refresh_token": token.get("refresh_token")}, timeout=30)
    if response.status_code != 200:
        raise NotConnected(f"Sign-in expired. Run: windowseat connect {provider}")
    _store(provider, response.json())
    return json.loads(keys.get_large(ACCOUNT, provider))["access_token"]


class Mail:
    """One interface over Outlook (Graph) and Gmail. Every method returns plain dicts."""

    def __init__(self, cfg: dict, client: httpx.Client | None = None):
        self.cfg = cfg or {}
        self.provider = {"outlook": "microsoft", "gmail": "google"}.get(self.cfg.get("email", "none"))
        self.cal_provider = {"outlook": "microsoft", "gmail": "google"}.get(self.cfg.get("calendar", "none"))
        self.http = client or httpx.Client(timeout=30)

    @property
    def can_send(self) -> bool:
        return bool(self.cfg.get("allow_send"))

    def _get(self, provider, url, **params):
        r = self.http.get(url, params=params, headers={"Authorization": f"Bearer {_access_token(provider, self.cfg)}"})
        r.raise_for_status()
        return r.json()

    def _post(self, provider, url, body=None):
        r = self.http.post(url, json=body, headers={"Authorization": f"Bearer {_access_token(provider, self.cfg)}"})
        r.raise_for_status()
        return r.json() if r.content else {}

    def _need(self, provider):
        if not provider:
            raise NotConnected("No email/calendar connection. Use the screen instead, or run: windowseat connect")
        return provider

    # --- email --------------------------------------------------------------------------------

    def list(self, query: str = "", unread_only: bool = False, top: int = 15) -> list[dict]:
        p = self._need(self.provider)
        if p == "microsoft":
            params = {"$top": top, "$select": "id,subject,from,receivedDateTime,isRead,importance,bodyPreview",
                      "$orderby": "receivedDateTime desc"}
            if unread_only:
                params["$filter"] = "isRead eq false"
            if query:
                params = {"$top": top, "$search": f'"{query}"',
                          "$select": params["$select"]}
            data = self._get(p, f"{GRAPH}/me/mailFolders/inbox/messages", **params)
            return [{"id": m["id"], "subject": m.get("subject"), "from": m.get("from", {}).get("emailAddress", {}),
                     "received": m.get("receivedDateTime"), "unread": not m.get("isRead"),
                     "important": m.get("importance") == "high", "preview": m.get("bodyPreview")}
                    for m in data.get("value", [])]
        q = " ".join(x for x in [query, "is:unread" if unread_only else "", "in:inbox"] if x)
        ids = self._get(p, f"{GMAIL}/messages", q=q, maxResults=top).get("messages", [])
        out = []
        for m in ids:
            d = self._get(p, f"{GMAIL}/messages/{m['id']}", format="metadata",
                          metadataHeaders=["From", "Subject", "Date"])
            h = {x["name"]: x["value"] for x in d.get("payload", {}).get("headers", [])}
            out.append({"id": d["id"], "subject": h.get("Subject"), "from": h.get("From"), "received": h.get("Date"),
                        "unread": "UNREAD" in d.get("labelIds", []), "important": "IMPORTANT" in d.get("labelIds", []),
                        "preview": d.get("snippet")})
        return out

    def read(self, message_id: str) -> dict:
        p = self._need(self.provider)
        if p == "microsoft":
            m = self._get(p, f"{GRAPH}/me/messages/{message_id}",
                          **{"$select": "subject,from,toRecipients,ccRecipients,receivedDateTime,body"})
            return {"id": message_id, "subject": m.get("subject"), "from": m.get("from"),
                    "to": m.get("toRecipients"), "cc": m.get("ccRecipients"), "received": m.get("receivedDateTime"),
                    "body": _strip_html(m.get("body", {}).get("content", ""))[:20000]}
        d = self._get(p, f"{GMAIL}/messages/{message_id}", format="full")
        h = {x["name"]: x["value"] for x in d.get("payload", {}).get("headers", [])}
        return {"id": message_id, "subject": h.get("Subject"), "from": h.get("From"), "to": h.get("To"),
                "cc": h.get("Cc"), "received": h.get("Date"), "thread": d.get("threadId"),
                "message_id_header": h.get("Message-ID") or h.get("Message-Id"),
                "body": _gmail_body(d.get("payload", {}))[:20000]}

    def draft(self, to: list[str], subject: str, body: str, reply_to: str | None = None,
              reply_all: bool = False) -> dict:
        """Creates a draft only. Nothing is sent."""
        p = self._need(self.provider)
        if p == "microsoft":
            if reply_to:
                d = self._post(p, f"{GRAPH}/me/messages/{reply_to}/{'createReplyAll' if reply_all else 'createReply'}",
                               {"comment": body})
            else:
                d = self._post(p, f"{GRAPH}/me/messages", {
                    "subject": subject, "body": {"contentType": "Text", "content": body},
                    "toRecipients": [{"emailAddress": {"address": a}} for a in to]})
            return {"draft_id": d["id"], "to": to or [r["emailAddress"]["address"] for r in d.get("toRecipients", [])],
                    "subject": d.get("subject", subject), "body": body}
        msg = EmailMessage()
        thread = None
        if reply_to:
            original = self.read(reply_to)
            to = to or [original["from"]]
            subject = subject or ("Re: " + (original["subject"] or ""))
            if original.get("message_id_header"):
                msg["In-Reply-To"] = msg["References"] = original["message_id_header"]
            thread = original.get("thread")
        msg["To"], msg["Subject"] = ", ".join(to), subject
        msg.set_content(body)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        d = self._post(p, f"{GMAIL}/drafts", {"message": {"raw": raw, **({"threadId": thread} if thread else {})}})
        return {"draft_id": d["id"], "to": to, "subject": subject, "body": body}

    def send_draft(self, draft_id: str) -> dict:
        """Only after the user said yes on a card showing recipients and the full text."""
        p = self._need(self.provider)
        if not self.can_send:
            raise PermissionError("Send access is off (connections.allow_send). The draft is saved; send it yourself.")
        if p == "microsoft":
            self._post(p, f"{GRAPH}/me/messages/{draft_id}/send")
        else:
            self._post(p, f"{GMAIL}/drafts/send", {"id": draft_id})
        return {"sent": True}

    # --- calendar -----------------------------------------------------------------------------

    def events(self, start: str, end: str) -> list[dict]:
        p = self._need(self.cal_provider)
        if p == "microsoft":
            data = self._get(p, f"{GRAPH}/me/calendarView", startDateTime=start, endDateTime=end,
                             **{"$select": "subject,start,end,location,attendees,organizer", "$top": 50})
            return [{"subject": e.get("subject"), "start": e["start"]["dateTime"], "end": e["end"]["dateTime"],
                     "location": e.get("location", {}).get("displayName")} for e in data.get("value", [])]
        data = self._get(p, f"{GCAL}/events", timeMin=start, timeMax=end, singleEvents="true", orderBy="startTime")
        return [{"subject": e.get("summary"), "start": e["start"].get("dateTime", e["start"].get("date")),
                 "end": e["end"].get("dateTime", e["end"].get("date")), "location": e.get("location")}
                for e in data.get("items", [])]

    def book(self, subject: str, start: str, end: str, attendees: list[str], timezone: str = "UTC") -> dict:
        p = self._need(self.cal_provider)
        if p == "microsoft":
            e = self._post(p, f"{GRAPH}/me/events", {
                "subject": subject, "start": {"dateTime": start, "timeZone": timezone},
                "end": {"dateTime": end, "timeZone": timezone},
                "attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in attendees]})
            return {"booked": True, "id": e.get("id")}
        e = self._post(p, f"{GCAL}/events?sendUpdates=all", {
            "summary": subject, "start": {"dateTime": start, "timeZone": timezone},
            "end": {"dateTime": end, "timeZone": timezone}, "attendees": [{"email": a} for a in attendees]})
        return {"booked": True, "id": e.get("id")}


def _strip_html(html: str) -> str:
    import html as h
    import re
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", html)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    return h.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def _gmail_body(payload: dict) -> str:
    if payload.get("mimeType") == "text/plain" and payload.get("body", {}).get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace")
    for part in payload.get("parts", []) or []:
        text = _gmail_body(part)
        if text:
            return text
    if payload.get("mimeType") == "text/html" and payload.get("body", {}).get("data"):
        return _strip_html(base64.urlsafe_b64decode(payload["body"]["data"]).decode("utf-8", "replace"))
    return ""
