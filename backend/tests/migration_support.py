"""
Helpers shared by the migration tests.

Every database is a new SQLite file under pytest's temporary directory,
outside the repository. Nothing here can target the application database.
"""

from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, event, inspect, text

BACKEND_DIR = Path(__file__).resolve().parents[1]
BASELINE = "0001_baseline"
TRANSCRIPT_VERSIONS = "0002_transcript_versions"
PROVENANCE = "0003_transcript_provenance"
REGISTRATION = "0004_case_registration"
PEOPLE = "0005_case_people"
REJECTION = "0006_rejection_attribution"
REASON = "0007_rejection_reason"
APPROVAL_TIME = "0008_approval_time"
OFFICER_AUTH = "0009_officer_auth"
PROCESSING_STATUS = "0010_processing_status"
UPLOAD_INTAKE = "0011_upload_intake"
TRANSCRIPT_SEGMENTS = "0012_transcript_segments"
EXTRACTOR_VERSION = "0013_extractor_version"
FIELD_REVIEW = "0014_field_review"
CASE_OFFICERS = "0015_case_officers"
HEAD = CASE_OFFICERS  # the newest revision; update when one is added
CASE_OFFICER_TABLES = {"case_officers"}  # added by 0015_case_officers
APP_TABLES = {"cases", "transcripts", "entities", "fir_drafts"}  # the baseline tables
PEOPLE_TABLES = {"case_people", "case_person_roles"}  # added by 0005_case_people
PEOPLE_TRIGGERS = {"case_people_reject_provenance_update"}  # added by 0005_case_people
OFFICER_TABLES = {"officers", "officer_sessions"}  # added by 0009_officer_auth
OFFICER_TRIGGERS = {  # added by 0009_officer_auth
    "fir_drafts_officer_reference_insert",
    "fir_drafts_officer_reference_update",
    "officers_reject_delete",
}
INTAKE_TRIGGERS = {  # added by 0011_upload_intake
    "cases_consent_officer_reference_insert",
    "cases_consent_officer_reference_update",
}
SEGMENT_TABLES = {  # added by 0012_transcript_segments
    "transcript_segments",
    "transcript_deletion_permits",
}
SEGMENT_TRIGGERS = {  # added by 0012_transcript_segments
    "transcript_segments_reject_update",
    "transcript_segments_reject_replace",
    "transcript_segments_match_version",
    "transcript_segments_reject_delete",
    "transcripts_reject_delete",  # on transcripts: no version deleted while its case exists
}
REVIEW_TABLES = {  # added by 0014_field_review
    "field_decisions",
    "fir_snapshots",
    "audit_events",
}
REVIEW_TRIGGERS = {  # added by 0014_field_review
    "field_decisions_reject_update",
    "field_decisions_reject_replace",
    "field_decisions_next_revision",
    "field_decisions_reject_after_approval",
    "field_decisions_evidence_matches_transcript",
    "field_decisions_reject_delete",
    "fir_snapshots_reject_update",
    "fir_snapshots_reject_replace",
    "fir_snapshots_reject_delete",
    "audit_events_reject_update",
    "audit_events_reject_delete",
    "audit_events_reject_replace",
}

# The schema every installation had before migrations were introduced:
# exactly what create_all() wrote to SQLite from the pre-versioning models.
# FROZEN. It is the reference for 0001_baseline and the starting point for
# "existing database" tests; it must not follow later model changes.
BASELINE_DDL = {
    ("table", "cases"): (
        "CREATE TABLE cases (\n"
        "\tid UUID NOT NULL, \n"
        "\tlanguage VARCHAR(7) NOT NULL, \n"
        "\tstatus VARCHAR(8) NOT NULL, \n"
        "\tcreated_at DATETIME NOT NULL, \n"
        "\tupdated_at DATETIME NOT NULL, \n"
        "\tPRIMARY KEY (id)\n"
        ")"
    ),
    ("table", "transcripts"): (
        "CREATE TABLE transcripts (\n"
        "\tid UUID NOT NULL, \n"
        "\tcase_id UUID NOT NULL, \n"
        "\ttext TEXT NOT NULL, \n"
        "\taudio_filename VARCHAR(255), \n"
        "\tduration_seconds VARCHAR(50), \n"
        "\tcreated_at DATETIME NOT NULL, \n"
        "\tPRIMARY KEY (id), \n"
        "\tFOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE CASCADE\n"
        ")"
    ),
    ("table", "entities"): (
        "CREATE TABLE entities (\n"
        "\tid UUID NOT NULL, \n"
        "\tcase_id UUID NOT NULL, \n"
        "\tperson_names JSON NOT NULL, \n"
        "\tlocations JSON NOT NULL, \n"
        "\tdates JSON NOT NULL, \n"
        "\tincident TEXT, \n"
        "\traw_entities JSON, \n"
        "\tcreated_at DATETIME NOT NULL, \n"
        "\tupdated_at DATETIME NOT NULL, \n"
        "\tPRIMARY KEY (id), \n"
        "\tFOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE CASCADE\n"
        ")"
    ),
    ("table", "fir_drafts"): (
        "CREATE TABLE fir_drafts (\n"
        "\tid UUID NOT NULL, \n"
        "\tcase_id UUID NOT NULL, \n"
        "\tcontent TEXT NOT NULL, \n"
        "\tstatus VARCHAR(8) NOT NULL, \n"
        "\tofficer_notes TEXT, \n"
        "\treviewed_by VARCHAR(255), \n"
        "\tapproved_by VARCHAR(255), \n"
        "\tcreated_at DATETIME NOT NULL, \n"
        "\tupdated_at DATETIME NOT NULL, \n"
        "\tPRIMARY KEY (id), \n"
        "\tFOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE CASCADE\n"
        ")"
    ),
    ("index", "ix_cases_id"): "CREATE INDEX ix_cases_id ON cases (id)",
    ("index", "ix_transcripts_id"): "CREATE INDEX ix_transcripts_id ON transcripts (id)",
    ("index", "ix_transcripts_case_id"): "CREATE UNIQUE INDEX ix_transcripts_case_id ON transcripts (case_id)",
    ("index", "ix_entities_id"): "CREATE INDEX ix_entities_id ON entities (id)",
    ("index", "ix_entities_case_id"): "CREATE UNIQUE INDEX ix_entities_case_id ON entities (case_id)",
    ("index", "ix_fir_drafts_id"): "CREATE INDEX ix_fir_drafts_id ON fir_drafts (id)",
    ("index", "ix_fir_drafts_case_id"): "CREATE UNIQUE INDEX ix_fir_drafts_case_id ON fir_drafts (case_id)",
}


