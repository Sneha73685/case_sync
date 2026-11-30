# Field review and approval (C12)

Status: implemented on `phase-3`. This document describes the code as it is.
Recommendations for later work are labelled as such and are not implemented.

Sources: `backend/services/field_review.py` (the rules), `backend/routes/fields.py`
(the API), `backend/services/audit.py` (audit events), `backend/models/models.py`
(`FieldDecision`, `FIRSnapshot`, `AuditEvent`), migration
`backend/migrations/versions/0014_field_review.py`, and the request schemas
`FieldDecisionCreate` and `FieldApprovalCreate` in `backend/schemas/schemas.py`.

Related documents: [`iif_i_field_specification.md`](iif_i_field_specification.md)
(the IIF-I fields), [`registration_to_fir_mapping.md`](registration_to_fir_mapping.md)
(registration values), [`phase3_baseline.md`](phase3_baseline.md) (baseline and defect list).

## 1. Purpose and workflow

C12 lets an officer review the extracted FIR information one IIF-I field at a time,
decide each field, approve the result, and store that approved result as an
immutable, hashed snapshot with an audit trail.

1. **Candidates.** For every request, the server re-runs C11 assembly
   (`services/assemble.py`) on the stored extraction of the current transcript
   version. Assembly produces the 51 catalogue fields (`FIELD_CATALOGUE`,
   catalogue version `iif-i-51-v1`). Each field has a status, AI candidates with
   evidence (offsets and an exact quote in the transcript), warnings and officer
   values (registration columns and role assignments). The server gives each
   candidate a deterministic `candidate_id`. Nothing the client sends is taken
   as a candidate, an AI value or evidence without the server checking it.
2. **Decisions.** The officer records one decision per field: `accept`, `edit`,
   `not_stated`, `choose`, `manual` or `reconfirm` (section 4). A decision is
   stored as the next revision of its field. Earlier revisions stay. The
   field's current decision is its highest revision.
3. **Approval.** When every approval condition holds (section 6), the officer
   approves the content hash they previewed. The server rebuilds the snapshot,
   checks the hash, stores it, sets the case to APPROVED and writes the audit
   event, all in one transaction.
4. **Retrieval.** The stored snapshot is returned exactly as stored, after an
   integrity check. It is never rebuilt from the current tables.

Principles enforced by the code:

- **AI does not approve or register an FIR.** Approval is a request by the
  signed-in officer. Nothing approves automatically.
- **Every AI-derived value needs a human decision.** An AI candidate is never a
  final value by itself. A snapshot field has a value only when it has a
  current, valid officer decision. Otherwise its status is `undecided` (or
  `needs_review`) and its value is `null`.
- **Missing information is not fabricated.** A field without a decision stays
  without a value. `not_stated` ("the informant did not state this") is allowed
  only for the seven informant fields the extraction assesses. It is never
  allowed for a field no extraction rule looks for, or for a police-record or
  legal field. Relative dates are not resolved, because no recording date is
  stored.
- **Approval is blocked while anything required is unresolved.** This covers
  required fields without a decision, decisions that need review, extraction
  that is not usable, and processing in progress (section 6).

## 2. Database model (migration `0014_field_review`)

Migration 0014 adds three tables. It changes no existing table, column or
trigger, and backfills nothing.

### `field_decisions`: one officer decision on one field, append-only

Columns:

| Column | Meaning |
|---|---|
| `id`, `case_id` | Row id; the case (FK `cases.id`, ON DELETE CASCADE) |
| `field_id` | IIF-I catalogue field id |
| `revision` | 1, 2, 3 … per case and field; the highest is current |
| `action` | One of the six decision actions |
| `value` | The officer's value (JSON); NULL for `not_stated` |
| `evidence` | `{start, end, quote}` in the source transcript, or NULL |
| `source_transcript_id` | Transcript version decided against |
| `extractor_version` | Extractor of the assembled extraction |
| `ai_field` | The field as assembly gave it at decision time (status, candidates with ids and evidence, warnings, officer values), with Aadhaar-like numbers masked |
| `reason` | The officer's reason |
| `phone_owner_confirmed` | Telephone field (`IIF1.06H.INF_TEL_NO`) only |
| `decided_by_officer_id`, `decided_at` | The signed-in officer (FK `officers.id`, RESTRICT) and the server time (UTC) |

Constraints:

- **Keys:**
  - UNIQUE `(case_id, field_id, revision)`.
  - Composite FK `(case_id, source_transcript_id)` → `transcripts(case_id, id)`
    with RESTRICT, so the source version belongs to the same case.
- **CHECKs:**
  - `revision >= 1`, and `field_id` is 1–64 characters.
  - `action` is one of the six actions.
  - A value is required for `accept`, `edit`, `choose` and `manual`.
  - `not_stated` has no value and no evidence.
  - A reason is required for `edit` and `choose`, and for `not_stated` when
    `ai_field` has candidates.
  - `ai_field` is a JSON object with a `candidates` array.
  - `evidence` is `{start, end, quote}` with integer offsets, `start >= 0` and
    `end > start`.
  - `phone_owner_confirmed` is only set on the telephone field.

