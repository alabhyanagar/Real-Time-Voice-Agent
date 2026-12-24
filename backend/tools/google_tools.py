"""Read-only Google Workspace REST tools with explicit OAuth scope checks."""

from __future__ import annotations

import base64
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from datetime import datetime, timedelta, timezone
import hashlib
import html as html_lib
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from urllib.parse import quote
from uuid import uuid4

import httpx
from langchain_core.tools import tool

from backend.core.config import settings
from backend.tools.context import current_tool_context
from backend.integrations.google_oauth import get_default_google_oauth_service


class GoogleToolError(ValueError):
    """Raised when a Google Workspace request is unavailable or invalid."""


GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
CALENDAR_READ_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
CALENDAR_FREEBUSY_SCOPE = "https://www.googleapis.com/auth/calendar.freebusy"
GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
CALENDAR_EVENTS_SCOPE = "https://www.googleapis.com/auth/calendar.events"
DRIVE_METADATA_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"
DRIVE_READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
CONTACTS_READ_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
CONTACTS_OTHER_READ_SCOPE = "https://www.googleapis.com/auth/contacts.other.readonly"


_INSTRUCTION_CONTENT_RE = re.compile(
    r"^\s*(?:and\s+)?(?:add|append|create|write|put|insert|a\s+(?:second|new|another)\s+line)\b.*?\b(?:saying|that says|with the text|with content)\s*[:\-]?\s*(.+)$",
    re.I | re.S)


def clean_drive_content(text: str | None) -> str | None:
    """Strip a leaked instruction sentence from Drive create/append content.

    Live 2026-12-23: 'add a second line to the drive test file saying
    appended line' was appended verbatim. Content is only what follows
    'saying'/'that says' when the text starts as an instruction.
    """
    if text is None:
        return None
    match = _INSTRUCTION_CONTENT_RE.match(text.strip())
    if match:
        return match.group(1).strip().strip("'\"")
    return text


def _drive_name_key(value: str) -> str:
    text = (value or "").lower()
    text = re.sub(r"\s+dot\s+", ".", text)
    text = re.sub(r"\.[a-z0-9]{1,8}$", "", text.strip())
    return re.sub(r"[^a-z0-9]+", "", text)



