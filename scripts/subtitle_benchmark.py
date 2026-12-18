#!/usr/bin/env python3
"""
Score generated subtitles against reference (professional) subtitles.

Usage:
    python scripts/subtitle_benchmark.py OURS.srt REF.srt [OURS2.srt REF2.srt ...]
    python scripts/subtitle_benchmark.py --scan DIR [--ours-suffix .eng.srt]
                                         [--ref-suffix .en.hi.srt]

Metrics (per pair, plus an all-files row):
  wer        word error rate of our text vs the reference, after normalising
             case, punctuation, SDH tags ([laughs], (door slams), ♪), speaker
             names ("KYLE:") and dialogue dashes. Professional subtitles edit
             for reading speed, so even perfect ASR scores ~10-20% here: use it
             to compare versions, not as an absolute.
  offset     median signed time difference of matched words (ours - ref): a
             constant offset means the two files are for different releases.
  sync       median |time difference| of matched words after removing that
             offset: how tightly our cues follow the speech the reference
             follows.
  break_f1   rhythm: how often our cue boundaries fall at the same word as the
             reference's (precision/recall within one word).
  layout     cues per minute, % two-line cues, median line length, median cue
             duration, % cues under 1 s, median reading speed (chars/s),
             % cues over 20 cps, % cues ending at sentence end, dialogue dashes.

Word times inside a cue are interpolated by character position, so sync is
an estimate (good to ~0.2 s), comparable between versions of our output.
"""

import argparse
import difflib
import re
import statistics as st
import sys
from pathlib import Path

import srt as srt_lib

_TAG_RE = re.compile(r"\[[^\]]*\]|\([^)]*\)|<[^>]+>|\{[^}]*\}|♪|#")
_SPEAKER_RE = re.compile(r"^\s*[A-Z][A-Z0-9 .'&-]{1,30}:\s*")
_WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)*")
_NUM_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}  # fmt: skip


def _norm_words(text: str):
    """Normalised words of a cue's text (SDH tags, speaker names, dashes removed)."""
    out = []
    for line in text.split("\n"):
        line = _SPEAKER_RE.sub("", _TAG_RE.sub(" ", line))
        line = line.lower().replace("’", "'").replace("-", " ")
        for w in _WORD_RE.findall(line):
            out.append(_NUM_WORDS.get(w, w))
    return out


def load_words(path: Path):
    """[(word, time, cue_index)] with per-word times interpolated inside cues."""
    subs = list(srt_lib.parse(path.read_text(encoding="utf-8-sig", errors="replace")))
    words = []
    for ci, sub in enumerate(subs):
        ws = _norm_words(sub.content)
        if not ws:
            continue
        a, b = sub.start.total_seconds(), sub.end.total_seconds()
        total = sum(len(w) + 1 for w in ws)
        pos = 0
        for w in ws:
            t = a + (b - a) * (pos + len(w) / 2) / total
            words.append((w, t, ci))
            pos += len(w) + 1
    return subs, words


def layout_stats(subs):
    texts = [s.content for s in subs if s.content.strip()]
    if not texts:
        return {}
    durs = [(s.end - s.start).total_seconds() for s in subs if s.content.strip()]
    lines = [ln for t in texts for ln in t.split("\n")]
    cps = [len(t.replace("\n", "")) / max(d, 0.01) for t, d in zip(texts, durs)]
    span = (subs[-1].end - subs[0].start).total_seconds() / 60 or 1
    return {
        "cues_min": len(texts) / span,
        "two_line": sum(len(t.split("\n")) >= 2 for t in texts) / len(texts),
        "line_len": st.median(len(ln) for ln in lines),
        "dur": st.median(durs),
        "under_1s": sum(d < 1 for d in durs) / len(durs),
        "cps": st.median(cps),
        "over_20cps": sum(c > 20 for c in cps) / len(cps),
        "sent_end": sum(t.rstrip()[-1:] in '.?!…"♪' for t in texts) / len(texts),
        "dashes": sum(t.lstrip().startswith("-") for t in texts),
    }