Triggers:

- `field_decisions_reject_update` and `field_decisions_reject_replace` make the
  table append-only. The second refuses an `INSERT OR REPLACE` of an existing
  row.
- `field_decisions_next_revision`: a new row must be exactly the next revision
  of its field, with no gaps.
- `field_decisions_reject_after_approval`: no decision is accepted once the case
  has a snapshot.
- `field_decisions_evidence_matches_transcript`: the quote must equal the source
  version's text at those offsets. SQLite `substr` counts characters, as Python
  indexes do.
- `field_decisions_reject_delete`: a row can be deleted only after its case row
  is gone (the cascade) or while the case holds a deletion permit
  (`transcript_deletion_permits`). This is the same rule as
  `transcripts_reject_delete`.

### `fir_snapshots`: the approved fields of a case, written once

Columns:

| Column | Meaning |
|---|---|
| `id`, `case_id` | Row id; the case (FK `cases.id`, ON DELETE CASCADE), UNIQUE: one snapshot per case |
| `payload` | Canonical JSON text of the approved content (section 8) |
| `content_sha256` | SHA-256 (lower-case hex) of exactly `payload` |
| `source_transcript_id` | Transcript version the approved fields rest on (composite FK to the same case, RESTRICT) |
| `extractor_version`, `catalogue_version` | Versions the fields were assembled and catalogued with |
| `approved_by_officer_id`, `approved_at` | Approving signed-in officer (FK, RESTRICT) and server time (UTC) |

Constraints:

- **CHECKs:**
  - `payload` is a JSON object.
  - `content_sha256` is 64 lower-case hex characters.
  - `catalogue_version` is 1–32 characters.
- **Triggers:**
  - `fir_snapshots_reject_update`.
  - `fir_snapshots_reject_replace`: also refuses a second snapshot for the same
    case.
  - `fir_snapshots_reject_delete`: the same case-gone or deletion-permit rule
    as decisions.

### `audit_events`: one audited action, append-only

Columns:

| Column | Meaning |
|---|---|
| `id`, `occurred_at` | Row id; server time (UTC) |
| `officer_id` | The signed-in officer (FK `officers.id`, RESTRICT) |
| `case_id` | The case acted on. **No foreign key** |
| `action` | E.g. `field.accept`, `approval.approved` |
| `field_id` | Catalogue field id, when the action is on one |
| `decision_id` | The decision recorded, if any. **No foreign key** |
| `details` | Whitelisted metadata (JSON object) |

Constraints:

- **CHECKs:**
  - `action` is 3–48 characters, starts with a lower-case letter, contains a
    `.` followed by a lower-case letter, and uses only lower-case letters, `.`
    and `_`.
  - `field_id` is 1–64 characters when present.
  - `details` is a JSON object.
- **Triggers:** `audit_events_reject_update`, `audit_events_reject_delete` (every
  DELETE, unconditionally) and `audit_events_reject_replace`.

### Indexes and application-level immutability

- **Indexes:** `ix_field_decisions_case_id`, `ix_audit_events_case_id` and
  `ix_audit_events_occurred_at`.
- **ORM guard:** a `before_update` listener on all three models raises
  `ImmutableRecordError` for any modified row. This is in addition to the
  database triggers.
- **Trigger parity:** the models declare the same twelve trigger definitions
  for `create_all()`, and a test keeps them identical to the migration's.

### Relationships and retention

- Decisions and the snapshot belong to their case. They are deleted only with
  it, through the cascade or the deletion permit. `Case.field_decisions` and
  `Case.fir_snapshot` are declared with `delete-orphan`, so the ORM deletes
  them before the transcript versions they reference.
- Through the API, a case with a snapshot cannot be deleted. Case deletion
  (`DELETE /api/review/case/{case_id}`) is refused for approved cases
  (`ensure_not_approved`, which also treats a snapshot as approval) and is
  allowed only for DRAFT cases.
- **Audit events outlive their case.** They have no foreign key to `cases` or
  `field_decisions`, and their delete trigger refuses every DELETE. Their only
  foreign key is to `officers` (RESTRICT).

### Migration and downgrade protection

- **Upgrade:**
  - Refuses any database other than SQLite before changing anything.
  - Runs in one transaction (`migrations/env.py`).
  - Checks the foreign keys and the expected pre-existing triggers before and
    after.
  - Creates the tables, then the indexes, then the triggers last.
  - Verifies that no existing row count changed and that the new tables are
    empty.
- **Downgrade:**
  - Refuses, changing nothing, while any of the three tables holds a row.
  - Otherwise drops the triggers, indexes and tables, and re-checks the foreign
    keys, triggers and row counts.

## 3. Field review API

