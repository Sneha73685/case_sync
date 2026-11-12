"""Deleting a case removes that case's files only. Synthetic files throughout."""

import os
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException

from core.config import settings
from models.models import Case, CaseStatusEnum, Entity, Transcript
from services.case_files import (
    STAGED_SUFFIX, delete_case_and_files, find_case_files, find_case_pdfs,
)
from services.pdf_service import pdf_service

ENDPOINTS = ["/api/review/case/{id}", "/api/upload/audio/{id}"]


def audio_file(case_id, ext=".wav") -> Path:
    path = Path(settings.UPLOAD_DIR) / f"{case_id}{ext}"
    path.write_bytes(b"synthetic audio bytes")
    return path


def pdf_file(case_id, stamp="20260101_120000") -> Path:
    """PDF named the current way: complete case UUID."""
    Path(settings.PDF_OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    path = Path(settings.PDF_OUTPUT_DIR) / f"FIR_{case_id}_{stamp}.pdf"
    path.write_bytes(b"%PDF synthetic")
    return path


def legacy_pdf_file(case_id, stamp="20250101_120000") -> Path:
    """PDF named the old way: first eight characters of the case ID only."""
    Path(settings.PDF_OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    path = Path(settings.PDF_OUTPUT_DIR) / f"FIR_{str(case_id)[:8]}_{stamp}.pdf"
    path.write_bytes(b"%PDF synthetic legacy")
    return path


def colliding_ids():
    """Two case IDs that share their first eight characters."""
    prefix = uuid4().hex[:8]
    return (
        UUID(f"{prefix}-aaaa-4aaa-8aaa-aaaaaaaaaaaa"),
        UUID(f"{prefix}-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
    )


def exists_in_db(db, case_id) -> bool:
    db.expire_all()
    return db.query(Case).filter(Case.id == case_id).first() is not None


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_deleting_a_case_removes_only_its_own_files(client, db, make_case, endpoint):
    target = make_case(entities={"incident": "synthetic"})
    other = make_case(entities={"incident": "synthetic"})

    target_audio, target_pdf = audio_file(target.id, ".mp3"), pdf_file(target.id)
    other_audio, other_pdf = audio_file(other.id), pdf_file(other.id)
    legacy_audio = audio_file(uuid4())            # recording with no case (legacy naming)
    lookalike = Path(settings.UPLOAD_DIR) / f"{target.id}.wav.bak"
    lookalike.write_bytes(b"not an audio upload")
    target_id, other_id = target.id, other.id

    response = client.delete(endpoint.format(id=target_id))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 2
    assert response.json()["files_pending_cleanup"] == 0

    # The case, its rows and its files are gone
    assert not target_audio.exists() and not target_pdf.exists()
    assert not Path(str(target_audio) + STAGED_SUFFIX).exists()
    assert not exists_in_db(db, target_id)
    assert db.query(Transcript).filter(Transcript.case_id == target_id).count() == 0
    assert db.query(Entity).filter(Entity.case_id == target_id).count() == 0

    # Everything else is untouched
    for untouched in (other_audio, other_pdf, legacy_audio, lookalike):
        assert untouched.exists(), untouched.name
    assert other_audio.read_bytes() == b"synthetic audio bytes"
    assert exists_in_db(db, other_id)
    assert db.query(Transcript).filter(Transcript.case_id == other_id).count() == 1


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_missing_audio_file_is_handled_safely(client, db, make_case, endpoint):
    case = make_case()
    case_id = case.id
    assert find_case_files(case_id) == []

    response = client.delete(endpoint.format(id=case_id))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 0
    assert not exists_in_db(db, case_id)


def test_non_draft_case_and_its_audio_are_preserved(client, db, make_case):
    case = make_case()
    case.status = CaseStatusEnum.APPROVED
    db.commit()
    audio = audio_file(case.id)

    for endpoint in ENDPOINTS:
        assert client.delete(endpoint.format(id=case.id)).status_code == 400

    assert audio.exists()
    assert exists_in_db(db, case.id)


def test_unknown_or_invalid_case_deletes_nothing(client):
    bystander = audio_file(uuid4())
    for endpoint in ENDPOINTS:
        assert client.delete(endpoint.format(id=uuid4())).status_code == 404
        assert client.delete(endpoint.format(id="..%2F..%2Fetc")).status_code in (400, 404)
    assert bystander.exists()


def test_database_failure_restores_files_and_keeps_the_case(db, make_case, monkeypatch):
    case = make_case()
    case_id = case.id
    audio = audio_file(case_id)

    def failing_commit():
        raise RuntimeError("synthetic database failure")

    with monkeypatch.context() as patch:
        patch.setattr(db, "commit", failing_commit)
        with pytest.raises(HTTPException) as error:
            delete_case_and_files(db, case)

    assert error.value.status_code == 500
    assert audio.exists() and audio.read_bytes() == b"synthetic audio bytes"
    assert not Path(str(audio) + STAGED_SUFFIX).exists()
    assert exists_in_db(db, case_id)


def test_file_failure_leaves_database_and_files_unchanged(db, make_case, monkeypatch):
    case = make_case()
    case_id = case.id
    audio, pdf = audio_file(case_id), pdf_file(case_id)
    real_replace = os.replace

    def failing_replace(src, dst):
        if str(src).endswith(".pdf"):
            raise PermissionError("synthetic file failure")
        return real_replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", failing_replace)
        with pytest.raises(HTTPException) as error:
            delete_case_and_files(db, case)

    assert error.value.status_code == 500
    assert audio.exists() and pdf.exists()
    assert exists_in_db(db, case_id)


def test_uploaded_audio_is_stored_under_its_case_id_and_deleted_with_it(client, db, monkeypatch):
    from services.whisper_service import whisper_service

    async def fake_transcribe(path, language=None):
        return {"text": "Synthetic transcript.", "language": "en", "duration": 1.0}

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(whisper_service, "transcribe", fake_transcribe)

    response = client.post(
        "/api/upload/audio",
        files={"file": ("complaint recording.WAV", b"synthetic audio bytes", "audio/wav")},
    )
    assert response.status_code == 200
    case_id = response.json()["case_id"]

    stored = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    assert stored.exists()
    assert find_case_files(case_id) == [str(stored)]
    # The original filename is still what the database records
    from uuid import UUID
    transcript = db.query(Transcript).filter(Transcript.case_id == UUID(case_id)).one()
    assert transcript.audio_filename == "complaint recording.WAV"

    assert client.delete(f"/api/review/case/{case_id}").status_code == 200
    assert not stored.exists()


def test_failed_transcription_leaves_no_audio_or_case_behind(client, db, monkeypatch):
    from services.whisper_service import whisper_service

    async def failing_transcribe(path, language=None):
        raise Exception("synthetic transcription failure")

    monkeypatch.setattr(settings, "DEEPGRAM_API_KEY", "dg-synthetic-key-not-real")
    monkeypatch.setattr(whisper_service, "transcribe", failing_transcribe)
    files_before = set(os.listdir(settings.UPLOAD_DIR))
    cases_before = db.query(Case).count()

    response = client.post(
        "/api/upload/audio",
        files={"file": ("synthetic.wav", b"synthetic audio bytes", "audio/wav")},
    )

    assert response.status_code == 500
    assert set(os.listdir(settings.UPLOAD_DIR)) == files_before
    db.expire_all()
    assert db.query(Case).count() == cases_before


# ---------------------------------------------------------------- PDF ownership

@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_cases_sharing_first_eight_characters_keep_their_own_pdfs(client, db, make_case, endpoint):
    id_a, id_b = colliding_ids()
    assert str(id_a)[:8] == str(id_b)[:8]
    make_case(case_id=id_a)
    make_case(case_id=id_b)
    pdf_a, pdf_b = pdf_file(id_a), pdf_file(id_b)
    audio_b = audio_file(id_b)

    assert find_case_pdfs(id_a, db) == [str(pdf_a)]
    assert find_case_pdfs(id_b, db) == [str(pdf_b)]

    response = client.delete(endpoint.format(id=id_a))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 1
    assert not pdf_a.exists()
    assert pdf_b.exists() and audio_b.exists()
    assert exists_in_db(db, id_b)


def test_pdf_matching_requires_the_exact_full_case_id(db, make_case):
    id_a, id_b = colliding_ids()
    make_case(case_id=id_a)
    own = pdf_file(id_a)
    directory = Path(settings.PDF_OUTPUT_DIR)
    not_owned = [
        pdf_file(id_b),                                             # same first 8 characters
        directory / f"FIR_{id_a}_20260101_120000.pdf.deleting",     # staged file
        directory / f"FIR_{id_a}_20260101_120000.pdf.bak",          # look-alike
        directory / f"XFIR_{id_a}_20260101_120000.pdf",             # look-alike
        directory / f"FIR_{id_a}_notes.pdf",                        # not a generated name
    ]
    for path in not_owned:
        path.write_bytes(b"synthetic")

    assert find_case_pdfs(id_a) == [str(own)]
    assert find_case_pdfs(id_a, db) == [str(own)]
    assert pdf_service.get_pdf_path(str(id_a)) == str(own)
    for path in not_owned:
        path.unlink()
    own.unlink()


def test_generated_pdf_filename_carries_the_complete_case_id():
    case_id = uuid4()
    path = Path(pdf_service.generate_pdf("Synthetic FIR text", str(case_id), "en"))
    try:
        assert path.name.startswith(f"FIR_{case_id}_")
        assert find_case_pdfs(case_id) == [str(path)]
        assert pdf_service.get_pdf_path(str(case_id)) == str(path)
    finally:
        path.unlink()


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_legacy_pdf_is_deleted_when_ownership_is_unambiguous(client, db, make_case, endpoint):
    case = make_case()
    case_id = case.id
    legacy = legacy_pdf_file(case_id)

    assert find_case_pdfs(case_id) == []                    # never by prefix alone
    assert find_case_pdfs(case_id, db) == [str(legacy)]     # database confirms sole owner

    assert client.delete(endpoint.format(id=case_id)).status_code == 200
    assert not legacy.exists()


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_legacy_pdf_is_preserved_when_ownership_is_ambiguous(client, db, make_case, endpoint):
    id_a, id_b = colliding_ids()
    make_case(case_id=id_a)
    make_case(case_id=id_b)
    legacy = legacy_pdf_file(id_a)  # could belong to either case
    own = pdf_file(id_a)

    assert find_case_pdfs(id_a, db) == [str(own)]
    assert find_case_pdfs(id_b, db) == []

    response = client.delete(endpoint.format(id=id_a))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 1
    assert not own.exists()
    assert legacy.exists() and legacy.read_bytes() == b"%PDF synthetic legacy"
    assert exists_in_db(db, id_b)
    legacy.unlink()


def test_legacy_pdf_is_not_attributed_to_a_case_that_does_not_exist(client, db):
    ghost = uuid4()
    legacy = legacy_pdf_file(ghost)

    assert find_case_pdfs(ghost, db) == []
    assert client.delete(f"/api/pdf/{ghost}").status_code == 404
    assert client.post(f"/api/pdf/regenerate/{ghost}").status_code == 404
    assert legacy.exists()
    legacy.unlink()


def test_pdf_routes_only_touch_pdfs_of_the_requested_case(client, db, make_case):
    id_a, id_b = colliding_ids()
    make_case(case_id=id_a)
    make_case(case_id=id_b)
    pdf_a, pdf_b = pdf_file(id_a), pdf_file(id_b)

    preview = client.get(f"/api/pdf/preview/{id_a}")
    assert preview.status_code == 404  # no FIR draft yet; nothing is read by prefix

    assert client.delete(f"/api/pdf/{id_a}").status_code == 200
    assert not pdf_a.exists()
    assert pdf_b.exists()
    pdf_b.unlink()


def test_staged_files_are_never_treated_as_owned_and_stale_ones_are_cleaned(client, db, make_case):
    case = make_case()
    case_id = case.id
    other_id = uuid4()

    # Leftovers of an interrupted deletion of this case, and of another case
    stale_audio = Path(settings.UPLOAD_DIR) / f"{case_id}.wav{STAGED_SUFFIX}"
    stale_pdf = Path(settings.PDF_OUTPUT_DIR) / f"FIR_{case_id}_20260101_120000.pdf{STAGED_SUFFIX}"
    other_stale = Path(settings.UPLOAD_DIR) / f"{other_id}.wav{STAGED_SUFFIX}"
    for path in (stale_audio, stale_pdf, other_stale):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic staged")

    assert find_case_files(case_id, db) == []
    assert pdf_service.get_pdf_path(str(case_id)) is None

    response = client.delete(f"/api/review/case/{case_id}")

    assert response.status_code == 200
    assert not stale_audio.exists() and not stale_pdf.exists()
    assert other_stale.exists()
    other_stale.unlink()


def test_stale_staged_files_survive_when_the_deletion_fails(db, make_case, monkeypatch):
    case = make_case()
    stale_audio = Path(settings.UPLOAD_DIR) / f"{case.id}.wav{STAGED_SUFFIX}"
    stale_audio.write_bytes(b"synthetic staged")

    def failing_commit():
        raise RuntimeError("synthetic database failure")

    with monkeypatch.context() as patch:
        patch.setattr(db, "commit", failing_commit)
        with pytest.raises(HTTPException):
            delete_case_and_files(db, case)

    assert stale_audio.exists()
    assert exists_in_db(db, case.id)
    stale_audio.unlink()
