# Changelog

All notable changes to Subgeneratorr will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [3.6.0] - 2026-12-22

Keyterm reliability release: over-long lists no longer fail a transcription, generated lists
are less likely to contain invented names, and guest characters can be added per episode.

### Added
- **Episode guest names as keyterms** (`EPISODE_GUESTS`, off by default). The worker looks up
  the guest cast of the episode being transcribed on TVmaze and adds the character names for
  that request only. Names are used only when the show, year and episode title all match, and a
  failed lookup never stops a transcription. It sends show titles to tvmaze.com.

### Changed
- The keyterm prompt no longer tells the model to search sources it cannot reach, and no
  longer asks for at least 20 terms. It asks only for terms the model is confident about.

### Fixed
- Keyterm lists over Deepgram's 500-token limit no longer fail the transcription. They are
  trimmed from the end, and generated terms never push out ones you added yourself.
- Auto-saving keyterms no longer adds one episode's title terms to the whole show's list.
- Quality tags such as `WEBRip-1080p` are no longer sent as episode-title keyterms.
- One generated term longer than six words no longer discards the whole list.

## [3.5.0] - 2026-12-18

Subtitle readability release. Generated subtitles now follow the conventions professional
subtitlers work to (Netflix Timed Text Style Guide, BBC Subtitle Guidelines, and the
reading-speed and line-length guidance behind the FCC and DCMP caption standards), and the
change is measured against professional subtitles rather than judged by eye. Across five
Party Down episodes, cue breaks land where the professional subtitles break 77% of the time,
up from 63%, with word error rate unchanged (12.1% → 12.3%).

### Changed
- **Subtitles now follow broadcast readability conventions** (Netflix Timed Text Style
  Guide / BBC guidelines) on both engines. Cues end at sentence boundaries instead of
  every eight words, use up to two lines of 42 characters with breaks after punctuation
  and never after an article or preposition, stay up at least 5/6 s and long enough to
  read at 17 characters per second, and are chained with a 2-frame gap so they don't
  flicker between lines. With diarization on, two speakers trading short lines share
  one cue as hyphenated dialogue. The `deepgram-captions` dependency is gone: Deepgram
  and local Whisper output share one cue builder (`core/srt_writer.py`).
- **Extracted audio is lossless FLAC instead of MP3.** MP3 masking smears quiet speech under
  music; FLAC gave 17% more words on a music-heavy clip. Uploads are about 11x larger (a 3 h
  film is ~300 MB) at no extra Deepgram cost, since billing is per audio minute. The
  Deepgram batch timeout is now 10 min per file. `AUDIO_EXTRACT_CODEC=mp3` restores small
  uploads for slow connections.
- **Dialogue cues pair only very short exchanges** (both lines under 1 s). Pairing longer
  lines from two speakers diverged from professional subtitling: rhythm agreement with the
  Party Down S3 reference subtitles rose from 73.7% to 77.2%, and fewer cues carry dashes
  from diarization noise.

### Added
- **Experimental: Whisper gap-fill for Deepgram subtitles** (`GAP_FILL=on`, off by default,
  `-local` image, web UI/worker only — the CLI has no hook). Nova-3 drops shouted or
  overlapping dialogue under loud music, leaving long blanks. Each span of at least
  `GAP_FILL_MIN_SECONDS` (default 10) with no Deepgram word gets a speech pre-check; blanks
  with speech are re-transcribed by the local faster-whisper model and merged in. Deepgram
  cues are never changed. Decode time per file is capped by `GAP_FILL_BUDGET_SECONDS`
  (default 600). Skipped when profanity filtering, redaction, speaker labels, multichannel or
  language detection is on. Transcript and raw-JSON outputs do not include filled cues. Set
  `GAP_FILL` on both the web and worker containers (the web uses it for the batch timeout).
  Evaluated in-sample on 40 blanks from 4 files against official subtitles: 8 blanks decoded,
  23 correct cues and 3 wrong ones added, about 25% of the missed dialogue recovered, and no
  added time on a dialogue-heavy episode whose blanks were music.
- **Subtitle benchmark** (`scripts/subtitle_benchmark.py`): scores generated subtitles
  against professional ones — word error rate, sync, rhythm (how often cue breaks land on
  the same word) and layout stats — so cue-policy changes are measured, not eyeballed.
  `--scan DIR` pairs `*.eng.srt` with `*.en.hi.srt` automatically.
- **Episode-title keyterms**: the worker adds names from the episode title (the full title,
  a name before a possessive, codes like "KSGY-95") to the show's keyterm CSV, catching
  guest characters a show-wide list misses ("Jack Botty" 0 → 3 correct in Party Down S03E02).
- **Sung lyrics are marked with ♪** (`MUSIC_MARKERS`, on by default in the `-local` image).
  A bundled YAMNet audio classifier (MIT, ~15 MB ONNX) scores each cue; a cue is lyrics when
  Singing beats Speech and music is present, and only in runs of sung cues, so dialogue
  shouted over party music and a lone cheer stay unmarked. ~30 s per episode. Across six
  Party Down episodes it marked exactly the two songs (karaoke and a live band).