The router is mounted at `/api/fields` (`main.py`) with the `REQUIRE_OFFICER`
dependency, so **every route requires a signed-in officer**. Write routes take
the officer from the session (`core.auth.current_officer`), never from the
request. An invalid `case_id` is answered with 400 `"Invalid case ID format"`.
Refusals carry fixed text that never repeats a submitted value.

| Method | Route | Writes | Behaviour |
|---|---|---|---|
| GET | `/api/fields/{case_id}` | nothing | Field review state (below). 404 unknown case |
| POST | `/api/fields/{case_id}/decisions` | 1 decision + 1 audit event | Record one decision as the field's next revision. 201 |
| POST | `/api/fields/{case_id}/reextract` | extraction + 1 audit event | Extract again from the current transcript version |
| GET | `/api/fields/{case_id}/approval` | nothing | Approval readiness and the `content_sha256` approval would store |
| POST | `/api/fields/{case_id}/approve` | snapshot + case status + 1 audit event | Approve the reviewed hash. 201 |
| GET | `/api/fields/{case_id}/snapshot` | nothing | The stored snapshot, after its integrity check |

### GET `/api/fields/{case_id}`

The response includes:

- **Case state:**
  - `case_id`.
  - `state`: the assembly state. `ok`, `no_extraction`, `stale` (the
    extraction is not from the current transcript version) or
    `reextract_required` (made by an unsupported extractor version, or one not
    recorded).
  - `message`.
  - `approved` and `locked` (equal).
  - `processing`.
- **Versions:** `transcript_id`, `transcript_version`, `extractor_version` and
  `catalogue_version`.
- **`sections`:** the FIR sections, each with its fields. Each field has:
  - `field_id`, `item`, `section`, `label`, `source_class` and `type`.
  - `status`, `value`, `origin` and `warnings`.
  - `candidates`, each with `candidate_id`, `value`, `origin`, `warnings` and
    `evidence`.
  - `officer_values` and `officer_value_source`.
  - `required`, `not_stated_allowed`, `decision`, `revision` and `decided`.
- **Lists:** `required_field_ids`, `unassigned_mentions` and `people`.
- **`approval`:** the readiness, plus `content_sha256`.
- **`snapshot`:** a summary (id, hash, time, approver) or `null`.

When `state` is not `ok`, no field has a status or candidates (`status` is
`null`).

The `decision` object of a field contains:

- `id`, `revision` and `action`.
- `value`, `evidence`, `reason` and `phone_owner_confirmed`.
- `decided_by` (id and label) and `decided_at`.
- `source_transcript_id`, `source_version_number` and `extractor_version`.
- `validity` (`current` or `needs_review`) and `review_reason`.
- `ai_candidates_changed`, which is informational only.
- `history_count`.

### POST `/api/fields/{case_id}/decisions`

The request body is `FieldDecisionCreate`. Unknown keys are refused with 422,
and no officer can be supplied.

| Key | Type | Notes |
|---|---|---|
| `field_id` | string, 1–64 | Must be a catalogue field |
| `action` | `accept` \| `edit` \| `not_stated` \| `choose` \| `manual` \| `reconfirm` | |
| `source_transcript_id` | UUID | The transcript version the officer decided against; must still be current |
| `expected_revision` | integer ≥ 1, or `null` | **Required key.** The field's current revision as shown; `null` when it had no decision |
| `candidate_id` | string or null | |
| `source` | `"candidate"` \| `"officer"` \| null | `accept` only; default `candidate` |
| `value`, `evidence`, `reason` | any, or null | Checked by the service, not the schema (so a schema error never echoes free text) |
| `phone_owner_confirmed` | boolean or null | |

Example, showing the shape only:

```json
{
  "field_id": "IIF1.06A.INF_NAME",
  "action": "accept",
  "source_transcript_id": "<current transcript version id>",
  "expected_revision": null,
  "candidate_id": "<64-hex candidate_id from GET /api/fields/{case_id}>"
}
```

Responses:

| Status | Meaning |
|---|---|
| 201 | `{decision_id, field, approval}`: the decided field and the readiness |
| 400 | The case is approved |
| 404 | Unknown case |
| 409 | Processing in progress; extraction not usable; transcript changed; revision conflict; stale candidate; extraction replaced while storing |
| 422 | Invalid decision |

### POST `/api/fields/{case_id}/reextract`

This route runs the extraction again on the current transcript version and
stores the result through `entity_store.store_extraction`, with the current
extractor version. It writes one `extraction.rerun` audit event in the same
transaction.

- **Decisions are never changed.** Whether each one still holds is decided
  when it is read (section 5).
- **Response:** `{success, case_id, transcript_id, transcript_version,
  extractor_version}`.
- **Refusals:**
  - 400 approved.
  - 404 unknown case or no transcript.
  - 409 processing, transcript corrected during extraction, or a concurrent
    extraction stored first.

### GET `/api/fields/{case_id}/approval`

