#!/usr/bin/env python3
"""
Guest character names for one episode, looked up on TVmaze (tvmaze.com, CC BY-SA).

A show-wide keyterm list misses one-off characters. With ``EPISODE_GUESTS=on``
the worker adds them for the episode being transcribed. Off by default because
it sends the show's title to tvmaze.com.

Wrong names are worse than none, so guests are only returned when the show
name, the year (if the folder has one) and the episode title all agree. Any
failure returns an empty list: a lookup must never fail a transcription.
"""

import difflib
import logging
import os
import re
from functools import lru_cache
from typing import Any, Dict, List, Optional

from core.media_metadata import MediaMetadata, is_generic_episode_title

logger = logging.getLogger(__name__)

API_ROOT = "https://api.tvmaze.com"
TIMEOUT = 5
MAX_GUEST_KEYTERMS = 25
_MAX_SAME_NAME_SHOWS = 3
_MIN_TITLE_SIMILARITY = 0.75

# Credits that describe a part rather than name a character ("Bartender",
# "Nurse 2", "Billie's Nurse"). A credit is dropped when its last word is one of these.
_ROLE_WORDS = frozenset(
    """
    a an and the of in at on with to for from old older young younger little big male female
    actor actress agent announcer anchor assistant audience baby barista bartender boss bouncer
    boy bride brother businessman butler caller cashier caterer chaplain chef child clerk client coach
    contestant cook cop couple customer dad dancer daughter detective director doctor doorman
    driver editor emcee employee executive extra farmer father fan friend gentleman girl groom
    guard guest guy her him himself herself host hostess husband impersonator interviewer judge kid lady
    lawyer lead maid man manager member men model mom mother musician narrator neighbor
    neighbour nurse officer owner paramedic party passenger patient patron pedestrian person
    photographer pilot police policeman priest producer professor receptionist reporter
    rabbi salesman saleswoman secretary security server sister singer soldier son staff stranger
    student teacher teen teenager them therapist they tourist various victim voice voices waiter
    waitress wife woman women worker writer
    """.split()
)


def episode_guests_enabled() -> bool:
    return os.environ.get("EPISODE_GUESTS", "off").strip().lower() in ("1", "true", "yes", "on")


@lru_cache(maxsize=256)
def _get(path: str, params: tuple = ()) -> Any:
    """GET a TVmaze endpoint. Successful replies are cached, so a season shares its lookups."""
    import requests

    resp = requests.get(
        f"{API_ROOT}{path}",
        params=dict(params),
        headers={"User-Agent": "subgeneratorr"},
        timeout=TIMEOUT,
    )
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.json()


def _norm(text: str) -> str:
    return " ".join(
        re.findall(r"\w+", re.sub(r"['’]", "", text or "").replace("&", " and ").lower())
    )


def _titles_match(ours: str, theirs: str) -> bool:
    a, b = _norm(ours), _norm(theirs)
    return bool(a and b) and difflib.SequenceMatcher(None, a, b).ratio() >= _MIN_TITLE_SIMILARITY


def _find_episode(metadata: MediaMetadata) -> Optional[Dict]:
    """The TVmaze episode for this file, or None unless the match is certain."""
    year_match = re.search(r"\((\d{4})\)", metadata.name)
    year = year_match.group(1) if year_match else None
    name = re.sub(r"\s*\([^)]*\)", "", metadata.name).strip()  # "(2021)", "(US)"

    shows = [r["show"] for r in _get("/search/shows", (("q", name),)) or []]
    shows = [s for s in shows if _norm(s.get("name")) == _norm(name)]
    if year:
        shows = [s for s in shows if (s.get("premiered") or "").startswith(year)]

    title = metadata.episode_title
    if is_generic_episode_title(title):
        # Nothing to check the episode against: only safe if the show is unambiguous
        if len(shows) != 1:
            return None
        title = None

    params = (("season", metadata.season), ("number", metadata.episode))
    for show in shows[:_MAX_SAME_NAME_SHOWS]:
        episode = _get(f"/shows/{show['id']}/episodebynumber", params)
        if episode and (title is None or _titles_match(title, episode.get("name"))):
            return episode
    return None


def _names_from_credit(credit: Dict) -> List[str]:
    """Spoken names in one guest credit; [] for unnamed parts."""
    if credit.get("self"):
        raw = (credit.get("person") or {}).get("name") or ""
    else:
        raw = (credit.get("character") or {}).get("name") or ""
    names = []
    for part in raw.split("/"):
        part = re.sub(r"\([^)]*\)", "", part).strip()
        words = part.split()
        if not words or len(words) > 4 or re.search(r"[#\d]", part):
            continue
        if not words[0][0].isupper() and words[0][0].isascii():
            continue
        if re.sub(r"\W", "", words[-1].lower()) in _ROLE_WORDS or "with" in words:
            continue
        # 'Jimmy "Cicero" Kalinowski' is spoken as either name
        nicknames = re.findall(r'["“]([^"”]+)["”]', part)
        names.append(" ".join(re.sub(r'["“][^"”]+["”]', " ", part).split()) or nicknames[0])
        names.extend(nicknames)
    return names


def episode_guest_keyterms(metadata: MediaMetadata) -> List[str]:
    """Guest character names for this episode ([] for films, uncertain matches and failures)."""
    if metadata.media_type != "tv" or metadata.season is None or metadata.episode is None:
        return []
    try:
        episode = _find_episode(metadata)
        if not episode:
            logger.info("No certain TVmaze match for %r: no guest keyterms", metadata)
            return []
        credits = _get(f"/episodes/{episode['id']}/guestcast") or []
        names = [name for credit in credits for name in _names_from_credit(credit)]
    except Exception as e:
        logger.warning("Guest lookup failed for %r: %s", metadata, e)
        return []
    unique = {}
    for name in names:
        unique.setdefault(name.lower(), name)
    return list(unique.values())[:MAX_GUEST_KEYTERMS]
