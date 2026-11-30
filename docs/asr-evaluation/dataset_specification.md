# CaseSync ASR Evaluation Dataset Specification

Version 1.1 (1.0 plus the core and supplemental cohorts, pilot exclusion and
the `cohort` manifest column)

This document defines the evaluation corpus used to compare local speech
recognition engines for CaseSync (Faster-Whisper as the primary candidate,
MLX-Whisper as a secondary research candidate). It specifies what the corpus
contains, how it is stored, and what "ready for benchmarking" means.

**Status: the corpus does not exist yet.** This specification, the schemas and
the validator are the standards the corpus must meet once it is recorded.
Nothing has been formally accepted into it; three supplemental recordings are
waiting for intake (`dataset_intake.md`, section 13).

## 1. Corpus design

The dataset has two **cohorts**. Every manifest row states its cohort in the
`cohort` column; it is never inferred from the recording ID, only checked
against it.

- **Core cohort**: the fixed design below (24 recordings, or the 12-recording
  fallback). Its composition, noise balance and speaker design are checked
  exactly as in version 1.0, on core rows only.
- **Supplemental cohort**: open-ended additional recordings (section 1.1).
  They meet the same audio, consent, annotation and freeze requirements, but
  no count, balance or speaker-design target, and they never count towards,
  or fill a gap in, the core cohort.

**Reporting.** Results are reported per cohort: the core cohort as the primary
result, the supplemental cohort as its own aggregate and per recording. Core
and supplemental results are **never pooled** into one figure, silently or
otherwise; any combined view must show both cohorts separately. The validator
report lists the recording IDs of each cohort separately for this purpose.

**Pilot recordings** are not part of either cohort (section 1.2).

### Core cohort

| | Full corpus | Fallback corpus |
|---|---|---|
| Hindi (`hi`) | 8 | 4 |
| English (`en`) | 8 | 4 |
| Hinglish (`hg`) | 8 | 4 |
| Total recordings | 24 | 12 |
| Speakers (preferred) | 8 | 4 |
| Quiet / moderate noise, per language | 4 / 4 | 2 / 2 |

- **Speakers.** Consenting adults, identified only as `SPK001` to `SPK008`.
  Preferred design: each speaker contributes one Hindi, one English and one
  Hinglish recording. The fallback's speaker count is our interpretation of
  the same design at half size.
- **Duration.** Target 45 to 90 seconds per recording. Outside the target is
  a validator warning; the intake's default limits are the same.
- **Recording IDs.** `CS-HI-001`, `CS-EN-001`, `CS-HG-001`, numbered from 001
  to 008 without gaps within each language.
- **Noise.** Half of each language's recordings are made in a relatively
  quiet room (`quiet`), half with moderate natural background noise
  (`moderate_noise`), such as a fan, street sound through a window or
  people talking at a distance. No artificial noise is mixed into the primary
  dataset.

### Scenarios

Every recording narrates a fictional situation. Each scenario is used at most
once per language (exactly once per language in the full corpus).

| Manifest value | Scenario |
|---|---|
| `theft_missing_property` | Theft or missing property |
| `lost_mobile_phone` | Lost mobile phone |
| `vehicle_incident` | Vehicle-related incident |
| `financial_fraud` | Financial fraud or suspicious transaction |
| `harassment_altercation` | Harassment or verbal altercation |
| `missing_documents` | Missing documents |
| `property_damage` | Property damage |
| `witness_description` | Witness description of an incident |

The supplemental scenarios (SCN-09 onwards) are listed in section 1.1; they
are never used in the core cohort, and the core scenarios above are never
used in the supplemental cohort.

Speakers get a scenario prompt with invented details (names, places, dates,
amounts, phone numbers), and narrate it in their own words. They must not read
a script word for word, because read speech is easier for ASR than the
spontaneous speech CaseSync receives.

### 1.1 Supplemental cohort

