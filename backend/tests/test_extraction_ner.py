"""
C10 pretrained NER adapter (services/extraction/ner.py): model selection,
lazy loading, failure behaviour and grounding, without a network or a
model. One opt-in test loads the real cached English model:

    cd backend
    python -m pytest tests/test_extraction_ner.py --run-slow -v

It never downloads (HF_HUB_OFFLINE=1 is set by conftest, and every socket
connection is refused); a model missing from the cache is a failure.
"""

import asyncio
import socket
import sys
import types

import pytest

from services.extraction import extraction_service
from services.extraction import ner
from services.extraction.ner import (ENGLISH_MODEL, ENGLISH_MODEL_REVISION, NER_MIN_CONFIDENCE,
                                     PretrainedNER, model_for)


def fake_transformers(monkeypatch, pipeline):
    module = types.ModuleType("transformers")
    module.pipeline = pipeline
    monkeypatch.setitem(sys.modules, "transformers", module)


# --------------------------------------------------------------- model selection

@pytest.mark.parametrize("language", ["en", "hi", "mixed"])
def test_the_english_model_is_used_for_every_language_under_the_cut(language):
    """C10 cut (Gate A missed): no Devanagari model, the existing English one."""
    assert model_for(language) == ENGLISH_MODEL == "dslim/bert-base-NER"


def test_no_indic_model_is_referenced():
    source = open(ner.__file__, encoding="utf-8").read()
    assert "pipeline(\"ner\", model=model" in source
    assert "IndicNER" not in source.replace("ai4bharat/IndicNER is therefore NOT used", "")


# --------------------------------------------------------------- loading

def test_the_model_is_not_loaded_until_first_use(monkeypatch):
    calls = []
    fake_transformers(monkeypatch, lambda *a, **k: calls.append((a, k)) or (lambda text: []))
    adapter = PretrainedNER()
    assert adapter.ner_pipeline is None and calls == []

    adapter.find("Asha Verma lives in Delhi", "en")
    adapter.find("again", "en")
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ("ner",)
    assert kwargs["model"] == kwargs["tokenizer"] == ENGLISH_MODEL
    # One pipeline revision pins the model and the tokenizer (same repository)
    assert kwargs["revision"] == ENGLISH_MODEL_REVISION == "d1a3e8f13f8c3566299d95fcfc9a8d2382a9affc"
    assert kwargs["aggregation_strategy"] == "simple"


def test_missing_transformers_falls_back_to_rules(monkeypatch):
    monkeypatch.setitem(sys.modules, "transformers", None)  # import raises ImportError
    adapter = PretrainedNER()
    assert adapter.find("Asha Verma", "en") == []
    assert adapter.ner_pipeline is None and adapter._model_load_attempted is True


def test_a_model_that_cannot_load_falls_back_and_logs_only_the_type(monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise OSError("cannot open /Users/someone/secret-path token=abc123")
    fake_transformers(monkeypatch, broken)
    adapter = PretrainedNER()
    assert adapter.find("Asha Verma", "en") == []
    assert adapter.find("Asha Verma", "en") == []  # not retried
    assert "OSError" in caplog.text
    assert "secret-path" not in caplog.text and "abc123" not in caplog.text


def test_the_service_runs_on_rules_alone_when_the_model_is_unavailable(monkeypatch):
    monkeypatch.setattr(ner.pretrained_ner, "ner_pipeline", None)
    monkeypatch.setattr(ner.pretrained_ner, "_model_load_attempted", True)
    result = asyncio.run(extraction_service.extract_entities("My name is Asha Verma.", "en"))
    assert result["person_names"] == ["Asha Verma"]
    assert all(e["source"] != "model" for e in result["raw_entities"])


def test_blank_text_does_not_call_the_model(monkeypatch):
    adapter = PretrainedNER()
    adapter.ner_pipeline = lambda text: pytest.fail("model called on blank text")
    assert adapter.find("   ", "en") == [] and adapter.find("", "hi") == []


# --------------------------------------------------------------- grounding

def test_model_entities_are_grounded_and_promoted_only_when_confident():
    text = "Asha Verma met Raj near Delhi"
    adapter = PretrainedNER()
    adapter.ner_pipeline = lambda t: [
        {"entity_group": "PER", "word": "asha verma", "start": 0, "end": 10, "score": 0.99},
        {"entity_group": "PER", "word": "Raj", "start": 15, "end": 18, "score": NER_MIN_CONFIDENCE - 0.01},
        {"entity_group": "LOC", "word": "##hi", "start": 27, "end": 29, "score": 0.99},   # fragment
        {"entity_group": "LOC", "word": "Delhi", "start": 24, "end": 99, "score": 0.99},  # bad offsets
        {"entity_group": "MISC", "word": "met", "start": 11, "end": 14, "score": 0.99},   # no category
    ]
    found = adapter.find(text, "en")
    assert [(e["word"], e["promoted"]) for e in found] == [
        ("Asha Verma", True), ("Raj", False), ("hi", False), ("met", False)]
    for entry in found:
        assert text[entry["start"]:entry["end"]] == entry["word"]
        assert entry["source"] == "model"


def test_a_per_label_assigns_no_role_or_self_identification():
    text = "Ramesh Kumar took my phone"
    adapter = PretrainedNER()
    adapter.ner_pipeline = lambda t: [
        {"entity_group": "PER", "word": "Ramesh Kumar", "start": 0, "end": 12, "score": 0.99}]
    (entry,) = adapter.find(text, "en")
    assert "self_identified" not in entry and "role" not in entry


# --------------------------------------------------------------- real model (opt-in)

def _refuse_network(*args, **kwargs):
    raise OSError("network access is refused in this test")


@pytest.mark.slow
def test_real_english_model_offline(monkeypatch):
    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, _refuse_network)
    monkeypatch.setattr(socket, "create_connection", _refuse_network)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse_network)

    adapter = PretrainedNER()
    if adapter.get_pipeline() is None:
        pytest.fail(f"{ENGLISH_MODEL} is not loadable offline. Install transformers and cache "
                    f"the model once while online: python -c \"from transformers import pipeline; "
                    f"pipeline('ner', model='{ENGLISH_MODEL}')\"")

    text = ("My name is Asha Verma and I live in Delhi. Ramesh Kumar took my phone in Mumbai. "
            "John Smith works in London.")
    found = adapter.find(text, "en")
    for entry in found:
        assert text[entry["start"]:entry["end"]] == entry["word"]
    promoted = {(e["entity_group"], e["word"]) for e in found if e["promoted"]}
    assert {("LOC", "Delhi"), ("LOC", "Mumbai"), ("PER", "John Smith")} <= promoted
    # The English model splits Indian names into word pieces ("Ash" + "a
    # Verma"): these fragments are recorded, never promoted. Such names come
    # from the self-identification rule or are added by the reviewer.
    assert not any(e["word"] in ("Asha Verma", "Ramesh Kumar") for e in found if e["promoted"])
