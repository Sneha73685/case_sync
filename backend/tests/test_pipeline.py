"""
Background processing pipeline (services/pipeline.py).

Speech-to-text and extraction are fakes; nothing leaves the process. Every
case, recording and row is synthetic, in the isolated test database and
upload folder.
"""

import asyncio
import logging
import threading
import time
import uuid
from pathlib import Path

import pytest
from conftest import legacy_approve

from core.config import settings
from database import SessionLocal
from models.models import (
    Case, CaseStatusEnum, Entity, FIRDraft, LanguageEnum, Transcript, TranscriptOrigin,
)
from services import pipeline
from services.pipeline import (
    AUDIO_MISSING, EXTRACTION_FAILED, INTERNAL, PIPELINE_ERROR_CODES, mark_queued, process_case,
)
from asr_fakes import install_fake_asr
from services.asr.errors import ASR_ERROR_CLASSES, AsrTimeoutError
from services.extraction import extraction_service

STATEMENT = "My name is Asha Verma. It happened near Lakeview Market."
SECRET = "provider-secret-text-zq81"


def asr_result(text=STATEMENT, language="en"):
    """A result in the shape older fakes returned: the fake adapter uses only its text."""
    return {
        "text": text, "language": language, "confidence": 0.91, "duration": 12.5,
        "word_count": len(text.split()), "is_real": True, "service": "deepgram",
        "reported_language": language, "model": "nova-2", "requested_language": None,
        "request_options": {"model": "nova-2", "detect_language": "true", "mip_opt_out": "true"},
    }


def extraction_result(text):
    return {
        "person_names": ["Asha Verma"], "locations": ["Lakeview Market"], "dates": [],
        "incident": text, "raw_entities": [{"text": "Asha Verma", "label": "PER", "source": "fake"}],
    }


def status_of(case_id):
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        return None if case is None else case.processing_status


def snapshot(case_id):
    """Everything the pipeline may write for a case, read in a fresh session."""
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        transcripts = session.query(Transcript).filter(Transcript.case_id == case_id) \
            .order_by(Transcript.version_number).all()
        entity = session.query(Entity).filter(Entity.case_id == case_id).first()
        return {
            "status": case.processing_status, "code": case.processing_error_code,
            "updated_at": case.processing_updated_at, "attempts": case.processing_attempts,
            "review_status": case.status, "language": case.language,
            "transcripts": [(t.id, t.version_number, t.origin, t.text) for t in transcripts],
            "entity": None if entity is None else (entity.source_transcript_id, entity.person_names,
                                                   entity.extracted_at is not None),
        }


@pytest.fixture(autouse=True)
def fresh_lock(monkeypatch):
    """A new lock per test: each test runs its own event loop."""
    monkeypatch.setattr(pipeline, "PROCESSING_LOCK", asyncio.Lock())


@pytest.fixture()
def new_case():
    """``new_case(audio=True, attempts=None)``: a queued case, optionally with a stored recording."""
    created = []

    def make(audio=True, attempts=None, extension=".wav", declared_language=None):
        with SessionLocal() as session:
            case = Case(language=LanguageEnum.ENGLISH, police_station="Synthetic P.S.",
                        complainant_name="Synthetic Person", declared_language=declared_language)
            session.add(case)
            session.flush()
            mark_queued(case)
            case.processing_attempts = attempts
            session.commit()
            case_id = case.id
        path = Path(settings.UPLOAD_DIR) / f"{case_id}{extension}"
        if audio:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic audio bytes")
        created.append(path)
        return case_id

    yield make
    for path in created:
        if path.exists():
            path.unlink()


