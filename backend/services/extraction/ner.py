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

    def _load_model(self) -> None:
        self._model_load_attempted = True
        try:
            from transformers import pipeline

            # Model and tokenizer both load from the one pinned snapshot
            # directory, so no Hub lookup (and no retry delay) can occur.
            model = cached_model_dir(model_for('en'), ENGLISH_MODEL_REVISION, ENGLISH_MODEL_FILES)
            logger.info("Loading NER model")
            self.ner_pipeline = pipeline("ner", model=model, tokenizer=model,
                                         aggregation_strategy="simple")
            logger.info("NER model loaded successfully.")
        except ImportError:
            logger.warning("Transformers not installed. Using rule-based extraction only.")
            self.ner_pipeline = None
        except Exception as e:
            logger.warning("NER model could not be loaded (%s). Using rule-based extraction only.",
                           type(e).__name__)
            self.ner_pipeline = None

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
