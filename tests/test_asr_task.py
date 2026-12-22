#!/usr/bin/env python3
"""
Tests for engine selection in transcribe_task (web/tasks.py).

Engine logic itself is covered in test_asr_engine.py / test_srt_writer.py;
here we test the task glue: the conditional DEEPGRAM_API_KEY gate, the whisper
branch (normalized SRT written, detected-language sidecar naming, per-segment
progress updates), and that the deepgram path is untouched. WhisperEngine is
patched with a fake so no model loads.
"""

import importlib
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _install_task_dependency_stubs():
    if "deepgram" not in sys.modules:
        deepgram = types.ModuleType("deepgram")
        deepgram.DeepgramClient = type("DeepgramClient", (), {})
        sys.modules["deepgram"] = deepgram
    if "deepgram_captions" not in sys.modules:
        deepgram_captions = types.ModuleType("deepgram_captions")
        deepgram_captions.DeepgramConverter = object
        deepgram_captions.srt = object()
        sys.modules["deepgram_captions"] = deepgram_captions
    if "redis" not in sys.modules:
        redis_module = types.ModuleType("redis")

        class DummyRedis:
            def get(self, *a, **k):
                return None

            def set(self, *a, **k):
                return True

            def setex(self, *a, **k):
                return True

            def exists(self, *a, **k):
                return False

            def delete(self, *a, **k):
                return 0

        redis_module.from_url = lambda *a, **k: DummyRedis()
        sys.modules["redis"] = redis_module
    if "celery" not in sys.modules:
        celery_module = types.ModuleType("celery")

        class DummyCelery:
            def __init__(self, *a, **k):
                self.conf = SimpleNamespace(task_routes={})

            def task(self, *a, **k):
                def decorator(func):
                    return func

                return decorator

        celery_module.Celery = DummyCelery
        celery_module.group = lambda *a, **k: None
        celery_module.chord = lambda *a, **k: None
        sys.modules["celery"] = celery_module


_install_task_dependency_stubs()
tasks_module = importlib.import_module("web.tasks")

from core.asr_engine import NormalizedResult, NormalizedSegment, NormalizedWord  # noqa: E402


class RecordingTaskContext:
    def __init__(self):
        self.states = []

    def update_state(self, state=None, meta=None):
        self.states.append({"state": state, "meta": meta or {}})


def _normalized_result(language="en"):
    return NormalizedResult(
        segments=[
            NormalizedSegment(
                start=0.0,
                end=2.0,
                text="Hello there.",
                words=[
                    NormalizedWord(word="Hello", start=0.0, end=1.0),
                    NormalizedWord(word="there.", start=1.2, end=2.0),
                ],
            )
        ],
        detected_language=language,
    )


def _make_fake_whisper_engine(result=None, fail=False):
    record = {"instances": [], "calls": []}

    class FakeWhisperEngine:
        def __init__(self, model=None, **kwargs):
            self.model = model
            record["instances"].append({"model": model, **kwargs})

        def transcribe(self, buf, opts, progress_callback=None):
            record["calls"].append({"buf_len": len(buf), "opts": opts})
            if fail:
                raise RuntimeError("boom")
            if progress_callback is not None:
                progress_callback(2.0, 10.0)
            return result or _normalized_result()

    return FakeWhisperEngine, record


def _common_patches(monkeypatch, tmp_path, dg_key=""):
    audio_file = tmp_path / "audio.mp3"
    audio_file.write_bytes(b"fake-audio")
    monkeypatch.setattr(tasks_module, "DG_KEY", dg_key)
    monkeypatch.setattr(tasks_module, "_save_job_log", lambda *a, **k: None)
    monkeypatch.setattr(tasks_module, "get_video_duration", lambda *a, **k: 60.0)
    monkeypatch.setattr(tasks_module, "extract_audio", lambda *a, **k: audio_file)
    monkeypatch.setattr(tasks_module, "load_keyterms_from_csv", lambda *a, **k: None)
    # Simulate the -local image (faster-whisper installed); the availability
    # fail-fast has its own dedicated test below.
    monkeypatch.setattr(tasks_module, "whisper_available", lambda: True)