The response includes:

- **Case state:** `case_id`, `state`, `message`, `approved` and `processing`.
- **Versions:** `transcript_id`, `transcript_version`, `extractor_version` and
  `catalogue_version`.
- **Requirements:** `required_field_ids` and `accused_assigned`.
- **`decisions`:** for each decided field, its `field_id`, `decision_id`,
  `revision`, `action`, `validity` and `review_reason`.
- **`people`.**
- **Readiness:** `ready`, `blocked_by`, `undecided` and `needs_review`.
- **`content_sha256`:** the hash approval would store now. It is `null` when
  the extraction is not usable or the case is approved. It is given even while
  the case is not yet ready, and approval then still refuses.
- **`snapshot`:** a summary or `null`.

Nothing is written.

### POST `/api/fields/{case_id}/approve`

The request body is `FieldApprovalCreate`, which holds exactly one key,
`content_sha256` (unknown keys are refused). The snapshot is built on the
server, and the approver is the signed-in officer.

| Status | Meaning |
|---|---|
| 201 | `{success, snapshot_id, case_id, content_sha256, approved_at, approved_by: {id, label}}` |
| 400 | Already approved, including a concurrent approval stored first |
| 404 | Unknown case |
| 409 | Processing; extraction not usable; hash mismatch (the fields changed since review) |
| 422 | Malformed hash; not ready. The not-ready detail is `{message, blocked_by, undecided, needs_review}` |

### GET `/api/fields/{case_id}/snapshot`

Returns `{snapshot_id, case_id, content_sha256, approved_at, approved_by,
source_transcript_id, extractor_version, catalogue_version, payload}`.

- 404 for an unknown case, or a case without a snapshot.
- 500 with the fixed message "The stored snapshot of this case failed its
  integrity check and is not returned." when the check fails (section 7).

### Decision actions

Each action accepts only certain request keys. Any other key that is present
(non-null) is refused with 422.

| Action | Allowed keys | Rules |
|---|---|---|
| `accept` (`source` = `candidate`, the default) | `candidate_id`, `source`, `reason`, `phone_owner_confirmed` | The field must have exactly one distinct AI value, and `candidate_id` must name a current candidate (unknown format → 422; not current → 409). The candidate's value and evidence are stored. A reason is required when an officer value differs from the AI value |
| `accept` (`source` = `officer`) | same | No `candidate_id`. The field must have exactly one officer value, which is validated and stored **without evidence**. This makes the decision "officer-sourced" |
| `choose` | `candidate_id`, `reason`, `phone_owner_confirmed` | For conflicting fields (at least two distinct AI values). Stores the chosen candidate's value and evidence. A reason is required |
| `edit` | `value`, `evidence`, `reason`, `phone_owner_confirmed` | Needs something to edit: candidates, an officer value or an earlier decision with a value. Value required. Optional evidence is checked against the current transcript. A reason is required |
| `manual` | `value`, `evidence`, `reason`, `phone_owner_confirmed` | Only for fields without AI candidates. Value required, evidence optional. No reason required |
| `not_stated` | `reason` | Only for the seven assessed informant fields (`NOT_STATED_FIELDS`). Stores no value and no evidence. A reason is required when the field has candidates or officer values |
| `reconfirm` | `evidence`, `reason`, `phone_owner_confirmed` | Only for a current decision that needs review **because the transcript changed**. It repeats that decision's value. If the decision had evidence, fresh evidence from the current transcript is required, and its quote must equal the old quote after NFC normalisation. If it had none, no evidence may be sent. Reconfirming a `not_stated` needs a reason when candidates or officer values exist. A decision invalidated by an officer-value change cannot be reconfirmed |

Checks common to every action:

- **Request state.** `source_transcript_id` must equal the current transcript
  version (409), and `expected_revision` must equal the field's current
  revision (409). The case must not be approved (400) or processing (409), and
  assembly must be usable (409).
- **Values.** Values are checked per field type (`FIELD_TYPES`; default `text`):
  - `text`: NFC, trimmed, non-blank, at most 2000 characters.
  - `names`: one text, or a list of 1–50 texts.
  - `date`: `YYYY-MM-DD`, a real calendar date.
  - `time`: `HH:MM` (24-hour).
  - `datetime`: `YYYY-MM-DDTHH:MM`.
  - `year`: `YYYY`, from 1900 to the current year.
  - `date_or_year`: either of the two above.
  - `amount`: a positive finite number up to 10^12.
  - `phone`: 10 digits, optionally prefixed by `+91` or `0`; stored as
    `+91XXXXXXXXXX`.
- **Reason.** NFC, trimmed, at most 2000 characters.
- **Evidence.** Must have integer offsets with `0 <= start < end <= len(text)`.
  The quote must be exactly `text[start:end]`, at most 5000 characters, and
  must not start or end with whitespace.