- **Subtitle edges snap to scene cuts** (`SHOT_CHANGES`, off by default). Cue starts and
  ends within 0.5 s of a cut move onto it, so text doesn't hang over a cut for a few
  frames; a start never moves more than 0.2 s later than the speech. Party Down S03E02:
  cues hanging over a cut 195 → 36. Costs ~2.5 min per 30 min episode on 2 cores.
- **Text fixes before cueing** (`SUBTITLE_TEXT_FIXES`, on): compounds ASR splits are
  re-joined ("sci fi" → "sci-fi", "DJ ing" → "DJing", "pre owned" → "pre-owned") and a
  number that starts a sentence is spelled out ("40 people" → "Forty people").
- **Stutter handling** (`SUBTITLE_STUTTERS`): `verbatim` (default) writes unpunctuated
  stutters Netflix-style ("I-I-I know"); `clean` collapses them ("I, I, I want" → "I want").
  Emphatic repeats ("No, no, no.") are always kept.

### Fixed
- Whisper gap-fill cues are wrapped to two 42-character lines like every other cue.
- Honorifics ("Mr.", "Dr.") no longer end a subtitle cue in the local Whisper writer.

## [3.4.0] - 2026-11-10

### Security
- **Cross-site requests can no longer drive the API.** Five endpoints parsed any request
  body as JSON whatever its content type, so with authentication off (the default for
  local use) a web page open in the same browser could post to `localhost:5000` and
  queue transcription, keyterm or translation jobs. State-changing requests must now
  send `Content-Type: application/json`, and any request a browser marks
  `Sec-Fetch-Site: cross-site` is refused. The keyterm CSV upload still takes
  `multipart/form-data` and the cancel endpoints still take no body. Scripts that
  already send JSON are unaffected; ones that posted JSON without the header now get 415.
