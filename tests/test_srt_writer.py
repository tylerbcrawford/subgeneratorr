"""Tests for the native SRT writer (core/srt_writer.py) — cue segmentation policy."""

import sys
from pathlib import Path

import pytest
import srt as srt_lib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.asr_engine import NormalizedResult, NormalizedSegment, NormalizedWord
from core.srt_writer import (
    MAX_CUE_SECONDS,
    MAX_LINE_CHARS,
    MAX_LINES,
    MIN_CUE_SECONDS,
    MIN_GAP_SECONDS,
    TARGET_CPS,
    build_srt,
    deepgram_to_normalized,
    write_normalized_srt,
)


def _words(spec):
    """spec: list of (word, start, end)"""
    return [NormalizedWord(word=w, start=s, end=e) for w, s, e in spec]


def _seg(start, end, text, words=None):
    return NormalizedSegment(start=start, end=end, text=text, words=words or [])


# ---------------------------------------------------------------------------
# Golden file: exact byte output for a fixed fixture
# ---------------------------------------------------------------------------

GOLDEN_RESULT = NormalizedResult(
    segments=[
        _seg(
            0.0,
            2.0,
            "Hello there.",
            _words([("Hello", 0.0, 1.0), ("there.", 1.2, 2.0)]),
        ),
        _seg(
            3.0,
            8.4,
            "One two three four five six seven eight",
            _words(
                [
                    ("One", 3.0, 3.4),
                    ("two", 3.5, 3.9),
                    ("three", 4.0, 4.4),
                    ("four", 4.5, 4.9),
                    ("five", 5.0, 5.4),
                    ("six", 5.5, 5.9),
                    # 1.6s gap — must split here
                    ("seven", 7.5, 7.9),
                    ("eight", 8.0, 8.4),
                ]
            ),
        ),
        _seg(
            10.0,
            14.4,
            "This is a considerably longer sentence that needs wrapping.",
            _words(
                [
                    ("This", 10.0, 10.4),
                    ("is", 10.5, 10.9),
                    ("a", 11.0, 11.4),
                    ("considerably", 11.5, 11.9),
                    ("longer", 12.0, 12.4),
                    ("sentence", 12.5, 12.9),
                    ("that", 13.0, 13.4),
                    ("needs", 13.5, 13.9),
                    ("wrapping.", 14.0, 14.4),
                ]
            ),
        ),
    ],
    detected_language="en",
)

GOLDEN_SRT = """\
1
00:00:00,000 --> 00:00:02,000
Hello there.

2
00:00:03,000 --> 00:00:05,900
One two three four five six

3
00:00:07,500 --> 00:00:08,400
seven eight

4
00:00:10,000 --> 00:00:14,400
This is a considerably longer sentence
that needs wrapping.

"""


def test_golden_file_exact_output():
    assert build_srt(GOLDEN_RESULT) == GOLDEN_SRT


# ---------------------------------------------------------------------------
# Policy: line length + line count
# ---------------------------------------------------------------------------


def _cues(text):
    return list(srt_lib.parse(text))


def test_no_line_exceeds_max_chars_and_two_lines():
    words = []
    t = 0.0
    for i in range(30):
        words.append((f"word{i:02d}", t, t + 0.25))
        t += 0.3
    result = NormalizedResult(
        segments=[_seg(0.0, t, " ".join(w for w, _, _ in words), _words(words))]
    )
    for cue in _cues(build_srt(result)):
        lines = cue.content.split("\n")
        assert len(lines) <= MAX_LINES
        for line in lines:
            assert len(line) <= MAX_LINE_CHARS


def test_overlong_single_word_is_not_broken():
    long_word = "Donaudampfschifffahrtsgesellschaftskapitän!"  # > 42 chars
    result = NormalizedResult(segments=[_seg(0.0, 2.0, long_word, _words([(long_word, 0.0, 2.0)]))])
    cues = _cues(build_srt(result))
    assert cues[0].content == long_word


# ---------------------------------------------------------------------------
# Policy: max duration + gap splitting
# ---------------------------------------------------------------------------


