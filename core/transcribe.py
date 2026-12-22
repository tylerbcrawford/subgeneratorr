#!/usr/bin/env python3
"""
Core transcription functionality for Subgeneratorr.

This module provides reusable functions for video processing and transcription
that can be used by both the CLI tool and the Web UI.
"""

import csv
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import List, Optional

from deepgram import DeepgramClient

logger = logging.getLogger(__name__)

# Subtitle file extensions to detect as sidecar files
SUBTITLE_EXTS = {".srt", ".ass", ".ssa", ".sub", ".vtt"}

# Supported video file extensions
VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".mov", ".m4v", ".wmv", ".flv"}

# Supported audio file extensions (Deepgram compatible)
AUDIO_EXTS = {".mp3", ".wav", ".flac", ".ogg", ".opus", ".m4a", ".aac", ".wma"}

# Neutral language tag used when the output language cannot be resolved safely
NEUTRAL_SUBTITLE_LANG = "und"

# Prefix of the temporary audio files extract_audio() writes.
AUDIO_TMP_PREFIX = "subgeneratorr-audio-"

# Deepgram's improved speaker diarization model (batch / pre-recorded only, 2026-05-13).
# diarize_model is self-contained: it both enables diarization and selects the model, and
# Deepgram returns HTTP 400 if the legacy `diarize` boolean is also present in the request
# (`diarize=true` alone is deprecated and always routes to v1). Pinned rather than "latest"
# so a diarizer upgrade never changes output silently.
DIARIZE_MODEL = "v2"

# Deepgram Nova-3 pre-recorded, pay-as-you-go, USD per audio minute
# (deepgram.com/pricing, checked 2026-10-17). Keyterm prompting and redaction are
# billed as per-minute add-ons; diarization and smart formatting are included.
NOVA3_PRICE_MONOLINGUAL = 0.0043
NOVA3_PRICE_MULTILINGUAL = 0.0052  # language="multi" (code-switching)
NOVA3_ADDON_KEYTERM = 0.0013
NOVA3_ADDON_REDACTION = 0.0020


def deepgram_rate_per_minute(
    language: Optional[str] = None, keyterms: bool = False, redact: bool = False
) -> float:
    """Estimated Deepgram cost per audio minute for one request's options."""
    rate = NOVA3_PRICE_MULTILINGUAL if language == "multi" else NOVA3_PRICE_MONOLINGUAL
    if keyterms:
        rate += NOVA3_ADDON_KEYTERM
    if redact:
        rate += NOVA3_ADDON_REDACTION
    return round(rate, 4)


# Deepgram rejects the whole request (HTTP 400) when its keyterms exceed 500 tokens.
KEYTERM_TOKEN_LIMIT = 500
_KEYTERM_LIMIT_ERROR = "Keyterm limit exceeded"
_KEYTERM_LIMIT_RETRIES = 4


def estimate_keyterm_tokens(term: str) -> float:
    """
    Approximate Deepgram's token count for one keyterm.

    Deepgram doesn't publish its tokenizer. Fitted to the live limit (2026-12-22):
    about 2 tokens per term, plus one per UTF-8 byte of non-Latin text or one per
    4-5 letters of English names (3.5 here, to stay on the safe side). Invented
    names can cost more, so transcribe_file() also handles a rejection.
    """
    ascii_chars = sum(c.isascii() and not c.isspace() for c in term)
    other_bytes = sum(len(c.encode("utf-8")) for c in term if not c.isascii())
    return 2 + ascii_chars / 3.5 + other_bytes


def fit_keyterms(keyterms: List[str], limit: float = KEYTERM_TOKEN_LIMIT) -> List[str]:
    """Longest leading part of the list that fits the token limit."""
    total = 0.0
    for i, term in enumerate(keyterms):
        total += estimate_keyterm_tokens(term)
        if total > limit:
            return keyterms[:i]
    return keyterms


# deepgram-sdk 7.x defaults every request to a 60 s timeout, which a feature-length upload
# plus transcription can exceed. Override with DEEPGRAM_TIMEOUT (seconds).
# Codec for extracted audio sent to the ASR engine: "flac" (default, lossless) or "mp3" (smaller uploads).
AUDIO_EXTRACT_CODEC = (
    "mp3" if os.environ.get("AUDIO_EXTRACT_CODEC", "flac").lower() == "mp3" else "flac"
)
DEEPGRAM_TIMEOUT = float(os.environ.get("DEEPGRAM_TIMEOUT", "900"))

# Preferred subtitle suffixes use ISO 639-2/B tags for media server compatibility.
# Regional variants are normalized to their base language for filename purposes.
_SUBTITLE_LANG_MAP = {
    "af": "afr",
    "am": "amh",
    "ar": "ara",
    "as": "asm",
    "az": "aze",
    "ba": "bak",
    "be": "bel",
    "bg": "bul",
    "bn": "ben",
    "bo": "tib",
    "br": "bre",
    "bs": "bos",
    "ca": "cat",
    "cs": "cze",
    "cy": "wel",
    "da": "dan",
    "de": "ger",
    "el": "gre",
    "en": "eng",
    "es": "spa",
    "et": "est",
    "eu": "baq",
    "fa": "per",
    "fi": "fin",
    "fo": "fao",
    "fr": "fre",
    "gl": "glg",
    "gu": "guj",
    "ha": "hau",
    "haw": "haw",
    "he": "heb",
    "hi": "hin",
    "hr": "hrv",
    "ht": "hat",
    "hu": "hun",
    "hy": "arm",
    "id": "ind",
    "is": "ice",
    "it": "ita",
    "ja": "jpn",
    "jv": "jav",
    "ka": "geo",
    "kk": "kaz",
    "km": "khm",
    "kn": "kan",
    "ko": "kor",
    "la": "lat",
    "lb": "ltz",
    "ln": "lin",
    "lo": "lao",
    "lt": "lit",
    "lv": "lav",
    "mg": "mlg",
    "mi": "mao",
    "mk": "mac",
    "ml": "mal",
    "mn": "mon",
    "mr": "mar",
    "ms": "may",
    "mt": "mlt",
    "my": "bur",
    "ne": "nep",
    "nl": "dut",
    "nn": "nno",
    "no": "nor",
    "oc": "oci",
    "pa": "pan",
    "pl": "pol",
    "ps": "pus",
    "pt": "por",
    "ro": "rum",
    "ru": "rus",
    "sa": "san",
    "sd": "snd",
    "si": "sin",
    "sk": "slo",
    "sl": "slv",
    "sn": "sna",
    "so": "som",
    "sq": "alb",
    "sr": "srp",
    "su": "sun",
    "sv": "swe",
    "sw": "swa",
    "ta": "tam",
    "te": "tel",
    "tg": "tgk",
    "th": "tha",
    "tk": "tuk",
    "tl": "tgl",
    "tr": "tur",
    "tt": "tat",
    "uk": "ukr",
    "ur": "urd",
    "uz": "uzb",
    "vi": "vie",
    "yi": "yid",
    "yo": "yor",
    "zh": "chi",
}

