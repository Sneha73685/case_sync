"""
Named Entity Recognition (NER) Service
Extracts entities from transcript text using multilingual BERT.
Supports Hindi and English languages.

Mock Implementation:
- Uses regex patterns to extract common entities
- Simulates NER output for development

Real Implementation:
- Uses transformers library with bert-base-multilingual-cased
- Token classification for PER, LOC, DATE entities
- Custom incident extraction logic
"""

import logging
import re
import json
from typing import Dict, Any, List, Optional
from datetime import datetime

from core.config import settings

logger = logging.getLogger(__name__)


def convert_numpy_types(obj):
    """
    Recursively convert numpy types to Python native types for JSON serialization.

    Args:
        obj: Object that may contain numpy types

    Returns:
        Object with numpy types converted to Python types
    """
    if hasattr(obj, 'item'):  # numpy scalar
        return obj.item()
    elif hasattr(obj, 'tolist'):  # numpy array
        return obj.tolist()
    elif isinstance(obj, dict):
        return {key: convert_numpy_types(value) for key, value in obj.items()}
    elif isinstance(obj, list):
        return [convert_numpy_types(item) for item in obj]
    else:
        return obj


# Model entities scoring below this are kept in raw_entities for traceability
# but are not promoted into the person/location/date lists.
NER_MIN_CONFIDENCE = 0.6


def _unique(items: List[str]) -> List[str]:
    """Remove duplicates while preserving first-seen (source) order."""
    return list(dict.fromkeys(items))


