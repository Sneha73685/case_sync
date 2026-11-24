#!/usr/bin/env python3
"""
C3 ASR runtime benchmark (CaseSync accelerated plan, milestone C3; decision in
docs/architecture/adr/001_asr_runtime.md).

Measures three local ASR configurations on the development Mac:

    fw-large-v3-int8        Faster-Whisper large-v3,       int8, CPU
    fw-large-v3-turbo-int8  Faster-Whisper large-v3-turbo, int8, CPU
    mlx-large-v3-turbo      mlx-whisper large-v3-turbo,    float16, Metal

For each configuration, in its own subprocess with the Hugging Face Hub in
offline mode: model load time, transcription time and real-time factor per
clip, peak memory (macOS lifetime-max physical footprint, max RSS, and MLX's
own peak for the Metal configuration), word-timestamp availability, and
script/repetition/timestamp checks on the output. Hindi accuracy is measured
exactly only on the synthetic fixture, the one clip with a known transcript.

Clips
- SYN-HI-LEKHA: backend/tests/fixtures/asr/hi_synthetic_complaint.wav, synthetic
  macOS "Lekha" speech with its exact text. Synthetic test data, not
  evaluation evidence.
- CS-HI-005 (Hindi), CS-HI-003 (Hinglish), CS-HI-004 (English): consented
  local-only evaluation recordings, read from --audio-root and checked before
  use against the expected SHA-256 embedded in this script (REAL_CLIPS). A
  mismatch means the supplied file is not the expected evaluation clip.
- TIMING-180S: a 180-second clip built in a temporary directory from CS-HI-005
  and the start of CS-HI-003, for the plan's "a 3-minute clip in <= 3 minutes"
  check. Run first in every configuration, so its time includes first-run
  overheads.

Privacy (participant information sheet, Part B: local-only evaluation)
- Real-speaker audio is only read; the 16 kHz copies live in a private
  temporary directory that is removed at the end.
- Transcripts and segments of real recordings are written ONLY to
  --private-dir (outside the repository). The repository results file gets
  metrics and hashes for them, never text. Nothing is printed except metrics.
- Transcripts of the synthetic fixture are written to the results directory.

Usage (benchmark environment: scripts/requirements-measure-asr.txt; models
downloaded once with --download, every measurement then runs offline):

    python scripts/measure_asr.py --download
    python scripts/measure_asr.py \\
        --audio-root ~/CaseSync-ASR-Evaluation/incoming \\
        --results-dir docs/asr-evaluation/asr_runtime_benchmark_2026-11-23 \\
        --private-dir ~/CaseSync-ASR-Evaluation/results/asr_runtime_benchmark_2026-11-23
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import itertools
import json
import os
import platform
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import wave
import zlib
from collections import Counter
from importlib import metadata
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = REPO_ROOT / "backend" / "tests" / "fixtures" / "asr"

# Plan C3 acceptance: a 3-minute clip processed in <= 3 minutes.
TIME_LIMIT_SECONDS = 180.0
TIMING_CLIP_SECONDS = 180.0

# --- Configurations ---------------------------------------------------------
# Model artefacts are pinned by repository and commit. Settings follow
# blueprint E.4 (language forced, task=transcribe,
# condition_on_previous_text=False, vad_filter=True, word_timestamps=True,
# beam size 5) as far as each engine supports them.
CONFIGS: Dict[str, Dict[str, Any]] = {
    "fw-large-v3-int8": {
        "engine": "faster-whisper",
        "label": "Faster-Whisper large-v3, int8, CPU",
        "repo": "Systran/faster-whisper-large-v3",
        "revision": "edaa852ec7e145841d8ffdb056a99866b5f0a478",
        "device": "cpu",
        "compute_type": "int8",
        # 4 = CTranslate2's default and the M5's performance-core count
        "cpu_threads": 4,
        "transcribe": {
            "task": "transcribe", "beam_size": 5, "vad_filter": True,
            "word_timestamps": True, "condition_on_previous_text": False,
        },
    },
    "fw-large-v3-turbo-int8": {
        "engine": "faster-whisper",
        "label": "Faster-Whisper large-v3-turbo, int8, CPU",
        # faster-whisper's own "large-v3-turbo" alias
        "repo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
        "revision": "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf",
        "device": "cpu",
        "compute_type": "int8",
        "cpu_threads": 4,
        "transcribe": {
            "task": "transcribe", "beam_size": 5, "vad_filter": True,
            "word_timestamps": True, "condition_on_previous_text": False,
        },
    },
    "mlx-large-v3-turbo": {
        "engine": "mlx-whisper",
        "label": "mlx-whisper large-v3-turbo, float16, Metal",
        "repo": "mlx-community/whisper-large-v3-turbo",
        "revision": "a4aaeec0636e6fef84abdcbe3544cb2bf7e9f6fb",
        "device": "metal",
        "compute_type": "float16",
        # mlx-whisper 0.4.x raises NotImplementedError for beam_size (greedy
        # decoding only) and has no VAD option: both are engine limits.
        "transcribe": {
            "task": "transcribe", "word_timestamps": True,
            "condition_on_previous_text": False,
        },
    },
}

# --- Clips ------------------------------------------------------------------
# Routing language from the declaration: hi, en, mixed -> hi (blueprint E.4).
REAL_CLIPS = [
    {"id": "CS-HI-005", "file": "CS-HI-005.m4a", "planned_id": "CS-HI-009",
     "condition": "Hindi", "declared": "hi", "language": "hi",
     "sha256": "fc41c1604e09b604346d66c3c358cd7d08b6c025d6d896f105c8bfe9bc78c4e0"},
    {"id": "CS-HI-003", "file": "CS-HI-003.m4a", "planned_id": "CS-HG-009",
     "condition": "Hinglish", "declared": "mixed", "language": "hi",
     "sha256": "2467eba51b314690ae1368a118a26d428ee6dc4ec700c66d6def961e91f09d5d"},
    {"id": "CS-HI-004", "file": "CS-HI-004.m4a", "planned_id": "CS-EN-009",
     "condition": "English", "declared": "en", "language": "en",
     "sha256": "641fdeaa312ced39c512f9f37681f57d3b63c0cc4eb290009c96b647f5d7dd9b"},
]
SYNTHETIC_CLIP = {
    "id": "SYN-HI-LEKHA", "condition": "Hindi, synthetic (macOS Lekha)",
    "declared": "hi", "language": "hi",
    "path": FIXTURE_DIR / "hi_synthetic_complaint.wav",
    "reference": FIXTURE_DIR / "hi_synthetic_complaint.txt",
    "sha256": "1d55c43ee7ad4207106a57d77b2a7df34f12c03a4d0f9ca31517a4b13442a815",
}
TIMING_CLIP_ID = "TIMING-180S"


# --- Small helpers ------------------------------------------------------------

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as handle:
        return handle.getnframes() / float(handle.getframerate())


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def to_16k_wav(source: Path, target: Path) -> None:
    """The CaseSync pipeline's conversion target: 16 kHz mono signed 16-bit PCM."""
    ffmpeg("-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
           "-map_metadata", "-1", str(target))


