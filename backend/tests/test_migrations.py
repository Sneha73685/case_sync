"""
Alembic foundation (M1.1): the baseline migration reproduces the schema the
models define, on disposable SQLite databases only.

Every database used here is a new file under pytest's temporary directory,
outside the repository. No test targets the configured application database.
"""

import pytest
from alembic import command
from alembic.config import Config
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from sqlalchemy import create_engine, inspect, text

from migration_support import (
    APP_TABLES, BACKEND_DIR, BASELINE, BASELINE_DDL, HEAD, PEOPLE, PROVENANCE, REGISTRATION,
    APPROVAL_TIME, CASE_OFFICERS, EXTRACTOR_VERSION, FIELD_REVIEW, OFFICER_AUTH, PROCESSING_STATUS, REASON, REJECTION, TRANSCRIPT_SEGMENTS,
    TRANSCRIPT_VERSIONS,
    UPLOAD_INTAKE,
    build_legacy_database as _build_legacy_database,
    config as _config,
    revision as _revision,
    schema as _schema,
    url as _url,
    without_version_table as _without_version_table,
)

# Frozen description of the baseline (columns in order, and indexes with
# their uniqueness). It is written out here, not derived from the models, so
# that the baseline stays pinned when the models change in later milestones.
BASELINE_COLUMNS = {
    "cases": ["id", "language", "status", "created_at", "updated_at"],
    "transcripts": ["id", "case_id", "text", "audio_filename", "duration_seconds", "created_at"],
    "entities": ["id", "case_id", "person_names", "locations", "dates", "incident",
                 "raw_entities", "created_at", "updated_at"],
    "fir_drafts": ["id", "case_id", "content", "status", "officer_notes", "reviewed_by",
                   "approved_by", "created_at", "updated_at"],
}
BASELINE_INDEXES = {
    "cases": {"ix_cases_id": False},
    "transcripts": {"ix_transcripts_id": False, "ix_transcripts_case_id": True},
    "entities": {"ix_entities_id": False, "ix_entities_case_id": True},
    "fir_drafts": {"ix_fir_drafts_id": False, "ix_fir_drafts_case_id": True},
}


@pytest.fixture()
def fresh(tmp_path):
    return tmp_path / "fresh.db"


# --- Revision history ---------------------------------------------------------

def test_history_is_one_line_starting_at_the_baseline():
    script = ScriptDirectory.from_config(Config(str(BACKEND_DIR / "alembic.ini")))

    assert script.get_bases() == [BASELINE]
    assert script.get_revision(BASELINE).down_revision is None
    assert script.get_heads() == [CASE_OFFICERS]
    assert script.get_revision(CASE_OFFICERS).down_revision == FIELD_REVIEW
    assert script.get_revision(FIELD_REVIEW).down_revision == EXTRACTOR_VERSION
    assert script.get_revision(EXTRACTOR_VERSION).down_revision == TRANSCRIPT_SEGMENTS
    assert script.get_revision(TRANSCRIPT_SEGMENTS).down_revision == UPLOAD_INTAKE
    assert script.get_revision(UPLOAD_INTAKE).down_revision == PROCESSING_STATUS
    assert script.get_revision(PROCESSING_STATUS).down_revision == OFFICER_AUTH
    assert script.get_revision(OFFICER_AUTH).down_revision == APPROVAL_TIME
    assert script.get_revision(APPROVAL_TIME).down_revision == REASON
    assert script.get_revision(REASON).down_revision == REJECTION
    assert script.get_revision(REJECTION).down_revision == PEOPLE
    assert script.get_revision(PEOPLE).down_revision == REGISTRATION
    assert script.get_revision(REGISTRATION).down_revision == PROVENANCE
    assert script.get_revision(PROVENANCE).down_revision == TRANSCRIPT_VERSIONS
    assert script.get_revision(TRANSCRIPT_VERSIONS).down_revision == BASELINE
    assert [rev.revision for rev in script.walk_revisions()] == [
        CASE_OFFICERS, FIELD_REVIEW, EXTRACTOR_VERSION, TRANSCRIPT_SEGMENTS, UPLOAD_INTAKE, PROCESSING_STATUS, OFFICER_AUTH, APPROVAL_TIME, REASON, REJECTION, PEOPLE, REGISTRATION, PROVENANCE, TRANSCRIPT_VERSIONS,
        BASELINE]


