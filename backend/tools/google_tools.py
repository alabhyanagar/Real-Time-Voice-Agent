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
CONTACTS_READ_SCOPE = "https://www.googleapis.com/auth/contacts.readonly"
CONTACTS_OTHER_READ_SCOPE = "https://www.googleapis.com/auth/contacts.other.readonly"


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

    def drive_search(self, *, query: str, max_results: int = 10) -> str:
        if not query.strip() or len(query) > 500:
            raise GoogleToolError("Drive query must contain 1-500 characters")
        payload = self._request("GET", "/drive/v3/files", scope=DRIVE_METADATA_SCOPE, params={"q": query, "pageSize": max_results, "fields": "files(id,name,mimeType,modifiedTime,size),nextPageToken"})
        return json.dumps({"query": query, "items": payload.get("files", [])[:max_results], "next_page_token": payload.get("nextPageToken"), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def drive_read(self, *, file_id: str) -> str:
        if not file_id or "/" in file_id:
            raise GoogleToolError("Invalid Drive file ID")
        payload = self._request("GET", f"/drive/v3/files/{quote(file_id, safe='')}", scope=DRIVE_READ_SCOPE, params={"alt": "media"})
        return json.dumps({"file_id": file_id, "file": payload, "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def drive_create(self, *, name: str, mime_type: str = "text/plain") -> str:
        self._bounded(name, 300)
        payload = self._request("POST", "/drive/v3/files", scope=DRIVE_FILE_SCOPE, json_body={"name": name, "mimeType": mime_type})
        return json.dumps({"file": payload, "created_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def drive_update(self, *, file_id: str, name: str | None = None, description: str | None = None) -> str:
        if not file_id or "/" in file_id or (name is None and description is None):
            raise GoogleToolError("Drive update requires a valid ID and field")
        body = {}
        if name is not None:
            body["name"] = self._bounded(name, 300)
        if description is not None:
            body["description"] = self._bounded(description, 1000)
        payload = self._request("PATCH", f"/drive/v3/files/{quote(file_id, safe='')}", scope=DRIVE_FILE_SCOPE, json_body=body)
        return json.dumps({"file": payload, "updated_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def drive_delete(self, *, file_id: str) -> str:
        if not file_id or "/" in file_id:
            raise GoogleToolError("Invalid Drive file ID")
        self._request("DELETE", f"/drive/v3/files/{quote(file_id, safe='')}", scope=DRIVE_FILE_SCOPE)
        return json.dumps({"file_id": file_id, "trashed": True, "deleted_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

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
def google_drive_search(query: str, max_results: int = 10) -> str:
    """Search Drive metadata with read-only OAuth."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_METADATA_SCOPE}).drive_search(query=query, max_results=max_results)


@tool
def google_drive_read(file_id: str) -> str:
    """Read a selected Drive file through the read-only API."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_READ_SCOPE}).drive_read(file_id=file_id)


@tool
def google_drive_create(name: str, mime_type: str = "text/plain") -> str:
    """Create Drive metadata after executor confirmation."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_FILE_SCOPE}).drive_create(name=name, mime_type=mime_type)


@tool
def google_drive_update(file_id: str, name: str | None = None, description: str | None = None) -> str:
    """Update Drive metadata after executor confirmation."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_FILE_SCOPE}).drive_update(file_id=file_id, name=name, description=description)


@tool
def google_drive_delete(file_id: str) -> str:
    """Move a Drive file to trash after executor confirmation."""
    return GoogleWorkspaceService(granted_scopes={DRIVE_FILE_SCOPE}).drive_delete(file_id=file_id)
