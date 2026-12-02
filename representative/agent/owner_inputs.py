"""Interpret owner-supplied record identities and local times before personal tool execution."""

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from representative.agent.loop import ToolInputError

TENTATIVE_WORDS = re.compile(r"\b(tentative(ly)?|pencil(led)? (it )?in)\b",
                             re.IGNORECASE)

MARKDOWN = re.compile(r"\*\*|__|`|^#+\s*", re.MULTILINE)

EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]")


def owner_time(value, zone: ZoneInfo, *, trust_offset: bool = False) -> datetime:
    """Model tool arguments are wall-clock times in the owner's zone; model offsets are untrusted."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise ToolInputError(f"{value!r} is not an ISO 8601 date-time such as 2030-01-12T14:00")
    if trust_offset and parsed.tzinfo is not None:
        return parsed.astimezone(zone)
    return parsed.replace(tzinfo=zone)


def next_days(now: datetime) -> str:
    """The coming two weeks as weekday and date, so relative dates resolve without date arithmetic."""
    return ", ".join(f"{d:%a %Y-%m-%d}" for d in (now + timedelta(days=i) for i in range(1, 15)))


def owner_says_tentative(text: str) -> bool:
    return bool(TENTATIVE_WORDS.search(text))


def named_note(text: str) -> tuple[str, str | None] | None:
    """Bind an explicit note title and colon-delimited body to the owner's current words."""
    match = re.match(
        r"(?:please\s+)?(?:save|create|add|write|make)\s+(?:me\s+)?(?:a\s+)?(?:new\s+)?note\s+"
        r"(?:titled|named|called)\s+(?:\"([^\"\n]+)\"|'([^'\n]+)'|“([^”\n]+)”|([^:\n\"“]+)(?=:))([\s\S]*)$",
        text.strip(), re.IGNORECASE)
    if match is None:
        return None
    title = next(part for part in match.groups()[:4] if part is not None).strip()
    remainder = match.group(5).strip()
    return (title, remainder[1:].strip() if remainder.startswith(":") else None) if title else None


def plain(text: str) -> str:
    return EMOJI.sub("", MARKDOWN.sub("", text)).strip()
