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
import os
import sys
from typing import Callable, Dict, List, Optional, Tuple

from services.extraction.ner import (ENGLISH_MODEL, ENGLISH_MODEL_MANIFEST, ENGLISH_MODEL_REVISION,
                                     cached_model_dir, model_file_problems)

# The files of ENGLISH_MODEL_REVISION the application loads: name -> (size in
# bytes, SHA-256). One manifest, shared with the runtime's check before loading
# (services/extraction/ner.py, ENGLISH_MODEL_MANIFEST).
REQUIRED_FILES: Dict[str, Tuple[int, str]] = ENGLISH_MODEL_MANIFEST

MODEL_LABEL = f"{ENGLISH_MODEL}@{ENGLISH_MODEL_REVISION}"


class ProvisioningError(Exception):
    """The pinned model is not (or could not be) correctly provisioned."""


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

    problems: List[str] = model_file_problems(snapshot, required)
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
