"""Tests for media-based subtitle polish passes (core/subtitle_polish.py)."""

import sys
from datetime import timedelta
from pathlib import Path

import numpy as np
import pytest
import srt as srt_lib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core import subtitle_polish as sp  # noqa: E402
from core.srt_writer import MAX_LINE_CHARS, MIN_CUE_SECONDS, MIN_GAP_SECONDS  # noqa: E402


def _timeline(sung_spans, duration=120.0):
    """Synthetic YAMNet logits: singing beats speech inside sung spans."""
    t = np.arange(0.48, duration, 0.48)
    sung = np.zeros_like(t, dtype=bool)
    for a, b in sung_spans:
        sung |= (t >= a) & (t <= b)
    speech = np.where(sung, -5.0, 3.0)
    singing = np.where(sung, -2.0, -8.0)
    music = np.where(sung, 1.5, -6.0)
    return t, speech, music, singing


def test_song_run_is_marked():
    tl = _timeline([(10, 25)])
    spans = [(10.5, 13), (14, 17), (18, 21), (40, 42)]
    assert sp.lyric_cues(tl, spans) == [True, True, True, False]


def test_lone_sung_cue_is_not_marked():
    """A single cheer over music is not a song."""
    tl = _timeline([(10, 12)])
    assert sp.lyric_cues(tl, [(10.2, 11.8), (50, 52)]) == [False, False]


def test_talking_over_music_is_not_marked():
    t = np.arange(0.48, 60, 0.48)
    tl = (t, np.full_like(t, 1.0), np.full_like(t, 2.5), np.full_like(t, -6.0))
    assert sp.lyric_cues(tl, [(5, 7), (8, 10), (11, 13)]) == [False, False, False]


def test_mark_lyric_text_one_line():
    assert sp.mark_lyric_text("Baby, baby, use me up.") == "♪ Baby, baby, use me up. ♪"


def test_mark_lyric_text_two_lines_within_limit():
    text = "I've been to paradise,\nbut I've never been to me."
    out = sp.mark_lyric_text(text)
    lines = out.split("\n")
    assert lines[0].startswith("♪ ") and lines[-1].endswith(" ♪")
    assert len(lines) == 2 and all(len(line) <= MAX_LINE_CHARS for line in lines)


def test_mark_lyric_text_idempotent():
    assert sp.mark_lyric_text("♪ La la ♪") == "♪ La la ♪"


def test_start_snaps_back_to_cut():
    out = sp.snap_to_shots([(10.4, 12.0)], [10.0])
    assert out[0][0] == pytest.approx(10.0)


def test_start_never_moves_much_later():
    out = sp.snap_to_shots([(10.0, 12.0)], [10.45])
    assert out[0][0] == pytest.approx(10.0)


def test_end_snaps_before_cut():
    out = sp.snap_to_shots([(10.0, 12.3)], [12.0])
    assert out[0][1] == pytest.approx(12.0 - MIN_GAP_SECONDS)
    out = sp.snap_to_shots([(10.0, 11.7)], [12.0])
    assert out[0][1] == pytest.approx(12.0 - MIN_GAP_SECONDS)


def test_snap_never_overlaps_or_shrinks_below_minimum():
    cues = [(10.0, 11.0), (11.1, 12.0)]
    out = sp.snap_to_shots(cues, [10.6, 11.3])
    assert out[0][1] <= out[1][0] - MIN_GAP_SECONDS + 1e-9
    for a, b in out:
        assert b - a >= MIN_CUE_SECONDS - 1e-9


def _write(tmp_path, cues):
    subs = [
        srt_lib.Subtitle(i, timedelta(seconds=a), timedelta(seconds=b), text)
        for i, (a, b, text) in enumerate(cues, 1)
    ]
    p = tmp_path / "x.eng.srt"
    p.write_text(srt_lib.compose(subs), encoding="utf-8")
    return p


def test_polish_srt_runs_enabled_passes(tmp_path, monkeypatch):
    p = _write(tmp_path, [(10.5, 13, "La la la"), (14, 17, "Na na na"), (40, 42, "Hello.")])
    monkeypatch.setattr(sp, "music_markers_enabled", lambda: True)
    monkeypatch.setattr(sp, "shot_changes_enabled", lambda: True)
    monkeypatch.setattr(sp, "music_timeline", lambda _a: _timeline([(10, 18)]))
    monkeypatch.setattr(sp, "detect_shot_changes", lambda _v: [39.8])
    stats = sp.polish_srt(p, tmp_path / "a.flac", tmp_path / "v.mkv")
    subs = list(srt_lib.parse(p.read_text()))
    assert stats == {"lyric_cues": 2, "shot_changes": 1, "cues_snapped": 1}
    assert subs[0].content == "♪ La la la ♪"
    assert subs[2].start.total_seconds() == pytest.approx(39.8)


def test_polish_srt_survives_pass_failure(tmp_path, monkeypatch):
    p = _write(tmp_path, [(1, 2, "Hello.")])
    before = p.read_text()
    monkeypatch.setattr(sp, "music_markers_enabled", lambda: True)
    monkeypatch.setattr(sp, "shot_changes_enabled", lambda: False)

    def boom(_a):
        raise RuntimeError("no model")

    monkeypatch.setattr(sp, "music_timeline", boom)
    assert sp.polish_srt(p, tmp_path / "a.flac", None) == {}
    assert p.read_text() == before


def test_music_markers_off_without_model(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "YAMNET_DIR", tmp_path)
    assert not sp.music_markers_enabled()
