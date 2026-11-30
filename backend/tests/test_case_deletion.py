"""Deleting a case removes that case's files only. Synthetic files throughout."""

import os
import sys
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from conftest import INTAKE_FORM
from conftest import legacy_approve
from fastapi import HTTPException

from core.config import settings
from models.models import Case, CaseStatusEnum, Entity, Transcript
from services.case_files import (
    STAGED_SUFFIX, delete_case_and_files, find_case_files, find_case_pdfs,
    find_legacy_pdf_candidates,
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
    legacy_approve(case.id, draft=False)  # SQL: the models refuse it without a snapshot
    db.expire_all()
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
    from asr_fakes import install_fake_asr

    async def fake_transcribe(path, language=None):
        return {"text": "Synthetic transcript.", "language": "en", "duration": 1.0}
    install_fake_asr(monkeypatch, fake_transcribe)

    response = client.post(
        "/api/upload/audio",
        data=INTAKE_FORM, files={"file": ("complaint recording.WAV", b"synthetic audio bytes", "audio/wav")},
    )
    assert response.status_code == 202
    case_id = response.json()["case_id"]

    stored = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    converted = Path(settings.UPLOAD_DIR) / f"{case_id}.16k.wav"  # made by the pipeline
    assert stored.exists() and converted.exists()
    assert find_case_files(case_id) == [str(stored), str(converted)]
    # The client's file name is never stored: the transcript records the server's name
    from uuid import UUID
    transcript = db.query(Transcript).filter(Transcript.case_id == UUID(case_id)).one()
    assert transcript.audio_filename == f"{case_id}.wav"

    assert client.delete(f"/api/review/case/{case_id}").status_code == 200
    assert not stored.exists() and not converted.exists()


def test_a_failed_case_keeps_its_audio_until_it_is_deleted(client, db, monkeypatch):
    """
    A transcription failure in the background leaves the case (failed) and its
    recording, so that it can be retried. Deleting the failed case removes
    both, as for any DRAFT case.
    """
    from uuid import UUID

    from asr_fakes import install_fake_asr

    async def failing_transcribe(path, language=None):
        raise Exception("synthetic transcription failure")
    install_fake_asr(monkeypatch, failing_transcribe)
    files_before = set(os.listdir(settings.UPLOAD_DIR))
    cases_before = db.query(Case).count()

    response = client.post(
        "/api/upload/audio",
        data=INTAKE_FORM, files={"file": ("synthetic.wav", b"synthetic audio bytes", "audio/wav")},
    )

    assert response.status_code == 202
    case_id = response.json()["case_id"]
    stored = Path(settings.UPLOAD_DIR) / f"{case_id}.wav"
    # The original and its converted copy, made before transcription failed
    assert set(os.listdir(settings.UPLOAD_DIR)) == files_before | {stored.name, f"{case_id}.16k.wav"}
    db.expire_all()
    assert db.query(Case).count() == cases_before + 1
    case = db.query(Case).filter(Case.id == UUID(case_id)).one()
    assert (case.processing_status, case.processing_error_code) == ("failed", "internal")
    assert db.query(Transcript).filter(Transcript.case_id == case.id).count() == 0

    assert client.delete(f"/api/review/case/{case_id}").status_code == 200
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

    assert find_case_pdfs(id_a) == [str(pdf_a)]
    assert find_case_pdfs(id_b) == [str(pdf_b)]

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


# Legacy PDFs carry only the first eight characters of a case ID. That never
# proves ownership, so no code path may attribute, replace or delete them.

LEGACY_BYTES = b"%PDF synthetic legacy"


def with_fir(client, case):
    assert client.post(f"/api/fir/generate/{case.id}").status_code == 200
    return case


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_legacy_pdf_is_never_deleted_even_when_only_one_case_has_the_prefix(client, db, make_case, endpoint):
    case = make_case()
    case_id = case.id
    legacy = legacy_pdf_file(case_id)
    own = pdf_file(case_id)

    assert find_case_pdfs(case_id) == [str(own)]
    assert find_case_files(case_id) == [str(own)]
    assert find_legacy_pdf_candidates(case_id) == [str(legacy)]   # reported, not owned

    response = client.delete(endpoint.format(id=case_id))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 1
    assert not own.exists()
    assert not exists_in_db(db, case_id)
    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES
    assert not Path(str(legacy) + STAGED_SUFFIX).exists()
    legacy.unlink()


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_legacy_pdf_is_preserved_when_two_cases_share_the_prefix(client, db, make_case, endpoint):
    id_a, id_b = colliding_ids()
    make_case(case_id=id_a)
    make_case(case_id=id_b)
    legacy = legacy_pdf_file(id_a)  # could belong to either case
    own = pdf_file(id_a)

    assert find_case_pdfs(id_a) == [str(own)]
    assert find_case_pdfs(id_b) == []

    response = client.delete(endpoint.format(id=id_a))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 1
    assert not own.exists()
    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES
    assert exists_in_db(db, id_b)
    legacy.unlink()


@pytest.mark.parametrize("action", [
    "delete_case_review", "delete_case_upload", "delete_pdf", "regenerate_pdf", "preview_pdf",
])
def test_legacy_pdf_survives_after_a_sibling_case_was_deleted(client, db, make_case, action):
    """
    Two cases share their first eight characters and a legacy PDF was written
    for one of them (which one cannot be known). After the sibling is deleted
    the survivor is the only case with that prefix in the database - the
    legacy PDF must still not be treated as the survivor's.
    """
    id_a, id_b = colliding_ids()
    survivor = with_fir(client, make_case(case_id=id_a, entities={"incident": "Synthetic incident."}))
    make_case(case_id=id_b)
    legacy = legacy_pdf_file(id_b)
    survivor_pdf = pdf_file(id_a)

    # Deleting the sibling leaves the legacy PDF alone
    assert client.delete(f"/api/review/case/{id_b}").status_code == 200
    assert not exists_in_db(db, id_b)
    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES

    # The survivor is now the sole case with the prefix: still not the owner
    assert find_case_pdfs(id_a) == [str(survivor_pdf)]
    assert pdf_service.get_pdf_path(str(id_a)) == str(survivor_pdf)

    if action == "delete_case_review":
        assert client.delete(f"/api/review/case/{id_a}").status_code == 200
    elif action == "delete_case_upload":
        assert client.delete(f"/api/upload/audio/{id_a}").status_code == 200
    elif action == "delete_pdf":
        assert client.delete(f"/api/pdf/{id_a}").status_code == 200
    elif action == "regenerate_pdf":
        assert client.post(f"/api/pdf/regenerate/{id_a}").status_code == 200
    else:
        preview = client.get(f"/api/pdf/preview/{id_a}")
        assert preview.status_code == 200
        assert preview.json()["filename"] == survivor_pdf.name

    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES
    legacy.unlink()
    for leftover in find_case_pdfs(id_a):
        os.remove(leftover)


def test_legacy_pdf_is_not_attributed_to_a_case_that_does_not_exist(client, db):
    ghost = uuid4()
    legacy = legacy_pdf_file(ghost)

    assert find_case_pdfs(ghost) == []
    assert client.delete(f"/api/pdf/{ghost}").status_code == 404
    assert client.post(f"/api/pdf/regenerate/{ghost}").status_code == 404
    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES
    legacy.unlink()


def test_legacy_pdf_alone_does_not_count_as_an_existing_pdf(client, db, make_case):
    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    legacy = legacy_pdf_file(case.id)

    preview = client.get(f"/api/pdf/preview/{case.id}")
    assert preview.status_code == 200
    assert preview.json()["filename"] == "Not generated"
    assert client.delete(f"/api/pdf/{case.id}").status_code == 404   # "PDF not found"
    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES
    legacy.unlink()


# ---------------------------------------------------------------- PDF regeneration

def test_regeneration_replaces_only_the_pdfs_of_the_requested_case(client, db, make_case):
    id_a, id_b = colliding_ids()
    case = with_fir(client, make_case(case_id=id_a, entities={"incident": "Synthetic incident."}))
    make_case(case_id=id_b)
    old_one, old_two = pdf_file(id_a, "20240101_120000"), pdf_file(id_a, "20240202_120000")
    sibling_pdf = pdf_file(id_b)
    legacy = legacy_pdf_file(id_a)

    response = client.post(f"/api/pdf/regenerate/{case.id}")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content.startswith(b"%PDF")
    assert not old_one.exists() and not old_two.exists()
    remaining = find_case_pdfs(id_a)
    assert len(remaining) == 1
    assert Path(remaining[0]).read_bytes() == response.content
    assert sibling_pdf.exists() and sibling_pdf.read_bytes() == b"%PDF synthetic"
    assert legacy.exists() and legacy.read_bytes() == LEGACY_BYTES
    for path in (Path(remaining[0]), sibling_pdf, legacy):
        path.unlink()


def test_regeneration_for_an_unknown_case_deletes_nothing(client, db):
    ghost = uuid4()
    orphan = pdf_file(ghost)            # named with the complete ID of a case that is gone
    legacy = legacy_pdf_file(ghost)

    response = client.post(f"/api/pdf/regenerate/{ghost}")
    assert response.status_code == 404
    assert response.json() == {"detail": "Case not found"}
    assert client.delete(f"/api/pdf/{ghost}").status_code == 404
    assert client.post("/api/pdf/regenerate/not-a-uuid").status_code == 400

    assert orphan.exists() and orphan.read_bytes() == b"%PDF synthetic"
    assert legacy.exists()
    orphan.unlink()
    legacy.unlink()


def test_regeneration_without_an_fir_draft_keeps_the_existing_pdf(client, db, make_case):
    case = make_case()
    existing = pdf_file(case.id)

    response = client.post(f"/api/pdf/regenerate/{case.id}")

    assert response.status_code == 404
    assert response.json() == {"detail": "FIR draft not found. Please generate FIR first."}
    assert find_case_pdfs(case.id) == [str(existing)]
    assert existing.read_bytes() == b"%PDF synthetic"
    existing.unlink()


@pytest.mark.parametrize("approved_on", ["case", "draft", "both"])
def test_pdf_of_an_approved_fir_is_not_replaced_or_deleted(client, db, make_case, approved_on):
    from models.models import FIRDraft

    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    case_id = case.id
    # SQL, as such rows exist in an older database (models.APPROVAL_INVARIANT)
    from sqlalchemy import text
    if approved_on in ("case", "both"):
        db.execute(text("UPDATE cases SET status = 'APPROVED' WHERE id = :id"), {"id": case_id.hex})
    if approved_on in ("draft", "both"):
        db.execute(text("UPDATE fir_drafts SET status = 'APPROVED' WHERE case_id = :id"),
                   {"id": case_id.hex})
    db.commit()
    db.expire_all()
    existing = pdf_file(case_id)

    for response in (client.post(f"/api/pdf/regenerate/{case_id}"), client.delete(f"/api/pdf/{case_id}")):
        assert response.status_code == 400
        assert response.json() == {"detail": "This case is approved and can no longer be changed."}

    assert find_case_pdfs(case_id) == [str(existing)]
    assert existing.read_bytes() == b"%PDF synthetic"
    # No approved snapshot: no approved PDF (M5; routes/pdf.py), and no new file
    assert client.get(f"/api/pdf/generate/{case_id}").status_code == 409
    assert find_case_pdfs(case_id) == [str(existing)]
    for path in find_case_pdfs(case_id):
        os.remove(path)


@pytest.mark.parametrize("status", [CaseStatusEnum.DRAFT, CaseStatusEnum.REVIEWED, CaseStatusEnum.REJECTED])
def test_regeneration_is_allowed_before_approval(client, db, make_case, status):
    from models.models import FIRDraft

    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    case.status = status
    db.query(FIRDraft).filter(FIRDraft.case_id == case.id).one().status = status
    db.commit()
    existing = pdf_file(case.id, "20240101_120000")

    assert client.post(f"/api/pdf/regenerate/{case.id}").status_code == 200
    assert not existing.exists()
    remaining = find_case_pdfs(case.id)
    assert len(remaining) == 1
    os.remove(remaining[0])


def test_failed_regeneration_keeps_the_existing_pdf(client, db, make_case, monkeypatch):
    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    existing = pdf_file(case.id)

    def failing_generate(**kwargs):
        raise RuntimeError("synthetic generation failure")

    monkeypatch.setattr(pdf_service, "generate_pdf", failing_generate)
    response = client.post(f"/api/pdf/regenerate/{case.id}")

    assert response.status_code == 500
    assert find_case_pdfs(case.id) == [str(existing)]
    assert existing.read_bytes() == b"%PDF synthetic"
    existing.unlink()


def test_regeneration_in_the_same_second_keeps_the_new_pdf(client, db, make_case, monkeypatch):
    """The new file can take the name of the one it replaces; it must not then be deleted."""
    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    existing = pdf_file(case.id)
    real_generate = pdf_service.generate_pdf

    def generate_over_existing(**kwargs):
        os.replace(real_generate(**kwargs), existing)
        return str(existing)

    monkeypatch.setattr(pdf_service, "generate_pdf", generate_over_existing)
    response = client.post(f"/api/pdf/regenerate/{case.id}")

    assert response.status_code == 200
    assert find_case_pdfs(case.id) == [str(existing)]
    assert existing.read_bytes() == response.content != b"%PDF synthetic"
    existing.unlink()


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

    assert find_case_files(case_id) == []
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


# ---------------------------------------------------------------- PDF generation safety
# A PDF is built in a temporary file and only a complete PDF receives a final,
# unique name. Generating can therefore never damage an existing PDF.

FIXED_NOW = "20260101_120000"
NEW_NAME = r"FIR_{id}_\d{{8}}_\d{{6}}_[0-9a-f]{{32}}\.pdf"


def pdf_dir_snapshot() -> dict:
    directory = Path(settings.PDF_OUTPUT_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    return {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}


def temp_files() -> list:
    from services.case_files import PDF_TEMP_PREFIX
    return [name for name in pdf_dir_snapshot() if name.startswith(PDF_TEMP_PREFIX)]


def assert_isolation_active():
    """The autouse network and model-download blocks from conftest are in force."""
    import aiohttp
    from services.extraction.ner import pretrained_ner

    with pytest.raises(AssertionError, match="Network access attempted"):
        aiohttp.ClientSession()
    assert pretrained_ner.ner_pipeline is None
    assert pretrained_ner._model_load_attempted is True


@pytest.fixture()
def frozen_clock(monkeypatch):
    """Every PDF generated in the test gets the same (UTC) timestamp."""
    import datetime as datetime_module
    pdf_module = sys.modules["services.pdf_service"]   # the module, not the service instance

    # The PDF service takes the time only from its UTC clock (naive UTC).
    monkeypatch.setattr(pdf_module, "utc_now", lambda: datetime_module.datetime(2026, 1, 1, 12, 0, 0))


def test_generations_with_the_same_timestamp_get_different_filenames(frozen_clock):
    import re

    case_id = uuid4()
    paths = [Path(pdf_service.generate_pdf(f"Synthetic FIR {n}", str(case_id), "en")) for n in range(5)]
    try:
        names = [path.name for path in paths]
        assert len(set(names)) == 5
        for name in names:
            assert name.startswith(f"FIR_{case_id}_{FIXED_NOW}_")       # complete UUID, same timestamp
            assert re.fullmatch(NEW_NAME.format(id=case_id), name)
        # Every generation is a complete, separate PDF: none overwrote another
        for path in paths:
            content = path.read_bytes()
            assert content.startswith(b"%PDF") and content.rstrip().endswith(b"%%EOF")
        assert sorted(find_case_pdfs(case_id)) == sorted(str(path) for path in paths)
        assert temp_files() == []
        assert_isolation_active()
    finally:
        for path in paths:
            path.unlink()


def test_generation_in_the_same_second_does_not_touch_the_existing_pdf(client, db, make_case, frozen_clock):
    """An existing PDF with the same case ID and timestamp (old or new format) is not the destination."""
    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    old_format = pdf_file(case.id, FIXED_NOW)
    new_format = old_format.with_name(f"FIR_{case.id}_{FIXED_NOW}_{'0' * 32}.pdf")
    new_format.write_bytes(b"%PDF synthetic new format")

    response = client.get(f"/api/pdf/generate/{case.id}")

    assert response.status_code == 200
    assert old_format.read_bytes() == b"%PDF synthetic"
    assert new_format.read_bytes() == b"%PDF synthetic new format"
    owned = find_case_pdfs(case.id)
    assert len(owned) == 3
    for path in owned:
        os.remove(path)


@pytest.mark.parametrize("method,route", [("get", "/api/pdf/generate/{id}"), ("post", "/api/pdf/regenerate/{id}")])
def test_failed_generation_removes_the_partial_file_and_keeps_existing_pdfs(
    client, db, make_case, monkeypatch, frozen_clock, method, route
):
    pdf_module = sys.modules["services.pdf_service"]   # the module, not the service instance

    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    existing = pdf_file(case.id, FIXED_NOW)         # same second as the failing generation
    legacy = legacy_pdf_file(case.id)
    before = pdf_dir_snapshot()
    partial_files = []

    class FailingDocTemplate:
        def __init__(self, filename, **kwargs):
            self.filename = filename

        def build(self, *args, **kwargs):
            Path(self.filename).write_bytes(b"%PDF-1.4 partial synthetic content")
            partial_files.append(Path(self.filename))
            raise RuntimeError("synthetic failure while writing the PDF")

    monkeypatch.setattr(pdf_module, "SimpleDocTemplate", FailingDocTemplate)
    response = getattr(client, method)(route.format(id=case.id))

    assert response.status_code == 500
    assert response.json() == {"detail": "PDF generation failed due to an internal error."}
    # A partial file was really written - to a temporary name, not a final one
    assert len(partial_files) == 1
    assert partial_files[0].parent == Path(settings.PDF_OUTPUT_DIR)
    assert partial_files[0] != existing
    assert find_case_pdfs(case.id) == [str(existing)]
    # ... and it is gone; everything else is byte-for-byte unchanged
    assert not partial_files[0].exists()
    assert pdf_dir_snapshot() == before
    assert existing.read_bytes() == b"%PDF synthetic"
    assert legacy.read_bytes() == LEGACY_BYTES
    assert_isolation_active()
    existing.unlink()
    legacy.unlink()


def test_failed_finalization_removes_the_temporary_file_and_keeps_existing_pdfs(db, make_case, monkeypatch):
    case = make_case()
    existing = pdf_file(case.id)
    before = pdf_dir_snapshot()
    seen = []

    def failing_link(src, dst):
        seen.append((Path(src), Path(src).read_bytes()))
        raise PermissionError("synthetic failure while naming the PDF")

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", failing_link)
        with pytest.raises(PermissionError):
            pdf_service.generate_pdf("Synthetic FIR", str(case.id), "en")

    # Naming was attempted from a complete temporary PDF, which is then removed
    assert len(seen) == 1 and seen[0][1].startswith(b"%PDF")
    assert not seen[0][0].exists()
    assert pdf_dir_snapshot() == before
    assert find_case_pdfs(case.id) == [str(existing)]
    existing.unlink()


def test_regeneration_removes_old_pdfs_only_after_the_new_one_is_complete(client, db, make_case, monkeypatch, frozen_clock):
    pdf_module = sys.modules["services.pdf_service"]   # the module, not the service instance

    id_a, id_b = colliding_ids()
    case = with_fir(client, make_case(case_id=id_a, entities={"incident": "Synthetic incident."}))
    make_case(case_id=id_b)
    old_pdfs = [pdf_file(id_a, "20240101_120000"), pdf_file(id_a, FIXED_NOW)]
    old_new_format = old_pdfs[0].with_name(f"FIR_{id_a}_{FIXED_NOW}_{'f' * 32}.pdf")
    old_new_format.write_bytes(b"%PDF synthetic new format")
    old_pdfs.append(old_new_format)
    sibling_pdf, legacy = pdf_file(id_b, FIXED_NOW), legacy_pdf_file(id_a)
    events = []

    real_build = pdf_module.SimpleDocTemplate.build
    real_delete = pdf_service.delete_pdf

    def recording_build(self, *args, **kwargs):
        # While the new PDF is being written every old PDF is still intact,
        # and the file being written is not one of them
        assert all(path.exists() for path in old_pdfs)
        assert Path(self.filename) not in old_pdfs
        assert str(self.filename) not in find_case_pdfs(id_a)
        events.append("build")
        return real_build(self, *args, **kwargs)

    def recording_delete(path):
        # By the first deletion the new PDF is complete and has its final name
        new = [p for p in find_case_pdfs(id_a) if Path(p) not in old_pdfs]
        assert len(new) == 1
        content = Path(new[0]).read_bytes()
        assert content.startswith(b"%PDF") and content.rstrip().endswith(b"%%EOF")
        assert temp_files() == []
        events.append("delete")
        return real_delete(path)

    monkeypatch.setattr(pdf_module.SimpleDocTemplate, "build", recording_build)
    monkeypatch.setattr(pdf_service, "delete_pdf", recording_delete)

    response = client.post(f"/api/pdf/regenerate/{case.id}")

    assert response.status_code == 200
    assert events == ["build", "delete", "delete", "delete"]
    assert not any(path.exists() for path in old_pdfs)
    remaining = find_case_pdfs(id_a)
    assert len(remaining) == 1
    # API contract: the download is the new PDF under its own filename
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == f"attachment; filename={Path(remaining[0]).name}"
    assert response.content == Path(remaining[0]).read_bytes()
    assert sibling_pdf.read_bytes() == b"%PDF synthetic"
    assert legacy.read_bytes() == LEGACY_BYTES
    assert temp_files() == []
    assert_isolation_active()
    for path in (Path(remaining[0]), sibling_pdf, legacy):
        path.unlink()


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_temporary_files_are_never_owned_previewed_or_deleted(client, db, make_case, endpoint):
    from services.case_files import PDF_TEMP_PREFIX, PDF_TEMP_SUFFIX

    case = with_fir(client, make_case(entities={"incident": "Synthetic incident."}))
    case_id = case.id
    directory = Path(settings.PDF_OUTPUT_DIR)
    token = "a" * 32
    not_owned = [
        directory / f"{PDF_TEMP_PREFIX}abc123{PDF_TEMP_SUFFIX}",                       # generation in progress
        directory / f"{PDF_TEMP_PREFIX}FIR_{case_id}_{FIXED_NOW}_{token}.pdf",         # temp name quoting the case
        directory / f"FIR_{case_id}_{FIXED_NOW}_{token}.pdf{PDF_TEMP_SUFFIX}",
        directory / f"FIR_{case_id}_{FIXED_NOW}_{token}.pdf.part",
        directory / f"FIR_{case_id}_{FIXED_NOW}_{token[:8]}.pdf",                      # token too short
        directory / f"FIR_{case_id}_{FIXED_NOW}_{'g' * 32}.pdf",                       # not a generated token
        directory / f"FIR_{case_id}_{FIXED_NOW}_{token}_{token}.pdf",
        directory / f"FIR_{str(case_id)[:8]}_{FIXED_NOW}_{token}.pdf",                 # prefix + token: still legacy-like
        legacy_pdf_file(case_id),
    ]
    for path in not_owned:
        path.write_bytes(b"synthetic not owned")

    assert find_case_pdfs(case_id) == []
    assert find_case_files(case_id) == []
    assert pdf_service.get_pdf_path(str(case_id)) is None
    preview = client.get(f"/api/pdf/preview/{case_id}")
    assert preview.status_code == 200 and preview.json()["filename"] == "Not generated"
    assert client.delete(f"/api/pdf/{case_id}").status_code == 404

    own = directory / f"FIR_{case_id}_{FIXED_NOW}_{token}.pdf"
    own.write_bytes(b"%PDF synthetic")
    assert find_case_pdfs(case_id) == [str(own)]
    assert client.get(f"/api/pdf/preview/{case_id}").json()["filename"] == own.name

    response = client.delete(endpoint.format(id=case_id))

    assert response.status_code == 200
    assert response.json()["files_deleted"] == 1
    assert not own.exists()
    for path in not_owned:
        assert path.read_bytes() == b"synthetic not owned", path.name
        path.unlink()


def test_pdf_filename_requires_a_full_case_id_and_a_valid_token():
    from services.case_files import pdf_filename_for_case

    case_id = uuid4()
    token = uuid4().hex
    assert pdf_filename_for_case(case_id, FIXED_NOW, token) == f"FIR_{case_id}_{FIXED_NOW}_{token}.pdf"
    for bad_id, bad_stamp, bad_token in [
        (str(case_id)[:8], FIXED_NOW, token),
        (case_id, "../../x", token),
        (case_id, FIXED_NOW, "../x"),
        (case_id, FIXED_NOW, ""),
    ]:
        with pytest.raises(ValueError):
            pdf_filename_for_case(bad_id, bad_stamp, bad_token)


def test_destination_appearing_just_before_finalization_is_never_overwritten(db, make_case, monkeypatch, frozen_clock):
    """
    Another process creates the chosen final name between its selection and
    the finalization. That file must be left exactly as it is, and the new
    PDF must be given a different name.
    """
    import re

    case = make_case()
    existing = pdf_file(case.id, FIXED_NOW)
    before = pdf_dir_snapshot()
    real_link = os.link
    attempts = []

    def racing_link(src, dst):
        attempts.append(Path(dst))
        if len(attempts) == 1:
            Path(dst).write_bytes(b"%PDF written by another process")
        return real_link(src, dst)      # the real call: fails if dst exists

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", racing_link)
        new_pdf = Path(pdf_service.generate_pdf("Synthetic FIR", str(case.id), "en"))

    assert len(attempts) == 2 and attempts[0] != attempts[1]
    intruder = attempts[0]
    assert intruder.read_bytes() == b"%PDF written by another process"
    assert new_pdf == attempts[1] and new_pdf not in (intruder, existing)
    assert re.fullmatch(NEW_NAME.format(id=case.id), new_pdf.name)       # complete UUID + token
    content = new_pdf.read_bytes()
    assert content.startswith(b"%PDF") and content.rstrip().endswith(b"%%EOF")
    assert os.stat(new_pdf).st_nlink == 1                                # temporary name is gone
    assert temp_files() == []
    # Nothing else changed: the directory is as before plus exactly these two files
    after = pdf_dir_snapshot()
    assert {name: after[name] for name in before} == before
    assert set(after) - set(before) == {intruder.name, new_pdf.name}
    assert existing.read_bytes() == b"%PDF synthetic"
    assert_isolation_active()
    for path in (existing, intruder, new_pdf):
        path.unlink()


def test_finalization_gives_up_without_overwriting_when_every_name_is_taken(db, make_case, monkeypatch):
    case = make_case()
    existing = pdf_file(case.id)
    before = pdf_dir_snapshot()
    attempts = []

    def name_always_taken(src, dst):
        attempts.append(dst)
        raise FileExistsError("synthetic: name taken")

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", name_always_taken)
        with pytest.raises(RuntimeError):
            pdf_service.generate_pdf("Synthetic FIR", str(case.id), "en")

    assert len(attempts) == len(set(attempts)) == 10        # a fresh name each time
    assert pdf_dir_snapshot() == before
    existing.unlink()


def test_failure_to_remove_the_temporary_name_leaves_no_new_pdf(db, make_case, monkeypatch):
    case = make_case()
    existing = pdf_file(case.id)
    before = pdf_dir_snapshot()

    def failing_unlink(path, *args, **kwargs):
        raise PermissionError("synthetic failure while removing the temporary name")

    with monkeypatch.context() as patch:
        patch.setattr(os, "unlink", failing_unlink)
        with pytest.raises(PermissionError):
            pdf_service.generate_pdf("Synthetic FIR", str(case.id), "en")

    assert pdf_dir_snapshot() == before
    assert find_case_pdfs(case.id) == [str(existing)]
    existing.unlink()
