#!/usr/bin/env python3
"""
Subtitle cue builder: turns timed words into readable SRT cues.

Both engines go through this module (Deepgram responses are adapted to a
``NormalizedResult`` by ``deepgram_to_normalized``). The policy follows the
common broadcast/streaming conventions (Netflix Timed Text Style Guide, BBC
subtitle guidelines):

Segmentation
- A cue holds at most ``MAX_LINES`` lines of ``MAX_LINE_CHARS`` characters and
  lasts at most ``MAX_CUE_SECONDS``.
- Cues end at sentence boundaries, speaker changes and pauses longer than
  ``GAP_SPLIT_SECONDS``. A sentence too long for one cue is split at the best
  linguistic point: after clause punctuation, at a pause, or before a
  conjunction/preposition, never right after an article or other "glue" word.
- Two short lines from different speakers share one cue as dialogue, each
  line starting with a hyphen (only when diarization data is present).

Line breaking
- Text that fits on one line stays on one line. Otherwise the break goes after
  punctuation or before a conjunction/preposition, never splitting an article,
  possessive or auxiliary from its word, preferring a bottom-heavy layout.

Timing
- Cues stay up at least ``MIN_CUE_SECONDS`` and long enough to read at
  ``TARGET_CPS`` characters per second (never past ``MAX_CUE_SECONDS``).
- Consecutive cues are separated by at least ``MIN_GAP_SECONDS`` (2 frames);
  gaps shorter than ``CHAIN_GAP_SECONDS`` are closed to that minimum so the
  subtitles don't flicker off and on mid-conversation.
"""

import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import List, Optional

import srt as srt_lib

from core.asr_engine import NormalizedResult, NormalizedSegment, NormalizedWord
from core.text_fixes import clean_words

MAX_LINE_CHARS = 42
MAX_LINES = 2
MAX_CUE_SECONDS = 7.0
MIN_CUE_SECONDS = 5 / 6  # 20 frames at 24 fps
TARGET_CPS = 17.0  # reading speed used to extend short cues
GAP_SPLIT_SECONDS = 1.0  # a pause this long always ends a cue
PAUSE_BREAK_SECONDS = 0.3  # a pause this long is a good place to split a sentence
MIN_GAP_SECONDS = 0.083  # 2 frames at 24 fps
CHAIN_GAP_SECONDS = 0.5  # gaps shorter than this are closed to MIN_GAP_SECONDS
# Two speakers' lines share a dialogue cue only when BOTH are this short
# ("-Yeah." / "-No way."). Pairing longer lines cost rhythm agreement with
# professional subtitles (scripts/subtitle_benchmark.py on Party Down S3:
# break F1 73.7% -> 77.2%) and multiplied wrong dashes from diarizer noise.
EXCHANGE_MAX_SECONDS = 1.0  # gaps shorter than this are closed to MIN_GAP_SECONDS
DIALOGUE_DASH = "-"

_SENTENCE_END = (".", "?", "!", "…")
_CLAUSE_END = (",", ";", ":", "—", "–", "--")
_TRAILING_QUOTES = "\"'”’»)]"

# Words a line or cue should not END with: they bind to the word that follows.
_GLUE_WORDS = {
    "a", "an", "the", "this", "that", "these", "those",
    "my", "your", "his", "her", "its", "our", "their",
    "to", "of", "in", "on", "at", "by", "for", "with", "from", "into", "onto",
    "and", "or", "but", "nor", "so", "if", "as", "than",
    "i", "i'm", "i'll", "i've", "i'd", "you're", "we're", "they're",
    "is", "am", "are", "was", "were", "be", "been", "will", "would",
    "can", "could", "should", "must", "do", "does", "did", "have", "has", "had",
    "not", "no", "very", "mr.", "mrs.", "ms.", "dr.",
}  # fmt: skip

_CONJUNCTIONS = {
    "and", "or", "but", "nor", "so", "because", "although", "though", "while",
    "when", "where", "which", "who", "whom", "whose", "that", "if", "unless",
    "until", "since", "after", "before", "then",
}  # fmt: skip