def read_pcm16_wav(path: str):
    """A 16 kHz mono signed 16-bit WAV as float32 samples in [-1, 1)."""
    import numpy as np
    with wave.open(path, "rb") as handle:
        if (handle.getframerate(), handle.getnchannels(), handle.getsampwidth()) != (16000, 1, 2):
            raise ValueError("expected 16 kHz mono PCM16")
        frames = handle.readframes(handle.getnframes())
    return np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0


def physical_footprint() -> Dict[str, Optional[int]]:
    """
    This process's macOS physical footprint (what Activity Monitor shows as
    Memory), current and lifetime maximum, from proc_pid_rusage
    (RUSAGE_INFO_V4). Unlike RSS it includes Metal (IOAccelerator) memory.
    """
    class RusageInfoV4(ctypes.Structure):
        _fields_ = [("uuid", ctypes.c_uint8 * 16), ("fields", ctypes.c_uint64 * 35)]

    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        info = RusageInfoV4()
        if lib.proc_pid_rusage(os.getpid(), 4, ctypes.byref(info)) != 0:
            return {"current_bytes": None, "lifetime_max_bytes": None}
        # field 7 = ri_phys_footprint, 28 = ri_lifetime_max_phys_footprint
        return {"current_bytes": int(info.fields[7]), "lifetime_max_bytes": int(info.fields[28])}
    except OSError:
        return {"current_bytes": None, "lifetime_max_bytes": None}


