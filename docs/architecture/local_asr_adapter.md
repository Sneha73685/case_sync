# Local ASR adapter (C8)

> **Deferred (ADR-001, amended 2026-11-30).** Deepgram is the selected
> speech-to-text provider and the default engine (`ASR_ENGINE=deepgram`). It is
> opt-in: nothing is sent until `ENABLE_EXTERNAL_ASR=true` and
> `DEEPGRAM_API_KEY` are both set. The local Faster-Whisper adapter described
> here is kept for a later decision. It runs only with an explicit
> `ASR_ENGINE=faster_whisper`, is never a default or a fallback, and is not in
> the Docker image. The adapter contract, assembly, guards and storage below
> apply to both engines.

The original decision behind this component is [ADR-001](adr/001_asr_runtime.md):
Faster-Whisper large-v3-turbo, int8, on CPU. This document describes how C8
implements it, and how to run the offline real-model test.

## Components

```
services/pipeline.py ──▶ asr.get_asr_adapter() ──▶ DeepgramAdapter        (default; transcribes only with
        │                                     │                             ENABLE_EXTERNAL_ASR=true + key)
        │                                     └──▶ FasterWhisperAdapter   (deferred; explicit
        │                                                                   ASR_ENGINE=faster_whisper only)
        ▼
services/transcript_versions.new_original_transcript()
        ──▶ transcripts (version 1, ASR_ORIGINAL) + transcript_segments
```

| File | Role |
|---|---|
| `backend/services/asr/base.py` | `AsrAdapter` interface; `AsrTranscription`, `AsrSegment`, `AsrWord`; the declared-language mapping; `validate_transcription()` |
| `backend/services/asr/assembly.py` | Shared by all adapters: Unicode NFC, timestamp normalisation, repetition and no-speech guards, character offsets |
| `backend/services/asr/local_whisper.py` | `FasterWhisperAdapter` |
| `backend/services/asr/deepgram.py` | `DeepgramAdapter`, and `DeepgramService` (the former `services/whisper_service.py`, which was removed) |
| `backend/services/asr/errors.py` | Typed errors with stable codes (moved from `whisper_service.py`, plus `asr_model_unavailable` and `asr_engine`) |
| `backend/models/models.py`, `migrations/versions/0012_transcript_segments.py` | The `transcript_segments` table and its immutability triggers |
| `backend/requirements-asr.txt` | `faster-whisper==1.2.1`, `ctranslate2==4.9.1` (kept outside `requirements.txt` until the pending D4 changes there are committed) |

## The adapter contract

`await adapter.transcribe(wav_path, language=...)` takes the pipeline's 16 kHz
mono PCM16 WAV and a forced language (`hi` or `en`). It returns an
`AsrTranscription` or raises an `AsrError`. Every result satisfies these rules,
which `validate_transcription()` checks and the contract tests assert for each adapter:

- `text` is not empty. Segments are joined by exactly one space. For every
  segment and word, `text[char_start:char_end]` is exactly its own text. Offsets
  are Python string indexes, which are Unicode code points; SQLite's `substr`
  counts the same way.
- Every time lies in `[0, duration]`, and every `start <= end`. Segment start
  times never decrease, and neither do word start times. Each word lies inside
  its segment, in both time and characters.

`is_ready()` and `ensure_ready()` are cheap and never load a model. The upload
route calls `ensure_ready()` and answers 503 when transcription cannot run.

## Language

The engine is always told which language to use; it never auto-detects. The
language comes from the officer's declaration at upload:

| `cases.declared_language` | Forced language | `cases.language` (FIR template) |
|---|---|---|
| `hi` | `hi` | Hindi |
| `en` | `en` | English |
| `mixed` | `hi` | Hindi |
| NULL (case recorded before C7) | the case's stored language | unchanged |

Revision 1 records `requested_language`, `declared_language` and
`language_source` (`declared` or `case_language`).

Forcing `hi` does not guarantee Devanagari output for code-mixed speech
(ADR-001, Consequences). Hinglish transcripts need human review.

### Mixed-language recordings (release decision)

For this release, `declared_language="mixed"` is handled as Hindi in two places:

- **ASR language selection.** Every adapter is forced to `hi`. The Deepgram
  request carries `language=hi`, and nothing is auto-detected.
- **FIR template.** Version 1 sets `cases.language` to Hindi, so the draft uses
  the Hindi FIR template. This holds even when the transcript is mostly in Latin
  script.

