"""Supercell API: profile, troop, hero and spell levels, clan, and war data.
It does NOT give builder timers, resources, base layout or replays."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from urllib.parse import quote

import requests

from ..config import settings


class CocApiError(Exception):
    pass


def _get(path: str) -> dict:
    if not settings.COC_API_TOKEN:
        raise CocApiError("COC_API_TOKEN is not set in .env (get one at developer.clashofclans.com)")
    r = requests.get(f"{settings.COC_API_URL}{path}", timeout=15,
                     headers={"Authorization": f"Bearer {settings.COC_API_TOKEN}", "Accept": "application/json"})
    if r.status_code == 403:
        raise CocApiError("Supercell API refused the key (403). Keys are locked to your IP address; "
                          "create a key for your current IP at developer.clashofclans.com")
    if r.status_code == 404:
        raise CocApiError("Not found (404). Check the tag")
    if r.status_code != 200:
        raise CocApiError(f"Supercell API error {r.status_code}: {r.text[:200]}")
    return r.json()


def _tag(tag: str) -> str:
    tag = tag.strip().upper()
    if not tag.startswith("#"):
        tag = "#" + tag
    return quote(tag, safe="")


def parse_time(s: Optional[str]) -> Optional[str]:
    if not s:
        return None
    return datetime.strptime(s, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")


def player(tag: str) -> dict:
    """Returns the fields the bot uses, each labeled source=api."""
    d = _get(f"/players/{_tag(tag)}")
    home = lambda items: {i["name"]: i["level"] for i in items if i.get("village") == "home"}  # noqa: E731
    return {
        "name": d.get("name"),
        "town_hall_level": d.get("townHallLevel"),
        "clan_tag": (d.get("clan") or {}).get("tag"),
        "unlocked": {
            "troops": home(d.get("troops", [])),
            "spells": home(d.get("spells", [])),
            "heroes": home(d.get("heroes", [])),
        },
        "source": "api",
    }


def current_war(clan_tag: str) -> dict:
    d = _get(f"/clans/{_tag(clan_tag)}/currentwar")
    return {"state": d.get("state"), "preparation_start": parse_time(d.get("preparationStartTime")),
            "start": parse_time(d.get("startTime")), "end": parse_time(d.get("endTime")), "source": "api"}


def cwl_group(clan_tag: str) -> Optional[dict]:
    try:
        d = _get(f"/clans/{_tag(clan_tag)}/currentwar/leaguegroup")
    except CocApiError:
        return None
    return {"state": d.get("state"), "season": d.get("season"), "rounds": len(d.get("rounds", [])), "source": "api"}