def max_rss_bytes() -> int:
    # ru_maxrss is in bytes on macOS (kilobytes on Linux)
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value if sys.platform == "darwin" else value * 1024


# --- Worker: runs one configuration in its own process ----------------------

def worker(config_id: str, plan_path: Path, out_path: Path) -> None:
    from huggingface_hub import snapshot_download

    config = CONFIGS[config_id]
    plan = json.loads(plan_path.read_text())
    record: Dict[str, Any] = {"config": config_id, "clips": []}

    model_path = snapshot_download(config["repo"], revision=config["revision"], local_files_only=True)
    record["model_path_resolved_offline"] = True

    started = time.perf_counter()
    if config["engine"] == "faster-whisper":
        from faster_whisper import WhisperModel
        import_seconds = time.perf_counter() - started
        started = time.perf_counter()
        model = WhisperModel(model_path, device=config["device"], compute_type=config["compute_type"],
                             cpu_threads=config["cpu_threads"], num_workers=1)
        load_seconds = time.perf_counter() - started

        def run(path: str, language: str):
            # faster-whisper 1.2.1's own decoder (decode_audio) calls
            # av.open(..., metadata_errors=...), which PyAV >= 15 rejects, and
            # no older PyAV wheel installs here. The input is already 16 kHz
            # mono PCM16, so it is decoded with the standard library and passed
            # as float32 samples; the decoding is inside the timed region.
            segments, info = model.transcribe(read_pcm16_wav(path), language=language,
                                              **config["transcribe"])
            segments = list(segments)  # the generator does the decoding
            return [
                {"start": s.start, "end": s.end, "text": s.text, "avg_logprob": s.avg_logprob,
                 "no_speech_prob": s.no_speech_prob, "compression_ratio": s.compression_ratio,
                 "words": [{"start": w.start, "end": w.end, "word": w.word,
                            "probability": w.probability} for w in (s.words or [])]}
                for s in segments
            ], {"engine_language": info.language,
                "engine_language_probability": info.language_probability,
                "duration_after_vad": info.duration_after_vad}
    else:
        import mlx.core as mx
        import mlx_whisper
        from mlx_whisper.transcribe import ModelHolder
        import_seconds = time.perf_counter() - started
        started = time.perf_counter()
        ModelHolder.get_model(model_path, mx.float16)  # load_model() evaluates the weights
        load_seconds = time.perf_counter() - started

        def run(path: str, language: str):
            result = mlx_whisper.transcribe(path, path_or_hf_repo=model_path, language=language,
                                            verbose=None, **config["transcribe"])
            return [
                {"start": s["start"], "end": s["end"], "text": s["text"],
                 "avg_logprob": s.get("avg_logprob"), "no_speech_prob": s.get("no_speech_prob"),
                 "compression_ratio": s.get("compression_ratio"),
                 "words": [{"start": w["start"], "end": w["end"], "word": w["word"],
                            "probability": w.get("probability")} for w in s.get("words", [])]}
                for s in result["segments"]
            ], {"engine_language": result.get("language")}

    record["import_seconds"] = import_seconds
    record["load_seconds"] = load_seconds
    record["memory_after_load"] = {"footprint": physical_footprint(), "max_rss_bytes": max_rss_bytes()}

    for clip in plan["clips"]:
        if config["engine"] == "mlx-whisper":
            mx.reset_peak_memory()
        started = time.perf_counter()
        segments, info = run(clip["wav"], clip["language"])
        elapsed = time.perf_counter() - started
        entry = {"id": clip["id"], "transcribe_seconds": elapsed, "segments": segments, **info,
                 "memory_after": {"footprint": physical_footprint(), "max_rss_bytes": max_rss_bytes()}}
        if config["engine"] == "mlx-whisper":
            entry["mlx_peak_bytes"] = int(mx.get_peak_memory())
        record["clips"].append(entry)

    record["memory_final"] = {"footprint": physical_footprint(), "max_rss_bytes": max_rss_bytes()}
    out_path.write_text(json.dumps(record, ensure_ascii=False))


