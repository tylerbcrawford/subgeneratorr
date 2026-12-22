#!/usr/bin/env python3
"""
Celery tasks for background transcription processing.

Handles asynchronous video transcription jobs using Celery workers.
Supports batched processing with per-file progress tracking.
"""

import json
import logging
import os
import sys
import time

import redis as redis_lib

logger = logging.getLogger(__name__)
from pathlib import Path

from celery import Celery, group

# Add parent directory to path to import core module
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from core.asr_engine import (
    VALID_ENGINES,
    TranscribeOptions,
    WhisperEngine,
    whisper_available,
)
from core.episode_guests import episode_guest_keyterms, episode_guests_enabled
from core.gap_fill import gap_fill_srt, should_gap_fill
from core.media_metadata import episode_title_keyterms, extract_media_metadata
from core.srt_writer import (
    write_normalized_srt,
    write_normalized_transcript,
)
from core.subtitle_polish import music_markers_enabled, polish_srt, shot_changes_enabled
from core.transcribe import (
    extract_audio,
    find_speaker_map,
    get_audio_selection_language,
    get_video_duration,
    has_embedded_subtitle,
    has_sidecar_subtitle,
    inspect_requested_outputs,
    is_media,
    is_video,
    load_keyterms_from_csv,
    resolve_synced_marker_path,
    save_keyterms_to_csv,
    sweep_stale_audio_temp_files,
    transcribe_file,
    write_intelligence_summary,
    write_raw_json,
    write_srt,
    write_transcript,
)

# Configuration from environment
REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")
_redis = redis_lib.from_url(REDIS_URL, decode_responses=True)
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", "/media"))
LOG_ROOT = Path(os.environ.get("LOG_ROOT", "/logs"))
DEFAULT_MODEL = os.environ.get("DEFAULT_MODEL", "nova-3")
DEFAULT_LANGUAGE = os.environ.get("DEFAULT_LANGUAGE", "en")
DG_KEY = os.environ.get("DEEPGRAM_API_KEY", "")
SAVE_RAW_JSON = os.environ.get("SAVE_RAW_JSON", "0") == "1"
# Per-job JSON logs kept in LOG_ROOT; the oldest are pruned past this count (0 = keep all).
JOB_LOG_KEEP = int(os.environ.get("JOB_LOG_KEEP", "1000"))
# How long finished task results (batch status, library-scan results and their
# CSV export) stay in Redis.
RESULT_EXPIRES_DAYS = float(os.environ.get("RESULT_EXPIRES_DAYS", "7"))

# Initialize Celery app
celery_app = Celery(__name__, broker=REDIS_URL, backend=REDIS_URL)

# Configure task routing
celery_app.conf.task_routes = {
    "transcribe_task": {"queue": "transcribe"},
    "generate_keyterms_task": {"queue": "transcribe"},
    "translate_subtitles_task": {"queue": "transcribe"},
    "library_scan_task": {"queue": "scan"},
}
celery_app.conf.result_expires = int(RESULT_EXPIRES_DAYS * 86400)


_temp_audio_swept = False


def _sweep_temp_audio_once():
    """Once per worker process, remove extracted-audio temp files orphaned by
    cancelled jobs (cancelling terminates the process, skipping its cleanup)."""
    global _temp_audio_swept
    if _temp_audio_swept:
        return
    _temp_audio_swept = True
    try:
        removed = sweep_stale_audio_temp_files()
    except Exception as exc:
        logger.warning("Temp audio sweep failed: %s", exc)
        return
    if removed:
        logger.info("Removed %d stale temp audio file(s)", removed)


def _prune_job_logs():
    """Keep only the newest JOB_LOG_KEEP job logs (names sort by timestamp)."""
    if JOB_LOG_KEEP <= 0:
        return
    logs = sorted(LOG_ROOT.glob("job_*.json"), key=lambda p: (len(p.name), p.name))
    for old in logs[: max(0, len(logs) - JOB_LOG_KEEP)]:
        old.unlink(missing_ok=True)


def _save_job_log(payload: dict):
    """
    Save job result to JSON log file.

    Args:
        payload: Job result data to log
    """
    try:
        LOG_ROOT.mkdir(parents=True, exist_ok=True)
        timestamp = int(time.time() * 1000)
        log_file = LOG_ROOT / f"job_{timestamp}.json"
        log_file.write_text(json.dumps(payload, indent=2))
        _prune_job_logs()
    except Exception as exc:
        print(f"Warning: Failed to write job log to {LOG_ROOT}: {exc}", file=sys.stderr)


