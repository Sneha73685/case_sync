"""
C10/C11 with the REAL pinned NER model (opt-in; never mocked).

The ordinary test run disables the model (conftest's autouse ``_isolation``
fixture) and these tests are skipped. With --run-slow they load the real
``dslim/bert-base-NER`` at ENGLISH_MODEL_REVISION from the local Hugging Face
cache, with every socket connection refused, and run the ten C11 golden
transcripts (tests/test_assemble.GOLDEN) through the real C10 extraction,
C11 evidence verification and field assembly:

    cd backend
    python provision_models.py           # once, online
    python -m pytest --run-slow tests/test_extraction_ner.py tests/test_ner_golden_integration.py

A missing or altered model is a failure, never a skip. Each transcript is
compared with BASELINE, the validated model-enabled output (Python 3.11,
torch 2.6.0+cpu, transformers 5.24.1, NumPy 1.26.4): the expected FIR values,
all 51 fields (values, evidence and candidates, as a SHA-256 digest), the
model entities (group, exact source slice, offsets, score within
SCORE_TOLERANCE, promotion, place role, supersession), the superseded rule
entries and person_names / locations / dates in order. The fields are also
compared with the rules-only assembly of the same transcript: on these
transcripts the model changes no field.
"""

import asyncio
import hashlib
import json
import os
import socket
from pathlib import Path

import pytest

import provision_models
import test_assemble as ta
from services.assemble import FIELD_CATALOGUE, assemble_from_extraction
from services.extraction import extraction_service
from services.extraction.ner import ENGLISH_MODEL_REVISION, PretrainedNER, pretrained_ner

pytestmark = pytest.mark.slow

# Model scores may differ in the last digits between CPUs and BLAS builds; a
# larger change is a regression. No baseline score lies within this of the
# promotion threshold (NER_MIN_CONFIDENCE).
SCORE_TOLERANCE = 1e-4

# Word-piece fragments the English model returns for Indian names (and the
# start of "Aadhaar"): recorded, never promoted.
FRAGMENTS = {"Ash", "a Verma", "Aadha", "P", "riya Sharma", "Ram", "esh Kumar"}