@pytest.fixture()
def fakes(monkeypatch):
    """Fake speech-to-text and extraction; records calls and the status seen inside each."""
    record = {"transcribe": [], "extract": [], "status_in_transcribe": [], "status_in_extract": [],
              "extract_threads": []}
    behaviour = {"transcribe": None, "extract": None, "language": "en"}

    async def transcribe(path, language=None):
        # Given the converted copy, <case_id>.16k.wav
        case_id = uuid.UUID(Path(path).name.split(".")[0])
        record["transcribe"].append(case_id)
        record["status_in_transcribe"].append(status_of(case_id))
        if behaviour["transcribe"] is not None:
            return await behaviour["transcribe"](case_id, path)
        return asr_result(language=behaviour["language"])

    async def extract(text, language="en"):
        record["extract"].append((text, language))
        record["extract_threads"].append(threading.get_ident())
        if behaviour["extract"] is not None:
            return behaviour["extract"](text, language)
        return extraction_result(text)

    install_fake_asr(monkeypatch, transcribe)
    monkeypatch.setattr(extraction_service, "extract_entities", extract)
    return record, behaviour


def run(case_id, **kwargs):
    return asyncio.run(process_case(case_id, **kwargs))


# ============================================================ lifecycle

def test_a_case_goes_queued_transcribing_extracting_ready(new_case, fakes):
    record, _ = fakes
    case_id = new_case()
    assert status_of(case_id) == "queued"

    assert run(case_id, audio_filename="statement.wav") == "ready"

    assert record["status_in_transcribe"] == ["transcribing"]
    # Extraction reads its input after the move to "extracting" is committed
    after = snapshot(case_id)
    assert (after["status"], after["code"], after["attempts"]) == ("ready", None, 1)
    assert after["updated_at"] is not None
    assert after["review_status"] == CaseStatusEnum.DRAFT  # the review workflow is untouched


def test_the_status_is_extracting_while_extraction_runs(new_case, fakes):
    record, behaviour = fakes
    case_id = new_case()
    behaviour["extract"] = lambda text, language: (record["status_in_extract"].append(status_of(case_id))
                                                  or extraction_result(text))
    run(case_id)
    assert record["status_in_extract"] == ["extracting"]


def test_transcript_version_1_is_machine_output_with_its_metadata(new_case, fakes):
    case_id = new_case(declared_language="hi")

    run(case_id, audio_filename="statement.wav")

    with SessionLocal() as session:
        versions = session.query(Transcript).filter(Transcript.case_id == case_id).all()
        assert len(versions) == 1
        v1 = versions[0]
        assert (v1.version_number, v1.origin, v1.text) == (1, TranscriptOrigin.ASR_ORIGINAL, STATEMENT)
        # No person produced this text: no author, no identity assurance
        assert v1.author_label is None and v1.identity_assurance is None
        assert v1.correction_reason is None and v1.parent_version_id is None
        assert (v1.audio_filename, v1.duration_seconds) == ("statement.wav", "12.5")
        assert (v1.asr_metadata["engine"], v1.asr_metadata["model"]) == ("fake", "fake-asr")
        assert v1.asr_metadata["model_revision"] == "fake-revision-1"
        assert v1.asr_metadata["decoding"]["condition_on_previous_text"] is False
        # Forced from the declaration, never detected
        assert v1.asr_metadata["requested_language"] == "hi"
        assert v1.asr_metadata["detected_language"] == "hi"
        assert (v1.asr_metadata["declared_language"], v1.asr_metadata["language_source"]) == (
            "hi", "declared")
        assert v1.asr_metadata["segment_count"] == len(v1.segments) == 2
        assert [s.text for s in v1.segments] == [v1.text[s.char_start:s.char_end] for s in v1.segments]
        assert session.get(Case, case_id).language == LanguageEnum.HINDI


def test_without_a_given_name_the_stored_file_name_is_recorded(new_case, fakes):
    case_id = new_case(extension=".m4a")
    run(case_id)
    with SessionLocal() as session:
        v1 = session.query(Transcript).filter(Transcript.case_id == case_id).one()
        assert v1.audio_filename == f"{case_id}.m4a"