class NERService:
    """
    Named Entity Recognition service.
    Extracts person names, locations, dates, and the incident statement.

    Correctness rules:
    - Every extracted value is a span of the input text. Nothing is filled in
      when the text does not contain it; empty lists stay empty.
    - Each value is recorded in raw_entities with its character offsets in the
      input text, its source ('model' or 'regex') and, for the model, its
      confidence score, so it can be traced back to the transcript.
    - Low-confidence model output is recorded but not promoted.

    Known limitation (pre-existing, unchanged): person_names, locations and
    dates are de-duplicated by exact string. Two distinct people with the
    same name become ONE person_names entry, although raw_entities keeps
    every span. People import (routes/people.py) keeps the entries that
    reach person_names separate and treats each extracted name as backing
    one entry, so it cannot recover a second person whose identical name
    was collapsed here; an officer adds that person explicitly.
    """

    def __init__(self):
        """
        Initialize NER service.
        The model is NOT loaded here: it is loaded lazily on first extraction
        so that importing/starting the application needs no model download.
        """
        self.model = None
        self.tokenizer = None
        self.ner_pipeline = None
        self._model_load_attempted = False
        self.model_name = settings.NER_MODEL
        self.use_mock = False  # Always use real NER processing

    def _load_model(self):
        """
        Load the BERT NER model (called lazily, once).

        Requires: pip install transformers torch
        If loading fails, extraction falls back to regex patterns only.
        """
        self._model_load_attempted = True
        try:
            from transformers import pipeline

            logger.info("Loading NER model")

            # Use a pre-trained NER model
            # For production, fine-tune on Indian legal documents
            self.ner_pipeline = pipeline(
                "ner",
                model="dslim/bert-base-NER",  # English NER as fallback
                tokenizer="dslim/bert-base-NER",
                aggregation_strategy="simple"
            )

            logger.info("NER model loaded successfully.")
        except ImportError:
            logger.warning("Transformers not installed. Using regex entity extraction only.")
            self.ner_pipeline = None
        except Exception as e:
            logger.warning("NER model could not be loaded (%s). Using regex entity extraction only.", type(e).__name__)
            self.ner_pipeline = None

    def _get_pipeline(self):
        """Return the NER pipeline, loading it on first use (may be None)."""
        if self.ner_pipeline is None and not self._model_load_attempted:
            self._load_model()
        return self.ner_pipeline

    async def extract_entities(self, text: str, language: str = 'en') -> Dict[str, Any]:
        """
        Extract named entities from text.

        Args:
            text: Input text (transcript)
            language: Language code ('hi' or 'en')

        Returns:
            Dict containing:
            - person_names: List of person names
            - locations: List of locations
            - dates: List of dates
            - incident: Incident statement (verbatim input text)
            - raw_entities: Per-entity provenance (offsets, source, score)
        """
        return await self._real_extract(text, language)

    def _mock_extract(self, text: str, language: str) -> Dict[str, Any]:
        """
        Regex-based entity extraction (no model required).
        """
        if language == 'hi':
            entities = self._extract_hindi_entities(text)
        else:
            entities = self._extract_english_entities(text)

        entities['incident'] = self._extract_incident_summary(text, language)

        return entities

    def _collect(self, entities: Dict[str, Any], key: str, group: str,
                 patterns: List[str], text: str) -> None:
        """
        Run regex patterns over text and record every match as a span of the
        source text, with its character offsets, in entities.
        """
        for pattern in patterns:
            for match in re.finditer(pattern, text):
                index = 1 if match.re.groups else 0
                value = match.group(index)
                if not value or len(value.strip()) < 2:
                    continue
                entities[key].append(value)
                entities['raw_entities'].append({
                    'entity_group': group,
                    'word': value,
                    'start': match.start(index),
                    'end': match.end(index),
                    'score': None,
                    'source': 'regex'
                })

    def _extract_english_entities(self, text: str) -> Dict[str, Any]:
        """Extract entities from English text using regex patterns."""
        entities = {
            'person_names': [],
            'locations': [],
            'dates': [],
            'raw_entities': []
        }

        # Person names: an introducing phrase (any case) followed by
        # Capitalized words. The name itself is matched case-sensitively so
        # that ordinary words ("I am going ...") are not taken as names.
        name_patterns = [
            r"(?i:my name is|i am|name is)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
            r"(?i:Mr\.|Mrs\.|Ms\.|Shri|Smt\.)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
        ]
        self._collect(entities, 'person_names', 'PER', name_patterns, text)

        # Locations: preposition (any case) + Capitalized place name
        location_patterns = [
            r"\b(?i:near|at|in|from|towards?)\s+(?i:the\s+)?([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*(?:\s+(?:Market|Nagar|Colony|Sector|Road|Street|Bank|Station))?)",
            r"(?i)Sector\s+\d+(?:,?\s+[A-Z][a-z]+)?",
            r"(?i)\b(?:Gurugram|Delhi|Mumbai|Bangalore|Chennai|Kolkata|Hyderabad|Noida|Ghaziabad)\b",
            r"(?i)House\s+No\.?\s*\d+",
        ]
        self._collect(entities, 'locations', 'LOC', location_patterns, text)

        # Dates and times
        date_patterns = [
            r"(?i)\b(\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)(?:\s*,?\s*\d{4})?)\b",
            r"(?i)\b((?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?(?:\s*,?\s*\d{4})?)\b",
            r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b",
            r"(?i)\b(\d{1,2}:\d{2}(?:\s*(?:AM|PM))?)",
            r"(?i)\b(\d{1,2}\s*(?:AM|PM))\b",
        ]
        self._collect(entities, 'dates', 'DATE', date_patterns, text)

        # Deduplicate, keeping the order in which values were found
        entities['person_names'] = _unique(entities['person_names'])
        entities['locations'] = _unique(entities['locations'])
        entities['dates'] = _unique(entities['dates'])

        return entities

    def _extract_hindi_entities(self, text: str) -> Dict[str, Any]:
        """Extract entities from Hindi text using regex patterns."""
        entities = {
            'person_names': [],
            'locations': [],
            'dates': [],
            'raw_entities': []
        }

        # Hindi name patterns
        name_patterns = [
            r"(?:मेरा नाम|नाम)\s+([^\s]+(?:\s+[^\s]+)?)\s+(?:है|हूं)",
            r"श्री\s+([^\s]+(?:\s+[^\s]+)?)",
            r"श्रीमती\s+([^\s]+(?:\s+[^\s]+)?)",
        ]
        self._collect(entities, 'person_names', 'PER', name_patterns, text)

        # Hindi location patterns
        location_patterns = [
            r"(?:सेक्टर|Sector)\s*\d+",
            r"(?:गांधी नगर|Gandhi Nagar)",
            r"(?:गुरुग्राम|दिल्ली|मुंबई|नोएडा|गाजियाबाद)",
            r"(?:मार्केट|मार्किट|बाजार)",
            r"(?:बैंक शाखा|Bank)",
            r"मकान नंबर\s*\d+",
        ]
        self._collect(entities, 'locations', 'LOC', location_patterns, text)

        # Hindi date patterns
        date_patterns = [
            r"(\d{1,2}\s+(?:जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर)(?:\s*\d{4})?)",
            r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})\b",
            r"(?:शाम|सुबह|दोपहर|रात)\s*(?:लगभग\s*)?(\d{1,2}(?::\d{2})?\s*बजे)",
        ]
        self._collect(entities, 'dates', 'DATE', date_patterns, text)

        # Add English entities found in Hindi text (common in Indian documents)
        english_entities = self._extract_english_entities(text)
        for key in ('person_names', 'locations', 'dates', 'raw_entities'):
            entities[key].extend(english_entities[key])

        # Deduplicate, keeping the order in which values were found
        entities['person_names'] = _unique(entities['person_names'])
        entities['locations'] = _unique(entities['locations'])
        entities['dates'] = _unique(entities['dates'])

        return entities

    def _extract_incident_summary(self, text: str, language: str) -> str:
        """
        Return the incident statement.

        The statement is the input text verbatim (trimmed). It is deliberately
        not summarised, trimmed to "relevant" sentences or cleaned of phrases:
        the complainant's own words are what goes into the FIR draft.
        """
        return (text or '').strip()

    @staticmethod
    def _source_span(text: str, start: Any, end: Any) -> Optional[tuple]:
        """
        Validate model offsets against the source text.

        Returns (start, end) trimmed of surrounding whitespace, or None when
        the offsets are missing, not integers, out of range or empty.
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

    async def _real_extract(self, text: str, language: str) -> Dict[str, Any]:
        """
        Entity extraction using the BERT NER pipeline when it is available,
        supplemented by regex patterns.

        Note: For production, fine-tune model on Indian legal documents
        for better accuracy with Indian names and locations.
        """
        entities = {
            'person_names': [],
            'locations': [],
            'dates': [],
            'incident': '',
            'raw_entities': []
        }

        text = text or ''

        # Run NER pipeline (if the model is available)
        ner_pipeline = self._get_pipeline()
        ner_results = convert_numpy_types(ner_pipeline(text)) if ner_pipeline and text.strip() else []

        category_by_type = {
            'PER': 'person_names', 'PERSON': 'person_names', 'B-PER': 'person_names', 'I-PER': 'person_names',
            'LOC': 'locations', 'LOCATION': 'locations', 'GPE': 'locations', 'B-LOC': 'locations', 'I-LOC': 'locations',
            'DATE': 'dates', 'TIME': 'dates', 'B-DATE': 'dates', 'I-DATE': 'dates',
        }

        # Process NER results
        for entity in ner_results:
            entity = dict(entity)
            entity_type = entity.get('entity_group', entity.get('entity', ''))
            tokenizer_word = str(entity.get('word', ''))
            score = entity.get('score')

            # The authoritative value is the span of the source text, never
            # the word reconstructed by the tokenizer (which can alter
            # spacing, apostrophes and hyphens). Entities whose offsets do not
            # identify a span of the text cannot be grounded and are skipped.
            span = self._source_span(text, entity.get('start'), entity.get('end'))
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

            # Only confident, whole-word model output is promoted to a value;
            # everything else stays in raw_entities marked as not promoted.
            confident = (
                not fragment
                and isinstance(score, (int, float))
                and not isinstance(score, bool)
                and score >= NER_MIN_CONFIDENCE
            )
            category = category_by_type.get(entity_type)
            entity['promoted'] = bool(confident and category)
            entities['raw_entities'].append(entity)

            if entity['promoted'] and word not in entities[category]:
                entities[category].append(word)

        # Supplement with regex extraction for missed entities
        regex_entities = self._mock_extract(text, language)

        for key in ('person_names', 'locations', 'dates'):
            for value in regex_entities.get(key, []):
                if value not in entities[key]:
                    entities[key].append(value)

        entities['raw_entities'].extend(regex_entities.get('raw_entities', []))

        # Incident statement (verbatim)
        entities['incident'] = regex_entities['incident']

        # Ensure all data is JSON-serializable
        return convert_numpy_types(entities)


# Singleton instance (the model is loaded on first extraction, not here)
ner_service = NERService()