# Validated model-enabled output: (group, word, start, end, score, promoted,
# role, superseded_by) per model entity; (group, word, start, end,
# superseded_by) per superseded rule entry; fields_sha256 of field_projection().
BASELINE = {
    '01 english, complete': dict(
        person_names=['Asha Verma'], locations=['Sector 15, Noida', 'Lakeview Market'],
        dates=['3 March 2026', '9:30 PM'],
        model_entities=[
            ('PER', 'Ash', 11, 14, 0.999221, False, None, None),
            ('PER', 'a Verma', 14, 21, 0.826541, False, None, None),
            ('LOC', 'Sector 15', 33, 42, 0.839866, True, None, 'Sector 15, Noida'),
            ('LOC', 'Noida', 44, 49, 0.799873, True, None, 'Sector 15, Noida'),
            ('LOC', 'Lakeview Market', 105, 120, 0.846015, True, 'incident', None),
        ],
        superseded_rule_entries=[('LOC', 'Sector 15', 33, 42, 'Sector 15, Noida'), ('LOC', 'Lakeview Market', 105, 120, 'Lakeview Market'), ('LOC', 'Noida', 44, 49, 'Sector 15, Noida')],
        fields_sha256='192f9640f443640f397481b74b0f22d2784e025e4b86b97b08ab35ea52554067'),
    '02 hindi, complete': dict(
        person_names=['सुमित कुमार'], locations=['गांधी नगर', 'सेक्टर 14'],
        dates=['22 मार्च 2026', 'रात 10 बजे'],
        model_entities=[],
        superseded_rule_entries=[('LOC', 'गांधी नगर', 29, 38, 'गांधी नगर'), ('LOC', 'गांधी नगर', 29, 38, 'गांधी नगर')],
        fields_sha256='d2ea1c0d97fa660b3a06b437f22ae9baa1cfe96e901e03a5ea73d6edafd7a622'),
    '03 mixed hindi-english': dict(
        person_names=['Ravi Kumar'], locations=['Lakeview Market'],
        dates=['5 April 2026', '7:30 PM'],
        model_entities=[
            ('PER', 'Ravi Kumar', 10, 20, 0.999064, True, None, None),
            ('LOC', 'Lakeview Market', 67, 82, 0.963747, True, 'incident', None),
        ],
        superseded_rule_entries=[('LOC', 'Lakeview Market', 67, 82, 'Lakeview Market')],
        fields_sha256='f1fe9cae35289bafb7aa693c6d31df0f2958171f344a94fd15eb021034d85d76'),
    '04 conflicting dates': dict(
        person_names=['Priya Sharma'], locations=['Lakeview Market'],
        dates=['3 March 2026', '4 March 2026'],
        model_entities=[
            ('PER', 'P', 11, 12, 0.999482, False, None, None),
            ('PER', 'riya Sharma', 12, 23, 0.987826, False, None, None),
            ('LOC', 'Lakeview Market', 58, 73, 0.911303, True, 'incident', None),
        ],
        superseded_rule_entries=[('LOC', 'Lakeview Market', 58, 73, 'Lakeview Market')],
        fields_sha256='d6d7e78ef4e32c6fc8e727f2d17f3a0b4468f54532d041ac27129c4328d81886'),
    '05 missing time': dict(
        person_names=['Priya Sharma'], locations=['Lakeview Market'],
        dates=['3 March 2026'],
        model_entities=[
            ('PER', 'P', 11, 12, 0.999481, False, None, None),
            ('PER', 'riya Sharma', 12, 23, 0.985837, False, None, None),
            ('LOC', 'Lakeview Market', 63, 78, 0.79542, True, 'incident', None),
        ],
        superseded_rule_entries=[('LOC', 'Lakeview Market', 63, 78, 'Lakeview Market')],
        fields_sha256='3a0f3b5bc1a802f5350aadf743e1b0cdf18a2b7f0f2ff143a0517ecaf43a23af'),
    '06 aadhaar privacy': dict(
        person_names=['Asha Verma'], locations=[],
        dates=[],
        model_entities=[
            ('PER', 'Ash', 11, 14, 0.999124, False, None, None),
            ('PER', 'a Verma', 14, 21, 0.822994, False, None, None),
            ('ORG', 'Aadha', 26, 31, 0.641435, False, None, None),
        ],
        superseded_rule_entries=[],
        fields_sha256='27275d0d89222a96819a1529f4b4cb571844f9e11fc3fa3cf4bea999a05dbf52'),
    '07 ownership and roles not established': dict(
        person_names=['Sharma', 'Ramesh Kumar'], locations=['Delhi'],
        dates=[],
        model_entities=[
            ('PER', 'Ram', 12, 15, 0.999588, False, None, None),
            ('PER', 'esh Kumar', 15, 24, 0.870645, False, None, None),
            ('PER', 'Sharma', 30, 36, 0.797221, True, None, None),
            ('LOC', 'Delhi', 66, 71, 0.999348, True, None, None),
        ],
        superseded_rule_entries=[('LOC', 'Delhi', 66, 71, 'Delhi'), ('LOC', 'Delhi', 66, 71, 'Delhi')],
        fields_sha256='62452abf566d0ca88b473d7519924e03315f5d9ed4292b661cd67a556a4092d4'),
    '08 separate amounts': dict(
        person_names=[], locations=[],
        dates=[],
        model_entities=[],
        superseded_rule_entries=[],
        fields_sha256='9971d5c77c5dd955785f1307ffcc15cc9a4a4b96468fc584a136005cfe93a39e'),
    '09 relative date and vehicle': dict(
        person_names=[], locations=['Lakeview Market'],
        dates=['Yesterday'],
        model_entities=[
            ('LOC', 'Lakeview Market', 48, 63, 0.829353, True, 'incident', None),
        ],
        superseded_rule_entries=[('LOC', 'Lakeview Market', 48, 63, 'Lakeview Market')],
        fields_sha256='70f3caa5db79f1241f92bd4c80a2c922e0e848e53b808e49ec64399f8fca5d54'),
    '10 nothing stated': dict(
        person_names=[], locations=[],
        dates=[],
        model_entities=[],
        superseded_rule_entries=[],
        fields_sha256='9971d5c77c5dd955785f1307ffcc15cc9a4a4b96468fc584a136005cfe93a39e'),
}


def _refuse_network(*args, **kwargs):
    raise OSError("network access is refused in the real-model tests")


def _block_network(patch):
    for name in ("connect", "connect_ex"):
        patch.setattr(socket.socket, name, _refuse_network)
    patch.setattr(socket, "create_connection", _refuse_network)
    patch.setattr(socket, "getaddrinfo", _refuse_network)


@pytest.fixture(scope="module")
def real_pipeline():
    """The real pipeline of the pinned revision, loaded once, offline."""
    with pytest.MonkeyPatch.context() as patch:
        _block_network(patch)
        try:
            snapshot = provision_models.verify()
        except provision_models.ProvisioningError as error:
            pytest.fail(f"{error}. Provision it once, online: python provision_models.py (from backend/)")
        pipe = PretrainedNER().get_pipeline()
    if pipe is None:
        pytest.fail(f"the pinned NER model in {snapshot} did not load (see the log)")

    import torch
    from transformers import TokenClassificationPipeline

    snapshot = Path(snapshot).resolve()
    assert snapshot.name == ENGLISH_MODEL_REVISION
    assert isinstance(pipe, TokenClassificationPipeline)
    assert isinstance(pipe.model, torch.nn.Module) and not pipe.model.training
    assert Path(pipe.model.name_or_path).resolve() == snapshot
    assert Path(pipe.tokenizer.vocab_file).parent.resolve() == snapshot
    return pipe