This is an explicit product decision for the current release. It does not claim
that the recording is only in Hindi. The officer's declaration stays on the case
(`cases.declared_language = mixed`) and on version 1
(`asr_metadata.declared_language = mixed`), so mixed-language cases can still be
identified and handled differently in a later release. Tests:
`test_declared_language_is_mapped_to_the_forced_language`,
`test_the_declared_language_reaches_the_deepgram_request`,
`test_mixed_through_the_pipeline_sends_hindi_to_deepgram` and
`test_a_mixed_language_case_gets_the_hindi_fir_template`
(`backend/tests/test_asr_adapter.py`).

## Local adapter

- **Model**: `mobiuslabsgmbh/faster-whisper-large-v3-turbo` at commit
  `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf`. The adapter resolves it with
  `local_files_only=True` and never downloads it. Settings: `ASR_MODEL_REPO`,
  `ASR_MODEL_REVISION`, `ASR_MODEL_CACHE_DIR` (empty means the default Hugging
  Face cache) and `ASR_CPU_THREADS` (default 4).
- **Recorded revision**: `asr_metadata.model_revision` is the commit of the
  cached snapshot that was actually loaded. This is the 40-character name of
  the `snapshots/<commit>` directory returned by the offline lookup. It is
  never the configured value as such. If `ASR_MODEL_REVISION` is a branch or
  tag (for example `main`), the adapter resolves it offline, through the
  cache's `refs/`, to the commit it points to and records that commit. If it is
  a commit, the snapshot found must be that commit. If no commit can be
  resolved (for example, the ref is not in the cache or the directory is not a
  cache snapshot), or the snapshot differs from the configured commit, the
  adapter reports `asr_model_unavailable`: readiness is false, uploads are
  refused with 503, and no revision is guessed. Readiness resolves the commit
  without loading the model, and it never downloads anything.
- **Runtime**: `device="cpu"`, `compute_type="int8"`, `num_workers=1`.
- **Lazy, shared model**: the model loads on the first transcription, under a
  lock, and the same instance is reused afterwards. `get_asr_adapter()` returns
  one adapter per process for the current settings.
- **Input**: the WAV is read with the standard library `wave` module and passed
  to the model as float32 samples. faster-whisper's own `decode_audio()` is never
  called: in 1.2.1 it passes `metadata_errors=` to `av.open()`, which PyAV 15
  and later rejects (ADR-001).
- **Decoding**: these values are passed explicitly, so the stored settings are
  exactly the ones used.
  - `task="transcribe"`, `beam_size=5`
  - `condition_on_previous_text=False`
  - `vad_filter=True` (default Silero options), `word_timestamps=True`
  - temperature fallback 0.0–1.0
  - `compression_ratio_threshold=2.4`, `log_prob_threshold=-1.0`,
    `no_speech_threshold=0.6`
- The transcription is CPU-bound, so it runs in a worker thread. The pipeline's
  single processing lock (C6) still allows only one case at a time.

## Guards

faster-whisper first applies its own guards:

- temperature fallback when a window's compression ratio or average log
  probability is outside its threshold;
- skipping a window whose no-speech probability is above 0.6 *and* whose
  average log probability is below −1.0.

`assembly.py` then applies CaseSync's own guards. None of them removes a segment
that contains speech content.

| Guard | Action | Recorded as |
|---|---|---|
| Repetition loop: one n-gram (1–8 words, compared case-folded and without punctuation) repeated at least 6 times in a row | Cut back to its first 3 occurrences. The words, text and offsets stay consistent | flag `repetition_trimmed`; `segments_repetition_trimmed`, `words_removed_by_repetition_guard` |
| Shorter repetition (for example "नहीं नहीं नहीं") | Kept unchanged | — |
| Segment identical to the previous one | Kept | flag `repeats_previous_segment` |
| No-speech probability > 0.6 (kept by faster-whisper) | Kept | flag `possible_no_speech` |
| Average log probability < −1.0 | Kept | flag `low_confidence` |
| Compression ratio > 2.4 | Kept | flag `high_compression` |
| Segment with no letter or digit (empty, punctuation only) | Dropped | `segments_dropped_without_content` |
| Nothing with content left | `asr_empty` failure; nothing is stored | — |
| Timestamp missing, outside the audio, or out of order | Clamped into the audio, or moved forward | flag `timestamps_adjusted`; `timestamps_adjusted` |