_DETERMINERS = {"a", "an", "the", "my", "your", "his", "her", "our", "their", "this", "these"}

# Words a new line or cue may comfortably START with.
_BREAK_BEFORE_WORDS = {
    "and", "or", "but", "nor", "so", "because", "although", "though", "while",
    "when", "where", "which", "who", "whom", "whose", "that", "if", "unless",
    "until", "since", "after", "before", "then",
    "to", "of", "in", "on", "at", "by", "for", "with", "from", "about", "like",
}  # fmt: skip


@dataclass
class _Cue:
    start: float
    end: float
    text: str
    lines: Optional[List[str]] = None  # preset layout (dialogue cues)
    speakers: List[Optional[int]] = field(default_factory=list)
    closed: bool = True  # ends at a sentence end/pause, not mid-sentence


def _bare(word: str) -> str:
    return re.sub(r"^[\"'“‘(\[¿¡-]+|[\"'”’)\],!?;:…—–-]+$", "", word).lower()


# Honorifics end in "." but never end a sentence ("Mr. McNeil" stays one cue).
_ABBREVIATIONS = {"mr.", "mrs.", "ms.", "dr.", "prof."}


def _ends_sentence(word: str) -> bool:
    stripped = word.rstrip(_TRAILING_QUOTES)
    if stripped.lower() in _ABBREVIATIONS:
        return False
    return stripped.endswith(_SENTENCE_END)


def _ends_clause(word: str) -> bool:
    return word.rstrip(_TRAILING_QUOTES).endswith(_CLAUSE_END)


def _join(words: List[NormalizedWord]) -> str:
    return " ".join(w.word for w in words).strip()


# --------------------------------------------------------------------------
# Line layout
# --------------------------------------------------------------------------


def _greedy_lines(text: str) -> List[str]:
    """Greedy word wrap at MAX_LINE_CHARS; an over-long word gets its own line."""
    lines = []
    current = ""
    for word in text.split():
        if not current:
            current = word
        elif len(current) + 1 + len(word) <= MAX_LINE_CHARS:
            current += " " + word
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def _break_score(left: List[str], right: List[str]) -> Optional[float]:
    """Score breaking a line between `left` and `right` (higher is better)."""
    top, bottom = " ".join(left), " ".join(right)
    if len(top) > MAX_LINE_CHARS or len(bottom) > MAX_LINE_CHARS:
        return None
    last, first = left[-1], right[0]
    score = 0.0
    if _ends_sentence(last):
        score += 60
    elif _ends_clause(last):
        score += 40
    if _bare(last) in _GLUE_WORDS:
        score -= 50
    if _bare(first) in _CONJUNCTIONS:
        score += 15
    elif _bare(first) in _BREAK_BEFORE_WORDS:
        score += 8
    elif _bare(first) in _DETERMINERS:
        score += 5  # start of a noun phrase
    # Balance: prefer similar lengths, and the bottom line longer (pyramid).
    diff = len(bottom) - len(top)
    score -= abs(diff) * 0.6
    if diff < 0:
        score -= 3
    return score


def _layout_lines(text: str) -> List[str]:
    """One line if it fits, else the best-scoring two-line break."""
    if len(text) <= MAX_LINE_CHARS:
        return [text]
    words = text.split()
    best, best_score = None, None
    for i in range(1, len(words)):
        score = _break_score(words[:i], words[i:])
        if score is not None and (best_score is None or score > best_score):
            best, best_score = i, score
    if best is None:
        return _greedy_lines(text)
    return [" ".join(words[:best]), " ".join(words[best:])]


def _fits(text: str) -> bool:
    return len(_layout_lines(text)) <= MAX_LINES


# --------------------------------------------------------------------------
# Segmentation
# --------------------------------------------------------------------------


