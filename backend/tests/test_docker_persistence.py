"""Docker storage layout: data persists, code is never hidden by a volume."""

import re
from pathlib import PurePosixPath

import yaml

from conftest import BACKEND_DIR, REPO_DIR

APP_DIR = PurePosixPath("/app")


def load():
    compose = yaml.safe_load((REPO_DIR / "docker-compose.yml").read_text())
    backend = compose["services"]["backend"]
    mounts = {}
    for entry in backend["volumes"]:
        source, target = str(entry).split(":")[:2]
        mounts[PurePosixPath(target)] = source
    return compose, backend, mounts


def mount_for(path: PurePosixPath, mounts):
    return next((m for m in mounts if path == m or m in path.parents), None)


def test_no_volume_is_mounted_over_the_application_code():
    _, _, mounts = load()
    assert APP_DIR not in mounts
    for target in mounts:
        assert APP_DIR in target.parents, target


def test_database_uploads_and_pdfs_are_on_a_named_volume():
    compose, backend, mounts = load()
    env = backend["environment"]

    db_match = re.fullmatch(r"sqlite:////(.+)", env["DATABASE_URL"])
    assert db_match, "SQLite path must be absolute (four slashes)"
    paths = {
        "database": PurePosixPath("/" + db_match.group(1)),
        "uploads": PurePosixPath(env["UPLOAD_DIR"]),
        "pdfs": PurePosixPath(env["PDF_OUTPUT_DIR"]),
    }

    used = set()
    for name, path in paths.items():
        mount = mount_for(path, mounts)
        assert mount is not None, f"{name} ({path}) is not on a persistent volume"
        source = mounts[mount]
        assert source in compose["volumes"], f"{source} must be a declared named volume"
        used.add(mount)
    assert len(used) == 1  # one data volume, one storage location


def test_volume_mounts_do_not_overlap():
    _, _, mounts = load()
    targets = list(mounts)
    for a in targets:
        for b in targets:
            assert a == b or a not in b.parents, f"{b} is nested inside {a}"


def test_dockerfile_defaults_match_compose_storage_paths():
    _, backend, _ = load()
    dockerfile = (BACKEND_DIR / "Dockerfile").read_text()
    env = backend["environment"]
    for key in ("DATABASE_URL", "UPLOAD_DIR", "PDF_OUTPUT_DIR"):
        assert f"{key}={env[key]}" in dockerfile, key
    assert "mkdir -p /app/data/uploads /app/data/pdfs" in dockerfile


def test_secrets_and_local_data_are_not_copied_into_the_image():
    ignored = (BACKEND_DIR / ".dockerignore").read_text().split()
    for pattern in (".env", "*.db", "uploads/", "pdfs/"):
        assert pattern in ignored, pattern
    compose_text = (REPO_DIR / "docker-compose.yml").read_text()
    assert "DEEPGRAM_API_KEY: ${DEEPGRAM_API_KEY:-}" in compose_text  # never hard-coded
