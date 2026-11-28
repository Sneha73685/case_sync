"""
Extraction from a transcript (C10): rule-based mentions (rules.py) and the
pretrained NER adapter (ner.py), combined by service.py.
"""

from services.extraction.service import EXTRACTOR_VERSION, ExtractionService, extraction_service

__all__ = ["EXTRACTOR_VERSION", "ExtractionService", "extraction_service"]
