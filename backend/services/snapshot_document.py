"""
The approved FIR as text, from its verified snapshot (M5).

The approved PDF is rendered from the case's immutable FIR snapshot
(fir_snapshots, C12), never from the mutable FIR draft. This module turns
the snapshot payload that services/field_review.stored_snapshot has already
checked (hash, canonical form, case, transcript, extractor, catalogue and
evidence) into plain text for the existing D4 renderer
(services/pdf_service.generate_pdf), which is not changed: the text is laid
out exactly as any FIR text is, and the renderer adds its approval block
(status, approver, approval time) for status APPROVED.

Only what the snapshot holds is printed: every one of its fields, in
catalogue order under its FIR section, with the officer-decided value, or
"Not stated by the informant" / "Not decided" when the snapshot has no
value. Nothing is taken from the draft, the entities or any other table,
and no value is inferred, reformatted or completed. The snapshot's id and
SHA-256 are printed so the document can be matched to its record.
"""

import json
from typing import Any, Dict, List

from services.field_review import SECTION_TITLES, section_of

TITLE_LINE = "APPROVED FIR - IIF-I FIELDS AS APPROVED"
RULE = "=" * 60
NOT_STATED_TEXT = "Not stated by the informant"
NOT_DECIDED_TEXT = "Not decided"
DECLARATION_LINES = (
    "This document is generated from the immutable approved snapshot of this case.",
    "Later changes to the FIR draft or to extracted information do not change it.",
)


def _value_text(field: Dict[str, Any]) -> str:
    """The decided value as stored, or the snapshot's own status for no value."""
    value = field.get("value")
    if value is None:
        return NOT_STATED_TEXT if field.get("status") == "not_stated" else NOT_DECIDED_TEXT
    if isinstance(value, str):
        # One line per field: line breaks a value may hold are kept as spaces
        return " ".join(value.splitlines()) or NOT_DECIDED_TEXT
    if isinstance(value, list):
        return "; ".join(str(item) for item in value)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def render(stored: Dict[str, Any]) -> str:
    """
    The FIR text of a verified snapshot (field_review.stored_snapshot's
    result). Deterministic: the same snapshot always gives the same text.
    """
    payload = stored["payload"]
    transcript = payload.get("transcript") or {}
    lines: List[str] = [
        TITLE_LINE,
        f"Snapshot ID: {stored['snapshot_id']}",
        f"Content SHA-256: {stored['content_sha256']}",
        f"Transcript version: {transcript.get('version_number')} | "
        f"Extractor: {stored['extractor_version']} | Catalogue: {stored['catalogue_version']}",
    ]
    section = None
    for field in payload["fields"]:
        current = section_of(field["item"])
        if current != section:
            section = current
            lines += [RULE, f"{section}. {SECTION_TITLES[section]}", RULE]
        lines.append(f"{field['item']} {field['label']}: {_value_text(field)}")
    lines += [RULE, *DECLARATION_LINES]
    return "\n".join(lines)
