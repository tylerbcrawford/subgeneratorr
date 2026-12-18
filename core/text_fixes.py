#!/usr/bin/env python3
"""
Word-level clean-up applied before subtitle cues are built.

Fixes systematic ASR formatting slips that every subtitle style guide flags,
working on timed words so cue timing stays exact:

- **Compounds**: ASR splits hyphenated and closed compounds ("pre owned",
  "sci fi", "DJ ing"). Known pairs and common prefixes are re-joined.
- **Sentence-initial numbers**: style guides spell out a number that starts a
  sentence ("40 people came." -> "Forty people came."), and round large
  numbers read better as words ("1,000,000" -> "a million" / "One million").
- **Stutters**: repeated function words. Verbatim (default) keeps them, as
  deaf and hard-of-hearing viewers rely on hearing-equivalent text, but marks
  an unpunctuated run Netflix-style ("I I I know" -> "I-I-I know").
  ``SUBTITLE_STUTTERS=clean`` collapses the run ("I, I, I want" -> "I want").
  Emphatic repeats ("No, no, no.") and content words are always kept.

``SUBTITLE_TEXT_FIXES=off`` disables the compound and number fixes.
"""

import os
import re
from typing import List

from core.asr_engine import NormalizedWord

# Pairs ASR splits that should be one word ("" joiner) or hyphenated ("-").
_PAIR_JOINS = {
    ("sci", "fi"): "-",
    ("wi", "fi"): "-",
    ("hi", "fi"): "-",
    ("t", "shirt"): "-",
    ("t", "shirts"): "-",
    ("e", "mail"): "",
    ("e", "mails"): "",
    ("x", "ray"): "-",
    ("x", "rays"): "-",
    ("dj", "ing"): "",
    ("dj", "ed"): "'d",
    ("o", "clock"): "'",
    ("ok", "ay"): "",
    ("uh", "huh"): "-",
    ("mm", "hmm"): "-",
    ("um", "hum"): "-",
    ("make", "up"): None,  # ambiguous (verb vs noun) — never joined
}

# Lowercase prefixes ASR detaches from the word they belong to.
_PREFIXES = {"pre", "non", "anti", "semi", "multi", "co", "ex", "mid"}

# Function words that stutter ("I, I, I want"); content words repeated are
# usually emphasis ("Wait, wait, wait") and are kept even in clean mode.
_STUTTER_WORDS = {
    "a", "an", "the", "i", "i'm", "i'll", "i've", "i'd", "you", "we", "he",
    "she", "it", "they", "it's", "that's", "to", "of", "in", "on", "and", "but",
    "so", "or", "if", "is", "was", "my", "your", "what", "this", "that",
    "do", "don't", "can", "just", "like", "be",
}  # fmt: skip

_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen"
).split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_SCALES = [
    (1_000_000_000, "billion"),
    (1_000_000, "million"),
    (1_000, "thousand"),
    (100, "hundred"),
]

_NUMBER_RE = re.compile(r"^(\d{1,3}(?:,\d{3})*|\d+)([.,!?;:…]*)$")
_TRAIL_PUNCT = ".,!?;:…\"'”’)]"


def text_fixes_enabled() -> bool:
    return os.environ.get("SUBTITLE_TEXT_FIXES", "on").strip().lower() not in ("off", "0", "false")


def stutter_mode() -> str:
    mode = os.environ.get("SUBTITLE_STUTTERS", "verbatim").strip().lower()
    return mode if mode in ("verbatim", "clean") else "verbatim"


def _split_punct(word: str):
    core = word.rstrip(_TRAIL_PUNCT)
    return core, word[len(core) :]


def _bare(word: str) -> str:
    return _split_punct(word)[0].lower()


def _number_words(n: int) -> str:
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else "-" + _ONES[n % 10])
    for value, name in _SCALES:
        if n >= value and n % value == 0 and n // value < 100:
            return f"{_number_words(n // value)} {name}"
    return ""


def _ends_sentence(word: str) -> bool:
    return word.rstrip("\"'”’)]").endswith((".", "?", "!", "…"))


def _merge(a: NormalizedWord, b: NormalizedWord, text: str) -> NormalizedWord:
    return NormalizedWord(word=text, start=a.start, end=b.end, speaker=a.speaker)


def _join_compounds(words: List[NormalizedWord]) -> List[NormalizedWord]:
    out: List[NormalizedWord] = []
    for w in words:
        if out:
            prev = out[-1]
            prev_core, prev_punct = _split_punct(prev.word)
            key = (prev_core.lower(), _bare(w.word))
            if not prev_punct and key in _PAIR_JOINS and _PAIR_JOINS[key] is not None:
                joiner = _PAIR_JOINS[key]
                core, punct = _split_punct(w.word)
                if key == ("o", "clock"):
                    text = f"{prev_core}'{core}{punct}"
                else:
                    text = f"{prev_core}{joiner}{core}{punct}"
                out[-1] = _merge(prev, w, text)
                continue
            if (
                not prev_punct
                and prev_core in _PREFIXES  # lowercase only: "Co." / "Ex" stay
                and w.word[:1].isalpha()
                and w.word[:1].islower()
            ):
                out[-1] = _merge(prev, w, f"{prev_core}-{w.word}")
                continue
        out.append(w)
    return out


def _spell_sentence_numbers(words: List[NormalizedWord]) -> List[NormalizedWord]:
    out: List[NormalizedWord] = []
    sentence_start = True
    for w in words:
        text = w.word
        m = _NUMBER_RE.match(text)
        if m:
            n = int(m.group(1).replace(",", ""))
            spelled = _number_words(n)
            if spelled and sentence_start:
                text = spelled[0].upper() + spelled[1:] + m.group(2)
            elif spelled and n >= 1_000_000:
                text = (
                    "a " + spelled.split(" ", 1)[1] if n // 1_000_000 == 1 else spelled
                ) + m.group(2)
        out.append(NormalizedWord(word=text, start=w.start, end=w.end, speaker=w.speaker))
        sentence_start = _ends_sentence(text)
    return out


def _stutters(words: List[NormalizedWord], mode: str) -> List[NormalizedWord]:
    out: List[NormalizedWord] = []
    i = 0
    while i < len(words):
        w = words[i]
        bare = _bare(w.word)
        j = i
        # Run of the same word, each repeat followed by a comma or nothing.
        while (
            j + 1 < len(words)
            and _bare(words[j + 1].word) == bare
            and _split_punct(words[j].word)[1] in ("", ",")
        ):
            j += 1
        run_end = words[j]
        continues = j + 1 < len(words) and not _ends_sentence(run_end.word)
        if j > i and bare in _STUTTER_WORDS and continues:
            core = _split_punct(w.word)[0]
            punct = _split_punct(run_end.word)[1]
            if mode == "clean":
                text = core + punct
            elif all(_split_punct(x.word)[1] == "" for x in words[i:j]):
                # Verbatim: Netflix style marks an unpunctuated stutter "I-I-I".
                text = "-".join(_split_punct(x.word)[0] for x in words[i : j + 1]) + punct
            else:
                text = None  # "I, I, I" is already readable verbatim
            if text is not None:
                out.append(_merge(w, run_end, text))
                i = j + 1
                continue
        out.append(w)
        i += 1
    return out


def clean_words(words: List[NormalizedWord]) -> List[NormalizedWord]:
    """Apply the enabled word fixes (see module docstring)."""
    if text_fixes_enabled():
        words = _join_compounds(words)
        words = _spell_sentence_numbers(words)
    words = _stutters(words, stutter_mode())
    return words