- **Telephone field.** Recording a number requires `phone_owner_confirmed:
  true`. The flag is refused on every other field, and on the telephone field
  when no number is recorded.

## 4. Storing a decision

`record_decision` builds the row from the request and the server's own
assembled field, then flushes it. On SQLite the flush takes the write lock.
Inside the write transaction the service checks again that:

- the case is not approved;
- the transcript version is still current;
- the extraction (`extractor_version`, `extracted_at`, `source_transcript_id`)
  is unchanged.

It then writes the `field.<action>` audit event and commits. A refusal rolls
back everything.

An `IntegrityError` is mapped as follows:

- 400 if the case was approved meanwhile;
- 409 if a concurrent decision took the revision;
- otherwise it is re-raised, and the route answers with the generic 500
  (`core.errors.internal_error`).

## 5. Evidence integrity

- **Candidate IDs.** `candidate_id` is the SHA-256 (hex) of the canonical JSON
  (sorted keys, compact separators, UTF-8, no NaN) of `{field_id, value,
  transcript_id, transcript_version, start, end, quote}`. It is deterministic,
  so it changes whenever the transcript version, offsets, quote or value
  change. A `candidate_id` from an earlier version is therefore refused as
  stale (409).
- **Transcript references.** Every decision stores `source_transcript_id`, and
  its composite foreign key keeps that version inside the same case. The API
  shows the version number. Transcript versions are immutable (earlier
  migrations).
- **Exact evidence.**
  - Decision evidence is `{start, end, quote}`, with `quote == text[start:end]`
    of the source version.
  - The service checks this, and the trigger
    `field_decisions_evidence_matches_transcript` enforces it again in the
    database.
  - Accepted and chosen candidates store the candidate's own evidence.
- **Aadhaar protection.**
  - **Values and reasons:** a value (any field type except the telephone
    format, see the next point) or a reason containing an Aadhaar-like number
    is refused with 422 (`rules.contains_aadhaar`, the C10 rule).
  - **Telephone numbers:** a stored telephone number (`+91` plus 10 digits)
    has twelve digits. For that field the strict phone format takes the place
    of the Aadhaar check, and a bare twelve-digit number is refused by the
    format.
  - **Evidence:** refused if its span overlaps a protected Aadhaar-like span
    of the transcript (`verify.protected_spans`) or if the quote contains one.
  - **AI snapshot:** `ai_field` is stored with Aadhaar-like numbers masked.
  - **Audit details:** cannot hold any free text (section 7).
- **Invalidation after transcript changes.** `decision_validity` is evaluated
  on every read and never stored:
  - A decision that depends on the transcript (it has evidence, or its value
    is NULL, i.e. "not stated") and was made against an older version is
    `needs_review` with reason `transcript_changed`.
  - An officer-sourced `accept` is `needs_review` with
    `officer_value_removed` when the field no longer has an officer value, or
    `officer_value_changed` when the value differs (or there are several).
  - `edit` and `manual` decisions without evidence stay current.
- **Re-extraction.** Re-extraction replaces the stored extraction and never
  modifies decisions. Decisions on the current version stay current, and
  `ai_candidates_changed` only reports whether the candidates differ from
  those recorded in `ai_field`. A decision submitted while an extraction is
  stored is refused with 409 (the in-transaction extraction check). The
  ordinary `POST /api/ner/extract/{case_id}` route also replaces the
  extraction, but writes no audit event.
- **Non-NFC evidence quotes are preserved.** The snapshot canonicaliser
  NFC-normalises every string except evidence quotes. The excluded path is
  `fields[*].evidence.quote` (`_EXACT_PATHS`). Normalising a quote would
  replace the source text with different code points and break `quote ==
  text[start:end]`.
- **Building the snapshot.** Before any evidence is included in a snapshot it
  is re-checked against its source version's text. A mismatch raises
  `SnapshotIntegrityError` and approval fails with the generic 500, storing
  nothing.
- **Retrieval-time verification.** This is described in section 7.

## 6. Approval readiness and the approval transaction

**Required fields** (`required_field_ids`, in catalogue order):

- The seven assessed informant fields: occurrence date and time from,
  occurrence address, informant name, informant address, informant telephone
  and total property value.
- `IIF1.01.DISTRICT` and `IIF1.01.POLICE_STATION`.
- Every field that has an AI candidate or is `conflicting`.
- `IIF1.07.ACCUSED_DETAILS` when any person of the case holds the **ACCUSED or
  SUSPECT** role. Either role alone is enough.
- `IIF1.01.FIR_NO` and `IIF1.01.FIR_DATE` are **never** required. They are
  assigned by the police station outside CaseSync.

**Readiness** (`readiness`). The `blocked_by` reasons, in order:

| Reason | When |
|---|---|
| `approved` | The case is already approved |
| `processing` | Processing is in progress |
| `stale` / `reextract_required` / `no_extraction` | Assembly is not usable |
| `undecided_fields` | A required field has no decision |
| `accused_details_undecided` | `IIF1.07.ACCUSED_DETAILS` is required and has no decision |
| `needs_review` | Some decision needs review and blocks approval |

