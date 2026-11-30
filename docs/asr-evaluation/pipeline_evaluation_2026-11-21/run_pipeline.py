"""End-to-end CaseSync evaluation driver (isolated storage, real services).

Run from backend/ with DATABASE_URL / UPLOAD_DIR / PDF_OUTPUT_DIR pointed at
the scratch dir. Never prints secrets; transcripts are synthetic.
"""
import hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path

SCRATCH = Path(os.environ["EVAL_SCRATCH"])
INCOMING = Path.home() / "CaseSync-ASR-Evaluation" / "incoming"
FILES = ["CS-HI-003.m4a", "CS-HI-004.m4a", "CS-HI-005.m4a"]
OUT = SCRATCH / "results"
OUT.mkdir(parents=True, exist_ok=True)

sys.path.insert(0, os.getcwd())
from core.config import settings  # noqa: E402

assert str(SCRATCH) in settings.DATABASE_URL
assert settings.UPLOAD_DIR.startswith(str(SCRATCH))
assert settings.PDF_OUTPUT_DIR.startswith(str(SCRATCH))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


# 1. Copy originals (read-only use); hash before/after
work = SCRATCH / "audio_copies"
work.mkdir(exist_ok=True)
meta = {}
for f in FILES:
    src = INCOMING / f
    h = sha(src)
    shutil.copy2(src, work / f)
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(work / f)],
        capture_output=True, text=True, check=True).stdout)
    a = next(s for s in probe["streams"] if s["codec_type"] == "audio")
    meta[f] = {"sha256": h, "size_bytes": src.stat().st_size,
               "duration_s": float(probe["format"]["duration"]),
               "codec": a.get("codec_name"), "sample_rate": a.get("sample_rate"),
               "channels": a.get("channels"), "bit_rate": probe["format"].get("bit_rate")}

# 2. Isolated schema (scratch DB only)
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
cfg = Config("alembic.ini")
cfg.set_main_option("sqlalchemy.url", settings.DATABASE_URL)
command.upgrade(cfg, "head")

# 3. Drive the real app
from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402

results = {}
with TestClient(app, raise_server_exceptions=False) as c:
    for f in FILES:
        r = {"audio": meta[f], "timings_s": {}, "errors": []}
        t = time.perf_counter()
        with open(work / f, "rb") as fh:
            resp = c.post("/api/upload/audio", files={"file": (f, fh, "audio/mp4")})
        r["timings_s"]["upload_asr"] = round(time.perf_counter() - t, 2)
        r["upload_status"] = resp.status_code
        up = resp.json()
        r["upload"] = up
        if resp.status_code != 200:
            r["errors"].append(f"upload {resp.status_code}: {up}")
            results[f] = r
            continue
        cid = str(up["case_id"])
        r["transcript_detail"] = c.get(f"/api/upload/transcript/{cid}").json()

        t = time.perf_counter()
        resp = c.post(f"/api/ner/extract/{cid}")
        r["timings_s"]["extraction"] = round(time.perf_counter() - t, 2)
        r["extract_status"] = resp.status_code
        r["entities"] = resp.json()
        if resp.status_code != 200:
            r["errors"].append(f"extract {resp.status_code}")

        t = time.perf_counter()
        resp = c.post(f"/api/fir/generate/{cid}")
        r["timings_s"]["fir_generation"] = round(time.perf_counter() - t, 2)
        r["fir_status"] = resp.status_code
        fir = resp.json()
        r["fir"] = fir
        if resp.status_code == 200:
            (OUT / f"{f[:-4]}_fir.txt").write_text(fir["fir_content"])
        else:
            r["errors"].append(f"fir {resp.status_code}")
        r["fir_draft_get"] = c.get(f"/api/fir/draft/{cid}").json()
        # Human-review gate: try approving without review (must be refused)
        ar = c.put(f"/api/review/status/{cid}", json={"status": "APPROVED"})
        r["approve_without_review"] = {"status": ar.status_code, "detail": ar.json().get("detail")}
        results[f] = r
        (OUT / f"{f[:-4]}_transcript.txt").write_text(up["transcript"])

# 4. Originals untouched?
for f in FILES:
    results[f]["original_unchanged"] = sha(INCOMING / f) == meta[f]["sha256"]

(OUT / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False, default=str))
for f, r in results.items():
    print(f, r.get("upload_status"), r.get("extract_status"), r.get("fir_status"),
          r["timings_s"], "lang=", r.get("upload", {}).get("detected_language"),
          "orig_unchanged=", r["original_unchanged"], r["errors"])
