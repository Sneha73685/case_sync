# Audio Dataset Intake

Version 1.1

`dataset_intake.py` checks new recordings and then does one of two things
with them, depending on consent:

- **Formal acceptance.** Consent is documented. The recording is copied into
  the dataset, converted, and registered in `manifest.csv`.
- **Pilot staging.** Consent is still pending. The recording is copied and
  converted into a separate directory **outside** the dataset. It is not
  registered and is not a dataset recording.

It can be run every time recordings arrive: recordings that are already
registered or staged are left alone, and only new files are processed.

It is local-only. It runs FFmpeg on local files, uses no ASR engine, and sends
nothing anywhere. It is not imported by the CaseSync application.

| File | Role |
|---|---|
| `dataset_intake.py` | Command line, per-file workflow, reports, exit codes |
| `intake_audio.py` | FFmpeg/ffprobe: probing, conversion, verification, checksums |
| `intake_manifest.py` | Coverage matrix, manifest reading, atomic manifest append |
| `intake_fs.py` | Owner-only permissions and syncing to disk |
| `tests/test_dataset_intake.py` | Tests on synthetic tones in temporary directories |

## 1. Formal acceptance and pilot staging

| | Formal acceptance | Pilot staging |
|---|---|---|
| When | Signed consent exists for the recording | Consent is pending |
| Options | `--consent-status granted_local --only ID [ID ...]` | `--pending-staging-dir DIR` |
| Original goes to | `<dataset>/audio/original/` | `<DIR>/original/` |
| Standardized WAV goes to | `<dataset>/audio/normalized/` | `<DIR>/normalized/` |
| Row in `manifest.csv` | Yes | No |
| Part of the benchmark dataset | Yes | No |
| Report status | `ACCEPTED` | `STAGED` |

Rules the tool enforces:

- A recording whose consent is pending never enters `audio/` or
  `manifest.csv`. This is the specification's own rule (section 8: `pending`
  may not be in the dataset).
- Consent is never asserted for "everything in `incoming/`". A granted
  `--consent-status` is refused without `--only`. Every ID named with
  `--only` must either have a file in `incoming/` or be registered already;
  if one is neither, the run stops before writing anything, including for
  the other IDs.
- Without a granted consent status, a staging directory or `--dry-run`, there
  is nothing the tool may do, and it says so (exit code 2).
- The staging directory must be outside the dataset directory, and must not
  contain it. This is checked against the directories themselves, not the
  text of the path, so a different spelling of the same place (for example
  other upper and lower case on a Mac, or a path through a link) is refused
  too. The check comes before anything is created. A valid staging directory
  is created if its parent exists.

`--consent-status` records what the signed form says. It is your statement as
dataset owner; the tool cannot check it.

`granted_local_and_external` is recording-specific and provider-specific: use
it only for a recording whose form authorizes external processing by the one
provider named on that form. It authorizes nothing by itself. **The initial
benchmark is local-only** whatever this field says; no tool in this directory
sends audio anywhere.

Staged files are for controlled pilot preparation, for example checking the
recording set-up or trying the conversion. They are voice recordings of a
person who has not yet consented in writing: keep the staging directory as
restricted as the dataset, and delete staged files if consent is not given.

When consent is documented later, run a formal acceptance for that ID. The
staged copies are not moved or deleted for you.

## 2. What happens to each file

For each examined file in `<dataset>/incoming/`:

1. Checks the name (`<recording_id>.<ext>`), the extension, and that the
   recording ID is planned in `recording_coverage_matrix.csv`.
2. Rejects empty files, and IDs that are already registered or already have
   files at the destination.
3. Copies the file to a private work area and calculates its SHA-256.
4. Reads codec, container, sample rate, channels and duration with ffprobe.
5. Checks the duration (45 to 90 seconds by default).
6. Converts the copy to WAV, PCM signed 16-bit, 16 kHz, mono, using the
   reference command of `dataset_specification.md` section 3, and verifies
   the result.
7. Places both files at the destination, reads them back and compares them
   with the checksums, and syncs the directories.
8. Formal acceptance only: appends one row to `manifest.csv`.

The file in `incoming/` is only ever read. It is never modified, moved or
deleted.

## 3. Directory structure