`undecided` lists the required fields without a current valid decision.
`needs_review` lists every decision that needs review, each with a
`blocks_approval` flag.

**The `officer_value_removed` exception** (`needs_review_blocks`). Every
needs-review decision blocks approval, with one narrow exception:

- The decision's reason is `officer_value_removed` **and** the field is not
  currently required.
- Such a field is approved as `undecided` (no value, no decision attributed),
  and its history stays in the snapshot.
- If the field becomes required again, it blocks again.
- `officer_value_changed`, `transcript_changed` and any needs-review decision
  on a required field always block.

**Content-hash preview.** The `content_sha256` shown by `GET .../approval` (and
in `GET /api/fields/{case_id}`) is the SHA-256 of the canonical snapshot text
built from the case as it is now. The officer approves exactly that hash.

**Approval transaction** (`approve`):

1. Check that the hash is 64 lower-case hex characters (else 422).
2. Load the case: 404 if it does not exist, 400 if approved, 409 if processing.
3. Rebuild the snapshot and check readiness. Possible refusals:
   - 409 extraction not usable;
   - 409 processing;
   - 422 not ready.

   If the rebuilt hash differs from the submitted one, the answer is 409 hash
   mismatch. The canonical serialisation is also re-checked.
4. Add the `FIRSnapshot` row, set `cases.status` to APPROVED, then flush. This
   takes SQLite's write lock.
5. Inside the write transaction, expire the session and reload everything.
   Possible refusals:
   - 409 processing;
   - hash mismatch, if the transcript version or extractor version changed;
   - not ready;
   - hash mismatch, if the rebuilt hash no longer equals the submitted one.

   Any decision, correction, extraction, person, role or registration change
   made since the preview therefore changes the hash and is refused.
6. Write `approval.approved` and commit.

Any refusal rolls back the snapshot and the status change. An `IntegrityError`
caused by another approval stored first becomes 400. Any other error is
re-raised and answered with the generic 500.

**Concurrency protection overall:**

- Optimistic revisions (`expected_revision`) for decisions.
- In-transaction re-checks after the write lock is taken (decisions,
  re-extraction, approval, role changes, and `PATCH /api/review/case/{case_id}`
  registration changes).
- Database triggers: next revision, no decision after approval, one snapshot
  per case.

**After approval.** `case_status.is_approved` treats a case as approved when
its status or its draft's status is APPROVED, **or it has a snapshot**. Every
route that uses the approval lock therefore refuses changes to it.

## 7. Audit behaviour

`audit.record` adds the event to the caller's session and flushes it. It never
commits. The event is committed with the action, or rolled back with it.

An event that is not allowed raises `AuditError` before anything is written,
so the action fails with it. Such events are:

- an unknown action;
- a field id that is not in the catalogue;
- an unknown metadata key;
- a metadata value of the wrong kind.

The officer must be the signed-in `Officer` object.

**Operations that write an audit event** (the complete list of callers):

| Action | Written by | Details |
|---|---|---|
| `field.accept`, `field.edit`, `field.not_stated`, `field.choose`, `field.manual`, `field.reconfirm` | `POST /api/fields/{case_id}/decisions` | `decision_action`, `revision`, `previous_revision`, `has_evidence`, `evidence_start`/`evidence_end`, `candidate_count`, `reason_present`, `transcript_version`, `extractor_version`, `phone_owner_confirmed` (telephone field); plus `field_id` and `decision_id` |
| `extraction.rerun` | `POST /api/fields/{case_id}/reextract` | `transcript_version`, `extractor_version` |
| `approval.approved` | `POST /api/fields/{case_id}/approve` | `content_sha256`, `transcript_version`, `extractor_version` |
| `approval.refused` | `POST /api/fields/{case_id}/approve` | `refusal_kind`, the submitted `content_sha256`, `undecided_field_ids` (blocking catalogue ids), `transcript_version`, `extractor_version` |
| `person.role_assigned` | `POST /api/people/{case_id}/{person_id}/roles` | `person_id`, `role` |
| `person.role_removed` | `DELETE /api/people/{case_id}/{person_id}/roles/{role}`, and `DELETE /api/people/{case_id}/{person_id}` (one event per role the person held) | `person_id`, `role` |

**`approval.refused`:**

- Only three refusal kinds are audited (`REFUSAL_KINDS`):
  - `not_ready`;
  - `hash_mismatch`;
  - `extraction_unusable`.
- Nothing else is audited as a refusal: not an unknown case, a malformed
  request, an approved case, processing, or an internal or database error.
- The event is written **after** the approval transaction has been rolled
  back, in its own transaction, so it never accompanies a snapshot or status
  change.
- If writing it fails, that transaction is rolled back and only the error type
  is logged. The officer receives the original refusal unchanged.

**Transaction boundaries:**

