#!/usr/bin/env python3
"""Path -> show/movie metadata extraction that feeds LLM keyterm prompts."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.media_metadata import (
    MediaMetadata,
    extract_media_metadata,
    format_metadata_for_prompt,
    get_show_or_movie_name,
)


def test_tv_episode_with_title():
    meta = extract_media_metadata(
        Path("/media/TV/Breaking Bad/Season 01/Breaking Bad - S01E05 - Gray Matter.mkv")
    )
    assert meta.to_dict() == {
        "media_type": "tv",
        "name": "Breaking Bad",
        "season": 1,
        "episode": 5,
        "episode_title": "Gray Matter",
        "year": None,
        "filename": "Breaking Bad - S01E05 - Gray Matter",
    }
    assert format_metadata_for_prompt(meta) == (
        'Show: "Breaking Bad"\nContext: Season 1, Episode 5: "Gray Matter"'
    )
    assert "S01E05" in repr(meta)


def test_tv_release_style_filename_uses_show_folder_name():
    meta = extract_media_metadata(
        Path("/media/TV/The Office (US)/Season 2/The.Office.S02E03.1080p.WEB-DL.mkv")
    )
    assert (meta.media_type, meta.name, meta.season, meta.episode) == (
        "tv",
        "The Office (US)",
        2,
        3,
    )
    assert meta.episode_title is None
    assert (
        format_metadata_for_prompt(meta) == 'Show: "The Office (US)"\nContext: Season 2, Episode 3'
    )


def test_tv_specials_season_zero():
    meta = extract_media_metadata(Path("/media/TV/Pioneer One/Specials/Pioneer One - S00E01.mkv"))
    assert (meta.media_type, meta.name, meta.season, meta.episode) == ("tv", "Pioneer One", 0, 1)


def test_movie_with_year():
    meta = extract_media_metadata(Path("/media/Movies/Inception (2010)/Inception (2010).mkv"))
    assert (meta.media_type, meta.name, meta.year) == ("movie", "Inception (2010)", "2010")
    assert format_metadata_for_prompt(meta) == 'Movie: "Inception (2010)"'
    assert get_show_or_movie_name(meta) == "Inception (2010)"


def test_movie_without_year_uses_folder_name():
    meta = extract_media_metadata(Path("/media/Movies/Tears of Steel/tears_of_steel.mp4"))
    assert (meta.media_type, meta.name, meta.year) == ("movie", "Tears of Steel", None)
    assert repr(meta) == "<MediaMetadata Movie: Tears of Steel>"


def test_prompt_format_for_show_without_episode_context():
    assert format_metadata_for_prompt(MediaMetadata("tv", "Pioneer One")) == 'Show: "Pioneer One"'


# --- episode_title_keyterms -------------------------------------------------

from core.media_metadata import episode_title_keyterms  # noqa: E402


def _title_terms(filename):
    return episode_title_keyterms(
        extract_media_metadata(Path("/media/tv/Party Down/Season 03") / filename)
    )


def test_title_keyterms_possessive_name():
    terms = _title_terms(
        "Party Down - S03E02 - Jack Botty's Delayed Post-Pandemic Surprise Party WEBDL-1080p.mkv"
    )
    assert terms[0] == "Jack Botty's Delayed Post-Pandemic Surprise Party"
    assert "Jack Botty" in terms


def test_title_keyterms_codes():
    assert "KSGY-95" in _title_terms(
        "Party Down - S03E04 - KSGY-95 Prizewinner's Luau WEBDL-1080p.mkv"
    )
    assert "PI2A" in _title_terms(
        "Party Down - S03E03 - First Annual PI2A Symposium WEBDL-1080p.mkv"
    )


def test_title_keyterms_generic_title_ignored():
    assert _title_terms("Party Down - S03E05 - Episode 5.mkv") == []
    assert _title_terms("Party Down - S03E05.mkv") == []


def test_quality_tags_never_become_title_keyterms():
    for tag in ("WEBRip-1080p", "WEBDL-1080p", "Bluray-2160p", "HDTV-720p", "WEB-DL", "DVD"):
        assert _title_terms(f"Party Down - S01E08 - Celebrate Ricky Sargulesh {tag}.mkv") == [
            "Celebrate Ricky Sargulesh"
        ]