The flags are stored on each segment. The thresholds and counts are stored in
`asr_metadata.guards` on revision 1.

## Storage: revision 1 and its segments

Revision 1 (`transcripts`, `version_number=1`, `ASR_ORIGINAL`) stores the text
and an allowlisted `asr_metadata`. That metadata holds the engine, model, model
revision, requested, declared and detected language, `language_source`,
duration, word count, segment count, the decoding and runtime settings, the
engine package versions and the guard report. It never holds text, words,
paths or credentials.

`transcript_segments` (migration `0012_transcript_segments`) has one row per
segment:

- `segment_index`, `start_seconds`, `end_seconds`, `char_start`, `char_end`;
- `text`;
- `words_json`, a list of `{text, start, end, char_start, char_end, probability}`;
- `avg_logprob`, `no_speech_prob`, `compression_ratio`;
- `flags`.

The segments are inserted with their version, in the same transaction, and are
never changed or deleted afterwards:

- An ORM `before_update` guard raises `ImmutableTranscriptSegmentError`.
  `Transcript.segments` has no `delete`/`delete-orphan` cascade and uses
  `passive_deletes="all"`, so the ORM never deletes a segment. Removing one
  from the list would un-link it, which is an UPDATE, so the guard refuses it.
- `transcript_segments_reject_update` rejects every UPDATE.
- `transcript_segments_reject_replace` rejects `INSERT OR REPLACE` and `REPLACE`.
- `transcript_segments_match_version` rejects any insert unless all of these hold:
  - the version is `ASR_ORIGINAL`;
  - the index is below the version's recorded `segment_count`, so no segment
    can be added to a stored version later;
  - `text` equals the version's text at `[char_start, char_end)`.
- `transcript_segments_reject_delete` rejects a DELETE while the segment's
  version exists. A segment therefore cannot be removed, or deleted and
  re-inserted with other times or words.

The versions themselves (revision 1 and every correction) cannot be deleted
while their case exists. Updates and replacements were already refused by
`transcripts_reject_update` and `transcripts_reject_replace`. 0012 adds
`transcripts_reject_delete`, which refuses a DELETE of any transcript version
whose case still exists, unless that case holds a deletion permit. This covers
plain SQL, an ORM `delete()`, and orphan removal from `Case.transcripts`, which
has `delete-orphan`.

Deleting a case is the only way to delete versions.
`services/case_files.delete_case_and_files` works in one transaction:

1. It inserts a row for the case into `transcript_deletion_permits` (migration
   0012). Nothing else writes that table.
2. The ORM deletes the case's entities, draft and people, then its versions
   newest first, then the case.
3. Each version's segments go by ON DELETE CASCADE. SQLite runs that cascade
   after the version row is gone, so the segment delete trigger lets it through.
4. The permit is deleted with its case (ON DELETE CASCADE). A failed deletion
   rolls it back.

The permit is needed because the database cascade alone cannot remove a chain of
corrections. `parent_version_id` is ON DELETE RESTRICT, and the cascade does not
delete newest first, so a plain `DELETE FROM cases` fails for a case with
corrections, with or without this trigger. A case with only revision 1 is still
removed by `DELETE FROM cases` alone: the trigger lets a version go once its
case row is gone. A permit lifts only the version guard. RESTRICT references and
the segment guards stay in force.

A correction creates revision 2 and never touches revision 1 or its segments.
Segments are not exposed through the API yet; that is C9.

## Failure codes

The codes from C6 are unchanged. C8 adds two:

- `asr_model_unavailable`: faster-whisper is not installed, or the model is not
  cached. Not retryable until an administrator installs it.
- `asr_engine`: the engine failed, or the WAV is not 16 kHz mono PCM16.
  Retryable.

Uploads are refused with 503 while the selected adapter is not ready.

## Deepgram (the default engine; opt-in)

Deepgram (`ASR_ENGINE=deepgram`, the default) transcribes only with
`ENABLE_EXTERNAL_ASR=true` and `DEEPGRAM_API_KEY`. Otherwise the adapter
reports `asr_not_configured`, uploads are refused, and no request is made. It
never falls back to another engine.

It sends the forced language (`hi`, or `en-IN` for `en`) and keeps
`mip_opt_out=true`. It builds segments from Deepgram's timed utterances, which
go through the same assembly and guards as the local engine.

