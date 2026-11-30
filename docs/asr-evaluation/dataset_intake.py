#!/usr/bin/env python3
"""
CaseSync ASR evaluation dataset intake.

Checks new recordings in <dataset>/incoming/ and then does exactly one of:

  Formal acceptance (documented consent, explicit recording IDs):
      incoming/<recording_id>.<ext>
        -> audio/original/<recording_id>.<ext>    byte-identical copy
        -> audio/normalized/<recording_id>.wav    WAV, PCM16, 16 kHz, mono
        -> manifest.csv                           one new row

  Pilot staging (consent still pending):
      incoming/<recording_id>.<ext>
        -> <staging>/original/<recording_id>.<ext>
        -> <staging>/normalized/<recording_id>.wav
      The staging directory is outside the dataset. Nothing is written to
      audio/ or manifest.csv, and a staged file is not a dataset recording.

  Dry run: every check, nothing written.

Usage:
    python dataset_intake.py /path/to/dataset --dry-run
    python dataset_intake.py /path/to/dataset --pending-staging-dir /path/to/pilot-staging
    python dataset_intake.py /path/to/dataset --consent-status granted_local \\
        --recording-device "Android phone, built-in recorder" --only CS-HI-003 CS-EN-006

Exit codes:
    0    every examined file was accepted, staged or already present
    1    one or more files were rejected, or a requested ID was neither
         found nor already registered
    2    usage or environment error; nothing was written
    3    the intake itself succeeded (it would have exited 0), but the JSON
         report file could not be written. If the intake outcome is already
         1 or 130, that code is kept and the report failure is a warning
    130  interrupted; nothing partial is left among the accepted recordings

Design constraints:
- Local only. FFmpeg and ffprobe run on local files; nothing is installed,
  downloaded or sent anywhere, and no ASR engine is involved.
- The same location rules as dataset_validator.py: never a Git work tree, an
  "uploads" directory or a directory holding the application database.
- Consent is never assumed. Formal acceptance needs an explicit granted
  --consent-status together with --only naming the recordings it covers.
  A recording whose consent is pending never enters audio/ or manifest.csv.
- Nothing unconfirmed is registered. Formal acceptance needs a real
  --recording-device, and refuses a recording whose speaker or noise
  condition is still 'pending' in the coverage matrix.
- Cohorts (dataset spec 1.1): the cohort, speaker, scenario and noise
  condition come from the coverage matrix. Supplemental recordings (IDs from
  009) may exceed the 90 s target only under a named exception in the matrix,
  and never the 120 s supplemental maximum.
- Pilot recordings, identified by the SHA-256 of their audio in
  pilot_recordings.csv, are never formally accepted (they may be staged for
  pilot work). A missing or malformed registry stops the run.
- Files in incoming/ are opened read-only and are never modified, moved or
  deleted. Symbolic links are not followed.
- A recording becomes visible in audio/ only after its conversion has been
  verified, by hard-linking a finished temporary file to a name that must not
  exist yet. Nothing that has been accepted is overwritten or deleted.
- The dataset lock is taken before the manifest is first read, and manifest
  updates are atomic (see intake_manifest.py).
- Everything created is readable by the owner only (see intake_fs.py).
- Audio processing (intake_audio.py) and manifest management
  (intake_manifest.py) are separate modules; this file only orchestrates.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shutil
import signal
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

_TOOL_DIR = Path(__file__).resolve().parent
if str(_TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOL_DIR))

import dataset_validator as spec  # noqa: E402 - shared constants and location rules
import intake_audio as audio  # noqa: E402
import intake_fs as fs  # noqa: E402
import intake_manifest as manifests  # noqa: E402

INTAKE_VERSION = "1.2.0"

DIR_INCOMING = "incoming"
DIR_WORK = ".intake-work"
STAGING_ORIGINAL = "original"
STAGING_NORMALIZED = "normalized"
DEFAULT_MATRIX = _TOOL_DIR / "recording_coverage_matrix.csv"
DEFAULT_MIN_DURATION, DEFAULT_MAX_DURATION = spec.TARGET_DURATION_RANGE

UNKNOWN_DEVICE = "unknown"
# Values that do not describe a device. Formal acceptance refuses them: the
# manifest never receives an unconfirmed device (dataset spec 1.1).
DEVICE_PLACEHOLDERS = frozenset({
    "unknown", "pending", "tbd", "todo", "n/a", "na", "none", "unspecified", "?", "-",
})
DEFAULT_CONSENT = "pending"
# 'withdrawn' recordings are deleted, never taken in.
INTAKE_CONSENT_CHOICES = tuple(s for s in spec.CONSENT_STATUSES if s != "withdrawn")
MAX_DEVICE_LENGTH = 200

# result statuses
ACCEPTED = "accepted"          # formally registered in the dataset
STAGED = "staged"              # copied to the pilot staging directory only
WOULD_ACCEPT = "would_accept"  # dry run of a formal acceptance
WOULD_STAGE = "would_stage"    # dry run of a pilot staging
CHECKED = "checked"            # dry run without a destination
SKIPPED = "skipped"
REJECTED = "rejected"

# what a run does with a recording that passes every check
_ACCEPT, _STAGE, _CHECK = "accept", "stage", "check"

# whether a recording's manifest row is on disk
_REGISTERED, _NOT_REGISTERED, _UNKNOWN = "registered", "not_registered", "unknown"

EXIT_OK, EXIT_REJECTED, EXIT_USAGE, EXIT_REPORT_NOT_WRITTEN, EXIT_INTERRUPTED = 0, 1, 2, 3, 130


class IntakeSetupError(Exception):
    """The run cannot start (exit code 2). Nothing has been written."""


class _Rejected(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class FileResult:
    """Outcome for one entry of incoming/ (or one requested ID that is absent)."""

    filename: str
    status: str
    code: str
    message: str
    recording_id: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "filename": self.filename,
            "status": self.status,
            "code": self.code,
            "recording_id": self.recording_id,
            "message": self.message,
            "details": self.details,
            "warnings": self.warnings,
        }


@dataclass
class Options:
    dry_run: bool = False
    min_duration: float = DEFAULT_MIN_DURATION
    max_duration: float = DEFAULT_MAX_DURATION
    recording_device: Optional[str] = None
    consent_status: str = DEFAULT_CONSENT
    only: Optional[Set[str]] = None
    pending_staging_dir: Optional[os.PathLike] = None
    pilot_registry: Optional[os.PathLike] = None

    @property
    def consent_granted(self) -> bool:
        return self.consent_status in spec.CONSENT_ACCEPTED


_STATUS_LABELS = {
    ACCEPTED: "ACCEPTED", STAGED: "STAGED", WOULD_ACCEPT: "WOULD ACCEPT",
    WOULD_STAGE: "WOULD STAGE", CHECKED: "CHECKS PASSED", SKIPPED: "SKIPPED",
    REJECTED: "REJECTED",
}
_INDENT = " " * 15


@dataclass
class IntakeReport:
    dataset_root: str
    dry_run: bool
    action: str = _CHECK
    consent_status: str = DEFAULT_CONSENT
    staging_dir: Optional[str] = None
    ffmpeg_version: str = "unknown"
    results: List[FileResult] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    registered_total: int = 0
    interrupted: bool = False

    def count(self, status: str, code: Optional[str] = None) -> int:
        return sum(1 for r in self.results
                   if r.status == status and (code is None or r.code == code))

    @property
    def exit_code(self) -> int:
        if self.interrupted:
            return EXIT_INTERRUPTED
        return EXIT_REJECTED if self.count(REJECTED) else EXIT_OK

    @property
    def mode(self) -> str:
        base = {_ACCEPT: "formal acceptance", _STAGE: "pilot staging",
                _CHECK: "checks only"}[self.action]
        return f"dry run of {base}" if self.dry_run and self.action != _CHECK else (
            "dry run, checks only" if self.dry_run else base)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "intake_version": INTAKE_VERSION,
            "dataset_spec_version": spec.DATASET_SPEC_VERSION,
            "ffmpeg_version": self.ffmpeg_version,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "dataset_root": self.dataset_root,
            "mode": self.mode,
            "dry_run": self.dry_run,
            "consent_status": self.consent_status,
            "pending_staging_dir": self.staging_dir,
            "interrupted": self.interrupted,
            "summary": {
                "accepted": self.count(ACCEPTED),
                "staged": self.count(STAGED),
                "would_accept": self.count(WOULD_ACCEPT),
                "would_stage": self.count(WOULD_STAGE),
                "checks_passed": self.count(CHECKED),
                "already_registered": self.count(SKIPPED, "ALREADY_REGISTERED"),
                "already_staged": self.count(SKIPPED, "ALREADY_STAGED"),
                "rejected": self.count(REJECTED),
                "recordings_in_manifest": self.registered_total,
                # never pooled: one count per cohort
                "by_cohort": {
                    cohort: {status: sum(1 for r in self.results if r.status == status
                                         and r.details.get("cohort") == cohort)
                             for status in (ACCEPTED, STAGED, WOULD_ACCEPT, WOULD_STAGE,
                                            CHECKED)}
                    for cohort in spec.COHORTS
                },
            },
            "notes": self.notes,
            "files": [r.to_dict() for r in self.results],
        }

    def to_text(self) -> str:
        lines = [
            "CaseSync ASR evaluation dataset intake",
            f"Dataset: {self.dataset_root}",
            f"Intake:  {INTAKE_VERSION} (dataset spec {spec.DATASET_SPEC_VERSION})"
            f"    ffmpeg: {self.ffmpeg_version}",
            f"Mode:    {self.mode}"
            + ("; nothing is written" if self.dry_run else ""),
        ]
        if self.action == _STAGE:
            lines.append(f"Staging: {self.staging_dir} (outside the dataset; "
                         "staged files are not dataset recordings)")
        lines.append("")
        for note in self.notes:
            lines.append(f"note: {note}")
        if self.notes:
            lines.append("")
        for result in self.results:
            lines.append(f"{_STATUS_LABELS[result.status]:<15}{result.filename}")
            lines.append(f"{_INDENT}[{result.code}] {result.message}")
            details = result.details
            if "codec" in details:
                lines.append(
                    f"{_INDENT}source: {details['codec']} ({details['container']}), "
                    f"{details['sample_rate']} Hz, {details['channels']} channel(s); "
                    f"standardized duration {details['duration_seconds']} s")
            if "cohort" in details:
                lines.append(f"{_INDENT}cohort: {details['cohort']}")
            if "consent_status" in details:
                suffix = {True: " (registered in manifest.csv)",
                          False: " (NOT registered; pilot staging only)"}.get(
                              details.get("registered"), "")
                lines.append(f"{_INDENT}consent_status: {details['consent_status']}{suffix}")
            for key in ("recording_device", "original_sha256", "normalized_sha256",
                        "original_path", "normalized_path"):
                if key in details:
                    lines.append(f"{_INDENT}{key}: {details[key]}")
            for warning in result.warnings:
                lines.append(f"{_INDENT}warning: {warning}")
        if not self.results:
            lines.append("No files to examine in incoming/.")
        lines.append("")
        parts = []
        if self.action == _ACCEPT:
            parts.append(f"{self.count(WOULD_ACCEPT)} would be accepted" if self.dry_run
                         else f"{self.count(ACCEPTED)} accepted")
        elif self.action == _STAGE:
            parts.append(f"{self.count(WOULD_STAGE)} would be staged" if self.dry_run
                         else f"{self.count(STAGED)} staged (not registered)")
            parts.append(f"{self.count(SKIPPED, 'ALREADY_STAGED')} already staged")
        else:
            parts.append(f"{self.count(CHECKED)} passed the checks")
        parts.append(f"{self.count(SKIPPED, 'ALREADY_REGISTERED')} already registered")
        parts.append(f"{self.count(REJECTED)} rejected")
        lines.append("Summary: " + ", ".join(parts))
        lines.append(f"Recordings in manifest: {self.registered_total}")
        if self.interrupted:
            lines.append("RESULT: INTERRUPTED - files not listed above were not examined")
        elif self.count(REJECTED):
            lines.append("RESULT: FAIL - one or more files were rejected or not found")
        else:
            lines.append("RESULT: OK")
        return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# Destinations
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Target:
    """Where the files of a recording that passes every check are placed."""

    base: Path
    rel_original: str
    rel_normalized: str

    @property
    def dir_original(self) -> Path:
        return self.base / self.rel_original

    @property
    def dir_normalized(self) -> Path:
        return self.base / self.rel_normalized

    def existing_outputs(self, rid: str) -> List[str]:
        """Files already present for this recording ID, as relative paths."""
        found = []
        if os.path.lexists(self.dir_normalized / f"{rid}.wav"):
            found.append(f"{self.rel_normalized}/{rid}.wav")
        if self.dir_original.is_dir():
            for entry in sorted(os.listdir(self.dir_original)):
                if os.path.splitext(entry)[0] == rid:
                    found.append(f"{self.rel_original}/{entry}")
        return found


def _require_plain_directory(base: Path, rel: str, create: bool) -> None:
    """Check that `rel` under `base` is a real directory path (no symbolic
    links, no files in the way) and optionally create the missing parts,
    accessible to the owner only. Existing directories are left as they are."""
    current = base
    for part in Path(rel).parts:
        current = current / part
        if current.is_symlink():
            raise IntakeSetupError(f"{rel}/ is, or is reached through, a symbolic link")
        if current.exists():
            if not current.is_dir():
                raise IntakeSetupError(f"{rel}/ exists but is not a directory")
        elif create:
            fs.make_private_directory(current)


def _same_directory(first: Path, second: Path) -> bool:
    """True if two existing paths are the same directory on disk. Unlike a
    comparison of path strings, this sees through differences in letter case
    on case-insensitive filesystems, Unicode normalization and links."""
    return first == second or os.path.samefile(first, second)


def _staging_overlap(staging: Path, root: Path) -> Optional[str]:
    """How the staging directory overlaps the dataset directory, or None.

    Decided by file identity, not by path text. `staging` need not exist yet:
    the check then starts from its nearest existing ancestor, which is where
    it would be created. Nothing is created or modified here. If an ancestor
    cannot be examined, the location is refused rather than assumed safe."""
    existing = staging
    while not existing.exists():
        if existing.parent == existing:
            break
        existing = existing.parent
    try:
        # Staging at, or anywhere below, the dataset directory.
        for ancestor in (existing, *existing.parents):
            if _same_directory(ancestor, root):
                return ("is the dataset directory itself" if ancestor == staging
                        else "is inside the dataset directory")
        # The dataset directory below the staging directory.
        if staging.exists():
            for ancestor in root.parents:
                if _same_directory(ancestor, staging):
                    return "contains the dataset directory"
    except OSError as exc:
        return f"could not be compared with the dataset directory ({exc.strerror})"
    return None


def _staging_location(value: os.PathLike, root: Path, create: bool) -> Path:
    """Validate the pilot staging directory and return its resolved path.

    It must be a real directory outside the dataset root (and must not contain
    it), and must satisfy the same location rules as a dataset. If it does not
    exist yet, its parent must; it is then created, owner-only, unless this is
    a dry run. Every check is made before anything is created."""
    path = Path(value).expanduser()
    if path.is_symlink():
        raise IntakeSetupError("--pending-staging-dir is a symbolic link")
    if path.exists() and not path.is_dir():
        raise IntakeSetupError("--pending-staging-dir exists but is not a directory")
    if not path.exists() and not path.parent.is_dir():
        raise IntakeSetupError(
            "--pending-staging-dir: the parent directory does not exist "
            f"({path.parent})")
    resolved = path.resolve()
    problem = _staging_overlap(resolved, root)
    if problem:
        raise IntakeSetupError(
            "--pending-staging-dir must be outside the dataset directory, but it "
            f"{problem}: pending-consent recordings are kept apart from the formal "
            f"dataset. Choose a directory outside {root}")
    if resolved.is_dir():
        reason = spec.unsafe_root_reason(resolved)
    elif resolved.name.lower() == "uploads":
        reason = "refusing to use an 'uploads' directory"
    else:
        reason = spec.unsafe_root_reason(resolved.parent)
    if reason:
        raise IntakeSetupError(f"--pending-staging-dir is not a safe location: {reason}")
    if create:
        fs.make_private_directory(resolved)
    return resolved


# --------------------------------------------------------------------------
# Discovery and filename checks (no file content is read)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class _Candidate:
    path: Path
    recording_id: str


def _discover(incoming: Path, coverage: Dict[str, manifests.CoverageEntry],
              options: Options, report: IntakeReport) -> Tuple[List[_Candidate], Set[str]]:
    """Classify every entry of incoming/ by name and type. Entries that cannot
    be a recording are reported as rejected; the rest are returned, together
    with the --only IDs for which incoming/ holds no file at all (the caller
    decides whether such an ID is already registered or missing)."""
    candidates: List[_Candidate] = []
    extensions = ", ".join(spec.ORIGINAL_EXTENSIONS)
    not_examined = 0
    present: Set[str] = set()
    with os.scandir(incoming) as entries:
        names = sorted(entry.name for entry in entries)
    for name in names:
        if name in spec.IGNORED_FILENAMES or name.startswith("."):
            continue  # operating-system clutter such as .DS_Store
        path = incoming / name
        stem, ext = os.path.splitext(name)
        rid = stem if spec.RECORDING_ID_RE.match(stem) else None
        if options.only is not None and rid not in options.only:
            not_examined += 1
            continue
        if rid is not None:
            present.add(rid)

        def reject(code: str, message: str) -> None:
            report.results.append(FileResult(name, REJECTED, code, message, rid))

        if path.is_symlink() or not path.is_file():
            reject("NOT_A_REGULAR_FILE",
                   "only regular files directly inside incoming/ are taken in; "
                   "directories and symbolic links are not followed")
        elif ext.lower() not in spec.ORIGINAL_EXTENSIONS:
            reject("UNSUPPORTED_EXTENSION",
                   f"file extension is not a supported audio format ({extensions})")
        elif rid is None:
            reject("INVALID_FILENAME",
                   "file must be named <recording_id>.<ext>, for example CS-HI-003.m4a")
        elif rid not in coverage:
            reject("UNKNOWN_RECORDING_ID",
                   "recording ID is not listed in the recording coverage matrix")
        else:
            candidates.append(_Candidate(path, rid))
    if not_examined:
        report.notes.append(
            f"{not_examined} other entries of incoming/ were not examined (--only)")

    by_id: Dict[str, List[_Candidate]] = {}
    for candidate in candidates:
        by_id.setdefault(candidate.recording_id, []).append(candidate)
    unique: List[_Candidate] = []
    for candidate in candidates:
        if len(by_id[candidate.recording_id]) > 1:
            report.results.append(FileResult(
                candidate.path.name, REJECTED, "AMBIGUOUS_SOURCE",
                "more than one file in incoming/ has this recording ID; keep only "
                "the file exactly as the device saved it", candidate.recording_id))
        else:
            unique.append(candidate)
    absent = set(options.only or ()) - present
    return unique, absent


# --------------------------------------------------------------------------
# One recording
# --------------------------------------------------------------------------

class _Run:
    """State shared by the recordings of one invocation."""

    def __init__(self, root: Path, action: str, target: _Target, work: Path,
                 tools: audio.AudioTools, coverage: Dict[str, manifests.CoverageEntry],
                 manifest: manifests.Manifest, options: Options,
                 pilot_hashes: Optional[Dict[str, str]] = None):
        self.root = root
        self.action = action
        self.target = target
        self.work = work
        self.tools = tools
        self.coverage = coverage
        self.manifest = manifest
        self.options = options
        self.pilot_hashes = pilot_hashes or {}
        self.interrupted = False
        # original audio already in the dataset (or earlier in this run)
        self.known_audio: Dict[str, str] = {
            row["original_sha256"]: row["recording_id"] for row in manifest.rows
        }

    def process(self, candidate: _Candidate) -> FileResult:
        name, rid = candidate.path.name, candidate.recording_id
        try:
            return self._process(candidate)
        except _Rejected as exc:
            return FileResult(name, REJECTED, exc.code, exc.message, rid)
        except audio.AudioError as exc:
            return FileResult(name, REJECTED, exc.code, exc.message, rid)
        except OSError as exc:
            return FileResult(name, REJECTED, "IO_ERROR",
                              f"a file could not be read or written ({exc.strerror})", rid)
        finally:
            self._clear_work()

    def _clear_work(self) -> None:
        for sub in ("original", "normalized"):
            shutil.rmtree(self.work / sub, ignore_errors=True)

    def _check_destination(self, source: Path, rid: str) -> Optional[FileResult]:
        """Refuse to touch a destination that already holds files for this ID.
        Returns a 'skipped' result if the recording is already staged."""
        existing = self.target.existing_outputs(rid)
        if not existing:
            return None
        if self.action != _STAGE:
            raise _Rejected(
                "OUTPUT_EXISTS",
                "not registered in the manifest, but a file already exists at "
                f"{', '.join(existing)}; it was not overwritten (see 'Recovering "
                "from failed processing' in dataset_intake.md)")
        staged_original = self.target.dir_original / source.name
        staged_normalized = self.target.dir_normalized / f"{rid}.wav"
        if (len(existing) == 2 and staged_original.is_file()
                and not staged_original.is_symlink() and staged_normalized.is_file()
                and audio.sha256_of(staged_original) == audio.sha256_of(source)):
            return FileResult(source.name, SKIPPED, "ALREADY_STAGED",
                              "identical to the staged original; nothing to do", rid)
        raise _Rejected(
            "STAGING_OUTPUT_EXISTS",
            "the staging directory already holds different or incomplete files for "
            f"this recording ID ({', '.join(existing)}); they were not overwritten")

    def _process(self, candidate: _Candidate) -> FileResult:
        source, rid = candidate.path, candidate.recording_id
        name = source.name
        options = self.options

        if source.stat().st_size == 0:
            raise _Rejected("EMPTY_FILE", "the file is empty (0 bytes)")

        registered = self.manifest.ids().get(rid)
        if registered is not None:
            if audio.sha256_of(source) == registered["original_sha256"]:
                return FileResult(
                    name, SKIPPED, "ALREADY_REGISTERED",
                    "identical to the registered original; nothing to do", rid)
            raise _Rejected(
                "DUPLICATE_RECORDING_ID",
                "this recording ID is already registered with different audio; "
                "registered recordings are never replaced")

        entry = self.coverage[rid]
        pending = entry.pending_fields
        if pending and self.action == _ACCEPT:
            raise _Rejected(
                "METADATA_PENDING",
                f"the coverage matrix still lists {', '.join(pending)} as 'pending' for "
                "this recording; confirm it in the matrix before formal acceptance")

        skipped = self._check_destination(source, rid)
        if skipped is not None:
            return skipped

        # Work on a private copy, so the standardized WAV is derived from
        # exactly the bytes that are checksummed and stored.
        work_original = self.work / "original" / name
        work_normalized = self.work / "normalized" / f"{rid}.wav"
        for directory in (work_original.parent, work_normalized.parent):
            fs.make_private_directory(directory)
        original_sha = audio.copy_with_sha256(source, work_original)

        pilot_of = self.pilot_hashes.get(original_sha)
        if pilot_of is not None and self.action != _STAGE:
            raise _Rejected(
                "PILOT_RECORDING",
                f"this is the audio of pilot recording {pilot_of} (pilot_recordings.csv); "
                "pilot recordings are never formal dataset recordings")

        duplicate_of = self.known_audio.get(original_sha)
        if duplicate_of is not None:
            raise _Rejected("DUPLICATE_AUDIO",
                            f"identical audio is already registered as {duplicate_of}")

        info = audio.probe(self.tools, work_original)
        if info.duration_seconds is not None:
            self._check_duration(info.duration_seconds, entry)
        audio.convert_to_standard(self.tools, work_original, work_normalized)
        duration = audio.inspect_standard_wav(work_normalized)
        self._check_duration(duration, entry)
        if (info.duration_seconds is not None and
                abs(info.duration_seconds - duration) > spec.DURATION_TOLERANCE_SECONDS):
            raise _Rejected(
                "CONVERSION_FAILED",
                f"the file declares {info.duration_seconds:.2f} s of audio but only "
                f"{duration:.2f} s could be decoded; it may be truncated or damaged")
        os.chmod(work_normalized, fs.FILE_MODE)
        fs.sync_file(work_normalized)
        normalized_sha = audio.sha256_of(work_normalized)

        if audio.sha256_of(source) != original_sha:
            raise _Rejected("SOURCE_CHANGED",
                            "the file in incoming/ changed while it was being processed")

        device = options.recording_device or UNKNOWN_DEVICE
        result = FileResult(name, ACCEPTED, "ACCEPTED", "", rid, details={
            "codec": info.codec,
            "container": info.container,
            "sample_rate": info.sample_rate,
            "channels": info.channels,
            "source_duration_seconds": info.duration_seconds,
            "duration_seconds": f"{duration:.3f}",
            "cohort": entry.cohort,
            "consent_status": options.consent_status,
            "recording_device": device,
            "original_sha256": original_sha,
            "normalized_sha256": normalized_sha,
        })
        self.known_audio[original_sha] = rid
        if pending:
            result.warnings.append(
                f"{', '.join(pending)} still 'pending' in the coverage matrix; formal "
                "acceptance will be refused until it is confirmed")
        if pilot_of is not None:
            result.warnings.append(
                f"pilot recording {pilot_of}: staged for pilot work only; it can never "
                "be formally accepted")

        if self.action == _CHECK:
            result.status, result.code = CHECKED, "CHECKS_PASSED"
            result.message = (
                f"{rid} passes every intake check; nothing was written. Formal "
                "acceptance needs documented consent (--consent-status with --only); "
                "until then the recording can only be staged (--pending-staging-dir)")
            return result

        if self.action == _STAGE:
            result.details["original_path"] = str(self.target.dir_original / name)
            result.details["normalized_path"] = str(self.target.dir_normalized / f"{rid}.wav")
            if options.recording_device is None:
                result.warnings.append("recording_device was not supplied")
            if options.dry_run:
                result.status, result.code = WOULD_STAGE, "WOULD_STAGE"
                result.message = (f"{rid} passes every intake check and would be staged; "
                                  "nothing was written")
                return result
            self._publish(rid, work_original, original_sha, work_normalized,
                          normalized_sha, row=None)
            result.status, result.code = STAGED, "STAGED_PENDING_CONSENT"
            result.details["registered"] = False
            result.message = (
                f"{rid} staged for pilot preparation; it is NOT registered and is not "
                "part of the dataset. The file in incoming/ is unchanged")
            return result

        result.details["original_path"] = f"{self.target.rel_original}/{name}"
        result.details["normalized_path"] = f"{self.target.rel_normalized}/{rid}.wav"
        # Formal acceptance always has a real device (_check_options).
        if options.dry_run:
            result.status, result.code = WOULD_ACCEPT, "WOULD_ACCEPT"
            result.message = (f"{rid} passes every intake check and would be registered; "
                              "nothing was written")
            return result

        row = manifests.build_row(
            spec.MANIFEST_FIELDS, self.coverage[rid],
            original_filename=name, original_sha256=original_sha,
            normalized_sha256=normalized_sha, duration_seconds=duration,
            sample_rate=info.sample_rate, channels=info.channels,
            recording_device=device, consent_status=options.consent_status)
        warning = self._publish(rid, work_original, original_sha, work_normalized,
                                normalized_sha, row=row)
        if warning:
            result.warnings.append(warning)
        result.details["registered"] = True
        result.message = (f"{rid} registered in manifest.csv; the file in incoming/ "
                          "is unchanged")
        return result

    def _limits(self, entry: manifests.CoverageEntry) -> Tuple[float, float]:
        """Duration limits for one recording. Core: the run's limits (default
        45-90 s). Supplemental: the same, except that a named exception in the
        coverage matrix raises the maximum, and never beyond the supplemental
        hard maximum."""
        low, high = self.options.min_duration, self.options.max_duration
        if entry.cohort == spec.COHORT_SUPPLEMENTAL:
            if entry.max_duration_seconds is not None:
                high = entry.max_duration_seconds
            high = min(high, spec.SUPPLEMENTAL_MAX_DURATION)
        return low, high

    def _check_duration(self, seconds: float, entry: manifests.CoverageEntry) -> None:
        low, high = self._limits(entry)
        if seconds < low:
            raise _Rejected("DURATION_TOO_SHORT",
                            f"duration {seconds:.1f} s is below the {low:g} s minimum")
        if seconds > high:
            raise _Rejected("DURATION_TOO_LONG",
                            f"duration {seconds:.1f} s is above the {high:g} s maximum")

    def _publish(self, rid: str, work_original: Path, original_sha: str,
                 work_normalized: Path, normalized_sha: str,
                 row: Optional[Dict[str, str]]) -> Optional[str]:
        """Place a verified recording at its destination and, for a formal
        acceptance (`row` given), register it.

        os.link fails if the destination name exists, so an existing file can
        never be overwritten, and the destination only ever holds a complete
        file. The stored files are read back and compared with the recorded
        checksums, and both directories are synced, before the manifest row is
        written.

        If something fails, the files this call placed are removed again only
        when it is established that the row is NOT in the manifest. If the row
        is there, the recording is registered and is reported as such, even
        when an interrupt arrived right after the manifest was renamed into
        place. If the manifest cannot be read, the state is unknown and
        nothing is removed.
        """
        placements = (
            (work_normalized, self.target.dir_normalized / work_normalized.name, normalized_sha),
            (work_original, self.target.dir_original / work_original.name, original_sha),
        )
        try:
            for temp, final, _sha in placements:
                os.link(temp, final)
            for _temp, final, sha in placements:
                if audio.sha256_of(final) != sha:
                    raise _Rejected(
                        "STORED_FILE_MISMATCH",
                        "a stored file does not match its checksum after being "
                        "placed; nothing was registered")
            for directory in (self.target.dir_normalized, self.target.dir_original):
                fs.sync_directory(directory)
            if row is not None:
                self.manifest = manifests.append_row(
                    self.manifest.path, spec.MANIFEST_FIELDS, row)
            return None
        except BaseException as exc:
            interrupted = not isinstance(exc, Exception)
            state = self._registration_state(rid) if row is not None else _NOT_REGISTERED
            if state == _REGISTERED:
                self.interrupted = self.interrupted or interrupted
                self._reload_manifest()
                return None if interrupted else (
                    "an error was reported after the manifest row was written "
                    f"({type(exc).__name__}); the recording is registered")
            if state == _UNKNOWN:
                self.interrupted = self.interrupted or interrupted
                raise _Rejected(
                    "REGISTRATION_UNKNOWN",
                    "manifest.csv could not be read back, so it is not known whether "
                    "this recording was registered. Its files in audio/ were kept. "
                    "Check manifest.csv: if the row is present the recording is "
                    "registered; if not, see 'Recovering from failed processing' in "
                    "dataset_intake.md") from exc
            self._remove_own_links(placements)
            if isinstance(exc, _Rejected) or interrupted:
                raise
            if isinstance(exc, FileExistsError):
                raise _Rejected(
                    "OUTPUT_EXISTS" if row is not None else "STAGING_OUTPUT_EXISTS",
                    "a file with this recording's name appeared at the destination "
                    "during processing; it was not overwritten") from exc
            if isinstance(exc, manifests.ManifestError):
                raise _Rejected("MANIFEST_WRITE_FAILED", str(exc)) from exc
            if isinstance(exc, OSError):
                raise _Rejected(
                    "IO_ERROR",
                    f"the recording could not be placed ({exc.strerror}); nothing "
                    "was registered") from exc
            raise

    @staticmethod
    def _remove_own_links(placements: Sequence[Tuple[Path, Path, str]]) -> None:
        """Undo this call's placements. A destination is removed only if it is
        the very file this run created (the same inode as its work file), so a
        file that was already there, or was put there by anyone else, is never
        touched."""
        for temp, final, _sha in placements:
            try:
                if os.path.samefile(temp, final):
                    os.unlink(final)
            except OSError:
                pass

    def _registration_state(self, rid: str) -> str:
        try:
            current = manifests.load_manifest(self.manifest.path, spec.MANIFEST_FIELDS)
        except (manifests.ManifestError, OSError):
            return _UNKNOWN
        return _REGISTERED if rid in current.ids() else _NOT_REGISTERED

    def _reload_manifest(self) -> None:
        try:
            self.manifest = manifests.load_manifest(self.manifest.path, spec.MANIFEST_FIELDS)
        except (manifests.ManifestError, OSError):
            pass


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------

def _acquire_lock(directory: Path) -> int:
    """Take the exclusive intake lock on a directory and return its descriptor.

    The lock is on the directory itself, so no lock file is left behind, and
    the kernel releases it if the process dies. It does not wait: a second
    intake on the same directory is refused."""
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        os.close(fd)
        raise IntakeSetupError(
            f"another intake is running on {directory}; wait for it to finish") from exc
    return fd


def _check_options(options: Options) -> str:
    """Validate the combination of options and return what the run does."""
    if options.consent_status not in INTAKE_CONSENT_CHOICES:
        raise IntakeSetupError(
            f"consent status must be one of {', '.join(INTAKE_CONSENT_CHOICES)}")
    if options.min_duration < 0 or options.max_duration <= options.min_duration:
        raise IntakeSetupError("duration limits must satisfy 0 <= minimum < maximum")
    if options.only is not None and not options.only:
        raise IntakeSetupError("--only needs at least one recording ID")
    if options.consent_granted:
        if not options.only:
            raise IntakeSetupError(
                f"--consent-status {options.consent_status} must be given together "
                "with --only and the recording IDs the documented consent covers; "
                "consent is never asserted for everything in incoming/")
        if options.pending_staging_dir is not None:
            raise IntakeSetupError(
                "--pending-staging-dir is for recordings whose consent is pending; "
                "it cannot be combined with a granted --consent-status")
        device = (options.recording_device or "").strip()
        if (not device or device.lower() in DEVICE_PLACEHOLDERS
                or "<" in device or ">" in device):
            raise IntakeSetupError(
                "formal acceptance needs --recording-device with the device class and "
                "app actually used; an unknown or placeholder device is never registered")
        return _ACCEPT
    if options.pending_staging_dir is not None:
        return _STAGE
    if options.dry_run:
        return _CHECK
    raise IntakeSetupError(
        "nothing to do: consent is pending, and pending-consent recordings are not "
        "taken into the dataset. Use --dry-run to check the files, "
        "--pending-staging-dir DIR to stage them for pilot preparation outside the "
        "dataset, or --consent-status granted_local --only ID [ID ...] once consent "
        "is documented")


def run_intake(dataset_dir: os.PathLike, options: Optional[Options] = None,
               matrix_path: Optional[os.PathLike] = None,
               tools: Optional[audio.AudioTools] = None) -> IntakeReport:
    """Check the new recordings in <dataset_dir>/incoming/ and accept, stage
    or only report them, depending on `options`.

    Raises IntakeSetupError if the run cannot start; nothing has been written
    in that case. Otherwise returns a report with one result per examined
    file. On KeyboardInterrupt the report so far is returned with
    `interrupted` set.
    """
    options = options or Options()
    action = _check_options(options)
    root = Path(dataset_dir)
    reason = spec.unsafe_root_reason(root)
    if reason:
        raise IntakeSetupError(reason)
    root = root.resolve()

    incoming = root / DIR_INCOMING
    if incoming.is_symlink() or not incoming.is_dir():
        raise IntakeSetupError(
            f"{DIR_INCOMING}/ not found in the dataset directory; create it and "
            "place the new recordings in it")
    for rel in (spec.DIR_ORIGINAL, spec.DIR_NORMALIZED):
        _require_plain_directory(root, rel, create=False)

    staging: Optional[Path] = None
    if action == _STAGE:
        staging = _staging_location(options.pending_staging_dir, root, create=False)
        for rel in (STAGING_ORIGINAL, STAGING_NORMALIZED):
            _require_plain_directory(staging, rel, create=False)
        target = _Target(staging, STAGING_ORIGINAL, STAGING_NORMALIZED)
    else:
        target = _Target(root, spec.DIR_ORIGINAL, spec.DIR_NORMALIZED)

    try:
        if tools is None:
            tools = audio.find_tools()
    except audio.AudioToolsUnavailable as exc:
        raise IntakeSetupError(str(exc)) from exc
    try:
        coverage = manifests.load_coverage_matrix(Path(matrix_path or DEFAULT_MATRIX))
    except manifests.ManifestError as exc:
        raise IntakeSetupError(str(exc)) from exc
    try:
        pilot_hashes = spec.load_pilot_registry(
            Path(options.pilot_registry or spec.DEFAULT_PILOT_REGISTRY))
    except spec.PilotRegistryError as exc:
        raise IntakeSetupError(
            f"{exc}; pilot recordings cannot be excluded without it") from exc

    report = IntakeReport(str(root), options.dry_run, action, options.consent_status,
                          str(staging) if staging else None, tools.version)
    locks: List[int] = []
    work: Optional[Path] = None
    try:
        # The lock comes first: the manifest is only ever read while it is held.
        locks.append(_acquire_lock(root))
        try:
            manifest = manifests.load_manifest(root / spec.MANIFEST_NAME,
                                               spec.MANIFEST_FIELDS)
        except manifests.ManifestError as exc:
            raise IntakeSetupError(str(exc)) from exc
        report.registered_total = len(manifest.rows)

        candidates, absent = _discover(incoming, coverage, options, report)
        # A requested ID without a file in incoming/ is satisfied if it is
        # already registered (its source may have been cleared out since).
        # Otherwise it is missing.
        registered = manifest.ids()
        missing = sorted(rid for rid in absent if rid not in registered)
        if missing and options.consent_granted:
            raise IntakeSetupError(
                "no file in incoming/ for " + ", ".join(missing) + ", and not "
                "registered in manifest.csv; consent can only be recorded for "
                "recordings that are part of this intake. Nothing was written, "
                "including for the other requested IDs")
        for rid in sorted(absent):
            if rid in registered:
                report.results.append(FileResult(
                    rid, SKIPPED, "ALREADY_REGISTERED",
                    "already registered in manifest.csv; its file is no longer in "
                    "incoming/. Nothing to do", rid))
            else:
                report.results.append(FileResult(
                    rid, REJECTED, "REQUESTED_ID_NOT_FOUND",
                    "requested with --only, but incoming/ holds no file for this "
                    "recording ID and it is not registered", rid))

        if options.dry_run:
            work = Path(tempfile.mkdtemp(prefix="casesync-intake-dry-run-"))
        elif action == _STAGE:
            assert staging is not None
            staging = _staging_location(options.pending_staging_dir, root, create=True)
            locks.append(_acquire_lock(staging))
            work = staging / DIR_WORK
            _prepare_for_writing(staging, work, target, None, report)
        else:
            work = root / DIR_WORK
            _prepare_for_writing(root, work, target,
                                 root / manifests.MANIFEST_TEMP_NAME, report)

        run = _Run(root, action, target, work, tools, coverage, manifest, options,
                   pilot_hashes)
        try:
            for candidate in candidates:
                report.results.append(run.process(candidate))
                if run.interrupted:
                    report.interrupted = True
                    break
        except KeyboardInterrupt:
            report.interrupted = True
        finally:
            report.registered_total = len(run.manifest.rows)
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        for fd in reversed(locks):
            os.close(fd)
    report.results.sort(key=lambda r: r.filename)
    return report


def _prepare_for_writing(base: Path, work: Path, target: _Target,
                         stale_manifest: Optional[Path], report: IntakeReport) -> None:
    """Create the destination directories and clear this tool's own leftovers
    from an interrupted run. Only the intake's temporary files are removed;
    they were never accepted or staged recordings."""
    if work.is_symlink():
        raise IntakeSetupError(f"{DIR_WORK}/ is a symbolic link")
    stale = stale_manifest is not None and os.path.lexists(stale_manifest)
    if work.exists() or stale:
        report.notes.append(
            "temporary files left by an interrupted intake were removed; no "
            "accepted recording was affected")
        shutil.rmtree(work, ignore_errors=True)
        if stale_manifest is not None:
            try:
                stale_manifest.unlink()
            except FileNotFoundError:
                pass
    for rel in (target.rel_original, target.rel_normalized):
        _require_plain_directory(base, rel, create=True)
    fs.make_private_directory(work)


def _recording_ids(values: Optional[Sequence[str]]) -> Optional[Set[str]]:
    if not values:
        return None
    for value in values:
        if not spec.RECORDING_ID_RE.match(value):
            raise IntakeSetupError("--only takes recording IDs such as CS-HI-003")
    return set(values)


def _device(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    if not value or len(value) > MAX_DEVICE_LENGTH or any(ord(ch) < 32 for ch in value):
        raise IntakeSetupError(
            "--recording-device must be a short single-line description, for "
            "example 'Android phone, built-in recorder'")
    return value


def _report_destination_problem(report_path: Path, dataset_dir: Path) -> Optional[str]:
    """Why --json-report cannot be written to `report_path`, or None. Checked
    before the intake starts, so a bad path never surfaces after recordings
    have been registered."""
    problem = spec.report_path_problem(report_path, dataset_dir)
    if problem:
        return problem
    parent = report_path.parent if str(report_path.parent) else Path(".")
    if not parent.is_dir():
        return (f"--json-report: the directory {parent} does not exist; create it "
                "first")
    if not os.access(parent, os.W_OK | os.X_OK):
        return f"--json-report: the directory {parent} is not writable"
    if report_path.exists() and not os.access(report_path, os.W_OK):
        return f"--json-report: {report_path} is not writable"
    return None


def _write_report_file(report_path: Path, payload: str) -> None:
    """Write the JSON report. A new file is readable by the owner only."""
    fd = os.open(str(report_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, fs.FILE_MODE)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(payload)


def _raise_interrupt(signum: int, frame: Any) -> None:
    raise KeyboardInterrupt


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check new recordings in <dataset>/incoming/ and formally "
                    "accept them (documented consent) or stage them for pilot "
                    "preparation (consent pending). Incremental and local-only.")
    parser.add_argument(
        "dataset_dir", nargs="?",
        help=f"dataset root (defaults to the {spec.ENV_VAR} environment variable)")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="run every check, including a trial conversion in the system "
             "temporary directory, but write nothing")
    parser.add_argument(
        "--only", nargs="+", metavar="RECORDING_ID",
        help="examine only these recording IDs; each must have a file in incoming/ "
             "or be registered already. Required with a granted --consent-status")
    parser.add_argument(
        "--consent-status", choices=INTAKE_CONSENT_CHOICES, default=DEFAULT_CONSENT,
        help="consent documented on the signed forms of the recordings named with "
             f"--only (default: {DEFAULT_CONSENT}). A granted value formally accepts "
             "those recordings; pending recordings never enter the dataset")
    parser.add_argument(
        "--pending-staging-dir", metavar="DIR",
        help="directory OUTSIDE the dataset in which pending-consent recordings "
             "are staged for pilot preparation (original/ and normalized/). "
             "Staged files are not registered")
    parser.add_argument(
        "--recording-device", metavar="TEXT",
        help="device class and app for the recordings of this run, e.g. "
             "'Android phone, built-in recorder' (no serial numbers or names). "
             "Required for formal acceptance; staging and dry runs report it as "
             f"'{UNKNOWN_DEVICE}' if omitted")
    parser.add_argument("--min-duration", type=float, default=DEFAULT_MIN_DURATION,
                        metavar="SECONDS", help="default: %(default)g")
    parser.add_argument("--max-duration", type=float, default=DEFAULT_MAX_DURATION,
                        metavar="SECONDS", help="default: %(default)g")
    parser.add_argument(
        "--coverage-matrix", metavar="CSV", default=str(DEFAULT_MATRIX),
        help="recording coverage matrix (default: the one next to this script)")
    parser.add_argument(
        "--pilot-registry", metavar="CSV", default=str(spec.DEFAULT_PILOT_REGISTRY),
        help="pilot recording registry; audio listed there is never formally "
             "accepted (default: the one next to this script)")
    parser.add_argument("--format", choices=("text", "json"), default="text",
                        help="report format printed to stdout")
    parser.add_argument("--json-report", metavar="FILE",
                        help="also write the JSON report to FILE, in an existing "
                             "directory outside the dataset or under its "
                             f"{spec.DIR_RESULTS}/ directory")
    args = parser.parse_args(argv)

    dataset_dir = args.dataset_dir or os.environ.get(spec.ENV_VAR)
    if not dataset_dir:
        parser.print_usage(sys.stderr)
        print(f"error: pass the dataset directory or set {spec.ENV_VAR}", file=sys.stderr)
        return EXIT_USAGE

    previous_handler = signal.signal(signal.SIGTERM, _raise_interrupt)
    try:
        if args.json_report:
            problem = _report_destination_problem(Path(args.json_report), Path(dataset_dir))
            if problem:
                raise IntakeSetupError(problem)
        options = Options(
            dry_run=args.dry_run,
            min_duration=args.min_duration,
            max_duration=args.max_duration,
            recording_device=_device(args.recording_device),
            consent_status=args.consent_status,
            only=_recording_ids(args.only),
            pending_staging_dir=args.pending_staging_dir,
            pilot_registry=args.pilot_registry,
        )
        report = run_intake(dataset_dir, options, args.coverage_matrix)
    except IntakeSetupError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("error: interrupted before any file was examined", file=sys.stderr)
        return EXIT_INTERRUPTED
    finally:
        signal.signal(signal.SIGTERM, previous_handler)

    # The result is printed first, so that a problem with the report file can
    # never hide what the intake actually did.
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"
    sys.stdout.write(payload if args.format == "json" else report.to_text())
    sys.stdout.flush()
    exit_code = report.exit_code
    if args.json_report:
        try:
            _write_report_file(Path(args.json_report), payload)
        except OSError as exc:
            print(f"warning: the JSON report could not be written to "
                  f"{args.json_report} ({exc.strerror}). The intake itself completed "
                  "exactly as printed above; no result is affected.", file=sys.stderr)
            if exit_code == EXIT_OK:
                exit_code = EXIT_REPORT_NOT_WRITTEN
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
