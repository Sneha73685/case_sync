"""
Pretrained NER adapter (C10).

Scope under the C10 cut order
-----------------------------
The plan's first cut applies (Gate A, 18 Nov, was met on 24 Nov): C10 is
rules only, and persons the rules do not find are added by the reviewer.
ai4bharat/IndicNER is therefore NOT used. This module keeps the English
model the application already used (``dslim/bert-base-NER``), unchanged:

- it is loaded lazily, once, on the first extraction (importing or starting
  the application needs no model);
- it is read from the local Hugging Face cache only, at one immutable
  revision (ENGLISH_MODEL_REVISION): loading never contacts the Hub and never
  downloads. The cache is filled once, explicitly, by
  ``python provision_models.py`` (backend/provision_models.py);
- if ``transformers`` is missing or the model cannot be loaded, extraction
  continues with the rules alone; only the exception TYPE is logged;
- the model is used for every case language, as before. It is an English
  model: on Devanagari text it finds little, which is expected.

``settings.NER_MODEL`` is not read (pre-existing: the model is fixed here).

Every model entity is grounded in the source text: its value is
``text[start:end]`` of the offsets the model returned, never the word the
tokenizer reconstructed. Entities whose offsets do not locate a span are
skipped. Only confident, whole-word output of a known type is promoted; the
rest is recorded with ``promoted: False``.

A model label is a label only. Nothing here infers who a PER is or what
role they have in the case.
"""

import hashlib
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# The model used for every language (see the module docstring).
ENGLISH_MODEL = "dslim/bert-base-NER"

# The immutable Hub commit of ENGLISH_MODEL that is loaded, for both the model
# and its tokenizer (never the moving ``main`` branch). A cache without this
# snapshot does not load another revision: loading fails and extraction
# continues with the rules alone.
ENGLISH_MODEL_REVISION = "d1a3e8f13f8c3566299d95fcfc9a8d2382a9affc"

# The files of that revision the model and tokenizer load: the only files
# provision_models.py downloads and verifies, and the files the cache lookup
# requires (a snapshot missing one of them is not used).
ENGLISH_MODEL_FILES = ("config.json", "model.safetensors", "vocab.txt", "tokenizer_config.json",
                       "special_tokens_map.json", "added_tokens.json")

# Each of those files at that revision: name -> (size in bytes, SHA-256).
# Checked against the Hub's listing of the commit (blob ids and the LFS
# SHA-256 of model.safetensors) when the revision was pinned. Verified by
# provision_models.py and before the model is loaded: altered weights are
# never used.
ENGLISH_MODEL_MANIFEST: Dict[str, Tuple[int, str]] = {
    "config.json": (829, "a5dc77a0d60dadf5645103017f3c7b8ece4ef1b450bc1ea68e17da1d3ae7e515"),
    "model.safetensors": (433292294, "b04492186cfb45a64908487a17a9f8d6ddec3a403ef39db5bca688f0fa702a34"),
    "tokenizer_config.json": (59, "4c052d60b505817149a29e88c5292d7779ddecfadbfc6208729e61403ec558ba"),
    "special_tokens_map.json": (112, "303df45a03609e4ead04bc3dc1536d0ab19b5358db685b6f3da123d05ec200e3"),
    "added_tokens.json": (2, "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"),
    "vocab.txt": (213450, "eeaa9875b23b04b4c54ef759d03db9d1ba1554838f8fb26c5d96fa551df93d02"),
}

# Model entities scoring below this are recorded but not promoted.
NER_MIN_CONFIDENCE = 0.6

# Model entity type -> extraction category
MODEL_TYPE_CATEGORY = {
    'PER': 'person_names', 'PERSON': 'person_names', 'B-PER': 'person_names', 'I-PER': 'person_names',
    'LOC': 'locations', 'LOCATION': 'locations', 'GPE': 'locations', 'B-LOC': 'locations', 'I-LOC': 'locations',
    'DATE': 'dates', 'TIME': 'dates', 'B-DATE': 'dates', 'I-DATE': 'dates',
}


def model_for(language: str) -> str:
    """The pretrained model used for ``language``: the English model for every
    language while the C10 cut is in force (no Devanagari model)."""
    return ENGLISH_MODEL