def test_entities_are_linked_to_the_version_they_came_from(new_case, fakes, client):
    record, _ = fakes
    case_id = new_case()

    run(case_id)

    after = snapshot(case_id)
    v1_id = after["transcripts"][0][0]
    assert after["entity"] == (v1_id, ["Asha Verma"], True)
    assert record["extract"] == [(STATEMENT, "en")]
    # Exactly as a manual extraction is reported: a current, not stale, suggestion
    entities = client.get(f"/api/ner/entities/{case_id}").json()
    assert entities["source_transcript_id"] == str(v1_id)
    assert entities["source_version_number"] == 1 and entities["is_stale"] is False
    assert entities["locations"] == ["Lakeview Market"]


def test_no_draft_is_generated(new_case, fakes):
    case_id = new_case()
    run(case_id)
    with SessionLocal() as session:
        assert session.query(FIRDraft).filter(FIRDraft.case_id == case_id).count() == 0


# ============================================================ failures

@pytest.mark.parametrize("error_class", ASR_ERROR_CLASSES, ids=lambda c: c.code)
def test_speech_to_text_failures_store_their_stable_code(new_case, fakes, error_class, caplog):
    _, behaviour = fakes

    async def failing(case_id, path):
        raise error_class(http_status=503)

    behaviour["transcribe"] = failing
    case_id = new_case()

    with caplog.at_level(logging.DEBUG):
        assert run(case_id) == "failed"

    after = snapshot(case_id)
    assert (after["status"], after["code"], after["attempts"]) == ("failed", error_class.code, 1)
    assert after["transcripts"] == [] and after["entity"] is None
    assert (Path(settings.UPLOAD_DIR) / f"{case_id}.wav").exists()  # the audio is kept
    assert error_class.message not in caplog.text


def test_a_case_without_its_recording_fails_with_audio_missing(new_case, fakes):
    record, _ = fakes
    case_id = new_case(audio=False)

    assert run(case_id) == "failed"

    assert snapshot(case_id)["code"] == AUDIO_MISSING
    assert record["transcribe"] == []


def test_a_recording_removed_during_the_run_is_audio_missing(new_case, fakes):
    _, behaviour = fakes

    async def gone(case_id, path):
        raise FileNotFoundError(path)

    behaviour["transcribe"] = gone
    case_id = new_case()
    run(case_id)
    assert snapshot(case_id)["code"] == AUDIO_MISSING


def test_an_extraction_failure_is_extraction_failed_and_keeps_the_transcript(new_case, fakes, caplog):
    _, behaviour = fakes

    def boom(text, language):
        raise RuntimeError(f"model exploded: {SECRET} {text}")

    behaviour["extract"] = boom
    case_id = new_case()

    with caplog.at_level(logging.DEBUG):
        assert run(case_id) == "failed"

    after = snapshot(case_id)
    assert (after["status"], after["code"]) == ("failed", EXTRACTION_FAILED)
    # The transcription stage completed and stays; the failed stage stored nothing
    assert [t[1:3] for t in after["transcripts"]] == [(1, TranscriptOrigin.ASR_ORIGINAL)]
    assert after["entity"] is None
    assert (Path(settings.UPLOAD_DIR) / f"{case_id}.wav").exists()
    assert SECRET not in caplog.text and STATEMENT not in caplog.text
    assert "RuntimeError" in caplog.text


def test_an_unexpected_exception_is_internal_and_logs_only_its_type(new_case, fakes, caplog):
    _, behaviour = fakes

    async def broken(case_id, path):
        raise KeyError(SECRET)

    behaviour["transcribe"] = broken
    case_id = new_case()

    with caplog.at_level(logging.DEBUG):
        assert run(case_id) == "failed"

    assert snapshot(case_id)["code"] == INTERNAL
    assert SECRET not in caplog.text
    assert "KeyError" in caplog.text