# ISO 639-1/BCP-47 request codes → stream tags to match during ffprobe selection.
# Includes both /B and /T variants where they differ.
_STREAM_LANG_MAP = {
    "af": {"af", "afr"},
    "am": {"am", "amh"},
    "ar": {"ar", "ara"},
    "as": {"as", "asm"},
    "az": {"az", "aze"},
    "ba": {"ba", "bak"},
    "be": {"be", "bel"},
    "bg": {"bg", "bul"},
    "bn": {"bn", "ben"},
    "bo": {"bo", "tib", "bod"},
    "br": {"br", "bre"},
    "bs": {"bs", "bos"},
    "ca": {"ca", "cat"},
    "cs": {"cs", "cze", "ces"},
    "cy": {"cy", "wel", "cym"},
    "da": {"da", "dan"},
    "de": {"de", "ger", "deu"},
    "el": {"el", "gre", "ell"},
    "en": {"en", "eng"},
    "es": {"es", "spa"},
    "et": {"et", "est"},
    "eu": {"eu", "baq", "eus"},
    "fa": {"fa", "per", "fas"},
    "fi": {"fi", "fin"},
    "fo": {"fo", "fao"},
    "fr": {"fr", "fre", "fra"},
    "gl": {"gl", "glg"},
    "gu": {"gu", "guj"},
    "ha": {"ha", "hau"},
    "haw": {"haw"},
    "he": {"he", "heb"},
    "hi": {"hi", "hin"},
    "hr": {"hr", "hrv"},
    "ht": {"ht", "hat"},
    "hu": {"hu", "hun"},
    "hy": {"hy", "arm", "hye"},
    "id": {"id", "ind"},
    "is": {"is", "ice", "isl"},
    "it": {"it", "ita"},
    "ja": {"ja", "jpn"},
    "jv": {"jv", "jav", "jw"},
    "ka": {"ka", "geo", "kat"},
    "kk": {"kk", "kaz"},
    "km": {"km", "khm"},
    "kn": {"kn", "kan"},
    "ko": {"ko", "kor"},
    "la": {"la", "lat"},
    "lb": {"lb", "ltz"},
    "ln": {"ln", "lin"},
    "lo": {"lo", "lao"},
    "lt": {"lt", "lit"},
    "lv": {"lv", "lav"},
    "mg": {"mg", "mlg"},
    "mi": {"mi", "mao", "mri"},
    "mk": {"mk", "mac", "mkd"},
    "ml": {"ml", "mal"},
    "mn": {"mn", "mon"},
    "mr": {"mr", "mar"},
    "ms": {"ms", "may", "msa"},
    "mt": {"mt", "mlt"},
    "my": {"my", "bur", "mya"},
    "ne": {"ne", "nep"},
    "nl": {"nl", "dut", "nld"},
    "nn": {"nn", "nno"},
    "no": {"no", "nor"},
    "oc": {"oc", "oci"},
    "pa": {"pa", "pan"},
    "pl": {"pl", "pol"},
    "ps": {"ps", "pus"},
    "pt": {"pt", "por"},
    "ro": {"ro", "rum", "ron"},
    "ru": {"ru", "rus"},
    "sa": {"sa", "san"},
    "sd": {"sd", "snd"},
    "si": {"si", "sin"},
    "sk": {"sk", "slo", "slk"},
    "sl": {"sl", "slv"},
    "sn": {"sn", "sna"},
    "so": {"so", "som"},
    "sq": {"sq", "alb", "sqi"},
    "sr": {"sr", "srp"},
    "su": {"su", "sun"},
    "sv": {"sv", "swe"},
    "sw": {"sw", "swa"},
    "ta": {"ta", "tam"},
    "te": {"te", "tel"},
    "tg": {"tg", "tgk"},
    "th": {"th", "tha"},
    "tk": {"tk", "tuk"},
    "tl": {"tl", "tgl"},
    "tr": {"tr", "tur"},
    "tt": {"tt", "tat"},
    "uk": {"uk", "ukr"},
    "ur": {"ur", "urd"},
    "uz": {"uz", "uzb"},
    "vi": {"vi", "vie"},
    "yi": {"yi", "yid"},
    "yo": {"yo", "yor"},
    "zh": {"zh", "chi", "zho"},
}


def is_video(p: Path) -> bool:
    """
    Check if a path points to a supported video file.

    Args:
        p: Path to check

    Returns:
        True if the file has a supported video extension
    """
    return p.suffix.lower() in VIDEO_EXTS


def is_audio(p: Path) -> bool:
    """
    Check if a path points to a supported audio file.

    Args:
        p: Path to check

    Returns:
        True if the file has a supported audio extension
    """
    return p.suffix.lower() in AUDIO_EXTS


def is_media(p: Path) -> bool:
    """
    Check if a path points to a supported media file (video or audio).

    Args:
        p: Path to check

    Returns:
        True if the file has a supported media extension
    """
    return is_video(p) or is_audio(p)


