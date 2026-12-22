# Subgeneratorr

**Subtitle generation for Plex, Jellyfin, and Emby — cloud or fully local. Transcribe with Deepgram Nova-3 or an offline Whisper engine on your own hardware, then let Claude, GPT, Gemini, or a local Ollama model handle keyterms and translation into 98 languages.**

> **Built with Claude Code.** I set the requirements and the architecture, made the design decisions, and run it in production on my media server, with real users. The agent wrote most of the code under my direction.

[![Docker](https://img.shields.io/badge/docker-%230db7ed.svg?style=flat&logo=docker&logoColor=white)](https://www.docker.com/)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![CI](https://github.com/tylerbcrawford/subgeneratorr/actions/workflows/ci.yml/badge.svg)](https://github.com/tylerbcrawford/subgeneratorr/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/tylerbcrawford/subgeneratorr?label=release)](https://github.com/tylerbcrawford/subgeneratorr/releases/latest)
[![GHCR](https://img.shields.io/badge/ghcr.io-subgeneratorr--web-blue?logo=github)](https://github.com/tylerbcrawford/subgeneratorr/pkgs/container/subgeneratorr-web)

<p align="center">
  <img src="docs/demo/preview.gif" width="820" alt="Subgeneratorr workflow: browse the library, scan for missing subtitles, generate keyterms, transcribe with Deepgram Nova-3, translate with a local Ollama model, and customize the language lists">
</p>

Subgeneratorr generates language-tagged SRT subtitles for the media [Bazarr](https://www.bazarr.media/) can't find — obscure shows, older episodes, anything without community subs. It runs as a Docker container with a Web UI and CLI, uses **keyterm prompting** so proper nouns come out right, and can translate every subtitle it makes into 98 languages with the original timing preserved.

*I created it to fill the hundreds of missing-subtitle gaps in my own media library.*

## Cloud or local — you choose

Since v3, transcription is a per-job switch right on the main screen:

| | ☁️ **Cloud** — Deepgram Nova-3 | 🏠 **Local** — Whisper *(since v3)* |
|---|---|---|
| **Accuracy** | Best in class; keyterms improve accuracy on proper nouns by up to ~90% | ~89% word-level agreement with Nova-3 (`small` model) |
| **Speed** | ~1% of runtime | Near-real-time on a modest CPU (0.3× measured on an N100) |
| **Cost** | $0.0043/min (+$0.0013 with keyterms), [$200 free credits](https://console.deepgram.com/) (~600–775 hrs) | **$0, forever** |
| **Privacy** | Audio goes to Deepgram's API | **Nothing leaves your machine** |
| **Setup** | API key | No account, no key; larger image with the model baked in |
| **Extras** | Diarization, redaction, audio intelligence | Core transcription (cloud-only options hide automatically) |

Every AI step after transcription is provider-agnostic too: keyterm generation and translation run on Claude, GPT, Gemini, or a local **Ollama** model picked from a list of the models installed on your server — pair Local Whisper with Ollama and the entire pipeline runs offline at $0, with no vendor lock-in anywhere.

> Free and open-source. Not affiliated with Deepgram, Anthropic, OpenAI, or any other provider.

---

## Features

- 🎯 **Deepgram Nova-3 speech-to-text** — strong on fast dialogue, accents, and 59 transcription languages (91 language codes counting regional variants; General + Medical models), including Deepgram's 2026 additions: Afrikaans, Armenian, Georgian, Nepali, Punjabi, and, new in v3.2, Assamese, Kazakh, Mongolian, and Pashto
- 📝 **Subtitles that read like the professional ones (v3.5)** — follows the Netflix Timed Text Style Guide and BBC guidelines: cues end at sentences, up to two balanced 42-character lines, 17 characters per second reading speed, no flicker between cues, ♪ around sung lyrics, and optional timing to scene cuts. Scored against professional subtitles with a built-in benchmark
- 🏠 **Local engine (v3)** — opt-in `-local` images transcribe on your own hardware via faster-whisper: CPU-only, offline, $0, default model baked in
- 🔑 **Keyterm prompting** — feed character names, locations, and jargon to Nova-3 for up to ~90% better accuracy on proper nouns; generate them with one click via Claude, GPT, Gemini, or a local Ollama model
- 🌐 **Subtitle translation into 98 languages** — turn one transcription into many: an LLM translates the generated SRT with timing preserved and writes tagged sidecars Plex, Jellyfin, and Emby pick up; use Claude, GPT, Gemini, or a local **Ollama** model for free offline translation, and languages your chosen model doesn't support are greyed out
- 🗂️ **Your languages, your list** — a Customize panel trims the transcription and translation dropdowns to the languages you actually use (saved on the server, so every browser sees the same list); the transcription list also follows the engine, swapping between Nova-3's languages and Whisper's 99
- 🔍 **Library-wide scan** — find every file missing subtitles across your whole library, grouped by folder, with CSV export
- 🗣️ **Speaker diarization** — labeled, character-named transcripts
- 🌍 **Multilingual transcription** — auto-detect, `multi` code-switching, and regional variants across 91 Nova-3 language codes
- 🛡️ **Content control** — redaction (PCI/PII), profanity filtering, find & replace, dictation
- 🧠 **Audio intelligence** — sentiment, summarization, topic/intent/entity detection (English)
- 🐳 **Docker-based** — Web UI and CLI, batch processing with parallel workers and real-time progress
- 📺 **Media-server ready** — language-tagged sidecars (`.eng.srt`, `.spa.srt`, `.und.srt`) auto-recognized by Plex, Jellyfin, and Emby

---

## Screenshots

<p align="center">
  <img src="docs/screenshots/library-browse.png" width="780" alt="Library browser showing movie folders, with the Cloud/Local engine switch in the action bar"><br>
  <sub>Browse your media library — the ☁️ Cloud / 🏠 Local engine switch lives right in the action bar.</sub>
</p>

<p align="center">
  <img src="docs/screenshots/find-missing-subtitles.png" width="780" alt="Find missing subtitles scan results grouped by directory"><br>
  <sub>Scan the whole library for missing subtitles, grouped by folder.</sub>
</p>

<p align="center">
  <img src="docs/screenshots/keyterm-generation.png" width="780" alt="AI keyterm generation populated with character names and locations, with cost and token readout"><br>
  <sub>One-click AI keyterms — here GPT-6 Luna read the filename and returned 21 names, places, and terms for <em>Tears of Steel</em> on its own, for well under a cent.</sub>
</p>

<p align="center">
  <img src="docs/screenshots/transcription-settings.png" width="460" alt="Transcription settings panel with model, profanity filter, transcript format, and audio intelligence options"><br>
  <sub>Full control over Nova-3 settings when you want it; sensible defaults when you don't.</sub>
</p>

<p align="center">
  <img src="docs/screenshots/transcription-complete.png" width="780" alt="Completed transcription run with per-file status and generated subtitle output"><br>
  <sub>Watch progress per file and confirm each subtitle as it lands.</sub>
</p>

<p align="center">
  <img src="docs/screenshots/translate-panel.png" width="780" alt="Translate panel set to a local Ollama model picked from the installed models, with Spanish, French, German, Italian, and Portuguese chips, a note that Llama 3 officially supports 7 of the 98 targets, and a free cost line"><br>
  <sub>Turn one subtitle into many — pick target languages (98 available) and an LLM provider; timing is preserved. With Ollama, pick from the models installed on your server; languages the model doesn't support are greyed out.</sub>
</p>

<p align="center">
  <img src="docs/screenshots/customize-languages.png" width="780" alt="Customize languages dialog with Transcription and Translation tabs, search, All/None, a 128 of 133 languages shown count, and Cloud/Local badges on each language"><br>
  <sub>Trim the dropdowns to the languages you actually use — saved on the server, with Cloud / Local badges showing which engine supports each one.</sub>
</p>

<sub>Demo library uses Creative Commons / public-domain titles (Blender open movies, Pioneer One, Night of the Living Dead) so nothing copyrighted appears in the shots.</sub>

---

## Quick Start (~10 minutes)

**Pick your flavor:**

- ☁️ **Cloud (default)** — Deepgram Nova-3: best accuracy, processes in ~1% of runtime, from $0.0043/min with [$200 free credits](https://console.deepgram.com/). Needs an API key.
- 🏠 **Fully local** — faster-whisper on your CPU: $0, offline, no account or key needed, near-real-time processing (larger image). Both engines stay selectable per job.

**Requirements:** Docker + Docker Compose · media files (MKV, MP4, AVI, MOV, MP3, WAV, FLAC, …) · a [Deepgram API key](https://console.deepgram.com/) for the cloud flavor only

No clone or build needed. The compose file pulls the published images from GHCR (amd64 and arm64):

```bash
mkdir subgeneratorr && cd subgeneratorr
BASE=https://raw.githubusercontent.com/tylerbcrawford/subgeneratorr/main

curl -fsSL $BASE/.env.example -o .env
curl -fsSL $BASE/examples/docker-compose.example.yml -o docker-compose.yml          # ☁️ cloud (default)
# curl -fsSL $BASE/examples/docker-compose.local.example.yml -o docker-compose.yml  # 🏠 fully local

# In .env, set:
#   MEDIA_PATH=/path/to/your/media
#   DEEPGRAM_API_KEY=your_key_here   # ☁️ cloud flavor only

docker compose up -d          # Web UI at http://localhost:5000
# ...or run headless:
docker compose run --rm cli   # processes the whole MEDIA_PATH library
```

Update later with `docker compose pull && docker compose up -d`, or pin a release with `SUBGENERATORR_VERSION=3.5.0` in `.env`. To build from source instead, clone the repo, copy the same two files into place, and run `docker compose up -d --build`.

> **Security:** `DISABLE_AUTH=true` is the default and is for local access only; the example compose binds the port to `127.0.0.1`. For remote/production use, set `DISABLE_AUTH=false` and put an authenticating reverse proxy in front that forwards `X-Auth-Request-Email` or `X-Forwarded-User`. Requests that change anything must be same-site JSON, so another web page open in your browser cannot queue jobs. The CLI is synchronous and headless; the Web UI adds async batches, progress tracking, library scanning, and AI keyterm generation.

---

## How It Works

### Subtitles built to be read

A transcript is not a subtitle. Raw speech-to-text output cut every few words gives you
one long line that changes mid-sentence and flashes past before you can read it. Since
v3.5, every subtitle Subgeneratorr writes, cloud or local, goes through a cue builder that
follows the rules professional subtitlers work to: the
[Netflix Timed Text Style Guide](https://partnerhelp.netflixstudios.com/hc/en-us/articles/217350977-English-USA-Timed-Text-Style-Guide),
the [BBC Subtitle Guidelines](https://www.bbc.co.uk/accessibility/forproducts/guides/subtitles/),
and the reading-speed and line-length guidance behind the FCC and DCMP caption standards.

| | Before v3.5 | Now |
|---|---|---|
| Where a cue ends | Every 8 words | At the end of a sentence; long sentences split at a comma, a pause or "and/but", never after "the" or "of" |
| Layout | One line, up to ~57 characters | One or two lines of at most 42 characters, balanced, one sentence per line where it fits |
| Time on screen | Whatever the words took | At least 5/6 s, long enough to read at 17 characters per second, at most 7 s |
| Between cues | Gaps that flicker | Cues less than 0.5 s apart chain with a 2-frame gap |
| Two speakers | Mixed into one line | Quick exchanges shown as `- Line one` / `- Line two` (with diarization) |
| Songs | Transcribed like speech | `♪ Lyrics in music notes ♪` (local image, YAMNet audio classifier) |
| Scene cuts | Ignored | Optional: cue edges snap to the cut (`SHOT_CHANGES=on`) |
| Text | As transcribed | "sci fi" → "sci-fi", "40 people" at the start of a sentence → "Forty people", stutters written "I-I-I" (or removed with `SUBTITLE_STUTTERS=clean`) |

**Measured, not eyeballed.** `scripts/subtitle_benchmark.py` scores generated subtitles
against professional ones for word error rate, sync, rhythm (how often a cue break lands on
the same word as the professional one) and layout. On Party Down season 3, against the
professional subtitles:

| | Before v3.5 | v3.5 | Professional |
|---|---|---|---|
| Cue breaks matching the professional ones (5 episodes) | 63% | 77% | — |
| Cues ending on a sentence | 44% | 93% (S03E02) | 77% |
| Longest line | 57 characters | 42 | 42 |
| Two-line cues | 0% | 28–43% | 45% |
| Word error rate (5 episodes) | 12.1% | 12.3% | — |

**Accessibility and fonts.** An SRT file carries timing and text only. Font, size, colour,
background and position are set by the viewer's player (in Plex: Settings → Subtitles),
which is what accessibility guidance (WCAG 1.2.2) expects: viewers choose what they can read.
Subgeneratorr's job is the part the player can't fix: line length, reading speed and where
the text breaks.

### Keyterm prompting

Speech models nail everyday words but mangle proper nouns — "Heisenberg" becomes "Heizenberg," "Los Pollos Hermanos" becomes gibberish. Keyterms tell Nova-3 exactly what to listen for, boosting recognition at decode time (not as post-processing). Up to ~90% accuracy improvement on prompted terms, ~20–50 terms per show.

Provide them manually as a CSV, or click **Generate Keyterms** in the Web UI: an LLM infers the show from the file path, researches it, and returns 20–50 names, locations, and jargon terms in 3–5 seconds for less than a penny. Gemini's free tier makes it effectively zero-cost, and the keyterms apply to every episode in the show automatically. Names in each episode's title (a guest character, a radio station like "KSGY-95") are added for that episode on top. See the [model benchmarks](docs/technical.md#ai-powered-generation) and [CSV format](docs/technical.md#keyterm-prompting-deep-dive).

### Translate subtitles

One transcription, many languages. After Nova-3 produces a subtitle, an LLM translates the cue text into the languages you pick and writes tagged sidecars (`.spa.srt`, `.fre.srt`, and so on) that Plex, Jellyfin, and Emby auto-detect. Timing is copied from the source frame for frame, so the translation never drifts, and the show's keyterms ride along as a glossary to keep names spelled consistently.

Open the **Translate** panel in the Web UI, pick your target languages, and choose a provider: Claude, GPT, Gemini, or a local **Ollama** model. With Ollama, the Model dropdown lists the models installed on your server (↻ refreshes it; a Host field overrides `OLLAMA_HOST`). It runs on your own hardware, so translation is free and fully offline. Local models differ a lot in language coverage, so targets a model's card doesn't list are greyed out (e.g. Llama 3 covers 8 languages, while Qwen 3 and Gemma 3 cover 100+). Thinking models like `qwen3` are slower but work; use a 3B+ model for reliable results. Existing translations are skipped unless you choose to overwrite.

When a folder already holds several subtitles for a video, the source is the one in your transcription language (the language dropdown), never an earlier translation, and the result message names the file it used. A translation interrupted partway (rate limit, timeout, cancelled job) resumes where it stopped on the next run instead of starting over.

### Customize your language lists

The last entry in the language dropdown (and in the Translate panel's dropdown) is **Customize languages…**. It opens a panel with Transcription and Translation tabs where you tick just the languages you use; everything else disappears from the dropdowns. The choice is saved on the server (`SETTINGS_PATH`), so it follows you to any browser. With everything ticked (the default), languages added in future versions show up automatically.

### Run fully local (no cloud, $0)

The opt-in `-local` images swap Deepgram for [faster-whisper](https://github.com/SYSTRAN/faster-whisper) on CPU. The `small` model is baked in, so it works offline from first boot; bigger models download into a cache volume, and the model picker shows RAM/speed guidance for each.

Start from `examples/docker-compose.local.example.yml`, which builds web, worker, and CLI from the `local` target. No `DEEPGRAM_API_KEY` needed — without one the UI greys out the Cloud engine and defaults to Local. For headless runs, the `subgeneratorr-cli-local` image uses the same engine via `ASR_ENGINE=whisper`. Add Ollama for keyterms and translation and no audio, text, or API key ever leaves your machine.

On the standard image it's the reverse: Deepgram stays the default and Local shows as unavailable. Either way the engine is a per-job switch in the Web UI, preselected from your server's `ASR_ENGINE`.

One change to cloud output in v3: subtitle cues no longer embed `[speaker N]` tags by default — re-enable them with the "Speaker labels in subtitles" toggle (or `SPEAKER_LABELS=1` for the CLI).

### Find all missing subtitles

Point it at a library of thousands of files and it tells you exactly what's missing. A two-phase scan checks sidecar files (seconds), then optionally probes embedded tracks with ffprobe (~50–100ms/file). The embedded check follows the language you have selected: a track tagged with another language, or a forced track that only covers foreign-language lines, does not count, so a film with only Spanish subtitles still shows up as missing English ones. With Auto-detect or Multi-language selected, any embedded track counts. Results come back grouped by directory, persist across page reloads, and export to CSV. A 4,662-file library scans in ~6 minutes with embedded detection on, or in seconds in sidecar-only mode.

### The full library cleanup (the workflow I actually use)

1. **Scan** for missing subtitles (gear icon → "Find All Missing Subtitles")
2. **Review** results by directory to see which shows and seasons have gaps
3. **Generate AI keyterms** per show (one click, shared across all episodes)
4. **Select** files from the results → transcribe (keyterms auto-applied)
5. **Resume anytime** — scan results persist and processed files drop off the list

---

## Configuration

Two values are required; everything else has sensible defaults.

| Variable | Description | Default |
|----------|-------------|---------|
| `DEEPGRAM_API_KEY` | Deepgram API key (**required** for the cloud engine; optional with `ASR_ENGINE=whisper`) | – |
| `MEDIA_PATH` | Media directory to scan (**required**) | `/media` |
| `ASR_ENGINE` | `deepgram` (cloud) or `whisper` (local `-local` image) | `deepgram` |
| `WHISPER_MODEL` | Local model: `tiny` · `base` · `small` · `medium` · `large-v3` | `small` |
| `AUDIO_EXTRACT_CODEC` | Audio sent to the engine: `flac` (lossless, better under music) or `mp3` (~11x smaller uploads) | `flac` |
| `GAP_FILL` | Experimental, `-local` image: re-transcribe Deepgram subtitle blanks that contain speech with local Whisper. Set on web and worker | `off` |
| `SUBTITLE_STUTTERS` | `verbatim` (stutters kept, "I-I-I") or `clean` (collapsed) | `verbatim` |
| `MUSIC_MARKERS` | `-local` image: mark sung lyrics with ♪ | `on` |
| `SHOT_CHANGES` | Snap subtitle edges to scene cuts (decodes the video: slower) | `off` |
| `EPISODE_GUESTS` | Add each TV episode's guest characters as keyterms, from [TVmaze](https://www.tvmaze.com) (CC BY-SA). Sends show titles to tvmaze.com | `off` |
| `LANGUAGE` | Language code, or `auto` / `multi` | `en` |
| `ENABLE_TRANSCRIPT` | Generate speaker-labeled transcripts | `0` |
| `PROFANITY_FILTER` | `off` or `on` — masks profanity with asterisks | `off` |
| `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `GEMINI_API_KEY` | AI keyterm generation and translation (optional) | – |
| `OLLAMA_HOST` | Local Ollama endpoint for free offline keyterms and translation, e.g. `http://localhost:11434` (optional) | – |
| `SETTINGS_PATH` | Where the Web UI saves your language list choices | `/logs/subgeneratorr-settings.json` |

`MEDIA_PATH` examples: `/home/you/media` (Linux), `/Users/you/Movies` (macOS), `C:/Users/You/Videos` (Windows). On Linux, set `PUID`/`PGID` to match your user so generated files keep the right ownership. Full reference: **[Technical docs](docs/technical.md#environment-variables-complete-reference)**.

---

## Pricing

Nova-3 pre-recorded audio is billed per minute at Deepgram's [pay-as-you-go rates](https://deepgram.com/pricing): **$0.0043/min** (or $0.0052/min for `multi` code-switching). Keyterm prompting adds $0.0013/min and redaction adds $0.0020/min. Diarization and smart formatting are included. The Web UI's estimate follows the options you pick.

| Content | Base | With keyterms |
|---------|------|---------------|
| 10-min episode | ~$0.04 | ~$0.06 |
| 45-min episode | ~$0.19 | ~$0.25 |
| 90-min movie | ~$0.39 | ~$0.50 |
| 100 × 10-min episodes | ~$4.30 | ~$5.60 |

New Deepgram accounts get **$200 in free credits**, roughly 35,000–46,000 minutes (~600–775 hours) depending on options.

---

## Documentation

- **[Technical docs](docs/technical.md)** — architecture, API endpoints, advanced config, speaker maps, AI model benchmarks
- **[Language support](docs/languages.md)** — the full Nova-3 transcription matrix (59 languages, 91 codes), the 99 local Whisper languages, the 98 translation targets and which models support them, and the Customize languages panel
- **[Roadmap](docs/roadmap.md)** — planned features

<details>
<summary><strong>FAQ</strong></summary>

**How is this different from Bazarr?**
Bazarr finds *existing* community subtitles; Subgeneratorr *generates* them from audio for whatever Bazarr can't find. Run Bazarr first, then Subgeneratorr on the gaps.

**How is this different from subgen or Bazarr's Whisper provider?**
[subgen](https://github.com/McCloudS/subgen) is the tool to pick if you want hands-off automation: it transcribes with Whisper when Plex, Jellyfin, Emby, or Tautulli fires a webhook, can watch folders, serves as Bazarr's Whisper provider, and supports Nvidia GPUs. Subgeneratorr does none of that yet; you start jobs from the Web UI or the CLI, and the local engine is CPU-only. What it adds is a library browser and missing-subtitle scan, a cloud engine (Nova-3) for when CPU Whisper is too slow or not accurate enough, keyterm prompting for names, and LLM translation into 98 languages rather than Whisper's translate-to-English. Webhook and Bazarr-triggered runs are on the [roadmap](docs/roadmap.md).

**Cloud or local — which engine should I pick?**
Cloud (Nova-3) for the best accuracy and speed from $0.0043/min; Local (Whisper) for $0, offline, fully private transcription at near-real-time speed. It's a per-job switch, so you can use both — see the [comparison table](#cloud-or-local--you-choose).

**What is keyterm prompting?**
A list of show-specific terms (character names, places, made-up words) that Nova-3 prioritizes during transcription — up to ~90% better accuracy on those terms.

**Does it work with Plex, Jellyfin, and Emby?**
Yes — it writes language-tagged SRT sidecars (`.eng.srt`, `.spa.srt`, etc.) that all three auto-detect. Refresh your library after generation.

**Can I auto-generate keyterms?**
Yes — one-click generation via Claude, GPT, Gemini, or a local Ollama model infers the title from the file path and returns 20–50 terms. Gemini's free tier or Ollama makes it effectively free.

**Can it translate subtitles?**
Yes — after transcription, an LLM translates the cue text into any of 98 languages and writes tagged sidecars (`.spa.srt`, `.fre.srt`, …) with the original timing preserved. Use Claude, GPT, Gemini, or a free local Ollama model. See [Translate subtitles](#translate-subtitles).

**What languages are supported?**
Nova-3 transcribes 59 languages (91 codes counting regional variants), with auto-detect and a `multi` code-switching mode. The Local Whisper engine transcribes 99 languages, including 40 that Nova-3 doesn't have (Welsh, Swahili, Yoruba, …). Translation then covers 98 target languages. See the [language guide](docs/languages.md).

</details>

<details>
<summary><strong>Troubleshooting</strong></summary>

**Files being skipped** — Files are skipped only when all requested outputs already exist (`.eng.srt`, the matching language tag, or `.und.srt` for auto/multi). Set `FORCE_REGENERATE=1` to overwrite.

**Permission errors (Linux)** — Set `PUID`/`PGID` (from `id -u` / `id -g`) on all three services (cli, web, worker) so they share ownership.

**API errors** — Verify the key in `.env` and check your balance at the [Deepgram Console](https://console.deepgram.com/).

**415 or 403 from your own script** — Requests that change something must send `Content-Type: application/json` (the keyterm CSV upload uses `multipart/form-data`). A 403 means the browser marked the request as cross-site; call the API from the same origin or from a non-browser client.

**The UI is blank inside a dashboard iframe** — The Web UI sends `X-Frame-Options: SAMEORIGIN`. Set `FRAME_OPTIONS=` (empty) in `.env` to allow embedding from another origin.

**"Local whisper engine is not installed" (400)** — You're running the standard (Deepgram-only) image. Deploy the `-local` images — start from `examples/docker-compose.local.example.yml` — to enable the Local engine.

**Keyterms not loading** — Confirm the path `{Show}/Transcripts/Keyterms/{ShowName}_keyterms.csv`, UTF-8 encoding, and that the filename matches the show directory exactly.

**Docker networking** — If `docker compose build` hangs at the APT layer or containers can't resolve DNS on the default bridge (but `--network host` works), use the Linux host-network override:
```bash
docker compose -f docker-compose.yml -f examples/docker-compose.hostnet.override.yml up -d --build
```

</details>

---

## Contributing

Issues and pull requests welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). For local tests you don't need Docker or API keys: `make test`.

## License

MIT — see [LICENSE](LICENSE).

## Acknowledgments

Built on [Deepgram](https://deepgram.com/) (Nova-3, [Python SDK](https://github.com/deepgram/deepgram-python-sdk), [captions](https://github.com/deepgram/deepgram-python-captions)), [faster-whisper](https://github.com/SYSTRAN/faster-whisper) by SYSTRAN (the local engine), and [Claude Code](https://claude.com/claude-code).
