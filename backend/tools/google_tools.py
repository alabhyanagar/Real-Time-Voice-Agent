"""Read-only Google Workspace REST tools with explicit OAuth scope checks."""

from __future__ import annotations

import base64
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
from datetime import datetime, timezone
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


class GoogleWorkspaceService:
    def __init__(self, client: httpx.Client | None = None, *, access_token: str | None = None, granted_scopes: set[str] | frozenset[str] = frozenset()):
        self.client = client
        execution_context = current_tool_context.get()
        stored = None
        if access_token is None and execution_context is not None:
            stored = get_default_google_oauth_service().tokens.get(execution_context.user_id)
        self.access_token = access_token if access_token is not None else (stored or {}).get("access_token") or settings.GOOGLE_ACCESS_TOKEN
        self.granted_scopes = frozenset(granted_scopes or (stored or {}).get("scopes", []))

    def _require(self, scope: str) -> None:
        if not self.access_token:
            raise GoogleToolError("Google OAuth access token is not configured")
        if scope not in self.granted_scopes:
            raise GoogleToolError(f"OAuth scope is not granted: {scope}")

    def _request(self, method: str, path: str, *, scope: str, params: dict | None = None, json_body: dict | None = None) -> dict:
        self._require(scope)
        client = self.client or httpx.Client(timeout=settings.GOOGLE_TIMEOUT_SECONDS)
        close = self.client is None
        try:
            response = client.request(method, f"{settings.GOOGLE_API_BASE_URL.rstrip('/')}{path}", headers={"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"}, params=params, json=json_body)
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

    def gmail_search(self, *, query: str, max_results: int = 10, page_token: str | None = None) -> str:
        query = query.strip()
        if not query or len(query) > 500:
            raise GoogleToolError("Gmail query must contain 1-500 characters")
        if max_results <= 0 or max_results > settings.GOOGLE_MAX_RESULTS:
            raise GoogleToolError(f"max_results must be between 1 and {settings.GOOGLE_MAX_RESULTS}")
        payload = self._request("GET", "/gmail/v1/users/me/messages", scope=GMAIL_READ_SCOPE, params={"q": query, "maxResults": max_results, **({"pageToken": page_token} if page_token else {})})
        items = [{"id": str(item.get("id")), "thread_id": str(item.get("threadId"))} for item in payload.get("messages", [])[:max_results] if item.get("id")]
        return json.dumps({"query": query, "items": items, "next_page_token": payload.get("nextPageToken"), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_read(self, *, message_id: str, include_body: bool = False) -> str:
        if not message_id or len(message_id) > 200 or "/" in message_id:
            raise GoogleToolError("Invalid Gmail message ID")
        params = {"format": "full" if include_body else "metadata", "metadataHeaders": ["From", "To", "Subject", "Date"]}
        payload = self._request("GET", f"/gmail/v1/users/me/messages/{quote(message_id, safe='')}", scope=GMAIL_READ_SCOPE, params=params)
        headers_list = (payload.get("payload") or {}).get("headers") or []
        headers = {str(h.get("name", "")).lower(): str(h.get("value", "")) for h in headers_list if isinstance(h, dict)}
        compact = {
            "id": payload.get("id", message_id),
            "threadId": payload.get("threadId"),
            "from": headers.get("from", ""),
            "to": headers.get("to", ""),
            "subject": headers.get("subject", ""),
            "date": headers.get("date", ""),
            "snippet": str(payload.get("snippet", ""))[:500],
        }
        return json.dumps({"message": compact, "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_summarize(self, *, message_id: str) -> str:
        result = json.loads(self.gmail_read(message_id=message_id, include_body=True))
        payload = result.get("message", {}).get("payload", {})
        headers = {item.get("name", "").lower(): item.get("value", "") for item in payload.get("headers", [])}
        return json.dumps({"message_id": message_id, "subject": headers.get("subject"), "from": headers.get("from"), "summary": "Thread summary requires a configured summarization model; metadata and body were retrieved.", "retrieved_at": result.get("retrieved_at")}, separators=(",", ":"))

    def calendar_list(self, *, time_min: str, time_max: str | None = None, calendar_id: str = "primary", max_results: int = 10, page_token: str | None = None) -> str:
        self._validate_time(time_min)
        if time_max:
            self._validate_time(time_max)
        if max_results <= 0 or max_results > settings.GOOGLE_MAX_RESULTS:
            raise GoogleToolError(f"max_results must be between 1 and {settings.GOOGLE_MAX_RESULTS}")
        calendar_id = quote(calendar_id, safe="@._-")
        params = {"timeMin": time_min, "singleEvents": "true", "orderBy": "startTime", "maxResults": max_results}
        if time_max:
            params["timeMax"] = time_max
        if page_token:
            params["pageToken"] = page_token
        payload = self._request("GET", f"/calendar/v3/calendars/{calendar_id}/events", scope=CALENDAR_READ_SCOPE, params=params)
        return json.dumps({"calendar_id": calendar_id, "items": payload.get("items", [])[:max_results], "next_page_token": payload.get("nextPageToken"), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def calendar_freebusy(self, *, time_min: str, time_max: str, calendar_ids: list[str]) -> str:
        self._validate_time(time_min)
        self._validate_time(time_max)
        if not calendar_ids or len(calendar_ids) > 20 or any(not item or len(item) > 200 for item in calendar_ids):
            raise GoogleToolError("calendar_ids must contain 1-20 valid IDs")
        payload = self._request("POST", "/calendar/v3/freeBusy", scope=CALENDAR_FREEBUSY_SCOPE, json_body={"timeMin": time_min, "timeMax": time_max, "items": [{"id": item} for item in calendar_ids]})
        return json.dumps({"time_min": time_min, "time_max": time_max, "calendars": payload.get("calendars", {}), "retrieved_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_draft(self, *, to: str, subject: str, body: str, cc: str | None = None, bcc: str | None = None) -> str:
        raw = self._mime_message(to=to, subject=subject, body=body, cc=cc, bcc=bcc)
        payload = self._request("POST", "/gmail/v1/users/me/drafts", scope=GMAIL_COMPOSE_SCOPE, json_body={"message": {"raw": raw}})
        return json.dumps({"draft": payload, "created_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def gmail_send(self, *, to: str, subject: str, body: str, cc: str | None = None, bcc: str | None = None) -> str:
        raw = self._mime_message(to=to, subject=subject, body=body, cc=cc, bcc=bcc)
        payload = self._request("POST", "/gmail/v1/users/me/messages/send", scope=GMAIL_SEND_SCOPE, json_body={"raw": raw})
        return json.dumps({"message": payload, "sent_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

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
        self._validate_time(start)
        self._validate_time(end)
        body = {"summary": self._bounded(summary, 300), "start": {"dateTime": start}, "end": {"dateTime": end}}
        if description:
            body["description"] = self._bounded(description, 4000)
        body["attendees"] = [{"email": email} for email in self._emails(attendees or [])]
        params = {}
        if add_google_meet:
            body["conferenceData"] = {
                "createRequest": {
                    "requestId": str(uuid4()),
                    "conferenceSolutionKey": {"type": "hangoutsMeet"},
                }
            }
            params["conferenceDataVersion"] = 1
        payload = self._request(
            "POST",
            f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events",
            scope=CALENDAR_EVENTS_SCOPE,
            params=params or None,
            json_body=body,
        )
        return json.dumps(
            {
                "event": payload,
                "meet_link": payload.get("hangoutLink"),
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
    def _append_people_entries(entries: list[dict], contacts: list[dict], seen: set[str], source: str) -> None:
        for entry in entries:
            person = entry.get("person", entry) if isinstance(entry, dict) else {}
            if not isinstance(person, dict):
                continue
            names = person.get("names") or []
            emails = person.get("emailAddresses") or []
            phones = person.get("phoneNumbers") or []
            name = names[0].get("displayName", "") if names else ""
            email = emails[0].get("value", "") if emails else ""
            phone = phones[0].get("value", "") if phones else ""
            key = (email or phone or name).lower()
            if key and key not in seen:
                seen.add(key)
                contacts.append({"name": name, "email": email, "phone": phone, "source": source})

    def contacts_search(self, *, query: str = "", max_results: int = 20) -> str:
        """Search or list contacts across local workspace contacts.json, Google People API, and Gmail history."""
        raw_query = (query or "").strip()
        if len(raw_query) > 200:
            raise GoogleToolError("Contact search query must contain 0-200 characters")
        max_results = max(1, min(int(max_results or 20), 50))
        needle = raw_query.lower()
        list_all = needle in {"", "*", "all", "contacts", "list"}
        contacts: list[dict] = []
        seen: set[str] = set()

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
            key = (item.get("email") or item.get("phone") or item.get("name") or "").lower()
            if key and key not in seen:
                seen.add(key)
                contacts.append({
                    "name": item.get("name", ""),
                    "email": item.get("email", ""),
                    "phone": item.get("phone", ""),
                    "source": "local_contacts",
                })

        # 2. Google People API (connections list or My Contacts + Other Contacts search)
        if self.access_token and CONTACTS_READ_SCOPE in self.granted_scopes:
            client = self.client or httpx.Client(timeout=settings.GOOGLE_TIMEOUT_SECONDS)
            close = self.client is None
            try:
                if list_all:
                    resp = client.get(
                        "https://people.googleapis.com/v1/people/me/connections",
                        headers={"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"},
                        params={"pageSize": max_results, "personFields": "names,emailAddresses,phoneNumbers"},
                    )
                    if resp.status_code == 200:
                        self._append_people_entries(resp.json().get("connections", []), contacts, seen, "google_contacts")
                else:
                    for endpoint in (
                        "https://people.googleapis.com/v1/people:searchContacts",
                        "https://people.googleapis.com/v1/otherContacts:search",
                    ):
                        if len(contacts) >= max_results:
                            break
                        resp = client.get(
                            endpoint,
                            headers={"Authorization": f"Bearer {self.access_token}", "Accept": "application/json"},
                            params={"query": raw_query, "pageSize": min(max_results, 10), "readMask": "names,emailAddresses,phoneNumbers"},
                        )
                        if resp.status_code == 200:
                            source = "google_contacts" if "people:searchContacts" in endpoint else "google_other_contacts"
                            self._append_people_entries(resp.json().get("results", []), contacts, seen, source)
            except Exception:
                pass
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
                                key = hdr.lower()
                                if key not in seen:
                                    seen.add(key)
                                    contacts.append({"name": hdr, "email": hdr, "phone": "", "source": "gmail_history"})
            except Exception:
                pass

        limited = contacts[:max_results]
        return json.dumps(
            {
                "query": raw_query,
                "total_count": len(limited),
                "contacts": limited,
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
            },
            separators=(",", ":"),
        )

    def calendar_update(self, *, event_id: str, summary: str | None = None, start: str | None = None, end: str | None = None, calendar_id: str = "primary") -> str:
        if not event_id or "/" in event_id:
            raise GoogleToolError("Invalid Calendar event ID")
        body = {}
        if summary is not None:
            body["summary"] = self._bounded(summary, 300)
        if start:
            self._validate_time(start)
            body["start"] = {"dateTime": start}
        if end:
            self._validate_time(end)
            body["end"] = {"dateTime": end}
        if not body:
            raise GoogleToolError("At least one event field must be updated")
        payload = self._request("PATCH", f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events/{quote(event_id, safe='')}", scope=CALENDAR_EVENTS_SCOPE, json_body=body)
        return json.dumps({"event": payload, "updated_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def calendar_cancel(self, *, event_id: str, calendar_id: str = "primary") -> str:
        if not event_id or "/" in event_id:
            raise GoogleToolError("Invalid Calendar event ID")
        self._request("DELETE", f"/calendar/v3/calendars/{quote(calendar_id, safe='@._-')}/events/{quote(event_id, safe='')}", scope=CALENDAR_EVENTS_SCOPE)
        return json.dumps({"event_id": event_id, "cancelled": True, "cancelled_at": datetime.now(timezone.utc).isoformat()}, separators=(",", ":"))

    def calendar_draft(self, *, summary: str, start: str, end: str, calendar_id: str = "primary", description: str | None = None, attendees: list[str] | None = None) -> str:
        self._validate_time(start)
        self._validate_time(end)
        self._bounded(summary, 300)
        clean_attendees = self._emails(attendees or [])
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

    @staticmethod
    def _emails(values: list[str]) -> list[str]:
        if len(values) > 50 or any(not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value) for value in values):
            raise GoogleToolError("Attendees must contain valid email addresses")
        return values

    @classmethod
    def _mime_message(cls, *, to: str, subject: str, body: str, cc: str | None, bcc: str | None) -> str:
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
        return base64.urlsafe_b64encode(("\r\n".join(lines) + "\r\n\r\n" + clean_body).encode()).decode().rstrip("=")

    @staticmethod
    def _validate_time(value: str) -> None:
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise GoogleToolError("Time values must be ISO-8601 timestamps") from exc


@tool
def google_gmail_search(query: str, max_results: int = 10, page_token: str | None = None) -> str:
    """Search Gmail messages with the user's read-only OAuth grant."""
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
    """Send a Gmail message; always confirmation-gated by the executor."""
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
    """Create a Google Calendar event (with an automatic Google Meet video link by default); always confirmation-gated."""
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
    """Update a Calendar event; always confirmation-gated by the executor."""
    return GoogleWorkspaceService(granted_scopes={CALENDAR_EVENTS_SCOPE}).calendar_update(event_id=event_id, summary=summary, start=start, end=end, calendar_id=calendar_id)


@tool
def google_calendar_cancel(event_id: str, calendar_id: str = "primary") -> str:
    """Cancel a Calendar event; always confirmation-gated by the executor."""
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