def test_whisper_task_runs_without_deepgram_key(monkeypatch, tmp_path):
    """The zero-cloud path: no DEEPGRAM_API_KEY, engine=whisper — must succeed."""
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    fake_engine, record = _make_fake_whisper_engine()
    _common_patches(monkeypatch, tmp_path, dg_key="")
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)
    monkeypatch.setattr(
        tasks_module,
        "transcribe_file",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("cloud path must not run")),
    )

    result = tasks_module.transcribe_task(
        RecordingTaskContext(), str(media), language="en", engine="whisper"
    )

    assert result["status"] == "ok"
    assert result["engine"] == "whisper"
    srt_path = tmp_path / "episode.eng.srt"
    assert srt_path.exists()
    assert "Hello there." in srt_path.read_text(encoding="utf-8")
    assert record["calls"], "whisper engine was never invoked"


def test_deepgram_task_still_requires_key(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    _common_patches(monkeypatch, tmp_path, dg_key="")

    with pytest.raises(RuntimeError, match="DEEPGRAM_API_KEY"):
        tasks_module.transcribe_task(RecordingTaskContext(), str(media), language="en")


class FakeDeepgramApiError(Exception):
    """Same shape as deepgram-sdk v7's ApiError (status_code, headers, body)."""

    def __init__(self, status_code, body):
        super().__init__()
        self.status_code = status_code
        self.headers = {}
        self.body = body


@pytest.mark.parametrize(
    "status, expected",
    [
        (401, "Deepgram API key is invalid or expired"),
        (429, "Deepgram rate limit exceeded"),
        (500, "Deepgram request failed (HTTP 500)"),
    ],
)
def test_deepgram_api_error_becomes_readable_runtime_error(monkeypatch, tmp_path, status, expected):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    _common_patches(monkeypatch, tmp_path, dg_key="bad-key")
    logged = []
    monkeypatch.setattr(tasks_module, "_save_job_log", lambda entry: logged.append(entry))

    def reject(*a, **k):
        raise FakeDeepgramApiError(status, {"err_msg": "Invalid credentials."})

    monkeypatch.setattr(tasks_module, "transcribe_file", reject)

    with pytest.raises(RuntimeError) as excinfo:
        tasks_module.transcribe_task(RecordingTaskContext(), str(media), language="en")

    assert type(excinfo.value) is RuntimeError
    assert str(excinfo.value).startswith(expected)
    assert logged[-1]["error"].startswith(expected)


def test_unknown_engine_rejected(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    _common_patches(monkeypatch, tmp_path, dg_key="key")

    with pytest.raises(ValueError, match="engine"):
        tasks_module.transcribe_task(
            RecordingTaskContext(), str(media), language="en", engine="siri"
        )


def test_whisper_unavailable_fails_fast_before_extraction(monkeypatch, tmp_path):
    """Lean image + whisper job: fail with an actionable message, not a lazy
    ModuleNotFoundError after burning audio-extraction time."""
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    _common_patches(monkeypatch, tmp_path, dg_key="")
    monkeypatch.setattr(tasks_module, "whisper_available", lambda: False)
    extracted = []
    monkeypatch.setattr(tasks_module, "extract_audio", lambda *a, **k: extracted.append(1))

    with pytest.raises(RuntimeError, match="faster-whisper is not installed"):
        tasks_module.transcribe_task(
            RecordingTaskContext(), str(media), language="en", engine="whisper"
        )
    assert not extracted, "audio extraction must not run when the engine is unavailable"


def test_whisper_model_passed_to_engine(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    fake_engine, record = _make_fake_whisper_engine()
    _common_patches(monkeypatch, tmp_path)
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)

    tasks_module.transcribe_task(
        RecordingTaskContext(),
        str(media),
        language="en",
        engine="whisper",
        whisper_model="base",
    )

    assert record["instances"][0]["model"] == "base"


def test_whisper_detected_language_names_sidecar(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    fake_engine, _ = _make_fake_whisper_engine(result=_normalized_result(language="es"))
    _common_patches(monkeypatch, tmp_path)
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)

    result = tasks_module.transcribe_task(
        RecordingTaskContext(),
        str(media),
        language="en",
        detect_language=True,
        engine="whisper",
    )

    assert result["srt"].endswith("episode.spa.srt")
    assert (tmp_path / "episode.spa.srt").exists()


def test_whisper_progress_reaches_celery_state(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    fake_engine, _ = _make_fake_whisper_engine()
    _common_patches(monkeypatch, tmp_path)
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)
    ctx = RecordingTaskContext()

    tasks_module.transcribe_task(ctx, str(media), language="en", engine="whisper")

    progress = [
        s["meta"]
        for s in ctx.states
        if s["state"] == "PROGRESS" and "progress_seconds" in s["meta"]
    ]
    assert progress and progress[0]["progress_seconds"] == 2.0
    assert progress[0]["total_seconds"] == 10.0


def test_whisper_transcript_written_from_segments(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    fake_engine, _ = _make_fake_whisper_engine()
    _common_patches(monkeypatch, tmp_path)
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)

    result = tasks_module.transcribe_task(
        RecordingTaskContext(),
        str(media),
        language="en",
        engine="whisper",
        enable_transcript=True,
    )

    transcript = tmp_path / "Transcripts" / "episode.transcript.speakers.txt"
    assert transcript.exists()
    assert "Hello there." in transcript.read_text(encoding="utf-8")
    assert result["status"] == "ok"


def test_whisper_skip_logic_still_applies(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    (tmp_path / "episode.eng.srt").write_text("existing")
    fake_engine, record = _make_fake_whisper_engine()
    _common_patches(monkeypatch, tmp_path)
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)

    result = tasks_module.transcribe_task(
        RecordingTaskContext(), str(media), language="en", engine="whisper"
    )

    assert result["status"] == "skipped"
    assert not record["calls"]


def _deepgram_patches(monkeypatch, tmp_path, gap_fill_on):
    _common_patches(monkeypatch, tmp_path, dg_key="key")
    monkeypatch.setattr(tasks_module, "transcribe_file", lambda *a, **k: SimpleNamespace())

    def fake_write_srt(resp, dest, **k):
        dest.write_text("1\n00:00:01,000 --> 00:00:02,000\nHi.\n", encoding="utf-8")

    monkeypatch.setattr(tasks_module, "write_srt", fake_write_srt)
    calls = []

    def fake_fill(srt_path, audio, resp, language, replace=None, progress=None):
        calls.append(srt_path)
        if progress:
            progress(0, 1)
        return 3

    monkeypatch.setattr(tasks_module, "gap_fill_srt", fake_fill)
    if gap_fill_on:
        monkeypatch.setenv("GAP_FILL", "on")
    else:
        monkeypatch.delenv("GAP_FILL", raising=False)
    import core.gap_fill as gf

    monkeypatch.setattr(gf, "whisper_available", lambda: True)
    return calls


def test_deepgram_gap_fill_off_by_default(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    calls = _deepgram_patches(monkeypatch, tmp_path, gap_fill_on=False)
    result = tasks_module.transcribe_task(RecordingTaskContext(), str(media), language="en")
    assert result["status"] == "ok"
    assert calls == []
    assert "gap_fill_cues" not in result


def test_deepgram_gap_fill_runs_when_enabled(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    calls = _deepgram_patches(monkeypatch, tmp_path, gap_fill_on=True)
    ctx = RecordingTaskContext()
    result = tasks_module.transcribe_task(ctx, str(media), language="en")
    assert result["status"] == "ok"
    assert len(calls) == 1
    assert result["gap_fill_cues"] == 3
    stages = [s["meta"].get("stage") for s in ctx.states]
    assert "gap_filling" in stages


def test_deepgram_gap_fill_skipped_with_speaker_labels(monkeypatch, tmp_path):
    media = tmp_path / "episode.mkv"
    media.write_text("video")
    calls = _deepgram_patches(monkeypatch, tmp_path, gap_fill_on=True)
    tasks_module.transcribe_task(
        RecordingTaskContext(), str(media), language="en", speaker_labels=True
    )
    assert calls == []


def test_auto_save_keeps_episode_terms_out_of_the_show_list(monkeypatch, tmp_path):
    media = tmp_path / "Party Down" / "Season 03" / "Party Down - S03E02 - Jack Botty's Party.mkv"
    media.parent.mkdir(parents=True)
    media.write_text("video")
    fake_engine, record = _make_fake_whisper_engine()
    _common_patches(monkeypatch, tmp_path)
    monkeypatch.setattr(tasks_module, "WhisperEngine", fake_engine)
    monkeypatch.setenv("EPISODE_GUESTS", "on")
    monkeypatch.setattr(tasks_module, "episode_guest_keyterms", lambda m: ["Sadie", "jack botty"])
    saved = []
    monkeypatch.setattr(
        tasks_module, "save_keyterms_to_csv", lambda vp, terms: saved.append(list(terms)) or True
    )

    tasks_module.transcribe_task(
        RecordingTaskContext(),
        str(media),
        language="en",
        engine="whisper",
        keyterms=["Henry Pollard"],
        auto_save_keyterms=True,
    )

    sent = record["calls"][0]["opts"].keyterms
    assert "Jack Botty" in sent and sent[-2:] == ["Henry Pollard", "Sadie"]
    assert saved == [["Henry Pollard"]]
