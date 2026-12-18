#!/usr/bin/env python3
"""
Post-processing passes that need the media itself, run on a finished SRT
(after gap-fill) in the web worker:

- **Lyrics markers** (``MUSIC_MARKERS``, default on when the classifier ships
  in the image): cues sung rather than spoken get a music note at the start
  and end ("♪ Spread the news ♪"), the convention in every major style guide.
  Singing is detected with YAMNet (AudioSet classes, ONNX, baked into the
  ``-local`` image at ``/opt/yamnet``): a cue is lyrics when the Music score
  clearly beats the Speech score across its span.
- **Shot-change snapping** (``SHOT_CHANGES``, default off: it decodes the
  whole video, ~1-3 min per episode on 4 cores): cue edges within
  ``SNAP_WINDOW`` of a scene cut move onto it, so text doesn't hang over a
  cut for a few frames (Netflix timing rules). Cuts come from ffmpeg's scene
  detector on a downscaled decode.

Each pass is best-effort: a failure logs a warning and leaves the SRT as is.
"""

import logging
import os
import re
import subprocess
from datetime import timedelta
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import srt as srt_lib

from core.srt_writer import MAX_LINE_CHARS, MIN_CUE_SECONDS, MIN_GAP_SECONDS

logger = logging.getLogger(__name__)

YAMNET_DIR = Path(os.environ.get("YAMNET_DIR", "/opt/yamnet"))
SR = 16000
PATCH_FRAMES = 96  # 0.96 s of 10 ms frames
PATCH_HOP = 48  # 0.48 s
FRAME_SECONDS = 0.01
SPEECH_IDX, MUSIC_IDX, SINGING_IDX = 0, 132, 24
# Lyrics detection, per cue, from YAMNet logits averaged over the cue's span.
# "Music beats speech" alone flags dialogue shouted over loud music; the
# Singing-vs-Speech margin separates the two. Songs come in runs, so a strong
# cue only counts when another strong cue is nearby (a lone "Whoo." during a
# party is not a song), and weaker cues next to a confirmed run join it.
# Calibrated on Party Down S03E02/E04/E06 (karaoke, a live band, party music).
LYRIC_SEED_MARGIN = 1.3  # singing - speech for a strong (seed) cue
LYRIC_FILL_MARGIN = 0.0  # ... for a cue next to a confirmed run
LYRIC_MIN_MUSIC = -1.6  # music logit must be at least this
LYRIC_RUN_SECONDS = 15.0  # a seed needs another seed this close
LYRIC_FILL_SECONDS = 10.0  # fill cues must be this close to a confirmed seed
MUSIC_NOTE = "♪"

SCENE_THRESHOLD = 0.3
SNAP_WINDOW = 0.5  # seconds (12 frames at 24 fps)
SNAP_LATE_START = 0.2  # a start may move at most this much LATER (text must not lag speech)


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in ("on", "1", "true", "yes")


def music_markers_available() -> bool:
    return (YAMNET_DIR / "yamnet_onnx" / "yamnet.onnx").exists()


def music_markers_enabled() -> bool:
    return _flag("MUSIC_MARKERS", "on") and music_markers_available()


def shot_changes_enabled() -> bool:
    return _flag("SHOT_CHANGES", "off")


# --------------------------------------------------------------------------
# YAMNet music/speech timeline
# --------------------------------------------------------------------------