@celery_app.task(bind=True, name="transcribe_task")
def transcribe_task(
    self,
    video_path: str,
    model=DEFAULT_MODEL,
    language=DEFAULT_LANGUAGE,
    profanity_filter="off",
    force_regenerate=False,
    enable_transcript=False,
    keyterms=None,
    save_raw_json=False,
    auto_save_keyterms=False,
    numerals=False,
    filler_words=False,
    detect_language=False,
    measurements=False,
    diarization=True,
    utterances=True,
    paragraphs=True,
    dictation=False,
    multichannel=False,
    redact=None,
    replace=None,
    utt_split=None,
    sentiment=False,
    summarize=False,
    topics=False,
    intents=False,
    detect_entities=False,
    search=None,
    tag=None,
    engine="deepgram",
    whisper_model=None,
    speaker_labels=False,
):
    """
    Transcribe a single video file.

    Args:
        video_path: Path to video file
        model: Deepgram model to use (default: nova-3)
        language: Language code (default: en)
        profanity_filter: Profanity filter - "off" or "on" (default: off)
        force_regenerate: Force overwrite existing subtitles
        enable_transcript: Generate transcript file in addition to subtitles
        keyterms: Optional list of keyterms for better recognition (Nova-3, all languages)
        save_raw_json: Save raw Deepgram API response for debugging (default: false)
        auto_save_keyterms: Automatically save keyterms to CSV in Transcripts/Keyterms/ (default: false)
        numerals: Convert spoken numbers to digits (e.g., "twenty twenty four" → "2024")
        filler_words: Include filler words like "uh", "um" in transcription (default: False)
        detect_language: Auto-detect language for international content
        measurements: Convert spoken measurements (e.g., "fifty meters" → "50m")
        diarization: Enable speaker diarization (default: True)
        utterances: Enable utterance segmentation (default: True)
        paragraphs: Enable paragraph formatting (default: True)
        dictation: Convert spoken punctuation to symbols (default: False)
        multichannel: Process stereo channels separately (default: False)
        redact: List of redaction types ["pci", "pii", "numbers"] (default: None)
        replace: List of "wrong:right" replacement terms (default: None)
        utt_split: Utterance split threshold in seconds (default: None = 0.8)
        sentiment: Enable sentiment analysis (default: False)
        summarize: Enable summarization (default: False)
        topics: Enable topic detection (default: False)
        intents: Enable intent detection (default: False)
        detect_entities: Enable entity detection (default: False)
        search: List of search terms (default: None)
        tag: Request label tag (default: None)
        engine: ASR engine — "deepgram" (cloud, default) or "whisper" (local)
        whisper_model: faster-whisper model when engine=whisper (default: env/small)
        speaker_labels: Keep "[speaker N]" tags in subtitle cues (default: strip)

    Returns:
        dict: Status and file paths

    The task will:
    1. Check if SRT already exists (skip if yes unless force_regenerate)
    2. Auto-load keyterms from CSV if available (or use provided keyterms)
    3. Extract audio from video
    4. Transcribe with Deepgram API
    5. Generate and save SRT file
    6. Remove Subsyncarr marker file if present (so Subsyncarr knows to reprocess)
    7. Optionally save keyterms to CSV in Transcripts/Keyterms/
    8. Optionally generate transcript file to Transcripts folder with auto-detected speaker map
    9. Optionally save raw JSON to Transcripts/JSON folder
    10. Log the result
    11. Clean up temporary audio file
    """
    vp = Path(video_path)
    if engine not in VALID_ENGINES:
        raise ValueError(f"Unknown ASR engine {engine!r}; expected one of {sorted(VALID_ENGINES)}")
    # The key is only required for the cloud engine — zero-cloud deployments
    # (engine=whisper) must run without DEEPGRAM_API_KEY set at all.
    if engine == "deepgram" and not DG_KEY:
        raise RuntimeError("DEEPGRAM_API_KEY not set — configure it in .env")
    # Fail fast BEFORE audio extraction: on the lean image a whisper job would
    # otherwise burn extraction time per file and die on a lazy import.
    if engine == "whisper" and not whisper_available():
        raise RuntimeError(
            "Local whisper engine requested but faster-whisper is not installed — "
            "this worker is running the lean image; deploy subgeneratorr-worker-local"
        )
    output_state = inspect_requested_outputs(
        vp,
        language,
        detect_language=detect_language,
        enable_transcript=enable_transcript,
        force_regenerate=force_regenerate,
    )
    srt_out = output_state["subtitle_path"]
    txt_out = output_state["transcript_path"]

    # Start timing
    start_time = time.time()

    # Get video duration for timing analysis
    video_duration = get_video_duration(vp)

    meta = {
        "video": str(vp),
        "srt": str(srt_out),
        "filename": vp.name,
        "video_duration_seconds": video_duration,
        "start_time": start_time,
        "engine": engine,
    }

    if enable_transcript:
        meta["transcript"] = str(txt_out)

    # Update task state to show current file
    self.update_state(state="PROGRESS", meta={"current_file": vp.name, "stage": "checking"})

    if output_state["should_skip"]:
        return {"status": "skipped", **meta}

    # Auto-load keyterms from CSV if no keyterms provided
    if not keyterms:
        csv_keyterms = load_keyterms_from_csv(vp)
        if csv_keyterms:
            keyterms = csv_keyterms
            logger.info("Auto-loaded %d keyterms from CSV", len(keyterms))

    # Add names from the episode title (guest characters a show list misses)
    # for this request only: auto-save writes show_keyterms, so one episode's names
    # never end up in the whole show's list. They go first because an over-long
    # list is trimmed from the end.
    show_keyterms = keyterms
    media = extract_media_metadata(vp)
    title_terms = episode_title_keyterms(media)
    if title_terms:
        known = {t.lower() for t in title_terms}
        keyterms = title_terms + [k for k in keyterms or [] if k.lower() not in known]
        logger.info("Added episode-title keyterms: %s", title_terms)
    # Guests go last: main characters matter more if the list has to be trimmed
    if episode_guests_enabled():
        known = {k.lower() for k in keyterms or []}
        guests = [g for g in episode_guest_keyterms(media) if g.lower() not in known]
        if guests:
            keyterms = list(keyterms or []) + guests
            logger.info("Added episode guest keyterms: %s", guests)

    audio_tmp = None
    try:
        _sweep_temp_audio_once()
        # Extract audio
        self.update_state(
            state="PROGRESS", meta={"current_file": vp.name, "stage": "extracting_audio"}
        )
        audio_tmp = extract_audio(
            vp,
            language=get_audio_selection_language(
                language,
                detect_language=detect_language,
            ),
        )

        # Transcribe with optional parameters
        self.update_state(state="PROGRESS", meta={"current_file": vp.name, "stage": "transcribing"})
        with open(audio_tmp, "rb") as f:
            audio_buf = f.read()

        resp = None
        normalized = None
        if engine == "whisper":
            whisper_engine = WhisperEngine(model=whisper_model)

            def _report_progress(done_seconds, total_seconds):
                self.update_state(
                    state="PROGRESS",
                    meta={
                        "current_file": vp.name,
                        "stage": "transcribing",
                        "progress_seconds": done_seconds,
                        "total_seconds": total_seconds,
                    },
                )

            normalized = whisper_engine.transcribe(
                audio_buf,
                TranscribeOptions(
                    language=language,
                    detect_language=detect_language,
                    keyterms=keyterms,
                    replace=replace,
                ),
                progress_callback=_report_progress,
            )
        else:
            resp = transcribe_file(
                audio_buf,
                DG_KEY,
                model,
                language,
                profanity_filter=profanity_filter,
                diarize=diarization,
                keyterms=keyterms,
                numerals=numerals,
                filler_words=filler_words,
                detect_language=detect_language,
                measurements=measurements,
                utterances=utterances,
                paragraphs=paragraphs,
                dictation=dictation,
                multichannel=multichannel,
                redact=redact,
                replace=replace,
                utt_split=utt_split,
                sentiment=sentiment,
                summarize=summarize,
                topics=topics,
                intents=intents,
                detect_entities=detect_entities,
                search=search,
                tag=tag,
            )

        # Generate SRT
        self.update_state(
            state="PROGRESS", meta={"current_file": vp.name, "stage": "generating_srt"}
        )
        detected_language_code = normalized.detected_language if normalized else None
        post_response_state = inspect_requested_outputs(
            vp,
            language,
            detect_language=detect_language,
            enable_transcript=enable_transcript,
            force_regenerate=force_regenerate,
            detected_language=detected_language_code,
            resp=resp,
        )
        resolved_srt_out = post_response_state["subtitle_path"]
        resolved_synced_marker = resolve_synced_marker_path(
            vp,
            language,
            detect_language=detect_language,
            detected_language=detected_language_code,
            resp=resp,
        )
        meta["srt"] = str(resolved_srt_out)

        produced_outputs = []

        if post_response_state["needs_subtitle"]:
            if engine == "whisper":
                write_normalized_srt(normalized, resolved_srt_out)
            else:
                write_srt(resp, resolved_srt_out, speaker_labels=speaker_labels)
                run_fill, why = should_gap_fill(
                    engine=engine,
                    language=language,
                    detect_language=detect_language,
                    profanity_filter=profanity_filter,
                    redact=redact,
                    multichannel=multichannel,
                    speaker_labels=speaker_labels,
                )
                if run_fill:
                    self.update_state(
                        state="PROGRESS", meta={"current_file": vp.name, "stage": "gap_filling"}
                    )
                    meta["gap_fill_cues"] = gap_fill_srt(
                        resolved_srt_out,
                        audio_tmp,
                        resp,
                        language,
                        replace=replace,
                        progress=lambda done, total: self.update_state(
                            state="PROGRESS",
                            meta={
                                "current_file": vp.name,
                                "stage": "gap_filling",
                                "gaps_done": done,
                                "gaps_total": total,
                            },
                        ),
                    )
                elif why != "disabled":
                    logger.info("Gap-fill skipped for %s: %s", vp.name, why)
            if music_markers_enabled() or shot_changes_enabled():
                self.update_state(
                    state="PROGRESS", meta={"current_file": vp.name, "stage": "polishing"}
                )
                meta.update(polish_srt(resolved_srt_out, audio_tmp, vp))
            produced_outputs.append("subtitle")

            # Remove Subsyncarr marker file if it exists so Subsyncarr knows to reprocess
            if resolved_synced_marker.exists():
                resolved_synced_marker.unlink()
                logger.debug("Removed Subsyncarr marker: %s", resolved_synced_marker)
        else:
            logger.debug("Skipping subtitle write for existing file: %s", resolved_srt_out)

        # Save keyterms to CSV if enabled and keyterms were provided
        if auto_save_keyterms and show_keyterms:
            self.update_state(
                state="PROGRESS", meta={"current_file": vp.name, "stage": "saving_keyterms"}
            )
            try:
                if save_keyterms_to_csv(vp, show_keyterms):
                    logger.info("Saved %d keyterms to CSV", len(show_keyterms))
            except Exception as e:
                logger.warning("Failed to save keyterms: %s", e)

        # Generate transcript if requested
        if enable_transcript:
            txt_out = post_response_state["transcript_path"]
            meta["transcript"] = str(txt_out)
            self.update_state(
                state="PROGRESS", meta={"current_file": vp.name, "stage": "generating_transcript"}
            )

            if post_response_state["needs_transcript"]:
                if engine == "whisper":
                    # Local engine has no diarization — plain segment transcript
                    write_normalized_transcript(normalized, txt_out)
                else:
                    # Auto-detect speaker map from Transcripts/Speakermap/
                    speaker_map_path = find_speaker_map(vp)

                    if speaker_map_path:
                        logger.debug("Using speaker map: %s", speaker_map_path)

                    write_transcript(resp, txt_out, speaker_map_path)
                if txt_out.exists():
                    produced_outputs.append("transcript")
            else:
                logger.debug("Skipping transcript write for existing file: %s", txt_out)

        # Save raw JSON if enabled (either globally or per-request; the local
        # engine has no provider response to dump)
        if (SAVE_RAW_JSON or save_raw_json) and resp is not None:
            self.update_state(
                state="PROGRESS", meta={"current_file": vp.name, "stage": "saving_raw_json"}
            )
            try:
                write_raw_json(resp, vp)
                produced_outputs.append("raw_json")
            except Exception as e:
                logger.warning("Failed to save raw JSON: %s", e)
        elif SAVE_RAW_JSON or save_raw_json:
            logger.warning(
                "Raw JSON requested for %s but engine %r has no provider response — skipping",
                vp.name,
                engine,
            )

        # Save intelligence summary if any intelligence features were enabled
        # (Deepgram-only; the UI gates these off for the local engine)
        has_intelligence = any([sentiment, summarize, topics, intents, detect_entities, search])
        if has_intelligence and resp is None:
            logger.warning(
                "Audio intelligence outputs requested for %s but engine %r does not "
                "support them (Deepgram-only) — no intelligence JSON will be written",
                vp.name,
                engine,
            )
        if has_intelligence and resp is not None:
            self.update_state(
                state="PROGRESS", meta={"current_file": vp.name, "stage": "saving_intelligence"}
            )
            try:
                write_intelligence_summary(resp, vp)
                produced_outputs.append("intelligence")
            except Exception:
                logger.exception("Failed to save intelligence summary for %s", vp.name)

        # Calculate processing time
        end_time = time.time()
        processing_time = end_time - start_time

        # Calculate time multiplier (actual_time / video_duration)
        time_multiplier = processing_time / video_duration if video_duration > 0 else 0

        # Add timing data to meta
        timing_data = {
            "end_time": end_time,
            "processing_time_seconds": processing_time,
            "time_multiplier": time_multiplier,
            "processing_time_formatted": f"{int(processing_time // 60)}:{int(processing_time % 60):02d}",
            "video_duration_formatted": f"{int(video_duration // 60)}:{int(video_duration % 60):02d}",
        }

        status = "ok" if produced_outputs else "skipped"

        # Log success with timing data
        _save_job_log({"status": status, **meta, **timing_data})

        return {"status": status, **meta, **timing_data}

    except Exception as e:
        # Celery's Redis backend can't re-serialise SDK errors (Deepgram's
        # ApiError reaches the UI as "status_code: None"), so hand it a plain
        # RuntimeError with a short message, like generate_keyterms_task does.
        error_msg = _transcription_error_message(e)
        _save_job_log({"status": "error", "error": error_msg, **meta})
        if type(e) in (RuntimeError, ValueError):
            raise
        raise RuntimeError(error_msg) from None

    finally:
        # Clean up temporary audio file
        if audio_tmp and Path(audio_tmp).exists():
            try:
                Path(audio_tmp).unlink()
            except Exception:
                pass


