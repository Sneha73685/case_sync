#!/usr/bin/env python3
"""
CaseSync ASR evaluation dataset validator.

Checks a dataset directory against docs/asr-evaluation/dataset_specification.md:
manifest structure, file references, WAV properties, SHA-256 checksums,
reference transcripts, entity annotations (including character offsets),
annotation and consent status, corpus composition and unexpected files.

Usage:
    python dataset_validator.py /path/to/casesync-asr-evaluation
    CASESYNC_ASR_EVAL_DIR=/path/to/dataset python dataset_validator.py

Exit codes:
    0  no errors (warnings may be present)
    1  validation errors
    2  usage error, or the dataset location is refused as unsafe

Design constraints:
- Standard library only; nothing is installed, downloaded or sent anywhere.
- Read-only: the dataset is never modified. The only file ever written is the
  optional --json-report path chosen by the caller, which is refused if it
  lies inside the dataset anywhere other than results/.
- Only files inside the dataset root are opened, and never through a symbolic
  link. The validator refuses to run on a directory inside a Git work tree,
  on any "uploads" directory, or on a directory holding the application
  database, so it can never be pointed at stored complaint recordings.
- Bounded memory: text files are size-capped before they are read, audio is
  hashed in fixed-size chunks, and only WAV headers are parsed.
- Findings never contain transcript text or free text copied from the
  manifest or annotation files: only finding codes, well-formed recording
  IDs, convention-conforming paths, offsets and code point names. The one
  exception is the on-disk name of an unexpected file, which has to be shown
  so the file can be found and removed.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import unicodedata
import wave
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

VALIDATOR_VERSION = "1.1.0"
DATASET_SPEC_VERSION = "1.1"
ENTITY_SCHEMA_VERSION = "1.0"
ENV_VAR = "CASESYNC_ASR_EVAL_DIR"

MANIFEST_NAME = "manifest.csv"
MANIFEST_FIELDS: Tuple[str, ...] = (
    "recording_id",
    "language",
    "speaker_id",
    "scenario",
    "duration_seconds",
    "original_filename",
    "normalized_filename",
    "original_sha256",
    "normalized_sha256",
    "recording_device",
    "noise_condition",
    "sample_rate",
    "channels",
    "reference_filename",
    "entity_annotation_filename",
    "annotation_status",
    "consent_status",
    "cohort",
)

# language label -> recording ID infix. "hg" (Hinglish) is a project label,
# not an ISO 639 code.
LANGUAGES: Dict[str, str] = {"hi": "HI", "en": "EN", "hg": "HG"}

# Cohorts (dataset spec 1.1, section 1). The cohort is an explicit manifest
# field; it is never inferred from the recording ID, only checked against it.
COHORT_CORE = "core"
COHORT_SUPPLEMENTAL = "supplemental"
COHORTS: Tuple[str, ...] = (COHORT_CORE, COHORT_SUPPLEMENTAL)
CORE_MAX_NUMBER = 8                # core IDs are 001-008 in every language
SUPPLEMENTAL_MIN_NUMBER = 9        # supplemental IDs start at 009

CORE_SCENARIOS: Tuple[str, ...] = (
    "theft_missing_property",
    "lost_mobile_phone",
    "vehicle_incident",
    "financial_fraud",
    "harassment_altercation",
    "missing_documents",
    "property_damage",
    "witness_description",
)
SUPPLEMENTAL_SCENARIOS: Tuple[str, ...] = (
    "online_payment_fraud",
    "physical_assault",
    "mobile_snatching",
)
SCENARIOS: Tuple[str, ...] = CORE_SCENARIOS + SUPPLEMENTAL_SCENARIOS
SCENARIOS_BY_COHORT: Dict[str, Tuple[str, ...]] = {
    COHORT_CORE: CORE_SCENARIOS,
    COHORT_SUPPLEMENTAL: SUPPLEMENTAL_SCENARIOS,
}
NOISE_CONDITIONS: Tuple[str, ...] = ("quiet", "moderate_noise")
ANNOTATION_STATUSES: Tuple[str, ...] = (
    "pending", "transcribed", "reviewed", "adjudicated", "frozen",
)
CONSENT_ACCEPTED: Tuple[str, ...] = ("granted_local", "granted_local_and_external")
CONSENT_STATUSES: Tuple[str, ...] = CONSENT_ACCEPTED + ("pending", "withdrawn")

ENTITY_CATEGORIES: Tuple[str, ...] = (
    "PERSON", "LOCATION", "DATE", "TIME", "PHONE_NUMBER",
    "AMOUNT", "VEHICLE", "OBJECT", "INCIDENT",
)
ENTITY_FILE_FIELDS: Tuple[str, ...] = (
    "schema_version", "recording_id", "transcript_sha256", "entities",
)
ENTITY_FIELDS: Tuple[str, ...] = (
    "entity_id", "recording_id", "category", "exact_text",
    "start_offset", "end_offset", "normalized_value", "annotation_notes",
)

ORIGINAL_EXTENSIONS: Tuple[str, ...] = (
    ".wav", ".m4a", ".mp3", ".flac", ".ogg", ".opus",
    ".webm", ".aac", ".mp4", ".3gp", ".caf", ".amr",
)

DIR_ORIGINAL = "audio/original"
DIR_NORMALIZED = "audio/normalized"
DIR_TRANSCRIPTS = "references/transcripts"
DIR_ENTITIES = "references/entities"
DIR_ADJUDICATION = "annotations/adjudication"
DIR_RESULTS = "results"
CHECKSUM_FILE = "checksums/SHA256SUMS"
OPTIONAL_DOCS = ("README.md", "annotations/annotation_guidelines.md")
IGNORED_FILENAMES = frozenset({".DS_Store"})

# Standardized benchmark derivative: WAV, PCM signed 16-bit, 16 kHz, mono.
WAV_SAMPLE_RATE = 16000
WAV_CHANNELS = 1
WAV_SAMPLE_WIDTH_BYTES = 2
DURATION_TOLERANCE_SECONDS = 0.5
# Target duration for every recording: outside it is a warning only.
TARGET_DURATION_RANGE = (45.0, 90.0)
# Hard limit for supplemental recordings: above it is an error. A supplemental
# recording between the target and this limit needs a named exception in the
# coverage matrix to pass intake (dataset spec 1.1, section 1).
SUPPLEMENTAL_MAX_DURATION = 120.0

# Pilot recordings: never formal dataset recordings (dataset spec 1.1,
# section 1). Identified by the SHA-256 of their audio, listed in this file.
PILOT_REGISTRY_NAME = "pilot_recordings.csv"
PILOT_REGISTRY_FIELDS: Tuple[str, ...] = (
    "recording_id", "speaker_id", "dataset_role", "original_filename",
    "original_sha256", "standardized_filename", "standardized_sha256", "note",
)
DEFAULT_PILOT_REGISTRY = Path(__file__).resolve().parent / PILOT_REGISTRY_NAME

PROFILES: Dict[str, Dict[str, int]] = {
    "full": {"per_language": 8, "per_noise": 4, "speakers": 8},
    "fallback": {"per_language": 4, "per_noise": 2, "speakers": 4},
}

# Size caps for text files, checked before reading (a 90-second transcript is
# a few kilobytes; these limits are generous and only stop runaway input).
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_TRANSCRIPT_BYTES = 64 * 1024
MAX_ENTITY_FILE_BYTES = 1024 * 1024
MAX_CHECKSUM_FILE_BYTES = 1024 * 1024
HASH_CHUNK_BYTES = 1024 * 1024

DURATION_RE = re.compile(r"^\d{1,5}(\.\d{1,3})?$")
# Documented synthetic phone placeholder: 000 followed by seven digits.
PHONE_PLACEHOLDER_RE = re.compile(r"^000\d{7}$")
# Names (CSV columns, JSON keys) that are safe to echo in a report.
SAFE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")

RECORDING_ID_RE = re.compile(r"^CS-(HI|EN|HG)-(\d{3})$")
SPEAKER_ID_RE = re.compile(r"^SPK\d{3}$")
# A speaker ID identifies a person, never a cohort. The dataset owner already
# has the ID PILOT-SPK-001 from the pilot recordings; the same person keeps
# that ID in the supplemental cohort (one identity per person). Core
# recordings use the SPK series only.
PILOT_SPEAKER_ID_RE = re.compile(r"^PILOT-SPK-\d{3}$")
SPEAKER_ID_RE_BY_COHORT: Dict[str, Tuple[re.Pattern, ...]] = {
    "core": (SPEAKER_ID_RE,),
    "supplemental": (SPEAKER_ID_RE, PILOT_SPEAKER_ID_RE),
}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
CHECKSUM_LINE_RE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")

ERROR = "error"
WARNING = "warning"


class Report:
    """Collects findings and renders them as text or JSON."""

    def __init__(self, dataset_root: str, mode: str, profile: str):
        self.dataset_root = dataset_root
        self.mode = mode
        self.profile = profile
        self.recordings = 0
        # cohort -> recording IDs, reported separately and never pooled
        self.cohorts: Dict[str, List[str]] = {cohort: [] for cohort in COHORTS}
        self.findings: List[Dict[str, Optional[str]]] = []

    def add(self, severity: str, code: str, message: str,
            recording_id: Optional[str] = None, path: Optional[str] = None) -> None:
        self.findings.append({
            "severity": severity,
            "code": code,
            "recording_id": recording_id,
            "path": path,
            "message": message,
        })

    def error(self, code: str, message: str, recording_id: Optional[str] = None,
              path: Optional[str] = None) -> None:
        self.add(ERROR, code, message, recording_id, path)

    def warning(self, code: str, message: str, recording_id: Optional[str] = None,
                path: Optional[str] = None) -> None:
        self.add(WARNING, code, message, recording_id, path)

    @property
    def errors(self) -> List[Dict[str, Optional[str]]]:
        return [f for f in self.findings if f["severity"] == ERROR]

    @property
    def warnings(self) -> List[Dict[str, Optional[str]]]:
        return [f for f in self.findings if f["severity"] == WARNING]

    @property
    def passed(self) -> bool:
        return not self.errors

    def codes(self, severity: Optional[str] = None) -> Set[str]:
        return {
            str(f["code"]) for f in self.findings
            if severity is None or f["severity"] == severity
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "validator_version": VALIDATOR_VERSION,
            "dataset_spec_version": DATASET_SPEC_VERSION,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dataset_root": self.dataset_root,
            "mode": self.mode,
            "profile": self.profile,
            "summary": {
                "recordings_in_manifest": self.recordings,
                "errors": len(self.errors),
                "warnings": len(self.warnings),
                "passed": self.passed,
                "benchmark_ready": self.passed and self.mode == "benchmark-ready",
            },
            # One section per cohort. Results must be reported per cohort and
            # are never pooled (dataset spec 1.1, section 1).
            "cohorts": {
                cohort: {"recordings": len(ids), "recording_ids": sorted(ids)}
                for cohort, ids in self.cohorts.items()
            },
            "findings": self.findings,
        }

    def to_text(self) -> str:
        lines = [
            "CaseSync ASR evaluation dataset validation",
            f"Dataset:   {self.dataset_root}",
            f"Validator: {VALIDATOR_VERSION} (dataset spec {DATASET_SPEC_VERSION})",
            f"Mode:      {self.mode}    Profile: {self.profile}",
            f"Recordings in manifest: {self.recordings}",
        ]
        for cohort, ids in self.cohorts.items():
            lines.append(f"  {cohort} cohort: {len(ids)}"
                         + (f" ({', '.join(sorted(ids))})" if ids else ""))
        lines.append("")
        for title, items in (("ERRORS", self.errors), ("WARNINGS", self.warnings)):
            lines.append(f"{title} ({len(items)})")
            for f in items:
                where = " ".join(x for x in (f["recording_id"], f["path"]) if x)
                where = f" {where}:" if where else ""
                lines.append(f"  [{f['code']}]{where} {f['message']}")
            lines.append("")
        if not self.passed:
            lines.append("RESULT: FAIL")
        elif self.mode == "benchmark-ready":
            lines.append("RESULT: PASS - dataset meets the benchmark-ready checks")
        else:
            lines.append(
                "RESULT: PASS (in-progress checks only; this is NOT a "
                "benchmark-readiness result)"
            )
        return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Cohorts, speakers and pilot recordings (shared with dataset_intake.py)
# --------------------------------------------------------------------------

def cohort_id_problem(cohort: str, recording_id: str) -> Optional[str]:
    """Why `recording_id` cannot belong to `cohort`, or None. The cohort is
    stated explicitly; the ID number only has to agree with it."""
    match = RECORDING_ID_RE.match(recording_id)
    if cohort not in COHORTS or not match:
        return None  # reported by the field checks
    number = int(match.group(2))
    if cohort == COHORT_CORE and not 1 <= number <= CORE_MAX_NUMBER:
        return f"core recording IDs are numbered 001 to {CORE_MAX_NUMBER:03d}"
    if cohort == COHORT_SUPPLEMENTAL and number < SUPPLEMENTAL_MIN_NUMBER:
        return (f"supplemental recording IDs start at {SUPPLEMENTAL_MIN_NUMBER:03d}; "
                f"001 to {CORE_MAX_NUMBER:03d} are reserved for the core cohort")
    return None


def speaker_id_allowed(cohort: str, speaker_id: str) -> bool:
    """True if `speaker_id` is a valid anonymous ID for a recording of `cohort`."""
    patterns = SPEAKER_ID_RE_BY_COHORT.get(cohort, (SPEAKER_ID_RE,))
    return any(p.match(speaker_id) for p in patterns)


class PilotRegistryError(Exception):
    """The pilot registry is missing or malformed (protection cannot be applied)."""


def load_pilot_registry(path: Path) -> Dict[str, str]:
    """SHA-256 -> pilot recording ID, for the original and standardized audio
    of every pilot recording. A missing or malformed registry raises
    PilotRegistryError: pilot protection is never silently switched off."""
    if path.is_symlink() or not path.is_file():
        raise PilotRegistryError(f"pilot registry not found: {path.name}")
    try:
        with path.open("rb") as handle:
            data = handle.read(MAX_MANIFEST_BYTES + 1)
        if len(data) > MAX_MANIFEST_BYTES:
            raise PilotRegistryError("pilot registry is too large")
        records = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""),
                                      strict=True))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise PilotRegistryError("pilot registry could not be read") from exc
    hashes: Dict[str, str] = {}
    for number, record in enumerate(records, start=2):
        if tuple(record) != PILOT_REGISTRY_FIELDS:
            raise PilotRegistryError("pilot registry columns differ from the documented ones")
        rid = (record["recording_id"] or "").strip()
        if (not RECORDING_ID_RE.match(rid) or record["dataset_role"].strip() != "pilot"
                or not PILOT_SPEAKER_ID_RE.match(record["speaker_id"].strip())):
            raise PilotRegistryError(f"pilot registry line {number} is not a valid pilot entry")
        for field in ("original_sha256", "standardized_sha256"):
            value = record[field].strip()
            if not value and field == "standardized_sha256":
                continue
            if not SHA256_RE.match(value):
                raise PilotRegistryError(f"pilot registry line {number}: invalid {field}")
            hashes[value] = rid
    if not hashes:
        raise PilotRegistryError("pilot registry lists no recordings")
    return hashes


# --------------------------------------------------------------------------
# Location safety
# --------------------------------------------------------------------------

def unsafe_root_reason(root: Path) -> Optional[str]:
    """Return why `root` must not be validated, or None if it is acceptable.

    Decided from path names and directory entries only; no file is opened.
    """
    if not root.is_dir():
        return "dataset directory does not exist or is not a directory"
    resolved = root.resolve()
    if any(part.lower() == "uploads" for part in resolved.parts):
        return ("refusing to run on an 'uploads' directory: stored complaint "
                "recordings must never be used as evaluation data")
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            return (f"dataset directory is inside a Git work tree ({candidate}); "
                    "the evaluation dataset must live outside any repository")
    try:
        Path(__file__).resolve().relative_to(resolved)
    except ValueError:
        pass
    else:
        return "dataset directory contains the CaseSync source tree"
    if (resolved / "casesync.db").exists():
        return "dataset directory contains an application database"
    return None


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _shown(name: Any) -> str:
    """A CSV column or JSON key name, echoed only if it is a plain identifier."""
    if isinstance(name, str) and SAFE_NAME_RE.match(name):
        return f"'{name}'"
    return "(name not shown)"


def _row_label(row: Dict[str, str]) -> str:
    """How a manifest row is referred to in findings: its ID if well-formed,
    otherwise its line number. Free text from the manifest is never echoed."""
    rid = row["recording_id"]
    return rid if RECORDING_ID_RE.match(rid) else f"(line {row['_line']})"


def filename_conforms(field: str, name: str, recording_id: str) -> bool:
    """True if a manifest filename follows the <recording_id> naming convention."""
    if not RECORDING_ID_RE.match(recording_id):
        return False
    if field == "original_filename":
        stem, ext = os.path.splitext(name)
        return stem == recording_id and ext.lower() in ORIGINAL_EXTENSIONS
    suffix = {
        "normalized_filename": ".wav",
        "reference_filename": ".txt",
        "entity_annotation_filename": ".entities.json",
    }[field]
    return name == recording_id + suffix


class _Context:
    def __init__(self, root: Path, report: Report, allow_in_progress: bool):
        self.root = root  # resolved
        self.report = report
        self.allow_in_progress = allow_in_progress
        self._hashes: Dict[Path, str] = {}

    def sha256(self, path: Path) -> str:
        if path not in self._hashes:
            self._hashes[path] = sha256_of(path)
        return self._hashes[path]

    def contained(self, path: Path) -> bool:
        """True if `path` lies under the dataset root and no component below
        the root is a symbolic link (so it cannot lead anywhere else)."""
        try:
            parts = path.relative_to(self.root).parts
        except ValueError:
            return False
        current = self.root
        for part in parts:
            if part in ("", ".", ".."):
                return False
            current = current / part
            if current.is_symlink():
                return False
        return True

    def read_limited(self, path: Path, limit: int, rel: str,
                     recording_id: Optional[str] = None) -> Optional[bytes]:
        """Read a small text file, never holding more than `limit` + 1 bytes."""
        with path.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit:
            self.report.error("FILE_TOO_LARGE",
                              f"file is larger than the {limit} byte limit for its type "
                              "and was not read", recording_id, rel)
            return None
        return data

    def relaxed(self, code: str, message: str, recording_id: Optional[str] = None,
                path: Optional[str] = None, relax: Optional[bool] = None) -> None:
        """Error in benchmark-ready mode; warning when in-progress relaxation applies."""
        relax = self.allow_in_progress if relax is None else relax
        self.report.add(WARNING if relax else ERROR, code, message, recording_id, path)

    def member(self, subdir: str, name: str, field: str,
               recording_id: Optional[str]) -> Optional[Path]:
        """Resolve a manifest filename inside a fixed dataset subdirectory.

        Manifest filenames are bare names. Anything that could address a file
        outside its designated directory is rejected before touching the disk.
        """
        if (not name or name in (".", "..") or name.startswith(".")
                or "/" in name or "\\" in name or "\x00" in name
                or os.path.isabs(name) or Path(name).name != name):
            self.report.error(
                "PATH_ESCAPES_ROOT",
                f"{field} must be a bare filename inside {subdir}/ "
                "(no directories, '..', absolute or hidden paths)",
                recording_id, None)
            return None
        if not filename_conforms(field, name, recording_id or ""):
            return None  # INVALID_FILENAME already reported; the name is not echoed
        candidate = self.root / subdir / name
        if not self.contained(candidate):
            self.report.error("PATH_SYMLINK",
                              f"{field} is, or is reached through, a symbolic link; "
                              "the file was not opened", recording_id, f"{subdir}/{name}")
            return None
        return candidate


# --------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------

def load_manifest(ctx: _Context) -> Optional[List[Dict[str, str]]]:
    report = ctx.report
    path = ctx.root / MANIFEST_NAME
    if not ctx.contained(path):
        report.error("PATH_SYMLINK", "manifest is a symbolic link; it was not opened",
                     path=MANIFEST_NAME)
        return None
    if not path.is_file():
        report.error("MANIFEST_MISSING", "manifest.csv not found in dataset root",
                     path=MANIFEST_NAME)
        return None
    raw = ctx.read_limited(path, MAX_MANIFEST_BYTES, MANIFEST_NAME)
    if raw is None:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        report.error("MANIFEST_MALFORMED", "manifest is not valid UTF-8", path=MANIFEST_NAME)
        return None

    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        table = [row for row in reader if any(cell.strip() for cell in row)]
    except csv.Error:
        report.error("MANIFEST_MALFORMED",
                     f"manifest is not valid CSV near line {reader.line_num}",
                     path=MANIFEST_NAME)
        return None
    if not table:
        report.error("MANIFEST_MALFORMED", "manifest is empty", path=MANIFEST_NAME)
        return None

    header = [cell.strip() for cell in table[0]]
    structural_ok = True
    for name in MANIFEST_FIELDS:
        if name not in header:
            report.error("MANIFEST_MISSING_FIELD", f"required column '{name}' is missing",
                         path=MANIFEST_NAME)
            structural_ok = False
    for name in header:
        if name not in MANIFEST_FIELDS:
            report.error("MANIFEST_UNEXPECTED_FIELD", f"unexpected column {_shown(name)}",
                         path=MANIFEST_NAME)
            structural_ok = False
    if len(set(header)) != len(header):
        report.error("MANIFEST_MALFORMED", "duplicate column names in header",
                     path=MANIFEST_NAME)
        structural_ok = False
    if structural_ok and tuple(header) != MANIFEST_FIELDS:
        report.error("MANIFEST_MALFORMED",
                     "columns are not in the order defined by the manifest schema",
                     path=MANIFEST_NAME)
    if not structural_ok:
        return None

    rows: List[Dict[str, str]] = []
    for number, cells in enumerate(table[1:], start=2):
        if len(cells) != len(header):
            report.error("MANIFEST_MALFORMED",
                         f"line {number}: expected {len(header)} cells, found {len(cells)}",
                         path=MANIFEST_NAME)
            continue
        row = {key: value.strip() for key, value in zip(header, cells)}
        row["_line"] = str(number)
        rows.append(row)
    if not rows:
        report.error("MANIFEST_MALFORMED", "manifest has a header but no recordings",
                     path=MANIFEST_NAME)
    return rows


def _positive_int(value: str) -> Optional[int]:
    return int(value) if re.fullmatch(r"[1-9]\d{0,6}", value) else None


def check_row_fields(ctx: _Context, row: Dict[str, str]) -> None:
    """Field-level checks that need no file access."""
    report = ctx.report
    rid = _row_label(row)

    for name in MANIFEST_FIELDS:
        if not row[name]:
            report.error("MANIFEST_EMPTY_FIELD", f"required field '{name}' is empty", rid)

    id_match = RECORDING_ID_RE.match(row["recording_id"])
    if row["recording_id"] and not id_match:
        report.error("INVALID_RECORDING_ID",
                     "recording_id must look like CS-HI-001, CS-EN-001 or CS-HG-001", rid)

    language = row["language"]
    if language and language not in LANGUAGES:
        report.error("INVALID_LANGUAGE",
                     f"language must be one of {', '.join(LANGUAGES)}", rid)
    elif language and id_match and id_match.group(1) != LANGUAGES[language]:
        report.error("INVALID_LANGUAGE",
                     "language does not match the language code in recording_id", rid)

    cohort = row["cohort"]
    if cohort and cohort not in COHORTS:
        report.error("INVALID_COHORT", f"cohort must be one of {', '.join(COHORTS)}", rid)
    elif cohort and id_match:
        problem = cohort_id_problem(cohort, row["recording_id"])
        if problem:
            report.error("INVALID_COHORT", problem, rid)

    if row["speaker_id"] and not speaker_id_allowed(cohort, row["speaker_id"]):
        report.error("INVALID_SPEAKER_ID",
                     "speaker_id must be an anonymous ID such as SPK001"
                     + (" (or the existing PILOT-SPK-NNN ID of the same person)"
                        if cohort == COHORT_SUPPLEMENTAL else ""), rid)
    if row["scenario"] and row["scenario"] not in SCENARIOS:
        report.error("INVALID_SCENARIO", f"scenario must be one of {', '.join(SCENARIOS)}", rid)
    elif row["scenario"] and cohort in COHORTS and \
            row["scenario"] not in SCENARIOS_BY_COHORT[cohort]:
        report.error("INVALID_SCENARIO",
                     f"scenario is not a {cohort} scenario "
                     f"({', '.join(SCENARIOS_BY_COHORT[cohort])})", rid)
    if row["noise_condition"] and row["noise_condition"] not in NOISE_CONDITIONS:
        report.error("INVALID_NOISE_CONDITION",
                     f"noise_condition must be one of {', '.join(NOISE_CONDITIONS)}", rid)

    duration = row["duration_seconds"]
    if duration and not (DURATION_RE.match(duration) and float(duration) > 0):
        report.error("INVALID_DURATION",
                     "duration_seconds must be a positive plain decimal such as 62.4", rid)
    if row["sample_rate"] and _positive_int(row["sample_rate"]) is None:
        report.error("INVALID_SAMPLE_RATE",
                     "sample_rate must be the original recording's rate in Hz", rid)
    if row["channels"] and _positive_int(row["channels"]) is None:
        report.error("INVALID_CHANNELS",
                     "channels must be the original recording's channel count", rid)

    for name in ("original_sha256", "normalized_sha256"):
        if row[name] and not SHA256_RE.match(row[name]):
            report.error("INVALID_CHECKSUM_FORMAT",
                         f"{name} must be 64 lowercase hexadecimal characters", rid)

    # Naming convention: every file of a recording is named after its ID.
    if id_match:
        expected = {
            "normalized_filename": f"{row['recording_id']}.wav",
            "reference_filename": f"{row['recording_id']}.txt",
            "entity_annotation_filename": f"{row['recording_id']}.entities.json",
        }
        for name, value in expected.items():
            if row[name] and not filename_conforms(name, row[name], row["recording_id"]):
                report.error("INVALID_FILENAME", f"{name} must be '{value}'", rid)
        original = row["original_filename"]
        if original and "/" not in original and "\\" not in original:
            if not filename_conforms("original_filename", original, row["recording_id"]):
                report.error(
                    "INVALID_FILENAME",
                    "original_filename must be '<recording_id>.<ext>' with a "
                    f"supported audio extension ({', '.join(ORIGINAL_EXTENSIONS)})", rid)

    status = row["annotation_status"]
    if status and status not in ANNOTATION_STATUSES:
        report.error("INVALID_ANNOTATION_STATUS",
                     f"annotation_status must be one of {', '.join(ANNOTATION_STATUSES)}", rid)
    elif status and status != "frozen":
        ctx.relaxed("ANNOTATION_NOT_FROZEN",
                    f"annotation_status is '{status}'; references must be frozen "
                    "before benchmark execution", rid)

    # Consent is never relaxed: no audio may sit in the dataset without it.
    consent = row["consent_status"]
    if consent and consent not in CONSENT_STATUSES:
        report.error("INVALID_CONSENT_STATUS",
                     f"consent_status must be one of {', '.join(CONSENT_STATUSES)}", rid)
    elif consent == "withdrawn":
        report.error("CONSENT_MISSING",
                     "consent was withdrawn: delete this recording and all of its "
                     "derivatives, then remove the manifest row", rid)
    elif consent not in CONSENT_ACCEPTED:
        report.error("CONSENT_MISSING",
                     "no documented consent for recording, transcription, local "
                     "storage and local ASR benchmarking", rid)


def check_uniqueness(ctx: _Context, rows: Sequence[Dict[str, str]]) -> None:
    def duplicates(field: str) -> Dict[str, List[str]]:
        seen: Dict[str, List[str]] = {}
        for row in rows:
            if row[field]:
                seen.setdefault(row[field].lower(), []).append(_row_label(row))
        return {value: ids for value, ids in seen.items() if len(ids) > 1}

    # Values are never echoed: a malformed cell can hold arbitrary text.
    for value, ids in duplicates("recording_id").items():
        if RECORDING_ID_RE.match(value.upper()):
            ctx.report.error("DUPLICATE_RECORDING_ID",
                             f"recording_id appears {len(ids)} times", value.upper())
        else:
            ctx.report.error("DUPLICATE_RECORDING_ID",
                             f"the same invalid recording_id appears on {', '.join(ids)}")
    for field in ("original_filename", "normalized_filename",
                  "reference_filename", "entity_annotation_filename"):
        for _value, ids in duplicates(field).items():
            ctx.report.error("DUPLICATE_FILENAME",
                             f"the same {field} is used by {', '.join(sorted(ids))}")
    for field in ("original_sha256", "normalized_sha256"):
        for _value, ids in duplicates(field).items():
            ctx.report.error("DUPLICATE_RECORDING",
                             f"identical audio ({field}) listed for {', '.join(sorted(ids))}")


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------

def check_audio(ctx: _Context, row: Dict[str, str]) -> None:
    report = ctx.report
    rid = row["recording_id"]

    original = ctx.member(DIR_ORIGINAL, row["original_filename"], "original_filename", rid)
    if original is not None:
        rel = f"{DIR_ORIGINAL}/{original.name}"
        if not original.is_file():
            report.error("AUDIO_MISSING", "original recording not found", rid, rel)
        else:
            if SHA256_RE.match(row["original_sha256"]) and \
                    ctx.sha256(original) != row["original_sha256"]:
                report.error("CHECKSUM_MISMATCH",
                             "original_sha256 does not match the file", rid, rel)
            if original.suffix.lower() == ".wav":
                _check_original_wav_header(ctx, row, original, rel)

    normalized = ctx.member(DIR_NORMALIZED, row["normalized_filename"],
                            "normalized_filename", rid)
    if normalized is None:
        return
    rel = f"{DIR_NORMALIZED}/{normalized.name}"
    if not normalized.is_file():
        report.error("AUDIO_MISSING", "standardized WAV not found", rid, rel)
        return
    if SHA256_RE.match(row["normalized_sha256"]) and \
            ctx.sha256(normalized) != row["normalized_sha256"]:
        report.error("CHECKSUM_MISMATCH", "normalized_sha256 does not match the file", rid, rel)

    try:
        with wave.open(str(normalized), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            frames = handle.getnframes()
            compression = handle.getcomptype()
    except Exception:  # noqa: BLE001 - any parser failure means "not a valid WAV"
        report.error("WAV_INVALID_FORMAT",
                     "not a readable PCM WAV file (expected PCM signed 16-bit, "
                     "16000 Hz, mono)", rid, rel)
        return

    problems = []
    if compression != "NONE":
        problems.append(f"compression {compression}")
    if width != WAV_SAMPLE_WIDTH_BYTES:
        problems.append(f"{width * 8}-bit samples (expected 16-bit)")
    if rate != WAV_SAMPLE_RATE:
        problems.append(f"{rate} Hz (expected {WAV_SAMPLE_RATE} Hz)")
    if channels != WAV_CHANNELS:
        problems.append(f"{channels} channels (expected mono)")
    if frames <= 0:
        problems.append("no audio frames")
    # The frame count comes from the header. Never trust it beyond the bytes
    # actually present, or a truncated file would pass the duration check.
    elif frames * width * channels > normalized.stat().st_size:
        problems.append("a header that declares more audio than the file contains")
    if problems:
        report.error("WAV_INVALID_FORMAT", "standardized WAV has " + "; ".join(problems),
                     rid, rel)
        return

    actual = frames / float(rate)
    try:
        declared = float(row["duration_seconds"])
    except ValueError:
        return
    if abs(actual - declared) > DURATION_TOLERANCE_SECONDS:
        report.error("DURATION_MISMATCH",
                     f"duration_seconds is {declared:g} but the standardized WAV "
                     f"lasts {actual:.2f} s", rid, rel)
    if row["cohort"] == COHORT_SUPPLEMENTAL and actual > SUPPLEMENTAL_MAX_DURATION:
        report.error("DURATION_EXCEEDS_MAXIMUM",
                     f"duration {actual:.1f} s is above the {SUPPLEMENTAL_MAX_DURATION:g} s "
                     "hard maximum for supplemental recordings", rid, rel)
    low, high = TARGET_DURATION_RANGE
    if not low <= actual <= high:
        report.warning("DURATION_OUT_OF_TARGET",
                       f"duration {actual:.1f} s is outside the {low:g}-{high:g} s target",
                       rid, rel)


def _check_original_wav_header(ctx: _Context, row: Dict[str, str],
                               path: Path, rel: str) -> None:
    """When the original is itself a PCM WAV, cross-check the manifest metadata."""
    try:
        with wave.open(str(path), "rb") as handle:
            rate, channels = handle.getframerate(), handle.getnchannels()
    except Exception:  # noqa: BLE001
        return  # non-PCM WAV variants are legitimate originals; nothing to compare
    rid = row["recording_id"]
    if _positive_int(row["sample_rate"]) not in (None, rate):
        ctx.report.error("ORIGINAL_METADATA_MISMATCH",
                         f"sample_rate is {row['sample_rate']} but the original is {rate} Hz",
                         rid, rel)
    if _positive_int(row["channels"]) not in (None, channels):
        ctx.report.error("ORIGINAL_METADATA_MISMATCH",
                         f"channels is {row['channels']} but the original has {channels}",
                         rid, rel)


# --------------------------------------------------------------------------
# Reference transcripts and entity annotations
# --------------------------------------------------------------------------

def _has_devanagari(text: str) -> bool:
    return any("ऀ" <= ch <= "ॿ" for ch in text)


def _has_latin(text: str) -> bool:
    return any(ch.isascii() and ch.isalpha() for ch in text)


def load_transcript(ctx: _Context, row: Dict[str, str]) -> Tuple[Optional[Path], Optional[str]]:
    """Return (path, canonical text). Canonical text is the UTF-8 file content
    without its single trailing newline; entity offsets index into it."""
    report = ctx.report
    rid = row["recording_id"]
    status = row["annotation_status"]
    path = ctx.member(DIR_TRANSCRIPTS, row["reference_filename"], "reference_filename", rid)
    if path is None:
        return None, None
    rel = f"{DIR_TRANSCRIPTS}/{path.name}"
    if not path.is_file():
        ctx.relaxed("TRANSCRIPT_MISSING", "reference transcript not found", rid, rel,
                    relax=ctx.allow_in_progress and status == "pending")
        return None, None

    raw = ctx.read_limited(path, MAX_TRANSCRIPT_BYTES, rel, rid)
    if raw is None:
        return path, None
    if raw.startswith(b"\xef\xbb\xbf"):
        report.error("TRANSCRIPT_INVALID", "transcript starts with a byte-order mark", rid, rel)
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        report.error("TRANSCRIPT_INVALID", "transcript is not valid UTF-8", rid, rel)
        return path, None
    if text.endswith("\n"):
        text = text[:-1]

    if not text.strip():
        report.error("TRANSCRIPT_INVALID", "transcript is empty", rid, rel)
        return path, None
    if "\n" in text or "\r" in text:
        report.error("TRANSCRIPT_INVALID",
                     "transcript must be a single line (one trailing newline allowed, "
                     "no carriage returns)", rid, rel)
    if text != text.strip():
        report.error("TRANSCRIPT_INVALID", "transcript has leading or trailing whitespace",
                     rid, rel)
    if any(unicodedata.category(ch) == "Cc" and ch not in "\n\r" for ch in text):
        report.error("TRANSCRIPT_INVALID", "transcript contains control characters or tabs",
                     rid, rel)
    if unicodedata.normalize("NFC", text) != text:
        report.error("TRANSCRIPT_INVALID", "transcript is not in Unicode NFC form", rid, rel)

    language = row["language"]
    devanagari, latin = _has_devanagari(text), _has_latin(text)
    if language == "hi" and not devanagari:
        report.error("TRANSCRIPT_SCRIPT", "Hindi reference contains no Devanagari text",
                     rid, rel)
    elif language == "en":
        if not latin:
            report.error("TRANSCRIPT_SCRIPT", "English reference contains no Latin text",
                         rid, rel)
        if devanagari:
            report.warning("TRANSCRIPT_SCRIPT", "English reference contains Devanagari text",
                           rid, rel)
    elif language == "hg" and not (devanagari and latin):
        report.error("TRANSCRIPT_SCRIPT",
                     "Hinglish reference must contain both Devanagari (Hindi words) "
                     "and Latin (English words) text", rid, rel)
    # Unicode format characters (ZWJ, ZWNJ, ...) are invisible but are kept by
    # primary scoring, so they are surfaced here. They are never removed.
    format_chars = sorted({ord(ch) for ch in text if unicodedata.category(ch) == "Cf"})
    if format_chars:
        report.warning("TRANSCRIPT_FORMAT_CHARS",
                       "transcript contains invisible Unicode format characters ("
                       + ", ".join(f"U+{cp:04X}" for cp in format_chars)
                       + "); primary scoring preserves them, so confirm each is "
                       "required by the spelling", rid, rel)
    if any(ch.isdigit() for ch in text):
        report.warning("TRANSCRIPT_DIGITS",
                       "transcript contains digits; numbers should be written as the "
                       "words that were spoken", rid, rel)
    return path, text


def check_entities(ctx: _Context, row: Dict[str, str],
                   transcript_path: Optional[Path], transcript: Optional[str]) -> None:
    report = ctx.report
    rid = row["recording_id"]
    path = ctx.member(DIR_ENTITIES, row["entity_annotation_filename"],
                      "entity_annotation_filename", rid)
    if path is None:
        return
    rel = f"{DIR_ENTITIES}/{path.name}"
    if not path.is_file():
        ctx.relaxed("ENTITY_FILE_MISSING", "entity annotation file not found", rid, rel,
                    relax=ctx.allow_in_progress and row["annotation_status"] != "frozen")
        return
    raw = ctx.read_limited(path, MAX_ENTITY_FILE_BYTES, rel, rid)
    if raw is None:
        return
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        report.error("ENTITY_JSON_MALFORMED", "entity annotation file is not valid UTF-8 JSON",
                     rid, rel)
        return

    def schema_error(message: str) -> None:
        report.error("ENTITY_SCHEMA", message, rid, rel)

    if not isinstance(data, dict):
        schema_error("top level must be a JSON object")
        return
    for key in ENTITY_FILE_FIELDS:
        if key not in data:
            schema_error(f"missing top-level field '{key}'")
    for key in data:
        if key not in ENTITY_FILE_FIELDS:
            schema_error(f"unexpected top-level field {_shown(key)}")
    if "schema_version" in data and data["schema_version"] != ENTITY_SCHEMA_VERSION:
        schema_error(f"schema_version must be \"{ENTITY_SCHEMA_VERSION}\"")
    if "recording_id" in data and data["recording_id"] != rid:
        schema_error("recording_id does not match the manifest row")

    declared_hash = data.get("transcript_sha256")
    if "transcript_sha256" in data:
        if not isinstance(declared_hash, str) or not SHA256_RE.match(declared_hash):
            schema_error("transcript_sha256 must be 64 lowercase hexadecimal characters")
        elif transcript_path is not None and ctx.sha256(transcript_path) != declared_hash:
            report.error("ENTITY_TRANSCRIPT_MISMATCH",
                         "transcript_sha256 does not match the reference transcript: the "
                         "transcript changed after the entities were annotated", rid, rel)

    entities = data.get("entities")
    if not isinstance(entities, list):
        if "entities" in data:
            schema_error("'entities' must be an array")
        return
    if not entities:
        report.warning("ENTITY_NONE", "no entities annotated for this recording", rid, rel)

    id_pattern = re.compile(rf"^{re.escape(rid)}-E\d{{3}}$")
    seen_ids: Set[str] = set()
    seen_spans: Set[Tuple[Any, Any, Any]] = set()
    for index, entity in enumerate(entities):
        label = f"entities[{index}]"
        if not isinstance(entity, dict):
            schema_error(f"{label} must be an object")
            continue
        missing = [key for key in ENTITY_FIELDS if key not in entity]
        extra = [key for key in entity if key not in ENTITY_FIELDS]
        if missing:
            schema_error(f"{label} is missing: {', '.join(missing)}")
        if extra:
            schema_error(f"{label} has unexpected fields: "
                         + ", ".join(sorted(_shown(key) for key in extra)))
        if missing:
            continue

        entity_id = entity["entity_id"]
        if not isinstance(entity_id, str) or not id_pattern.match(entity_id):
            schema_error(f"{label}.entity_id must look like {rid}-E001")
        elif entity_id in seen_ids:
            report.error("ENTITY_DUPLICATE_ID", f"entity_id {entity_id} is repeated", rid, rel)
        else:
            seen_ids.add(entity_id)
            label = entity_id
        if entity["recording_id"] != rid:
            schema_error(f"{label}.recording_id does not match the manifest row")
        category = entity["category"]
        if category not in ENTITY_CATEGORIES:
            schema_error(f"{label}.category must be one of {', '.join(ENTITY_CATEGORIES)}")
        exact_text = entity["exact_text"]
        if not isinstance(exact_text, str) or not exact_text:
            schema_error(f"{label}.exact_text must be a non-empty string")
        normalized_value = entity["normalized_value"]
        if normalized_value is not None and (
                not isinstance(normalized_value, str) or not normalized_value.strip()):
            schema_error(f"{label}.normalized_value must be a non-empty string or null")
        if not isinstance(entity["annotation_notes"], str):
            schema_error(f"{label}.annotation_notes must be a string (may be empty)")

        start, end = entity["start_offset"], entity["end_offset"]
        offsets_are_ints = all(
            isinstance(v, int) and not isinstance(v, bool) for v in (start, end))
        if not offsets_are_ints:
            schema_error(f"{label}: start_offset and end_offset must be integers")
            continue
        if (category, start, end) in seen_spans:
            report.error("ENTITY_DUPLICATE_SPAN",
                         f"{label} repeats an existing {category} span", rid, rel)
        seen_spans.add((category, start, end))
        if start < 0 or end <= start:
            report.error("ENTITY_OFFSET",
                         f"{label}: offsets must satisfy 0 <= start_offset < end_offset",
                         rid, rel)
            continue
        if transcript is None:
            continue
        if end > len(transcript):
            report.error("ENTITY_OFFSET",
                         f"{label}: end_offset {end} is beyond the transcript length "
                         f"{len(transcript)}", rid, rel)
        elif isinstance(exact_text, str) and transcript[start:end] != exact_text:
            report.error("ENTITY_TEXT_MISMATCH",
                         f"{label}: exact_text differs from the transcript at "
                         f"[{start}:{end}]", rid, rel)

        if category == "PHONE_NUMBER":
            _check_phone_placeholder(report, normalized_value, label, rid, rel)


def _check_phone_placeholder(report: Report, normalized_value: Any, label: str,
                             rid: str, rel: str) -> None:
    """Phone numbers must use the documented non-dialable placeholder form
    (annotation_guidelines.md, section 7). The value itself is never echoed."""
    if not isinstance(normalized_value, str):
        report.warning("ENTITY_PHONE_NOT_PLACEHOLDER",
                       f"{label}: PHONE_NUMBER has no normalized_value, so it cannot be "
                       "confirmed as the documented placeholder (000 + seven digits)",
                       rid, rel)
        return
    digits = re.sub(r"\D", "", normalized_value)
    if PHONE_PLACEHOLDER_RE.match(digits):
        return
    national = digits
    if len(national) == 12 and national.startswith("91"):
        national = national[2:]
    elif len(national) == 11 and national.startswith("0"):
        national = national[1:]
    if len(national) == 10 and national[0] in "6789":
        report.warning("ENTITY_PHONE_PLAUSIBLE",
                       f"{label}: value has the shape of an Indian mobile number and "
                       "could belong to a real person; replace it with the documented "
                       "placeholder (000 + seven digits) and re-record if it was spoken",
                       rid, rel)
    else:
        report.warning("ENTITY_PHONE_NOT_PLACEHOLDER",
                       f"{label}: value is not in the documented non-dialable "
                       "placeholder form (000 + seven digits)", rid, rel)


# --------------------------------------------------------------------------
# Corpus-level checks
# --------------------------------------------------------------------------

def check_composition(ctx: _Context, rows: Sequence[Dict[str, str]], profile: str) -> str:
    """Check the CORE cohort against the full (24) or fallback (12) design.

    Only rows whose cohort is 'core' are counted: supplemental recordings never
    change the core counts, noise balance or speaker design."""
    rows = [row for row in rows if row["cohort"] == COHORT_CORE]
    if profile == "auto":
        if len(rows) == 3 * PROFILES["full"]["per_language"]:
            profile = "full"
        elif len(rows) == 3 * PROFILES["fallback"]["per_language"]:
            profile = "fallback"
        else:
            ctx.relaxed("CORPUS_COMPOSITION",
                        f"manifest lists {len(rows)} core recordings; the core design "
                        "requires 24 (8 per language) or the 12-recording fallback "
                        "(4 per language)")
            return "auto"
    design = PROFILES[profile]
    listed = {row["recording_id"] for row in rows}

    for language, infix in LANGUAGES.items():
        in_language = [row for row in rows if row["language"] == language]
        expected_ids = [f"CS-{infix}-{n:03d}" for n in range(1, design["per_language"] + 1)]
        missing = [rid for rid in expected_ids if rid not in listed]
        if missing:
            ctx.relaxed("MISSING_RECORDING",
                        f"{profile} design expects {design['per_language']} '{language}' "
                        f"recordings; missing {', '.join(missing)}")
        if len(in_language) > design["per_language"]:
            ctx.relaxed("CORPUS_COMPOSITION",
                        f"{len(in_language)} '{language}' recordings listed; "
                        f"{profile} design expects {design['per_language']}")
        for noise in NOISE_CONDITIONS:
            count = sum(1 for row in in_language if row["noise_condition"] == noise)
            if count != design["per_noise"]:
                ctx.relaxed("CORPUS_COMPOSITION",
                            f"'{language}' has {count} '{noise}' recordings; "
                            f"{profile} design expects {design['per_noise']}")
        scenarios = [row["scenario"] for row in in_language]
        if len(set(scenarios)) != len(scenarios):
            ctx.report.warning("CORPUS_SCENARIO_REPEAT",
                               f"a scenario is used more than once for '{language}'")

    by_speaker: Dict[str, List[str]] = {}
    for row in rows:
        by_speaker.setdefault(row["speaker_id"], []).append(row["language"])
    balanced = all(sorted(langs) == sorted(LANGUAGES) for langs in by_speaker.values())
    if len(by_speaker) != design["speakers"] or not balanced:
        ctx.report.warning(
            "CORPUS_SPEAKER_DESIGN",
            f"preferred design is {design['speakers']} speakers, each contributing one "
            f"recording per language; found {len(by_speaker)} speakers"
            + ("" if balanced else " with uneven language coverage"))
    return profile


def check_supplemental(ctx: _Context, rows: Sequence[Dict[str, str]]) -> None:
    """Supplemental cohort: open-ended, no count or balance target, but each
    supplemental scenario is used at most once per language."""
    seen: Dict[Tuple[str, str], List[str]] = {}
    for row in rows:
        if row["cohort"] == COHORT_SUPPLEMENTAL and row["scenario"] in SUPPLEMENTAL_SCENARIOS:
            seen.setdefault((row["language"], row["scenario"]), []).append(_row_label(row))
    for (language, scenario), ids in sorted(seen.items()):
        if len(ids) > 1:
            ctx.report.error("SUPPLEMENTAL_SCENARIO_REPEAT",
                             f"supplemental scenario '{scenario}' is used more than once "
                             f"for '{language}' ({', '.join(sorted(ids))})")


def check_pilot_audio(ctx: _Context, rows: Sequence[Dict[str, str]],
                      registry: Optional[Path]) -> None:
    """No manifest row may carry the audio of a pilot recording, whatever its ID."""
    try:
        pilot = load_pilot_registry(registry or DEFAULT_PILOT_REGISTRY)
    except PilotRegistryError as exc:
        ctx.report.error("PILOT_REGISTRY_INVALID",
                         f"{exc}; pilot recordings cannot be excluded without it")
        return
    for row in rows:
        for field in ("original_sha256", "normalized_sha256"):
            if row[field] in pilot:
                ctx.report.error(
                    "PILOT_RECORDING",
                    f"{field} is the audio of pilot recording {pilot[row[field]]}; pilot "
                    "recordings are never formal dataset recordings", _row_label(row))
                break


def expected_files(rows: Sequence[Dict[str, str]]) -> Set[str]:
    """Relative paths of every file the manifest refers to (bare names only)."""
    expected: Set[str] = set()
    for row in rows:
        for subdir, field in ((DIR_ORIGINAL, "original_filename"),
                              (DIR_NORMALIZED, "normalized_filename"),
                              (DIR_TRANSCRIPTS, "reference_filename"),
                              (DIR_ENTITIES, "entity_annotation_filename")):
            name = row[field]
            if filename_conforms(field, name, row["recording_id"]):
                expected.add(f"{subdir}/{name}")
    return expected


def check_checksum_file(ctx: _Context, expected: Set[str]) -> None:
    """checksums/SHA256SUMS is the freeze record for audio and references."""
    report = ctx.report
    path = ctx.root / CHECKSUM_FILE
    if not ctx.contained(path):
        report.error("PATH_SYMLINK",
                     "checksum file is, or is reached through, a symbolic link; "
                     "it was not opened", path=CHECKSUM_FILE)
        return
    if not path.is_file():
        ctx.relaxed("CHECKSUM_FILE_MISSING",
                    "checksums/SHA256SUMS not found; it is required once references are frozen",
                    path=CHECKSUM_FILE)
        return
    raw = ctx.read_limited(path, MAX_CHECKSUM_FILE_BYTES, CHECKSUM_FILE)
    if raw is None:
        return
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        report.error("CHECKSUM_FILE_MALFORMED", "checksum file is not valid UTF-8",
                     path=CHECKSUM_FILE)
        return

    listed: Set[str] = set()
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        match = CHECKSUM_LINE_RE.match(line)
        if not match:
            report.error("CHECKSUM_FILE_MALFORMED",
                         f"line {number} is not in 'sha256  relative/path' format",
                         path=CHECKSUM_FILE)
            continue
        digest, rel = match.group(1), match.group(2).strip()
        if rel.startswith("./"):
            rel = rel[2:]
        if rel not in expected:
            report.error("CHECKSUM_FILE_UNEXPECTED_ENTRY",
                         f"line {number} lists a file the manifest does not reference",
                         path=CHECKSUM_FILE)
            continue
        listed.add(rel)
        target = ctx.root / rel
        if ctx.contained(target) and target.is_file() and ctx.sha256(target) != digest:
            report.error("CHECKSUM_MISMATCH",
                         "file differs from its frozen checksum in checksums/SHA256SUMS",
                         path=rel)
    for rel in sorted(expected - listed):
        ctx.relaxed("CHECKSUM_FILE_INCOMPLETE",
                    "file is not covered by checksums/SHA256SUMS", path=rel)


def check_unexpected_files(ctx: _Context, expected: Set[str], recording_ids: Set[str]) -> None:
    """Flag anything the manifest does not account for. Names only; nothing is opened."""
    report = ctx.report
    allowed = expected | {MANIFEST_NAME, CHECKSUM_FILE, *OPTIONAL_DOCS}
    def unreadable(exc: OSError) -> None:
        report.error("IO_ERROR", f"directory could not be listed ({exc.strerror})",
                     path=_relative(ctx.root, exc.filename))

    for dirpath, dirnames, filenames in os.walk(ctx.root, followlinks=False,
                                                onerror=unreadable):
        current = Path(dirpath)
        rel_dir = current.relative_to(ctx.root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        for name in list(dirnames):
            if (current / name).is_symlink():
                report.error("PATH_SYMLINK", "symbolic links are not allowed in the dataset",
                             path=f"{rel_dir}/{name}".lstrip("/"))
                dirnames.remove(name)
        if rel_dir == "" and DIR_RESULTS in dirnames:
            dirnames.remove(DIR_RESULTS)  # benchmark outputs are not validated here
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}".lstrip("/")
            if (current / name).is_symlink():
                report.error("PATH_SYMLINK", "symbolic links are not allowed in the dataset",
                             path=rel)
            elif rel in allowed or name in IGNORED_FILENAMES:
                continue
            elif rel_dir == DIR_ADJUDICATION:
                if not any(name.startswith(rid + ".") for rid in recording_ids):
                    report.warning("UNEXPECTED_FILE",
                                   "adjudication record is not named after a recording "
                                   "in the manifest", path=rel)
            else:
                report.error("UNEXPECTED_FILE",
                             "file is not referenced by the manifest or the dataset layout",
                             path=rel)
    for rel in OPTIONAL_DOCS:
        if not (ctx.root / rel).is_file():
            report.warning("DOC_MISSING", "expected dataset document is missing", path=rel)


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------

def validate_dataset(dataset_dir: os.PathLike, profile: str = "auto",
                     allow_in_progress: bool = False,
                     pilot_registry: Optional[os.PathLike] = None) -> Report:
    """Validate a dataset directory and return the report.

    `pilot_registry` defaults to pilot_recordings.csv next to this file."""
    if profile not in ("auto", *PROFILES):
        raise ValueError(f"unknown profile: {profile}")
    root = Path(dataset_dir)
    mode = "in-progress" if allow_in_progress else "benchmark-ready"
    report = Report(str(root), mode, profile)

    reason = unsafe_root_reason(root)
    if reason:
        report.error("ROOT_UNSAFE", reason)
        return report
    root = root.resolve()
    report.dataset_root = str(root)
    ctx = _Context(root, report, allow_in_progress)
    try:
        _run_checks(ctx, profile, Path(pilot_registry) if pilot_registry else None)
    except OSError as exc:
        # Unreadable or vanished file: report it instead of crashing mid-run.
        report.error("IO_ERROR",
                     f"validation stopped: a file could not be read ({exc.strerror})",
                     path=_relative(root, exc.filename))
    return report


def _relative(root: Path, filename: Any) -> Optional[str]:
    if not filename:
        return None
    try:
        return Path(os.fsdecode(filename)).relative_to(root).as_posix()
    except ValueError:
        return None


def _run_checks(ctx: _Context, profile: str, pilot_registry: Optional[Path]) -> None:
    report = ctx.report
    rows = load_manifest(ctx)
    if rows is None:
        return
    report.recordings = len(rows)
    for row in rows:
        if row["cohort"] in report.cohorts and RECORDING_ID_RE.match(row["recording_id"]):
            report.cohorts[row["cohort"]].append(row["recording_id"])

    for row in rows:
        check_row_fields(ctx, row)
    check_uniqueness(ctx, rows)
    check_supplemental(ctx, rows)
    check_pilot_audio(ctx, rows, pilot_registry)

    seen: Set[str] = set()
    for row in rows:
        rid = row["recording_id"]
        if not RECORDING_ID_RE.match(rid) or rid in seen:
            continue  # already reported; file checks need a usable, unique ID
        seen.add(rid)
        check_audio(ctx, row)
        transcript_path, transcript = load_transcript(ctx, row)
        check_entities(ctx, row, transcript_path, transcript)

    if rows:
        report.profile = check_composition(ctx, rows, profile)
    expected = expected_files(rows)
    check_checksum_file(ctx, expected)
    check_unexpected_files(ctx, expected, seen)


def report_path_problem(report_path: Path, dataset_dir: Path) -> Optional[str]:
    """Why --json-report must not be written to `report_path`, or None.

    The validator is read-only with respect to the dataset: a report may be
    written outside the dataset, or under its results/ directory, and never
    over a manifest, audio, reference, annotation or checksum file.
    """
    try:
        root = dataset_dir.resolve()
        target = report_path.resolve()
    except OSError:
        return "report path could not be resolved"
    if target.is_dir():
        return "report path is a directory"
    try:
        parts = target.relative_to(root).parts
    except ValueError:
        return None
    if len(parts) >= 2 and parts[0] == DIR_RESULTS:
        return None
    return ("refusing to write the report inside the dataset; choose a path "
            f"outside it or under {DIR_RESULTS}/")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate a CaseSync ASR evaluation dataset directory.")
    parser.add_argument(
        "dataset_dir", nargs="?",
        help=f"dataset root (defaults to the {ENV_VAR} environment variable)")
    parser.add_argument(
        "--profile", choices=("auto", "full", "fallback"), default="auto",
        help="corpus design to check: full (24), fallback (12) or auto-detect")
    parser.add_argument(
        "--allow-in-progress", action="store_true",
        help="preparation mode: unfrozen annotations, an incomplete corpus and a "
             "missing checksum file become warnings. Consent is never relaxed.")
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="report format printed to stdout")
    parser.add_argument("--json-report", metavar="FILE",
                        help="also write the JSON report to FILE")
    parser.add_argument(
        "--pilot-registry", metavar="CSV", default=str(DEFAULT_PILOT_REGISTRY),
        help="pilot recording registry (default: the one next to this script)")
    args = parser.parse_args(argv)

    dataset_dir = args.dataset_dir or os.environ.get(ENV_VAR)
    if not dataset_dir:
        parser.print_usage(sys.stderr)
        print(f"error: pass the dataset directory or set {ENV_VAR}", file=sys.stderr)
        return 2

    if args.json_report:
        problem = report_path_problem(Path(args.json_report), Path(dataset_dir))
        if problem:
            print(f"error: {problem}", file=sys.stderr)
            return 2

    report = validate_dataset(dataset_dir, args.profile, args.allow_in_progress,
                              args.pilot_registry)
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"
    if args.json_report:
        Path(args.json_report).write_text(payload, encoding="utf-8")
    sys.stdout.write(payload if args.format == "json" else report.to_text())

    if "ROOT_UNSAFE" in report.codes():
        return 2
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