- Responses carry `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and
  `X-Frame-Options: SAMEORIGIN`. Set `FRAME_OPTIONS=` (empty) to keep embedding the UI in
  a dashboard iframe on another origin.
- `ollama_host` is validated on keyterm generation and translation as well as on the
  model list, so the worker only ever calls a bare `host:port`.

### Added
- **Translation resumes after a failure.** Progress is saved to `<sidecar>.partial`
  after every window. A run that stops partway (rate limit, timeout, cancelled job)
  picks up after the last finished window next time, so translation already paid for
  is not redone. The checkpoint is ignored if the source subtitle or the model changed.
- `RESULT_EXPIRES_DAYS` (default 7): how long batch status and library-scan results,
  including the CSV export, stay available. It was Celery's default of one day.
- `JOB_LOG_KEEP` (default 1000): per-job JSON logs are pruned to the newest N. They
  grew without limit before.
- `SUBGENERATORR_VERSION` in the example compose files pins the image tag.

### Changed
- **"Missing subtitles" now follows your language.** An embedded subtitle track tagged
  with a different language than the one selected no longer counts as existing
  subtitles, and forced tracks never count. A film with only an embedded Spanish track
  now shows up as missing English subtitles. Untagged tracks still count, and
  Auto-detect and Multi-language accept any track, as before. Expect library scans to
  list more files. API callers opt in with the new `language` parameter on
  `/api/browse`, `/api/search`, `/api/scan` and `/api/library-scan`.
- **The example compose files pull the published GHCR images** instead of building, so
  Quick Start needs no clone. From a clone, `docker compose up -d --build` still builds
  from source.
- Removed the unused `/api/progress` ping stream; the UI has always polled
  `/api/job/<id>` for progress.
- Removed settings that did nothing: `SECRET_KEY` (the app has no sessions) and
  `BAZARR_BASE_URL`/`BAZARR_API_KEY` (the rescan task they fed was never called).
  Leftover values in `.env` are ignored.
- Docs: Multi-language mode now covers 55 languages, following Deepgram's 2026-10-23
  Nova-3 multilingual expansion. No code change was needed: `language=multi` requests
  reach the new model automatically, and Subgeneratorr never read the per-word
  `language` fields that Deepgram says may now be missing.

### Fixed
- **Translating from a translation.** With more than one subtitle next to a video, the
  source was whichever sorted first by name, so `Movie.ara.srt` (an earlier
  translation) was used instead of `Movie.eng.srt`. The source is now the sidecar in
  your transcription language, never one of the requested targets, and the result
  message names the file used.
- A file descriptor leaked on every transcription job, and the temporary audio file
  was left behind when ffmpeg failed or a job was cancelled. Leftovers from cancelled
  jobs are swept when a worker next starts a job.
- Docs: translation target counts (98 everywhere), the profanity filter values
  (`off`/`on`, not `off`/`tag`/`remove`), and the security policy's reporting route.
- **Sideways scrolling on mobile.** The main card could be dragged left and right on
  phones. The hidden radio inputs behind the Cloud/Local engine switch were positioned
  against the sticky action bar instead of their own segment and stuck out past the
  right edge. Long release-style file and folder names
  (`Show.S01E01.1080p.WEB-DL...mkv`) also widened the file list because they contain
  no spaces to wrap at. Names now wrap inside the list, and the card scrolls
  vertically only.

## [3.3.1] - 2026-10-18

### Fixed
- The example compose files now forward `OLLAMA_THINKING_HEADROOM` (web and worker)
  and `SETTINGS_PATH` (web). Before, setting either in `.env` had no effect, because
  the examples pass environment variables to the containers one by one.
- **Keyterm parsing of hedged or labelled replies.** For obscure titles, Claude models
  sometimes answered with a list, a disclaimer paragraph, then a revised list, or with
  labelled groups ("Characters: …"). Disclaimer fragments leaked in as keyterms, and
  lines fused across line breaks ("Corpus Christi Thom"). The parser now strips labels
  and bullets, drops prose lines, keeps a revised list in place of the one it replaces,
  and no longer discards lists wrapped in code fences. Anthropic models now also get
  the keyterm system prompt, which asks for the bare list without caveats.
- The keyterm result toast showed "Cost: $0.000" for very cheap models (Haiku 5.5,
  GPT-6 Luna). Sub-cent costs now show two significant figures, e.g. "$0.0002".
- A file's subtitle dot turns green as soon as its batch completes. Before, it waited
  for a refresh 10 seconds later, and stayed yellow when auto-clear was off or the
  batch had failures.
- The keyterm cost estimate no longer returns HTTP 500 when the provider's API key is
  unset. The estimate is computed locally, so it now shows a price; generating still
  requires the key.
- Two language-settings saves at the same moment (e.g. from two tabs) could overwrite
  each other's list. Saves are now serialised with a file lock (`<SETTINGS_PATH>.lock`).
- Choosing "Customize languages…" could restore a stale transcription language after
  the language had been set by code (settings restore, Reset to defaults).

### Documentation
- Technical docs cover the v3.3 API: `/api/languages`,
  `/api/languages/translation-support`, `/api/settings/languages` and
  `/api/ollama/models`, Ollama for `/api/keyterms/generate`, and the `providers` and
  `llm_models` fields of `/api/config` and `/api/capabilities`.
- Language counts updated throughout (99 Whisper languages, 98 translation targets).
- README screenshots and the demo GIF retaken on the v3.3 UI (current pricing and
  models, Ollama model picker in the Translate panel), plus a new screenshot of the
  Customize languages panel.

## [3.3.0] - 2026-10-18

### Added
- **Ollama for keyterm generation.** The keyterm panel gains an "Ollama (Local · Free)"
  provider, so a fully local stack (Whisper + Ollama) no longer needs hand-written
  keyterm lists. `/api/keyterms/generate` accepts `provider=ollama` with `ollama_host`.
- **Installed-model picker for Ollama.** In both the keyterm and Translate panels the
  Model dropdown lists the models installed on the Ollama server
  (`GET /api/ollama/models`, a proxy for Ollama's `/api/tags`), with a refresh button
  and a Host field. If the server can't be reached, it falls back to a free-text name.
- **Customize languages panel.** "Customize languages…" at the end of the language
  dropdowns opens a dialog (Transcription / Translation tabs, search, all/none) that
  trims the lists to the languages you use. Saved server-side through
  `GET/PUT /api/settings/languages` to `SETTINGS_PATH` (default
  `/logs/subgeneratorr-settings.json`, on the existing logs volume, so no compose
  change is needed). Keeping everything selected lets future languages appear
  automatically.
- **Engine-aware transcription languages.** The dropdown follows the Cloud/Local
  switch: Nova-3's 91 codes (regional variants, Multi-language) for Cloud, and
  Whisper's 99 languages for Local. 40 Whisper-only languages (Welsh, Swahili,
  Yoruba, Icelandic, Basque, Malayalam, and more) are now selectable, each with an
  ISO 639-2 sidecar tag.
- **Model-aware translation targets.** Translation now offers 98 targets. Languages
  the selected model's card doesn't list are greyed out under "Not supported by
  <model>"; already-picked ones get a ⚠ chip. Cloud models support everything. Ollama
  families (Qwen, Gemma, Llama, Mistral, Aya, Command R, Phi, gpt-oss) map to their
  published lists, and unknown models stay fully selectable with an "unverified"
  note. The check is advisory: the backend never blocks a translation.
- `GET /api/languages` and `GET /api/languages/translation-support` serve the new
  single language catalog (`core/languages.py`) and per-model support table
  (`core/model_languages.py`).
- `OLLAMA_THINKING_HEADROOM` (default 8192) adds token budget to every Ollama call,
  so thinking models have room to reason before they answer.

### Fixed
- Thinking-only Ollama models (for example `qwen3:4b`) spent the whole keyterm budget
  reasoning and returned nothing. Ollama calls now get thinking headroom, and inline
  `<think>` blocks are stripped.
- Translation replies made of bare strings (qwen3 answers `{"output": [...]}`) are
  accepted when the cue count matches. Before, every such window fell back to slow
  per-cue requests.
- The web UI waits up to 11 min (keyterms) and 60 min (translation) for Ollama jobs
  before giving up, instead of the 3 and 5 min used for cloud models.

## [3.2.0] - 2026-10-17

### Added
- **Four new Nova-3 transcription languages**: Assamese (`as`), Kazakh (`kk`),
  Mongolian (`mn`), and Pashto (`ps`). Each has a language-tagged sidecar
  (`.asm.srt`, `.kaz.srt`, `.mon.srt`, `.pus.srt`), audio-stream matching, and a
  web-UI dropdown entry. All four are also LLM translation targets, bringing
  translation coverage from 54 to 58 languages.
- `DEEPGRAM_TIMEOUT` sets the per-request upload timeout (default 900 s).
  deepgram-sdk 7.x defaults to 60 s, which fails on feature-length audio.
- `/api/capabilities` now returns `llm_models`, the provider → model catalog.
- `OLLAMA_TIMEOUT` sets the per-request Ollama timeout (default 600 s).

### Changed
- **LLM models refreshed** for keyterm generation and translation:
  - Claude Sonnet 5.5 / Haiku 5.5
  - GPT-6.1 Sol / GPT-6 Luna
  - Gemini 3.8 Flash / 3.5 Flash-Lite

  The catalog (labels, prices, per-model request options) lives in one place,
  `core/llm_providers.py`. The Web UI reads it, so the dropdowns, cost estimates,
  and backend can no longer drift apart. Each model is pinned to its lowest
  thinking/reasoning setting, keeping keyterm and translation calls fast and cheap.
  Retired model ids (`claude-sonnet-4-6`, `gpt-4.1`, `gemini-2.5-flash`, …) are still
  accepted and map to their replacements, so saved settings and API clients keep
  working.
- **Deepgram SDK 7.x** (`deepgram-sdk==7.*`) and **deepgram-captions 2.x**.
  Responses are normalized with `core.transcribe.response_to_dict`.
- Dependency majors: flask 3.1, celery 5.6, redis-py 6.4, gunicorn 26, gevent 26, anthropic 1.x,
  openai 3.x, google-genai 2.x.
- CI: actions/checkout v7, actions/setup-python v7, ruff 0.17.1.

### Fixed
- **CLI used Deepgram's legacy v1 diarizer**: the CLI now shares the Web
  transcription path and its v2 `diarize_model`.
- Keyterm generation without an explicit model defaulted to `claude-sonnet-4`,
  an id the backend rejected. It now uses the provider's default model.
  Unknown model ids now return HTTP 400 instead of failing inside the worker.
- **Speaker transcripts were lowercase with no punctuation**: they used Deepgram's raw
  `word` tokens instead of `punctuated_word` (Web and CLI). They now match the SRT's
  casing and punctuation.
- **Ollama on slow hardware burned ~30 minutes per translation window**: the
  OpenAI SDK silently retried timed-out local generations twice. Ollama requests
  are no longer retried, and a timeout reports an actionable error
  ("try a smaller model or raise OLLAMA_TIMEOUT").
- **Deepgram cost estimates used a flat $0.0057/min**: they now follow Deepgram's
  published rates and the options chosen: $0.0043/min base, $0.0052/min for `multi`,
  +$0.0013/min with keyterms, +$0.0020/min with redaction (`deepgram_rate_per_minute`,
  shared by Web and CLI). Local-Whisper batches no longer show a Deepgram price in the
  chunk-confirmation dialog.
- **Removed English (Ireland) `en-IE` and English (Canada) `en-CA`** from the
  language list. Deepgram rejects both with HTTP 400 (verified with live probes).
- Claude responses that begin with a thinking block, refusals, and truncated
  (max-token) responses are now handled for every provider instead of returning
  empty keyterms or a crash.
- A keyterm parameter test swallowed every exception and could never fail.
  It now asserts the real request shape.
- Docs claimed Ollama could generate keyterms; it is a translation-only provider.
- Keyterm-generation API docs described a synchronous response. The endpoint
  returns a `task_id` to poll.

### Changed (docs)
- **Docs: technical reference now covers the v3 engine architecture** — new
  "ASR Engines (Cloud and Local)" section in `docs/technical.md` documenting the
  `ASREngine` interface, capability gating via `/api/capabilities`, the whisper
  engine's option mapping and anti-hallucination settings, the native SRT writer's
  cue rules, and the `default`/`local` image build targets. Added the `ASR_ENGINE`,
  `WHISPER_*`, and `SPEAKER_LABELS` variables to the environment reference and the
  `/api/capabilities` endpoint to the API section.
- Roadmap moved the local engine from "planned" to "completed"; `SECURITY.md`
  supported versions updated to 3.x; README no longer labels the local engine as beta.
- CLI integration-test planning docs moved from `tests/` to `docs/testing/` so the
  `tests/` directory is just the pytest suite plus a short README.
- **Docs: refreshed all README screenshots and the demo GIF to the v3.1 UI** —
  the old captures predated the Cloud/Local engine switch and the collapsible
  Keyterms/Transcription Settings/Translate sections. Added a new Translate-panel
  screenshot showing target-language chips (including the new Punjabi and Georgian
  targets) with the live cost estimate. Demo library rebuilt from Creative Commons /
  public-domain titles (Blender open movies, Pioneer One, Night of the Living Dead).

## [3.1.0] - 2026-08-30

### Added
- **Five new Nova-3 transcription languages** — Afrikaans (`af`), Armenian (`hy`),
  Georgian (`ka`), Nepali (`ne`), and Punjabi (`pa`), following Deepgram's August 2026
  Nova-3 expansion (batch and streaming). Each gets a language-tagged sidecar
  (`.afr.srt`, `.arm.srt`, `.geo.srt`, `.nep.srt`, `.pan.srt`), audio-stream matching,
  and a web-UI dropdown entry. All five are also available as LLM translation targets,
  bringing translation coverage from 49 to 54 languages.

## [3.0.0] - 2026-07-14

### Added
- **Local transcription engine (Whisper).** An opt-in `-local` Docker image bundles [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (CPU, int8) with the `small` model baked in, so the whole pipeline — transcription, keyterms, and translation (via Ollama) — can run offline with nothing leaving your machine and no per-minute cost. Deepgram Nova-3 remains the default engine, and its output is unchanged apart from the new speaker-label default described under Changed. Select the engine per job in the Web UI (or set `ASR_ENGINE=whisper`); `DEEPGRAM_API_KEY` is no longer required when running local-only. Includes a native SRT writer with readability-focused cue segmentation (max 2×42-char lines, ≤7 s cues, splits at sentence ends and silence gaps), VAD + anti-hallucination settings tuned for movie/TV audio, per-segment progress reporting, a model picker with RAM/speed guidance, and `examples/docker-compose.local.example.yml` for a fully-local stack. Web UI options the local engine can't support (audio intelligence, redaction, diarization, and so on) hide automatically via the new `/api/capabilities` endpoint; keyterms map to whisper hotwords (best-effort, capped). The CLI honors `ASR_ENGINE=whisper` for subtitle generation via the new `subgeneratorr-cli-local` image (or `pip install faster-whisper` on the lean one).

### Changed
- Cloud-engine subtitles no longer embed `[speaker N]` tags by default — cues read as on-screen dialogue and match the local engine's output style. Diarization itself still runs and still powers speaker-mapped transcripts. Re-enable the tags per job with the new "Speaker labels in subtitles" toggle in the web UI, or `SPEAKER_LABELS=1` for the CLI.

### Fixed
- The Web UI now reflects the server's engine configuration: `/api/capabilities` reports whether each engine is actually installed, the UI preselects `ASR_ENGINE` and disables engines the running image can't execute (the lean image previously offered a Local engine that failed every job with a `ModuleNotFoundError`), and the whisper model picker follows `WHISPER_MODEL` instead of silently overriding it with `small`.
- `/api/submit` rejects whisper jobs when faster-whisper is not installed, and the worker fails fast before audio extraction instead of dying mid-batch on a lazy import; the CLI performs the same check at startup.
- Batch timeouts are engine-aware: local whisper jobs (near-realtime) get a 4-hour-per-file budget instead of being falsely flipped to TIMEOUT after 10 minutes while still transcribing.
- Deepgram-only options (audio intelligence, raw JSON dumps) restored from saved preferences are dropped from whisper submissions instead of being silently ignored, and the worker logs a warning if such a request still arrives; the CLI logs when `SAVE_RAW_JSON=1` has nothing to save locally.
- The whisper model cache evicts the previous model before loading a new one — switching small → medium → large-v3 across jobs no longer accumulates ~5 GB and OOM-kills a memory-capped worker.
- Switching engines refreshes the cost estimate immediately (a broken function reference kept showing Deepgram pricing for $0 local runs until the file selection changed), and `/api/estimate` validates the `engine` value like `/api/submit` does.
- API requests that omit `engine` now follow the server's `ASR_ENGINE` instead of always assuming Deepgram — on a zero-cloud deploy, a bare `/api/submit` or `/api/estimate` call no longer routes to the cloud engine and fails on the missing key. An invalid `ASR_ENGINE` value falls back to Deepgram (with a logged warning) rather than reaching the UI's engine picker.
- The Cloud engine now reports unavailable when `DEEPGRAM_API_KEY` is not set: the web UI greys it out exactly like the missing local engine, and `/api/submit` rejects keyless cloud jobs with an actionable message instead of letting every file fail in the worker.
- Batch status forwards the local engine's per-file progress (`progress_seconds`/`total_seconds`), and the web UI shows a live percentage while whisper transcribes — long local jobs previously sat on a static "Transcribing..." for hours.
- The `-local` images bake model-cache ownership at build time and the entrypoints only chown mismatched files, so recreating a container no longer copies the ~500 MB baked model into the writable layer on every start.

## [2.4.0] - 2026-06-26

### Added
- LLM-powered subtitle translation. Translate a generated SRT into one or more target languages and write language-tagged sidecars (`.spa.srt`, `.fre.srt`, and so on) that Plex, Jellyfin, and Emby auto-detect. Timing is copied from the source verbatim so translations stay in sync, and the show's keyterms are passed to the model as a glossary. Available in the web UI Translate panel via `POST /api/translate`.
- 49 target languages for translation, written with the same media-server language tags used for transcription output.
- Ollama as a fourth LLM provider for keyterm generation and translation. Set `OLLAMA_HOST` to a local Ollama server (OpenAI-compatible endpoint) to translate fully offline at no cost; the cost estimate reports $0.00. The cloud providers (Anthropic, OpenAI, Google) are unchanged.
- Gujarati (`gu`) and Thai (`th`) in the transcription language dropdown. Gujarati is a
  Nova-3 language that was not previously offered; Thai was already supported by the
  backend but was missing from the menu.

### Changed
- Refreshed the web UI: Keyterms, Transcription Settings, and Translate are now collapsible sections (click-to-open, collapsed by default) so the page stays focused on the primary transcribe flow — a big improvement on mobile. Each section's open/closed state and the light/dark theme are remembered across reloads. The Translate panel is also a self-contained card that surfaces its cost estimate up front (instead of hiding it behind the settings gear) and shows provider status as the same colored dot used elsewhere. ("Translate Subtitles" shortened to "Translate".)
- Profanity filter is now a single on/off toggle. The previous Off/Tag/Remove options all
  produced the same request because Deepgram's `profanity_filter` is boolean (it masks
  with asterisks), so Tag and Remove behaved identically. Saved Tag/Remove preferences are
  treated as on.
- Numerals formatting now also applies in Multi-language mode, following Deepgram's
  expansion of numerals to the Nova-3 multilingual languages (Subgeneratorr already sent
  `numerals` regardless of language; the control's tooltip now notes this).
- No change was required for Deepgram's May 2026 `nova-3-medical` batch model upgrade
  (improved medical-term recognition, ~97.20% KRR): Subgeneratorr already uses
  `model=nova-3-medical`, so existing medical jobs benefit automatically.

### Fixed
- Sixteen languages that transcribe correctly but were tagged with the neutral `.und.srt`
  suffix now produce proper ISO 639-2/B sidecars (for example `.tam.srt`, `.ben.srt`,
  `.srp.srt`) so Plex, Jellyfin, and Emby can identify them: Belarusian (`be`→`bel`),
  Bengali (`bn`→`ben`), Bosnian (`bs`→`bos`), Croatian (`hr`→`hrv`), Gujarati (`gu`→`guj`),
  Hebrew (`he`→`heb`), Kannada (`kn`→`kan`), Macedonian (`mk`→`mac`), Marathi (`mr`→`mar`),
  Persian (`fa`→`per`), Serbian (`sr`→`srp`), Slovenian (`sl`→`slv`), Tagalog (`tl`→`tgl`),
  Tamil (`ta`→`tam`), Telugu (`te`→`tel`), and Urdu (`ur`→`urd`). The same mapping gap had
  blocked these as translation targets (HTTP 400 "Unsupported target language(s)").
- Translation no longer drops cues when the model returns blank or empty output for a line;
  the source text is kept so the translated SRT always has the same cue count and timing as
  its source.
- The Celery worker now has its own Docker healthcheck (`celery inspect ping`) so an
  unhealthy worker surfaces in `docker compose ps` and orchestration instead of failing
  silently.

## [2.3.0] - 2026-06-19

### Added
- Chinese language options in the web UI: Mandarin Simplified (`zh`), Mandarin Traditional (`zh-Hant`), and Cantonese (`zh-HK`). Available on the `nova-3` model (not `nova-3-medical`, which stays English-only).
- PHI (medical) and aggressive-numbers redaction options in the web UI. PHI works best with the `nova-3-medical` model.

### Changed
- Diarized batch jobs now use Deepgram's v2 speaker diarization model (`diarize_model=v2`) for improved multi-speaker accuracy. Sent via the SDK addons parameter because the installed `deepgram-sdk` 3.x does not serialize `diarize_model` on `PrerecordedOptions`.

### Fixed
- Mobile accessibility: re-enabled pinch-zoom (removed `user-scalable=no` from the viewport) and kept text-entry fields at 16px so iOS Safari no longer auto-zooms on focus.
- Mobile touch targets: raised the settings gear, AI-config toggle, language selector, and advanced-settings toggle to the 44px minimum tap size.
- Windows: `web` and `worker` containers no longer restart-loop with `exec /entrypoint.sh: no such file or directory`. Pinned `*.sh` and the Dockerfiles to LF via `.gitattributes` and strip CRLF at build time so existing Windows clones build without re-cloning. (#1)

## [2.2.0] - 2026-06-14

### Added
- Web UI screenshots and workflow GIF in README (launch gate visuals)
- Ruff linting and formatting in CI (`make lint` / `make fmt`; `ruff check` + `ruff format --check` gate on every push)
- Trivy vulnerability scan in the publish workflow (report-only: surfaces fixable HIGH/CRITICAL CVEs in the build log, non-blocking)
- OCI image labels (`org.opencontainers.image.source`, `.description`, `.licenses`, `.version`) on both `web/Dockerfile` and `cli/Dockerfile`
- Docker `HEALTHCHECK` on `web/Dockerfile` using `wget` against `http://127.0.0.1:5000/healthz` (matches compose healthcheck convention)
- Provider key status in `/api/config` response (Anthropic, OpenAI, Gemini key presence)
- First-run and provider status UI in the web UI settings panel
- Loading spinners on long-running actions in the web UI
- Minimal `pyproject.toml` with build metadata and ruff tool configuration

