"""Tests for scripts/subtitle_benchmark.py."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import subtitle_benchmark as sb  # noqa: E402

REF = """1
00:00:01,000 --> 00:00:02,000
[DOOR SLAMS]
KYLE: Hello there.

2
00:00:02,500 --> 00:00:04,000
- How are you?
- Fine, thanks.
"""


def test_identical_text_scores_perfectly(tmp_path):
    ours = tmp_path / "ours.srt"
    ref = tmp_path / "ref.srt"
    ours.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\nHello there.\n\n"
        "2\n00:00:02,500 --> 00:00:04,000\n-How are you?\n-Fine, thanks.\n"
    )
    ref.write_text(REF)
    r = sb.compare(ours, ref)
    assert r["wer"] == 0
    assert r["break_f1"] == pytest.approx(1.0)
    assert r["offset"] == pytest.approx(0, abs=0.05)


def test_offset_and_word_errors(tmp_path):
    ours = tmp_path / "ours.srt"
    ref = tmp_path / "ref.srt"
    ours.write_text(
        "1\n00:00:02,000 --> 00:00:03,000\nHello there.\n\n"
        "2\n00:00:03,500 --> 00:00:05,000\nHow are we? Fine, thanks.\n"
    )
    ref.write_text(REF)
    r = sb.compare(ours, ref)
    assert r["offset"] == pytest.approx(1.0, abs=0.05)
    assert r["wer"] == pytest.approx(1 / 7)


def test_normalisation_strips_sdh_and_speakers():
    assert sb._norm_words("[DOOR SLAMS]\nKYLE: Hello, there! ♪") == ["hello", "there"]
    assert sb._norm_words("- Sci-fi, two") == ["sci", "fi", "2"]