- **Recording IDs.** From 009 upwards within each language (`CS-HI-009`,
  `CS-EN-009`, `CS-HG-009`, then 010, ...). 001 to 008 are reserved for the
  core cohort. IDs are unique across both cohorts.
- **Scenarios.** Supplemental scenarios only, each used at most once per
  language (a repeat is a validation error). Defined in
  `fictional_scenario_bank.md`:

  | ID | Manifest value | Language of the planned recording |
  |---|---|---|
  | SCN-09 | `online_payment_fraud` | Hinglish (CS-HG-009) |
  | SCN-10 | `physical_assault` | English (CS-EN-009) |
  | SCN-11 | `mobile_snatching` | Hindi (CS-HI-009) |

- **Duration.** Same 45 to 90 second target (warning outside it). Hard
  maximum **120 seconds**: longer is a validation error and is never
  accepted. A recording between 90 and 120 seconds is accepted by the intake
  only under a named exception, recorded both in the table below and in the
  coverage matrix (`max_duration_seconds` on that recording's row). Audio is
  never trimmed to fit.

  | Recording | Duration | Exception | Decided |
  |---|---|---|---|
  | CS-HI-009 | 111.363 s | Kept untrimmed; limit 120 s | Dataset owner, 2026-11-21 |

- **Speakers.** The same speaker IDs as the core cohort; see section 1.3.
- **No composition target.** Any number of supplemental recordings, in any
  language and noise condition.
- **Unconfirmed metadata** (speaker, noise condition) is written as exactly
  `pending` in the coverage matrix. A recording with pending metadata, or
  without a confirmed recording device, is never formally accepted.

### 1.2 Pilot recordings

Pilot recordings are trial recordings for the transcription, review and
adjudication process. They are **never** formal dataset recordings: they have
no manifest row, belong to no cohort, and are never counted in any result.

`pilot_recordings.csv` (next to this specification) lists every pilot
recording with the SHA-256 of its original audio and of its hand-made
standardized WAV. The intake refuses to formally accept audio with one of
those hashes under any file name, and the validator fails a manifest row that
carries it. A missing or malformed registry is an error, never a reason to
skip the check. The registry mirrors the pilot metadata kept with the pilot
material (`pilot-annotation-workspace/pilot_metadata.csv` in the dataset
owner's folder).

| Pilot recording | Speaker | Note |
|---|---|---|
| CS-HI-001 | PILOT-SPK-001 | Its file name coincides with the reserved core ID CS-HI-001 (planned: SPK001), which it does not represent |
| CS-HI-002 | PILOT-SPK-001 | Likewise for core ID CS-HI-002 (planned: SPK002) |

### 1.3 Speaker identity

A speaker ID identifies one **person**, never a cohort or a role: the same
person keeps the same ID in every cohort, and no person has two IDs.

- Core recordings use `SPK001` to `SPK008`.
- The dataset owner recorded the pilot recordings as `PILOT-SPK-001` before
  the formal series existed. The owner's supplemental recordings keep that ID.
  `PILOT-SPK-NNN` IDs are valid in the supplemental cohort only; the pilot
  workspace's rule that this person is not relabelled `SPK001` or `SPK002`
  stays in force.
- The **fictional complainant** is a character of the scenario (for example
  the person named in the scenario bank). Complainant names are fictional
  scenario details; they are never speaker IDs and never stored in the
  manifest.

### What must never be used

- Real complaints or real incidents.
- Real personal information of anyone (names, phone numbers, addresses,
  vehicle registrations, account numbers).
- Production data, the application database, or anything in
  `backend/uploads/`.

## 2. Language and script conventions

| Language | Reference transcript script |
|---|---|
| Hindi | Devanagari. Words are written as spoken; English words that were spoken are kept, not translated into Hindi. |
| English | Latin. Spoken English is preserved. |
| Hinglish | Hindi words in Devanagari, English words in Latin, in the order spoken. Never translated into one language. |

Canonical Hinglish example:

> मैंने अपना phone कल market में खो दिया था।

Details and edge cases are in `annotation_guidelines.md`.

ASR output is stored exactly as the engine produced it. In particular,
Romanized Hindi output is kept as generated. Transliteration is used only for
a separate supplementary metric and never replaces raw-script scoring (see
`benchmark_normalization.md`).

## 3. Audio

**Original.** The recording exactly as captured is kept unmodified in
`audio/original/`. Its format (file extension), sample rate and channel count
are recorded in the manifest.

**Standardized derivative.** Each original is converted once to:

- WAV container
- PCM signed 16-bit little-endian
- 16,000 Hz
- mono

and stored in `audio/normalized/<recording_id>.wav`. Both ASR engines receive
this identical file. The conversion applies no gain change, noise reduction,
trimming or other filtering.

Reference conversion command (run during dataset preparation, not by the
validator):

```
ffmpeg -nostdin -i audio/original/CS-HI-001.m4a -map 0:a:0 -ac 1 -ar 16000 \
       -c:a pcm_s16le -map_metadata -1 -fflags +bitexact -flags:a +bitexact \
       audio/normalized/CS-HI-001.wav
```

Record the ffmpeg version used in the dataset `README.md`, so the derivative
can be reproduced.

## 4. Storage layout

The dataset lives **outside** the Git repository, outside `backend/uploads/`,
and outside any production storage or database.

```
casesync-asr-evaluation/
├── README.md                     dataset owner, creation date, ffmpeg version, spec version
├── manifest.csv                  one row per recording (manifest_schema.json)
├── audio/
│   ├── original/                 <recording_id>.<ext>, untouched
│   └── normalized/               <recording_id>.wav, 16 kHz mono PCM16
├── references/
│   ├── transcripts/              <recording_id>.txt
│   └── entities/                 <recording_id>.entities.json
├── annotations/
│   ├── adjudication/             <recording_id>.* adjudication records
│   └── annotation_guidelines.md  copy of the guidelines the annotators used
├── checksums/
│   └── SHA256SUMS                freeze record for audio and references
└── results/                      benchmark outputs (not validated)
```

**Location is configuration, not code.** Tools take the dataset directory as
a command-line argument, or read it from the `CASESYNC_ASR_EVAL_DIR`
environment variable. No path is written into application code or
application settings, and the CaseSync backend never reads this directory.

Nothing else belongs in the dataset. In particular, **consent forms and the
speaker-ID-to-person mapping are not stored in the dataset** (see section 8).

## 5. Manifest

`manifest.csv` is UTF-8, comma-separated, with a header row containing exactly
these columns in this order. The authoritative definition is
`manifest_schema.json`.

| Column | Content |
|---|---|
| `recording_id` | `CS-HI-001` style ID, unique |
| `language` | `hi`, `en` or `hg`; must agree with the ID |
| `speaker_id` | `SPK001` style anonymous ID; in the supplemental cohort also an existing `PILOT-SPK-001` style ID of the same person (section 1.3) |
| `scenario` | One of the scenario values of the row's cohort (section 1) |
| `duration_seconds` | Duration; must match the standardized WAV within 0.5 s |
| `original_filename` | `<recording_id>.<ext>` in `audio/original/` |
| `normalized_filename` | `<recording_id>.wav` in `audio/normalized/` |
| `original_sha256` | SHA-256 of the original |
| `normalized_sha256` | SHA-256 of the standardized WAV |
| `recording_device` | Device class and app; no serial numbers or owner names |
| `noise_condition` | `quiet` or `moderate_noise` |
| `sample_rate` | Sample rate of the **original**, in Hz |
| `channels` | Channel count of the **original** |
| `reference_filename` | `<recording_id>.txt` in `references/transcripts/` |
| `entity_annotation_filename` | `<recording_id>.entities.json` in `references/entities/` |
| `annotation_status` | `pending`, `transcribed`, `reviewed`, `adjudicated` or `frozen` |
| `consent_status` | `granted_local`, `granted_local_and_external`, `pending` or `withdrawn` |
| `cohort` | `core` or `supplemental` (section 1); must agree with the recording ID |

`cohort` is the last column, added in version 1.1. A version 1.0 manifest is
upgraded by adding the column with the value `core` on every row (no
supplemental recording existed before 1.1).

Filenames are bare names. A value containing a directory, `..`, an absolute
path or a leading dot is rejected.

Example row:

```
CS-HG-001,hg,SPK001,lost_mobile_phone,62.4,CS-HG-001.m4a,CS-HG-001.wav,<sha256>,<sha256>,"Android phone, built-in recorder",quiet,48000,1,CS-HG-001.txt,CS-HG-001.entities.json,frozen,granted_local,core
```

## 6. Reference transcripts and entity annotations

**Transcript file.** UTF-8 without byte-order mark, Unicode NFC, a single
line, optionally ending in one newline. The *canonical reference transcript*
is the file content without that trailing newline.

**Entity file.** One JSON file per recording, defined by
`entity_annotation_schema.json`:

```json
{
  "schema_version": "1.0",
  "recording_id": "CS-HG-001",
  "transcript_sha256": "<sha256 of CS-HG-001.txt>",
  "entities": [
    {
      "entity_id": "CS-HG-001-E001",
      "recording_id": "CS-HG-001",
      "category": "OBJECT",
      "exact_text": "phone",
      "start_offset": 11,
      "end_offset": 16,
      "normalized_value": null,
      "annotation_notes": ""
    }
  ]
}
```

- Categories: `PERSON`, `LOCATION`, `DATE`, `TIME`, `PHONE_NUMBER`, `AMOUNT`,
  `VEHICLE`, `OBJECT`, `INCIDENT`.
- Offsets are **Unicode code point** offsets into the canonical reference
  transcript, start inclusive and end exclusive, so that
  `transcript[start_offset:end_offset] == exact_text` in Python. A Devanagari
  vowel sign counts as its own code point.
- `transcript_sha256` pins the annotations to one version of the transcript.
  If the transcript changes, the entity file must be re-checked and the hash
  updated.

### Annotation workflow and freeze

| `annotation_status` | Meaning |
|---|---|
| `pending` | Audio is in the dataset; no transcript yet |
| `transcribed` | First annotator wrote a verbatim transcript from the audio |
| `reviewed` | Second annotator independently checked it against the audio |
| `adjudicated` | Disagreements resolved; the transcript text is final |
| `frozen` | Entities annotated on the final text; file hashes recorded in `checksums/SHA256SUMS` |

References are never created from, or pre-filled with, the output of Deepgram,
Whisper or any other ASR system. All references are frozen **before** any
benchmark run, and no reference is edited after an engine's output has been
seen. If a genuine reference error is found later, it is corrected for all
engines, the change is recorded in `annotations/adjudication/`, checksums are
regenerated, and every affected result is recomputed.

`checksums/SHA256SUMS` uses the `shasum -a 256` format with paths relative to
the dataset root, and covers every file in `audio/` and `references/`:

```
cd /path/to/casesync-asr-evaluation
shasum -a 256 audio/original/* audio/normalized/* \
              references/transcripts/* references/entities/* > checksums/SHA256SUMS
```

## 7. Quality control

`dataset_validator.py` checks all of the following. It is read-only.

| Check | Finding codes |
|---|---|
| Dataset location is not a repository or an uploads directory | `ROOT_UNSAFE` |
| Manifest present, well-formed, exact columns | `MANIFEST_*` |
| Required fields filled; valid IDs, labels and values | `MANIFEST_EMPTY_FIELD`, `INVALID_*` |
| Unique recording IDs and filenames | `DUPLICATE_RECORDING_ID`, `DUPLICATE_FILENAME` |
| Duplicate recordings (identical audio) | `DUPLICATE_RECORDING` |
| File references stay inside their directories; no symlinks | `PATH_ESCAPES_ROOT`, `PATH_SYMLINK` |
| Audio exists | `AUDIO_MISSING` |
| Standardized WAV is PCM 16-bit, 16 kHz, mono; duration matches | `WAV_INVALID_FORMAT`, `DURATION_MISMATCH` |
| SHA-256 checksums (manifest and freeze record) | `CHECKSUM_MISMATCH`, `CHECKSUM_FILE_*` |
| Transcript exists, is valid, and uses the right script | `TRANSCRIPT_MISSING`, `TRANSCRIPT_INVALID`, `TRANSCRIPT_SCRIPT` |
| Entity file exists, parses, and matches the schema | `ENTITY_FILE_MISSING`, `ENTITY_JSON_MALFORMED`, `ENTITY_SCHEMA`, `ENTITY_DUPLICATE_*` |
| Entity offsets inside the transcript and equal to `exact_text` | `ENTITY_OFFSET`, `ENTITY_TEXT_MISMATCH` |
| Entities annotated against the current transcript | `ENTITY_TRANSCRIPT_MISMATCH` |
| Annotation status is `frozen` | `ANNOTATION_NOT_FROZEN` |
| Consent is documented | `CONSENT_MISSING` |
| Core cohort matches the 24 or 12 design; missing recordings; noise balance (core rows only) | `MISSING_RECORDING`, `CORPUS_COMPOSITION` |
| Cohort valid and agreeing with the ID (core 001-008, supplemental 009+); scenario belongs to the cohort; speaker ID allowed for the cohort | `INVALID_COHORT`, `INVALID_SCENARIO`, `INVALID_SPEAKER_ID` |
| A supplemental scenario used once per language | `SUPPLEMENTAL_SCENARIO_REPEAT` |
| Supplemental recording at most 120 s | `DURATION_EXCEEDS_MAXIMUM` |
| No pilot audio in the manifest; pilot registry present and valid | `PILOT_RECORDING`, `PILOT_REGISTRY_INVALID` |
| Unexpected files | `UNEXPECTED_FILE` |

Warnings (do not fail validation): duration outside 45 to 90 s, digits in a
transcript, invisible Unicode format characters in a transcript
(`TRANSCRIPT_FORMAT_CHARS`), no entities annotated, a phone number that is not
in the documented placeholder form (`ENTITY_PHONE_NOT_PLACEHOLDER`) or that
has the shape of an Indian mobile number (`ENTITY_PHONE_PLAUSIBLE`), speaker
or scenario distribution of the core cohort differing from the preferred
design, missing dataset
`README.md` or guidelines copy. Phone-number warnings must be resolved before
the freeze even though they do not change the exit code.

Other finding codes: `FILE_TOO_LARGE` (a manifest, transcript, annotation or
checksum file exceeds its size cap and is not read) and `IO_ERROR` (a file or
directory could not be read).

Validation reports contain finding codes, well-formed recording IDs,
convention-conforming paths, offsets and code point names. They never contain
transcript text or free text copied from the manifest or annotation files.
The one exception is the on-disk name of an unexpected file, which is shown so
that it can be found and removed; treat reports with the same access
restrictions as the dataset.

The dataset is **benchmark-ready** only when the validator passes in its
default mode with zero errors. `--allow-in-progress` exists for use during
preparation and its result is explicitly not a readiness result.

## 8. Privacy and consent

### Consent requirements

Before recording, each speaker gives written, informed consent that
separately covers:

1. **Recording** of their voice narrating a fictional scenario.
2. **Transcription** of the recording by project annotators.
3. **ASR benchmarking**: running the recording through speech recognition
   software on a local machine and reporting aggregate accuracy.
4. **Local storage** of the recording and transcript on project-controlled,
   access-restricted storage.
5. **External processing** (optional, separate signature or checkbox, given
   per recording): sending the audio of that recording to a named third-party
   ASR provider. Declining this does not affect participation.
6. **Retention**: how long the recording, transcript and annotations are
   kept, and what happens at the end of that period.
7. **Withdrawal and deletion**: the right to withdraw at any time without
   giving a reason, how to do so, and that withdrawal leads to deletion of the
   recording and everything derived from it.

The speaker is told that the content is fictional, that they should not
mention real personal details, that their voice is itself identifying, and who
to contact to withdraw.

### Manifest values

| `consent_status` | Meaning | May be in the dataset? |
|---|---|---|
| `granted_local` | Items 1 to 4, 6 and 7 | Yes, local inference only |
| `granted_local_and_external` | Items 1 to 7 | Yes; this recording may also be sent to the provider named in its consent record |
| `pending` | Consent not yet documented | No. Validation fails |
| `withdrawn` | Speaker withdrew | No. Validation fails until the files are deleted |

### Consent scope of the dataset owner's supplemental recordings

The dataset owner (`PILOT-SPK-001`) has consented to the use of CS-HG-009,
CS-EN-009 and CS-HI-009 for:

- ASR transcription evaluation;
- information extraction evaluation;
- FIR field mapping and draft-generation evaluation.

The consent does **not** extend to public release, training or fine-tuning of
any model, or any other use. All three uses are local evaluation; no external
processing is authorized, so their `consent_status` is `granted_local`. The
record of this consent is kept by the owner with the other consent records,
not in the dataset.

### Rules

- **Local inference is the default.** The benchmark runs on the local machine
  with no network access needed after models are installed.
- **No external processing without explicit, per-recording authorization.**
  `consent_status` is recorded per recording, not per speaker: a speaker may
  authorize external processing for some of their recordings and not others.
  Audio is never sent to Deepgram or any other external provider unless that
  recording's `consent_status` is `granted_local_and_external`, and then only
  to the provider named in the consent record. Authorization for one provider
  does not cover another. A Deepgram baseline, if wanted, covers only those
  recordings and is reported separately. Any tool that sends audio off the
  machine must check this field for each recording before sending.
- **Annotation is local too.** Annotators do not upload audio or transcripts
  to online transcription, translation or AI services.
- **Consent records are stored separately.** Signed forms and the mapping from
  `SPK` IDs to people contain real identities. They are kept by the dataset
  owner in a separate access-restricted location, never in the dataset
  directory and never in Git.
- **No real identifiers in the data.** Names, phone numbers, addresses,
  vehicle registrations and account numbers in prompts, transcripts and
  annotations are all invented. Phone numbers use only the non-dialable
  placeholder form defined in `annotation_guidelines.md`, section 7 (ten
  digits beginning `000`); numbers shaped like Indian mobile numbers (ten
  digits beginning 6 to 9) are never used.
- **Retention.** Proposed default: keep the corpus until the ASR engine
  decision is final and for 12 months afterwards for re-verification, then
  delete or renew consent. The dataset owner must confirm the actual period
  before recording starts, because it has to be stated on the consent form.
- **Withdrawal and deletion.** On withdrawal, delete the speaker's originals,
  standardized WAVs, transcripts, entity files and adjudication records, set
  aside or recompute affected results, remove the manifest rows, and
  regenerate checksums. Record the date of deletion with the consent records.
- **Access.** Only the people recording, annotating and benchmarking have
  access. The directory is not placed in a cloud-synced folder.

## 9. Related documents

- `annotation_guidelines.md`: how to transcribe and annotate.
- `benchmark_normalization.md`: versioned text normalization and metrics policy.
- `manifest_schema.json`, `entity_annotation_schema.json`: schemas.
- `README.md`: how to run the validator and its tests.