```
casesync-asr-evaluation/          the dataset
├── incoming/                     put new recordings here (you create this)
│   └── CS-HI-003.m4a
├── manifest.csv                  created on first acceptance, then appended to
├── audio/
│   ├── original/                 CS-HI-003.m4a   byte-identical copy
│   └── normalized/               CS-HI-003.wav   16 kHz mono PCM16
├── references/ ...               written later by annotators, not by the intake
└── results/                      optional place for intake JSON reports

casesync-pilot-staging/           separate directory, outside the dataset
├── original/                     pending-consent copies
└── normalized/                   their 16 kHz mono PCM16 WAVs
```

`incoming/` is not part of the formal dataset. The validator reports anything
left in it as `UNEXPECTED_FILE`; clear it by hand before the
benchmark-readiness validation. The intake never does this for you.

`.intake-work/` exists inside the destination only while an intake is running.

The dataset directory and the staging directory must each be outside any Git
repository and any `uploads` directory, and must not contain the application
database. The intake refuses to run otherwise.

### Permissions

Everything the intake creates is accessible to the owning user only:
directories `0700`, files `0600`. This covers `audio/`, the staging directory,
the recordings, a new `manifest.csv` and the JSON report.

Existing files and directories are not re-permissioned. One exception in the
restrictive direction: each append replaces `manifest.csv` with a new file,
whose permissions are the old ones limited to `0600`, so the manifest never
becomes more accessible than it was. `incoming/` is yours and is left alone.

Permission bits are ignored by FAT and exFAT, and do not protect against
other administrators of the machine.

## 4. Prerequisites

- Python 3.10 or later. No Python packages.
- FFmpeg with ffprobe on `PATH`. The intake checks for both and stops with
  exit code 2 if either is missing; it installs nothing.
  - macOS: `brew install ffmpeg`
  - Debian or Ubuntu: `sudo apt install ffmpeg`
- macOS or Linux, and a filesystem that supports hard links (APFS, HFS+, ext4;
  not FAT or exFAT).

The report prints the FFmpeg version. Record it in the dataset `README.md`, as
the specification requires.

## 5. Commands

From the repository root. These three are safe to copy; none asserts consent.

```
# 1. Check the files. Writes nothing.
python docs/asr-evaluation/dataset_intake.py /path/to/casesync-asr-evaluation --dry-run

# 2. Stage pending-consent recordings for pilot preparation, outside the dataset
python docs/asr-evaluation/dataset_intake.py /path/to/casesync-asr-evaluation \
    --pending-staging-dir /path/to/casesync-pilot-staging \
    --recording-device "Android phone, built-in recorder"

# 3. The same, for some recordings only
python docs/asr-evaluation/dataset_intake.py /path/to/casesync-asr-evaluation \
    --pending-staging-dir /path/to/casesync-pilot-staging \
    --only CS-HI-003 CS-EN-006
```

Formal acceptance. Run this only when the signed consent form for **each
named recording** is in your private participant register:

```
python docs/asr-evaluation/dataset_intake.py /path/to/casesync-asr-evaluation \
    --consent-status granted_local \
    --only CS-HI-003 CS-EN-006 CS-HG-008 \
    --recording-device "Laptop, voice memo application"
```

Keeping a JSON report (the directory must already exist):

```
export CASESYNC_ASR_EVAL_DIR=/path/to/casesync-asr-evaluation
mkdir -p "$CASESYNC_ASR_EVAL_DIR/results"
python docs/asr-evaluation/dataset_intake.py --dry-run \
    --json-report "$CASESYNC_ASR_EVAL_DIR/results/intake-check.json"
```

| Option | Effect |
|---|---|
| `--dry-run` | Check everything, write nothing. Can be combined with the options below to preview them |
| `--only ID [ID ...]` | Examine only these recording IDs. Each must have a file in `incoming/` or be registered already. Required for formal acceptance |
| `--consent-status` | `pending` (default), `granted_local` or `granted_local_and_external`. A granted value formally accepts the recordings named with `--only` |
| `--pending-staging-dir DIR` | Stage pending-consent recordings in `DIR`, outside the dataset. Cannot be combined with a granted consent status |
| `--recording-device TEXT` | Device class and app for the recordings of this run. `unknown`, with a warning, if omitted |
| `--min-duration`, `--max-duration` | Duration limits in seconds (default 45 and 90) |
| `--coverage-matrix CSV` | Coverage matrix to check IDs against (default: the one next to the script) |
| `--format text\|json` | Report printed to standard output |
| `--json-report FILE` | Also write the JSON report to a file in an existing directory, outside the dataset or under its `results/` |