def compare(ours: Path, ref: Path) -> dict:
    o_subs, o_words = load_words(ours)
    r_subs, r_words = load_words(ref)
    ow, rw = [w for w, _, _ in o_words], [w for w, _, _ in r_words]
    sm = difflib.SequenceMatcher(None, rw, ow, autojunk=False)
    errors = 0
    pairs = []  # (ref_idx, our_idx) of matched words
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            pairs.extend(zip(range(i1, i2), range(j1, j2)))
        else:
            errors += max(i2 - i1, j2 - j1)
    res = {"wer": errors / max(len(rw), 1), "ref_words": len(rw)}

    diffs = [o_words[j][1] - r_words[i][1] for i, j in pairs]
    if diffs:
        offset = st.median(diffs)
        res["offset"] = offset
        res["sync"] = st.median(abs(d - offset) for d in diffs)

    # Rhythm: a boundary is "after word k" when word k+1 is in a different cue.
    def boundaries(words):
        return {k for k in range(len(words) - 1) if words[k][2] != words[k + 1][2]}

    rb, ob = boundaries(r_words), boundaries(o_words)
    r2o = dict(pairs)
    o2r = {j: i for i, j in pairs}
    hit_r = sum(1 for k in rb if any(r2o.get(k + d) in ob for d in (-1, 0, 1)))
    hit_o = sum(1 for k in ob if any(o2r.get(k + d) in rb for d in (-1, 0, 1)))
    rec = hit_r / max(len(rb), 1)
    prec = hit_o / max(len(ob), 1)
    res["break_p"], res["break_r"] = prec, rec
    res["break_f1"] = 2 * prec * rec / max(prec + rec, 1e-9)
    res["layout"] = layout_stats(o_subs)
    res["ref_layout"] = layout_stats(r_subs)
    return res


def _fmt_row(name, r):
    lay = r["layout"]
    return (
        f"{name[:34]:34s} {r['wer']:5.1%} {r.get('offset', 0):+6.2f} {r.get('sync', 0):5.2f} "
        f"{r['break_f1']:5.1%} | {lay['cues_min']:5.1f} {lay['two_line']:4.0%} "
        f"{lay['line_len']:4.0f} {lay['dur']:4.2f} {lay['under_1s']:4.0%} {lay['cps']:4.1f} "
        f"{lay['over_20cps']:4.0%} {lay['sent_end']:4.0%} {lay['dashes']:4d}"
    )


HEADER = (
    f"{'file':34s} {'wer':>5s} {'offs':>6s} {'sync':>5s} {'brkF1':>5s} | "
    f"{'c/min':>5s} {'2ln':>4s} {'llen':>4s} {'dur':>4s} {'<1s':>4s} {'cps':>4s} "
    f"{'>20':>4s} {'sent':>4s} {'dash':>4s}"
)


def run(pairs, show_ref=True):
    results = []
    print(HEADER)
    for ours, ref in pairs:
        r = compare(ours, ref)
        results.append(r)
        print(_fmt_row(ours.name, r))
        if show_ref:
            ref_row = dict(r, layout=r["ref_layout"], wer=0.0, offset=0.0, sync=0.0, break_f1=1.0)
            print(_fmt_row("  (reference)", ref_row))
    if len(results) > 1:
        w = [r["ref_words"] for r in results]
        agg = {
            "wer": sum(r["wer"] * n for r, n in zip(results, w)) / sum(w),
            "offset": st.median(r.get("offset", 0) for r in results),
            "sync": st.mean(r.get("sync", 0) for r in results),
            "break_f1": st.mean(r["break_f1"] for r in results),
            "layout": {
                k: (st.mean if k != "dashes" else sum)([r["layout"][k] for r in results])
                for k in results[0]["layout"]
            },
        }
        agg["layout"]["dashes"] = int(agg["layout"]["dashes"])
        print("-" * len(HEADER))
        print(_fmt_row(f"ALL ({len(results)} files)", agg))
    return results


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("files", nargs="*", type=Path, help="OURS REF pairs")
    ap.add_argument("--scan", type=Path, help="find pairs under this directory")
    ap.add_argument("--ours-suffix", default=".eng.srt")
    ap.add_argument("--ref-suffix", default=".en.hi.srt")
    ap.add_argument("--no-ref", action="store_true", help="hide reference layout rows")
    args = ap.parse_args(argv)
    pairs = []
    if args.scan:
        for ours in sorted(args.scan.rglob(f"*{args.ours_suffix}")):
            ref = ours.with_name(ours.name[: -len(args.ours_suffix)] + args.ref_suffix)
            if ref.exists():
                pairs.append((ours, ref))
    if len(args.files) % 2:
        ap.error("files must come in OURS REF pairs")
    pairs += list(zip(args.files[::2], args.files[1::2]))
    if not pairs:
        ap.error("no pairs found")
    run(pairs, show_ref=not args.no_ref)


if __name__ == "__main__":
    sys.exit(main())