def test_long_segment_splits_on_duration():
    words = []
    for i in range(20):
        start = i * 0.5
        words.append((f"w{i:02d}", start, start + 0.4))
    result = NormalizedResult(
        segments=[_seg(0.0, 9.9, " ".join(w for w, _, _ in words), _words(words))]
    )
    cues = _cues(build_srt(result))
    assert len(cues) == 2
    for cue in cues:
        assert (cue.end - cue.start).total_seconds() <= MAX_CUE_SECONDS


def test_gap_splits_cue():
    result = NormalizedResult(
        segments=[
            _seg(
                0.0,
                5.0,
                "before after",
                _words([("before", 0.0, 1.0), ("after", 4.0, 5.0)]),
            )
        ]
    )
    cues = _cues(build_srt(result))
    assert len(cues) == 2
    assert cues[0].content == "before"
    assert cues[1].content == "after"


def test_sentence_punctuation_splits_cue():
    result = NormalizedResult(
        segments=[
            _seg(
                0.0,
                4.0,
                "First sentence. Second one",
                _words(
                    [
                        ("First", 0.0, 0.5),
                        ("sentence.", 0.6, 1.0),
                        ("Second", 1.2, 1.7),
                        ("one", 1.8, 4.0),
                    ]
                ),
            )
        ]
    )
    cues = _cues(build_srt(result))
    assert len(cues) == 2
    assert cues[0].content == "First sentence."


# ---------------------------------------------------------------------------
# Policy: minimum duration
# ---------------------------------------------------------------------------


def test_short_cue_extended_to_min_duration():
    result = NormalizedResult(segments=[_seg(0.0, 0.3, "Hi.", _words([("Hi.", 0.0, 0.3)]))])
    cues = _cues(build_srt(result))
    assert (cues[0].end - cues[0].start).total_seconds() == pytest.approx(MIN_CUE_SECONDS, abs=1e-3)


def test_flash_cue_folds_into_next():
    """A cue that can't stay up for the minimum before the next starts is merged."""
    result = NormalizedResult(
        segments=[
            _seg(0.0, 0.3, "Hi.", _words([("Hi.", 0.0, 0.3)])),
            _seg(0.5, 2.0, "Bye now.", _words([("Bye", 0.5, 1.0), ("now.", 1.1, 2.0)])),
        ]
    )
    cues = _cues(build_srt(result))
    assert len(cues) == 1
    assert cues[0].content == "Hi. Bye now."


def test_min_duration_extension_bounded_by_next_cue():
    long_next = (
        "This next sentence is far too long to share a single cue with the short "
        "greeting that came just before it."
    )
    words = [("Hi.", 0.0, 0.3)] + [
        (w, 0.6 + i * 0.3, 0.85 + i * 0.3) for i, w in enumerate(long_next.split())
    ]
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0.0, 6.0, "", _words(words))])))
    assert cues[0].content == "Hi."
    assert cues[0].end <= cues[1].start


# ---------------------------------------------------------------------------
# Policy: readability (sentence grouping, line breaks, dialogue, timing)
# ---------------------------------------------------------------------------


def _timed(text, start=0.0, step=0.35, speaker=None):
    out, t = [], start
    for w in text.split():
        out.append(NormalizedWord(word=w, start=t, end=t + step - 0.05, speaker=speaker))
        t += step
    return out


def test_engine_segment_edges_do_not_split_a_sentence():
    """Utterance/segment edges often fall mid-sentence; only punctuation/pauses split."""
    result = NormalizedResult(
        segments=[
            _seg(0.0, 0.5, "Down", _words([("Down", 0.0, 0.5)])),
            _seg(0.6, 1.4, "periscope.", _words([("periscope.", 0.6, 1.4)])),
        ]
    )
    assert _cues(build_srt(result))[0].content == "Down periscope."


def test_cues_end_at_sentence_boundaries():
    words = _timed("I have a prestigious vlog. Where did you get the money for it?")
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 6, "", words)])))
    assert [c.content for c in cues] == [
        "I have a prestigious vlog.",
        "Where did you get the money for it?",
    ]


