# ADR-001: Local ASR runtime

| | |
|---|---|
| Status | Amended 2026-11-30: **Deepgram selected; local Faster-Whisper deferred**. Originally accepted 2026-11-23 (local Faster-Whisper) |
| Milestone | C3 (accelerated plan); implemented in C8; amended for deployment readiness |
| Evidence | [`docs/asr-evaluation/asr_runtime_benchmark_2026-11-23/`](../../asr-evaluation/asr_runtime_benchmark_2026-11-23/REPORT.md), produced by `scripts/measure_asr.py` (for the original decision) |

## Decision (amended 2026-11-30)

CaseSync transcribes with the hosted **Deepgram API**, model `nova-2`, with
`mip_opt_out=true` on every request (Deepgram's Model Improvement Program
opt-out). The local Faster-Whisper engine is **deferred**: it is not the
default, not a fallback, and not installed in the Docker image.

External transcription is **opt-in**:

| Setting | Default | Meaning |
|---|---|---|
| `ASR_ENGINE` | `deepgram` | The engine. `faster_whisper` selects the deferred local adapter, and only when set explicitly |
| `ENABLE_EXTERNAL_ASR` | `false` | Must be `true` before any recording is sent to Deepgram. The default in the application, in `docker-compose.yml` and in every environment example |
| `DEEPGRAM_API_KEY` | empty | Required for transcription. Read only when a recording is transcribed, never at startup. Never logged, stored or returned |

- The application starts and is ready without a key and with external ASR
  disabled. `/health` reports `"speech_service": "deepgram"` and
  `"speech_service_configured": false`.
- A key alone does **not** enable transcription. Unless
  `ENABLE_EXTERNAL_ASR=true` **and** a key is set:
  - audio upload is refused with 503 before anything is stored;
  - a case already queued fails with `asr_not_configured`;
  - no request is made to Deepgram, and nothing falls back to another engine.
- Enable it only for recordings whose consent covers an external provider.
  It must never be used for the local-only evaluation recordings
  (`docs/asr-evaluation/`).
- The model and request options are fixed in `backend/services/asr/deepgram.py`,
  not settings: `nova-2`, `smart_format`, `punctuate`, `utterances`, no
  diarisation, the language forced from the officer's declaration, and
  `mip_opt_out=true`.

**Why.** Deepgram is the selected hosted provider for this release. The local
engine needs a 1.6 GB model on every machine and about 2 GB of RAM per
backend, and its accuracy on real Hindi and Hinglish complaints is not yet
measured (H1). The opt-in flag keeps the earlier safety property: by default,
no recording leaves the server.

**What remains of the local engine.** The adapter
(`backend/services/asr/local_whisper.py`), its tests and
`backend/requirements-asr.txt` are kept unchanged for a later decision. They
are reached only with an explicit `ASR_ENGINE=faster_whisper`. The sections
below record the original 2026-11-23 decision and its evidence. They are
history, not the current configuration.

## Original decision (2026-11-23, superseded)

CaseSync transcribes locally with **Faster-Whisper large-v3-turbo, int8, on
CPU**. Model artefact: `mobiuslabsgmbh/faster-whisper-large-v3-turbo` at commit
`0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf` (MIT).

The engine is the one the blueprint names (Faster-Whisper, E.4). The model is
the blueprint's named speed fallback, large-v3-turbo, rather than large-v3,
because large-v3 failed the plan's C3 time limit on this machine.

Deepgram stays as an optional external adapter, **disabled by default**.

## Context

The C3 condition in the plan: the chosen runtime processes a 3-minute clip in
≤ 3 minutes and returns word timestamps. Blueprint E.4 sets the decoding
settings, and section C.4 notes that CTranslate2 has no Metal backend, so
Faster-Whisper runs on CPU on a Mac. The plan names mlx-whisper (Metal) as the
alternative if CPU is too slow.

Measured on the development Mac (Apple M5, 24 GB). Each configuration ran
offline in its own process:

| Configuration | 180 s clip (s) | ≤ 180 s | Peak footprint | Word timestamps | Synthetic Hindi CER | Same text on repeat |
|---|---|---|---|---|---|---|
| Faster-Whisper large-v3 int8 (CPU) | 225.8 (+2.3 load) | No | 3.50 GB | Yes | 38.2% (dropped sentences) | not repeated |
| **Faster-Whisper large-v3-turbo int8 (CPU)** | **72.8 (+1.0 load)** | **Yes** | **2.17 GB** | **Yes** | **6.4%** | **Yes** |
| mlx-whisper large-v3-turbo (Metal) | 14.9 (+0.3 load) | Yes | 6.05 GB | Yes | 25.1%, then 44.9% | No |

Synthetic CER comes from clean text-to-speech. It compares configurations on
identical input and is not a real-speech accuracy figure. Real speech has no
gold transcripts yet. On the real Hindi clip the three configurations agree
closely (1–7% CER between engines). Hinglish was unstable in all of them.

## Why this option

- **It meets the time limit with a margin.** 72.8 s for a 180 s clip, RTF
  0.24–0.54. The worst case for the 10-minute upload maximum is about
  5.4 minutes of background processing.