`--recording-device` and `--consent-status` apply to every recording of the
run. When a batch mixes devices or consent states, run the intake once per
group with `--only`.

| Exit code | Meaning |
|---|---|
| 0 | Every examined file was accepted, staged, or already present |
| 1 | One or more files were rejected, or an ID named with `--only` was neither found nor already registered. Accepted and staged files stay as reported |
| 2 | Usage or environment error. Nothing was written |
| 3 | The intake itself succeeded (it would have been 0), but the JSON report file could not be written. Never replaces 1 or 130 |
| 130 | Interrupted. Nothing partial is left among the accepted or staged recordings |

## 6. Reports

One entry per examined file, in text or JSON (`--format json`,
`--json-report`).

| Status | Code | Meaning |
|---|---|---|
| `ACCEPTED` | `ACCEPTED` | Registered in `manifest.csv` |
| `STAGED` | `STAGED_PENDING_CONSENT` | Copied to the staging directory. Not registered |
| `WOULD ACCEPT`, `WOULD STAGE` | `WOULD_ACCEPT`, `WOULD_STAGE` | Dry run of the above |
| `CHECKS PASSED` | `CHECKS_PASSED` | Dry run without a destination |
| `SKIPPED` | `ALREADY_REGISTERED`, `ALREADY_STAGED` | Identical to what is already there |
| `REJECTED` | see section 9 | Not taken in |

Every accepted, staged or checked file reports, in both formats:

- `consent_status` and `recording_device`, always, whatever their value. For
  an accepted file these are the values written to the manifest; a staged
  file is marked "NOT registered".
- `original_sha256`, `normalized_sha256`, and where the two files are.
- Codec, container, sample rate, channels and standardized duration.

The JSON report also has `mode`, `consent_status`, `pending_staging_dir`, and
a `summary` with `accepted`, `staged`, `would_accept`, `would_stage`,
`checks_passed`, `already_registered`, `already_staged`, `rejected` and
`recordings_in_manifest`.

The result is always printed before the JSON file is written. The JSON
destination is checked before the intake starts; a missing or unwritable
directory stops the run with exit code 2 before anything is written.

If the file still cannot be written afterwards (for example, a full disk), a
warning on standard error says so, and the printed result stands. The exit
code then depends on the intake itself:

| Intake outcome | Exit code when the report file cannot be written |
|---|---|
| Succeeded (would be 0) | 3 |
| Files rejected or IDs not found (1) | 1; the report failure is the warning only |
| Interrupted (130) | 130; the report failure is the warning only |

So exit code 3 always means "the intake succeeded, only the report file is
missing", and a rejection or interruption is never hidden behind it.

Reports contain checksums and file names. Treat them with the same access
restrictions as the dataset.

## 7. Supported input

File names: `<recording_id>.<ext>`, for example `CS-HI-003.m4a`. Extensions,
as in the validator: `.wav`, `.m4a`, `.mp3`, `.flac`, `.ogg`, `.opus`,
`.webm`, `.aac`, `.mp4`, `.3gp`, `.caf`, `.amr`. A file is accepted only if
this machine's FFmpeg can decode it.

Hidden files such as `.DS_Store` are ignored. Subdirectories and symbolic
links are reported and not followed.

With `--only`, files of other recording IDs, and files whose names contain no
recording ID, are not examined; the report says how many. Run without `--only`
(dry run or staging) to see every entry of `incoming/` judged.

## 8. Incremental processing

`manifest.csv` is the record of what has been formally accepted; the files in
the staging directory are the record of what has been staged. On every run,
each examined file is compared with them:

| Situation | Result |
|---|---|
| ID not registered, nothing for it at the destination | Processed |
| ID registered, file identical to the registered original | `SKIPPED [ALREADY_REGISTERED]`; not converted again |
| ID registered, file content differs | `REJECTED [DUPLICATE_RECORDING_ID]` |
| Formal: ID not registered, but files for it exist in `audio/` | `REJECTED [OUTPUT_EXISTS]` |
| Staging: both staged files exist, original identical | `SKIPPED [ALREADY_STAGED]` |
| Staging: staged files differ or are incomplete | `REJECTED [STAGING_OUTPUT_EXISTS]` |
| Same audio already registered under another ID | `REJECTED [DUPLICATE_AUDIO]` |