@pytest.fixture()
def model_enabled(_isolation, monkeypatch, real_pipeline):
    """
    Re-enables the real model after conftest's ``_isolation`` disabled it,
    with the network refused. Yields the list of forward passes of the torch
    model during the test (proof that inference ran).
    """
    _block_network(monkeypatch)
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", real_pipeline)
    forward_passes = []
    handle = real_pipeline.model.register_forward_hook(lambda module, inputs, output: forward_passes.append(output))
    yield forward_passes
    handle.remove()


def _evidence(item):
    return {"quote": item["quote"], "start": item["start"], "end": item["end"]}


def field_projection(result):
    """status, value, evidence and candidates of every field, by field id."""
    return {
        field["field_id"]: {
            "status": field["status"], "value": field["value"],
            "evidence": [_evidence(item) for item in field["evidence"]],
            "candidates": [{k: c[k] for k in sorted(c) if k != "evidence"} | {"evidence": _evidence(c["evidence"])}
                           for c in field["candidates"]],
        }
        for field in result["fields"]
    }


def fields_sha256(projection):
    encoded = json.dumps(projection, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def run_golden(text, language):
    extraction = asyncio.run(extraction_service.extract_entities(text, language))
    return extraction, assemble_from_extraction(text, extraction["raw_entities"])


def model_entities(extraction):
    return [e for e in extraction["raw_entities"] if e.get("source") == "model"]


def test_the_baseline_covers_every_golden_transcript():
    assert [name for name, *_ in ta.GOLDEN] == list(BASELINE)


@pytest.mark.parametrize("name, language, text, expected", ta.GOLDEN, ids=[g[0][:2] for g in ta.GOLDEN])
def test_golden_transcript_with_the_real_model(model_enabled, monkeypatch, name, language, text, expected):
    baseline = BASELINE[name]
    assert pretrained_ner.get_pipeline() is not None
    extraction, result = run_golden(text, language)
    assert model_enabled, "the real model ran no inference"

    # C11: expected FIR values, all 51 fields, evidence integrity
    fields = ta.fields_of(result)
    assert set(fields) == {spec.field_id for spec in FIELD_CATALOGUE} and len(fields) == 51
    assert {k: (fields[k]["status"], fields[k]["value"]) for k in expected} == expected
    ta.check_evidence_invariant(text, result)
    projection = field_projection(result)
    assert fields_sha256(projection) == baseline["fields_sha256"]

    # C10: every mention is an exact source slice (Aadhaar-like numbers are masked instead)
    for entry in extraction["raw_entities"]:
        if entry["entity_group"] != "AADHAAR" and isinstance(entry.get("start"), int):
            assert text[entry["start"]:entry["end"]] == entry["word"], entry

    # C10: model entities, promotion, place roles and supersession
    found = model_entities(extraction)
    assert len(found) == len(baseline["model_entities"]), [e["word"] for e in found]
    for entry, (group, word, start, end, score, promoted, role, superseded_by) in zip(found, baseline["model_entities"]):
        assert (entry["entity_group"], entry["word"], entry["start"], entry["end"]) == (group, word, start, end)
        assert isinstance(entry["score"], float) and abs(entry["score"] - score) <= SCORE_TOLERANCE, entry
        assert entry["promoted"] is promoted, entry
        assert entry.get("role") == role and entry.get("superseded_by") == superseded_by, entry
        if word in FRAGMENTS:
            assert entry["promoted"] is False, entry
    superseded = [(e["entity_group"], e["word"], e["start"], e["end"], e["superseded_by"])
                  for e in extraction["raw_entities"] if e.get("source") != "model" and "superseded_by" in e]
    assert superseded == baseline["superseded_rule_entries"]
    assert extraction["person_names"] == baseline["person_names"]
    assert extraction["locations"] == baseline["locations"]
    assert extraction["dates"] == baseline["dates"]

    # On these transcripts the model changes no field: same as rules only
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", None)
    _, rules_only = run_golden(text, language)
    assert field_projection(rules_only) == projection


def test_all_model_entities_are_exact_slices_and_fragments_are_never_promoted(model_enabled):
    entities = []
    for name, language, text, _ in ta.GOLDEN:
        extraction, _ = run_golden(text, language)
        entities += [(text, e) for e in model_entities(extraction)]
    assert len(entities) == sum(len(b["model_entities"]) for b in BASELINE.values()) == 21
    assert all(text[e["start"]:e["end"]] == e["word"] for text, e in entities)
    assert {e["word"] for _, e in entities if not e["promoted"]} >= FRAGMENTS
    assert not any(e["promoted"] for _, e in entities if e["word"] in FRAGMENTS)


def test_golden_07_person_names_are_in_model_then_rule_order(model_enabled):
    """Documented: promoted model persons come first (rules only: ['Ramesh Kumar', 'Sharma'])."""
    name, language, text, _ = ta.GOLDEN[6]
    assert name.startswith("07")
    extraction, _ = run_golden(text, language)
    assert extraction["person_names"] == ["Sharma", "Ramesh Kumar"]
