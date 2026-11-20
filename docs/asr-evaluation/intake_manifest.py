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
from typing import Dict, List, Mapping, Sequence, Tuple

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


@dataclass(frozen=True)
class CoverageEntry:
    """One planned recording from recording_coverage_matrix.csv."""

    recording_id: str
    language: str
    speaker_id: str
    scenario: str
    noise_condition: str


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


def load_coverage_matrix(path: Path) -> Dict[str, CoverageEntry]:
    """Return every planned recording, keyed by recording ID."""
    if path.is_symlink() or not path.is_file():
        raise ManifestError(f"coverage matrix not found: {path}")
    try:
        text = _read_capped(path, MAX_MATRIX_BYTES, "coverage matrix").decode("utf-8-sig")
        records = list(csv.DictReader(io.StringIO(text, newline=""), strict=True))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ManifestError(f"coverage matrix could not be read ({exc})") from exc

    entries: Dict[str, CoverageEntry] = {}
    for number, record in enumerate(records, start=2):
        for prefix, language in _MATRIX_LANGUAGES:
            try:
                entry = CoverageEntry(
                    recording_id=record[f"{prefix}_recording_id"].strip(),
                    language=language,
                    speaker_id=record[f"{prefix}_speaker_id"].strip(),
                    scenario=record["scenario"].strip(),
                    noise_condition=record[f"{prefix}_noise_condition"].strip(),
                )
            except (KeyError, AttributeError) as exc:
                raise ManifestError(
                    f"coverage matrix line {number} lacks a required column") from exc
            if not entry.recording_id:
                continue
            if entry.recording_id in entries:
                raise ManifestError(
                    f"coverage matrix lists {entry.recording_id} more than once")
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

    Speaker, scenario and noise condition come from the coverage matrix. The
    reference files do not exist yet, so annotation_status starts as 'pending'.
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
    }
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