def _sentences(words: List[NormalizedWord]) -> List[List[NormalizedWord]]:
    """
    Split words at sentence ends, speaker changes and long pauses. Engine
    segment/utterance edges are ignored: they often fall mid-sentence.

    Diarizers flip speakers mid-sentence ("And then | boom, people."), so a
    speaker change only splits where a speaker plausibly hands over: after
    clause punctuation (a long pause splits regardless).
    """
    out, current = [], []
    for word in words:
        if current:
            prev = current[-1]
            speaker_change = (
                prev.speaker is not None
                and word.speaker is not None
                and prev.speaker != word.speaker
                and _ends_clause(prev.word)
            )
            if speaker_change or word.start - prev.end > GAP_SPLIT_SECONDS:
                out.append(current)
                current = []
        current.append(word)
        if _ends_sentence(word.word):
            out.append(current)
            current = []
    if current:
        out.append(current)
    return out


def _split_score(words: List[NormalizedWord], i: int) -> float:
    """Score ending a cue after words[i-1] (higher is better)."""
    last, nxt = words[i - 1], words[i]
    score = 0.0
    if _ends_clause(last.word):
        score += 40
    pause = nxt.start - last.end
    if pause >= PAUSE_BREAK_SECONDS:
        score += 20 + min(pause, 1.0) * 10
    if _bare(last.word) in _GLUE_WORDS:
        score -= 50
    if _bare(nxt.word) in _BREAK_BEFORE_WORDS:
        score += 10
    # Prefer fuller cues, and never leave a one-word orphan behind.
    score += i * 0.5
    if len(words) - i == 1:
        score -= 30
    return score


def _fits_cue(words: List[NormalizedWord]) -> bool:
    return _fits(_join(words)) and words[-1].end - words[0].start <= MAX_CUE_SECONDS