def test_fitting_text_stays_on_one_line():
    words = _timed("Certified pre-owned, thank you very much.")
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 4, "", words)])))
    assert cues[0].content == "Certified pre-owned, thank you very much."


def test_line_break_prefers_punctuation_and_avoids_glue_words():
    text = "Over the years, I've built a loyal audience of sci-fi enthusiasts."
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 6, "", _timed(text))])))
    assert cues[0].content == "Over the years, I've built\na loyal audience of sci-fi enthusiasts."


def test_long_sentence_splits_at_clause_not_after_article():
    text = (
        "Just to be clear, so these recordings will be heard on every single "
        "submarine in the Royal Navy, starting from the first of next month?"
    )
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 12, "", _timed(text))])))
    assert len(cues) >= 2
    for cue in cues[:-1]:
        last = cue.content.split()[-1].lower()
        assert last not in {"the", "a", "of", "in", "to"}


def test_dialogue_exchange_uses_dashes():
    a = _timed("Dude, new car?", start=0.0, speaker=0)
    b = _timed("Certified pre-owned.", start=a[-1].end + 0.1, speaker=1)
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 3, "", a + b)])))
    assert len(cues) == 1
    assert cues[0].content == "-Dude, new car?\n-Certified pre-owned."


def test_no_dashes_without_diarization():
    words = _timed("Dude, new car?") + _timed("Certified pre-owned.", start=1.2)
    for cue in _cues(build_srt(NormalizedResult(segments=[_seg(0, 3, "", words)]))):
        assert not cue.content.startswith("-")


def test_speaker_change_splits_long_lines():
    a = _timed("I think we should probably head back to the van now.", speaker=0)
    b = _timed("Absolutely not, we are staying right here.", start=a[-1].end + 0.1, speaker=1)
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 9, "", a + b)])))
    assert len(cues) == 2


def test_short_gaps_are_chained_to_two_frames():
    a = _timed("First sentence here.")
    b = _timed("Second sentence here.", start=a[-1].end + 0.3)
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 4, "", a + b)])))
    gap = (cues[1].start - cues[0].end).total_seconds()
    assert gap == pytest.approx(MIN_GAP_SECONDS, abs=1e-3)


def test_reading_time_extends_fast_cue():
    words = [
        NormalizedWord(word=w, start=i * 0.1, end=i * 0.1 + 0.09)
        for i, w in enumerate("Absolutely incredible performance tonight.".split())
    ]
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 0.4, "", words)])))
    chars = len(cues[0].content.replace(" ", ""))
    assert (cues[0].end - cues[0].start).total_seconds() >= chars / TARGET_CPS - 1e-3


def test_speaker_labels_opt_in():
    a = _timed("Hello there, how are you doing today?", speaker=0)
    b = _timed("I am doing just fine, thank you for asking.", start=a[-1].end + 1.5, speaker=1)
    result = NormalizedResult(segments=[_seg(0, 9, "", a + b)])
    assert "[speaker" not in build_srt(result)
    labeled = _cues(build_srt(result, speaker_labels=True))
    assert labeled[0].content.startswith("[speaker 0]\n")
    assert labeled[1].content.startswith("[speaker 1]\n")


def test_deepgram_to_normalized_uses_punctuated_words_and_speakers():
    resp = {
        "results": {
            "channels": [
                {
                    "alternatives": [
                        {
                            "words": [
                                {
                                    "word": "hi",
                                    "punctuated_word": "Hi,",
                                    "start": 0.0,
                                    "end": 0.3,
                                    "speaker": 0,
                                },
                                {
                                    "word": "steven",
                                    "punctuated_word": "Steven.",
                                    "start": 0.4,
                                    "end": 0.9,
                                    "speaker": 0,
                                },
                            ]
                        }
                    ]
                }
            ],
            "utterances": [{"start": 0.0, "end": 0.9}],
        }
    }
    result = deepgram_to_normalized(resp)
    assert [w.word for w in result.segments[0].words] == ["Hi,", "Steven."]
    assert result.segments[0].words[0].speaker == 0
    assert _cues(build_srt(result))[0].content == "Hi, Steven."


