"""
NER model provisioning (backend/provision_models.py), in ordinary CI.

No network and no real model: every test uses a synthetic Hugging Face cache
in a temporary folder with small stand-in files and a manifest of their
hashes. The cache lookup is the real huggingface_hub one (local files only);
the Hub's commit lookup and the download are fakes that record their calls.
The real cache is verified by tests/test_ner_golden_integration.py
(--run-slow).
"""

import hashlib
import json
import re

import pytest

import provision_models
from provision_models import REQUIRED_FILES, ProvisioningError, provision, verify
from services.extraction.ner import ENGLISH_MODEL, ENGLISH_MODEL_FILES, ENGLISH_MODEL_REVISION

constants = pytest.importorskip("huggingface_hub.constants")

REPO_DIR = "models--dslim--bert-base-NER"
OTHER_REVISION = "3453501e45dd6876165d3b59ea3e5f1d7cafabde"  # a real, older commit of the repo
CONTENT = {name: f"synthetic {name}\n".encode() for name in REQUIRED_FILES}
MANIFEST = {name: (len(data), hashlib.sha256(data).hexdigest()) for name, data in CONTENT.items()}


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    """An empty synthetic hub cache, used as the default cache; Hub not offline."""
    monkeypatch.setattr(constants, "HF_HUB_CACHE", str(tmp_path))
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", False)
    return tmp_path


def write_snapshot(cache, revision, names=tuple(CONTENT), content=CONTENT):
    snapshot = cache / REPO_DIR / "snapshots" / revision
    snapshot.mkdir(parents=True, exist_ok=True)
    for name in names:
        (snapshot / name).write_bytes(content[name])
    return snapshot


def tree(path):
    return {str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()}


class FakeHub:
    """The Hub's commit lookup and snapshot_download, recording their calls."""

    def __init__(self, cache, commit=ENGLISH_MODEL_REVISION, stored_as=ENGLISH_MODEL_REVISION):
        self.cache, self.commit, self.stored_as = cache, commit, stored_as
        self.lookups, self.downloads = [], []

    def resolve_commit(self, repo, revision):
        self.lookups.append((repo, revision))
        return self.commit

    def download(self, repo, **kwargs):
        self.downloads.append((repo, kwargs))
        return str(write_snapshot(self.cache, self.stored_as, names=kwargs["allow_patterns"]))


# --------------------------------------------------------------- manifest

def test_the_manifest_is_the_model_and_tokenizer_files_of_the_pinned_commit():
    assert re.fullmatch(r"[0-9a-f]{40}", ENGLISH_MODEL_REVISION)
    assert provision_models.MODEL_LABEL == f"{ENGLISH_MODEL}@{ENGLISH_MODEL_REVISION}"
    assert set(REQUIRED_FILES) == set(ENGLISH_MODEL_FILES) == {
        "config.json", "model.safetensors", "vocab.txt", "tokenizer_config.json",
        "special_tokens_map.json", "added_tokens.json"}
    assert REQUIRED_FILES["model.safetensors"][0] == 433292294
    for size, sha256 in REQUIRED_FILES.values():
        assert size > 0 and re.fullmatch(r"[0-9a-f]{64}", sha256)


# --------------------------------------------------------------- verification (never contacts the Hub)

def test_the_exact_revision_is_verified(cache):
    snapshot = write_snapshot(cache, ENGLISH_MODEL_REVISION)
    assert verify(MANIFEST) == str(snapshot)


def test_a_missing_cache_fails(cache):
    with pytest.raises(ProvisioningError, match="not in the local cache"):
        verify(MANIFEST)


def test_an_incomplete_snapshot_fails_naming_the_missing_file(cache):
    write_snapshot(cache, ENGLISH_MODEL_REVISION, names=[n for n in CONTENT if n != "model.safetensors"])
    with pytest.raises(ProvisioningError, match="model.safetensors: missing"):
        verify(MANIFEST)


def test_an_altered_file_fails(cache):
    altered = dict(CONTENT, **{"vocab.txt": CONTENT["vocab.txt"].upper()})  # same size
    write_snapshot(cache, ENGLISH_MODEL_REVISION, content=altered)
    with pytest.raises(ProvisioningError, match="vocab.txt: SHA-256 differs"):
        verify(MANIFEST)


def write_tree_listing(cache, names):
    """The per-commit file listing huggingface_hub >= 2.5 caches on download."""
    trees = cache / REPO_DIR / "trees"
    trees.mkdir(parents=True, exist_ok=True)
    files = {name: {"size": 1, "blob_id": "0" * 40} for name in names}
    (trees / f"{ENGLISH_MODEL_REVISION}.json").write_text(json.dumps({"format_version": 1, "files": files}))


def test_a_snapshot_listed_with_files_never_downloaded_is_still_found(cache):
    """A provisioned cache lists the whole commit (18 files, including other
    weight formats) but holds only the required files: the lookup asks for
    those only (a lookup of the whole snapshot raises IncompleteSnapshotError)."""
    snapshot = write_snapshot(cache, ENGLISH_MODEL_REVISION)
    write_tree_listing(cache, list(CONTENT) + ["pytorch_model.bin", "tf_model.h5", "onnx/model.onnx"])
    assert verify(MANIFEST) == str(snapshot)


