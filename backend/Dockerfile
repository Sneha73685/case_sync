# ── Backend Dockerfile ──────────────────────────────────────────────────────
# Uses Python 3.11.18-slim. Torch is installed CPU-only to keep the image lean.
# Every Python package version comes from constraints.txt (the committed
# lock, shared with CI), so a rebuild installs the same versions.
# The HuggingFace NER model is not in the image and is never downloaded at run
# time: provision it once into the hf_cache volume (README, "Docker"):
#   docker compose run --rm backend python provision_models.py
# ─────────────────────────────────────────────────────────────────────────────

FROM python:3.11.18-slim

# System deps needed by psycopg2-binary and reportlab, and ffmpeg (C7):
# the Debian package provides both ffprobe, which checks every uploaded
# recording (without it uploads are refused with 503), and ffmpeg, which
# converts accepted recordings to 16 kHz mono WAV before transcription
# (without it processing fails with audio_tools_unavailable). Both are found
# on PATH, so FFPROBE_PATH and FFMPEG_PATH stay unset. The build fails if
# either is missing.
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        libffi-dev \
        libssl-dev \
        fonts-dejavu-core \
        ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && ffprobe -version > /dev/null \
    && ffmpeg -version > /dev/null

WORKDIR /app

# Install Python deps first (layer cache-friendly)
COPY requirements.txt constraints.txt ./

# Install CPU-only torch separately to avoid pulling the CUDA wheel (saves ~2 GB).
# Its version (2.6.0+cpu) is the one in constraints.txt. Transformers 5
# requires torch >= 2.6: below that it disables PyTorch and the NER model
# cannot load (extraction falls back to the rules). --no-deps: torch's own
# dependencies come from PyPI in the next step, at their locked versions.
RUN pip install --no-cache-dir --no-deps -c constraints.txt torch \
        --index-url https://download.pytorch.org/whl/cpu

# Everything else at the locked versions (including NumPy 1.26.4, the version
# this image is validated with); pip check fails the build on any conflict.
RUN pip install --no-cache-dir -r requirements.txt -c constraints.txt \
    && pip check

# Copy application source
COPY . .

# All persistent application data (SQLite DB, uploaded audio, generated PDFs)
# lives under /app/data, which is the ONLY path that should be mounted as a
# data volume. Never mount a volume over /app itself: it would hide the code
# shipped in the image behind a stale copy.
ENV DATABASE_URL=sqlite:////app/data/casesync.db \
    UPLOAD_DIR=/app/data/uploads \
    PDF_OUTPUT_DIR=/app/data/pdfs
RUN mkdir -p /app/data/uploads /app/data/pdfs

# HuggingFace model cache — mount as a volume to persist across rebuilds
ENV HF_HOME=/app/.hf_cache \
    TRANSFORMERS_CACHE=/app/.hf_cache
RUN mkdir -p /app/.hf_cache

EXPOSE 8000

# Run with uvicorn; DEBUG is controlled by the .env / compose env vars.
# The server never creates tables or migrates: it refuses to start unless the
# database is at the newest migration revision. Create or upgrade it first,
# as an explicit one-off: docker compose run --rm backend alembic upgrade head
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