def _transcription_error_message(e: Exception) -> str:
    """Short, user-facing message for a transcription failure."""
    status = getattr(e, "status_code", None)
    if status in (401, 403):
        return "Deepgram API key is invalid or expired"
    if status == 402:
        return "Deepgram account is out of credit"
    if status == 429:
        return "Deepgram rate limit exceeded — wait a moment and try again"
    if status is not None:
        body = str(getattr(e, "body", "") or "")[:300]
        return f"Deepgram request failed (HTTP {status}){': ' + body if body else ''}"
    msg = str(e) or type(e).__name__
    return msg[:500] + "..." if len(msg) > 500 else msg


@celery_app.task(bind=True, name="generate_keyterms_task", soft_time_limit=900, time_limit=960)
def generate_keyterms_task(
    self,
    video_path: str,
    provider: str,
    model: str,
    preserve_existing: bool = False,
    ollama_host: str = None,
):
    """
    Async task to generate keyterms using LLM.

    Args:
        video_path: Path to video file
        provider: LLM provider ("anthropic", "openai", "google", or "ollama")
        model: Model id from core.llm_providers.MODEL_SPECS (e.g. "claude-sonnet-5-5");
            retired ids are mapped to their replacements; free-text name for ollama
        preserve_existing: If True, merge with existing; if False, overwrite
        ollama_host: Ollama endpoint (falls back to OLLAMA_HOST env)

    Returns:
        dict: Generated keyterms and metadata

    Updates state with progress:
        - PROGRESS: Initializing, generating, saving
        - SUCCESS: Complete with keyterms
        - FAILURE: Error details
    """
    vp = Path(video_path)

    try:
        # Update: Initializing
        self.update_state(state="PROGRESS", meta={"stage": "initializing", "progress": 0})

        # Get API key from environment
        if provider == "anthropic":
            api_key = os.environ.get("ANTHROPIC_API_KEY")
        elif provider == "openai":
            api_key = os.environ.get("OPENAI_API_KEY")
        elif provider == "google":
            api_key = os.environ.get("GEMINI_API_KEY")
        elif provider == "ollama":
            api_key = None
        else:
            raise ValueError(f"Unsupported provider: {provider}")

        if not api_key and provider != "ollama":
            raise ValueError(f"API key not configured for {provider}")

        # Extract metadata from video path
        from core.media_metadata import extract_media_metadata

        metadata = extract_media_metadata(vp)

        # Load existing keyterms if any
        existing = load_keyterms_from_csv(vp)

        # Update: Generating
        self.update_state(state="PROGRESS", meta={"stage": "generating", "progress": 30})

        # Import here to avoid import errors if dependencies not installed
        from core.keyterm_search import KeytermSearcher, LLMProvider
        from core.llm_providers import resolve_model

        try:
            provider_enum = LLMProvider(provider)
            model_enum = model if provider == "ollama" else resolve_model(model)
        except ValueError:
            raise ValueError(f"Invalid provider or model: {provider}, {model}")

        # Generate keyterms
        base_url = None
        if provider == "ollama":
            host = ollama_host or os.environ.get("OLLAMA_HOST")
            if not host:
                raise ValueError("Ollama host not configured")
            base_url = _normalize_ollama_base_url(host)
        searcher = KeytermSearcher(
            provider=provider_enum, model=model_enum, api_key=api_key, base_url=base_url
        )

        result = searcher.generate_from_metadata(
            metadata=metadata, existing_keyterms=existing, preserve_existing=preserve_existing
        )

        # Update: Saving
        self.update_state(state="PROGRESS", meta={"stage": "saving", "progress": 80})

        # Save to CSV
        if save_keyterms_to_csv(vp, result["keyterms"]):
            logger.info("Saved %d LLM-generated keyterms to CSV", len(result["keyterms"]))

        # Return results
        return {
            "keyterms": result["keyterms"],
            "token_count": result["token_count"],
            "actual_cost": result["estimated_cost"],
            "provider": provider,
            "model": result["model"],  # resolved id (retired aliases map to their replacement)
            "keyterm_count": len(result["keyterms"]),
        }

    except Exception as e:
        # Convert to a simple RuntimeError before re-raising.
        # Complex exception objects (e.g., Google API errors with nested
        # dicts) cause Celery's Redis backend serialization to fail,
        # which corrupts the task state and makes frontend polling hang forever.
        error_msg = str(e)
        if len(error_msg) > 500:
            error_msg = error_msg[:500] + "..."
        raise RuntimeError(error_msg)


