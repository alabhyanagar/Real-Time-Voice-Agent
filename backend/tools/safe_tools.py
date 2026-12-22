"""Small deterministic tools suitable for the first tool-calling milestone."""

from datetime import datetime, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from langchain_core.tools import tool


@tool
def calculate(
    operation: Literal["add", "subtract", "multiply", "divide", "percent_of"],
    left: float,
    right: float,
) -> str:
    """Perform arithmetic. For "17 percent of 8450" use percent_of, left=17, right=8450.
    Spoken digit sequences are place-value digits: "eight four five zero" is 8450, not 845000.
    """
    if operation == "add":
        result = left + right
    elif operation == "subtract":
        result = left - right
    elif operation == "multiply":
        result = left * right
    elif operation == "percent_of":
        result = left * right / 100.0
    elif operation == "divide":
        if right == 0:
            return "Error: division by zero is not allowed."
        result = left / right
    else:  # Literal validation prevents this for model-generated calls.
        return "Error: unsupported operation."
    return f"{result:g}"


@tool
def get_current_time(timezone_name: str = "UTC") -> str:
    """Return the current time in an IANA timezone such as Asia/Kolkata or UTC."""
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        return f"Error: unknown timezone '{timezone_name}'. Use an IANA timezone name."
    return datetime.now(timezone.utc).astimezone(zone).isoformat(timespec="seconds")


def _parse_moment(value: str, zone: ZoneInfo) -> datetime:
    text = value.strip()
    if text.lower() in {"now", "current time", "today"}:
        return datetime.now(zone)
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)


@tool
def time_difference(start: str, end: str, timezone_name: str = "") -> str:
    """Exact difference between two datetimes. Use for 'how long until/how much time is left'.
    Pass start='now' and end as ISO-8601 from the calendar tool (e.g. 2026-12-23T10:00:00+05:30).
    Never compute time differences mentally."""
    from backend.core.config import settings

    tz_name = timezone_name or getattr(settings, "USER_TIMEZONE", "Asia/Kolkata") or "Asia/Kolkata"
    try:
        zone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return f"Error: unknown timezone '{tz_name}'."
    try:
        start_dt = _parse_moment(start, zone)
        end_dt = _parse_moment(end, zone)
    except ValueError:
        return "Error: datetimes must be ISO-8601 (e.g. 2026-12-23T10:00:00+05:30) or 'now'."
    seconds = (end_dt - start_dt).total_seconds()
    sign = "from now" if seconds >= 0 else "ago"
    total_minutes = round(abs(seconds) / 60)
    days, rem = divmod(total_minutes, 24 * 60)
    hours, minutes = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} day{'s' if days != 1 else ''}")
    if hours or days:
        parts.append(f"{hours} hour{'s' if hours != 1 else ''}")
    parts.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    human = " ".join(parts)
    return (
        f"{human} {sign} (start {start_dt.isoformat(timespec='seconds')}, "
        f"end {end_dt.isoformat(timespec='seconds')}, timezone {tz_name}, "
        f"total_minutes={total_minutes if seconds >= 0 else -total_minutes})"
    )