- **It produced the most complete and repeatable output.** Large-v3 and
  mlx-turbo dropped whole sentences in 30-second windows on the synthetic
  clip. Turbo CT2 output all of it. Its errors were at the spelling level
  (nukta, ड़/र, number words as digits), and two runs gave identical text.
  Revision 1 is stored and never changed, so it should be reproducible.
- **It is the only one of the three that supports every blueprint E.4
  setting.** That includes beam search (beam 5) and VAD, which mlx-whisper
  0.4.3 lacks.
- **It runs anywhere.** CPU-only CTranslate2 runs on macOS and in the Linux
  backend image and CI. mlx runs only on Apple Silicon.
- **It has the smallest footprint**, well inside the 12 GB budget.

## Alternatives rejected

- **Faster-Whisper large-v3 int8.** Too slow on this CPU: RTF 1.05–1.25 on
  Hindi and Hinglish, and 228 s for the 3-minute clip. It also dropped
  sentences on the synthetic clip.
- **mlx-whisper large-v3-turbo.** Five times faster, but:
  - its output changed between identical runs;
  - it dropped sentences;
  - it cannot use beam search or VAD;
  - it is Apple-only;
  - the mlx-community model card states no licence (the upstream Whisper weights are MIT; ⚑ unverified).

  It stays the planned fallback if CPU latency becomes a problem (below).

## Configuration for C8 (the deferred local engine)

| Setting | Value |
|---|---|
| Package | `faster-whisper==1.2.1` (CTranslate2 4.9.1) |
| Model | `mobiuslabsgmbh/faster-whisper-large-v3-turbo` @ `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf`, loaded from the local cache only (`local_files_only`) |
| Device, compute type | `cpu`, `int8`, `cpu_threads=4` (the M5's performance cores), `num_workers=1` |
| Language | Forced from the case declaration: `hi`→`hi`, `en`→`en`, `mixed`→`hi`. Never auto-detected |
| Decoding | `task="transcribe"`, `beam_size=5`, `condition_on_previous_text=False`, `vad_filter=True` (default Silero options), `word_timestamps=True` |
| Guards | faster-whisper defaults: `compression_ratio_threshold=2.4`, `log_prob_threshold=-1.0`, `no_speech_threshold=0.6`, temperature fallback 0.0–1.0. C8 adds the blueprint's repetition and no-speech checks |
| Input | The pipeline's 16 kHz mono PCM16 WAV, passed as float32 samples (next section) |
| Stored with revision 1 | Model repository, commit, package versions and the settings above |

### Dependency note: PyAV

faster-whisper 1.2.1's `decode_audio()` calls `av.open(..., metadata_errors=...)`,
and PyAV 19 rejects that argument with a `TypeError`. No PyAV < 15 wheel was
available here. The benchmark therefore decodes the 16 kHz WAV with the
standard library and passes the samples. C8 should do the same, which also
keeps the pipeline's own conversion as the only decoding step, or else pin a
PyAV that works.

## Fallbacks

1. **Faster CPU decoding, same engine and model.** If latency becomes a
   problem, lower `beam_size` or raise `cpu_threads`, and re-measure with
   `scripts/measure_asr.py`.
2. **mlx-whisper turbo on Metal.** A second adapter, only after its
   repeatability and sentence-dropping are solved (for example external VAD
   chunking) and its model licence is checked.
3. **Deepgram** (`nova-2`, `mip_opt_out=true`) as the blueprint's optional
   external adapter.
   - Disabled by default (`ENABLE_EXTERNAL_ASR=false`).
   - Only for synthetic data or recordings whose consent covers an external
     provider.
   - Never for the local-only evaluation recordings.

## Consequences

- **C8 work:**
  - add `faster-whisper` to the backend dependencies, kept apart from the
    pending D4 changes in `backend/requirements.txt`;
  - provide the model on each machine before going offline (a one-time,
    1.6 GB download into the Hugging Face cache);
  - make upload readiness check the local model, not a Deepgram key.
- **Hinglish needs human review.** Two configurations produced whole Latin-script
  (English) segments for the declared-mixed clip, and turbo CT2 had one sparse
  27 s segment there. Forced `hi` does not guarantee Devanagari for code-mixed
  speech. The formal ASR evaluation (H1) measures this with gold transcripts.
- **Load times were measured warm.** The first load after a reboot reads 1.6 GB
  from disk.
- **This ADR covers only the runtime and model choice.** The blueprint's
  IndicConformer gate (G1) is a separate, later decision.

## Naming

The plan named this file `docs/adr/001-asr-runtime.md`. The blueprint named its
ADR folder `docs/architecture/adr/` and planned
`0003-faster-whisper-first-indicconformer-gated.md`. Neither existed.

This file follows three things:
- the blueprint's location, under the existing `docs/architecture/`;
- the repository's lowercase snake_case file names (for example
  `docs/architecture/pdf_layout_compat.md`);
- the plan's number, ADR-001, as the first ADR written.

Later ADRs continue as `docs/architecture/adr/NNN_<topic>.md`.