def _normalize_ollama_base_url(host: str) -> str:
    """Coerce a user-supplied Ollama host into an OpenAI-compatible base URL.

    Accepts ``ollama:11434``, ``http://ollama:11434``, or a full ``.../v1`` and
    always returns ``http(s)://host:port/v1``.
    """
    from core.llm_providers import ollama_base_url

    return ollama_base_url(host)


# Provider -> environment variable holding its API key (cloud providers only).
_TRANSLATE_ENV_KEYS = {
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "google": "GEMINI_API_KEY",
}


@celery_app.task(bind=True, name="translate_subtitles_task")
def translate_subtitles_task(
    self,
    video_path: str,
    source_srt: str,
    targets: list,
    provider: str,
    model: str,
    overwrite: bool = False,
    ollama_host: str = None,
):
    """
    Async task to translate a source SRT into one or more target languages.

    Args:
        video_path: Path to the video (used only to load its keyterm glossary).
        source_srt: Path to the generated SRT to translate from.
        targets: Target language codes, e.g. ["es", "fr"].
        provider: anthropic/openai/google/ollama.
        model: Model id (cloud) or free-text model name (ollama).
        overwrite: Re-translate even if the target sidecar exists.
        ollama_host: Ollama endpoint (falls back to OLLAMA_HOST env).

    Returns a per-target summary; mirrors generate_keyterms_task's progress and
    error-to-RuntimeError handling (Celery's Redis backend can't serialize rich
    provider exceptions).
    """
    vp = Path(video_path)
    src = Path(source_srt)

    try:
        self.update_state(state="PROGRESS", meta={"stage": "initializing", "progress": 0})

        # Resolve credentials / host.
        api_key = None
        ollama_base_url = None
        if provider == "ollama":
            host = ollama_host or os.environ.get("OLLAMA_HOST")
            if not host:
                raise ValueError("Ollama host not configured")
            ollama_base_url = _normalize_ollama_base_url(host)
        else:
            env_key = _TRANSLATE_ENV_KEYS.get(provider)
            if not env_key:
                raise ValueError(f"Unsupported provider: {provider}")
            api_key = os.environ.get(env_key)
            if not api_key:
                raise ValueError(f"API key not configured for {provider}")

        from core.llm_providers import LLMProvider, resolve_model
        from core.translate import SubtitleTranslator

        provider_enum = LLMProvider(provider)
        if provider == "ollama":
            model_arg = model  # free-text model name; no enum/pricing
        else:
            try:
                model_arg = resolve_model(model)
            except ValueError:
                raise ValueError(f"Invalid model: {model}")

        # Reuse the show's keyterms (if any) as a translation glossary so proper
        # nouns stay consistent with the transcription.
        keyterms = load_keyterms_from_csv(vp)

        translator = SubtitleTranslator(
            provider_enum,
            model_arg,
            api_key,
            ollama_base_url=ollama_base_url,
        )

        results = []
        total_cost = 0.0
        n = len(targets)
        for i, target in enumerate(targets):
            self.update_state(
                state="PROGRESS",
                meta={"stage": f"translating to {target}", "progress": int((i / max(1, n)) * 100)},
            )
            r = translator.translate_file(src, target, keyterms=keyterms, overwrite=overwrite)
            results.append(
                {
                    "target": target,
                    "tag": r.target_tag,
                    "output_path": str(r.output_path) if r.output_path else None,
                    "skipped": bool(r.skipped),
                    "cost": r.cost,
                    "input_tokens": r.input_tokens,
                    "output_tokens": r.output_tokens,
                }
            )
            total_cost += r.cost

        return {
            "results": results,
            "total_cost": total_cost,
            "provider": provider,
            "model": model,
            "source_srt": src.name,
            "target_count": n,
            "translated": sum(1 for r in results if not r["skipped"]),
            "skipped_count": sum(1 for r in results if r["skipped"]),
        }

    except Exception as e:
        error_msg = str(e)
        if len(error_msg) > 500:
            error_msg = error_msg[:500] + "..."
        raise RuntimeError(error_msg)