def url(path: Path) -> str:
    return f"sqlite:///{path}"


def config(path: Path) -> Config:
    assert BACKEND_DIR not in path.parents, "migration tests must not use a database in the repository"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url(path))
    return cfg


def connect(path: Path, foreign_keys: bool = True):
    """Engine for a disposable database, enforcing foreign keys like the app."""
    engine = create_engine(url(path))
    if foreign_keys:
        @event.listens_for(engine, "connect")
        def _on(dbapi_connection, _record):
            dbapi_connection.execute("PRAGMA foreign_keys=ON")
    return engine


def objects(path: Path) -> dict:
    """Every schema object in the file: {(type, name): exact DDL}."""
    engine = create_engine(url(path))
    try:
        with engine.connect() as conn:
            return {
                (row[0], row[1]): row[2] for row in conn.execute(text(
                    "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
                ))
            }
    finally:
        engine.dispose()


def schema(path: Path) -> dict:
    """Schema metadata of a SQLite file, in a comparable form."""
    engine = create_engine(url(path))
    try:
        with engine.connect() as conn:
            insp = inspect(conn)
            tables = {}
            for name in sorted(insp.get_table_names()):
                tables[name] = {
                    "columns": [
                        (c["name"], str(c["type"]), c["nullable"], c["default"], c["primary_key"])
                        for c in insp.get_columns(name)
                    ],
                    "foreign_keys": sorted(
                        (tuple(fk["constrained_columns"]), fk["referred_table"],
                         tuple(fk["referred_columns"]), fk["options"].get("ondelete"))
                        for fk in insp.get_foreign_keys(name)
                    ),
                    "indexes": {i["name"]: (tuple(i["column_names"]), bool(i["unique"]))
                                for i in insp.get_indexes(name)},
                    "unique": sorted((u["name"], tuple(u["column_names"]))
                                     for u in insp.get_unique_constraints(name)),
                    "checks": sorted((c["name"], c["sqltext"])
                                     for c in insp.get_check_constraints(name)),
                }
    finally:
        engine.dispose()
    return {"tables": tables, "objects": objects(path)}


def without_version_table(snapshot: dict) -> dict:
    return {
        "tables": {k: v for k, v in snapshot["tables"].items() if k != "alembic_version"},
        "objects": {k: v for k, v in snapshot["objects"].items() if "alembic_version" not in k[1]},
    }


def grant_deletion_permit(conn, case_id) -> None:
    """
    What deleting a case does first (services/case_files.delete_case_and_files):
    the permit that lets this case's transcript versions be deleted in the
    current transaction (0012_transcript_segments, transcripts_reject_delete).
    ``case_id`` as stored: a 32-character hex string, or a UUID.
    """
    stored = case_id if isinstance(case_id, str) else case_id.hex
    conn.execute(text("INSERT INTO transcript_deletion_permits (case_id) VALUES (:id)"),
                 {"id": stored})


def revision(path: Path):
    engine = create_engine(url(path))
    try:
        with engine.connect() as conn:
            if "alembic_version" not in inspect(conn).get_table_names():
                return None
            return [row[0] for row in conn.execute(text("SELECT version_num FROM alembic_version"))]
    finally:
        engine.dispose()


def build_legacy_database(path: Path) -> None:
    """
    An existing, unmanaged installation: the frozen pre-versioning schema,
    with no alembic_version table (what create_all() used to produce).
    """
    engine = create_engine(url(path))
    try:
        with engine.begin() as conn:
            for (kind, _name), ddl in BASELINE_DDL.items():
                if kind == "table":
                    conn.execute(text(ddl))
            for (kind, _name), ddl in BASELINE_DDL.items():
                if kind == "index":
                    conn.execute(text(ddl))
    finally:
        engine.dispose()
