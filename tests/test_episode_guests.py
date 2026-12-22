#!/usr/bin/env python3
"""Episode guest lookup: matching rules and credit filtering, against canned TVmaze replies."""

import pytest

from core import episode_guests
from core.episode_guests import episode_guest_keyterms
from core.media_metadata import MediaMetadata

GUESTS = [
    {"character": {"name": "Ethan Sommers"}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Bartender"}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Billie's Nurse"}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Teen with Cast"}, "person": {"name": "Some Actor"}},
    {"character": {"name": 'Jimmy "Cicero" Kalinowski'}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Party Guest #2"}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Nurse Trish"}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Muki / Zoltan"}, "person": {"name": "Some Actor"}},
    {"character": {"name": "Katie Couric"}, "person": {"name": "Katie Couric"}, "self": True},
]


def _show(id, name, premiered):
    return {"show": {"id": id, "name": name, "premiered": premiered}}


@pytest.fixture
def tvmaze(monkeypatch):
    replies = {
        "/search/shows": [_show(1, "Hacks", "2021-05-13"), _show(2, "Life Hacks", "2021-01-01")],
        "/shows/1/episodebynumber": {"id": 10, "name": "A Slippery Slope"},
        "/episodes/10/guestcast": GUESTS,
    }
    monkeypatch.setattr(episode_guests, "_get", lambda path, params=(): replies.get(path))
    return replies


def _meta(name="Hacks (2021)", title="A Slippery Slope", **kw):
    return MediaMetadata("tv", name, season=4, episode=9, episode_title=title, **kw)


def test_named_guests_are_kept_and_unnamed_parts_dropped(tvmaze):
    assert episode_guest_keyterms(_meta()) == [
        "Ethan Sommers",
        "Jimmy Kalinowski",
        "Cicero",
        "Nurse Trish",
        "Muki",
        "Zoltan",
        "Katie Couric",
    ]


def test_wrong_year_gives_nothing(tvmaze):
    assert episode_guest_keyterms(_meta(name="Hacks (1999)")) == []


def test_different_episode_title_gives_nothing(tvmaze):
    assert episode_guest_keyterms(_meta(title="The Click")) == []


def test_same_name_shows_are_told_apart_by_episode_title(tvmaze):
    tvmaze["/search/shows"] = [_show(3, "Hacks", "1999-01-01"), _show(1, "Hacks", "2021-05-13")]
    tvmaze["/shows/3/episodebynumber"] = {"id": 30, "name": "Pilot"}
    assert "Ethan Sommers" in episode_guest_keyterms(_meta(name="Hacks"))
    # With only a placeholder title there is nothing to tell them apart
    assert episode_guest_keyterms(_meta(name="Hacks", title="Episode 9")) == []


def test_lookup_failure_is_quiet(monkeypatch):
    def boom(*a, **k):
        raise OSError("no network")

    monkeypatch.setattr(episode_guests, "_get", boom)
    assert episode_guest_keyterms(_meta()) == []


def test_films_are_not_looked_up(monkeypatch):
    monkeypatch.setattr(episode_guests, "_get", lambda *a, **k: pytest.fail("looked up"))
    assert episode_guest_keyterms(MediaMetadata("movie", "Ghost World (2001)")) == []


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("EPISODE_GUESTS", raising=False)
    assert not episode_guests.episode_guests_enabled()
