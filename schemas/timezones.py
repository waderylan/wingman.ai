"""Explicit clock zones in owner-authored requests; storage zones remain unchanged."""

import re
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones


@lru_cache(maxsize=1)
def zone_names() -> list[tuple[str, str]]:
    aliases = {"Pacific time": "America/Los_Angeles", "Pacific": "America/Los_Angeles",
               "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles", "PT": "America/Los_Angeles",
               "Eastern time": "America/New_York", "Eastern": "America/New_York", "EST": "America/New_York",
               "EDT": "America/New_York", "ET": "America/New_York", "Mountain time": "America/Denver",
               "MST": "America/Denver", "MDT": "America/Denver", "Central time": "America/Chicago",
               "CST": "America/Chicago", "CDT": "America/Chicago", "UTC": "UTC", "GMT": "UTC"}
    cities = {}
    for zone in sorted(available_timezones()):
        if "/" not in zone or zone.startswith(("Etc/", "posix/", "right/")):
            continue
        aliases[zone] = zone
        city = zone.rsplit("/", 1)[-1].replace("_", " ")
        cities.setdefault(city, []).append(zone)
    aliases.update({city: matches[0] for city, matches in cities.items() if len(matches) == 1})
    return sorted(aliases.items(), key=lambda item: len(item[0]), reverse=True)


def explicit_zone(text: str) -> ZoneInfo | None:
    for name, zone in zone_names():
        if re.search(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", text, re.I):
            return ZoneInfo(zone)
    return None