### Changed
- Documentation cleanup pass: tone, readability, and accuracy improvements across README and technical docs
- Accessibility improvements: aria-labels and focus styles added to interactive elements
- Inline event handlers moved to `addEventListener` calls throughout the frontend

### Fixed
- Keyterm-generation null-reference console error when provider list was empty
- Silent permission errors now logged (previously swallowed without user feedback)

### Security
- `SECRET_KEY` no longer falls back to a hardcoded value; generates a random per-process default when not set
- Bazarr API key redacted from error logs
- Dependency upper bounds added to prevent silent breakage from upstream major bumps

## [2.1.1] - 2026-04-05

### Fixed
- **Web default model handling**: `DEFAULT_MODEL` now flows through the Flask config endpoint, request fallback path, and browser UI defaults so `nova-3-medical` and other configured defaults are honored in real deployments
- **Linux/NAS runtime permissions for the web stack**: the web and worker containers now respect `PUID` and `PGID` at startup so generated subtitles, transcripts, and keyterms can be written with the expected host ownership
- **Contributor setup path**: `CONTRIBUTING.md` now includes the required `docker-compose.yml` bootstrap step before `docker compose build`

### Changed
- Clarified reverse-proxy auth requirements in the README and technical docs: when `DISABLE_AUTH=false`, upstream auth must forward either `X-Auth-Request-Email` or `X-Forwarded-User`
- Expanded deployment docs and example environment guidance for shared `PUID`/`PGID` configuration across CLI, web, and worker services
- Added regression coverage for runtime `DEFAULT_MODEL` behavior in the API test suite