# --- Analysis -----------------------------------------------------------------

DEVANAGARI = [(0x0900, 0x097F), (0xA8E0, 0xA8FF)]
ARABIC = [(0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)]


def _in(ranges, char: str) -> bool:
    code = ord(char)
    return any(low <= code <= high for low, high in ranges)


def script_shares(text: str) -> Dict[str, float]:
    """Share of letter/mark characters in Devanagari, Latin, Arabic script, other."""
    counts = Counter()
    for char in text:
        if not unicodedata.category(char)[0] in "LM":
            continue
        if _in(DEVANAGARI, char):
            counts["devanagari"] += 1
        elif _in(ARABIC, char):
            counts["arabic"] += 1
        elif "LATIN" in unicodedata.name(char, ""):
            counts["latin"] += 1
        else:
            counts["other"] += 1
    total = sum(counts.values()) or 1
    return {key: round(counts[key] / total, 4) for key in ("devanagari", "latin", "arabic", "other")}


def normalize(text: str, fold_nukta: bool = False) -> str:
    """NFC, lower-case, punctuation and symbols removed, whitespace collapsed;
    optionally the nukta (U+093C) removed, so that e.g. ज़/ज compare equal."""
    text = unicodedata.normalize("NFC", text)
    if fold_nukta:
        text = unicodedata.normalize("NFC", unicodedata.normalize("NFD", text).replace("़", ""))
    text = "".join(" " if unicodedata.category(c)[0] in "PS" else c for c in text.lower())
    return re.sub(r"\s+", " ", text).strip()


def max_ngram_repeat(text: str, n: int = 3) -> int:
    words = normalize(text).split()
    grams = Counter(tuple(words[i:i + n]) for i in range(len(words) - n + 1))
    return max(grams.values(), default=0)


def compression_ratio(text: str) -> float:
    data = text.encode("utf-8")
    return len(data) / len(zlib.compress(data)) if data else 0.0


def timestamp_checks(segments: List[Dict[str, Any]], duration: float) -> Dict[str, Any]:
    tolerance = 0.05  # seconds: timestamps are reported at 10-20 ms resolution
    seg_ok = all(s["start"] <= s["end"] for s in segments)
    seg_monotonic = all(b["start"] >= a["start"] for a, b in zip(segments, segments[1:]))
    seg_overlap = sum(1 for a, b in zip(segments, segments[1:]) if b["start"] < a["end"] - tolerance)
    words = [w for s in segments for w in s["words"]]
    words_timed = [w for w in words if w["start"] is not None and w["end"] is not None]
    word_monotonic = all(b["start"] >= a["start"] - tolerance for a, b in zip(words_timed, words_timed[1:]))
    max_end = max((s["end"] for s in segments), default=0.0)
    return {
        "segments": len(segments),
        "empty_segments": sum(1 for s in segments if not s["text"].strip()),
        "segment_start_le_end": seg_ok,
        "segment_starts_monotonic": seg_monotonic,
        "segment_overlaps": seg_overlap,
        "max_segment_end_seconds": round(max_end, 3),
        "within_duration": max_end <= duration + tolerance and min((s["start"] for s in segments), default=0) >= 0,
        "words": len(words),
        "words_with_timestamps": len(words_timed),
        "word_starts_monotonic": word_monotonic,
    }


