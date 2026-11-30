"""
Liveness, readiness and the entity-model status (/health, /health/ready,
PretrainedNER.status), in ordinary CI.

No model, no network: every test uses a synthetic Hugging Face cache in a
temporary folder (small stand-in files at the pinned revision), with every
socket connection refused. Where the point is that nothing is loaded,
``transformers`` is made unimportable, so any attempt to build the pipeline
fails the test. Model *loading* is faked (a pipeline function that succeeds
or raises); the cache lookup is the real huggingface_hub one.
"""

import hashlib
import json
import os
import socket
import stat
import sys
import types

import pytest

import main
from services.extraction import ner
from services.extraction.ner import (ENGLISH_MODEL, ENGLISH_MODEL_FILES, ENGLISH_MODEL_REVISION,
                                     PretrainedNER)

constants = pytest.importorskip("huggingface_hub.constants")

REPO_DIR = "models--dslim--bert-base-NER"
OTHER_REVISION = "3453501e45dd6876165d3b59ea3e5f1d7cafabde"
STATUS_KEYS = {"capability", "model_id", "pinned_revision", "status", "provisioned", "load_attempted",
               "loaded", "fallback_active", "diagnostic_code"}


def _refuse(*args, **kwargs):
    raise AssertionError("network access attempted")


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    """An empty synthetic hub cache as the default cache; network refused."""
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    return tmp_path


@pytest.fixture()
def no_transformers(monkeypatch):
    """Importing transformers fails: nothing may build the pipeline."""
    monkeypatch.setitem(sys.modules, "transformers", None)


def fake_loader(monkeypatch, pipeline):
    module = types.ModuleType("transformers")
    module.pipeline = pipeline
    monkeypatch.setitem(sys.modules, "transformers", module)


def write_snapshot(cache, revision=ENGLISH_MODEL_REVISION, names=ENGLISH_MODEL_FILES):
    snapshot = cache / REPO_DIR / "snapshots" / revision
    snapshot.mkdir(parents=True, exist_ok=True)
    for name in names:
        (snapshot / name).write_text(f"synthetic {name}")
    return snapshot


def tree(path):
    return {str(p.relative_to(path)): (p.stat().st_mode, p.read_bytes() if p.is_file() else None)
            for p in sorted(path.rglob("*"))}


# --------------------------------------------------------------- PretrainedNER.status

def test_provisioned_but_not_loaded_is_available_and_status_loads_nothing(cache, no_transformers):
    write_snapshot(cache)
    adapter = PretrainedNER()
    status = adapter.status()
    assert set(status) == STATUS_KEYS
    assert status == {"capability": "entity_model", "model_id": ENGLISH_MODEL,
                      "pinned_revision": ENGLISH_MODEL_REVISION, "status": "available",
                      "provisioned": True, "load_attempted": False, "loaded": False,
                      "fallback_active": False, "diagnostic_code": None}
    assert adapter.ner_pipeline is None and adapter._model_load_attempted is False


def test_a_loaded_model_is_loaded(cache, no_transformers):
    adapter = PretrainedNER()
    adapter.ner_pipeline = lambda text: []
    status = adapter.status()
    assert (status["status"], status["loaded"], status["provisioned"], status["fallback_active"],
            status["diagnostic_code"]) == ("loaded", True, True, False, None)


def test_an_absent_model_is_unavailable_with_the_rules_as_fallback(cache, no_transformers):
    status = PretrainedNER().status()
    assert (status["status"], status["provisioned"], status["loaded"], status["fallback_active"],
            status["diagnostic_code"]) == ("unavailable", False, False, True, "model_not_provisioned")


def test_an_incomplete_snapshot_is_not_provisioned(cache, no_transformers):
    write_snapshot(cache, names=[n for n in ENGLISH_MODEL_FILES if n != "model.safetensors"])
    status = PretrainedNER().status()
    assert (status["status"], status["provisioned"], status["diagnostic_code"]) == (
        "unavailable", False, "model_not_provisioned")