## [2.1.0] - 2026-04-03

### Added
- **Find All Missing Subtitles**: Library-wide async scan from gear menu with progress tracking, grouped results, and CSV export
- Four new API endpoints: `POST /api/library-scan`, `GET /api/library-scan/status/<task_id>`, `POST /api/library-scan/<task_id>/cancel`, `GET /api/library-scan/export/<task_id>`
- `library_scan_task` Celery task with two-phase scan (fast sidecar check + optional ffprobe embedded check)
- `library_scan_task` routed to a separate `scan` Celery queue, enabling dedicated scan workers in multi-worker deployments; the default single worker consumes both `transcribe,scan` queues (no isolation benefit at `WORKER_CONCURRENCY=1`)
- **Scan results keyword filter**: exclude files by keyword (e.g. "trailer, extras") with persistent filter across sessions
- **Persistent scan results**: library scan data saved to localStorage, survives page reload and browser close
- **Resume scan**: gear menu shows "Resume Scan (N remaining)" when previous scan data exists
- **Chunked batch processing**: large selections auto-split into 25-file chunks with auto-pause between each
- **Batch confirmation dialog** with accurate cost/time estimate before first chunk
- **Auto-pause prompt** between chunks showing cumulative results and remaining cost/time
- `requirements-dev.txt` with `pytest`, `pytest-timeout`, and `flask` for test environments
- `make test` target: creates a `.venv`, installs dev dependencies, runs `pytest tests/ -v`
- `.github/workflows/ci.yml`: push/PR validation workflow: Python 3.11 unit tests + Docker build smoke test for both CLI and web images (runs on every push to every branch)