def analyse_clip(config_id: str, clip: Dict[str, Any], run: Dict[str, Any]) -> Dict[str, Any]:
    text = "".join(s["text"] for s in run["segments"]).strip()
    duration = clip["duration_seconds"]
    result = {
        "clip": clip["id"], "kind": clip["kind"], "condition": clip["condition"],
        "language_forced": clip["language"], "duration_seconds": round(duration, 3),
        "transcribe_seconds": round(run["transcribe_seconds"], 2),
        "rtf": round(run["transcribe_seconds"] / duration, 3),
        "engine_language": run.get("engine_language"),
        "timestamps": timestamp_checks(run["segments"], duration),
        "script": script_shares(text),
        "characters": len(text),
        "max_3gram_repeat": max_ngram_repeat(text),
        "max_segment_compression_ratio": round(max((compression_ratio(s["text"]) for s in run["segments"]),
                                                   default=0.0), 3),
        "segments_no_speech_gt_0_6_and_logprob_lt_minus_1": sum(
            1 for s in run["segments"]
            if (s.get("no_speech_prob") or 0) > 0.6 and (s.get("avg_logprob") or 0) < -1.0),
        "text_sha256": sha256_text(text),
        "footprint_lifetime_max_after_bytes": run["memory_after"]["footprint"]["lifetime_max_bytes"],
    }
    if "duration_after_vad" in run:
        result["duration_after_vad_seconds"] = round(run["duration_after_vad"], 3)
    if "mlx_peak_bytes" in run:
        result["mlx_peak_bytes"] = run["mlx_peak_bytes"]
    if clip.get("reference"):
        import jiwer
        reference = Path(clip["reference"]).read_text(encoding="utf-8")
        result["accuracy_vs_reference"] = {
            "wer": round(jiwer.wer(normalize(reference), normalize(text)), 4),
            "cer": round(jiwer.cer(normalize(reference), normalize(text)), 4),
            "wer_nukta_folded": round(jiwer.wer(normalize(reference, True), normalize(text, True)), 4),
            "cer_nukta_folded": round(jiwer.cer(normalize(reference, True), normalize(text, True)), 4),
            "normalisation": "NFC, lower-case, Unicode P*/S* removed, whitespace collapsed",
        }
    result["_text"] = text  # removed before anything reaches the repository
    return result


# --- Orchestration ----------------------------------------------------------------

def package_versions() -> Dict[str, Optional[str]]:
    names = ["faster-whisper", "ctranslate2", "mlx", "mlx-metal", "mlx-whisper", "huggingface-hub",
             "tokenizers", "av", "onnxruntime", "numpy", "jiwer", "psutil"]
    versions = {}
    for name in names:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = None
    return versions