def test_a_required_file_missing_from_a_listed_snapshot_fails(cache):
    write_snapshot(cache, ENGLISH_MODEL_REVISION, names=[n for n in CONTENT if n != "vocab.txt"])
    write_tree_listing(cache, list(CONTENT) + ["pytorch_model.bin"])
    with pytest.raises(ProvisioningError, match="not in the local cache"):
        verify(MANIFEST)


def test_a_cache_with_only_another_revision_fails_and_that_revision_is_not_used(cache):
    write_snapshot(cache, OTHER_REVISION)
    (cache / REPO_DIR / "refs").mkdir()
    (cache / REPO_DIR / "refs" / "main").write_text(OTHER_REVISION)
    with pytest.raises(ProvisioningError, match="not in the local cache"):
        verify(MANIFEST)


# --------------------------------------------------------------- provisioning

def test_provisioning_downloads_only_the_pinned_commit_and_verifies_it(cache):
    hub = FakeHub(cache)
    snapshot, downloaded = provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)
    assert downloaded is True
    assert snapshot == str(cache / REPO_DIR / "snapshots" / ENGLISH_MODEL_REVISION)
    assert hub.lookups == [(ENGLISH_MODEL, ENGLISH_MODEL_REVISION)]
    assert hub.downloads == [(ENGLISH_MODEL, {"revision": ENGLISH_MODEL_REVISION,
                                              "allow_patterns": sorted(MANIFEST)})]


def test_a_rerun_is_verified_without_contacting_the_hub(cache):
    hub = FakeHub(cache)
    provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)
    before = tree(cache)
    snapshot, downloaded = provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)
    assert downloaded is False and len(hub.lookups) == len(hub.downloads) == 1
    assert tree(cache) == before


def test_an_incomplete_snapshot_is_completed(cache):
    write_snapshot(cache, ENGLISH_MODEL_REVISION, names=["config.json"])
    hub = FakeHub(cache)
    snapshot, downloaded = provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)
    assert downloaded is True and verify(MANIFEST) == snapshot


def test_provisioning_never_changes_or_deletes_unrelated_cache_content(cache):
    write_snapshot(cache, OTHER_REVISION)
    other_model = cache / "models--someone--other-model" / "snapshots" / ("1" * 40)
    other_model.mkdir(parents=True)
    (other_model / "weights.bin").write_bytes(b"unrelated")
    (cache / "CACHEDIR.TAG").write_text("Signature: unrelated")
    before = tree(cache)
    hub = FakeHub(cache)
    provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)
    after = tree(cache)
    assert {k: v for k, v in after.items() if k in before} == before
    assert set(after) - set(before) == {f"{REPO_DIR}/snapshots/{ENGLISH_MODEL_REVISION}/{n}" for n in MANIFEST}


def test_a_hub_answer_for_another_commit_downloads_nothing(cache):
    hub = FakeHub(cache, commit=OTHER_REVISION)
    with pytest.raises(ProvisioningError, match="another commit"):
        provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)
    assert hub.downloads == [] and not (cache / REPO_DIR).exists()


def test_a_download_stored_as_another_revision_fails(cache):
    hub = FakeHub(cache, stored_as=OTHER_REVISION)
    with pytest.raises(ProvisioningError, match="another revision"):
        provision(MANIFEST, resolve_commit=hub.resolve_commit, download=hub.download)


def test_a_download_with_wrong_content_fails_verification(cache):
    hub = FakeHub(cache)
    wrong = dict(MANIFEST, **{"config.json": (MANIFEST["config.json"][0], "0" * 64)})
    with pytest.raises(ProvisioningError, match="config.json: SHA-256 differs"):
        provision(wrong, resolve_commit=hub.resolve_commit, download=hub.download)


def test_an_unreachable_hub_fails_clearly(cache):
    def unreachable(repo, revision):
        raise ConnectionError("no route to host")
    with pytest.raises(ProvisioningError, match=r"could not be asked .*\(ConnectionError\)"):
        provision(MANIFEST, resolve_commit=unreachable, download=pytest.fail)


def test_offline_mode_refuses_to_provision(cache, monkeypatch):
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", True)
    with pytest.raises(ProvisioningError, match="HF_HUB_OFFLINE"):
        provision(MANIFEST, resolve_commit=pytest.fail, download=pytest.fail)


# --------------------------------------------------------------- command line

def test_check_never_downloads_and_reports_failure(cache, monkeypatch, capsys):
    monkeypatch.setattr(provision_models, "provision", lambda *a, **k: pytest.fail("--check provisioned"))
    monkeypatch.setattr(provision_models, "REQUIRED_FILES", MANIFEST)
    assert provision_models.main(["--check"]) == 1
    assert "FAILED" in capsys.readouterr().err
    write_snapshot(cache, ENGLISH_MODEL_REVISION)
    assert provision_models.main(["--check"]) == 0
    assert "OK: dslim/bert-base-NER@" + ENGLISH_MODEL_REVISION in capsys.readouterr().out


def test_the_command_reports_an_already_provisioned_cache(cache, monkeypatch, capsys):
    monkeypatch.setattr(provision_models, "REQUIRED_FILES", MANIFEST)
    write_snapshot(cache, ENGLISH_MODEL_REVISION)
    assert provision_models.main([]) == 0
    assert "verified (already provisioned)" in capsys.readouterr().out