def _split_sentence(words: List[NormalizedWord]) -> List[List[NormalizedWord]]:
    """Split a sentence that overflows one cue at the best linguistic points."""
    chunks = []
    rest = words
    while len(rest) > 1 and not _fits_cue(rest):
        # Longest prefix that still fits in one cue.
        limit = 1
        while limit < len(rest) and _fits_cue(rest[: limit + 1]):
            limit += 1
        candidates = range(max(1, limit // 2), limit + 1)
        cut = max(candidates, key=lambda i: _split_score(rest, i))
        chunks.append(rest[:cut])
        rest = rest[cut:]
    if rest:
        chunks.append(rest)
    return chunks


def _majority_speaker(words: List[NormalizedWord]) -> Optional[int]:
    counts = {}
    for w in words:
        if w.speaker is not None:
            counts[w.speaker] = counts.get(w.speaker, 0) + 1
    return max(counts, key=counts.get) if counts else None


def _plain_cue(words: List[NormalizedWord], closed: bool = True) -> _Cue:
    return _Cue(
        start=words[0].start,
        end=words[-1].end,
        text=_join(words),
        speakers=[_majority_speaker(words)],
        closed=closed,
    )


def _chunk_worded_segment(segment: NormalizedSegment) -> List[_Cue]:
    """Sentence-aligned cues for one worded segment (no merging or timing pass).

    Used by gap-fill to cue a Whisper-filled blank before splicing it into an
    existing SRT.
    """
    cues = []
    words = [w for w in segment.words if w.word and w.word.strip()]
    for sentence in _sentences(words):
        chunks = _split_sentence(sentence)
        for n, chunk in enumerate(chunks, start=1):
            cues.append(_plain_cue(chunk, closed=n == len(chunks)))
    return cues


def _try_merge(a: _Cue, b: _Cue) -> Optional[_Cue]:
    """Merge two adjacent cues into one, as dialogue when the speakers differ."""
    if b.end - a.start > MAX_CUE_SECONDS or a.lines or b.lines:
        return None
    sa, sb = a.speakers[-1], b.speakers[0]
    if sa is not None and sb is not None and sa != sb:
        if not _ends_sentence(a.text) or len(a.speakers) > 1 or len(b.speakers) > 1:
            # A speaker hands over at a sentence end, and a dialogue cue pairs
            # exactly two single-speaker lines.
            return None
        top, bottom = f"{DIALOGUE_DASH}{a.text}", f"{DIALOGUE_DASH}{b.text}"
        if len(top) > MAX_LINE_CHARS or len(bottom) > MAX_LINE_CHARS:
            return None
        return _Cue(
            start=a.start,
            end=b.end,
            text=f"{a.text} {b.text}",
            lines=[top, bottom],
            speakers=a.speakers + b.speakers,
            closed=b.closed,
        )
    # Same speaker: one line, or one line each. A layout that breaks inside
    # the second sentence ("love it. Speaking / of circulating") reads badly.
    text = f"{a.text} {b.text}"
    if len(text) <= MAX_LINE_CHARS:
        lines = None
    elif len(a.text) <= MAX_LINE_CHARS and len(b.text) <= MAX_LINE_CHARS:
        lines = [a.text, b.text]
    else:
        return None
    return _Cue(
        start=a.start,
        end=b.end,
        text=text,
        lines=lines,
        speakers=a.speakers + b.speakers,
        closed=b.closed,
    )


def _merge_short(cues: List[_Cue]) -> List[_Cue]:
    """
    Fold a cue into its successor when it can't stay up for MIN_CUE_SECONDS
    before the next one starts (a flash), or when two speakers trade short
    lines back to back (a dialogue pair).
    """
    out: List[_Cue] = []
    i = 0
    while i < len(cues):
        cue = cues[i]
        if i + 1 < len(cues):
            nxt = cues[i + 1]
            flash = nxt.start - MIN_GAP_SECONDS - cue.start < MIN_CUE_SECONDS
            exchange = (
                cue.speakers[-1] is not None
                and nxt.speakers[0] is not None
                and cue.speakers[-1] != nxt.speakers[0]
                and nxt.start - cue.end < CHAIN_GAP_SECONDS
                and cue.end - cue.start < EXCHANGE_MAX_SECONDS
                and nxt.end - nxt.start < EXCHANGE_MAX_SECONDS
            )
            # Only absorb a next cue that ends cleanly: merging into the first
            # fragment of a split sentence would leave a cue ending mid-sentence.
            if (flash or exchange) and nxt.closed:
                merged = _try_merge(cue, nxt)
                if merged:
                    cues[i + 1] = merged
                    i += 1
                    continue
            # Can't join the next cue: fold a flash into the previous one.
            if flash and out and cue.start - out[-1].end < CHAIN_GAP_SECONDS:
                merged = _try_merge(out[-1], cue)
                if merged:
                    out[-1] = merged
                    i += 1
                    continue
        out.append(cue)
        i += 1
    return out


def _chunk_wordless_segment(segment: NormalizedSegment) -> List[_Cue]:
    """No word timestamps: wrap text, pair lines into cues, time proportionally."""
    lines = _greedy_lines(segment.text)
    if not lines:
        return []
    chunks = [" ".join(lines[i : i + MAX_LINES]) for i in range(0, len(lines), MAX_LINES)]
    total_chars = sum(len(c) for c in chunks)
    duration = max(segment.end - segment.start, 0.0)

    cues = []
    cursor = segment.start
    for i, chunk in enumerate(chunks):
        if i == len(chunks) - 1:
            end = segment.end  # pin the last chunk to avoid float drift
        else:
            end = cursor + duration * (len(chunk) / total_chars)
        cues.append(_Cue(start=cursor, end=end, text=chunk, speakers=[None]))
        cursor = end
    return cues


# --------------------------------------------------------------------------
# Timing
# --------------------------------------------------------------------------


def _apply_timing(cues: List[_Cue]) -> None:
    for i, cue in enumerate(cues):
        reading = len(cue.text.replace(" ", "")) / TARGET_CPS
        wanted = cue.start + min(max(MIN_CUE_SECONDS, reading), MAX_CUE_SECONDS)
        end = max(cue.end, wanted)
        if i + 1 < len(cues):
            limit = cues[i + 1].start - MIN_GAP_SECONDS
            if limit - end < CHAIN_GAP_SECONDS - MIN_GAP_SECONDS:
                end = limit  # chain: close short gaps to the 2-frame minimum
            end = min(end, limit)
        cue.end = max(end, cue.start + 0.04)  # never zero/negative length


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------


def build_cues(result: NormalizedResult) -> List[_Cue]:
    words: List[NormalizedWord] = []
    cues: List[_Cue] = []

    def flush_words():
        for sentence in _sentences(clean_words(words)):
            chunks = _split_sentence(sentence)
            for n, chunk in enumerate(chunks, start=1):
                cues.append(_plain_cue(chunk, closed=n == len(chunks)))
        words.clear()

    for segment in result.segments:
        if segment.words:
            words.extend(w for w in segment.words if w.word and w.word.strip())
        elif segment.text.strip():
            flush_words()
            cues.extend(_chunk_wordless_segment(segment))
    flush_words()

    cues = _merge_short(cues)
    _apply_timing(cues)
    return cues


def build_srt(result: NormalizedResult, speaker_labels: bool = False) -> str:
    """Compose SRT text from a NormalizedResult, applying the cue policy."""
    cues = build_cues(result)
    if not cues:
        raise ValueError(
            "No speech detected in audio — the engine returned an empty "
            "transcript. Skipping SRT generation."
        )

    subs = []
    previous_speaker = None
    for i, cue in enumerate(cues, start=1):
        lines = cue.lines or _layout_lines(cue.text)
        if speaker_labels and cue.speakers[0] is not None and cue.speakers[0] != previous_speaker:
            lines = [f"[speaker {cue.speakers[0]}]"] + lines
        previous_speaker = cue.speakers[-1]
        subs.append(
            srt_lib.Subtitle(
                index=i,
                start=timedelta(seconds=cue.start),
                end=timedelta(seconds=cue.end),
                content="\n".join(lines),
            )
        )
    return srt_lib.compose(subs)


def deepgram_to_normalized(resp: dict) -> NormalizedResult:
    """
    Adapt a Deepgram response dict to a NormalizedResult.

    Uses the channel's word list (always present, punctuated by smart_format)
    and splits it at utterance ends when the request asked for utterances.
    ``speaker`` is only set when the response was diarized.
    """
    results = resp.get("results") or {}
    try:
        raw_words = results["channels"][0]["alternatives"][0].get("words") or []
    except (KeyError, IndexError, TypeError):
        raw_words = []
    words = [
        NormalizedWord(
            word=w.get("punctuated_word") or w.get("word") or "",
            start=float(w["start"]),
            end=float(w["end"]),
            speaker=w.get("speaker"),
        )
        for w in raw_words
    ]
    if not words:
        return NormalizedResult(segments=[])

    utt_ends = sorted(float(u["end"]) for u in (results.get("utterances") or []) if "end" in u)
    segments, current, u = [], [], 0
    for w in words:
        current.append(w)
        while u < len(utt_ends) and utt_ends[u] < w.end - 1e-6:
            u += 1
        if u < len(utt_ends) and abs(w.end - utt_ends[u]) < 1e-6:
            segments.append(current)
            current = []
            u += 1
    if current:
        segments.append(current)
    return NormalizedResult(
        segments=[
            NormalizedSegment(start=s[0].start, end=s[-1].end, text=_join(s), words=s)
            for s in segments
        ]
    )


def write_normalized_transcript(result: NormalizedResult, dest: Path) -> Optional[Path]:
    """
    Write a plain-text transcript from normalized segments (whisper path).

    The local engine has no diarization, so there are no speaker labels —
    segment texts are written paragraph-per-segment. Mirrors write_transcript's
    no-raise contract on empty input (log and return None).
    """
    texts = [seg.text.strip() for seg in result.segments if seg.text.strip()]
    if not texts:
        import logging

        logging.getLogger(__name__).warning(
            "No speech detected — skipping transcript generation for: %s", dest.name
        )
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n\n".join(texts), encoding="utf-8")
    return dest


def write_normalized_srt(result: NormalizedResult, dest: Path, lang: Optional[str] = None) -> Path:
    """
    Write SRT from a NormalizedResult, mirroring write_srt()'s path contract:
    when a language tag is given, the destination is forced to `.{lang}.srt`.

    Returns the path actually written.
    """
    if lang and not dest.name.endswith(f".{lang}.srt"):
        dest = dest.parent / f"{dest.stem}.{lang}.srt"
    dest.write_text(build_srt(result), encoding="utf-8")
    return dest