Example of formal acceptance over time:

- First run, `--only CS-HI-001 CS-HI-002`: both accepted, two manifest rows.
- Same command again: both reported as already registered. No file in
  `audio/` and no byte of the manifest changes.
- Later, `--only CS-EN-001 CS-HG-001`: only those are converted. Two rows are
  appended; the earlier rows and files are untouched.

It makes no difference whether accepted files are still in `incoming/` or have
been cleared out. An ID named with `--only` that is already registered is
reported as `SKIPPED [ALREADY_REGISTERED]` even when its file is no longer in
`incoming/`, so a command can be repeated, or extended with new IDs, after
the staging area has been tidied. Only an ID that is neither registered nor
present counts as missing.

There is no replace or re-take workflow. A registered or staged recording is
never overwritten or removed by the intake. Replacing one is a manual,
deliberate action by the dataset owner: remove the manifest row and the two
audio files (or the two staged files), then run the intake on the new file.

### Running two intakes at once

The intake takes an exclusive lock on the dataset directory (and on the
staging directory when staging) before it reads the manifest, and holds it
until it has finished. A second intake on the same directory is refused
immediately with "another intake is running" (exit code 2); run it again
afterwards. The lock is released automatically when the process ends, even if
it crashes.

The lock is advisory. It coordinates intake runs with each other; it does not
stop someone editing `manifest.csv` by hand during a run, and it may not work
on network filesystems. Do not edit the manifest while an intake is running.

## 9. Manifest updates

Each formally accepted recording appends one row with the columns of
`manifest_schema.json`:

| Column | Source |
|---|---|
| `recording_id`, `language` | File name |
| `speaker_id`, `scenario`, `noise_condition` | `recording_coverage_matrix.csv` |
| `duration_seconds` | The standardized WAV, three decimals |
| `original_filename`, `original_sha256` | The file as stored in `audio/original/` |
| `normalized_filename`, `normalized_sha256` | The standardized WAV |
| `sample_rate`, `channels` | The original, from ffprobe |
| `recording_device` | `--recording-device`, or `unknown` |
| `reference_filename`, `entity_annotation_filename` | Expected names; the files are created during annotation |
| `annotation_status` | `pending` |
| `consent_status` | `--consent-status`: `granted_local` or `granted_local_and_external` |

The intake never writes a row with `consent_status` `pending`.

The codec and container are not manifest columns. They appear in the intake
report; use `--json-report` to keep them.

Speaker, scenario and noise condition are taken from the plan. If a recording
was actually made differently from the coverage matrix, correct the plan or
the manifest row by hand.

Writes are atomic: the current manifest is read from disk under the lock, the
new manifest is written to a temporary file, flushed to disk and renamed over
the old one. Existing rows are kept byte for byte, including edits made by
hand. The manifest is updated once per accepted recording, so an interruption
in a batch keeps the recordings accepted so far.

If `manifest.csv` exists but cannot be parsed, or its columns differ from the
schema, the intake stops with exit code 2 before writing anything.

## 10. Errors

Every examined file gets one result with a code. A rejected file never blocks
the other files in the run.

