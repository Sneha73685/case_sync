"""
Manifest and coverage-matrix handling for the CaseSync ASR evaluation dataset
intake.

Reads recording_coverage_matrix.csv (which recording IDs exist and who records
them), reads manifest.csv, builds new rows in the column order of
manifest_schema.json, and appends them atomically. Nothing in this module
touches audio; see intake_audio.py for that.

Existing manifest content is never rewritten: an append produces a new file
whose leading bytes are the old manifest, byte for byte, and replaces the old
one in a single rename.

Concurrency: append_row decides everything from the manifest as it is on disk
at the moment of the call, never from an earlier in-memory copy. The caller
must hold the dataset intake lock (see dataset_intake.py) from before its
first read of the manifest until after the append, so that no other intake
can change the file in between.
"""

from __future__ import annotations

import csv
import io
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

import dataset_validator as spec
import intake_fs as fs

MANIFEST_TEMP_NAME = ".manifest.csv.intake-tmp"
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_MATRIX_BYTES = 1024 * 1024

# coverage matrix column prefix -> manifest language label
_MATRIX_LANGUAGES: Tuple[Tuple[str, str], ...] = (
    ("hindi", "hi"), ("english", "en"), ("hinglish", "hg"),
)


class ManifestError(Exception):
    """The manifest or the coverage matrix cannot be used safely."""


# The only placeholder the coverage matrix accepts for metadata that has not
# been confirmed yet. A recording with any pending field is never formally
# accepted; any other unrecognised value makes the whole matrix unusable.
PENDING = "pending"

# Columns every matrix row must have (dataset spec 1.1)
MATRIX_REQUIRED_COLUMNS: Tuple[str, ...] = (
    "scenario_id", "scenario",
    "hindi_recording_id", "hindi_speaker_id", "hindi_noise_condition",
    "english_recording_id", "english_speaker_id", "english_noise_condition",
    "hinglish_recording_id", "hinglish_speaker_id", "hinglish_noise_condition",
    "entity_categories", "cohort", "max_duration_seconds",
)


@dataclass(frozen=True)
class CoverageEntry:
    """One planned recording from recording_coverage_matrix.csv."""

    recording_id: str
    language: str
    speaker_id: str
    scenario: str
    noise_condition: str
    cohort: str = spec.COHORT_CORE
    # A named duration exception (supplemental only): the recording may be up
    # to this many seconds long, never more than spec.SUPPLEMENTAL_MAX_DURATION.
    max_duration_seconds: Optional[float] = None

    @property
    def pending_fields(self) -> List[str]:
        """Metadata of this recording that is still explicitly 'pending'."""
        return [name for name in ("speaker_id", "noise_condition")
                if getattr(self, name) == PENDING]


@dataclass
class Manifest:
    """Registered recordings, as read from manifest.csv at one moment.

    `raw` holds exactly the bytes that were parsed, so a decision based on
    `rows` and a new file built from `raw` always refer to the same content.
    """

    path: Path
    exists: bool
    rows: List[Dict[str, str]]
    raw: bytes = b""

    def ids(self) -> Dict[str, Dict[str, str]]:
        return {row["recording_id"]: row for row in self.rows}


def _read_capped(path: Path, limit: int, what: str) -> bytes:
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ManifestError(f"{what} is larger than {limit} bytes and was not read")
    return data


def _matrix_duration(value: str, number: int) -> Optional[float]:
    value = value.strip()
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        raise ManifestError(
            f"coverage matrix line {number}: max_duration_seconds must be a number") from None
    if not spec.TARGET_DURATION_RANGE[1] < seconds <= spec.SUPPLEMENTAL_MAX_DURATION:
        raise ManifestError(
            f"coverage matrix line {number}: max_duration_seconds must be above the "
            f"{spec.TARGET_DURATION_RANGE[1]:g} s target and at most the "
            f"{spec.SUPPLEMENTAL_MAX_DURATION:g} s supplemental maximum")
    return seconds