If the response has no usable timed utterances, the whole transcript becomes one
segment over the recording, without words. A missing, zero, negative,
non-numeric or non-finite `metadata.duration` is not used. In that case, the
duration is taken from the end of the last utterance, or set to a minimal 1 ms
when there are no utterances. No model revision is recorded for Deepgram.

Use it only for synthetic data, or for recordings whose consent covers an
external provider. Never use it for the local-only evaluation recordings.

## Installing the local engine and model

Once per machine, while online:

```bash
cd backend
pip install -r requirements.txt -r requirements-asr.txt
python -c "from huggingface_hub import snapshot_download; snapshot_download('mobiuslabsgmbh/faster-whisper-large-v3-turbo', revision='0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf')"
```

This downloads about 1.6 GB into the Hugging Face cache. Then set
`ASR_ENGINE=faster_whisper` (the engine is deferred and never selected
otherwise). From then on the app only reads that cache, and `GET /health`
reports `"speech_service": "faster-whisper"` and `"speech_service_configured": true`.

## Tests

- `backend/tests/test_asr_adapter.py` runs in ordinary CI and needs no model. It covers:
  - the adapter contract, run against the fake adapter, the local adapter (with
    a fake `WhisperModel`) and the Deepgram adapter (with a fake HTTP session);
  - language mapping for `hi`, `en` and `mixed`, including the Deepgram request
    parameters and the Hindi FIR template for `mixed`;
  - the recorded model revision: the resolved snapshot commit, and
    `asr_model_unavailable` for an unresolvable or mismatched revision
    (including a real offline lookup on a synthetic Hugging Face cache);
  - Deepgram responses without utterances and with invalid durations;
  - decoding settings, direct WAV reading and lazy, single model loading;
  - timestamp monotonicity and the audio-duration bounds;
  - character offsets, including NFC and a seeded property check;
  - the empty/no-speech and repetition guards;
  - immutability of revision 1 and its segments, at the ORM and SQLite level;
  - no version deleted while its case exists (SQL, ORM delete, orphan removal),
    and case deletion with corrections and segments, loaded or not.
- `backend/tests/asr_fakes.py` provides `install_fake_asr()`, which every API
  and pipeline test uses instead of a real engine.
- `backend/tests/conftest.py` gives the local adapter an empty model cache and
  sets `HF_HUB_OFFLINE=1`. Ordinary test runs therefore never load or download
  a model.

### Manual offline real-model test

`backend/tests/test_asr_real_model.py` is marked `slow` and runs only with
`--run-slow`. It does the following:

1. Copies the synthetic Lekha fixture (`tests/fixtures/asr/hi_synthetic_complaint.wav`,
   123.3 s, SHA-256 checked) into a declared-Hindi case.
2. Processes the case through the real pipeline: real ffmpeg conversion and
   the real local model, with every socket connection refused.
3. Checks:
   - the stored model and settings;
   - monotonic segments and words inside the audio duration;
   - exact offsets;
   - Devanagari output (at least 95% of letters);
   - a synthetic CER at or below 15%, as a regression bound only;
   - that a correction leaves revision 1 and its segments unchanged.

Procedure:

1. Install the engine and model as above. This is the only step that needs a
   network connection.
2. Turn Wi-Fi off, or otherwise disconnect.
3. From the repository root:

   ```bash
   cd backend
   HF_HUB_OFFLINE=1 ../venv/bin/python -m pytest tests/test_asr_real_model.py --run-slow -v -s -p no:cacheprovider
   ```

   With another Python environment, use its `python` in place of
   `../venv/bin/python`. If the model is in a non-default cache, set
   `CASESYNC_ASR_MODEL_CACHE_DIR=/path/to/hub`.
4. Expect 5 passed. The `-s` output prints metrics only (time, segment and word
   counts, guard report, Devanagari share, synthetic CER), never transcript
   text. A missing model fails the test with the install command; it is not
   skipped.

The test needs ffmpeg on `PATH` (or `FFMPEG_PATH`). It uses the test suite's
temporary database and upload folder, never real data.

Measured with this test on the development Mac (Apple M5, 24 GB), 2026-11-24,
offline, through the full pipeline:

| Metric | Value |
|---|---|
| Transcription time, 123.3 s fixture | 68.8 s (RTF 0.56) |
| Segments / words | 17 / 381 (the script has 379 words) |
| Devanagari share | 1.000 |
| Synthetic CER | 6.4%, the same as the C3 benchmark |
| Guards triggered | none |

These are results on synthetic, clean text-to-speech. They are not real-speech
accuracy claims.