def normalize_language_code(language: Optional[str]) -> Optional[str]:
    """Normalize request/response language codes to lowercase BCP-47 style."""
    if not language:
        return None

    normalized = str(language).strip().lower().replace("_", "-")
    return normalized or None


def get_detected_language(resp) -> Optional[str]:
    """
    Extract Deepgram's detected language code from a response object or dict.

    For prerecorded requests with detect_language enabled, Deepgram returns the
    dominant language at results.channels[*].detected_language.
    """
    if not resp:
        return None

    results = getattr(resp, "results", None)
    if results is None and isinstance(resp, dict):
        results = resp.get("results")

    channels = getattr(results, "channels", None)
    if channels is None and isinstance(results, dict):
        channels = results.get("channels")

    if not channels:
        return None

    for channel in channels:
        detected = getattr(channel, "detected_language", None)
        if detected is None and isinstance(channel, dict):
            detected = channel.get("detected_language")
        normalized = normalize_language_code(detected)
        if normalized:
            return normalized

    return None


def resolve_subtitle_language_tag(
    requested_language: Optional[str] = None,
    *,
    detect_language: bool = False,
    detected_language: Optional[str] = None,
    resp=None,
) -> str:
    """
    Resolve the subtitle filename language suffix.

    Explicit language requests use the requested language. Auto-detect uses
    Deepgram's detected_language field when available. Multilingual and unknown
    languages fall back to the neutral `.und.srt` suffix instead of mislabeling
    the output as English.
    """
    requested = normalize_language_code(requested_language)
    detected = normalize_language_code(detected_language) or get_detected_language(resp)

    if detect_language:
        if detected:
            candidate = detected
        else:
            return NEUTRAL_SUBTITLE_LANG
    else:
        candidate = requested

    if not candidate or candidate == "multi":
        return NEUTRAL_SUBTITLE_LANG

    base = candidate.split("-", 1)[0]
    return (
        _SUBTITLE_LANG_MAP.get(candidate) or _SUBTITLE_LANG_MAP.get(base) or NEUTRAL_SUBTITLE_LANG
    )


def resolve_subtitle_path(
    media_path: Path,
    requested_language: Optional[str] = None,
    *,
    detect_language: bool = False,
    detected_language: Optional[str] = None,
    resp=None,
) -> Path:
    """Build the final sidecar subtitle path for a media file."""
    lang = resolve_subtitle_language_tag(
        requested_language,
        detect_language=detect_language,
        detected_language=detected_language,
        resp=resp,
    )
    return media_path.with_name(f"{media_path.stem}.{lang}.srt")


def resolve_synced_marker_path(
    media_path: Path,
    requested_language: Optional[str] = None,
    *,
    detect_language: bool = False,
    detected_language: Optional[str] = None,
    resp=None,
) -> Path:
    """Build the matching Subsyncarr marker path for a resolved subtitle file."""
    return resolve_subtitle_path(
        media_path,
        requested_language,
        detect_language=detect_language,
        detected_language=detected_language,
        resp=resp,
    ).with_suffix(".synced")


def find_existing_sidecar_subtitle(
    media_path: Path,
    dir_filenames: Optional[set] = None,
) -> Optional[Path]:
    """
    Return an existing same-stem sidecar subtitle path, if any.

    Used by auto-detect preflight checks where the final language-tagged output
    path is not known yet.
    """
    stem = media_path.stem

    if dir_filenames is None:
        dir_filenames = {p.name for p in media_path.parent.iterdir() if p.is_file()}

    for name in sorted(dir_filenames):
        if not name.startswith(stem):
            continue
        remainder = name[len(stem) :]
        if remainder.startswith(".") and any(remainder.endswith(ext) for ext in SUBTITLE_EXTS):
            return media_path.with_name(name)

    return None


def _resolve_transcripts_folder_path(video_path: Path) -> Path:
    """Resolve the Transcripts folder path without touching the filesystem."""
    video_parent = video_path.parent
    path_str = str(video_path).lower()
    parent_name_lower = video_parent.name.lower()

    if (
        "season" in path_str
        or parent_name_lower.startswith("season")
        or parent_name_lower == "specials"
    ):
        return video_parent.parent / "Transcripts"

    return video_parent / "Transcripts"


def resolve_transcript_path(video_path: Path) -> Path:
    """Build the transcript path for a media file without creating directories."""
    transcripts_folder = _resolve_transcripts_folder_path(video_path)
    return transcripts_folder / f"{video_path.stem}.transcript.speakers.txt"


def inspect_requested_outputs(
    media_path: Path,
    requested_language: Optional[str] = None,
    *,
    detect_language: bool = False,
    enable_transcript: bool = False,
    force_regenerate: bool = False,
    dir_filenames: Optional[set] = None,
    detected_language: Optional[str] = None,
    resp=None,
) -> dict:
    """
    Inspect which requested outputs already exist for a media file.

    Auto-detect preflight treats any same-stem sidecar subtitle as satisfying
    subtitle output, because the final resolved language tag is not known until
    Deepgram returns.
    """
    transcript_path = resolve_transcript_path(media_path) if enable_transcript else None

    existing_sidecar = None
    if detect_language and not resp and not detected_language:
        existing_sidecar = find_existing_sidecar_subtitle(
            media_path,
            dir_filenames=dir_filenames,
        )

    if existing_sidecar:
        subtitle_path = existing_sidecar
        subtitle_exists = True
    else:
        subtitle_path = resolve_subtitle_path(
            media_path,
            requested_language,
            detect_language=detect_language,
            detected_language=detected_language,
            resp=resp,
        )
        subtitle_exists = subtitle_path.exists()

    transcript_exists = transcript_path.exists() if transcript_path else False
    needs_subtitle = force_regenerate or not subtitle_exists
    needs_transcript = bool(enable_transcript and (force_regenerate or not transcript_exists))

    return {
        "subtitle_path": subtitle_path,
        "subtitle_exists": subtitle_exists,
        "transcript_path": transcript_path,
        "transcript_exists": transcript_exists,
        "needs_subtitle": needs_subtitle,
        "needs_transcript": needs_transcript,
        "should_skip": not needs_subtitle and not needs_transcript,
    }