def test_alembic_ini_holds_no_database_url():
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))

    assert cfg.get_main_option("sqlalchemy.url") is None
    assert "://" not in (BACKEND_DIR / "alembic.ini").read_text().replace("# ", "")


def test_baseline_does_not_import_the_models():
    source = (BACKEND_DIR / "migrations" / "versions" / "0001_baseline.py").read_text()

    assert "import models" not in source
    assert "from models" not in source
    assert "create_all" not in source.replace("``Base.metadata.create_all()``", "")


# --- Fresh database -----------------------------------------------------------

def test_fresh_database_upgrades_to_the_baseline(fresh):
    command.upgrade(_config(fresh), BASELINE)

    schema = _schema(fresh)
    assert set(schema["tables"]) == APP_TABLES | {"alembic_version"}
    assert _revision(fresh) == [BASELINE]


def test_baseline_matches_the_frozen_description(fresh):
    command.upgrade(_config(fresh), BASELINE)
    tables = _schema(fresh)["tables"]

    for name, columns in BASELINE_COLUMNS.items():
        assert [c[0] for c in tables[name]["columns"]] == columns
        assert {k: v[1] for k, v in tables[name]["indexes"].items()} == BASELINE_INDEXES[name]
        assert [c[0] for c in tables[name]["columns"] if c[4]] == ["id"]
        assert tables[name]["checks"] == []
    for name in ("transcripts", "entities", "fir_drafts"):
        assert tables[name]["foreign_keys"] == [(("case_id",), "cases", ("id",), "CASCADE")]
    assert tables["cases"]["foreign_keys"] == []


def test_baseline_ddl_is_exactly_the_pre_migration_schema(fresh):
    """
    Same tables, columns, types, keys, indexes and DDL text as the schema
    create_all() produced before migrations existed (frozen reference).
    """
    command.upgrade(_config(fresh), BASELINE)

    assert _without_version_table(_schema(fresh))["objects"] == BASELINE_DDL


def test_frozen_reference_builds_the_same_schema_as_the_baseline(fresh, tmp_path):
    reference = tmp_path / "reference.db"
    _build_legacy_database(reference)

    command.upgrade(_config(fresh), BASELINE)

    assert _without_version_table(_schema(fresh)) == _schema(reference)


def test_no_unexpected_schema_objects_are_created(fresh):
    command.upgrade(_config(fresh), BASELINE)

    kinds = set(_schema(fresh)["objects"])
    expected = {("table", t) for t in APP_TABLES | {"alembic_version"}}
    expected |= {("index", i) for indexes in BASELINE_INDEXES.values() for i in indexes}
    assert kinds == expected  # no triggers, views or extra tables


def test_repeated_upgrade_changes_nothing(fresh):
    cfg = _config(fresh)
    command.upgrade(cfg, BASELINE)
    before = _schema(fresh)

    command.upgrade(cfg, BASELINE)

    assert _schema(fresh) == before
    assert _revision(fresh) == [BASELINE]


def test_downgrade_and_reupgrade_on_an_empty_database(fresh):
    cfg = _config(fresh)
    command.upgrade(cfg, BASELINE)
    before = _schema(fresh)

    command.downgrade(cfg, "base")
    assert set(_schema(fresh)["tables"]) == {"alembic_version"}
    assert _revision(fresh) == []

    command.upgrade(cfg, BASELINE)
    assert _schema(fresh) == before
    assert _revision(fresh) == [BASELINE]