class ModelIntegrityError(Exception):
    """A file of the pinned snapshot is missing or differs from ENGLISH_MODEL_MANIFEST."""


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def model_file_problems(snapshot: str, manifest: Dict[str, Tuple[int, str]]) -> List[str]:
    """What differs between ``snapshot`` and ``manifest``: one entry per
    missing file, wrong size or different SHA-256 (file names only; empty
    when every file matches)."""
    problems: List[str] = []
    for name, (size, sha256) in sorted(manifest.items()):
        path = os.path.join(snapshot, name)
        if not os.path.isfile(path):
            problems.append(f"{name}: missing")
        elif os.path.getsize(path) != size:
            problems.append(f"{name}: size {os.path.getsize(path)}, expected {size}")
        elif _sha256(path) != sha256:
            problems.append(f"{name}: SHA-256 differs from the pinned revision")
    return problems


def cached_model_dir(model: str, revision: str, files) -> str:
    """
    The local Hugging Face cache snapshot of ``model`` at the commit
    ``revision`` (``.../snapshots/<revision>``) holding ``files``. Never
    contacts the Hub and never downloads; raises when that exact snapshot is
    not cached (another cached revision is never used).
    """
    from huggingface_hub import snapshot_download

    path = snapshot_download(model, revision=revision, allow_patterns=list(files),
                             local_files_only=True)
    if os.path.basename(os.path.normpath(path)) != revision:
        raise LookupError("cached snapshot is not the pinned revision")
    return path


# Fixed diagnostic codes of the model status (PretrainedNER.status): never an
# exception message or a path.
MODEL_NOT_PROVISIONED = "model_not_provisioned"
MODEL_LOAD_FAILED = "model_load_failed"
TRANSFORMERS_UNAVAILABLE = "transformers_unavailable"
MODEL_INTEGRITY_FAILED = "model_integrity_failed"

# Load failures that mean the pinned snapshot (with ENGLISH_MODEL_FILES) is
# not in the local cache, by exception type name (huggingface_hub's
# LocalEntryNotFoundError and IncompleteSnapshotError; LookupError from
# cached_model_dir).
_NOT_PROVISIONED_ERRORS = frozenset({"LocalEntryNotFoundError", "IncompleteSnapshotError", "LookupError"})


def model_provisioned() -> bool:
    """
    Whether the pinned snapshot of ENGLISH_MODEL with every file in
    ENGLISH_MODEL_FILES is in the local cache. A file-system lookup only: it
    never loads the model, never contacts the Hub and does not hash the files
    (``python provision_models.py --check`` does).
    """
    try:
        snapshot = cached_model_dir(ENGLISH_MODEL, ENGLISH_MODEL_REVISION, ENGLISH_MODEL_FILES)
    except Exception:
        return False
    # A cache written without a file listing returns the snapshot folder even
    # when files are missing: check each one
    return all(os.path.isfile(os.path.join(snapshot, name)) for name in ENGLISH_MODEL_FILES)


def convert_numpy_types(obj):
    """Recursively convert numpy scalars/arrays to Python types (JSON-safe)."""
    if hasattr(obj, 'item'):
        return obj.item()
    if hasattr(obj, 'tolist'):
        return obj.tolist()
    if isinstance(obj, dict):
        return {key: convert_numpy_types(value) for key, value in obj.items()}
    if isinstance(obj, list):
        return [convert_numpy_types(item) for item in obj]
    return obj


def source_span(text: str, start: Any, end: Any) -> Optional[Tuple[int, int]]:
    """
    Validate model offsets against the source text: (start, end) trimmed of
    surrounding whitespace, or None when the offsets are missing, not
    integers, out of range or empty.
    """
    if isinstance(start, bool) or isinstance(end, bool):
        return None
    if not isinstance(start, int) or not isinstance(end, int):
        return None
    if not (0 <= start < end <= len(text)):
        return None
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if start == end:
        return None
    return start, end


