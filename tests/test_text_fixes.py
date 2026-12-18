"""Tests for word-level subtitle text fixes (core/text_fixes.py)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.asr_engine import NormalizedWord  # noqa: E402
from core.text_fixes import clean_words  # noqa: E402


def _w(text):
    return [
        NormalizedWord(word=t, start=i * 0.3, end=i * 0.3 + 0.25)
        for i, t in enumerate(text.split())
    ]


def _txt(words):
    return " ".join(w.word for w in words)


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.delenv("SUBTITLE_TEXT_FIXES", raising=False)
    monkeypatch.delenv("SUBTITLE_STUTTERS", raising=False)


@pytest.mark.parametrize(
    "raw,fixed",
    [
        ("Certified pre owned.", "Certified pre-owned."),
        ("a loyal audience of sci fi enthusiasts.", "a loyal audience of sci-fi enthusiasts."),
        ("He's DJ ing at a festival.", "He's DJing at a festival."),
        ("Send me an e mail.", "Send me an email."),
        ("Get an x ray, okay?", "Get an x-ray, okay?"),
        ("It's a non issue.", "It's a non-issue."),
        ("My co worker said so.", "My co-worker said so."),
    ],
)
def test_compounds_rejoined(raw, fixed):
    assert _txt(clean_words(_w(raw))) == fixed


def test_capitalised_prefix_is_left_alone():
    assert _txt(clean_words(_w("Ex Machina was good."))) == "Ex Machina was good."


def test_compound_keeps_timing_span():
    words = clean_words(_w("Certified pre owned."))
    assert words[1].start == pytest.approx(0.3) and words[1].end == pytest.approx(0.85)


@pytest.mark.parametrize(
    "raw,fixed",
    [
        ("40 people came.", "Forty people came."),
        ("Yes. 3 more minutes.", "Yes. Three more minutes."),
        ("1,000,000 views.", "One million views."),
        ("We got 1,000,000 views.", "We got a million views."),
        ("We got 2,000,000 views.", "We got two million views."),
        ("I have 40 dollars.", "I have 40 dollars."),
        ("1,234 is odd.", "1,234 is odd."),
    ],
)
def test_number_style(raw, fixed):
    assert _txt(clean_words(_w(raw))) == fixed


def test_text_fixes_can_be_disabled(monkeypatch):
    monkeypatch.setenv("SUBTITLE_TEXT_FIXES", "off")
    assert _txt(clean_words(_w("40 sci fi fans."))) == "40 sci fi fans."


def test_verbatim_stutter_hyphenated():
    assert _txt(clean_words(_w("I I I know that thing."))) == "I-I-I know that thing."


def test_verbatim_keeps_punctuated_stutter():
    assert _txt(clean_words(_w("I, I, I want it."))) == "I, I, I want it."


def test_clean_stutters(monkeypatch):
    monkeypatch.setenv("SUBTITLE_STUTTERS", "clean")
    assert _txt(clean_words(_w("I, I, I want it."))) == "I want it."
    assert _txt(clean_words(_w("Sorry. I I, this was bad."))) == "Sorry. I, this was bad."


@pytest.mark.parametrize("mode", ["verbatim", "clean"])
def test_emphatic_repeats_always_kept(monkeypatch, mode):
    monkeypatch.setenv("SUBTITLE_STUTTERS", mode)
    assert _txt(clean_words(_w("No, no, no."))) == "No, no, no."
    assert _txt(clean_words(_w("Wait, wait, wait, what?"))) == "Wait, wait, wait, what?"