def test_downgrade_refuses_when_a_table_holds_data(fresh):
    cfg = _config(fresh)
    command.upgrade(cfg, BASELINE)
    engine = create_engine(_url(fresh))
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO cases (id, language, status, created_at, updated_at) "
            "VALUES ('00000000000000000000000000000001', 'ENGLISH', 'DRAFT', "
            "'2026-01-01 00:00:00', '2026-01-01 00:00:00')"
        ))
    engine.dispose()
    before = _schema(fresh)

    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(cfg, "base")

    assert _schema(fresh) == before
    assert _revision(fresh) == [BASELINE]
    engine = create_engine(_url(fresh))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM cases")).scalar() == 1
    engine.dispose()


# --- Failure ------------------------------------------------------------------

def test_failed_migration_leaves_no_partial_schema(fresh, monkeypatch):
    """A failure part-way through rolls the whole migration back."""
    original = Operations.create_table

    def failing(self, name, *args, **kwargs):
        if name == "entities":
            raise RuntimeError("synthetic failure")
        return original(self, name, *args, **kwargs)

    monkeypatch.setattr(Operations, "create_table", failing)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        command.upgrade(_config(fresh), BASELINE)

    assert _schema(fresh) == {"tables": {}, "objects": {}}
    assert _revision(fresh) is None

    # ... and the same database upgrades cleanly afterwards
    monkeypatch.undo()
    command.upgrade(_config(fresh), BASELINE)
    assert _revision(fresh) == [BASELINE]


# --- Existing, unmanaged databases ---------------------------------------------

@pytest.mark.parametrize("operation", ["upgrade", "stamp", "downgrade"])
def test_existing_unmanaged_database_is_refused_and_untouched(tmp_path, operation):
    """
    A database built by create_all() (what every existing installation is)
    is never migrated or stamped through the normal commands.
    """
    existing = tmp_path / "existing.db"
    _build_legacy_database(existing)
    before = _schema(existing)
    cfg = _config(existing)

    with pytest.raises(CommandError, match="not managed by Alembic"):
        if operation == "upgrade":
            command.upgrade(cfg, "head")
        elif operation == "stamp":
            command.stamp(cfg, BASELINE)
        else:
            command.downgrade(cfg, "base")

    assert _schema(existing) == before
    assert _revision(existing) is None


def test_refusal_message_does_not_reveal_the_database_location(tmp_path):
    existing = tmp_path / "existing.db"
    _build_legacy_database(existing)

    with pytest.raises(CommandError) as raised:
        command.upgrade(_config(existing), BASELINE)

    assert str(existing) not in str(raised.value)
    assert "sqlite" not in str(raised.value).lower()


def test_stamp_after_verification_writes_only_the_version_table(tmp_path):
    """
    The adoption step (performed only after schema verification, a backup and
    owner approval) records the baseline without recreating any table.
    """
    existing = tmp_path / "existing.db"
    _build_legacy_database(existing)
    before = _schema(existing)
    cfg = _config(existing)
    cfg.attributes["baseline_verified"] = True

    command.stamp(cfg, BASELINE)

    after = _schema(existing)
    assert _without_version_table(after) == before
    assert set(after["tables"]) - set(before["tables"]) == {"alembic_version"}
    assert _revision(existing) == [BASELINE]

    # Once stamped, upgrading to the stamped revision is a no-op
    command.upgrade(_config(existing), BASELINE)
    assert _schema(existing) == after


# --- Runtime behaviour is unchanged in M1.1 -------------------------------------

def test_application_startup_verifies_but_never_writes_the_revision(client):
    """
    Startup requires the database to be at the head revision (the test
    database is built by the migrations, see conftest) and never runs
    migrations: the revision stays exactly one row at head.
    (tests/test_schema_revision_check.py covers the refused states.)
    """
    from database import engine

    assert client.get("/health").status_code == 200
    with engine.connect() as conn:
        tables = set(inspect(conn).get_table_names())
        rows = [row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))]
    assert APP_TABLES <= tables
    assert rows == [HEAD]