@celery_app.task(bind=True, name="library_scan_task")
def library_scan_task(self, skip_embedded=False, language=None):
    """
    Scan the entire media library for files missing subtitles.

    Args:
        skip_embedded: If True, only check for sidecar subtitle files (faster).
                       If False (default), also probe for embedded subtitle tracks.
        language: Language the user wants subtitles in. Embedded tracks tagged
                  with another language (and forced tracks) do not count as
                  existing subtitles; None, "auto" or "multi" accept any track.

    Returns:
        dict with missing_files list, total_scanned, total_missing, scan_time_seconds
    """
    start = time.time()
    cancel_key = f"library_scan_cancel:{self.request.id}"

    # Phase 0: Collect all media files and group by directory
    self.update_state(
        state="PROGRESS",
        meta={"phase": "collecting", "scanned": 0, "total": 0, "missing_so_far": 0},
    )

    all_files = []
    for i, p in enumerate(MEDIA_ROOT.rglob("*"), start=1):
        if i % 100 == 0:
            if _redis.exists(cancel_key):
                _redis.delete(cancel_key)
                return {
                    "missing_files": [],
                    "total_scanned": len(all_files),
                    "total_missing": 0,
                    "scan_time_seconds": round(time.time() - start, 1),
                    "cancelled": True,
                }
            self.update_state(
                state="PROGRESS",
                meta={
                    "phase": "collecting",
                    "scanned": len(all_files),
                    "total": 0,
                    "missing_so_far": 0,
                },
            )
        if p.is_file() and is_media(p):
            all_files.append(p)

    if _redis.exists(cancel_key):
        _redis.delete(cancel_key)
        return {
            "missing_files": [],
            "total_scanned": len(all_files),
            "total_missing": 0,
            "scan_time_seconds": round(time.time() - start, 1),
            "cancelled": True,
        }

    total = len(all_files)
    if total == 0:
        return {"missing_files": [], "total_scanned": 0, "total_missing": 0, "scan_time_seconds": 0}

    # Build per-directory filename sets (avoids redundant iterdir() calls)
    dir_filenames = {}
    for f in all_files:
        parent = f.parent
        if parent not in dir_filenames:
            try:
                dir_filenames[parent] = {p.name for p in parent.iterdir() if p.is_file()}
            except (PermissionError, OSError):
                dir_filenames[parent] = set()

    missing = []
    scanned = 0

    # Phase 1: Sidecar scan (fast — string matching only)
    needs_embedded_check = []
    for f in all_files:
        scanned += 1
        if scanned % 100 == 0 and _redis.exists(cancel_key):
            _redis.delete(cancel_key)
            return {
                "missing_files": missing,
                "total_scanned": scanned,
                "total_missing": len(missing),
                "scan_time_seconds": round(time.time() - start, 1),
                "cancelled": True,
            }
        filenames = dir_filenames.get(f.parent, set())
        if has_sidecar_subtitle(f.stem, filenames):
            continue  # Has sidecar subtitles, skip

        if skip_embedded or not is_video(f):
            # No sidecar and we're not checking embedded (or it's audio)
            missing.append({"path": str(f), "name": f.name, "directory": str(f.parent)})
        else:
            needs_embedded_check.append(f)

        if scanned % 100 == 0:
            if _redis.exists(cancel_key):
                _redis.delete(cancel_key)
                return {
                    "missing_files": missing,
                    "total_scanned": scanned,
                    "total_missing": len(missing),
                    "scan_time_seconds": round(time.time() - start, 1),
                    "cancelled": True,
                }
            self.update_state(
                state="PROGRESS",
                meta={
                    "phase": "sidecar_scan",
                    "scanned": scanned,
                    "total": total,
                    "missing_so_far": len(missing),
                },
            )

    # Phase 2: Embedded subtitle check via ffprobe (slower)
    if needs_embedded_check:
        for i, f in enumerate(needs_embedded_check):
            embedded_scanned = total - len(needs_embedded_check) + i
            if _redis.exists(cancel_key):
                _redis.delete(cancel_key)
                return {
                    "missing_files": missing,
                    "total_scanned": embedded_scanned,
                    "total_missing": len(missing),
                    "scan_time_seconds": round(time.time() - start, 1),
                    "cancelled": True,
                }
            has_embedded = has_embedded_subtitle(f, language)

            if not has_embedded:
                missing.append({"path": str(f), "name": f.name, "directory": str(f.parent)})

            if (i + 1) % 50 == 0:
                if _redis.exists(cancel_key):
                    _redis.delete(cancel_key)
                    embedded_scanned = total - len(needs_embedded_check) + i + 1
                    return {
                        "missing_files": missing,
                        "total_scanned": embedded_scanned,
                        "total_missing": len(missing),
                        "scan_time_seconds": round(time.time() - start, 1),
                        "cancelled": True,
                    }
                self.update_state(
                    state="PROGRESS",
                    meta={
                        "phase": "embedded_scan",
                        "scanned": total - len(needs_embedded_check) + i + 1,
                        "total": total,
                        "missing_so_far": len(missing),
                    },
                )

    elapsed = round(time.time() - start, 1)
    return {
        "missing_files": missing,
        "total_scanned": total,
        "total_missing": len(missing),
        "scan_time_seconds": elapsed,
    }