- Decision, re-extraction, approval and role events share the transaction of
  their action.
- Role events are written by `_commit_checked`'s `before_commit` hook in
  `routes/people.py`, after the approval and transcript re-checks.

**Sensitive-data exclusions.** `details` is a strict whitelist (`DETAIL_RULES`):

- Each value is type-checked.
- Strings can only be identifiers, versions or hashes of a fixed pattern.
- Field values, transcript text, evidence quotes, reason text, person names and
  Aadhaar-like numbers cannot be written.
- Error messages name the offending key, never its value.

**Not audited (known limitations):**

- **Person mutations other than role changes:** adding, importing, renaming and
  confirming a person, and the deletion of the person record itself. Only the
  roles it held are audited as removed.
- **Other case changes:** registration changes, transcript corrections,
  extraction through `POST /api/ner/extract`, legacy FIR draft edits and status
  changes (`/api/review/status`; approval there is refused and writes
  nothing), case deletion and PDF generation. Case-officer changes are
  audited (section 9.4).
- **The confirmation label.** `confirmed_by_label` (person confirmation) is
  unauthenticated free text. It is copied into the snapshot's `people` as
  stored, and the snapshot does **not** mark it as unverified.

## 8. Snapshot semantics

**Content** (`build_snapshot_payload`, schema `casesync-fir-snapshot-v1`):

- **Versions:** `schema`, `case_id`, `catalogue_version` and
  `extractor_version`.
- **`transcript`:** the source version's `id`, `version_number`, `origin`,
  `text_sha256` (SHA-256 of its exact text) and `text_length`. The transcript
  text itself is not included.
- **`required_field_ids`.**
- **`fields`:** all 51 catalogue fields. Each has:
  - `field_id`, `item`, `label`, `source_class`, `type` and `required`.
  - `history`: the id, revision and action of every revision.
  - `status`: `decided`, `not_stated`, `undecided` or `needs_review`.
  - `value`: only from the current valid human decision.
  - `decision`: id, revision, action, `value_source`, reason,
    `phone_owner_confirmed`, `decided_by_officer_id`, `decided_at`, source
    transcript id and version, and extractor version. `value_source` is
    `ai_candidate_accepted_by_officer`, `officer_registration`, `officer_entry`
    or `not_stated`.
  - `evidence`: transcript id and version, `start`, `end`, `quote`, and
    `audio_time`. `audio_time` comes from the immutable word and segment
    timing of the current version, rounded to 3 decimals, and is `null` for
    evidence from another version.
- **`people`:** each person with origin, provenance, confirmation fields
  (including `confirmed_by_label`), creation time and roles. Roles carry their
  ids and assignment times.
- **Not included:** AI candidates themselves. The `ai_field` of each decision
  stays in `field_decisions`.

**Excluded from the hash.** The approval time and the approving officer are
columns of `fir_snapshots` (`approved_at`, `approved_by_officer_id`), not part
of `payload`. The hash an officer previews before approving therefore equals
the hash that is stored.

**Canonical JSON and SHA-256** (`snapshot_canonical_json`):

- Every string and key is NFC-normalised, except evidence quotes.
- Keys are sorted and separators are compact.
- Output is UTF-8 (`ensure_ascii=False`).
- Only finite numbers are allowed; anything other than a JSON type is refused.
- `content_sha256` is the SHA-256 of exactly the stored UTF-8 `payload` text.
- Preview, approval and verification use the same function.

**Retrieval verification** (`stored_snapshot`). Before the snapshot is
returned, the server checks that:

- `payload` hashes to `content_sha256`;
- `payload` is already canonical;
- its `case_id`, `transcript.id`, `extractor_version` and `catalogue_version`
  match the snapshot's columns and case;
- the source transcript version exists in the case, and its exact text matches
  the recorded `text_sha256` and `text_length`;
- every evidence quote is exactly the text of its version at its offsets.

A failure is logged with the snapshot and case ids only, and answered with the
fixed-text 500. The snapshot is never repaired or rebuilt.

**Snapshot versus draft.**

- **The snapshot.** `fir_snapshots` is immutable and is the authoritative
  record of the field-approved content of a case.
- **The draft.** The legacy FIR draft (`fir_drafts`) is a separate, template-
  generated text with its own DRAFT → REVIEWED / REJECTED workflow. It is
  never approved (M5, section 9) and is editable until its case is approved.
- **No link between them.** Neither is derived from the other. The approved
  PDF is rendered from the snapshot only (section 9.3).

## 9. Approval Invariant, Legacy Route, Snapshot-Backed PDF and Case Access (M5)

M4 recorded two gaps as strict xfails: the legacy draft route could approve a
case without C12, and the PDF never read the snapshot. M5 closes both; the
xfails are plain tests now (`tests/test_approval_route_security.py`).

### 9.1 The approval invariant

A case enters APPROVED only together with its immutable snapshot:

```
POST /api/fields/{id}/approve
  readiness (every required field decided, no blocking needs_review,
             extraction usable, not processing)
  -> rebuild the snapshot on the server, hash it, compare with the
     reviewed content_sha256 (format-checked)
  -> INSERT fir_snapshots, cases.status = APPROVED       (one flush)
  -> rebuild again inside the write transaction, compare the hash again
  -> INSERT audit_events approval.approved
  -> COMMIT  (or roll back all of it; refusals audited separately)
```

- **Domain boundary.** `models.APPROVAL_INVARIANT` is checked on every flush
  of every session (`before_flush`): setting a case to APPROVED without a
  snapshot of that case in the same flush or already stored, or setting an
  FIR draft to APPROVED, raises `ApprovalInvariantError` and nothing is
  written. No route or service can approve another way, whatever it does
  with the ORM. Rows changed by raw SQL are outside it; for those the
  snapshot lock (`case_status.is_approved`) and the triggers of section 2
  apply.
- **Duplicate approval.** A second approval is refused (400): the case is
  approved, and `fir_snapshots.case_id` is unique (a concurrent loser gets
  the same 400 from the IntegrityError path).
- **Failed approval.** No snapshot, no status change, no `approval.approved`
  event; an officer-actionable refusal is audited as `approval.refused` in
  its own transaction.

### 9.2 The legacy draft route

`PUT /api/review/status/{case_id}` keeps the template draft's DRAFT,
REVIEWED and REJECTED transitions (the case page uses them) and refuses
APPROVED with 400 ("A case is approved only through field review ...
Nothing was changed."), before reading the draft. Order of answers: 404
unknown case; 400 approved case (also when only the snapshot or the draft
says so: the M4 snapshot lock); 400 approval refused; 404 no draft;
transition rules; 409 stale draft. A case whose status is APPROVED keeps
its "Invalid status transition" answer.

Cases approved through this route before M5 (case and/or draft APPROVED, no
snapshot, no audit event) are left as they are: final, no field approval,
no PDF (9.3). Nothing is backfilled or changed.

The frontend approves only through `/api/fields` (`FieldReviewPanel.jsx`);
`updateCaseStatus` sends DRAFT, REVIEWED and REJECTED only.

### 9.3 Snapshot-backed PDF

`GET /api/pdf/generate/{case_id}` chooses its source in `routes/pdf.py`; the
D4 renderer, its layout hooks and compatibility layer are unchanged:

| Case | Source | Result |
|---|---|---|
| Not approved | FIR draft | Draft document, first line `NOT AN APPROVED FIR - DRAFT FOR OFFICER REVIEW ONLY (draft status: ...)`, no approval block; 404 without a draft |
| Approved, snapshot passes `stored_snapshot`'s check | The snapshot only | `services/snapshot_document.render`: snapshot id and SHA-256, versions, the 51 fields by section with the decided value, "Not stated by the informant" or "Not decided"; rendered with status APPROVED, the approver's label and the snapshot's `approved_at` (D4 approval block) |
| Approved, no snapshot | none | 409, fixed message; nothing rendered |
| Approved, snapshot fails its check | none | 409, fixed message; the snapshot id is logged by `stored_snapshot` |

- The draft is never read for an approved case, so later changes to it
  cannot reach the approved PDF; the same snapshot always yields the same
  renderer input (only the footer's generation time differs).
- A rendering failure keeps the approval and the snapshot; logging is as
  before (error type and location, never text). No export record exists.
- Headers: `X-CaseSync-Document` (`approved-snapshot` or `draft`),
  `X-CaseSync-Snapshot-Id`, `X-CaseSync-Content-SHA256`.
- Tests: `tests/test_snapshot_pdf.py`, `tests/test_approved_pdf.py` (D3 block
  and draft route), the D4 suites unchanged.

### 9.4 Case-level authorisation

`case_officers` (0015): at most one `owner` per case (its creator, until
transferred) and any number of `assigned` officers. Only they reach the case;
a router dependency (`services/case_access.require_case_access`) answers 404
"Case not found", identical to an unknown case, for every route with
`{case_id}` before the route runs. The case list and counts are filtered the
same way. Every officer of a case may decide fields and approve. Only the
owner assigns, removes and transfers (403 for other officers), not on an
approved case; operators use `manage_officers.py assign-case` (also for
cases created before 0015, which have no officers). Changes are audited
(`case.officer_assigned`, `case.officer_unassigned`,
`case.owner_transferred`; details are officer ids and `via` only).

### 9.5 Remaining limitations

- No separation of duties: the officer who decides the fields may approve.
- The approved PDF lists the IIF-I fields; it is not the narrative template
  and not a validated legal FIR layout.
- Cases approved through the draft route before M5 have no snapshot and get
  no PDF; handling them (for example an explicit re-approval procedure) is a
  product decision.
- Existing cases have no owner after migration 0015 and are invisible until
  an operator assigns them.