def load_coverage_matrix(path: Path) -> Dict[str, CoverageEntry]:
    """Return every planned recording, keyed by recording ID.

    The matrix is checked as a whole; any problem raises ManifestError, so an
    intake never starts from a plan it cannot trust:
    - every row states its cohort ('core' or 'supplemental'), and every
      recording ID in it agrees with that cohort, its language column and the
      ID format; no ID appears twice and no scenario has two rows;
    - the scenario belongs to the row's cohort;
    - a speaker ID or noise condition is either a valid value or exactly
      'pending' (unconfirmed); any other placeholder is refused;
    - a duration exception (max_duration_seconds) is allowed only on a
      supplemental row with exactly one recording.
    """
    if path.is_symlink() or not path.is_file():
        raise ManifestError(f"coverage matrix not found: {path}")
    try:
        text = _read_capped(path, MAX_MATRIX_BYTES, "coverage matrix").decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        records = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ManifestError(f"coverage matrix could not be read ({exc})") from exc
    missing = [c for c in MATRIX_REQUIRED_COLUMNS if c not in (reader.fieldnames or ())]
    if missing:
        raise ManifestError(f"coverage matrix lacks the column(s) {', '.join(missing)}")

    entries: Dict[str, CoverageEntry] = {}
    scenarios_seen = set()
    for number, record in enumerate(records, start=2):
        if None in record or any(value is None for value in record.values()):
            raise ManifestError(f"coverage matrix line {number} has a wrong number of cells")
        cohort = record["cohort"].strip()
        if cohort not in spec.COHORTS:
            raise ManifestError(f"coverage matrix line {number}: cohort must be one of "
                                f"{', '.join(spec.COHORTS)}")
        scenario = record["scenario"].strip()
        if scenario not in spec.SCENARIOS_BY_COHORT[cohort]:
            raise ManifestError(f"coverage matrix line {number}: scenario is not a "
                                f"{cohort} scenario")
        if scenario in scenarios_seen:
            raise ManifestError(f"coverage matrix line {number}: scenario '{scenario}' "
                                "already has a row")
        scenarios_seen.add(scenario)
        max_duration = _matrix_duration(record["max_duration_seconds"], number)
        row_entries = []
        for prefix, language in _MATRIX_LANGUAGES:
            rid = record[f"{prefix}_recording_id"].strip()
            if not rid:
                continue
            match = spec.RECORDING_ID_RE.match(rid)
            if not match or match.group(1) != spec.LANGUAGES[language]:
                raise ManifestError(f"coverage matrix line {number}: {prefix}_recording_id "
                                    "is not a valid ID for that language")
            problem = spec.cohort_id_problem(cohort, rid)
            if problem:
                raise ManifestError(f"coverage matrix line {number}: {rid}: {problem}")
            if rid in entries:
                raise ManifestError(
                    f"coverage matrix lists {rid} more than once")
            speaker = record[f"{prefix}_speaker_id"].strip()
            if speaker != PENDING and not spec.speaker_id_allowed(cohort, speaker):
                raise ManifestError(
                    f"coverage matrix line {number}: {rid}: speaker ID must be a valid "
                    f"{cohort} speaker ID or '{PENDING}'")
            noise = record[f"{prefix}_noise_condition"].strip()
            if noise != PENDING and noise not in spec.NOISE_CONDITIONS:
                raise ManifestError(
                    f"coverage matrix line {number}: {rid}: noise condition must be one "
                    f"of {', '.join(spec.NOISE_CONDITIONS)} or '{PENDING}'")
            row_entries.append(CoverageEntry(
                recording_id=rid, language=language, speaker_id=speaker,
                scenario=scenario, noise_condition=noise, cohort=cohort,
                max_duration_seconds=max_duration))
        if max_duration is not None and (cohort != spec.COHORT_SUPPLEMENTAL
                                         or len(row_entries) != 1):
            raise ManifestError(
                f"coverage matrix line {number}: a duration exception is allowed only on "
                "a supplemental row naming exactly one recording")
        for entry in row_entries:
            entries[entry.recording_id] = entry
    if not entries:
        raise ManifestError("coverage matrix lists no recordings")
    return entries


