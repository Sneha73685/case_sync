"""
Provision the pinned entity (NER) model into the local Hugging Face cache.

The application reads ``dslim/bert-base-NER`` at the immutable commit
``ENGLISH_MODEL_REVISION`` (services/extraction/ner.py) from the local cache
only and never downloads it. Run this once per machine or Docker volume,
while online, to put exactly that commit in the cache:

    python provision_models.py           # download if needed, then verify
    python provision_models.py --check   # verify only; never contacts the Hub

    docker compose run --rm backend python provision_models.py

The cache is the default Hugging Face cache (HF_HUB_CACHE, else HF_HOME/hub,
else ~/.cache/huggingface/hub; /app/.hf_cache/hub, the hf_cache volume, in
Docker), the same one the application reads.

- Only the pinned commit is requested, by its commit id, never a branch;
  the Hub must report that same commit before anything is downloaded.
- Only the files the application loads are downloaded (about 434 MB),
  into that commit's snapshot. Files already present are not fetched again,
  and nothing else in the cache is changed or deleted, so a rerun is safe.
- Every file is then checked against the size and SHA-256 recorded below.
  A missing or different file, or a cache holding only other revisions,
  fails with exit status 1.
"""

import argparse
import hashlib
import os
import sys
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from services.extraction.ner import ENGLISH_MODEL, ENGLISH_MODEL_REVISION, cached_model_dir

# The files of ENGLISH_MODEL_REVISION the application loads (ENGLISH_MODEL_FILES):
# name -> (size in bytes, SHA-256). Checked against the Hub's listing of that commit (blob
# ids and the LFS SHA-256 of model.safetensors) when the revision was pinned.
REQUIRED_FILES: Dict[str, Tuple[int, str]] = {
    "config.json": (829, "a5dc77a0d60dadf5645103017f3c7b8ece4ef1b450bc1ea68e17da1d3ae7e515"),
    "model.safetensors": (433292294, "b04492186cfb45a64908487a17a9f8d6ddec3a403ef39db5bca688f0fa702a34"),
    "tokenizer_config.json": (59, "4c052d60b505817149a29e88c5292d7779ddecfadbfc6208729e61403ec558ba"),
    "special_tokens_map.json": (112, "303df45a03609e4ead04bc3dc1536d0ab19b5358db685b6f3da123d05ec200e3"),
    "added_tokens.json": (2, "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"),
    "vocab.txt": (213450, "eeaa9875b23b04b4c54ef759d03db9d1ba1554838f8fb26c5d96fa551df93d02"),
}

MODEL_LABEL = f"{ENGLISH_MODEL}@{ENGLISH_MODEL_REVISION}"


class ProvisioningError(Exception):
    """The pinned model is not (or could not be) correctly provisioned."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(required: Optional[Dict[str, Tuple[int, str]]] = None) -> str:
    """
    The verified snapshot directory of the pinned revision in the local cache.
    Never contacts the Hub. ProvisioningError when the snapshot is absent or
    any required file is missing or differs.
    """
    required = REQUIRED_FILES if required is None else required
    try:
        snapshot = cached_model_dir(ENGLISH_MODEL, ENGLISH_MODEL_REVISION, sorted(required))
    except Exception as error:
        raise ProvisioningError(f"{MODEL_LABEL} is not in the local cache ({type(error).__name__})") from None

    problems: List[str] = []
    for name, (size, sha256) in sorted(required.items()):
        path = Path(snapshot) / name
        if not path.is_file():
            problems.append(f"{name}: missing")
        elif path.stat().st_size != size:
            problems.append(f"{name}: size {path.stat().st_size}, expected {size}")
        elif _sha256(path) != sha256:
            problems.append(f"{name}: SHA-256 differs from the pinned revision")
    if problems:
        raise ProvisioningError(f"{MODEL_LABEL} in {snapshot} is incomplete or altered: " + "; ".join(problems))
    return snapshot


def provision(required: Optional[Dict[str, Tuple[int, str]]] = None,
              resolve_commit: Optional[Callable[[str, str], str]] = None,
              download: Optional[Callable[..., str]] = None) -> Tuple[str, bool]:
    """
    (verified snapshot directory, whether anything was downloaded). Returns
    without contacting the Hub when the pinned revision is already verified.
    ``resolve_commit`` and ``download`` exist for tests; by default they are
    the Hub's commit lookup and huggingface_hub.snapshot_download.
    """
    required = REQUIRED_FILES if required is None else required
    try:
        return verify(required), False
    except ProvisioningError:
        pass

    from huggingface_hub import HfApi, constants, snapshot_download

    if constants.HF_HUB_OFFLINE:
        raise ProvisioningError(f"{MODEL_LABEL} is not provisioned and HF_HUB_OFFLINE is set: "
                                "run the provisioning online, without HF_HUB_OFFLINE")
    resolve_commit = resolve_commit or (lambda repo, rev: HfApi().model_info(repo, revision=rev).sha)
    download = download or snapshot_download

    try:
        commit = resolve_commit(ENGLISH_MODEL, ENGLISH_MODEL_REVISION)
    except Exception as error:
        raise ProvisioningError(f"the Hub could not be asked for {MODEL_LABEL} ({type(error).__name__})") from None
    if commit != ENGLISH_MODEL_REVISION:
        raise ProvisioningError(f"the Hub resolved {ENGLISH_MODEL}@{ENGLISH_MODEL_REVISION} "
                                f"to another commit ({commit}); nothing was downloaded")
    try:
        path = download(ENGLISH_MODEL, revision=ENGLISH_MODEL_REVISION, allow_patterns=sorted(required))
    except Exception as error:
        raise ProvisioningError(f"downloading {MODEL_LABEL} failed ({type(error).__name__})") from None
    if os.path.basename(os.path.normpath(path)) != ENGLISH_MODEL_REVISION:
        raise ProvisioningError(f"the download was stored as another revision ({path})")
    return verify(required), True


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Provision or check the pinned NER model in the local cache.")
    parser.add_argument("--check", action="store_true",
                        help="only verify the local cache; never contact the Hub")
    args = parser.parse_args(argv)
    try:
        if args.check:
            snapshot, downloaded = verify(), False
        else:
            snapshot, downloaded = provision()
    except ProvisioningError as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    action = "downloaded and verified" if downloaded else "verified (already provisioned)"
    print(f"OK: {MODEL_LABEL} {action} at {snapshot}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