class GoogleWorkspaceService:
    def __init__(self, client: httpx.Client | None = None, *, access_token: str | None = None, granted_scopes: set[str] | frozenset[str] = frozenset()):
        self.client = client
        execution_context = current_tool_context.get()
        self._user_id = execution_context.user_id if execution_context is not None else None
        self._oauth = get_default_google_oauth_service() if self._user_id else None
        stored = None
        if access_token is None and self._user_id and self._oauth is not None:
            try:
                stored = self._oauth.tokens.get(self._user_id)
            except Exception:
                stored = None
        self._stored_token = stored or {}
        fallback_token = getattr(settings, "GOOGLE_ACCESS_TOKEN", "")
        self.access_token = access_token or self._stored_token.get("access_token") or fallback_token
        stored_scopes = frozenset(self._stored_token.get("scopes", []) or [])
        # A stored OAuth grant is authoritative; the wrapper-declared scope
        # only stands in for env-token setups with no stored grant. Using the
        # declared scope alone hid read/contacts scopes from self-email lookup.
        self.granted_scopes = stored_scopes or frozenset(granted_scopes)
        self._self_email: str | None = None
        issued = self._stored_token.get("issued_at")
        expires = self._stored_token.get("expires_in")
        if self._stored_token.get("refresh_token") and isinstance(issued, (int, float)) and isinstance(expires, (int, float)):
            if time.time() >= float(issued) + float(expires) - 60:
                self._refresh_access_token()

    def _refresh_access_token(self) -> bool:
        """Refresh via stored refresh token once; return True on success."""
        if not self._user_id or self._oauth is None:
            return False
        try:
            self._oauth.refresh(self._user_id)
            stored = self._oauth.tokens.get(self._user_id) or {}
        except Exception:
            return False
        if not stored.get("access_token"):
            return False
        self._stored_token = stored
        self.access_token = stored["access_token"]
        if stored.get("scopes"):
            self.granted_scopes = frozenset(stored["scopes"])
        return True

    NOT_CONNECTED = "Google account not connected. Please reconnect Google in the UI."

    def _require(self, scope: str) -> None:
        if not self.access_token:
            raise GoogleToolError(self.NOT_CONNECTED)
        if scope not in self.granted_scopes:
            raise GoogleToolError(
                f"Google account is connected without the needed permission (scope {scope}). "
                "Please reconnect Google in the UI."
            )

    def _request(self, method: str, path: str, *, scope: str, params: dict | None = None, json_body: dict | None = None, _retried: bool = False, base_url: str | None = None) -> dict:
        self._require(scope)
        client = self.client or httpx.Client(timeout=settings.GOOGLE_TIMEOUT_SECONDS)
        close = self.client is None
        try:
            response = client.request(method, f"{(base_url or settings.GOOGLE_API_BASE_URL).rstrip('/')}{path}", headers={"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"}, params=params, json=json_body)
            if response.status_code == 401 and not _retried and self._refresh_access_token():
                return self._request(method, path, scope=scope, params=params, json_body=json_body, _retried=True, base_url=base_url)
            if response.status_code in {401, 403}:
                raise GoogleToolError(f"Google OAuth authorization was rejected ({response.status_code}). Please reconnect Google in the UI.")
            if response.status_code >= 400:
                detail = response.text[:300]
                raise GoogleToolError(f"Google API error {response.status_code}: {detail}")
            payload = response.json() if response.content else {}
            if not isinstance(payload, dict):
                raise GoogleToolError("Google returned an invalid response")
            return payload
        except GoogleToolError:
            raise
        except (httpx.HTTPError, ValueError) as exc:
            raise GoogleToolError("Google Workspace request failed") from exc
        finally:
            if close:
                client.close()

    @staticmethod
    def _extract_email(value: str) -> str | None:
        match = re.search(r"[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+", value or "")
        return match.group(0).strip(".,;") if match else None

    def _self_email_address(self) -> str:
        """Resolve signed-in user's email: Gmail profile -> People -> primary calendar."""
        if self._self_email:
            return self._self_email
        candidates: list[tuple[str, str, str | None]] = []
        if GMAIL_READ_SCOPE in self.granted_scopes:
            candidates.append(("/gmail/v1/users/me/profile", GMAIL_READ_SCOPE, None))
        if CONTACTS_READ_SCOPE in self.granted_scopes:
            candidates.append(("/v1/people/me?personFields=emailAddresses,names", CONTACTS_READ_SCOPE, "https://people.googleapis.com"))
        if CALENDAR_READ_SCOPE in self.granted_scopes or CALENDAR_EVENTS_SCOPE in self.granted_scopes:
            scope = CALENDAR_READ_SCOPE if CALENDAR_READ_SCOPE in self.granted_scopes else CALENDAR_EVENTS_SCOPE
            candidates.append(("/calendar/v3/calendars/primary", scope, None))
        for path, scope, base in candidates:
            try:
                payload = self._request("GET", path, scope=scope, base_url=base)
            except Exception:
                continue
            email = payload.get("emailAddress") or payload.get("id") or ""
            if not email:
                addrs = payload.get("emailAddresses") or []
                email = (addrs[0].get("value") if addrs and isinstance(addrs[0], dict) else "") or ""
            found = self._extract_email(str(email))
            if found:
                self._self_email = found
                return found
        if not self.access_token:
            raise GoogleToolError(self.NOT_CONNECTED)
        raise GoogleToolError(
            "Could not resolve your own email address from the connected Google account. "
            "Please reconnect Google in the UI."
        )

    def account_profile(self) -> str:
        """Return the connected Google account's email, or an honest not-connected error."""
        if not self.access_token:
            raise GoogleToolError(self.NOT_CONNECTED)
        return json.dumps(
            {"connected": True, "email": self._self_email_address()},
            separators=(",", ":"),
        )

    def _resolve_recipient(self, value: str) -> str:
        text = (value or "").strip()
        if text.lower() in {"me", "myself", "self", "my email", "my email address", "i", "mine"}:
            return self._self_email_address()
        found = self._extract_email(text)
        if found:
            return found
        raise GoogleToolError(f"Recipient must be a valid email address or 'myself', got: {text[:80]}")

    def gmail_search(self, *, query: str = "", max_results: int = 10, page_token: str | None = None) -> str:
        # An empty query (the model asking "check my email") lists recent
        # mail instead of surfacing a raw validation error.
        query = (query or "").strip()[:500]
        if max_results <= 0 or max_results > settings.GOOGLE_MAX_RESULTS:
            raise GoogleToolError(f"max_results must be between 1 and {settings.GOOGLE_MAX_RESULTS}")
        variants = [query]
        unquoted = query.replace('"', " ").strip()
        camel_split = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", unquoted)
        spaced = re.sub(r"\s+", " ", camel_split).strip()
        for variant in (spaced, " ".join(spaced.split()[:6])):
            if variant and variant not in variants:
                variants.append(variant)
        attempted: list[str] = []
        for variant in variants:
            attempted.append(variant)
            params = {"maxResults": max_results, **({"q": variant} if variant else {}), **({"pageToken": page_token} if page_token else {})}
            payload = self._request("GET", "/gmail/v1/users/me/messages", scope=GMAIL_READ_SCOPE, params=params)
            items = [{"id": str(item.get("id")), "thread_id": str(item.get("threadId"))} for item in payload.get("messages", [])[:max_results] if item.get("id")]
            if items or page_token:
                return json.dumps({"query": query, **({"note": "No search query given; showing most recent emails."} if not query else {}), "matched_query": variant, "attempted_queries": attempted, "items": items, "next_page_token": payload.get("nextPageToken"), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))
        return json.dumps({"query": query, "matched_query": None, "attempted_queries": attempted, "items": [], "next_page_token": None, "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    @staticmethod
    def _headers(payload: dict) -> dict[str, str]:
        headers_list = (payload.get("payload") or {}).get("headers") or []
        return {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in headers_list if isinstance(h, dict)}

    @classmethod
    def _clean_email_body(cls, text: str) -> str:
        text = html_lib.unescape(text or "")
        text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
        text = re.sub(r"(?i)<br\s*/?>", "\n", text)
        text = re.sub(r"(?i)</p\s*>", "\n\n", text)
        text = re.sub(r"<[^>]+>", " ", text)
        lines = []
        for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            stripped = line.strip()
            if stripped.startswith(">"):
                continue
            if re.match(r"(?i)^on .+ wrote:$", stripped):
                break
            if stripped in {"--", "-- ", "___"}:
                break
            if re.match(r"(?i)^(sent from my|get outlook for|unsubscribe\b)", stripped):
                continue
            lines.append(stripped)
        cleaned = "\n".join(lines)
        cleaned = re.sub(r"[ \t]+", " ", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        return cleaned

    @classmethod
    def _extract_body(cls, payload: dict) -> str:
        plain: list[str] = []
        html_parts: list[str] = []
        def walk(part: dict) -> None:
            mime = str(part.get("mimeType", ""))
            data = (part.get("body") or {}).get("data")
            if data and mime in {"text/plain", "text/html"}:
                try:
                    decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
                except Exception:
                    decoded = ""
                (plain if mime == "text/plain" else html_parts).append(decoded)
            for child in part.get("parts") or []:
                if isinstance(child, dict):
                    walk(child)
        walk(payload.get("payload") or {})
        return cls._clean_email_body("\n".join(plain) if plain else "\n".join(html_parts))

    @staticmethod
    def _urgent_score(subject: str, snippet: str) -> int:
        text = f"{subject} {snippet}".lower()
        words = ("urgent", "asap", "action required", "deadline", "overdue", "important", "security alert", "verify", "payment due", "expires")
        return sum(2 if w in subject.lower() else 1 for w in words if w in text)

    def _message_compact(self, payload: dict, *, include_body: bool = False, body_limit: int = 3000) -> dict:
        headers = self._headers(payload)
        compact = {
            "id": payload.get("id"), "thread_id": payload.get("threadId"),
            "from": headers.get("from", ""), "to": headers.get("to", ""),
            "subject": headers.get("subject", ""), "date": headers.get("date", ""),
            "snippet": re.sub(r"\s+", " ", str(payload.get("snippet", ""))).strip()[:300],
            "message_id_header": headers.get("message-id", ""),
            "references": headers.get("references", ""),
            "unread": "UNREAD" in (payload.get("labelIds") or []),
        }
        if include_body:
            body = self._extract_body(payload)
            compact["body"] = body[:body_limit]
            compact["body_truncated"] = len(body) > body_limit
            if compact["body_truncated"]:
                compact["guidance"] = "Body truncated for voice; read this much and offer to continue with the rest."
        return compact

    def gmail_read(self, *, message_id: str, include_body: bool = False) -> str:
        if not message_id or len(message_id) > 200 or "/" in message_id:
            raise GoogleToolError("Invalid Gmail message ID")
        params = {"format": "full" if include_body else "metadata", "metadataHeaders": ["From", "To", "Subject", "Date", "Message-ID", "References"]}
        payload = self._request("GET", f"/gmail/v1/users/me/messages/{quote(message_id, safe='')}", scope=GMAIL_READ_SCOPE, params=params)
        return json.dumps({"message": self._message_compact(payload, include_body=include_body), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_inbox_summary(self, *, max_results: int = 10, unread_only: bool = True) -> str:
        max_results = max(1, min(int(max_results or 10), 15))
        query = "in:inbox is:unread" if unread_only else "in:inbox"
        found = json.loads(self.gmail_search(query=query, max_results=max_results))
        items = []
        for item in found.get("items", [])[:max_results]:
            try:
                msg = json.loads(self.gmail_read(message_id=item["id"])).get("message", {})
            except Exception:
                continue
            score = self._urgent_score(msg.get("subject", ""), msg.get("snippet", ""))
            items.append({
                "id": msg.get("id"), "thread_id": msg.get("thread_id"),
                "from": msg.get("from", ""), "subject": msg.get("subject", "") or "(No subject)",
                "date": msg.get("date", ""), "gist": msg.get("snippet", "")[:180],
                "urgent": score > 0, "_score": score,
            })
        items.sort(key=lambda x: -x["_score"])
        for item in items:
            item.pop("_score", None)
        return json.dumps({
            "count": len(items), "unread_only": unread_only, "items": items,
            "guidance": "Summarize only these emails: count first, urgent-looking first, then sender + subject + one-line gist each. Never invent content beyond gist. If count is 0, say no unread email found." if unread_only else "Summarize only these emails: count, sender + subject + one-line gist. Never invent content beyond gist.",
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }, separators=(",", ":"))

    def gmail_read_aloud(self, *, query: str = "") -> str:
        query = (query or "").strip()[:500]
        found = json.loads(self.gmail_search(query=query, max_results=1))
        items = found.get("items", [])
        if not items:
            return json.dumps({"found": False, "query": query, "guidance": "No matching email found; say so honestly, do not invent one."}, separators=(",", ":"))
        result = json.loads(self.gmail_read(message_id=items[0]["id"], include_body=True))
        result["found"] = True
        result["guidance"] = "Read aloud: sender, subject, then body exactly as given. If body_truncated, offer to continue."
        return json.dumps(result, separators=(",", ":"))

    def gmail_summarize(self, *, message_id: str) -> str:
        result = json.loads(self.gmail_read(message_id=message_id, include_body=True))
        msg = result.get("message", {})
        return json.dumps({"message_id": message_id, "subject": msg.get("subject"), "from": msg.get("from"), "date": msg.get("date"), "body": msg.get("body", "")[:3000], "guidance": "Summarize only this body; never invent email content.", "retrieved_at": result.get("retrieved_at")}, separators=(",", ":"))

    def calendar_list(self, *, time_min: str, time_max: str | None = None, calendar_id: str = "primary", max_results: int = 10, page_token: str | None = None) -> str:
        time_min = self._normalize_time(time_min)
        if time_max:
            time_max = self._normalize_time(time_max)
        if max_results <= 0 or max_results > settings.GOOGLE_MAX_RESULTS:
            raise GoogleToolError(f"max_results must be between 1 and {settings.GOOGLE_MAX_RESULTS}")
        calendar_id = quote(calendar_id, safe="@._-")
        params = {"timeMin": time_min, "singleEvents": "true", "orderBy": "startTime", "maxResults": max_results}
        if time_max:
            params["timeMax"] = time_max
        if page_token:
            params["pageToken"] = page_token
        payload = self._request("GET", f"/calendar/v3/calendars/{calendar_id}/events", scope=CALENDAR_READ_SCOPE, params=params)
        items = [i for i in payload.get("items", []) if str(i.get("status", "")).lower() != "cancelled"]
        return json.dumps({"calendar_id": calendar_id, "time_min": time_min, "time_max": time_max, "items": items[:max_results], "next_page_token": payload.get("nextPageToken"), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def calendar_freebusy(self, *, time_min: str, time_max: str, calendar_ids: list[str]) -> str:
        self._validate_time(time_min)
        self._validate_time(time_max)
        if not calendar_ids or len(calendar_ids) > 20 or any(not item or len(item) > 200 for item in calendar_ids):
            raise GoogleToolError("calendar_ids must contain 1-20 valid IDs")
        payload = self._request("POST", "/calendar/v3/freeBusy", scope=CALENDAR_FREEBUSY_SCOPE, json_body={"timeMin": time_min, "timeMax": time_max, "items": [{"id": item} for item in calendar_ids]})
        return json.dumps({"time_min": time_min, "time_max": time_max, "calendars": payload.get("calendars", {}), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_draft(self, *, to: str, subject: str, body: str, cc: str | None = None, bcc: str | None = None, thread_id: str | None = None, in_reply_to: str | None = None, references: str | None = None) -> str:
        resolved_to = self._resolve_recipient(to)
        raw = self._mime_message(to=resolved_to, subject=subject, body=body, cc=self._resolve_recipient(cc) if cc else None, bcc=self._resolve_recipient(bcc) if bcc else None, in_reply_to=in_reply_to, references=references)
        message: dict = {"raw": raw}
        if thread_id:
            message["threadId"] = thread_id
        payload = self._request("POST", "/gmail/v1/users/me/drafts", scope=GMAIL_COMPOSE_SCOPE, json_body={"message": message})
        return json.dumps({"draft": payload, "to": resolved_to, "subject": subject, "created_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_send(self, *, to: str, subject: str, body: str, cc: str | None = None, bcc: str | None = None, thread_id: str | None = None, in_reply_to: str | None = None, references: str | None = None) -> str:
        resolved_to = self._resolve_recipient(to)
        raw = self._mime_message(to=resolved_to, subject=subject, body=body, cc=self._resolve_recipient(cc) if cc else None, bcc=self._resolve_recipient(bcc) if bcc else None, in_reply_to=in_reply_to, references=references)
        message: dict = {"raw": raw}
        if thread_id:
            message["threadId"] = thread_id
        payload = self._request("POST", "/gmail/v1/users/me/messages/send", scope=GMAIL_SEND_SCOPE, json_body=message)
        return json.dumps({"message": payload, "to": resolved_to, "subject": subject, "sent_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_reply(self, *, message_id: str, to: str, subject: str, body: str, draft_only: bool = False) -> str:
        original = {}
        if GMAIL_READ_SCOPE in self.granted_scopes:
            original = json.loads(self.gmail_read(message_id=message_id)).get("message", {})
        recipient = self._extract_email(original.get("from", "")) or to
        orig_subject = (original.get("subject") or subject or "").strip()
        reply_subject = orig_subject if orig_subject.lower().startswith("re:") else f"Re: {orig_subject or '(No subject)'}"
        message_id_header = original.get("message_id_header") or None
        references = " ".join(x for x in [original.get("references", ""), message_id_header or ""] if x).strip() or None
        thread_id = original.get("thread_id")
        if draft_only:
            result = json.loads(self.gmail_draft(to=recipient, subject=reply_subject, body=body, thread_id=thread_id, in_reply_to=message_id_header, references=references))
            result.update({"mode": "draft", "in_reply_to_message_id": message_id})
            return json.dumps(result, separators=(",", ":"))
        result = json.loads(self.gmail_send(to=recipient, subject=reply_subject, body=body, thread_id=thread_id, in_reply_to=message_id_header, references=references))
        result.update({"mode": "sent", "in_reply_to_message_id": message_id})
        return json.dumps(result, separators=(",", ":"))

    def calendar_create(
        self,
        *,
        summary: str,
        start: str,
        end: str,
        calendar_id: str = "primary",
        description: str | None = None,
        attendees: list[str] | None = None,
        add_google_meet: bool = True,
    ) -> str:
        start_dt = self._parse_time(start)
        end_dt = self._parse_time(end)
        if end_dt <= start_dt:
            raise GoogleToolError("Event end must be after start")
        tz_name = self._user_timezone_name()
        clean_summary = self._bounded(summary, 300)
        clean_attendees = self._clean_attendees(attendees or [])
        # Idempotency: deterministic event ID from the event identity, so a
        # retried/duplicated create returns the existing event instead of
        # creating a second copy. Google event IDs allow [a-v0-9]; hex fits.
        identity = "|".join([calendar_id, clean_summary.strip().lower(), start_dt.isoformat(), end_dt.isoformat()])
        event_id = "va" + hashlib.sha256(identity.encode()).hexdigest()[:40]
        body = {
            "id": event_id,
            "summary": clean_summary,
            "start": {"dateTime": start_dt.isoformat(), "timeZone": tz_name},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": tz_name},
        }
        if description:
            body["description"] = self._bounded(description, 4000)
        if clean_attendees:
            body["attendees"] = [{"email": email} for email in clean_attendees]
        params = {}
        if add_google_meet:
            body["conferenceData"] = {
                "createRequest": {
                    "requestId": event_id,
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            }
            params["conferenceDataVersion"] = 1
        try:
            payload = self._request(
                "POST",
                f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events",
                scope=CALENDAR_EVENTS_SCOPE,
                params=params or None,
                json_body=body,
            )
            duplicate = False
        except GoogleToolError as exc:
            if "409" not in str(exc):
                raise
            payload = self._request(
                "GET",
                f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events/{quote(event_id, safe='')}",
                scope=CALENDAR_EVENTS_SCOPE,
            )
            duplicate = True
            if str(payload.get("status", "")).lower() == "cancelled":
                # Recreating an event that was created then cancelled: the
                # deterministic ID collides with the cancelled tombstone.
                # Insert a fresh event under a new ID instead of reporting
                # the cancelled one as scheduled.
                fresh_id = "va" + hashlib.sha256((identity + "|" + uuid4().hex).encode()).hexdigest()[:40]
                body["id"] = fresh_id
                if add_google_meet:
                    body["conferenceData"]["createRequest"]["requestId"] = fresh_id
                payload = self._request(
                    "POST",
                    f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events",
                    scope=CALENDAR_EVENTS_SCOPE,
                    params=params or None,
                    json_body=body,
                )
                duplicate = False
        return json.dumps(
            {
                "event_id": payload.get("id"),
                "summary": payload.get("summary"),
                "start": (payload.get("start") or {}).get("dateTime") or start_dt.isoformat(),
                "end": (payload.get("end") or {}).get("dateTime") or end_dt.isoformat(),
                "meet_link": payload.get("hangoutLink"),
                "event": payload,
                "duplicate_prevented": duplicate,
                "status": payload.get("status", "confirmed"),
                "guidance": ("This event already existed; tell the user it was already scheduled, do not claim you just created it." if duplicate else "Event created; confirm title and local start/end to the user."),
                "timezone": tz_name,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            separators=(",", ":"),
        )

    @staticmethod
    def _contact_match_score(query: str, fields: tuple[str, ...]) -> float:
        """Score how closely a voice/text contact query matches local contact fields."""
        needle = re.sub(r"[^a-z0-9]+", " ", (query or "").lower()).strip()
        needle_compact = needle.replace(" ", "")
        if not needle_compact:
            return 0.0
        needle_tokens = [tok for tok in needle.split() if len(tok) >= 2]
        best = 0.0
        for raw in fields:
            field = re.sub(r"[^a-z0-9]+", " ", (raw or "").lower()).strip()
            field_compact = field.replace(" ", "")
            if not field_compact:
                continue
            if needle in field or needle_compact in field_compact:
                return 1.0
            full_ratio = SequenceMatcher(None, needle, field).ratio()
            compact_ratio = SequenceMatcher(None, needle_compact, field_compact).ratio()
            token_score = 0.0
            field_tokens = [tok for tok in field.split() if len(tok) >= 2]
            if needle_tokens and field_tokens:
                per_token = [max(SequenceMatcher(None, nt, ft).ratio() for ft in field_tokens) for nt in needle_tokens]
                if min(per_token) >= 0.45 and (sum(per_token) / len(per_token)) >= 0.68:
                    token_score = sum(per_token) / len(per_token)
            best = max(best, full_ratio, compact_ratio, token_score)
        return best

    @staticmethod
    def _merge_contact(contacts: list[dict], index: dict[str, int], contact: dict) -> None:
        """Add a contact, merging duplicates by email/phone/name.

        The same person can appear as a saved connection (with name+phone)
        and as an Other Contact (email only). Keep one record and fill any
        missing name/phone from the richer duplicate instead of dropping it.
        """
        key = (contact.get("email") or contact.get("phone") or contact.get("name") or "").strip().lower()
        if not key:
            return
        if key in index:
            existing = contacts[index[key]]
            for field in ("name", "email", "phone"):
                if not existing.get(field) and contact.get(field):
                    existing[field] = contact[field]
            if existing.get("source") == "google_other_contacts" and contact.get("source") == "google_contacts":
                existing["source"] = "google_contacts"
            existing["name_saved"] = bool(existing.get("name"))
            return
        contact["name_saved"] = bool(contact.get("name"))
        index[key] = len(contacts)
        contacts.append(contact)

    @classmethod
    def _append_people_entries(cls, entries: list[dict], contacts: list[dict], index: dict[str, int], source: str) -> None:
        for entry in entries:
            person = entry.get("person", entry) if isinstance(entry, dict) else {}
            if not isinstance(person, dict):
                continue
            names = person.get("names") or []
            emails = person.get("emailAddresses") or []
            phones = person.get("phoneNumbers") or []
            # Only a real displayName counts as a name. Never derive one
            # from the email local part; empty name means "no name saved".
            name = str(names[0].get("displayName", "")).strip() if names else ""
            email = emails[0].get("value", "") if emails else ""
            phone = ""
            for item in phones:
                phone = str(item.get("value", "")).strip()
                if phone:
                    break
            cls._merge_contact(contacts, index, {"name": name, "email": email, "phone": phone, "source": source})

    def _authed_get(self, client, url: str, *, params: dict):
        resp = client.get(url, headers={"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"}, params=params)
        if resp.status_code == 401 and self._refresh_access_token():
            resp = client.get(url, headers={"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"}, params=params)
        return resp

    def _people_error(self, resp) -> str:
        try:
            detail = str(resp.json())
        except Exception:
            detail = resp.text or ""
        if "SERVICE_DISABLED" in detail or "has not been used" in detail or "is disabled" in detail:
            return ("Google Contacts (People API) is not enabled for this Google Cloud project, "
                    "so contacts cannot be read. Enable the People API, then reconnect Google in the UI.")
        return self.NOT_CONNECTED

    def contacts_search(self, *, query: str = "", max_results: int = 20) -> str:
        """Search or list contacts across local workspace contacts.json, Google People API, and Gmail history."""
        raw_query = (query or "").strip()
        if len(raw_query) > 200:
            raise GoogleToolError("Contact search query must contain 0-200 characters")
        max_results = max(1, min(int(max_results or 20), 50))
        needle = raw_query.lower()
        list_all = needle in {"", "*", "all", "contacts", "list"}
        contacts: list[dict] = []
        index: dict[str, int] = {}

        # 1. Local workspace contacts.json (list all or exact/fuzzy voice-typo match)
        local_scored: list[tuple[float, dict]] = []
        for raw_root in getattr(settings, "WORKSPACE_ROOTS", []) or []:
            cfile = Path(raw_root) / "contacts.json"
            if not cfile.exists():
                continue
            try:
                loaded = json.loads(cfile.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    for item in loaded:
                        if not isinstance(item, dict):
                            continue
                        if list_all:
                            local_scored.append((1.0, item))
                            continue
                        score = self._contact_match_score(
                            raw_query,
                            (
                                str(item.get("name", "")),
                                str(item.get("alias", "")),
                                str(item.get("email", "")),
                                str(item.get("phone", "")),
                            ),
                        )
                        if score >= 0.68:
                            local_scored.append((score, item))
            except Exception:
                pass
        for _, item in sorted(local_scored, key=lambda pair: pair[0], reverse=True):
            self._merge_contact(contacts, index, {
                "name": item.get("name", ""),
                "email": item.get("email", ""),
                "phone": item.get("phone", ""),
                "source": "local_contacts",
            })

        # 2. Google People API (connections list or My Contacts + Other Contacts search)
        google_connected = bool(self.access_token and CONTACTS_READ_SCOPE in self.granted_scopes)
        google_error: str | None = None
        google_total: int | None = None
        if google_connected:
            client = self.client or httpx.Client(timeout=settings.GOOGLE_TIMEOUT_SECONDS)
            close = self.client is None
            try:
                if list_all:
                    resp = self._authed_get(client, "https://people.googleapis.com/v1/people/me/connections", params={"pageSize": max_results, "personFields": "names,emailAddresses,phoneNumbers"},
                    )
                    if resp.status_code == 200:
                        body = resp.json()
                        google_total = body.get("totalPeople") or body.get("totalItems")
                        self._append_people_entries(body.get("connections", []), contacts, index, "google_contacts")
                        # Saved connections are often empty while real contacts
                        # live in Other Contacts; merge both before counting.
                        other = None
                        if CONTACTS_OTHER_READ_SCOPE in self.granted_scopes:
                            other = self._authed_get(client, "https://people.googleapis.com/v1/otherContacts", params={"pageSize": max_results, "readMask": "names,emailAddresses,phoneNumbers"})
                        if other is not None and other.status_code == 200:
                            obody = other.json()
                            self._append_people_entries(obody.get("otherContacts", []), contacts, index, "google_other_contacts")
                            other_total = obody.get("totalSize")
                            if isinstance(other_total, int):
                                google_total = (google_total or 0) + other_total
                    elif resp.status_code in {401, 403}:
                        google_error = self._people_error(resp)
                    else:
                        google_error = f"Google Contacts request failed ({resp.status_code})."
                else:
                    for endpoint in (
                        "https://people.googleapis.com/v1/people:searchContacts",
                        "https://people.googleapis.com/v1/otherContacts:search",
                    ):
                        if len(contacts) >= max_results:
                            break
                        resp = self._authed_get(client, endpoint, params={"query": raw_query, "pageSize": min(max_results, 10), "readMask": "names,emailAddresses,phoneNumbers"},
                        )
                        if resp.status_code == 200:
                            source = "google_contacts" if "people:searchContacts" in endpoint else "google_other_contacts"
                            self._append_people_entries(resp.json().get("results", []), contacts, index, source)
                        elif resp.status_code in {401, 403}:
                            google_error = self._people_error(resp)
            except Exception:
                google_error = google_error or "Google Contacts request failed."
            finally:
                if close:
                    client.close()

        # 3. Fallback: recent Gmail messages matching the person's name (with token fallback)
        if not list_all and not contacts and self.access_token and GMAIL_READ_SCOPE in self.granted_scopes:
            try:
                queries = [raw_query]
                tokens = [tok for tok in re.sub(r"[^a-z0-9]+", " ", needle).split() if len(tok) >= 3]
                for tok in tokens:
                    if tok not in queries:
                        queries.append(tok)
                for q in queries:
                    if contacts:
                        break
                    search_res = json.loads(self.gmail_search(query=q, max_results=4))
                    for item in search_res.get("items", []):
                        msg = json.loads(self.gmail_read(message_id=item["id"], include_body=False)).get("message", {})
                        for hdr in (msg.get("from", ""), msg.get("to", "")):
                            if "@" in hdr and self._contact_match_score(raw_query, (hdr,)) >= 0.65:
                                # Header may be a bare address; never
                                # present it as a saved name.
                                self._merge_contact(contacts, index, {"name": "", "email": hdr, "phone": "", "source": "gmail_history"})
            except GoogleToolError as exc:
                google_error = google_error or str(exc)
            except Exception:
                pass

        limited = contacts[:max_results]
        if not limited:
            # Never report "no contacts" when Google simply is not connected
            # or the request failed: that reads as an empty address book.
            if not google_connected:
                raise GoogleToolError(self.NOT_CONNECTED)
            if google_error:
                raise GoogleToolError(google_error)
        note = None
        if not google_connected:
            note = "Google account not connected; showing local contacts only. Reconnect Google in the UI for Google contacts."
        elif CONTACTS_OTHER_READ_SCOPE not in self.granted_scopes:
            note = ("Other Contacts are not included because that Google permission was not granted; "
                    "reconnect Google in the UI to include them. Do not claim the account has no contacts.")
        elif not limited:
            note = "Google account is connected, but no matching contacts were found."
        return json.dumps(
            {
                "query": raw_query,
                "total_count": len(limited),
                "google_total_count": google_total,
                "count_capped": bool(google_total and google_total > len(limited)),
                "google_connected": google_connected,
                "with_name_count": sum(1 for c in limited if c.get("name")),
                "with_phone_count": sum(1 for c in limited if c.get("phone")),
                "guidance": (
                    "name empty / name_saved=false means no name is saved for that contact; "
                    "say 'no name saved' and never invent a name from the email address. "
                    "phone empty means Google returned no phone number; numbers are only "
                    "available for saved contacts, not Other Contacts, so do not claim the "
                    "person has no number. If the user asked for names only, omit emails."
                ),
                **({"note": note} if note else {}),
                "contacts": limited,
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
            },
            separators=(",", ":"),
        )

    def calendar_update(self, *, event_id: str, summary: str | None = None, start: str | None = None, end: str | None = None, calendar_id: str = "primary") -> str:
        if not event_id or "/" in event_id:
            raise GoogleToolError("Invalid Calendar event ID")
        tz_name = self._user_timezone_name()
        body: dict = {}
        if summary is not None:
            body["summary"] = self._bounded(summary, 300)
        start_dt = self._parse_time(start) if start else None
        end_dt = self._parse_time(end) if end else None
        if (start_dt is None) != (end_dt is None):
            # Preserve original duration when only one bound moves.
            existing = self._request(
                "GET",
                f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events/{quote(event_id, safe='')}",
                scope=CALENDAR_EVENTS_SCOPE,
            )
            old_start = self._parse_time(str((existing.get("start") or {}).get("dateTime", "")))
            old_end = self._parse_time(str((existing.get("end") or {}).get("dateTime", "")))
            duration = old_end - old_start
            if start_dt is not None:
                end_dt = start_dt + duration
            else:
                start_dt = end_dt - duration
        if start_dt is not None and end_dt is not None:
            if end_dt <= start_dt:
                raise GoogleToolError("Event end must be after start")
            body["start"] = {"dateTime": start_dt.isoformat(), "timeZone": tz_name}
            body["end"] = {"dateTime": end_dt.isoformat(), "timeZone": tz_name}
        if not body:
            raise GoogleToolError("At least one event field must be updated")
        payload = self._request("PATCH", f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events/{quote(event_id, safe='')}", scope=CALENDAR_EVENTS_SCOPE, json_body=body)
        return json.dumps({"event": payload, "timezone": tz_name, "updated_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def calendar_cancel(self, *, event_id: str, calendar_id: str = "primary") -> str:
        if not event_id or "/" in event_id:
            raise GoogleToolError("Invalid Calendar event ID")
        self._request("DELETE", f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events/{quote(event_id, safe='')}", scope=CALENDAR_EVENTS_SCOPE)
        return json.dumps({"event_id": event_id, "cancelled": True, "cancelled_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def calendar_draft(self, *, summary: str, start: str, end: str, calendar_id: str = "primary", description: str | None = None, attendees: list[str] | None = None) -> str:
        start = self._normalize_time(start)
        end = self._normalize_time(end)
        self._bounded(summary, 300)
        clean_attendees = self._clean_attendees(attendees or [])
        return json.dumps({"draft": {"calendar_id": calendar_id, "summary": summary, "start": start, "end": end, "description": description, "attendees": clean_attendees}, "requires_confirmation": True}, separators=(",", ":"))

    # --- Google Drive -----------------------------------------------------
    _DRIVE_FIELDS = "files(id,name,mimeType,modifiedTime,size,webViewLink),nextPageToken"
    _EXPORT_MIME = {
        "application/vnd.google-apps.document": "text/plain",
        "application/vnd.google-apps.spreadsheet": "text/csv",
        "application/vnd.google-apps.presentation": "text/plain",
    }

    def _require_any(self, scopes: tuple[str, ...]) -> None:
        if not self.access_token:
            raise GoogleToolError(self.NOT_CONNECTED)
        if not any(s in self.granted_scopes for s in scopes):
            raise GoogleToolError(
                "Google account is connected without the needed Drive permission. "
                "Please reconnect Google in the UI and approve Drive access."
            )

    def _request_bytes(self, method: str, path: str, *, scopes: tuple[str, ...],
                       params: dict | None = None, data: bytes | None = None,
                       content_type: str | None = None, _retried: bool = False) -> bytes:
        self._require_any(scopes)
        client = self.client or httpx.Client(timeout=settings.GOOGLE_TIMEOUT_SECONDS)
        close = self.client is None
        headers = {"Authorization": f"Bearer {self.access_token}"}
        if content_type:
            headers["Content-Type"] = content_type
        try:
            response = client.request(
                method, f"{settings.GOOGLE_API_BASE_URL.rstrip('/')}{path}",
                headers=headers, params=params, content=data)
            if response.status_code == 401 and not _retried and self._refresh_access_token():
                return self._request_bytes(method, path, scopes=scopes, params=params,
                                           data=data, content_type=content_type, _retried=True)
            if response.status_code in {401, 403}:
                raise GoogleToolError(
                    f"Google OAuth authorization was rejected ({response.status_code}). "
                    "Please reconnect Google in the UI and approve Drive access.")
            if response.status_code >= 400:
                raise GoogleToolError(f"Google API error {response.status_code}: {response.text[:300]}")
            return response.content or b""
        except GoogleToolError:
            raise
        except httpx.HTTPError as exc:
            raise GoogleToolError("Google Workspace request failed") from exc
        finally:
            if close:
                client.close()

    @staticmethod
    def _drive_item(f: dict) -> dict:
        return {"id": f.get("id"), "name": f.get("name"), "mime_type": f.get("mimeType"),
                "modified_time": f.get("modifiedTime"), "size": f.get("size"),
                "link": f.get("webViewLink")}

    def drive_search(self, *, query: str = "", max_results: int = 10) -> str:
        max_results = max(1, min(int(max_results or 10), 25))
        text = (query or "").strip()
        params: dict = {"pageSize": max_results, "fields": self._DRIVE_FIELDS,
                        "orderBy": "modifiedTime desc"}
        if not text or text.lower() in {"recent", "latest", "my drive", "drive"}:
            params["q"] = "trashed = false"
            label = "recent files"
        elif "contains" in text or "=" in text:
            params["q"] = f"({text}) and trashed = false"
            label = text
        else:
            esc = text.replace("\\", "\\\\").replace("'", "\\'")
            params["q"] = f"(name contains '{esc}' or fullText contains '{esc}') and trashed = false"
            label = text
        payload = self._request("GET", "/drive/v3/files", scope=DRIVE_METADATA_SCOPE
                                if DRIVE_METADATA_SCOPE in self.granted_scopes else DRIVE_READ_SCOPE,
                                params=params)
        items = [self._drive_item(f) for f in payload.get("files", [])[:max_results]]
        out: dict = {"query": label, "found": bool(items), "count": len(items), "items": items,
                     "guidance": ("List only these Drive files (name + modified date). Never invent "
                                  "Drive files or content. If count is 0, say not found in Google "
                                  "Drive and suggest trying a shorter name or a word from the document."),
                     "retrieved_at": datetime.now(timezone.utc).isoformat()}
        if not items and text:
            out["suggestions"] = ["Try a shorter file name", "Try a word that appears inside the document",
                                  "Ask for recent Drive files"]
        return json.dumps(out, separators=(",", ":"))

    def _drive_resolve(self, name_or_id: str) -> dict:
        value = (name_or_id or "").strip()
        # Strip leaked intent words (incl. STT 'late' for 'delete') and
        # system suffixes so resolution is by file name only.
        value = re.sub(r"^(?:please\s+)?(?:delete|remove|trash|read|download|open|late)\s+(?:the\s+)?(?:file\s+)?",
                       "", value, flags=re.I)
        value = re.sub(r"\s+(?:from|in)\s+(?:google\s+)?drive\.?$", "", value, flags=re.I).strip()
        # Spoken filename: 'workspace test notes dot t x t' -> '...notes.txt'
        try:
            from backend.tools.workspace_tools import normalize_spoken_filename
            value = normalize_spoken_filename(value)
        except Exception:
            pass
        if not value:
            raise GoogleToolError("Tell me the Drive file name or ID.")
        if re.fullmatch(r"[A-Za-z0-9_-]{20,}", value):
            try:
                meta = self._request("GET", f"/drive/v3/files/{quote(value, safe='')}",
                                     scope=DRIVE_METADATA_SCOPE if DRIVE_METADATA_SCOPE in self.granted_scopes else DRIVE_READ_SCOPE,
                                     params={"fields": "id,name,mimeType,modifiedTime,size,webViewLink,trashed"})
                if not meta.get("trashed"):
                    return meta
            except GoogleToolError:
                pass
        # Name-only candidates (never full-text): a content match must not
        # substitute an unrelated file for the name the user asked for.
        esc = value.replace("\\", "\\\\").replace("'", "\\'")
        payload = self._request(
            "GET", "/drive/v3/files",
            scope=DRIVE_METADATA_SCOPE if DRIVE_METADATA_SCOPE in self.granted_scopes else DRIVE_READ_SCOPE,
            params={"pageSize": 25, "fields": self._DRIVE_FIELDS, "orderBy": "modifiedTime desc",
                    "q": f"name contains '{esc}' and trashed = false"})
        candidates = payload.get("files", [])
        if not candidates:
            tokens = [t for t in re.split(r"[^A-Za-z0-9]+", value) if len(t) > 2][:4]
            if tokens:
                ors = " or ".join(
                    f"name contains '{t.replace(chr(39), chr(92)+chr(39))}'" for t in tokens)
                payload = self._request(
                    "GET", "/drive/v3/files",
                    scope=DRIVE_METADATA_SCOPE if DRIVE_METADATA_SCOPE in self.granted_scopes else DRIVE_READ_SCOPE,
                    params={"pageSize": 25, "fields": self._DRIVE_FIELDS,
                            "orderBy": "modifiedTime desc",
                            "q": f"({ors}) and trashed = false"})
                candidates = payload.get("files", [])
        req_key = _drive_name_key(value)
        req_tokens = {t for t in re.split(r"[^a-z0-9]+", value.lower()) if t}
        # Extension named by the user must match exactly: asking for
        # 'workspace-test-notes.txt' must not resolve to workspace.xml or
        # an extensionless 'test' file.
        ext_match = re.search(r"\.([a-z0-9]{1,8})$", value.strip().lower())
        req_ext = ext_match.group(1) if ext_match else ""
        generic = {"test", "workspace", "document", "doc", "file", "notes", "note", "the", "a", "my"}
        distinctive = req_tokens - generic - ({req_ext} if req_ext else set())
        scored = []
        for f in candidates:
            name = f.get("name") or ""
            key = _drive_name_key(name)
            if not key or not req_key:
                continue
            if req_ext:
                name_ext_match = re.search(r"\.([a-z0-9]{1,8})$", name.strip().lower())
                if not name_ext_match or name_ext_match.group(1) != req_ext:
                    continue
            ratio = SequenceMatcher(None, req_key, key).ratio()
            name_tokens = {t for t in re.split(r"[^a-z0-9]+", name.lower()) if t}
            if distinctive and not (distinctive & name_tokens) and key != req_key:
                continue  # generic tokens alone (test/workspace) never match
            if key == req_key:
                score = 1.0
            elif req_tokens and req_tokens <= name_tokens:
                score = max(ratio, 0.85)
            elif (key in req_key or req_key in key) and \
                    min(len(key), len(req_key)) / max(len(key), len(req_key)) >= 0.6:
                score = max(ratio, 0.82)
            else:
                score = ratio
            scored.append((score, f))
        scored.sort(key=lambda item: item[0], reverse=True)
        if not scored or scored[0][0] < 0.82:
            raise GoogleToolError(
                f"No file matching '{value[:80]}' found in Google Drive. "
                "It may be in the workspace or knowledge base instead, which are "
                "separate systems. Try a shorter name or ask for recent Drive files.")
        if len(scored) > 1 and scored[1][0] >= 0.82 and scored[0][0] - scored[1][0] < 0.05 \
                and _drive_name_key(scored[0][1].get("name") or "") != _drive_name_key(scored[1][1].get("name") or ""):
            names = ", ".join(f.get("name") or "?" for _, f in scored[:5])
            raise GoogleToolError(
                f"Several Drive files match '{value[:80]}': {names}. Ask the user which one.")
        return scored[0][1]

    def _drive_text(self, meta: dict) -> tuple[str, str]:
        """Return (text, note) for a Drive file; honest note for binary types."""
        mime = meta.get("mimeType") or ""
        fid = quote(str(meta["id"]), safe="")
        if mime in self._EXPORT_MIME:
            raw = self._request_bytes("GET", f"/drive/v3/files/{fid}/export",
                                      scopes=(DRIVE_READ_SCOPE, DRIVE_SCOPE),
                                      params={"mimeType": self._EXPORT_MIME[mime]})
            return raw.decode("utf-8", "replace"), ""
        raw = self._request_bytes("GET", f"/drive/v3/files/{fid}",
                                  scopes=(DRIVE_READ_SCOPE, DRIVE_SCOPE),
                                  params={"alt": "media"})
        if mime == "application/pdf" or (meta.get("name") or "").lower().endswith(".pdf"):
            try:
                import io
                from pypdf import PdfReader
                pages = [p.extract_text() or "" for p in PdfReader(io.BytesIO(raw)).pages[:20]]
                return "\n".join(pages).strip(), ""
            except Exception:
                return "", "Could not extract text from this PDF."
        if mime.startswith("text/") or mime in {"application/json", ""}:
            return raw.decode("utf-8", "replace"), ""
        return "", f"File type {mime or 'unknown'} cannot be read as text."

    def drive_read(self, *, name_or_id: str) -> str:
        meta = self._drive_resolve(name_or_id)
        text, note = self._drive_text(meta)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        cap = 6000
        return json.dumps({
            "found": True, "file": self._drive_item(meta),
            "content": text[:cap], "truncated": len(text) > cap,
            **({"note": note} if note else {}),
            "guidance": ("Read or summarize only this content; never invent Drive file content. "
                         "If truncated, say so and offer to continue. If content is empty, "
                         "report the note honestly."),
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }, separators=(",", ":"))

    def drive_create(self, *, name: str, content: str = "", mime_type: str | None = None) -> str:
        content = clean_drive_content(content) or ""
        self._bounded(name, 300)
        if len(content or "") > 100_000:
            raise GoogleToolError("Drive content must be at most 100000 characters")
        if mime_type is None:
            mime_type = "text/plain" if re.search(r"\.(txt|md|csv|json)$", name, re.I) \
                else "application/vnd.google-apps.document"
        boundary = f"voice-agent-{uuid4().hex}"
        metadata = json.dumps({"name": name, "mimeType": mime_type})
        body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{metadata}\r\n"
                f"--{boundary}\r\nContent-Type: text/plain; charset=UTF-8\r\n\r\n{content or ''}\r\n"
                f"--{boundary}--\r\n").encode()
        raw = self._request_bytes(
            "POST", "/upload/drive/v3/files", scopes=(DRIVE_FILE_SCOPE, DRIVE_SCOPE),
            params={"uploadType": "multipart", "fields": "id,name,mimeType,webViewLink"},
            data=body, content_type=f"multipart/related; boundary={boundary}")
        payload = json.loads(raw or b"{}")
        return json.dumps({"created": True, "file": self._drive_item(payload),
                           "system": "Google Drive",
                           "created_at": datetime.now(timezone.utc).isoformat()},
                          separators=(",", ":"))

    def drive_update(self, *, name_or_id: str, append_text: str | None = None,
                     content: str | None = None, name: str | None = None,
                     description: str | None = None) -> str:
        append_text = clean_drive_content(append_text)
        content = clean_drive_content(content)
        if append_text is None and content is None and name is None and description is None:
            raise GoogleToolError("Drive update needs append_text, content, name, or description")
        meta = self._drive_resolve(name_or_id)
        fid = quote(str(meta["id"]), safe="")
        if name is not None or description is not None:
            body = {}
            if name is not None:
                body["name"] = self._bounded(name, 300)
            if description is not None:
                body["description"] = self._bounded(description, 1000)
            meta = self._request("PATCH", f"/drive/v3/files/{fid}", scope=DRIVE_SCOPE,
                                 params={"fields": "id,name,mimeType,modifiedTime,webViewLink"},
                                 json_body=body)
        if append_text is not None or content is not None:
            mime = meta.get("mimeType") or ""
            if mime == "application/vnd.google-apps.spreadsheet":
                raise GoogleToolError("Appending to a Google Sheet by voice is not supported yet.")
            if content is not None:
                new_text = content
            else:
                existing, note = self._drive_text(meta)
                if note and not existing:
                    raise GoogleToolError(f"Cannot append: {note}")
                new_text = (existing.rstrip() + "\n" + append_text) if existing.strip() else append_text
            if len(new_text) > 100_000:
                raise GoogleToolError("Drive content must be at most 100000 characters")
            raw = self._request_bytes(
                "PATCH", f"/upload/drive/v3/files/{fid}", scopes=(DRIVE_SCOPE,),
                params={"uploadType": "media", "fields": "id,name,mimeType,modifiedTime,webViewLink"},
                data=new_text.encode(), content_type="text/plain; charset=UTF-8")
            meta = json.loads(raw or b"{}") or meta
        return json.dumps({"updated": True, "file": self._drive_item(meta),
                           "system": "Google Drive",
                           "note": "Google Docs are rewritten as plain text; formatting may be lost.",
                           "updated_at": datetime.now(timezone.utc).isoformat()},
                          separators=(",", ":"))

    _DOWNLOAD_EXPORTS = {
        "application/vnd.google-apps.document": {
            "pdf": "application/pdf",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "txt": "text/plain"},
        "application/vnd.google-apps.spreadsheet": {
            "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "csv": "text/csv", "pdf": "application/pdf"},
        "application/vnd.google-apps.presentation": {
            "pdf": "application/pdf",
            "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "txt": "text/plain"},
        "application/vnd.google-apps.drawing": {"png": "image/png", "pdf": "application/pdf"},
    }
    _DOWNLOAD_DEFAULT = {
        "application/vnd.google-apps.document": "pdf",
        "application/vnd.google-apps.spreadsheet": "xlsx",
        "application/vnd.google-apps.presentation": "pdf",
        "application/vnd.google-apps.drawing": "png",
    }
    MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024

    def drive_download(self, *, name_or_id: str, format: str | None = None,
                       download_dir: str | Path | None = None) -> str:
        meta = self._drive_resolve(name_or_id)
        mime = meta.get("mimeType") or ""
        if mime == "application/vnd.google-apps.folder":
            raise GoogleToolError("That is a Drive folder; download a file inside it instead.")
        if mime == "application/vnd.google-apps.shortcut":
            raise GoogleToolError("That is a Drive shortcut; download the original file instead.")
        size = meta.get("size")
        if size and str(size).isdigit() and int(size) > self.MAX_DOWNLOAD_BYTES:
            raise GoogleToolError(
                f"File is {int(size) // (1024*1024)} MB, over the 25 MB voice download limit. "
                "Download it from the Drive web UI instead.")
        fmt = (format or "").strip().lower().lstrip(".") or None
        fid = quote(str(meta["id"]), safe="")
        ext = None
        if mime in self._DOWNLOAD_EXPORTS:
            fmt = fmt or self._DOWNLOAD_DEFAULT[mime]
            export_mime = self._DOWNLOAD_EXPORTS[mime].get(fmt)
            if not export_mime:
                raise GoogleToolError(
                    f"Format '{fmt}' is not available for this file; use "
                    + ", ".join(sorted(self._DOWNLOAD_EXPORTS[mime])) + ".")
            raw = self._request_bytes("GET", f"/drive/v3/files/{fid}/export",
                                      scopes=(DRIVE_READ_SCOPE, DRIVE_SCOPE),
                                      params={"mimeType": export_mime})
            ext = fmt
        else:
            if fmt:
                raise GoogleToolError("This file downloads in its original format; no format choice applies.")
            raw = self._request_bytes("GET", f"/drive/v3/files/{fid}",
                                      scopes=(DRIVE_READ_SCOPE, DRIVE_SCOPE),
                                      params={"alt": "media"})
        if len(raw) > self.MAX_DOWNLOAD_BYTES:
            raise GoogleToolError("Downloaded file exceeds the 25 MB voice download limit; not saved.")
        dest_dir = Path(download_dir) if download_dir else Path.cwd() / "downloads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(meta.get("name") or "drive-file").name).strip() or "drive-file"
        if ext and not safe_name.lower().endswith(f".{ext}"):
            safe_name = f"{safe_name}.{ext}"
        dest = dest_dir / safe_name
        counter = 1
        while dest.exists():
            dest = dest_dir / f"{Path(safe_name).stem} ({counter}){Path(safe_name).suffix}"
            counter += 1
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.write_bytes(raw)
        tmp.replace(dest)
        return json.dumps({"downloaded": True, "file": self._drive_item(meta),
                           "system": "Google Drive", "saved_to": str(dest),
                           "size_bytes": len(raw),
                           "guidance": "Tell the user the saved path and size.",
                           "downloaded_at": datetime.now(timezone.utc).isoformat()},
                          separators=(",", ":"))

    def drive_delete(self, *, name_or_id: str) -> str:
        meta = self._drive_resolve(name_or_id)
        fid = quote(str(meta["id"]), safe="")
        # Trash (recoverable), never permanent delete.
        self._request("PATCH", f"/drive/v3/files/{fid}", scope=DRIVE_SCOPE,
                      json_body={"trashed": True})
        return json.dumps({"trashed": True, "file": self._drive_item(meta),
                           "system": "Google Drive",
                           "deleted_at": datetime.now(timezone.utc).isoformat()},
                          separators=(",", ":"))

    @staticmethod
    def _bounded(value: str, limit: int) -> str:
        if not value or len(value) > limit:
            raise GoogleToolError(f"Text must contain 1-{limit} characters")
        return value

    @classmethod
    def _emails(cls, values: list[str]) -> list[str]:
        """Extract valid emails from raw values; raise only if none are usable."""
        if len(values) > 50:
            raise GoogleToolError("Attendees must contain valid email addresses")
        found: list[str] = []
        for value in values:
            email = cls._extract_email(str(value or ""))
            if email and email.lower() not in {item.lower() for item in found}:
                found.append(email)
        if values and not found:
            raise GoogleToolError("Attendees must contain valid email addresses")
        return found

    def _clean_attendees(self, values: list[str]) -> list[str]:
        """Resolve attendee entries: emails, 'Name <email>', or myself/me; skip blanks/names."""
        cleaned: list[str] = []
        for value in values or []:
            text = str(value or "").strip()
            if not text:
                continue
            if text.lower() in {"me", "myself", "self", "my email"}:
                try:
                    text = self._self_email_address()
                except GoogleToolError:
                    continue
            email = self._extract_email(text)
            # A bare name cannot be invited; skip it rather than failing the
            # whole event (the model often passes names it heard).
            if email and email.lower() not in {item.lower() for item in cleaned}:
                cleaned.append(email)
        return cleaned[:50]

    @staticmethod
    def _user_timezone_name() -> str:
        name = str(getattr(settings, "USER_TIMEZONE", "Asia/Kolkata") or "Asia/Kolkata")
        try:
            ZoneInfo(name)
            return name
        except (ZoneInfoNotFoundError, ValueError):
            return "Asia/Kolkata"

    @classmethod
    def _parse_time(cls, value: str) -> datetime:
        """Parse ISO-8601; naive values are the user's local time, not UTC."""
        text = str(value or "").strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
        except ValueError as exc:
            raise GoogleToolError("Time values must be ISO-8601 timestamps") from exc
        zone = ZoneInfo(cls._user_timezone_name())
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=zone)
        return parsed.astimezone(zone)

    @classmethod
    def _normalize_time(cls, value: str) -> str:
        return cls._parse_time(value).isoformat()

    @classmethod
    def _validate_time(cls, value: str) -> None:
        cls._parse_time(value)

    @classmethod
    def _mime_message(cls, *, to: str, subject: str, body: str, cc: str | None, bcc: str | None, in_reply_to: str | None = None, references: str | None = None) -> str:
        cls._emails([to] + ([cc] if cc else []) + ([bcc] if bcc else []))
        clean_subject = (subject or "").strip() or "(No subject)"
        clean_body = body if (body and body.strip()) else "(No body)"
        cls._bounded(clean_subject, 300)
        cls._bounded(clean_body, 100_000)
        lines = [f"To: {to}", f"Subject: {clean_subject}", "Content-Type: text/plain; charset=utf-8"]
        if cc:
            lines.insert(1, f"Cc: {cc}")
        if bcc:
            lines.insert(1, f"Bcc: {bcc}")
        if in_reply_to:
            lines.append(f"In-Reply-To: {in_reply_to}")
        if references:
            lines.append(f"References: {references}")
        return base64.urlsafe_b64encode(("\r\n".join(lines) + "\r\n\r\n" + clean_body).encode()).decode().rstrip("=")

@tool
def google_account_profile() -> str:
    """Get the connected Google account's email address. Use for 'what is my email/Gmail address'; errors honestly if Google is not connected."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_READ_SCOPE}).account_profile()


@tool
def google_gmail_search(query: str = "", max_results: int = 10, page_token: str | None = None) -> str:
    """Search Gmail messages; empty query lists the most recent emails."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_READ_SCOPE}).gmail_search(query=query, max_results=max_results, page_token=page_token)


@tool
def google_gmail_read(message_id: str, include_body: bool = False) -> str:
    """Read one Gmail message's metadata, optionally including its body."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_READ_SCOPE}).gmail_read(message_id=message_id, include_body=include_body)


@tool
def google_gmail_summarize(message_id: str) -> str:
    """Retrieve a Gmail message and return source-linked summary metadata."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_READ_SCOPE}).gmail_summarize(message_id=message_id)


@tool
def google_gmail_inbox_summary(max_results: int = 10, unread_only: bool = True) -> str:
    """Summarize inbox: recent unread (or recent) emails with sender, subject, one-line gist, urgent-looking first. Use for 'summarize my inbox / what's new in email'."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_READ_SCOPE}).gmail_inbox_summary(max_results=max_results, unread_only=unread_only)


@tool
def google_gmail_read_aloud(query: str = "") -> str:
    """Read an email aloud: latest email, or first match for query like 'from:person' or a subject word. Returns clean body text. Use for 'read my latest email / read email from X'."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_READ_SCOPE}).gmail_read_aloud(query=query)


@tool
def google_gmail_reply(message_id: str, to: str, subject: str, body: str, draft_only: bool = False) -> str:
    """Reply to an existing Gmail message (threaded). First search/read to get message_id, sender (to) and subject. draft_only=True creates a draft; otherwise sends. Confirmation-gated; arguments shown."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_SEND_SCOPE, GMAIL_READ_SCOPE}).gmail_reply(message_id=message_id, to=to, subject=subject, body=body, draft_only=draft_only)


@tool
def google_calendar_list(time_min: str, time_max: str | None = None, calendar_id: str = "primary", max_results: int = 10, page_token: str | None = None) -> str:
    """List Calendar events in a bounded time range."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_READ_SCOPE}).calendar_list(time_min=time_min, time_max=time_max, calendar_id=calendar_id, max_results=max_results, page_token=page_token)


@tool
def google_calendar_freebusy(time_min: str, time_max: str, calendar_ids: list[str]) -> str:
    """Read free/busy intervals for selected calendars."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_FREEBUSY_SCOPE}).calendar_freebusy(time_min=time_min, time_max=time_max, calendar_ids=calendar_ids)


@tool
def google_calendar_draft(summary: str, start: str, end: str, calendar_id: str = "primary", description: str | None = None, attendees: list[str] | None = None) -> str:
    """Prepare a Calendar event preview without contacting Google."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_EVENTS_SCOPE}).calendar_draft(summary=summary, start=start, end=end, calendar_id=calendar_id, description=description, attendees=attendees)


@tool
def google_gmail_draft(to: str, subject: str, body: str, cc: str | None = None, bcc: str | None = None) -> str:
    """Create a Gmail draft; the executor requires confirmation before execution."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_COMPOSE_SCOPE}).gmail_draft(to=to, subject=subject, body=body, cc=cc, bcc=bcc)


@tool
def google_gmail_send(to: str, subject: str, body: str, cc: str | None = None, bcc: str | None = None) -> str:
    """Send Gmail. to may be an email, a name resolved via contacts first, or 'myself' for the signed-in user. Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={GMAIL_SEND_SCOPE}).gmail_send(to=to, subject=subject, body=body, cc=cc, bcc=bcc)


@tool
def google_calendar_create(
    summary: str,
    start: str,
    end: str,
    calendar_id: str = "primary",
    description: str | None = None,
    attendees: list[str] | None = None,
    add_google_meet: bool = True,
) -> str:
    """Create a Calendar event with Google Meet. start/end: local ISO-8601 with offset (e.g. 2026-12-22T10:00:00+05:30); never convert local time to UTC. Confirmation-gated; duplicate creates are deduplicated."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_EVENTS_SCOPE}).calendar_create(
        summary=summary,
        start=start,
        end=end,
        calendar_id=calendar_id,
        description=description,
        attendees=attendees,
        add_google_meet=add_google_meet,
    )


@tool
def google_contacts_search(query: str = "", max_results: int = 20) -> str:
    """Look up a contact's email address or phone number by name, or pass empty query to list all contacts."""
    return GoogleWorkspaceService().contacts_search(query=query, max_results=max_results)


@tool
def google_calendar_update(event_id: str, summary: str | None = None, start: str | None = None, end: str | None = None, calendar_id: str = "primary") -> str:
    """Reschedule/update a Calendar event by ID (list first to get ID). Local ISO-8601 with offset. Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_EVENTS_SCOPE}).calendar_update(event_id=event_id, summary=summary, start=start, end=end, calendar_id=calendar_id)


@tool
def google_calendar_cancel(event_id: str, calendar_id: str = "primary") -> str:
    """Delete/cancel a Calendar event by ID (list first to get ID). Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_EVENTS_SCOPE}).calendar_cancel(event_id=event_id, calendar_id=calendar_id)


@tool
def google_drive_search(query: str = "", max_results: int = 10) -> str:
    """Find files in Google Drive by name or content words (e.g. 'resume'); empty query lists recent Drive files."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_METADATA_SCOPE, DRIVE_READ_SCOPE}).drive_search(query=query, max_results=max_results)


@tool
def google_drive_read(name_or_id: str) -> str:
    """Read/summarize a Google Drive document by name or ID (Docs/Sheets/Slides/PDF/text)."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_READ_SCOPE, DRIVE_METADATA_SCOPE}).drive_read(name_or_id=name_or_id)


@tool
def google_drive_create(name: str, content: str = "") -> str:
    """Create a document in Google Drive. content is ONLY the text to put in it (what follows 'saying'), never the instruction sentence. Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_FILE_SCOPE, DRIVE_SCOPE}).drive_create(name=name, content=content)


@tool
def google_drive_update(name_or_id: str, append_text: str | None = None, content: str | None = None, name: str | None = None) -> str:
    """Append to or replace a Google Drive document by name or ID, or rename it. append_text/content is ONLY the text itself (what follows 'saying'), never the instruction sentence. Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_SCOPE}).drive_update(name_or_id=name_or_id, append_text=append_text, content=content, name=name)


@tool
def google_drive_delete(name_or_id: str) -> str:
    """Move a Google Drive file (not workspace/KB) to Drive trash by name or ID. Use for Drive delete requests, never google_drive_read. Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_SCOPE}).drive_delete(name_or_id=name_or_id)


@tool
def google_drive_download(name_or_id: str, format: str | None = None) -> str:
    """Download a Google Drive file by name or ID to the local downloads folder. Google Docs export as PDF by default (format: pdf/docx/txt), Sheets as xlsx (xlsx/csv/pdf), other files as-is. Confirmation-gated."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_READ_SCOPE, DRIVE_METADATA_SCOPE}).drive_download(name_or_id=name_or_id, format=format)
