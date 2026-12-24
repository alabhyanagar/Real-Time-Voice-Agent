"""Reminder + daily-briefing tools.

Reminders are durable (SQLite) and fire in-app: spoken/shown while the app
is open, shown as overdue on next connect if it was closed. No OS
notification is claimed. Briefing aggregates today's calendar, unread
mail, weather (only if a city is known/configured), and reminders; each
section is honest when its source is not connected.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from langchain_core.tools import tool

from backend.core.config import settings
from backend.memory.reminders import format_due, get_reminder_store, user_zone
from backend.tools.context import current_tool_context

_BRIEFING_MAX_CHARS = 3500


def _identity() -> tuple[str, str]:
    context = current_tool_context.get()
    user_id = context.user_id if context else "anonymous"
    tenant_id = (getattr(context, "tenant_id", "") or user_id) if context else user_id
    return user_id, tenant_id


@tool
async def reminder_create(text: str, when: str) -> str:
    """Create a reminder: text = what to remind about, when = as the user said it ('in ten seconds', 'in 30 minutes', 'at 6 pm', 'tomorrow at 10 am', ISO). Local timezone. Fires in-app only."""
    user_id, tenant_id = _identity()
    return json.dumps(get_reminder_store().create(user_id, tenant_id, text, when),
                      separators=(",", ":"))


@tool
async def reminder_list() -> str:
    """List pending reminders with due times ('what are my reminders')."""
    user_id, tenant_id = _identity()
    reminders = get_reminder_store().list_reminders(user_id, tenant_id)
    return json.dumps(
        {"reminders": reminders, "count": len(reminders),
         "message": ("You have no pending reminders." if not reminders else
                     "Pending reminders: " + "; ".join(
                         f"{r['text']} ({r['due']})" for r in reminders))},
        separators=(",", ":"))


@tool
async def reminder_cancel(query: str) -> str:
    """Cancel a pending reminder matching query (its text or id). Confirmation-gated. Not a calendar event."""
    user_id, tenant_id = _identity()
    return json.dumps(get_reminder_store().cancel(user_id, tenant_id, query),
                      separators=(",", ":"))


def _calendar_section(service, start: datetime, end: datetime) -> dict:
    try:
        payload = json.loads(service.calendar_list(
            time_min=start.isoformat(), time_max=end.isoformat(), max_results=10))
    except Exception as exc:
        return {"status": "unavailable", "message": f"Calendar unavailable: {exc}"}
    events = []
    for item in payload.get("items", []):
        start_info = item.get("start", {}) or {}
        when = start_info.get("dateTime") or start_info.get("date") or ""
        label = when
        try:
            parsed = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
            label = parsed.astimezone(user_zone()[0]).strftime("%I:%M %p").lstrip("0")
        except ValueError:
            pass
        events.append({"title": str(item.get("summary") or "(No title)")[:120],
                       "starts": label})
    return {"status": "ok", "count": len(events), "events": events,
            "message": ("No events today." if not events else
                        f"{len(events)} event(s) today: " + "; ".join(
                            f"{e['title']} at {e['starts']}" for e in events))}


def _mail_section(service) -> dict:
    try:
        payload = json.loads(service.gmail_inbox_summary(max_results=5, unread_only=True))
    except Exception as exc:
        return {"status": "unavailable", "message": f"Email unavailable: {exc}"}
    items = [{"from": str(i.get("from", ""))[:80],
              "subject": str(i.get("subject", ""))[:120],
              "gist": str(i.get("gist", ""))[:140],
              "urgent": bool(i.get("urgent"))} for i in payload.get("items", [])[:5]]
    return {"status": "ok", "unread_count_shown": len(items), "items": items,
            "message": ("No unread email." if not items else
                        f"{len(items)} unread email(s) shown, urgent first: " + "; ".join(
                            f"{i['from']} — {i['subject']}" for i in items))}


def _weather_section(city: str) -> dict:
    city = (city or getattr(settings, "USER_CITY", "") or "").strip()
    if not city:
        return {"status": "not_configured",
                "message": "Weather skipped: no city known. Set USER_CITY in .env or say 'briefing for <city>'."}
    try:
        from backend.tools.web_tools import WebService
        return {"status": "ok", "city": city, "message": WebService().weather(city=city)[:300]}
    except Exception as exc:
        return {"status": "unavailable", "city": city, "message": f"Weather unavailable: {exc}"}


def build_daily_briefing(user_id: str, tenant_id: str, city: str = "",
                         google_service=None, now: datetime | None = None) -> dict:
    zone, tz_name = user_zone()
    now = now.astimezone(zone) if now else datetime.now(zone)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    if google_service is None:
        from backend.tools.google_tools import GoogleWorkspaceService
        google_service = GoogleWorkspaceService()
    store = get_reminder_store()
    pending = store.list_reminders(user_id, tenant_id)
    overdue = [r for r in pending if r["due_at"] <= now.timestamp()]
    upcoming = [r for r in pending if now.timestamp() < r["due_at"] < end.timestamp()]
    reminder_section = {
        "status": "ok", "overdue": overdue, "upcoming_today": upcoming,
        "message": ("No reminders due or upcoming today." if not overdue and not upcoming else
                    "; ".join([f"Overdue: {r['text']} ({r['due']})" for r in overdue] +
                              [f"Reminder {r['due']}: {r['text']}" for r in upcoming])),
    }
    sections = {
        "calendar": _calendar_section(google_service, start, end),
        "email": _mail_section(google_service),
        "weather": _weather_section(city),
        "reminders": reminder_section,
    }
    briefing = (f"Daily briefing for {now:%A %d %B} ({tz_name}). "
                f"Calendar: {sections['calendar']['message']} "
                f"Email: {sections['email']['message']} "
                f"Weather: {sections['weather']['message']} "
                f"Reminders: {reminder_section['message']}")
    return {"date": now.date().isoformat(), "timezone": tz_name,
            "sections": sections, "briefing": briefing[:_BRIEFING_MAX_CHARS],
            "guidance": "Speak the briefing sections in order, briefly. Sections marked "
                        "unavailable/not_configured must be reported honestly, never invented. "
                        "Weather is integrated: if weather is not_configured, say set "
                        "USER_CITY in .env or name a city; never claim no weather integration."}


@tool
async def daily_briefing(city: str = "") -> str:
    """Daily briefing: today's calendar, unread important mail, weather (city if given/configured), due/upcoming reminders. Honest per-section if not connected."""
    user_id, tenant_id = _identity()
    return json.dumps(build_daily_briefing(user_id, tenant_id, city=city),
                      separators=(",", ":"))