def get_audio_selection_language(
    requested_language: Optional[str],
    *,
    detect_language: bool = False,
) -> Optional[str]:
    """
    Return the language hint to use for audio-stream selection.

    Auto-detect and multilingual requests should not pre-select a specific
    stream; they need the default stream so language resolution can happen from
    the actual transcription response.
    """
    normalized = normalize_language_code(requested_language)
    if detect_language or not normalized or normalized == "multi":
        return None
    return normalized


def has_sidecar_subtitle(stem: str, dir_filenames: set) -> bool:
    """Check if sidecar subtitle files exist for a given media file stem."""
    return find_existing_sidecar_subtitle(Path(stem), dir_filenames=dir_filenames) is not None


def _stream_language_codes(language: Optional[str]) -> Optional[set]:
    """Container language tags that mean ``language``; None when it names no single language."""
    normalized = normalize_language_code(language)
    if not normalized or normalized in ("auto", "multi"):
        return None
    base = normalized.split("-", 1)[0]
    codes = set(_STREAM_LANG_MAP.get(base, {base}))
    codes.update({normalized, base})
    return codes


def embedded_subtitle_streams(media_path: Path) -> List[dict]:
    """
    List a container's embedded subtitle streams via ffprobe.

    Returns:
        ``[{"language": "eng" | "", "forced": bool}, ...]``; empty when there
        are none or ffprobe is unavailable, fails, or times out.
    """
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "s",
                "-show_entries",
                "stream=index:stream_tags=language:stream_disposition=forced",
                "-of",
                "json",
                str(media_path),
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        streams = json.loads(result.stdout or "{}").get("streams") or []
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError, ValueError):
        return []
    return [
        {
            "language": str((stream.get("tags") or {}).get("language") or "").lower(),
            "forced": bool((stream.get("disposition") or {}).get("forced")),
        }
        for stream in streams
        if isinstance(stream, dict)
    ]


def has_embedded_subtitle(media_path: Path, language: Optional[str] = None) -> bool:
    """
    Whether a container already carries a usable embedded subtitle track.

    Forced tracks never count: they only cover foreign-language lines, not the
    whole dialogue. With ``language`` given (a single language, not
    ``auto``/``multi``), a track tagged with a different language does not
    count either, so a film with only Spanish subtitles still shows up as
    missing English ones. Untagged (or ``und``) tracks count, because their
    language is unknown and transcribing costs time or money.
    """
    wanted = _stream_language_codes(language)
    for stream in embedded_subtitle_streams(media_path):
        if stream["forced"]:
            continue
        tag = stream["language"]
        if wanted is None or tag in ("", NEUTRAL_SUBTITLE_LANG) or tag in wanted:
            return True
    return False


def check_subtitles(
    media_path: Path, dir_filenames: set = None, language: Optional[str] = None
) -> dict:
    """
    Check if a media file has subtitles (sidecar files or embedded tracks).

    Args:
        media_path: Path to the media file
        dir_filenames: Optional pre-built set of filenames in the same directory.
                       If None, will scan the directory (slower for batch calls).
        language: Optional language the caller wants subtitles in. Embedded
                  tracks tagged with another language are then ignored (see
                  ``has_embedded_subtitle``). Sidecar files count in any language.

    Returns:
        dict with 'has_subtitles' (bool) and 'subtitle_source' ("sidecar"|"embedded"|None)
    """
    stem = media_path.stem

    # Step 1: Check for sidecar subtitle files (instant — in-memory string matching)
    if dir_filenames is None:
        dir_filenames = {p.name for p in media_path.parent.iterdir() if p.is_file()}

    if has_sidecar_subtitle(stem, dir_filenames):
        return {"has_subtitles": True, "subtitle_source": "sidecar"}

    # Step 2: Fallback — ffprobe for embedded subtitle tracks (~50-100ms)
    if is_video(media_path) and has_embedded_subtitle(media_path, language):
        return {"has_subtitles": True, "subtitle_source": "embedded"}

    return {"has_subtitles": False, "subtitle_source": None}


def get_video_duration(video: Path) -> float:
    """
    Get video duration in seconds using ffprobe.

    Args:
        video: Path to video file

    Returns:
        Duration in seconds, or 0 if unable to determine
    """
    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(video),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
        return float(data.get("format", {}).get("duration", 0))
    except Exception:
        return 0.0


def get_audio_stream_index(video: Path, language: str) -> Optional[int]:
    """
    Find the audio stream index matching a target language using ffprobe.

    Args:
        video: Path to video file
        language: ISO 639-1 language code (e.g., 'en', 'de')

    Returns:
        Absolute stream index for the matching audio track, or None if
        no match found (caller should fall back to default behavior)
    """
    normalized = normalize_language_code(language)
    if not normalized or normalized == "multi":
        return None

    base = normalized.split("-", 1)[0]
    target_codes = set(_STREAM_LANG_MAP.get(base, {base}))
    target_codes.add(normalized)

    try:
        cmd = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index:stream_tags=language",
            "-of",
            "json",
            str(video),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
        streams = data.get("streams", [])

        # Single audio stream — no selection needed
        if len(streams) <= 1:
            return None

        for stream in streams:
            tag = stream.get("tags", {}).get("language", "").lower()
            if tag in target_codes:
                return stream["index"]

        return None
    except Exception:
        return None


def _get_channel_count(video: Path, stream_index: Optional[int] = None) -> int:
    """
    Get the number of audio channels for a stream using ffprobe.

    Args:
        video: Path to video file
        stream_index: Absolute stream index to query. If None, queries the
                      default audio stream.

    Returns:
        Channel count, or 0 on failure
    """
    try:
        cmd = ["ffprobe", "-v", "error"]
        if stream_index is not None:
            cmd += ["-select_streams", str(stream_index)]
        else:
            cmd += ["-select_streams", "a:0"]
        cmd += ["-show_entries", "stream=channels", "-of", "json", str(video)]
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
        streams = data.get("streams", [])
        if streams:
            return int(streams[0].get("channels", 0))
    except Exception:
        pass
    return 0


