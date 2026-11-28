"""Entity extraction stays grounded in, and traceable to, the source text."""

import asyncio

from services.extraction import extraction_service
from services.extraction.ner import NER_MIN_CONFIDENCE, pretrained_ner


def extract(text, language="en"):
    return asyncio.run(extraction_service.extract_entities(text, language))


def test_missing_entities_are_not_filled_in():
    for text, language in (("Something happened and I need help.", "en"), ("कुछ हुआ और मुझे मदद चाहिए।", "hi"), ("", "en")):
        result = extract(text, language)
        assert result["person_names"] == []
        assert result["locations"] == []
        assert result["dates"] == []
        assert result["raw_entities"] == []


def test_ordinary_words_are_not_extracted_as_names_or_places():
    result = extract("I am going to the market in the morning and at night i am very worried.")
    assert result["person_names"] == []
    assert result["locations"] == []


def test_names_are_not_matched_inside_other_words():
    """Previously a built-in name list turned 'Amitabh' into 'Amit'."""
    result = extract("Amitabhji and Priyanka were there.")
    assert "Amit" not in result["person_names"]
    assert "Priya" not in result["person_names"]


def test_every_extracted_value_is_a_traceable_span_of_the_source():
    text = "My name is Asha Verma. On 3 March 2026 at 9:30 PM my bag was taken near Lake Road in Delhi."
    result = extract(text)

    assert result["person_names"] == ["Asha Verma"]
    assert "3 March 2026" in result["dates"] and "9:30 PM" in result["dates"]
    assert "Delhi" in result["locations"]

    values = result["person_names"] + result["locations"] + result["dates"]
    traced = set()
    for raw in result["raw_entities"]:
        assert raw["source"] == "regex"
        assert text[raw["start"]:raw["end"]] == raw["word"]
        traced.add(raw["word"])
    assert set(values) <= traced


def test_hindi_values_are_traceable_spans():
    text = "मेरा नाम सुमित कुमार है। यह घटना सेक्टर 14 में 22 मार्च 2026 को हुई।"
    result = extract(text, "hi")
    assert result["person_names"] == ["सुमित कुमार"]
    assert "सेक्टर 14" in result["locations"]
    assert "22 मार्च 2026" in result["dates"]
    for raw in result["raw_entities"]:
        assert text[raw["start"]:raw["end"]] == raw["word"]


def test_incident_statement_is_verbatim():
    text = "  Sir, I want to report this. I desire justice. My phone was taken yesterday.  "
    assert extract(text)["incident"] == text.strip()


def test_extraction_order_is_deterministic():
    text = "I met Mr. Dev Rao near Lake Road, then Mr. Arun Shah in Delhi and Mumbai."
    assert extract(text) == extract(text)
    assert extract(text)["person_names"] == ["Dev Rao", "Arun Shah"]


def test_uncertain_model_output_is_recorded_but_not_promoted(monkeypatch):
    text = "Asha Verma met Dev. Lakeview staff watched."

    def fake_pipeline(_text):
        return [
            {"entity_group": "PER", "word": "Asha Verma", "start": 0, "end": 10, "score": 0.98},
            {"entity_group": "PER", "word": "Dev", "start": 15, "end": 18, "score": NER_MIN_CONFIDENCE - 0.2},
            {"entity_group": "LOC", "word": "##view", "start": 24, "end": 28, "score": 0.99},
            {"entity_group": "ORG", "word": "Lakeview", "start": 20, "end": 28, "score": 0.99},
        ]

    monkeypatch.setattr(pretrained_ner, "ner_pipeline", fake_pipeline)
    result = extract(text)

    assert result["person_names"] == ["Asha Verma"]
    assert result["locations"] == []
    by_word = {raw["word"]: raw for raw in result["raw_entities"] if raw["source"] == "model"}
    assert by_word["Asha Verma"]["promoted"] is True
    assert by_word["Dev"]["promoted"] is False        # low confidence
    assert by_word["view"]["promoted"] is False       # word fragment (recorded as its source span)
    assert by_word["Lakeview"]["promoted"] is False   # unsupported entity type
    assert by_word["Dev"]["score"] == NER_MIN_CONFIDENCE - 0.2  # kept for traceability


def test_extraction_works_without_the_model():
    assert pretrained_ner.ner_pipeline is None
    assert extract("My name is Asha Verma.")["person_names"] == ["Asha Verma"]


# ---------------------------------------------------------------- source fidelity

FIDELITY_TEXT = "Mr. O'Brien-Rao of St. Mary's Colony"