def load_manifest(path: Path, fields: Sequence[str]) -> Manifest:
    """Read manifest.csv strictly. A missing manifest is an empty one; a
    manifest that is present but malformed raises ManifestError, because
    appending to a file we cannot interpret could hide a duplicate ID."""
    if path.is_symlink():
        raise ManifestError("manifest.csv is a symbolic link; it was not opened")
    if not path.exists():
        return Manifest(path, False, [])
    if not path.is_file():
        raise ManifestError("manifest.csv is not a regular file")
    try:
        raw = _read_capped(path, MAX_MANIFEST_BYTES, "manifest.csv")
        text = raw.decode("utf-8-sig")
        table = [row for row in csv.reader(io.StringIO(text, newline=""), strict=True)
                 if any(cell.strip() for cell in row)]
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ManifestError(f"manifest.csv could not be read ({exc})") from exc
    if not table:
        raise ManifestError("manifest.csv is empty (expected at least the header row)")
    header = [cell.strip() for cell in table[0]]
    if header != list(fields):
        raise ManifestError(
            "manifest.csv does not have exactly the columns of manifest_schema.json, "
            "in order")
    rows: List[Dict[str, str]] = []
    seen = set()
    for number, cells in enumerate(table[1:], start=2):
        if len(cells) != len(header):
            raise ManifestError(
                f"manifest.csv line {number}: expected {len(header)} cells, "
                f"found {len(cells)}")
        row = {key: value.strip() for key, value in zip(header, cells)}
        if row["recording_id"] in seen:
            raise ManifestError(
                f"manifest.csv line {number}: recording_id is already registered "
                "on an earlier line")
        seen.add(row["recording_id"])
        rows.append(row)
    return Manifest(path, True, rows, raw)


def build_row(fields: Sequence[str], entry: CoverageEntry, *, original_filename: str,
              original_sha256: str, normalized_sha256: str, duration_seconds: float,
              sample_rate: int, channels: int, recording_device: str,
              consent_status: str) -> Dict[str, str]:
    """A manifest row for a newly accepted recording.

    Speaker, scenario, noise condition and cohort come from the coverage
    matrix; an entry with pending metadata is refused. The reference files do
    not exist yet, so annotation_status starts as 'pending'.
    """
    rid = entry.recording_id
    row = {
        "recording_id": rid,
        "language": entry.language,
        "speaker_id": entry.speaker_id,
        "scenario": entry.scenario,
        "duration_seconds": f"{duration_seconds:.3f}",
        "original_filename": original_filename,
        "normalized_filename": f"{rid}.wav",
        "original_sha256": original_sha256,
        "normalized_sha256": normalized_sha256,
        "recording_device": recording_device,
        "noise_condition": entry.noise_condition,
        "sample_rate": str(sample_rate),
        "channels": str(channels),
        "reference_filename": f"{rid}.txt",
        "entity_annotation_filename": f"{rid}.entities.json",
        "annotation_status": "pending",
        "consent_status": consent_status,
        "cohort": entry.cohort,
    }
    if entry.pending_fields:
        raise ManifestError(f"{rid} has unconfirmed metadata and cannot be registered")
    if set(row) != set(fields):
        raise ManifestError("intake row does not match the manifest schema columns")
    return {name: row[name] for name in fields}


def _encode_rows(fields: Sequence[str], rows: Sequence[Mapping[str, str]],
                 newline: str) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator=newline)
    for row in rows:
        writer.writerow([row[name] for name in fields])
    return buffer.getvalue().encode("utf-8")


def append_row(path: Path, fields: Sequence[str], row: Mapping[str, str]) -> Manifest:
    """Register one recording and return the manifest as it now is.

    The current manifest is read from disk here, inside the call: whether the
    file exists, which IDs it holds and the bytes that are carried over all
    come from that single read. The caller must hold the dataset intake lock.

    Atomic: readers see the old manifest or the new one, never a partial file,
    and a failed or interrupted write leaves the old manifest in place.
    Earlier rows are preserved byte for byte. A new manifest is created
    readable by the owner only; an existing one never becomes more accessible
    than it was.
    """
    current = load_manifest(path, fields)
    if row["recording_id"] in current.ids():
        raise ManifestError(f"{row['recording_id']} is already registered")
    if current.exists:
        existing = current.raw
        newline = "\r\n" if b"\r\n" in existing else "\n"
        if not existing.endswith(b"\n"):
            existing += newline.encode("ascii")
        mode = stat.S_IMODE(path.stat().st_mode) & fs.FILE_MODE
    else:
        newline = "\n"
        existing = _encode_rows(fields, [{name: name for name in fields}], newline)
        mode = fs.FILE_MODE
    payload = existing + _encode_rows(fields, [row], newline)

    temp = path.with_name(MANIFEST_TEMP_NAME)
    try:
        with os.fdopen(fs.create_private_file(temp), "wb") as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(payload)
            handle.flush()
            fs.sync_fd(handle.fileno())
        os.replace(temp, path)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise
    # From here on the row is registered, whatever happens next.
    fs.sync_directory(path.parent)
    return Manifest(path, True, [*current.rows, dict(row)], payload)