| Code | Meaning | What to do |
|---|---|---|
| `INVALID_FILENAME` | Not `<recording_id>.<ext>` | Rename to the assigned ID |
| `UNSUPPORTED_EXTENSION` | Not a supported audio extension | Use the file exactly as the device saved it |
| `UNKNOWN_RECORDING_ID` | ID not in the coverage matrix | Check the ID assigned to the participant |
| `REQUESTED_ID_NOT_FOUND` | An ID named with `--only` has no file in `incoming/` and is not registered | Check the ID and the file name. With a granted consent status this stops the whole run instead (exit code 2), and no other ID is registered |
| `NOT_A_REGULAR_FILE` | Directory or symbolic link | Put the file itself directly in `incoming/` |
| `AMBIGUOUS_SOURCE` | Several files with the same ID | Keep only the device's file |
| `EMPTY_FILE` | 0 bytes | Transfer the file again |
| `UNREADABLE_AUDIO` | FFmpeg cannot parse it, or no audio stream | Transfer again or re-record |
| `DURATION_TOO_SHORT`, `DURATION_TOO_LONG` | Outside the limits | Re-record (recording instructions, section 8) |
| `CONVERSION_FAILED` | Decoding failed, the file is truncated, or the result is not 16 kHz mono PCM16 | Transfer again or re-record |
| `DUPLICATE_RECORDING_ID` | ID registered with different audio | See section 8 |
| `DUPLICATE_AUDIO` | Same audio registered under another ID | Check which ID the file belongs to |
| `OUTPUT_EXISTS` | Unregistered files already in `audio/` | See section 11 |
| `STAGING_OUTPUT_EXISTS` | Different or incomplete files for this ID in the staging directory | Look at them; remove them yourself if they are wrong, then rerun |
| `SOURCE_CHANGED` | The incoming file changed during processing | Wait for the transfer to finish, then rerun |
| `STORED_FILE_MISMATCH` | A file read back from its destination did not match its checksum | Check the disk; rerun. Nothing was registered |
| `REGISTRATION_UNKNOWN` | `manifest.csv` could not be read back after placing the files | See section 11 |
| `MANIFEST_WRITE_FAILED`, `IO_ERROR` | Disk or permission problem | Fix it and rerun; nothing was registered |

A warning on an accepted file (`recording_device` unknown) does not change the
exit code. Correct the value in `manifest.csv` before the freeze.

## 11. Recovering from failed processing

**A file was rejected.** Nothing of it is in the dataset or the staging
directory. Fix or replace the file in `incoming/` and run the intake again.

**The run was interrupted** (Ctrl-C, terminal closed, power loss, crash).
Run the same command again. Conversions happen in `.intake-work/`, and a
recording is placed at its destination only when complete and verified, so
neither `audio/` nor the staging directory ever contains a partial file. The
next run removes the leftover work files, says so in its report, skips what
was already registered or staged and processes the rest.

If the interrupt arrives just after a manifest row was written, that
recording is registered: the report lists it as `ACCEPTED` before saying
`INTERRUPTED`, and the next run shows it as already registered.

**`OUTPUT_EXISTS`.** A file for this ID is in `audio/original/` or
`audio/normalized/`, but the ID is not in the manifest. Causes: a file was
placed there by hand, or the process was killed in the instant between
placing the files and writing the manifest row. The intake does not decide
which file is right and does not delete anything. Look at the files named in
the message, move them out of `audio/` yourself, and rerun.

**`REGISTRATION_UNKNOWN`.** The files were placed, but `manifest.csv` could
not be read afterwards, so the intake cannot tell whether the row was written.
It removes nothing in that situation. Open `manifest.csv`:

- the row is there: the recording is registered; nothing more to do;
- the row is not there: move the two files out of `audio/` and rerun.

The intake removes files it has just placed only when it has read the
manifest and found that the row is not in it, and only if they are the very
files that run created.

**"another intake is running".** Wait for it to finish, then rerun.

**Exit code 2 for the manifest.** Open `manifest.csv`, restore the header and
column count defined by `manifest_schema.json`, and rerun.

**Exit code 3.** The intake succeeded and did what it printed. Only the JSON
report file is missing; rerun with `--dry-run --json-report` to produce a report of the
current state.

## 12. Adding recordings later

1. Copy the new files into `<dataset>/incoming/`, named with their recording
   IDs, exactly as the device saved them.
2. Run with `--dry-run`.
3. Consent not yet signed: stage them with `--pending-staging-dir`.
   Consent signed and filed: accept them with `--consent-status granted_local
   --only <their IDs>` and the batch's `--recording-device`.
4. Read the report. Exit code 0 means every file was accepted, staged or
   already present.
5. After a formal acceptance, check progress with the validator:
   `python docs/asr-evaluation/dataset_validator.py <dataset> --allow-in-progress`

## 13. The two pilot recordings

`~/CaseSync-ASR-Evaluation/` currently holds two pilot recordings,
`incoming/CS-HI-001.m4a` and `incoming/CS-HI-002.m4a`, and two WAVs converted
by hand in `standardized/`. **They have not been taken in or staged by this
tool.** Their consent and ground-truth requirements are not yet satisfied, so
they cannot be formally accepted; the tool refuses to register them.

That directory was laid out before the intake existed. It maps onto the formal
structure like this:

| Current pilot directory | Formal structure | Note |
|---|---|---|
| `incoming/` | `incoming/` | Used as it is. The intake reads the two `.m4a` files from here |
| `originals/` (empty) | `audio/original/` | Created by a formal acceptance |
| `standardized/` (two WAVs) | `audio/normalized/` | Hand-made; not used by the intake, see below |
| `manifests/` (empty) | `manifest.csv` in the dataset root | One file, not a directory |
| `ground-truth/` (empty) | `references/transcripts/`, `references/entities/` | Filled during annotation |
| `annotations/` | `annotations/` | Same name |
| `results/` | `results/` | Same name |

A dry run on 14 November 2026 confirmed that both files pass every intake
check (AAC, 44100 Hz, mono, 56.401 s and 71.262 s) and left the directory
unchanged.

**Now, while consent is pending.** To get reproducible standardized copies for
pilot preparation without touching the dataset:

```
python docs/asr-evaluation/dataset_intake.py ~/CaseSync-ASR-Evaluation \
    --only CS-HI-001 CS-HI-002 \
    --pending-staging-dir ~/CaseSync-ASR-Pilot-Staging \
    --recording-device "<device class and app actually used>"
```

This creates `~/CaseSync-ASR-Pilot-Staging/original/` and `normalized/` and
writes nothing inside `~/CaseSync-ASR-Evaluation/`. The files in `incoming/`
and the hand-made WAVs in `standardized/` stay exactly where they are. The
hand-made WAVs have different checksums from the intake's output, because the
intake uses the specification's reference command.

**Later, once signed consent exists for both recordings** and their speaker,
scenario and noise condition match `recording_coverage_matrix.csv`
(CS-HI-001: SPK001, theft or missing property, quiet; CS-HI-002: SPK002, lost
mobile phone, moderate noise):

```
python docs/asr-evaluation/dataset_intake.py ~/CaseSync-ASR-Evaluation \
    --consent-status granted_local \
    --only CS-HI-001 CS-HI-002 \
    --recording-device "<device class and app actually used>"
```

That creates `manifest.csv`, `audio/original/` and `audio/normalized/` next to
the existing directories and changes nothing else. The older directories
(`originals/`, `standardized/`, `manifests/`, `ground-truth/`) and the staging
copies are then redundant; the validator reports files in the older
directories, and in `incoming/`, as unexpected until the dataset owner removes
them.

## 14. Limitations

- One device description and one consent status per run (use `--only`).
- The tool records the consent status it is given; it cannot verify that a
  signed form exists.
- No replace, re-take, withdrawal or deletion workflow; those are manual.
  Staged files are never promoted or cleaned up automatically.
- The staging directory keeps no index. A staged file's metadata is in the
  intake report; use `--json-report` to keep it.
- A process killed in the instant between placing the files and writing the
  manifest row leaves unregistered files, reported as `OUTPUT_EXISTS` on the
  next run and resolved by hand (section 11).
- Durability: files, directories and the manifest are synced to disk
  (`F_FULLFSYNC` on macOS). Directory syncing is not supported on every
  filesystem; where it is not, a power failure in the same instant can still
  lose the last recording's directory entries.
- A dry run converts a copy of each recording in the system temporary
  directory (`TMPDIR`), in an owner-only folder that is removed afterwards.
  If the process is killed abruptly, a folder named
  `casesync-intake-dry-run-*` can remain there; delete it.
- Declared and decoded duration must agree within 0.5 seconds. Formats whose
  declared duration is only an estimate (raw `.aac`, some variable-bitrate
  `.mp3`) can be rejected as `CONVERSION_FAILED` although they are intact.
  This fails safely; ask for the file in the device's own format.
- The intake does not create transcripts, entity files, the dataset
  `README.md` or `checksums/SHA256SUMS`.
- It checks that audio decodes and has the right length, not what it
  contains: silence, clipping, a wrong language or spoken personal details
  are found only by listening.
- POSIX only (directory locking, hard links, permission bits). The lock is
  advisory and local.
- `.ogg`, `.opus`, `.webm` and `.amr` input is supported by design but is not
  covered by the automated tests.

## 15. Tests

```
backend/venv/bin/python -m pytest docs/asr-evaluation/tests -p no:cacheprovider
```

The intake tests generate sine tones with FFmpeg in a temporary directory and
are skipped if FFmpeg is not installed. They never read `backend/uploads/`,
the application database, `.env` files or any real recording.