def extract_audio(video: Path, language: Optional[str] = None) -> Path:
    """
    Extract audio from video file using FFmpeg.

    Args:
        video: Path to source video file
        language: Optional ISO 639-1 language code (e.g., 'en'). When provided,
                  ffprobe is used to find a matching audio stream so the correct
                  track is extracted from multi-language containers.

    Returns:
        Path to temporary audio file (FLAC by default, MP3 if AUDIO_EXTRACT_CODEC=mp3)

    Raises:
        subprocess.CalledProcessError: If FFmpeg extraction fails
    """
    # mkstemp returns an open descriptor; close it (ffmpeg reopens the path) so
    # a long-lived worker does not leak one per job.
    # Lossless FLAC by default: MP3 masks quiet speech under loud music, and
    # nova-3 drops those words (A/B on a music-heavy clip: +17% words).
    codec = AUDIO_EXTRACT_CODEC
    fd, tmp_name = tempfile.mkstemp(prefix=AUDIO_TMP_PREFIX, suffix=f".{codec}")
    os.close(fd)
    tmp = Path(tmp_name)

    # Build -map flag if a specific language stream is found
    map_args = []
    stream_idx = None
    if language:
        stream_idx = get_audio_stream_index(video, language)
        if stream_idx is not None:
            map_args = ["-map", f"0:{stream_idx}"]

    # Detect surround sound and extract center channel for better speech recognition
    filter_args = []
    channels = _get_channel_count(video, stream_idx)
    if channels >= 6:
        # 5.1/7.1 surround: extract center channel (FC = dialogue)
        filter_args = ["-af", "pan=mono|c0=FC"]

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video),
        *map_args,
        *filter_args,
        "-vn",
        "-acodec",
        codec,
        *(["-sample_fmt", "s16"] if codec == "flac" else []),
        "-ar",
        "16000",
        "-ac",
        "1",
        "-y",
        str(tmp),
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, timeout=3600)
    except subprocess.TimeoutExpired:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg audio extraction timed out after 1 hour for: {video.name}")
    except BaseException:
        # ffmpeg failed (or the job was cancelled): the caller never learns the
        # temp path, so remove the partial file here.
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def sweep_stale_audio_temp_files(max_age_seconds: float = 6 * 3600) -> int:
    """
    Delete extracted-audio temp files left behind by killed jobs.

    Cancelling a batch terminates the worker process, which skips its cleanup.
    Only files older than ``max_age_seconds`` go, so a job running in another
    worker process keeps its audio. Returns the number of files removed.
    """
    removed = 0
    cutoff = time.time() - max_age_seconds
    tmpdir = Path(tempfile.gettempdir())
    leftovers = [
        *tmpdir.glob(f"{AUDIO_TMP_PREFIX}*.mp3"),
        *tmpdir.glob(f"{AUDIO_TMP_PREFIX}*.flac"),
    ]
    for stale in leftovers:
        try:
            if stale.stat().st_mtime < cutoff:
                stale.unlink()
                removed += 1
        except OSError:
            continue
    return removed