def reconstructing_pipeline(_text):
    """
    Synthetic stand-in for the tokenizer pipeline. Like the real one, its
    `word` values are re-assembled from tokens and deliberately differ from
    the source (spaces around apostrophes and hyphens, changed case).
    """
    return [
        {"entity_group": "PER", "word": "O ' Brien - Rao", "start": 4, "end": 15, "score": 0.95},
        {"entity_group": "LOC", "word": "st . mary ' s colony", "start": 19, "end": 36, "score": 0.99},
    ]


def test_promoted_entities_are_exact_source_spans(monkeypatch):
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", reconstructing_pipeline)
    result = extract(FIDELITY_TEXT)

    assert result["person_names"] == ["O'Brien-Rao"]
    assert result["locations"] == ["St. Mary's Colony"]

    everything = result["person_names"] + result["locations"]
    for reconstructed in ("O ' Brien", "O ' Brien - Rao", "st . mary ' s colony", "Mary ' s"):
        assert reconstructed not in everything
    for value in everything:
        assert value in FIDELITY_TEXT  # punctuation, apostrophes and hyphens intact


def test_raw_entities_are_source_grounded(monkeypatch):
    monkeypatch.setattr(pretrained_ner, "ner_pipeline", reconstructing_pipeline)
    result = extract(FIDELITY_TEXT)

    model_entries = [raw for raw in result["raw_entities"] if raw["source"] == "model"]
    assert [raw["word"] for raw in model_entries] == ["O'Brien-Rao", "St. Mary's Colony"]
    for raw in result["raw_entities"]:  # model and regex entries alike
        assert FIDELITY_TEXT[raw["start"]:raw["end"]] == raw["word"]
    assert "O ' Brien - Rao" not in str(result)


def test_entities_with_missing_or_invalid_offsets_are_skipped(monkeypatch):
    text = "Asha Verma met Dev."
    length = len(text)

    def bad_offsets_pipeline(_text):
        return [
            {"entity_group": "PER", "word": "Ghost One", "score": 0.99},                              # no offsets
            {"entity_group": "PER", "word": "Ghost Two", "start": None, "end": 4, "score": 0.99},
            {"entity_group": "PER", "word": "Ghost Three", "start": 5, "end": 5, "score": 0.99},      # empty
            {"entity_group": "PER", "word": "Ghost Four", "start": 9, "end": 4, "score": 0.99},       # reversed
            {"entity_group": "PER", "word": "Ghost Five", "start": -3, "end": 4, "score": 0.99},      # negative
            {"entity_group": "PER", "word": "Ghost Six", "start": 0, "end": length + 5, "score": 0.99},  # past end
            {"entity_group": "PER", "word": "Ghost Seven", "start": "0", "end": "4", "score": 0.99},  # not integers
            {"entity_group": "PER", "word": "Ghost Eight", "start": 4, "end": 5, "score": 0.99},      # whitespace only
            {"entity_group": "PER", "word": "Asha Verma", "start": 0, "end": 10, "score": 0.99},      # valid
        ]

    monkeypatch.setattr(pretrained_ner, "ner_pipeline", bad_offsets_pipeline)
    result = extract(text)

    assert result["person_names"] == ["Asha Verma"]
    assert "Ghost" not in str(result)
    assert [raw["word"] for raw in result["raw_entities"] if raw["source"] == "model"] == ["Asha Verma"]


def test_span_inside_a_word_is_not_promoted(monkeypatch):
    text = "Asha met Devendra."

    def partial_pipeline(_text):
        return [{"entity_group": "PER", "word": "Dev", "start": 9, "end": 12, "score": 0.99}]

    monkeypatch.setattr(pretrained_ner, "ner_pipeline", partial_pipeline)
    result = extract(text)

    assert result["person_names"] == []
    entry = [raw for raw in result["raw_entities"] if raw["source"] == "model"][0]
    assert entry["word"] == "Dev" and entry["promoted"] is False


def test_surrounding_whitespace_is_trimmed_without_altering_the_value(monkeypatch):
    text = "I met  Asha Verma  today."

    def padded_pipeline(_text):
        return [{"entity_group": "PER", "word": "asha verma", "start": 6, "end": 18, "score": 0.99}]

    monkeypatch.setattr(pretrained_ner, "ner_pipeline", padded_pipeline)
    result = extract(text)
    entry = [raw for raw in result["raw_entities"] if raw["source"] == "model"][0]

    assert result["person_names"] == ["Asha Verma"]
    assert (entry["start"], entry["end"]) == (7, 17)
    assert text[entry["start"]:entry["end"]] == "Asha Verma"
