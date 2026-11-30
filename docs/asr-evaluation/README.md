# ASR Evaluation Dataset: Standards and Tooling

Standards and tooling for preparing the controlled Hindi, English and
Hinglish corpus that will be used to benchmark local ASR engines for CaseSync.

**The corpus itself does not exist yet and is never stored in this
repository.** This directory contains only documentation, schemas, a
validator, an intake tool and their tests. Nothing here is imported by the CaseSync application.

## Contents

| File | Purpose |
|---|---|
| `dataset_specification.md` | Corpus design (core and supplemental cohorts, pilot exclusion), storage layout, manifest, freeze process, quality control, privacy and consent |
| `pilot_recordings.csv` | Pilot recordings (audio SHA-256) that the intake and validator never accept as dataset recordings |
| `annotation_guidelines.md` | How annotators write reference transcripts and entity annotations |
| `benchmark_normalization.md` | Versioned text normalization and metrics policy (`casesync-asr-norm` 1.0) |
| `manifest_schema.json` | JSON Schema for one row of `manifest.csv` |
| `entity_annotation_schema.json` | JSON Schema for `<recording_id>.entities.json` |
| `dataset_validator.py` | Read-only dataset validator (Python standard library only) |
| `tests/test_dataset_validator.py` | Validator tests on synthetic fixtures |
| `dataset_intake.py`, `intake_audio.py`, `intake_manifest.py`, `intake_fs.py` | Incremental intake of new recordings: validation, conversion to the standardized WAV, checksums, and either formal registration (documented consent) or pilot staging outside the dataset (consent pending). Needs FFmpeg |
| `dataset_intake.md` | How to run the intake, formal acceptance versus pilot staging, reports, errors and recovery |
| `tests/test_dataset_intake.py` | Intake tests on synthetic tones |

Recording preparation (templates and plans; no participant has been recorded):

| File | Purpose |
|---|---|
| `participant_information_and_consent.md` | Participant information sheet and consent form template, with fields the project owner must complete |
| `fictional_scenario_bank.md` | Fictional complaint-style scenarios: core SCN-01 to SCN-08 with language notes and entity coverage, and supplemental SCN-09 to SCN-11 |
| `recording_instructions.md` | Participant-facing instructions for making and handing over recordings |
| `recording_coverage_matrix.csv` | Which speaker records which scenario in which language and noise condition, and each recording's cohort; unconfirmed metadata is `pending` and blocks formal intake |
| `recording_preparation_checklist.md` | Project-owner checklist from consent to hand-over for annotation |

Policies fixed for the initial benchmark:

- **Local-only.** No recording is sent to Deepgram or any other external
  provider. The consent form keeps an optional section for a possible later
  comparison; it needs separate authorisation for each specific recording and
  one named provider, and a blank or unticked section means external
  processing is prohibited.
- **Publication.** Aggregate anonymised benchmark metrics may appear in
  academic reports and research papers. Raw recordings and identifiable
  transcripts are not published. Transcript excerpts need separate optional
  consent.
- **Rotation.** Eight speakers each record one Hindi, one English and one
  Hinglish recording about three different scenarios. Scenario and speaker
  variation must be taken into account when reading language-specific
  results; see the methodological note in `fictional_scenario_bank.md`.
- The consent form is a template with owner fields still to be completed. It
  does not claim any institutional or ethics approval.

## Dataset location

The dataset lives outside this repository, outside `backend/uploads/`, and
outside production storage. Its location is supplied at run time, either as an
argument or through an environment variable:

```
export CASESYNC_ASR_EVAL_DIR=/path/outside/the/repo/casesync-asr-evaluation
```

The validator refuses to run on a directory that is inside a Git work tree, on
any path containing an `uploads` directory, or on a directory containing the
application database.

## Running the validator

Requires Python 3.10 or later. No packages are needed.

```
# Benchmark-readiness check (default)
python docs/asr-evaluation/dataset_validator.py /path/to/casesync-asr-evaluation

# During preparation: unfrozen annotations and an incomplete corpus are warnings
python docs/asr-evaluation/dataset_validator.py /path/to/dataset --allow-in-progress

# Machine-readable output
python docs/asr-evaluation/dataset_validator.py /path/to/dataset --format json
python docs/asr-evaluation/dataset_validator.py /path/to/dataset --json-report report.json
```