def environment() -> Dict[str, Any]:
    def sysctl(key: str) -> Optional[str]:
        try:
            return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True).stdout.strip()

    ffmpeg_version = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.splitlines()[0]
    return {
        "date": time.strftime("%Y-%m-%d"),
        "machine": {"chip": sysctl("machdep.cpu.brand_string"), "memory_bytes": int(sysctl("hw.memsize") or 0),
                    "performance_cores": sysctl("hw.perflevel0.physicalcpu"),
                    "efficiency_cores": sysctl("hw.perflevel1.physicalcpu"),
                    "macos": platform.mac_ver()[0], "arch": platform.machine()},
        "python": platform.python_version(),
        "packages": package_versions(),
        "ffmpeg": ffmpeg_version,
        "git": {"commit": git("rev-parse", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
                "working_tree_dirty": bool(git("status", "--porcelain"))},
        "hf_hub_offline_during_measurement": True,
    }


def prepare_clips(audio_root: Optional[Path], workdir: Path, include_real: bool) -> List[Dict[str, Any]]:
    clips: List[Dict[str, Any]] = []
    synthetic = SYNTHETIC_CLIP
    if sha256_file(synthetic["path"]) != synthetic["sha256"]:
        sys.exit(f"{synthetic['path']} does not match its recorded SHA-256; see the fixture README.")
    if include_real:
        real_wavs = {}
        for clip in REAL_CLIPS:
            source = audio_root / clip["file"]
            if not source.is_file():
                sys.exit(f"Missing evaluation recording: {clip['file']} under --audio-root")
            if sha256_file(source) != clip["sha256"]:
                sys.exit(f"{clip['file']} does not match the expected SHA-256 embedded in this "
                         f"benchmark script (REAL_CLIPS): the supplied evaluation audio is not "
                         f"the expected {clip['id']} clip")
            target = workdir / f"{clip['id']}.wav"
            to_16k_wav(source, target)
            real_wavs[clip["id"]] = target
        # 180 s timing clip: all of CS-HI-005 (Hindi), then the start of CS-HI-003 (Hinglish)
        first = real_wavs["CS-HI-005"]
        remaining = TIMING_CLIP_SECONDS - wav_duration(first)
        timing = workdir / f"{TIMING_CLIP_ID}.wav"
        ffmpeg("-i", str(first), "-i", str(real_wavs["CS-HI-003"]), "-filter_complex",
               f"[1:a]atrim=0:{remaining:.6f}[b];[0:a][b]concat=n=2:v=0:a=1",
               "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(timing))
        clips.append({"id": TIMING_CLIP_ID, "kind": "derived", "language": "hi",
                      "condition": f"Hindi + Hinglish timing clip (CS-HI-005 + first {remaining:.3f} s of CS-HI-003)",
                      "wav": str(timing), "duration_seconds": wav_duration(timing)})
    clips.append({"id": synthetic["id"], "kind": "synthetic", "language": synthetic["language"],
                  "condition": synthetic["condition"], "wav": str(synthetic["path"]),
                  "reference": str(synthetic["reference"]),
                  "duration_seconds": wav_duration(synthetic["path"]), "sha256": synthetic["sha256"]})
    if include_real:
        for clip in REAL_CLIPS:
            wav = real_wavs[clip["id"]]
            clips.append({"id": clip["id"], "kind": "real", "language": clip["language"],
                          "condition": f"{clip['condition']} (declared {clip['declared']}; planned {clip['planned_id']})",
                          "wav": str(wav), "duration_seconds": wav_duration(wav),
                          "original_sha256": clip["sha256"]})
    return clips


def model_info(config: Dict[str, Any]) -> Dict[str, Any]:
    from huggingface_hub import snapshot_download
    path = Path(snapshot_download(config["repo"], revision=config["revision"], local_files_only=True))
    files = {p.name: p.stat().st_size for p in path.iterdir() if p.is_file()}
    return {"repo": config["repo"], "revision": config["revision"], "files_bytes": files,
            "weights_bytes": sum(v for k, v in files.items() if k.endswith((".bin", ".safetensors")))}


def pairwise_agreement(per_config_texts: Dict[str, Dict[str, str]]) -> List[Dict[str, Any]]:
    """CER between two engines' outputs on the same clip. Agreement, not accuracy."""
    import jiwer
    rows = []
    for a, b in itertools.combinations(sorted(per_config_texts), 2):
        for clip_id in per_config_texts[a]:
            if clip_id in per_config_texts[b]:
                rows.append({"clip": clip_id, "a": a, "b": b, "cer_a_vs_b": round(
                    jiwer.cer(normalize(per_config_texts[a][clip_id]), normalize(per_config_texts[b][clip_id])), 4)})
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--download", action="store_true", help="download the pinned models, then exit")
    parser.add_argument("--audio-root", type=Path, help="folder holding CS-HI-003/004/005.m4a")
    parser.add_argument("--results-dir", type=Path, help="repository results folder (metrics only)")
    parser.add_argument("--private-dir", type=Path, help="local folder for real-recording transcripts")
    parser.add_argument("--configs", default=",".join(CONFIGS), help="comma-separated configuration ids")
    parser.add_argument("--synthetic-only", action="store_true", help="skip the real recordings")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--plan", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--out", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.worker:
        worker(args.worker, args.plan, args.out)
        return

    if args.download:
        from huggingface_hub import snapshot_download
        for config in CONFIGS.values():
            print(config["repo"], snapshot_download(config["repo"], revision=config["revision"]))
        return

    include_real = not args.synthetic_only
    if args.results_dir is None or (include_real and (args.audio_root is None or args.private_dir is None)):
        parser.error("--results-dir is required; --audio-root and --private-dir unless --synthetic-only")
    config_ids = [c for c in args.configs.split(",") if c]
    for config_id in config_ids:
        if config_id not in CONFIGS:
            parser.error(f"unknown configuration {config_id}")
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            sys.exit(f"{tool} not found on PATH")

    results_dir = args.results_dir.resolve()
    results_dir.mkdir(parents=True, exist_ok=True)
    private_dir = args.private_dir.expanduser().resolve() if include_real else None
    if private_dir is not None:
        if private_dir == REPO_ROOT or REPO_ROOT in private_dir.parents:
            sys.exit("--private-dir must be outside the repository")
        private_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    summary: Dict[str, Any] = {"environment": environment(), "time_limit_seconds": TIME_LIMIT_SECONDS,
                               "configs": {}, "failures": {}}
    texts: Dict[str, Dict[str, str]] = {}
    workdir = Path(tempfile.mkdtemp(prefix="casesync-asr-bench-"))
    os.chmod(workdir, 0o700)
    try:
        clips = prepare_clips(args.audio_root.expanduser() if include_real else None, workdir, include_real)
        plan_path = workdir / "plan.json"
        plan_path.write_text(json.dumps({"clips": clips}))
        summary["clips"] = [{k: (round(v, 3) if isinstance(v, float) else v) for k, v in c.items()
                             if k not in ("wav", "reference")} for c in clips]

        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
        for config_id in config_ids:
            config = CONFIGS[config_id]
            out_path = workdir / f"{config_id}.json"
            print(f"[{config_id}] running ...", flush=True)
            wall = time.perf_counter()
            proc = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--worker", config_id,
                                   "--plan", str(plan_path), "--out", str(out_path)],
                                  env=env, capture_output=True, text=True)
            wall = time.perf_counter() - wall
            if proc.returncode != 0 or not out_path.exists():
                # Only the exception line: worker output never contains transcript text
                last = [line for line in proc.stderr.splitlines() if line.strip()][-1:] or ["(no output)"]
                summary["failures"][config_id] = {"returncode": proc.returncode, "error": last[0][:500]}
                print(f"[{config_id}] FAILED: {last[0][:500]}", flush=True)
                continue
            run = json.loads(out_path.read_text())
            clip_by_id = {c["id"]: c for c in clips}
            analysed = [analyse_clip(config_id, clip_by_id[r["id"]], r) for r in run["clips"]]
            texts[config_id] = {a["clip"]: a["_text"] for a in analysed}

            for clip_run, result in zip(run["clips"], analysed):
                text = result.pop("_text")
                payload = {"config": config_id, "clip": result["clip"], "text": text,
                           "segments": clip_run["segments"]}
                if result["kind"] == "synthetic":
                    target = results_dir / "synthetic_transcripts" / f"{config_id}.json"
                    target.parent.mkdir(exist_ok=True)
                    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1))
                else:
                    target = private_dir / config_id / f"{result['clip']}.json"
                    target.parent.mkdir(exist_ok=True, mode=0o700)
                    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1))

            timing = next((a for a in analysed if a["clip"] == TIMING_CLIP_ID), None)
            summary["configs"][config_id] = {
                "label": config["label"], "engine": config["engine"], "device": config["device"],
                "compute_type": config["compute_type"], "cpu_threads": config.get("cpu_threads"),
                "transcribe_settings": config["transcribe"], "model": model_info(config),
                "import_seconds": round(run["import_seconds"], 2), "load_seconds": round(run["load_seconds"], 2),
                "worker_wall_seconds": round(wall, 1),
                "memory": {
                    "footprint_after_load_bytes": run["memory_after_load"]["footprint"]["current_bytes"],
                    "footprint_lifetime_max_bytes": run["memory_final"]["footprint"]["lifetime_max_bytes"],
                    "max_rss_bytes": run["memory_final"]["max_rss_bytes"],
                    "mlx_peak_bytes_max": max((a.get("mlx_peak_bytes", 0) for a in analysed), default=None) or None,
                },
                "word_timestamps_available": all(a["timestamps"]["words"] > 0 and
                                                 a["timestamps"]["words"] == a["timestamps"]["words_with_timestamps"]
                                                 for a in analysed),
                "three_minute_check": None if timing is None else {
                    "clip_seconds": timing["duration_seconds"],
                    "transcribe_seconds": timing["transcribe_seconds"],
                    "load_plus_transcribe_seconds": round(run["load_seconds"] + timing["transcribe_seconds"], 2),
                    "meets_limit_transcribe_only": timing["transcribe_seconds"] <= TIME_LIMIT_SECONDS,
                    "meets_limit_including_load": run["load_seconds"] + timing["transcribe_seconds"] <= TIME_LIMIT_SECONDS,
                },
                "clips": analysed,
            }
            print(f"[{config_id}] done in {wall:.0f} s: load {run['load_seconds']:.1f} s; " + "; ".join(
                f"{a['clip']} rtf {a['rtf']:.2f}" for a in analysed), flush=True)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    summary["engine_agreement_cer"] = pairwise_agreement(texts)
    (results_dir / "results.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(f"Wrote {results_dir / 'results.json'}")


if __name__ == "__main__":
    main()