class PretrainedNER:
    """The pretrained token-classification model, loaded lazily."""

    def __init__(self):
        self.ner_pipeline = None
        self._model_load_attempted = False
        # The fixed diagnostic code of a failed load (None otherwise)
        self._load_failure: Optional[str] = None

    def _load_model(self) -> None:
        self._model_load_attempted = True
        try:
            from transformers import pipeline

            # Model and tokenizer both load from the one pinned snapshot
            # directory, so no Hub lookup (and no retry delay) can occur.
            model = cached_model_dir(model_for('en'), ENGLISH_MODEL_REVISION, ENGLISH_MODEL_FILES)
            # The files are those of the pinned revision, byte for byte (once
            # per process, before loading): altered weights would load silently
            if model_file_problems(model, ENGLISH_MODEL_MANIFEST):
                raise ModelIntegrityError("the cached model files differ from the pinned revision")
            logger.info("Loading NER model")
            self.ner_pipeline = pipeline("ner", model=model, tokenizer=model,
                                         aggregation_strategy="simple")
            logger.info("NER model loaded successfully.")
        except ImportError:
            logger.warning("Transformers not installed. Using rule-based extraction only.")
            self.ner_pipeline = None
            self._load_failure = TRANSFORMERS_UNAVAILABLE
        except ModelIntegrityError:
            logger.warning("NER model could not be loaded (%s). Using rule-based extraction only.",
                           ModelIntegrityError.__name__)
            self.ner_pipeline = None
            self._load_failure = MODEL_INTEGRITY_FAILED
        except Exception as e:
            logger.warning("NER model could not be loaded (%s). Using rule-based extraction only.",
                           type(e).__name__)
            self.ner_pipeline = None
            self._load_failure = (MODEL_NOT_PROVISIONED if type(e).__name__ in _NOT_PROVISIONED_ERRORS
                                  else MODEL_LOAD_FAILED)

    def status(self) -> Dict[str, Any]:
        """
        The model's status, read-only: it never loads the model, never
        contacts the Hub and never changes what the next extraction does.

        ``status`` is ``loaded``; ``available`` (provisioned, not loaded yet:
        the next extraction loads it); ``unavailable`` (not provisioned, not
        attempted: the next extraction falls back to the rules); or
        ``failed`` (a load was attempted and failed: every extraction uses
        the rules until the backend is restarted). ``fallback_active`` is
        True when extraction uses, or will use, the rules alone.
        """
        loaded = self.ner_pipeline is not None
        provisioned = loaded or model_provisioned()
        if loaded:
            status, code = "loaded", None
        elif self._model_load_attempted:
            status = "failed"
            code = self._load_failure or (MODEL_LOAD_FAILED if provisioned else MODEL_NOT_PROVISIONED)
        elif provisioned:
            status, code = "available", None
        else:
            status, code = "unavailable", MODEL_NOT_PROVISIONED
        return {
            "capability": "entity_model",
            "model_id": ENGLISH_MODEL,
            "pinned_revision": ENGLISH_MODEL_REVISION,
            "status": status,
            "provisioned": provisioned,
            "load_attempted": self._model_load_attempted,
            "loaded": loaded,
            "fallback_active": not loaded and (self._model_load_attempted or not provisioned),
            "diagnostic_code": code,
        }

    def get_pipeline(self):
        """The model pipeline, loaded on first use (None when unavailable)."""
        if self.ner_pipeline is None and not self._model_load_attempted:
            self._load_model()
        return self.ner_pipeline

    def find(self, text: str, language: str) -> List[Dict[str, Any]]:
        """
        The model's entities in ``text`` as raw_entities entries
        (``source: 'model'``, ``word == text[start:end]``, ``promoted``).
        Empty when the model is unavailable or the text is blank.
        """
        text = text or ''
        pipeline = self.get_pipeline()
        if pipeline is None or not text.strip():
            return []

        entries = []
        for entity in convert_numpy_types(pipeline(text)):
            entity = dict(entity)
            entity_type = entity.get('entity_group', entity.get('entity', ''))
            tokenizer_word = str(entity.get('word', ''))
            score = entity.get('score')

            span = source_span(text, entity.get('start'), entity.get('end'))
            if span is None:
                continue
            start, end = span
            word = text[start:end]

            entity['source'] = 'model'
            entity['word'] = word
            entity['start'] = start
            entity['end'] = end

            # A span that starts or ends inside a word is a fragment
            fragment = (
                '##' in tokenizer_word
                or (start > 0 and text[start - 1].isalnum() and word[0].isalnum())
                or (end < len(text) and text[end].isalnum() and word[-1].isalnum())
            )
            confident = (
                not fragment
                and isinstance(score, (int, float))
                and not isinstance(score, bool)
                and score >= NER_MIN_CONFIDENCE
            )
            entity['promoted'] = bool(confident and MODEL_TYPE_CATEGORY.get(entity_type))
            entries.append(entity)
        return entries


# The application's one adapter (the model is loaded on first use, not here)
pretrained_ner = PretrainedNER()