def test_every_stored_code_is_a_stable_code(new_case, fakes):
    """The status holds a code, never provider or exception text."""
    _, behaviour = fakes

    async def failing(case_id, path):
        raise AsrTimeoutError()

    behaviour["transcribe"] = failing
    case_id = new_case()
    run(case_id)
    code = snapshot(case_id)["code"]
    assert code in PIPELINE_ERROR_CODES and code == "asr_timeout"
    assert set(PIPELINE_ERROR_CODES) == {
        "asr_not_configured", "asr_auth", "asr_rate_limited", "asr_provider", "asr_timeout",
        "asr_network", "asr_empty", "asr_model_unavailable", "asr_engine", "audio_conversion_failed", "audio_conversion_timeout",
        "audio_tools_unavailable", "audio_missing", "extraction_failed", "interrupted", "internal"}


def test_a_failure_while_storing_the_transcript_stores_nothing_of_it(new_case, fakes, monkeypatch):
    """No partial result: version 1 and the move to extracting are one transaction."""
    from services import transcript_versions

    def broken_builder(*args, **kwargs):
        raise ValueError("synthetic")

    monkeypatch.setattr(pipeline, "new_original_transcript", broken_builder)
    case_id = new_case()

    assert run(case_id) == "failed"

    after = snapshot(case_id)
    assert (after["code"], after["transcripts"], after["entity"]) == (INTERNAL, [], None)
    assert transcript_versions.new_original_transcript is not broken_builder


def test_a_failure_while_storing_entities_stores_none(new_case, fakes, monkeypatch):
    """No partial result: the entities and the move to ready are one transaction."""
    real_store = pipeline.store_extraction

    def store_then_fail(db, *args, **kwargs):
        real_store(db, *args, **kwargs)  # flushed, not committed
        raise RuntimeError("synthetic")

    monkeypatch.setattr(pipeline, "store_extraction", store_then_fail)
    case_id = new_case()

    assert run(case_id) == "failed"

    after = snapshot(case_id)
    assert (after["code"], after["entity"]) == (INTERNAL, None)
    assert len(after["transcripts"]) == 1