# ---------------------------------------------------------------------------
# Fallback: segments without word timestamps
# ---------------------------------------------------------------------------


def test_wordless_segment_single_chunk():
    text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    result = NormalizedResult(segments=[_seg(0.0, 6.0, text)])
    cues = _cues(build_srt(result))
    assert len(cues) == 1
    assert cues[0].start.total_seconds() == 0.0
    assert cues[0].end.total_seconds() == pytest.approx(6.0)
    assert cues[0].content.replace("\n", " ") == text


def test_wordless_segment_splits_proportionally():
    text = (
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu "
        "nu xi omicron pi rho sigma tau upsilon phi chi psi omega"
    )
    result = NormalizedResult(segments=[_seg(0.0, 12.0, text)])
    cues = _cues(build_srt(result))
    assert len(cues) >= 2
    reconstructed = " ".join(c.content.replace("\n", " ") for c in cues)
    assert reconstructed == text
    for prev, nxt in zip(cues, cues[1:]):
        assert prev.end <= nxt.start
    assert cues[0].start.total_seconds() == 0.0
    assert cues[-1].end.total_seconds() == pytest.approx(12.0)


# ---------------------------------------------------------------------------
# Contract: empty result + file writing
# ---------------------------------------------------------------------------


def test_empty_result_raises():
    with pytest.raises(ValueError, match="No speech detected"):
        build_srt(NormalizedResult(segments=[]))


def test_write_normalized_srt_lang_suffix(tmp_path):
    dest = tmp_path / "Movie.srt"
    out = write_normalized_srt(GOLDEN_RESULT, dest, lang="eng")
    assert out.name == "Movie.eng.srt"
    assert out.read_text(encoding="utf-8") == GOLDEN_SRT


def test_write_normalized_srt_respects_resolved_path(tmp_path):
    dest = tmp_path / "Movie.eng.srt"
    out = write_normalized_srt(GOLDEN_RESULT, dest, lang="eng")
    assert out == dest
    assert out.exists()


def test_honorific_does_not_end_cue():
    from core.srt_writer import _ends_sentence

    assert not _ends_sentence("Mr.")
    assert not _ends_sentence("Dr.")
    assert _ends_sentence("car.")
    assert _ends_sentence('now!"')


def test_mid_sentence_speaker_flip_is_ignored():
    """Diarizers flip speakers mid-sentence; no split or dash without punctuation."""
    a = _timed("And then", speaker=0)
    b = _timed("boom, people.", start=a[-1].end + 0.4, speaker=1)
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 3, "", a + b)])))
    assert [c.content for c in cues] == ["And then boom, people."]


def test_merged_cue_is_not_paired_again_as_dialogue():
    a = _timed("Right?", speaker=1, step=0.2)
    b = _timed("And then boom, people.", start=a[-1].end + 0.05, speaker=0)
    c = _timed("Right?", start=b[-1].end + 0.05, speaker=1, step=0.2)
    for cue in _cues(build_srt(NormalizedResult(segments=[_seg(0, 4, "", a + b + c)]))):
        assert len(cue.content.split("\n")) <= 2
        assert not (cue.content.startswith("-") and cue.content.count("\n-") == 0)


def test_same_speaker_merge_breaks_between_sentences():
    a = _timed("You're gonna love it.", step=0.15)
    b = _timed("Speaking of circulating, does this need to be here?", start=a[-1].end + 0.05)
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 6, "", a + b)])))
    for cue in cues:
        for line in cue.content.split("\n"):
            assert not line.endswith("it. Speaking")
    assert cues[0].content.split("\n")[0] == "You're gonna love it."


def test_longer_lines_from_two_speakers_stay_separate():
    """Only very short exchanges pair up as dialogue (rhythm benchmark)."""
    a = _timed("We need more ice.", speaker=0)  # ~1.4 s
    b = _timed("On it.", start=a[-1].end + 0.1, speaker=1)
    cues = _cues(build_srt(NormalizedResult(segments=[_seg(0, 3, "", a + b)])))
    assert [c.content for c in cues] == ["We need more ice.", "On it."]