def make_batch(
    files,
    model,
    language,
    profanity_filter="off",
    force_regenerate=False,
    enable_transcript=False,
    keyterms=None,
    save_raw_json=False,
    auto_save_keyterms=False,
    numerals=False,
    filler_words=False,
    detect_language=False,
    measurements=False,
    diarization=True,
    utterances=True,
    paragraphs=True,
    dictation=False,
    multichannel=False,
    redact=None,
    replace=None,
    utt_split=None,
    sentiment=False,
    summarize=False,
    topics=False,
    intents=False,
    detect_entities=False,
    search=None,
    tag=None,
    engine="deepgram",
    whisper_model=None,
    speaker_labels=False,
):
    """
    Create a batch of transcription jobs.

    Uses Celery's group to run jobs in parallel with progress tracking.

    Args:
        files: List of Path objects for videos to transcribe
        model: Deepgram model to use
        language: Language code
        profanity_filter: Profanity filter - "off" or "on"
        force_regenerate: Force overwrite existing subtitles
        enable_transcript: Generate transcript files in addition to subtitles
        keyterms: Optional list of keyterms for better recognition
        save_raw_json: Save raw Deepgram API response for debugging
        auto_save_keyterms: Automatically save keyterms to CSV
        numerals: Convert spoken numbers to digits
        filler_words: Include filler words in transcription
        detect_language: Auto-detect language
        measurements: Convert spoken measurements
        diarization: Enable speaker diarization
        utterances: Enable utterance segmentation
        paragraphs: Enable paragraph formatting
        dictation: Convert spoken punctuation to symbols
        multichannel: Process stereo channels separately
        redact: List of redaction types
        replace: List of replacement terms
        utt_split: Utterance split threshold
        sentiment: Enable sentiment analysis
        summarize: Enable summarization
        topics: Enable topic detection
        intents: Enable intent detection
        detect_entities: Enable entity detection
        search: List of search terms
        tag: Request label tag
        engine: ASR engine — "deepgram" (cloud) or "whisper" (local)
        whisper_model: faster-whisper model when engine=whisper
        speaker_labels: Keep "[speaker N]" tags in subtitle cues (default: strip)

    Returns:
        AsyncResult: Celery async result for tracking batch progress
    """
    # Options travel by keyword so a signature change can never silently shift
    # one option into another's slot.
    options = dict(
        model=model,
        language=language,
        profanity_filter=profanity_filter,
        force_regenerate=force_regenerate,
        enable_transcript=enable_transcript,
        keyterms=keyterms,
        save_raw_json=save_raw_json,
        auto_save_keyterms=auto_save_keyterms,
        numerals=numerals,
        filler_words=filler_words,
        detect_language=detect_language,
        measurements=measurements,
        diarization=diarization,
        utterances=utterances,
        paragraphs=paragraphs,
        dictation=dictation,
        multichannel=multichannel,
        redact=redact,
        replace=replace,
        utt_split=utt_split,
        sentiment=sentiment,
        summarize=summarize,
        topics=topics,
        intents=intents,
        detect_entities=detect_entities,
        search=search,
        tag=tag,
        engine=engine,
        whisper_model=whisper_model,
        speaker_labels=speaker_labels,
    )
    jobs = [transcribe_task.s(str(f), **options) for f in files]
    # Use group() instead of chord to allow progress tracking
    # GroupResult allows the API to query individual task states
    job_group = group(jobs)
    result = job_group.apply_async()

    # Save the GroupResult so it can be restored later
    result.save()

    return result