| Option | Effect |
|---|---|
| `--profile auto\|full\|fallback` | Check against the 24-recording design, the 12-recording fallback, or detect from the row count (default) |
| `--allow-in-progress` | Preparation mode. Consent checks are never relaxed |
| `--format text\|json` | Report printed to standard output |
| `--json-report FILE` | Also write the JSON report to a file |

| Exit code | Meaning |
|---|---|
| 0 | No errors (warnings may be present) |
| 1 | Validation errors |
| 2 | Usage error, or the dataset location was refused |

A dataset is ready for benchmarking only when the default mode exits with 0.

Reports contain finding codes, well-formed recording IDs,
convention-conforming paths, offsets and code point names. They never contain
transcript text or free text copied from the manifest or annotation files. The
one exception is the on-disk name of an unexpected file, shown so it can be
found and removed.

The validator never modifies the dataset. `--json-report` is refused if the
path is inside the dataset anywhere other than `results/`.

## Taking in recordings

New recordings are placed in `<dataset>/incoming/`. Check them first; this
writes nothing:

```
python docs/asr-evaluation/dataset_intake.py /path/to/casesync-asr-evaluation --dry-run
```

What happens next depends on consent:

- **Consent pending: pilot staging.** The recordings are copied and converted
  into a separate directory outside the dataset. They are not registered and
  are not dataset recordings.

  ```
  python docs/asr-evaluation/dataset_intake.py /path/to/casesync-asr-evaluation \
      --pending-staging-dir /path/to/casesync-pilot-staging
  ```

- **Consent documented: formal acceptance.** Only for recordings whose signed
  consent form is on file, named one by one with `--only`. The tool refuses a
  granted consent status without `--only`, and never registers a recording
  whose consent is pending. See `dataset_intake.md`, section 5, for the
  command.

`granted_local_and_external` applies to one recording and the one provider
named on its form. The initial benchmark is local-only regardless.

The intake is incremental: registered and staged recordings are skipped and
never overwritten. An ID named with `--only` that is neither in `incoming/`
nor already registered is reported as a failure. Everything it creates is readable by the owner only (directories
`0700`, files `0600`). It requires FFmpeg and ffprobe on `PATH`. Reports,
error codes, permissions, recovery steps and known limitations are in
`dataset_intake.md`.

## Consent and privacy summary

The authoritative text is `dataset_specification.md`, section 8. In short,
every speaker gives written consent, before recording, covering:

1. Recording.
2. Transcription by project annotators.
3. ASR benchmarking with local inference.
4. Local storage on project-controlled storage.
5. External processing: optional, and authorized separately **for each
   recording** and for a named provider.
6. Retention period.
7. Withdrawal and deletion.

- The default benchmark uses local inference only. Audio is never sent to
  Deepgram or any other external provider unless that recording's
  `consent_status` is `granted_local_and_external`.
- A recording whose `consent_status` is `pending` or `withdrawn` fails
  validation in every mode. Withdrawn recordings and everything derived from
  them are deleted.
- Consent forms and the speaker-ID-to-person mapping are kept outside the
  dataset directory and outside Git.
- All names, numbers and addresses in the corpus are invented. Phone numbers
  use only the non-dialable placeholder form (ten digits beginning `000`).

## Running the tests

From the repository root:

```
backend/venv/bin/python -m pytest docs/asr-evaluation/tests -p no:cacheprovider
```

The tests generate small synthetic datasets in a temporary directory. They do
not read `backend/uploads/`, the application database, `.env` files or any
real recording, and they are separate from the backend test suite
(`backend/pytest.ini` collects only `backend/tests`).

## Preparation steps (manual, not yet done)

1. Confirm the dataset owner, storage location and retention period.
2. Prepare the consent form (all seven items above) and scenario prompts with
   invented details and placeholder phone numbers.
3. Record 24 recordings (or the 12-recording fallback) from consenting
   speakers.
4. Put the recordings in `incoming/` and, for each recording with signed
   consent, run `dataset_intake.py` with `--consent-status` and `--only`. It
   fills `audio/original/`, `audio/normalized/` and `manifest.csv`.
5. Transcribe, review and adjudicate each recording, then annotate entities.
6. Generate `checksums/SHA256SUMS`, set `annotation_status` to `frozen`, and
   run the validator in default mode.