def test_another_cached_revision_is_not_the_pinned_model(cache, no_transformers):
    write_snapshot(cache, revision=OTHER_REVISION)
    (cache / REPO_DIR / "refs").mkdir()
    (cache / REPO_DIR / "refs" / "main").write_text(OTHER_REVISION)
    status = PretrainedNER().status()
    assert (status["status"], status["provisioned"], status["diagnostic_code"]) == (
        "unavailable", False, "model_not_provisioned")


def synthetic_manifest(monkeypatch):
    """The pinned manifest replaced by the hashes of write_snapshot's stand-in files."""
    manifest = {}
    for name in ENGLISH_MODEL_FILES:
        data = f"synthetic {name}".encode()
        manifest[name] = (len(data), hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(ner, "ENGLISH_MODEL_MANIFEST", manifest)
    return manifest


def test_files_matching_the_manifest_are_loaded(cache, monkeypatch):
    write_snapshot(cache)
    synthetic_manifest(monkeypatch)
    built = []
    fake_loader(monkeypatch, lambda *a, **k: built.append(k) or (lambda text: []))
    adapter = PretrainedNER()
    assert adapter.get_pipeline() is not None and len(built) == 1
    assert adapter.status()["status"] == "loaded"


@pytest.mark.parametrize("damage", ["altered byte", "truncated", "missing"])
def test_files_that_differ_from_the_pinned_revision_are_never_loaded(cache, monkeypatch, caplog, damage):
    """Altered weights would load silently (Compose validation, corrupt-data
    case): the files are checked against the manifest before loading."""
    snapshot = write_snapshot(cache)
    synthetic_manifest(monkeypatch)
    target = snapshot / "model.safetensors"
    if damage == "altered byte":
        target.write_text("synthetic model.safetensorX")       # same size
    elif damage == "truncated":
        target.write_text("synthetic")
    else:
        os.chmod(target, 0o600)
        target.unlink()
    fake_loader(monkeypatch, lambda *a, **k: pytest.fail("a model with altered files was built"))
    adapter = PretrainedNER()
    assert adapter.find("Asha Verma", "en") == []
    status = adapter.status()
    # Without a cached file listing the lookup returns the folder and the file
    # check refuses it; with one (a provisioned volume) a missing file is
    # already refused by the lookup, as model_not_provisioned
    assert (status["status"], status["fallback_active"], status["diagnostic_code"]) == (
        "failed", True, "model_integrity_failed")
    assert "rule-based extraction only" in caplog.text and str(cache) not in caplog.text


def test_the_runtime_and_provisioning_share_one_manifest():
    import provision_models
    assert provision_models.REQUIRED_FILES is ner.ENGLISH_MODEL_MANIFEST
    assert set(ner.ENGLISH_MODEL_MANIFEST) == set(ENGLISH_MODEL_FILES)


def test_a_failed_load_of_a_provisioned_model_is_failed_without_its_message(cache, monkeypatch):
    write_snapshot(cache)
    synthetic_manifest(monkeypatch)

    def broken(*args, **kwargs):
        raise ValueError(f"cannot read {cache}/secret-path token=abc123")
    fake_loader(monkeypatch, broken)
    adapter = PretrainedNER()
    assert adapter.find("Asha Verma", "en") == []          # the rules-only fallback
    status = adapter.status()
    assert (status["status"], status["provisioned"], status["load_attempted"], status["loaded"],
            status["fallback_active"], status["diagnostic_code"]) == (
        "failed", True, True, False, True, "model_load_failed")
    assert "secret-path" not in json.dumps(status) and str(cache) not in json.dumps(status)


def test_a_load_without_the_model_is_failed_as_not_provisioned(cache, monkeypatch):
    fake_loader(monkeypatch, lambda *a, **k: pytest.fail("pipeline built without the model"))
    adapter = PretrainedNER()
    assert adapter.get_pipeline() is None
    status = adapter.status()
    assert (status["status"], status["fallback_active"], status["diagnostic_code"]) == (
        "failed", True, "model_not_provisioned")


def test_missing_transformers_is_reported(cache, no_transformers):
    write_snapshot(cache)
    adapter = PretrainedNER()
    assert adapter.get_pipeline() is None
    assert adapter.status()["diagnostic_code"] == "transformers_unavailable"


def test_status_works_on_a_read_only_cache_and_writes_nothing(cache, no_transformers):
    write_snapshot(cache)
    before = tree(cache)
    paths = sorted(cache.rglob("*"), reverse=True) + [cache]
    for p in paths:
        os.chmod(p, stat.S_IRUSR | (stat.S_IXUSR if p.is_dir() else 0))
    try:
        assert PretrainedNER().status()["status"] == "available"
    finally:
        for p in paths:
            os.chmod(p, stat.S_IRWXU)
    after = tree(cache)
    assert {k: v[1] for k, v in after.items()} == {k: v[1] for k, v in before.items()}


# --------------------------------------------------------------- /health and /health/ready

def test_health_reports_the_entity_model_and_stays_healthy_without_it(anon_client, cache, monkeypatch,
                                                                      no_transformers):
    # conftest's _isolation marks the shared adapter as attempted-and-unavailable
    body = anon_client.get("/health").json()
    assert body["status"] == "healthy"
    assert set(body["entity_model"]) == STATUS_KEYS
    assert body["entity_model"]["fallback_active"] is True
    assert body["entity_model"]["diagnostic_code"] == "model_not_provisioned"
    assert str(cache) not in json.dumps(body)


def test_health_never_loads_the_model(anon_client, cache, monkeypatch, no_transformers):
    write_snapshot(cache)
    monkeypatch.setattr(ner.pretrained_ner, "_model_load_attempted", False)
    for _ in range(3):
        status = anon_client.get("/health").json()["entity_model"]
    assert status["status"] == "available" and status["load_attempted"] is False
    assert ner.pretrained_ner._model_load_attempted is False and ner.pretrained_ner.ner_pipeline is None
    assert "snapshots" not in json.dumps(status) and str(cache) not in json.dumps(status)


def test_health_reports_a_loaded_model(anon_client, cache, monkeypatch):
    monkeypatch.setattr(ner.pretrained_ner, "ner_pipeline", lambda text: [])
    assert anon_client.get("/health").json()["entity_model"]["status"] == "loaded"


def test_readiness_checks_the_database_only(anon_client, cache, no_transformers):
    response = anon_client.get("/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "database": "ok"}


def test_readiness_fails_without_disclosing_why(anon_client, monkeypatch, caplog):
    from database import SchemaRevisionError

    def failing():
        raise SchemaRevisionError("The database file /srv/secret/casesync.db does not exist")
    monkeypatch.setattr(main, "verify_schema_revision", failing)
    response = anon_client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "database": "unavailable"}
    assert "secret" not in response.text and "secret" not in caplog.text
    assert "SchemaRevisionError" in caplog.text
    assert anon_client.get("/health").json()["status"] == "healthy"   # liveness is unaffected


# --------------------------------------------------------------- the real pinned model (opt-in)

@pytest.mark.slow
def test_the_real_pinned_model_is_available_then_loaded(monkeypatch):
    """--run-slow, with the model provisioned: status before and after a real load, offline."""
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)
    adapter = PretrainedNER()
    before = adapter.status()
    if not before["provisioned"]:
        pytest.fail("the pinned model is not provisioned: python provision_models.py (from backend/)")
    assert (before["status"], before["load_attempted"]) == ("available", False)
    assert adapter.get_pipeline() is not None
    after = adapter.status()
    assert (after["status"], after["loaded"], after["fallback_active"], after["diagnostic_code"]) == (
        "loaded", True, False, None)