### Changed
- Moved `check_subtitles()` and `SUBTITLE_EXTS` from `web/app.py` to `core/transcribe.py` for reuse across modules
- Debounced cost estimation to prevent API flooding on rapid file selection
- Polling watchdog scales with batch size instead of fixed 10-minute timeout
- LLM cost estimation uses single-file extrapolation for large batches (prevents request flooding)
- Scan results update in-place after each chunk (completed files marked, counts updated)
- Reduced noisy per-child logging in batch status polling
- Test/docs wording now reflects media-wide input support and language-tagged subtitle outputs

### Fixed
- **Resume scan state for single-batch runs**: files processed in batches of ≤ 25 were not being marked complete in saved scan state; now correctly calls `addCompletedFiles()` to match chunked-batch behavior
- **Language-aware subtitle naming**: CLI and Celery worker no longer hardcode `.eng.srt`; explicit language requests map to the correct media-server tag, auto-detect uses Deepgram's detected language, and `multi` or unmappable cases fall back to `.und.srt`
- **Auto-detect skip + transcript resume logic**: shared output inspection now recognizes existing language-tagged sidecars during CLI and worker preflight, and transcript-enabled worker runs no longer return early `skipped` after a resolved subtitle collision
- **CLI audio discovery parity**: file-list and directory-scan modes now accept supported audio inputs through shared media detection instead of a CLI-only video extension list
- **Browse performance default**: `/api/browse` no longer recursively counts every visible subtree on load; normal navigation now uses direct-child counts and keeps the "folders with media" filter opt-in
- `test_keyterms_consistency.py` import now succeeds without `deepgram` package installed (added dependency stubs matching the pattern in `test_check_subtitles.py`)
- Corrected test path bug in `test_csv_format_consistency`: keyterms CSV was being created inside the Season folder instead of the show-level `Transcripts/Keyterms/` folder where `load_keyterms_from_csv()` looks