def transcribe_file(
    buf: bytes,
    api_key: str,
    model: str,
    language: str,
    profanity_filter: str = "off",
    diarize: bool = False,
    keyterms: Optional[List[str]] = None,
    numerals: bool = False,
    filler_words: bool = False,
    detect_language: bool = False,
    measurements: bool = False,
    utterances: bool = True,
    paragraphs: bool = True,
    dictation: bool = False,
    multichannel: bool = False,
    redact: Optional[List[str]] = None,
    replace: Optional[List[str]] = None,
    utt_split: float = None,
    sentiment: bool = False,
    summarize: bool = False,
    topics: bool = False,
    intents: bool = False,
    detect_entities: bool = False,
    search: Optional[List[str]] = None,
    tag: str = None,
) -> dict:
    """
    Transcribe audio buffer using Deepgram API.

    Args:
        buf: Audio file contents as bytes
        api_key: Deepgram API key
        model: Model to use (e.g., 'nova-3', 'nova-3-medical')
        language: Language code (e.g., 'en', 'multi')
        profanity_filter: Profanity filter - "off" or "on" (any non-"off"
            value enables masking; Deepgram's profanity_filter is boolean)
        diarize: Enable speaker diarization
        keyterms: List of keyterms for better recognition
        numerals: Convert spoken numbers to digits
        filler_words: Include filler words in transcription
        detect_language: Auto-detect language
        measurements: Convert spoken measurements
        utterances: Enable utterance segmentation
        paragraphs: Enable paragraph formatting
        dictation: Convert spoken punctuation to symbols
        multichannel: Process stereo channels separately
        redact: List of redaction types ["pci", "pii", "numbers"]
        replace: List of "wrong:right" replacement strings
        utt_split: Utterance split threshold in seconds
        sentiment: Enable sentiment analysis
        summarize: Enable summarization
        topics: Enable topic detection
        intents: Enable intent detection
        detect_entities: Enable entity detection
        search: List of search terms
        tag: Request label tag

    Returns:
        Deepgram response model (deepgram-sdk 7.x ``ListenV1Response``); use
        ``response_to_dict()`` for a plain-JSON view

    Raises:
        Exception: If transcription fails
    """
    client = DeepgramClient(api_key=api_key, timeout=DEEPGRAM_TIMEOUT)

    # deepgram-sdk 7.x takes options as keyword arguments; list values (keyterm,
    # redact, replace, search, tag) are sent as repeated query parameters.
    opts = {
        "model": model,
        "smart_format": True,
        "utterances": utterances,
        "punctuate": True,
        "paragraphs": paragraphs,
        "language": language,
        # Deepgram's profanity_filter is boolean; any non-"off" value enables masking
        "profanity_filter": profanity_filter != "off",
    }

    # Keyterm prompting is a Nova-3 feature (all Nova-3 languages)
    if keyterms and "nova-3" in model:
        opts["keyterm"] = fit_keyterms(keyterms)
        if len(opts["keyterm"]) < len(keyterms):
            logger.warning(
                "Keyterm list is over Deepgram's %d-token limit: using the first %d of %d",
                KEYTERM_TOKEN_LIMIT,
                len(opts["keyterm"]),
                len(keyterms),
            )

    # Optional features: only sent when enabled, to keep request URLs minimal
    flags = {
        "numerals": numerals,
        "filler_words": filler_words,
        "detect_language": detect_language,
        "measurements": measurements,
        "dictation": dictation,
        "multichannel": multichannel,
        # Audio Intelligence
        "sentiment": sentiment,
        "topics": topics,
        "intents": intents,
        "detect_entities": detect_entities,
    }
    opts.update({name: True for name, enabled in flags.items() if enabled})

    if redact:
        opts["redact"] = redact
    if replace:
        opts["replace"] = replace
    if utt_split is not None:
        opts["utt_split"] = utt_split
    if summarize:
        opts["summarize"] = "v2"
    if search:
        opts["search"] = search
    if tag:
        opts["tag"] = [tag]

    # Diarization: send ONLY diarize_model (never the legacy `diarize` boolean) —
    # see DIARIZE_MODEL.
    if diarize:
        opts["diarize_model"] = DIARIZE_MODEL

    for attempt in range(_KEYTERM_LIMIT_RETRIES + 1):
        try:
            return client.listen.v1.media.transcribe_file(request=buf, **opts)
        except Exception as e:
            # The token count is an estimate; a shorter list beats a failed job.
            terms = opts.get("keyterm")
            details = f"{e} {getattr(e, 'body', '')}"
            if (
                not terms
                or _KEYTERM_LIMIT_ERROR not in details
                or attempt == _KEYTERM_LIMIT_RETRIES
            ):
                raise
            opts["keyterm"] = terms[: len(terms) * 4 // 5]
            logger.warning(
                "Deepgram rejected %d keyterms as over its limit: retrying with %d",
                len(terms),
                len(opts["keyterm"]),
            )
            if not opts["keyterm"]:
                del opts["keyterm"]


def response_to_dict(resp) -> dict:
    """
    Plain-JSON dict of a Deepgram response.

    Accepts a deepgram-sdk 7.x response model or an already-decoded dict.
    ``exclude_none`` keeps the shape identical to Deepgram's raw JSON (e.g. no
    ``speaker: null`` on undiarized words, which the cue builder would read
    as diarization data).
    """
    if isinstance(resp, dict):
        return resp
    if hasattr(resp, "model_dump"):
        return resp.model_dump(mode="json", by_alias=True, exclude_none=True)
    if hasattr(resp, "to_dict"):
        return resp.to_dict()
    raise TypeError(f"Unsupported Deepgram response type: {type(resp).__name__}")


# "[speaker N]" label lines, as written by build_srt(speaker_labels=True) (and
# by the deepgram-captions writer used before v3.5).
_SPEAKER_LABEL_RE = re.compile(r"^\[speaker \d+\]\s*$", re.IGNORECASE)


def strip_speaker_labels(srt_text: str) -> str:
    """
    Remove "[speaker N]" label lines from SRT cue text.

    Anonymous numbered labels are transcript metadata, not subtitle
    convention — diarization data still powers speaker-mapped transcripts.
    Cues left empty by the strip are dropped and the rest renumbered.
    """
    import srt as srt_lib

    cues = []
    for cue in srt_lib.parse(srt_text):
        lines = [ln for ln in cue.content.splitlines() if not _SPEAKER_LABEL_RE.match(ln)]
        content = "\n".join(lines).strip()
        if content:
            cue.content = content
            cues.append(cue)
    return srt_lib.compose(cues)


def write_srt(resp: dict, dest: Path, lang: Optional[str] = None, speaker_labels: bool = False):
    """
    Generate and write SRT subtitle file from Deepgram response.

    Args:
        resp: Deepgram transcription response
        dest: Path where SRT file should be written
        lang: Optional language code to force into the filename
        speaker_labels: Keep "[speaker N]" tags in cue text (default: strip)

    Raises:
        Exception: If SRT generation or writing fails
    """
    # Ensure the destination has the proper .lang.srt extension when a suffix
    # is explicitly provided. Otherwise, trust the caller's resolved path.
    if lang and not dest.name.endswith(f".{lang}.srt"):
        dest = dest.parent / f"{dest.stem}.{lang}.srt"

    # Guard against empty transcripts (e.g., music-only or silent files)
    try:
        words = resp.results.channels[0].alternatives[0].words
    except (AttributeError, IndexError):
        words = []

    if not words:
        raise ValueError(
            f"No speech detected in audio — Deepgram returned empty transcript. "
            f"Skipping SRT generation for: {dest.name}"
        )

    from core.srt_writer import build_srt, deepgram_to_normalized

    srt_content = build_srt(
        deepgram_to_normalized(response_to_dict(resp)), speaker_labels=speaker_labels
    )
    dest.write_text(srt_content, encoding="utf-8")


def get_transcripts_folder(video_path: Path) -> Path:
    """
    Determine the appropriate Transcripts folder for a video file.

    Creates folder structure:
    - TV Shows: /media/tv/Show/Transcripts/ (at show level, alongside seasons)
    - TV Specials: /media/tv/Show/Transcripts/ (at show level, alongside specials)
    - Movies: /media/movies/Movie (2024)/Transcripts/

    Args:
        video_path: Path to the video file

    Returns:
        Path to the Transcripts folder (created if doesn't exist)
    """
    transcripts_folder = _resolve_transcripts_folder_path(video_path)
    path_str = str(video_path).lower()
    parent_name_lower = video_path.parent.name.lower()

    # Create folder if it doesn't exist with proper permissions
    transcripts_folder.mkdir(parents=True, exist_ok=True)

    # Ensure folder has proper permissions (0o755 = rwxr-xr-x)
    # This prevents permission issues when created by Docker containers
    try:
        transcripts_folder.chmod(0o755)
        # Also set permissions for parent directories if they were just created
        if (
            "season" in path_str
            or parent_name_lower.startswith("season")
            or parent_name_lower == "specials"
        ):
            # For TV shows, also ensure the parent Transcripts folder has proper permissions
            parent = transcripts_folder.parent
            if parent.exists():
                parent.chmod(0o755)
    except (OSError, PermissionError) as e:
        # If we can't set permissions (e.g., running as non-root), that's okay
        logger.warning("Could not set permissions on %s: %s", transcripts_folder, e)

    return transcripts_folder


def get_json_folder(video_path: Path) -> Path:
    """
    Get the JSON subfolder within the Transcripts folder.

    Creates: Transcripts/JSON/

    Args:
        video_path: Path to the video file

    Returns:
        Path to the JSON folder (created if doesn't exist)
    """
    transcripts_folder = get_transcripts_folder(video_path)
    json_folder = transcripts_folder / "JSON"
    json_folder.mkdir(parents=True, exist_ok=True)

    # Ensure proper permissions
    try:
        json_folder.chmod(0o755)
    except (OSError, PermissionError) as e:
        logger.warning("Could not set permissions on %s: %s", json_folder, e)

    return json_folder


def get_keyterms_folder(video_path: Path) -> Path:
    """
    Get the Keyterms subfolder within the Transcripts folder.

    Creates: Transcripts/Keyterms/

    Args:
        video_path: Path to the video file

    Returns:
        Path to the Keyterms folder (created if doesn't exist)
    """
    transcripts_folder = get_transcripts_folder(video_path)
    keyterms_folder = transcripts_folder / "Keyterms"
    keyterms_folder.mkdir(parents=True, exist_ok=True)

    # Ensure proper permissions
    try:
        keyterms_folder.chmod(0o755)
    except (OSError, PermissionError) as e:
        logger.warning("Could not set permissions on %s: %s", keyterms_folder, e)

    return keyterms_folder


def get_speakermap_folder(video_path: Path) -> Path:
    """
    Get the Speakermap subfolder within the Transcripts folder.

    Creates: Transcripts/Speakermap/

    Args:
        video_path: Path to the video file

    Returns:
        Path to the Speakermap folder (created if doesn't exist)
    """
    transcripts_folder = get_transcripts_folder(video_path)
    speakermap_folder = transcripts_folder / "Speakermap"
    speakermap_folder.mkdir(parents=True, exist_ok=True)

    # Ensure proper permissions
    try:
        speakermap_folder.chmod(0o755)
    except (OSError, PermissionError) as e:
        logger.warning("Could not set permissions on %s: %s", speakermap_folder, e)

    return speakermap_folder


def load_keyterms_from_csv(video_path: Path) -> Optional[List[str]]:
    """
    Load keyterms from CSV file in Transcripts/Keyterms/ folder.

    Looks for: Transcripts/Keyterms/{show_or_movie_name}_keyterms.csv

    CSV Format (one keyterm per line):
    ```
    Walter White
    Jesse Pinkman
    Heisenberg
    Albuquerque
    ```

    Args:
        video_path: Path to the video file

    Returns:
        List of keyterms if CSV exists, None otherwise
    """
    try:
        keyterms_folder = get_keyterms_folder(video_path)

        # Determine show/movie name from path
        # For TV: /media/tv/Show Name/Season XX/episode.mkv -> "Show Name"
        # For TV Specials: /media/tv/Show Name/Specials/episode.mkv -> "Show Name"
        # For Movies: /media/movies/Movie (2024)/movie.mkv -> "Movie (2024)"
        path_parts = video_path.parts

        # Try to find the show/movie name
        show_or_movie_name = None
        for i, part in enumerate(path_parts):
            part_lower = part.lower()
            # Check for season folders or specials folders
            if "season" in part_lower or part_lower == "specials":
                # TV show - name is one level up from season/specials
                if i > 0:
                    show_or_movie_name = path_parts[i - 1]
                break

        if not show_or_movie_name:
            # Movie - parent directory of video file
            show_or_movie_name = video_path.parent.name

        # Look for keyterms CSV
        csv_path = keyterms_folder / f"{show_or_movie_name}_keyterms.csv"

        if not csv_path.exists():
            return None

        # Read keyterms from CSV
        keyterms = []
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            for row in reader:
                if row and row[0].strip() and not row[0].strip().startswith("#"):
                    keyterms.append(row[0].strip())

        return keyterms if keyterms else None

    except Exception as e:
        logger.warning("Failed to load keyterms from CSV: %s", e)
        return None


def save_keyterms_to_csv(video_path: Path, keyterms: List[str]) -> bool:
    """
    Save keyterms to CSV file in Transcripts/Keyterms/ folder.

    Saves to: Transcripts/Keyterms/{show_or_movie_name}_keyterms.csv

    Args:
        video_path: Path to the video file
        keyterms: List of keyterms to save

    Returns:
        True if saved successfully, False otherwise
    """
    try:
        keyterms_folder = get_keyterms_folder(video_path)

        # Determine show/movie name from path
        path_parts = video_path.parts
        show_or_movie_name = None
        for i, part in enumerate(path_parts):
            part_lower = part.lower()
            # Check for season folders or specials folders
            if "season" in part_lower or part_lower == "specials":
                if i > 0:
                    show_or_movie_name = path_parts[i - 1]
                break

        if not show_or_movie_name:
            show_or_movie_name = video_path.parent.name

        # Save keyterms to CSV
        csv_path = keyterms_folder / f"{show_or_movie_name}_keyterms.csv"

        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            for keyterm in keyterms:
                if keyterm.strip():
                    writer.writerow([keyterm.strip()])

        return True

    except Exception as e:
        logger.warning("Failed to save keyterms to CSV: %s", e)
        return False


def find_speaker_map(video_path: Path) -> Optional[Path]:
    """
    Find speaker map for a video file.

    Looks for: Transcripts/Speakermap/speakers.csv

    Args:
        video_path: Path to the video file

    Returns:
        Path to speakers.csv if found, None otherwise
    """
    try:
        # Check Transcripts/Speakermap/ folder
        speakermap_folder = get_speakermap_folder(video_path)
        local_map = speakermap_folder / "speakers.csv"

        if local_map.exists():
            return local_map

        return None

    except Exception as e:
        logger.warning("Failed to find speaker map: %s", e)
        return None


def _display_word(word) -> str:
    """Prefer Deepgram's cased, punctuated form (smart_format) over the raw token."""
    return getattr(word, "punctuated_word", None) or word.word


def write_transcript(resp: dict, dest: Path, speaker_map_path: Optional[Path] = None):
    """
    Generate and write transcript text file from Deepgram response.

    Args:
        resp: Deepgram transcription response with diarization
        dest: Path where transcript file should be written
        speaker_map_path: Optional path to speaker map CSV file

    Raises:
        Exception: If transcript generation or writing fails
    """
    # Load speaker map if provided
    speaker_map = {}
    if speaker_map_path and speaker_map_path.exists():
        try:
            with open(speaker_map_path, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    speaker_map[int(row["speaker_id"])] = row["name"]
        except Exception as e:
            logger.warning("Failed to load speaker map: %s", e)

    # Guard against empty transcripts (e.g., music-only or silent files)
    try:
        words = resp.results.channels[0].alternatives[0].words
    except (AttributeError, IndexError):
        words = []

    if not words:
        logger.warning("No speech detected — skipping transcript generation for: %s", dest.name)
        return

    # Generate transcript with speaker labels
    transcript_lines = []

    try:
        # Access the response data
        result = resp.results.channels[0].alternatives[0]

        # Check if diarization was enabled
        if hasattr(result, "words") and result.words:
            current_speaker = None
            current_text = []

            for word in result.words:
                speaker_id = getattr(word, "speaker", None)

                # Handle speaker changes
                if speaker_id != current_speaker:
                    # Save previous speaker's text
                    if current_speaker is not None and current_text:
                        speaker_name = speaker_map.get(
                            current_speaker, f"Speaker {current_speaker}"
                        )
                        transcript_lines.append(f"{speaker_name}: {' '.join(current_text)}")

                    # Start new speaker
                    current_speaker = speaker_id
                    current_text = [_display_word(word)]
                else:
                    current_text.append(_display_word(word))

            # Save last speaker's text
            if current_text:
                speaker_name = speaker_map.get(current_speaker, f"Speaker {current_speaker}")
                transcript_lines.append(f"{speaker_name}: {' '.join(current_text)}")
        else:
            # No diarization, just write the transcript
            transcript_lines.append(result.transcript)

    except Exception as e:
        # Fallback to simple transcript
        try:
            result = resp.results.channels[0].alternatives[0]
            transcript_lines.append(result.transcript)
        except Exception:
            raise Exception(f"Failed to generate transcript: {e}")

    # Write transcript to file
    dest.write_text("\n\n".join(transcript_lines), encoding="utf-8")


def write_raw_json(resp: dict, video_path: Path):
    """
    Save raw Deepgram API response as JSON for debugging.

    Saves to: Transcripts/JSON/{video_name}.deepgram.json

    Args:
        resp: Deepgram transcription response
        video_path: Path to the original video file

    Raises:
        Exception: If JSON writing fails
    """
    json_folder = get_json_folder(video_path)
    json_path = json_folder / f"{video_path.stem}.deepgram.json"

    try:
        response_data = response_to_dict(resp)
        json_path.write_text(json.dumps(response_data, indent=2), encoding="utf-8")
    except Exception as e:
        raise Exception(f"Failed to write raw JSON: {e}")


def get_intelligence_folder(video_path: Path) -> Path:
    """
    Get the Intelligence subfolder within the Transcripts folder.

    Creates: Transcripts/Intelligence/

    Args:
        video_path: Path to the video file

    Returns:
        Path to the Intelligence folder (created if doesn't exist)
    """
    transcripts_folder = get_transcripts_folder(video_path)
    intelligence_folder = transcripts_folder / "Intelligence"
    intelligence_folder.mkdir(parents=True, exist_ok=True)

    try:
        intelligence_folder.chmod(0o755)
    except (OSError, PermissionError) as e:
        logger.warning("Could not set permissions on %s: %s", intelligence_folder, e)

    return intelligence_folder


def write_intelligence_summary(resp, video_path: Path):
    """
    Extract and save Audio Intelligence results from a Deepgram response.

    Extracts sentiment, summary, topics, intents, entities, and search results
    from the Deepgram API response and saves to a structured JSON file.

    Saves to: Transcripts/Intelligence/{video_name}.intelligence.json

    Args:
        resp: Deepgram transcription response (with intelligence features enabled)
        video_path: Path to the original video file

    Raises:
        Exception: If writing fails
    """
    intelligence_folder = get_intelligence_folder(video_path)
    output_path = intelligence_folder / f"{video_path.stem}.intelligence.json"

    # Convert response to dict for easier extraction
    data = response_to_dict(resp)

    summary = {}
    results = data.get("results", {})

    # Sentiment analysis
    if "sentiments" in results:
        summary["sentiments"] = results["sentiments"]

    # Summarization
    if "summary" in results:
        summary["summary"] = results["summary"]

    # Topic detection
    if "topics" in results:
        summary["topics"] = results["topics"]

    # Intent detection
    if "intents" in results:
        summary["intents"] = results["intents"]

    # Entity detection
    if "entities" in results:
        summary["entities"] = results["entities"]

    # Search results
    channels = results.get("channels", [])
    if channels:
        channel_0 = channels[0] if isinstance(channels, list) else {}
        search_results = channel_0.get("search", [])
        if search_results:
            summary["search"] = search_results

    if not summary:
        logger.warning("No intelligence data found in response for %s", video_path.name)
        return

    try:
        output_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        logger.debug("Saved intelligence summary to %s", output_path)
    except Exception as e:
        raise Exception(f"Failed to write intelligence summary: {e}")