def test_a_rejected_segment_insert_rolls_back_everything_and_a_retry_succeeds(
        new_case, fakes, monkeypatch, caplog):
    """
    The database rejects one segment part-way through storing version 1 (the
    segment trigger, after the version row and the earlier segments were
    inserted). Nothing of the transaction is kept: no version, no segment, no
    change of the case's language; the case is failed / internal. A retry
    then stores version 1 and its segments normally.
    """
    from sqlalchemy import event
    from database import engine
    from models.models import TranscriptSegment
    from services.pipeline import claim_for_retry

    record, _ = fakes
    real_builder = pipeline.new_original_transcript
    sabotage = {"on": True}

    def builder_with_a_mismatched_last_segment(*args, **kwargs):
        version = real_builder(*args, **kwargs)
        if sabotage["on"]:
            last = version.segments[-1]
            # Not the version's text at its offsets: the insert trigger rejects it
            last.text = "x" * len(last.text)
        return version

    statements, rejections = [], []

    def before_execute(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("INSERT INTO TRANSCRIPT"):
            statements.append(statement.split("(")[0].split()[-1])

    def on_error(context):
        rejections.append(str(context.original_exception))

    monkeypatch.setattr(pipeline, "new_original_transcript", builder_with_a_mismatched_last_segment)
    event.listen(engine, "before_cursor_execute", before_execute)
    event.listen(engine, "handle_error", on_error)
    try:
        with SessionLocal() as session:
            segments_before = session.query(TranscriptSegment).count()
        case_id = new_case(declared_language="hi")

        with caplog.at_level(logging.INFO):
            assert run(case_id, audio_filename="statement.wav") == "failed"
    finally:
        event.remove(engine, "before_cursor_execute", before_execute)
        event.remove(engine, "handle_error", on_error)

    # The version row, then its segments, were sent; a segment was rejected
    assert statements[:2] == ["transcripts", "transcript_segments"]
    assert any("a transcript segment must belong" in message for message in rejections)

    # Nothing of the failed transaction was kept
    after = snapshot(case_id)
    assert (after["status"], after["code"], after["attempts"]) == ("failed", INTERNAL, 1)
    assert (after["transcripts"], after["entity"]) == ([], None)
    assert after["language"] == LanguageEnum.ENGLISH  # not moved to the transcript's language
    assert after["review_status"] == CaseStatusEnum.DRAFT
    with SessionLocal() as session:
        assert session.query(TranscriptSegment).count() == segments_before
        assert session.query(FIRDraft).filter(FIRDraft.case_id == case_id).count() == 0
    assert (Path(settings.UPLOAD_DIR) / f"{case_id}.wav").exists()  # the recording is kept

    # The internal failure is logged by type only: never the database's message or the text
    assert f"Processing of case {case_id} failed: IntegrityError" in caplog.text
    assert f"Processing of case {case_id} failed: {INTERNAL}" in caplog.text
    assert "a transcript segment must belong" not in caplog.text
    assert STATEMENT not in caplog.text

    # A retry, with nothing rejected this time, completes normally
    sabotage["on"] = False
    with SessionLocal() as session:
        assert claim_for_retry(session, case_id) is True
        session.commit()
    assert status_of(case_id) == "queued"

    assert run(case_id, audio_filename="statement.wav") == "ready"

    assert record["transcribe"] == [case_id, case_id]
    after = snapshot(case_id)
    assert (after["status"], after["code"], after["attempts"]) == ("ready", None, 2)
    assert after["language"] == LanguageEnum.HINDI
    [(v1_id, number, origin, text)] = after["transcripts"]
    assert (number, origin, text) == (1, TranscriptOrigin.ASR_ORIGINAL, STATEMENT)
    assert after["entity"] == (v1_id, ["Asha Verma"], True)
    with SessionLocal() as session:
        v1 = session.get(Transcript, v1_id)
        segments = sorted(v1.segments, key=lambda segment: segment.segment_index)
        assert v1.asr_metadata["segment_count"] == len(segments) == 2
        assert [s.segment_index for s in segments] == [0, 1]
        assert [s.text for s in segments] == ["My name is Asha Verma.", "It happened near Lakeview Market."]
        assert [s.text for s in segments] == [v1.text[s.char_start:s.char_end] for s in segments]
        assert all(s.words_json for s in segments)
        assert session.query(TranscriptSegment).count() == segments_before + 2


def test_a_failure_leaves_the_review_status_and_registration_alone(new_case, fakes):
    _, behaviour = fakes

    async def failing(case_id, path):
        raise AsrTimeoutError()

    behaviour["transcribe"] = failing
    case_id = new_case()
    run(case_id)
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        assert (case.status, case.police_station, case.complainant_name) == (
            CaseStatusEnum.DRAFT, "Synthetic P.S.", "Synthetic Person")


# ============================================================ existing transcripts and resume

def _store_v1(case_id, text="Stored earlier synthetic statement."):
    with SessionLocal() as session:
        transcript = Transcript(case_id=case_id, version_number=1, origin=TranscriptOrigin.ASR_ORIGINAL,
                                text=text, audio_filename="earlier.wav")
        session.add(transcript)
        session.commit()
        return transcript.id


def _set(case_id, **values):
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        for name, value in values.items():
            setattr(case, name, value)
        session.commit()


def test_resume_after_a_failed_extraction_runs_only_extraction(new_case, fakes):
    """What a retry will do: the existing version 1 is used, never transcribed again."""
    record, _ = fakes
    case_id = new_case(attempts=1)
    v1 = _store_v1(case_id)
    _set(case_id, processing_status="failed", processing_error_code=EXTRACTION_FAILED)
    with SessionLocal() as session:  # queued again, as a retry will
        mark_queued(session.get(Case, case_id))
        session.commit()

    assert run(case_id) == "ready"

    assert record["transcribe"] == []
    after = snapshot(case_id)
    assert after["transcripts"] == [(v1, 1, TranscriptOrigin.ASR_ORIGINAL, "Stored earlier synthetic statement.")]
    assert after["entity"][0] == v1
    assert (after["status"], after["code"], after["attempts"]) == ("ready", None, 2)
    assert record["extract"] == [("Stored earlier synthetic statement.", "en")]


def test_resume_after_a_failed_transcription_transcribes(new_case, fakes):
    record, _ = fakes
    case_id = new_case(attempts=1)
    _set(case_id, processing_status="failed", processing_error_code="asr_timeout")

    assert run(case_id) == "ready"

    assert record["transcribe"] == [case_id]
    assert snapshot(case_id)["attempts"] == 2


def test_resume_extracts_from_the_current_version_after_corrections(new_case, fakes):
    from services.transcript_versions import create_correction

    record, _ = fakes
    case_id = new_case()
    _store_v1(case_id)
    with SessionLocal() as session:
        assert create_correction(session, case_id, "Corrected synthetic statement.", 1).status == "created"

    run(case_id)

    after = snapshot(case_id)
    v2 = [t for t in after["transcripts"] if t[1] == 2][0][0]
    assert after["entity"][0] == v2
    assert record["extract"] == [("Corrected synthetic statement.", "en")]


def test_a_version_1_stored_during_transcription_is_never_overwritten(new_case, fakes):
    _, behaviour = fakes
    stored = {}

    async def racing(case_id, path):
        # Another writer stores version 1 while the provider is answering
        stored["v1"] = _store_v1(case_id, text="The version stored first.")
        return asr_result(text="A different, later result.")

    behaviour["transcribe"] = racing
    case_id = new_case()

    assert run(case_id) == "ready"

    after = snapshot(case_id)
    assert after["transcripts"] == [(stored["v1"], 1, TranscriptOrigin.ASR_ORIGINAL, "The version stored first.")]
    assert after["entity"][0] == stored["v1"]


def test_a_correction_during_extraction_discards_the_result(new_case, fakes):
    from services.transcript_versions import create_correction

    _, behaviour = fakes
    case_id = new_case()

    def correct_meanwhile(text, language):
        with SessionLocal() as session:
            assert create_correction(session, case_id, "Corrected meanwhile.", 1).status == "created"
        return extraction_result(text)

    behaviour["extract"] = correct_meanwhile

    assert run(case_id) == "failed"

    after = snapshot(case_id)
    assert (after["code"], after["entity"]) == (EXTRACTION_FAILED, None)
    assert [t[1] for t in after["transcripts"]] == [1, 2]


# ============================================================ deletion and approval

def test_a_case_deleted_while_waiting_is_left_alone(new_case, fakes):
    record, _ = fakes
    case_id = new_case()
    with SessionLocal() as session:
        session.delete(session.get(Case, case_id))
        session.commit()

    assert run(case_id) is None
    assert record["transcribe"] == [] and status_of(case_id) is None


def test_a_case_deleted_during_transcription_stores_nothing(new_case, fakes):
    _, behaviour = fakes

    async def delete_meanwhile(case_id, path):
        with SessionLocal() as session:
            session.delete(session.get(Case, case_id))
            session.commit()
        return asr_result()

    behaviour["transcribe"] = delete_meanwhile
    case_id = new_case()

    assert run(case_id) is None
    with SessionLocal() as session:
        assert session.query(Transcript).filter(Transcript.case_id == case_id).count() == 0


def test_a_case_deleted_during_extraction_stores_nothing(new_case, fakes):
    _, behaviour = fakes
    case_id = new_case()

    def delete_meanwhile(text, language):
        from services.case_files import delete_case_and_files
        with SessionLocal() as session:
            delete_case_and_files(session, session.get(Case, case_id))
        return extraction_result(text)

    behaviour["extract"] = delete_meanwhile

    assert run(case_id) is None
    with SessionLocal() as session:
        assert session.query(Entity).filter(Entity.case_id == case_id).count() == 0


def test_an_approved_case_is_never_processed(new_case, fakes):
    record, _ = fakes
    case_id = new_case()
    legacy_approve(case_id, draft=False)  # SQL: the models refuse it without a snapshot

    assert run(case_id) is None

    assert record["transcribe"] == []
    assert snapshot(case_id)["status"] == "queued" and snapshot(case_id)["attempts"] is None


# ============================================================ the lock

def test_two_jobs_are_serialised_and_the_waiting_one_stays_queued(new_case, fakes):
    record, behaviour = fakes
    first, second = new_case(), new_case()
    observed = {}

    async def scenario():
        release = asyncio.Event()
        first_started = asyncio.Event()
        running = {"now": 0, "max": 0}

        async def slow(case_id, path):
            running["now"] += 1
            running["max"] = max(running["max"], running["now"])
            if case_id == first:
                first_started.set()
                await release.wait()
            running["now"] -= 1
            return asr_result()

        behaviour["transcribe"] = slow
        task_one = asyncio.create_task(process_case(first))
        await first_started.wait()
        task_two = asyncio.create_task(process_case(second))
        for _ in range(20):  # give the second job every chance to start
            await asyncio.sleep(0)
        observed["while_first_runs"] = (status_of(first), status_of(second), list(record["transcribe"]))
        observed["attempts_of_waiting"] = snapshot(second)["attempts"]
        release.set()
        results = await asyncio.gather(task_one, task_two)
        observed["max_running"] = running["max"]
        return results

    assert asyncio.run(scenario()) == ["ready", "ready"]

    # The waiting job wrote nothing: still queued, not transcribing, no attempt counted
    assert observed["while_first_runs"] == ("transcribing", "queued", [first])
    assert observed["attempts_of_waiting"] is None
    assert observed["max_running"] == 1
    assert record["transcribe"] == [first, second]


def test_the_lock_is_released_after_a_failure(new_case, fakes):
    _, behaviour = fakes
    first, second = new_case(), new_case()

    async def fail_first(case_id, path):
        if case_id == first:
            raise AsrTimeoutError()
        return asr_result()

    behaviour["transcribe"] = fail_first

    async def scenario():
        return await asyncio.gather(process_case(first), process_case(second))

    assert asyncio.run(scenario()) == ["failed", "ready"]
    assert not pipeline.PROCESSING_LOCK.locked()


def test_there_is_one_module_level_lock():
    import importlib
    import inspect

    source = inspect.getsource(importlib.import_module("services.pipeline"))
    assert source.count("asyncio.Lock()") == 1
    assert "threading.Lock" not in source and "Semaphore" not in source


# ============================================================ the event loop stays responsive

def test_extraction_runs_in_a_worker_thread_and_the_loop_keeps_running(new_case, fakes):
    record, behaviour = fakes
    case_id = new_case()

    def blocking(text, language):
        time.sleep(0.5)  # a model holding the CPU, without awaiting
        return extraction_result(text)

    behaviour["extract"] = blocking

    async def scenario():
        loop_thread = threading.get_ident()
        ticks = []
        stop = asyncio.Event()

        async def ticker():
            while not stop.is_set():
                ticks.append(time.monotonic())
                await asyncio.sleep(0.02)

        ticking = asyncio.create_task(ticker())
        result = await process_case(case_id)
        stop.set()
        await ticking
        return result, loop_thread, ticks

    result, loop_thread, ticks = asyncio.run(scenario())

    assert result == "ready"
    assert record["extract_threads"] and record["extract_threads"][0] != loop_thread
    # The loop kept ticking through the half-second extraction
    assert len(ticks) >= 10
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.25


# ============================================================ mark_queued

def test_mark_queued_sets_the_queue_state_and_leaves_the_attempts(new_case):
    case_id = new_case(attempts=3)
    _set(case_id, processing_status="failed", processing_error_code="asr_network")
    with SessionLocal() as session:
        case = session.get(Case, case_id)
        mark_queued(case)
        session.commit()
    after = snapshot(case_id)
    assert (after["status"], after["code"], after["attempts"]) == ("queued", None, 3)