def _mel_matrix(n_fft=512, n_mels=64, fmin=125.0, fmax=7500.0):
    import numpy as np

    def hz2mel(f):
        return 1127.0 * np.log1p(f / 700.0)

    mel_bins = hz2mel(np.linspace(0, SR / 2, n_fft // 2 + 1))
    edges = np.linspace(hz2mel(fmin), hz2mel(fmax), n_mels + 2)
    weights = np.zeros((n_fft // 2 + 1, n_mels), np.float32)
    for m in range(n_mels):
        lo, center, hi = edges[m : m + 3]
        weights[:, m] = np.maximum(
            0, np.minimum((mel_bins - lo) / (center - lo), (hi - mel_bins) / (hi - center))
        )
    weights[0, :] = 0
    return weights


def _log_mel(pcm, mel):
    """YAMNet front end: 25 ms Hann windows, 10 ms hop, 64 mel bands, log(+0.001)."""
    import numpy as np

    win, hop, n_fft = 400, 160, 512
    if len(pcm) < win:
        return np.zeros((0, 64), np.float32)
    n = 1 + (len(pcm) - win) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    frames = pcm[idx] * np.hanning(win + 1)[:-1].astype(np.float32)
    return np.log(np.abs(np.fft.rfft(frames, n_fft)) @ mel + 0.001).astype(np.float32)


def music_timeline(audio_path: Path, chunk_seconds: int = 600):
    """
    (times, speech, music, singing) logits per 0.48 s step across the whole file.
    Audio is decoded in chunks so a feature film stays within a few hundred MB.
    """
    import numpy as np
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, (os.cpu_count() or 2) // 2)
    session = ort.InferenceSession(str(YAMNET_DIR / "yamnet_onnx" / "yamnet.onnx"), opts)
    mel = _mel_matrix()
    times, speech, music, singing = [], [], [], []
    offset = 0.0
    while True:
        raw = subprocess.run(
            ["ffmpeg", "-v", "quiet", "-ss", str(offset), "-t", str(chunk_seconds + 1),
             "-i", str(audio_path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
            capture_output=True, check=False,
        ).stdout  # fmt: skip
        pcm = np.frombuffer(raw, np.float32)
        if len(pcm) < SR:
            break
        feats = _log_mel(pcm, mel)
        last = min(len(feats) - PATCH_FRAMES, int(chunk_seconds / FRAME_SECONDS))
        for start in range(0, max(last, 0) + 1, PATCH_HOP):
            scores = session.run(None, {"audio": feats[start : start + PATCH_FRAMES][None, None]})
            s = scores[0][0]
            times.append(offset + (start + PATCH_FRAMES / 2) * FRAME_SECONDS)
            speech.append(float(s[SPEECH_IDX]))
            music.append(float(s[MUSIC_IDX]))
            singing.append(float(s[SINGING_IDX]))
        if len(pcm) < chunk_seconds * SR:
            break
        offset += chunk_seconds
    return np.array(times), np.array(speech), np.array(music), np.array(singing)


def _cue_scores(timeline, start: float, end: float):
    """(singing - speech margin, music) averaged over a cue, or None."""
    import numpy as np

    times, speech, music, singing = timeline
    mask = (times >= start - 0.25) & (times <= end + 0.25)
    if not mask.any():
        return None
    return float(np.mean(singing[mask] - speech[mask])), float(np.mean(music[mask]))


def lyric_cues(timeline, spans: List[Tuple[float, float]]) -> List[bool]:
    """Which cues (start, end) are sung, using the run rules above."""
    scores = [_cue_scores(timeline, a, b) for a, b in spans]

    def ok(i, margin):
        sc = scores[i]
        return sc is not None and sc[0] >= margin and sc[1] >= LYRIC_MIN_MUSIC

    seeds = [i for i in range(len(spans)) if ok(i, LYRIC_SEED_MARGIN)]
    confirmed = [
        i
        for i in seeds
        if any(j != i and abs(spans[j][0] - spans[i][0]) <= LYRIC_RUN_SECONDS for j in seeds)
    ]
    out = [False] * len(spans)
    for i in confirmed:
        out[i] = True
    for i in range(len(spans)):
        if not out[i] and ok(i, LYRIC_FILL_MARGIN):
            out[i] = any(
                abs(spans[j][0] - spans[i][1]) <= LYRIC_FILL_SECONDS
                or abs(spans[i][0] - spans[j][1]) <= LYRIC_FILL_SECONDS
                for j in confirmed
            )
    return out


def mark_lyric_text(content: str) -> str:
    """'♪ text ♪': one line if it fits with the notes, else two balanced lines."""
    if MUSIC_NOTE in content:
        return content
    text = " ".join(line for line in content.split("\n") if not line.startswith("["))
    if len(text) + 4 <= MAX_LINE_CHARS:
        lines = [text]
    else:
        words = text.split()
        cut = min(
            range(1, len(words)),
            key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))),
            default=len(words),
        )
        lines = [" ".join(words[:cut]), " ".join(words[cut:])] if len(words) > 1 else [text]
    lines[0] = f"{MUSIC_NOTE} {lines[0]}"
    lines[-1] = f"{lines[-1]} {MUSIC_NOTE}"
    return "\n".join(lines)


def mark_lyrics(subs: List[srt_lib.Subtitle], timeline) -> int:
    spans = [(sub.start.total_seconds(), sub.end.total_seconds()) for sub in subs]
    marked = 0
    for sub, sung in zip(subs, lyric_cues(timeline, spans)):
        if sung:
            new = mark_lyric_text(sub.content)
            if new != sub.content:
                sub.content = new
                marked += 1
    return marked


# --------------------------------------------------------------------------
# Shot changes
# --------------------------------------------------------------------------

_PTS_RE = re.compile(r"pts_time:([0-9.]+)")


def detect_shot_changes(video_path: Path, threshold: float = SCENE_THRESHOLD) -> List[float]:
    """
    Scene-cut timestamps from ffmpeg's scene score on a 320 px decode.

    Skipping B-frames and the deblocking filter makes the decode ~3x faster
    (about 2.5 min for a 30 min 1080p episode on 2 cores) and still finds ~93%
    of cuts: encoders place I/P frames at scene changes. A missed cut only
    means that cue isn't snapped.
    """
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-skip_frame", "bidir", "-skip_loop_filter", "all",
         "-i", str(video_path), "-map", "0:v:0",
         "-vf", f"scale=320:-2,select='gt(scene,{threshold})',showinfo", "-an", "-f", "null", "-"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    return sorted(float(m.group(1)) for m in _PTS_RE.finditer(proc.stderr))


def snap_to_shots(
    cues: List[Tuple[float, float]], cuts: Sequence[float], window: float = SNAP_WINDOW
) -> List[Tuple[float, float]]:
    """
    Move cue edges onto nearby cuts: a start moves to a cut up to ``window``
    earlier (or ``SNAP_LATE_START`` later); an end within ``window`` of a cut
    moves to 2 frames before it.
    Never overlaps neighbours, never shrinks a cue below the minimum duration.
    """
    import bisect

    def nearest(t: float) -> Optional[float]:
        i = bisect.bisect_left(cuts, t)
        best = None
        for c in cuts[max(0, i - 1) : i + 1]:
            if abs(c - t) <= window and (best is None or abs(c - t) < abs(best - t)):
                best = c
        return best

    out = []
    for i, (start, end) in enumerate(cues):
        prev_end = out[-1][1] if out else 0.0
        next_start = cues[i + 1][0] if i + 1 < len(cues) else float("inf")
        cut = nearest(start)
        if cut is not None and cut - start > SNAP_LATE_START:
            cut = None
        if cut is not None and cut >= prev_end + MIN_GAP_SECONDS and cut < end - MIN_CUE_SECONDS:
            start = cut
        cut = nearest(end)
        if cut is not None:
            new_end = cut - MIN_GAP_SECONDS
            if new_end - start >= MIN_CUE_SECONDS and new_end <= next_start - MIN_GAP_SECONDS:
                end = new_end
        out.append((start, end))
    return out


def apply_shot_snapping(subs: List[srt_lib.Subtitle], cuts: Sequence[float]) -> int:
    before = [(s.start.total_seconds(), s.end.total_seconds()) for s in subs]
    after = snap_to_shots(before, cuts)
    moved = 0
    for sub, (old, new) in zip(subs, zip(before, after)):
        if old != new:
            moved += 1
            sub.start, sub.end = timedelta(seconds=new[0]), timedelta(seconds=new[1])
    return moved


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def polish_srt(srt_path: Path, audio_path: Optional[Path], video_path: Optional[Path]) -> dict:
    """Run the enabled passes on an SRT in place. Returns counts for job metadata."""
    stats = {}
    try:
        subs = list(srt_lib.parse(srt_path.read_text(encoding="utf-8")))
    except Exception as e:
        logger.warning("Polish skipped for %s: %s", srt_path.name, e)
        return stats
    changed = False
    if audio_path and music_markers_enabled():
        try:
            stats["lyric_cues"] = mark_lyrics(subs, music_timeline(audio_path))
            changed |= stats["lyric_cues"] > 0
        except Exception as e:
            logger.warning("Lyrics markers skipped for %s: %s", srt_path.name, e)
    if video_path and shot_changes_enabled():
        try:
            cuts = detect_shot_changes(video_path)
            stats["shot_changes"] = len(cuts)
            stats["cues_snapped"] = apply_shot_snapping(subs, cuts)
            changed |= stats["cues_snapped"] > 0
        except Exception as e:
            logger.warning("Shot-change snapping skipped for %s: %s", srt_path.name, e)
    if changed:
        srt_path.write_text(srt_lib.compose(subs, reindex=True), encoding="utf-8")
    return stats