### Security
- Re-enabled authentication on all API routes (`_require_auth()` was temporarily disabled during development)
- Added `DISABLE_AUTH` environment variable as an explicit opt-out for local-only deployments without a reverse proxy
- Example Docker Compose binds web port to loopback (`127.0.0.1`) by default to prevent unintended external exposure
- Added security callout to README quick-start documenting safe vs unsafe deployment postures

## [2.0.0] - 2026-02-25

Initial public release.

### Added

- **Core Transcription Engine**: Deepgram Nova-3 speech recognition with SRT subtitle output
- **Nova-3 Full Feature Coverage**: Model selector (General/Medical), redaction (PCI/PII/numbers), find & replace, dictation mode, multichannel processing, utterance split threshold (0.1–5.0s), and request tagging
- **Audio Intelligence**: Sentiment analysis, summarization, topic/intent/entity detection, and term search (English only, saved to Intelligence/ folder)
- **Web UI**: Flask-based interface with dark/light themes, zone-based layout, gear popover for preferences, and collapsible Transcription Settings panel
- **CLI**: Command-line tool for batch processing directories, individual files, or file lists
- **LLM-Enhanced Keyterms**: Optional AI-powered generation of character names and terminology using Claude, GPT, or Gemini to improve transcription accuracy
- **Multi-Language Support**: 50+ languages with regional variants (English, Spanish, French, German, Japanese, Korean, Hindi, and many more)
- **Multilingual Model**: Special `multi` mode processes 10 languages simultaneously with automatic language detection
- **Language-Aware Audio Selection**: Automatically selects the correct audio track in multi-language containers with surround sound center channel extraction
- **Speaker Diarization**: Identify and label speakers in generated transcripts
- **Subtitle Detection**: Sidecar file glob (`.en.srt`, `.ass`, `.vtt`) with ffprobe fallback to identify existing subtitles before processing
- **File Browser**: Navigate media directories with client-side filtering and API-backed global search across the entire library
- **Batch Processing**: Queue multiple files with Celery/Redis, real-time progress tracking, and polling watchdog for reliability
- **Overwrite Protection**: Confirmation dialog before regenerating existing subtitles
- **Cost Tracking**: Real-time per-file and session cost estimates with detailed logging (~$0.0057/min)
- **Smart Skipping**: Automatically skip files that already have subtitles
- **Docker Deployment**: Docker Compose with `MEDIA_PATH` env var, Dockerfile builds, health checks, and resource limits
- **GHCR Docker Images**: Multi-arch (amd64 + arm64) pre-built images via GitHub Actions
- **Media Server Integration**: Output `.eng.srt` files auto-recognized by Plex, Jellyfin, and Emby
- **Sticky Action Bar**: Language selector and transcribe button remain accessible while scrolling
- **iOS Safari Compatibility**: Fixed scroll bounce and viewport issues for mobile access
- **Documentation**: Setup guide, technical reference, language support guide, API docs, contributing guidelines, and community files (CODE_OF_CONDUCT, SECURITY, issue/PR templates)

### Security

- **Path traversal protection**: Input validation on file paths to prevent directory escape
- **Error path hardening**: Removed bare excepts, added timeout guards, and safe handling of empty API responses

[Unreleased]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.6.0...HEAD
[3.6.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.5.0...v3.6.0
[3.5.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.4.0...v3.5.0
[3.4.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.3.1...v3.4.0
[3.3.1]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.3.0...v3.3.1
[3.3.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.2.0...v3.3.0
[3.2.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.1.0...v3.2.0
[3.1.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v3.0.0...v3.1.0
[3.0.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v2.4.1...v3.0.0
[2.4.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v2.3.0...v2.4.0
[2.3.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v2.2.0...v2.3.0
[2.2.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v2.1.1...v2.2.0
[2.1.1]: https://github.com/tylerbcrawford/subgeneratorr/compare/v2.1.0...v2.1.1
[2.1.0]: https://github.com/tylerbcrawford/subgeneratorr/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/tylerbcrawford/subgeneratorr/releases/tag/v2.0.0
