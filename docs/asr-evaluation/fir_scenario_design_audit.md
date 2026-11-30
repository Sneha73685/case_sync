# FIR Implementation Audit for ASR Scenario Design

Audit date: 2026-11-14
Branch: `release/v1` (HEAD `01922cf`)
Scope: read-only audit of the FIR implementation in CaseSync, to ground the
design of ASR recording scenarios in what the application actually does.

Method: static reading of the source, tests and documentation, plus the
initial-commit version of `backend/services/fir_service.py` read from Git
history. **No application code was executed**, no database, `.env` file,
upload or real record was opened, and nothing other than this file was
created. Statements about run-time behaviour are therefore conclusions from
the code, and are marked "(by code reading)" where the behaviour has not been
confirmed by an existing test.

This document describes the existing implementation. It does not propose a
new FIR format, and it does not state what a legally valid FIR must contain.

---

## 1. Executive summary

1. **There is no external FIR reference template in the repository.** No PDF,
   DOCX, scanned form, sample FIR or state police proforma exists in the
   tree. The only FIR format is two plain-text templates (English and Hindi)
   embedded as Python strings in `backend/services/fir_service.py`. Its
   docstrings call it a "standard format"; no source for that is cited
   anywhere in the repository.
2. **The FIR is one block of free text, not structured data.** The database
   stores the whole draft in a single `Text` column (`fir_drafts.content`).
   There are no per-field columns, no per-field validation, and no mandatory
   fields.
3. **The template has 23 placeholders and 6 fixed blank lines.** Of the 23
   placeholders, 7 can receive values that originate in speech, 3 are
   system-generated or configured, 2 can only be supplied through API
   parameters the UI never sends, 8 always print an "officer to enter"
   marker, and 3 (accused, property, witnesses) always print an "officer to
   record from statement" marker.
4. **Extraction is limited to four things:** person names, locations,
   dates/times (three flat lists), and the "incident", which is the entire
   transcript verbatim. Nothing identifies who is the complainant, victim,
   accused or witness; extracted values are printed as unconfirmed
   candidates. Property, amounts, vehicles, evidence and delay are not
   extracted at all.
5. **ASR in the application is the Deepgram cloud API**, not Whisper, despite
   the file and class names. No local ASR engine is implemented. Only Hindi
   (`hi`) and English (`en`) exist as languages; Hinglish is not a language
   the application knows.
6. **The officer completes the FIR by editing the whole text in one
   textarea.** There is no FIR form. The officer can also edit the three
   entity lists, but that does not regenerate the draft from the UI.
7. **There is no authentication, no user accounts and no roles.** Any client
   that can reach the API can edit, mark reviewed, approve or reject. The
   "officer name" is an unverified free-text string. "Approved" is a status
   flag; no FIR number is assigned and nothing is registered. This does not
   meet a requirement that only authorized police personnel approve and
   officially register an FIR (section 9).
8. **PDF generation works at any status**, including DRAFT and REJECTED,
   although the README says PDFs are for approved FIRs.
9. **Consequence for scenario design:** a recording tests the system
   usefully only through (a) the verbatim narrative in item 10, and (b) the
   small set of surface patterns the name, place and date extraction
   recognises. Scenarios should be designed around those, and should
   deliberately include facts the system is expected *not* to resolve.

---

## 2. Original FIR format and source files

### 2.1 What was looked for and what was found

| Looked for | Found |
|---|---|
| Original FIR template file | None. No template file of any kind in the repository |
| Sample FIR documents or reference proforma | None |
| FIR template in code | `backend/services/fir_service.py`: `_get_english_template` (lines 46-148) and `_get_hindi_template` (lines 150-252) |
| FIR PDF generation | `backend/services/pdf_service.py`, `backend/routes/pdf.py` |
| FIR schemas | `backend/schemas/schemas.py` (`FIRDraft*`, `FIREditRequest`, `FIRGenerateRequest`, `FIRGenerateResponse`, `ReviewStatusUpdate`, `Entity*`) |
| Database models | `backend/models/models.py` (`Case`, `Transcript`, `Entity`, `FIRDraft`) |
| Database migrations | None. Tables are created with `Base.metadata.create_all` in `backend/database.py` |
| Frontend FIR form | None. `frontend/src/pages/Review.jsx` shows the FIR as text with one textarea for editing |
| Backend FIR routes | `backend/routes/fir.py`, `backend/routes/review.py` |
| Enums and constants | `LanguageEnum` (`hi`, `en`), `CaseStatusEnum` (`DRAFT`, `REVIEWED`, `APPROVED`, `REJECTED`); marker strings in `FIRService._get_default`; `NER_MIN_CONFIDENCE = 0.6` |
| Validation rules for FIR fields | None beyond `content` being non-empty (`min_length=1`) and the status transition table |
| In-app guidance on what to say | `recordingGuide` in `frontend/src/pages/Upload.jsx` (lines 168-225) |
| Tests that pin the format | `backend/tests/test_fir_correctness.py`, `backend/tests/test_ner_correctness.py` |

### 2.2 The original (initial commit) template versus the current one

The template first appears in commit `545fec1` (2026-03-26, "Initial
commit"). Its structure, numbering and labels are the same as today. The
later hardening commits changed what is printed into it, not its layout:

| Element | Initial commit | Current |
|---|---|---|
| Line under the title | `(Under Section 154 Cr.P.C.)` / `(धारा 154 दं.प्र.सं. के अंतर्गत)`, hard-coded | `{legal_reference}`, from configuration only; a marker when unset |
| Draft banner | None | Two lines stating the document is a system-generated draft requiring officer verification |
| FIR number | Random: `FIR/<year>/<6 hex characters>` | Marker: to be entered by officer |
| District, police station | Defaults `Gurugram`, `Central Police Station` | Marker unless supplied |
| Report date and time | Server clock at generation | Marker |
| Type of information | `Written` | Marker |
| Direction from P.S., beat number | `Within P.S. jurisdiction`, `-` | Marker |
| Accused, witnesses, property | Default sentences and regex-derived property | Marker: officer to record from statement |
| Registering officer, rank | `Duty Officer`, `Sub-Inspector` | Marker |
| Action taken | A sentence asserting that an offence was revealed, the case registered and investigation initiated | Blank line, "(to be recorded by the registering officer)" |
| Declaration date, officer date | Server date | Blank lines |

The current template is therefore the original layout with every invented
value removed. The tests in `test_fir_correctness.py` assert that none of the
removed defaults can reappear.

### 2.3 Data model

`fir_drafts` (`models.py` lines 214-270):

| Column | Type | Meaning |
|---|---|---|
| `id` | UUID | Primary key |
| `case_id` | UUID, unique | One draft per case |
| `content` | Text, required | The complete FIR text |
| `status` | Enum | Mirrors the case status |
| `officer_notes` | Text, optional | Free-text notes |
| `reviewed_by` | String(255), optional | Free-text name given when marking REVIEWED |
| `approved_by` | String(255), optional | Free-text name given when marking APPROVED |
| `created_at`, `updated_at` | DateTime | Timestamps |

`entities` (`models.py` lines 147-205): `person_names`, `locations`, `dates`
(JSON lists of strings), `incident` (Text), `raw_entities` (JSON provenance:
offsets, source, score).

There is no column for complainant, victim, accused, witness, property,
police station, FIR number, legal sections or registration.

---

## 3. Complete field mapping

Marker texts printed by the generator (`fir_service.py` lines 344-374):

| Marker key | English text | Meaning |
|---|---|---|
| missing | `[Not found in complaint]` | Extraction found nothing |
| unavailable | `[Not available - to be entered by officer]` | Not derived from speech and not supplied |
| unresolved | `[Unresolved - officer to confirm] Mentioned in statement: a; b; c` | Values were extracted but their role is unconfirmed |
| undetermined | `[Unresolved - not determined automatically; officer to record from statement]` | Never derived automatically |
| legal_reference_unset | `[Legal provision - to be confirmed by officer]` | No legal reference configured |

"Required?" below means enforced by the software. **Nothing is enforced**: a
draft can be reviewed, approved and exported with every marker still in
place.

| FIR field (label as implemented) | Expected information | Source | Extraction method | Required? | Can be unknown? | Responsible person |
|---|---|---|---|---|---|---|
| Line under title | Legal provision reference | Configuration `FIR_LEGAL_REFERENCE_EN` / `_HI` | None; printed verbatim | No | Yes: marker | Deploying authority; officer confirms |
| `CASE ID:` | First 8 hex characters of the case UUID, upper case | System | Generated at upload | Always present | No | System |
| `FIR NO:` | FIR number | Not produced | None | No | Always marker | Officer, by editing the text |
| `1. DISTRICT:` | District | Service accepts `district`; the API and UI never pass it | None | No | Always marker in practice | Officer, by editing the text |
| `P.S.:` and `STATION:` | Police station | Optional API parameter `police_station`; UI never sends it | None | No | Marker unless supplied | Officer |
| `2. DATE & TIME OF OCCURRENCE: (a) Date:` | Date of occurrence | Speech | Regex date patterns; entries not classed as times; all listed as candidates | No | Yes: missing or unresolved | Officer confirms |
| `(b) Time:` | Time of occurrence | Speech | Entries containing `:`, `बजे`, or digit plus AM/PM | No | Yes | Officer confirms |
| `3. DATE & TIME OF REPORT: Date:` / `Time:` | When information was received | Not produced | None | No | Always marker | Officer |
| `4. TYPE OF INFORMATION:` | Oral or written | Not produced | None | No | Always marker | Officer |
| `5. NAME OF COMPLAINANT:` | Complainant's name | Speech, or API parameter `complainant_name` | All extracted person names, as candidates | No | Yes | Informant states; officer confirms |
| `6. ADDRESS:` | Complainant's address | Speech, or API parameter `complainant_address` | All extracted locations, as candidates | No | Yes | Informant states; officer confirms |
| `7. CONTACT NUMBER:` | Complainant's phone | Speech | First 10-digit run in the transcript (`_extract_phone`) | No | Yes | Informant states; officer confirms |
| `8. PLACE OF OCCURRENCE: (a) Direction & Distance from P.S.:` | Direction and distance | Not produced | None | No | Always marker | Officer |
| `(b) Address:` | Place of occurrence | Speech | The same list of all extracted locations as item 6 | No | Yes | Officer confirms |
| `(c) Beat No.:` | Beat number | Not produced | None | No | Always marker | Officer |
| `9. DETAILS OF KNOWN/SUSPECTED/UNKNOWN ACCUSED:` | Accused particulars | Not produced | None | No | Always marker | Officer, from the statement |
| `10. BRIEF FACTS/DESCRIPTION OF OFFENCE:` | Narrative | Speech | The whole transcript, verbatim, trimmed | No | `[Not found in complaint]` if empty | Informant; officer verifies |
| `11. PROPERTY DETAILS (if applicable):` | Property stolen or involved | Not produced | None (extraction was removed deliberately) | No | Always marker | Officer, from the statement |
| `12. WITNESSES (if any):` | Witness particulars | Not produced | None | No | Always marker | Officer, from the statement |
| `Signature of Complainant:` | Signature | Blank line | None | No | Blank | Complainant, on paper |
| `Date:` (declaration) | Date of signing | Blank line | None | No | Blank | Complainant, on paper |
| `FIR REGISTERED BY:` | Registering officer | Not produced | None | No | Always marker | Officer |
| `RANK:` | Officer's rank | Not produced | None | No | Always marker | Officer |
| `INVESTIGATION OFFICER:` | Investigating officer | Blank line | None | No | Blank | Officer |
| `ACTION TAKEN:` | Action taken | Blank line | None | No | Blank | Registering officer |
| `Signature of Officer:` | Signature | Blank line | None | No | Blank | Officer, on paper |
| `Date:` (police use) | Date | Blank line | None | No | Blank | Officer |
| Footer timestamp | Generation time, server local clock | System | `datetime.now()` | Always present | No | System |

Counts:

| Category | Number | Fields |
|---|---|---|
| Placeholders in the template | 23 | (`police_station` is printed twice) |
| Fixed blank lines | 6 | Two signatures, two dates, investigation officer, action taken |
| Can be populated from speech | 7 | Occurrence date, occurrence time, complainant name, address, contact number, place of occurrence, narrative |
| System or configuration | 3 | Case ID, generation timestamp, legal reference |
| Officer-supplied through API parameters only | 2 | Police station, district (district has no API path) |
| Always "to be entered by officer" | 8 | FIR number, report date, report time, type of information, direction from P.S., beat number, registering officer, rank |
| Always "officer to record from statement" | 3 | Accused, property, witnesses |

---

## 4. End-to-end implementation trace

### Stage 1: Audio upload

- **Files:** `frontend/src/pages/Upload.jsx` (`handleUpload`, lines 102-156),
  `frontend/src/api/api.js` (`uploadAudio`), `backend/routes/upload.py`
  (`upload_audio`, lines 28-143), `backend/services/case_files.py`.
- **Input:** multipart file. **Output:** `AudioUploadResponse` (`case_id`,
  `transcript`, `detected_language`, `audio_filename`).
- **Validation:** extension in `.wav .mp3 .m4a .webm .ogg .flac .mp4`; size
  at most 50 MB; Deepgram key configured (HTTP 503 otherwise, before anything
  is stored). The browser additionally checks MIME type.
- **Error handling:** on any failure the database transaction is rolled back,
  the stored audio is removed and a generic 500 is returned.
- **Human intervention:** choosing the file. There is no language choice,
  although the README mentions one.

### Stage 2: ASR transcription

- **Files:** `backend/services/whisper_service.py` (`DeepgramService`,
  aliased as `WhisperService`).
- **What it does:** posts the audio to the Deepgram REST API, model
  `nova-2`, with `smart_format`, `punctuate`, `detect_language` and
  `mip_opt_out` (lines 64-87). Returns text, language, confidence, duration.
- **Language:** from Deepgram's `detected_language`; otherwise Hindi if more
  than 10% of characters are Devanagari; otherwise English (lines 222-253).
  The result is forced to `hi` or `en`.
- **Error handling:** non-200 response, network error or an empty transcript
  raise an exception, which the route converts to a generic 500.
- **Not implemented:** any local engine (Whisper, Faster-Whisper,
  MLX-Whisper). The name "Whisper" in file names, UI text and the README is
  historical.

### Stage 3: Transcript processing

- **Files:** `backend/routes/upload.py` (transcript stored in `transcripts`).
- **What it does:** nothing. The Deepgram text is stored as returned. There
  is no normalization, segmentation, speaker separation or confidence
  filtering. Confidence is logged but not stored.
- **Human intervention:** `PUT /api/upload/transcript/{case_id}` can replace
  the text, and `api.js` exports `updateTranscript`, but no page calls it.
  The review screen shows the transcript read-only. Replacing the transcript
  does not re-run extraction.

### Stage 4: NLP/NER extraction

- **Files:** `backend/routes/ner.py` (`extract_entities`),
  `backend/services/ner_service.py` (`NERService._real_extract`,
  lines 299-385).
- **Model:** `dslim/bert-base-NER`, hard-coded (lines 101-106). The
  `NER_MODEL` setting (`bert-base-multilingual-cased`) is not used. This is
  an English model with PER, LOC, ORG and MISC labels; it has no date label.
  If it cannot be loaded, extraction silently continues with regex only.
- **Promotion rule:** a model entity is used only if it is PER or LOC, a
  whole word, a valid span of the transcript and scored at least 0.6.
- **Regex supplement** (always runs):
  - English names: after "my name is", "I am", "name is", or a title
    (Mr., Mrs., Ms., Shri, Smt.), followed by capitalised words.
  - English locations: a capitalised word after near/at/in/from/towards;
    "Sector N"; "House No. N"; a fixed list of nine real cities.
  - English dates and times: day number plus month name; month name plus day
    number; numeric `d/m/y`; `h:mm` with optional AM/PM; `h AM/PM`.
  - Hindi names: `मेरा नाम … है/हूं`, `श्री …`, `श्रीमती …`.
  - Hindi locations: `सेक्टर N`, `मकान नंबर N`, the literal words
    `गांधी नगर`, `मार्केट`, `मार्किट`, `बाजार`, `बैंक शाखा`, and five real
    city names.
  - Hindi dates and times: day number plus Hindi month name; numeric
    `d/m/y`; part of day plus `N बजे`.
  - For Hindi cases the English patterns are also applied to the same text.
- **Incident:** the full transcript, verbatim (lines 267-275).
- **Output:** `person_names`, `locations`, `dates`, `incident`,
  `raw_entities`, stored in `entities`.
- **Not extracted:** roles, relative dates ("yesterday", "कल"), dates or
  times spoken as words, amounts, property, vehicles, organisations, phone
  numbers (the phone is found later, in the FIR service).

### Stage 5: Structured FIR data

There is no structured FIR record. The only structured intermediate is the
`entities` row described above.

### Stage 6: FIR draft generation

- **Files:** `backend/routes/fir.py` (`generate_fir`, lines 25-123),
  `backend/services/fir_service.py` (`generate_fir_draft`, lines 254-340).
- **Input:** the entity lists, the case language, and optional
  `complainant_name`, `complainant_address`, `police_station`
  (`FIRGenerateRequest`). The service would also accept `district`, but the
  request schema and the route do not carry it.
- **What it does:** selects the Hindi or English template by case language
  and fills it by string formatting. Deterministic; no model is involved.
- **Output:** the FIR text, saved to `fir_drafts.content` with status DRAFT.
- **Validation:** 404 if entities have not been extracted. No field checks.
- **UI behaviour:** `Upload.jsx` calls upload, extract and generate in
  sequence with no parameters, then opens the review page. The officer is
  never asked for police station, district or complainant details.

### Stage 7: Officer review and correction

- **Files:** `frontend/src/pages/Review.jsx`, `backend/routes/fir.py`
  (`update_fir_draft`), `backend/routes/ner.py` (`update_entities`),
  `backend/routes/review.py` (`edit_fir_content`, not called by the UI).
- **What the officer sees:** the transcript (read-only), the three entity
  lists and the incident text, an "Officer Name" box, a "Notes" box and the
  FIR draft.
- **What the officer can do:**
  - Edit each entity list as comma-separated text. A value that itself
    contains a comma is split into two.
  - Edit the whole FIR in one textarea and save it.
- **Gap:** editing entities does not update the draft. A
  `POST /api/fir/regenerate/{case_id}` endpoint exists, but the UI has no
  control that calls it.
- **Validation:** editing is refused once the draft is APPROVED.

### Stage 8: Approval and registration workflow

- **Files:** `backend/routes/review.py` (`update_case_status`, lines 26-114),
  `Review.jsx` (`handleStatusUpdate`).
- **Transitions:** DRAFT → REVIEWED; REVIEWED → DRAFT, APPROVED or REJECTED;
  REJECTED → DRAFT; APPROVED → none.
- **Officer identity:** the UI refuses a transition without a typed name,
  but the server accepts a request with no name. The name is stored in
  `reviewed_by` or `approved_by`; it is not stored on rejection.
- **What approval does:** sets the status flag on the case and the draft. It
  does not assign an FIR number, fill the "FOR POLICE USE ONLY" block, record
  a registration date, or check that markers have been resolved.
- **Registration:** not implemented. No step, table, number series or record
  represents official registration.

### Stage 9: PDF generation

- **Files:** `backend/routes/pdf.py`, `backend/services/pdf_service.py`
  (`generate_pdf`, `_build_pdf_elements`).
- **Input:** `fir_drafts.content` as it currently stands, and the language.
- **What it does:** renders the text line by line with ReportLab onto A4,
  adding its own title, a Case ID line, a page header, a page footer and a
  generation notice. Files are written atomically and named with the full
  case UUID.
- **Validation:** the case and draft must exist. **Status is not checked**:
  a PDF can be produced for a DRAFT or REJECTED case.
- **After approval:** stored PDFs cannot be deleted or regenerated through
  the delete and regenerate routes, but `GET /api/pdf/generate/{case_id}`
  still creates a new PDF each time.

---

## 5. Implemented versus incomplete functionality

| Capability | Status | Notes |
|---|---|---|
| Audio upload with type and size checks | Implemented | |
| Speech-to-text | Implemented, cloud only | Deepgram `nova-2`; needs an API key and network |
| Local ASR (Whisper family) | Not implemented | Names in code and README are historical |
| Language detection, Hindi or English | Implemented | Two values only |
| Hinglish as a language | Not implemented | Mixed speech is filed as `hi` or `en` |
| Transcript normalization | Not implemented | |
| Transcript correction by officer | Backend only | No UI |
| Name, place, date extraction | Implemented, narrow | English BERT model plus regex |
| Multilingual NER model | Not implemented | Setting exists; model is hard-coded to an English one |
| Role assignment (complainant, victim, accused, witness) | Not implemented | Values are shown as unconfirmed candidates |
| Property, amount, vehicle extraction | Not implemented | Property extraction was removed on purpose |
| Structured FIR record | Not implemented | Free text only |
| FIR template, English and Hindi | Implemented | 23 placeholders |
| Officer inputs at generation (police station, complainant) | Backend only | UI never sends them; `district` has no path |
| Officer edit of FIR text | Implemented | Single textarea |
| Regenerate draft after entity correction | Backend only | No UI control |
| Review status workflow | Implemented | Four states |
| Authentication, accounts, roles | Not implemented | No code of this kind anywhere |
| FIR number assignment and registration | Not implemented | |
| Legal sections | Not implemented | One configurable line under the title |
| PDF export | Implemented | Not restricted to approved FIRs |
| Hindi PDF rendering | Doubtful (by code reading) | See section 7.3 |
| Audit trail of edits | Minimal | Notes text and two name strings; no history of content changes |

Documentation mismatches found in `README.md` (not corrected, as instructed):

- It lists routes that do not exist (`/fir/cases`, `/fir/case/{id}/approve`,
  `/fir/case/{id}/reject`, `/review/pending`).
- It describes a single "Case Table" with `text_content` and `entities`
  columns; the code has four tables.
- It says the upload page offers a language choice; it does not.
- It says "Populate FIR form fields"; there is no form.
- It says PDFs are for approved FIRs and "include … officer information";
  neither is enforced or implemented.

---

## 6. Missing and unsupported fields

None of the following has a field, a placeholder or any extraction in the
existing implementation. They can reach the document only if the informant
says them (so they appear inside item 10) or the officer types them into the
text.

| Category | Status in the implementation |
|---|---|
| FIR number | Placeholder exists; never generated |
| Registration date and time | A blank `Date:` line in the police block only |
| Information receipt date and time | Placeholder exists (item 3); always a marker |
| General diary reference | No field |
| Information given orally or in writing | Placeholder exists (item 4); always a marker |
| District | Placeholder exists; no API or UI path to supply it |
| Victim, where different from the complainant | No field. The template has a complainant only |
| Complainant's parentage, age, occupation, nationality, identity document | No fields |
| Accused particulars and descriptions | One free-text slot (item 9); always a marker |
| Witness particulars | One free-text slot (item 12); always a marker |
| Property descriptions and estimated values | One free-text slot (item 11); always a marker. No total value field |
| Evidence and supporting material | No field |
| Delay in reporting and its explanation | No field |
| Applicable legal provisions (acts and sections) | No field. Only the configurable line under the title |
| Police action and investigation details | Blank `ACTION TAKEN` and `INVESTIGATION OFFICER` lines |
| Signatures | Blank lines; no capture |
| Officer number, dispatch to court | No fields |
| Vehicles | No field and no extraction |

Whether a deployment needs any of these is a decision for the authority that
would use the system. This audit only records that they are absent.

---

## 7. FIR document structure

### 7.1 Generated text, section by section (English template)

The Hindi template has the same structure with the labels given in 7.2.

| # | Label as implemented | Value printed | Automatic or manual | From transcript? | When information is missing |
|---|---|---|---|---|---|
| Title | `FIRST INFORMATION REPORT` | Fixed | Automatic | No | n/a |
| Title line 2 | (no label) | Legal reference | Configuration | No | `[Legal provision - to be confirmed by officer]` |
| Banner | `DRAFT - SYSTEM-GENERATED FROM AUDIO TRANSCRIPT. REQUIRES OFFICER VERIFICATION.` and `Entries in [square brackets] are not established facts.` | Fixed | Automatic | No | n/a |
| Header | `CASE ID:` | 8-character case ID | Automatic | No | Always present |
| Header | `FIR NO:` | Marker | Manual (edit) | No | Unavailable marker |
| 1 | `DISTRICT:` | Marker | Manual (edit) | No | Unavailable marker |
| 1 | `P.S.:` | Marker, or API value | Manual | No | Unavailable marker |
| 2(a) | `Date:` | Date candidates | Automatic, unconfirmed | Yes | Missing marker |
| 2(b) | `Time:` | Time candidates | Automatic, unconfirmed | Yes | Missing marker |
| 3 | `Date:` / `Time:` under `DATE & TIME OF REPORT` | Marker | Manual (edit) | No | Unavailable marker |
| 4 | `TYPE OF INFORMATION:` | Marker | Manual (edit) | No | Unavailable marker |
| Section | `COMPLAINANT DETAILS` | Heading | | | |
| 5 | `NAME OF COMPLAINANT:` | All extracted names as candidates, or API value | Automatic, unconfirmed | Yes | Missing marker |
| 6 | `ADDRESS:` | All extracted locations as candidates, or API value | Automatic, unconfirmed | Yes | Missing marker |
| 7 | `CONTACT NUMBER:` | First 10-digit number in the transcript, as candidate | Automatic, unconfirmed | Yes | Missing marker |
| Section | `INCIDENT DETAILS` | Heading | | | |
| 8(a) | `Direction & Distance from P.S.:` | Marker | Manual (edit) | No | Unavailable marker |
| 8(b) | `Address:` | All extracted locations as candidates | Automatic, unconfirmed | Yes | Missing marker |
| 8(c) | `Beat No.:` | Marker | Manual (edit) | No | Unavailable marker |
| 9 | `DETAILS OF KNOWN/SUSPECTED/UNKNOWN ACCUSED:` | Marker | Manual (edit) | No | Undetermined marker, always |
| 10 | `BRIEF FACTS/DESCRIPTION OF OFFENCE:` | Entire transcript, verbatim | Automatic | Yes | Missing marker |
| Section | `PROPERTY STOLEN/INVOLVED` | Heading | | | |
| 11 | `PROPERTY DETAILS (if applicable):` | Marker | Manual (edit) | No | Undetermined marker, always |
| Section | `WITNESS DETAILS` | Heading | | | |
| 12 | `WITNESSES (if any):` | Marker | Manual (edit) | No | Undetermined marker, always |
| Section | `DECLARATION` | Fixed declaration sentence | Automatic | No | n/a |
| | `Signature of Complainant:` | Blank line | Manual, on paper | No | Blank |
| | `Date:` | Blank line | Manual | No | Blank |
| Section | `FOR POLICE USE ONLY` | Heading | | | |
| | `FIR REGISTERED BY:` | Marker | Manual (edit) | No | Unavailable marker |
| | `RANK:` | Marker | Manual (edit) | No | Unavailable marker |
| | `STATION:` | Same value as `P.S.:` | Manual | No | Unavailable marker |
| | `INVESTIGATION OFFICER:` | Blank line | Manual | No | Blank |
| | `ACTION TAKEN:` | Blank line and "(to be recorded by the registering officer)" | Manual | No | Blank |
| | `Signature of Officer:` | Blank line | Manual, on paper | No | Blank |
| | `Date:` | Blank line | Manual | No | Blank |
| Footer | `GENERATED BY CASESYNC - AI FIR SYSTEM` | Generation timestamp | Automatic | No | Always present |

Three behaviours that matter for scenario design:

- **Items 6 and 8(b) receive the identical list.** Every location mentioned
  is offered as both the complainant's address and the place of occurrence.
- **Item 5 receives every person name mentioned**, whoever they are.
- **The names typed in "Officer Name" on the review screen are not printed
  in the FIR.** They are stored in `reviewed_by` / `approved_by` only.

### 7.2 Hindi labels

| # | Hindi label as implemented |
|---|---|
| Title | `प्रथम सूचना रिपोर्ट` |
| Header | `केस आईडी:`, `एफ.आई.आर. संख्या:` |
| 1 | `जिला:`, `थाना:` |
| 2 | `घटना की तिथि एवं समय:` `(क) तिथि:` `(ख) समय:` |
| 3 | `रिपोर्ट की तिथि एवं समय:` `तिथि:` `समय:` |
| 4 | `सूचना का प्रकार:` |
| 5, 6, 7 | `शिकायतकर्ता का नाम:`, `पता:`, `संपर्क नंबर:` |
| 8 | `घटना स्थल:` `(क) थाने से दिशा एवं दूरी:` `(ख) पता:` `(ग) बीट नंबर:` |
| 9 | `ज्ञात/संदिग्ध/अज्ञात अभियुक्त का विवरण:` |
| 10 | `अपराध का संक्षिप्त विवरण:` |
| 11 | `संपत्ति का विवरण (यदि लागू हो):` |
| 12 | `गवाह (यदि कोई हो):` |
| Declaration | `शिकायतकर्ता के हस्ताक्षर:`, `तिथि:` |
| Police use | `एफ.आई.आर. पंजीकरणकर्ता:`, `पद:`, `थाना:`, `जांच अधिकारी:`, `की गई कार्रवाई:`, `अधिकारी के हस्ताक्षर:`, `तिथि:` |

### 7.3 The PDF

The PDF is not a separate layout. It is the FIR text re-flowed, with these
additions (`pdf_service.py` lines 248-377):

- Page header: `CaseSync - AI-Powered FIR Generation System`.
- Page footer: `CONFIDENTIAL - For Official Use Only` and `Page N`.
- Its own title, `FIRST INFORMATION REPORT (FIR)` or
  `प्रथम सूचना रिपोर्ट (FIR)`, above the template's own title line.
- A `Case ID:` line, and a closing `Generated by CaseSync AI FIR System`
  line with the PDF generation time.

Rendering issues (by code reading; not confirmed by running it):

1. **Heading detection is by keyword.** Any line containing COMPLAINANT,
   INCIDENT, PROPERTY, WITNESS, DECLARATION, POLICE USE, FOR OFFICE or
   DETAILS (case-insensitive), or `शिकायतकर्ता`, `घटना`, `संपत्ति`, `गवाह`,
   `घोषणा`, `पुलिस`, is drawn as a blue bold section heading. This catches
   field lines such as `5. NAME OF COMPLAINANT: …` and
   `2. घटना की तिथि एवं समय:`, and it catches the **narrative itself** if the
   statement contains one of those words, which a complaint usually does.
   Heading lines are also not HTML-escaped.
2. **The Hindi font is probably never applied.** Paragraph styles are built
   before the Devanagari font is registered (`__init__`, lines 43-45), so the
   Hindi style falls back to Helvetica. The font search list covers Windows
   and Linux paths and a `services/fonts/` directory that does not exist in
   the repository; the Docker image installs DejaVu, which is not in the
   list. Headings and the title always use Helvetica-Bold.

These affect how a Hindi FIR prints. They do not affect the stored FIR text,
which is what ASR and extraction evaluation should be measured against.

---

## 8. Scenario-design requirements

This is a specification of what recordings must contain to exercise the
existing implementation. It contains no scripts. All content remains
fictional and follows `annotation_guidelines.md` section 7, including the
placeholder phone number form.

### 8.1 Facts needed for each field that speech can populate

| FIR field | What the statement must contain | Surface form the current extraction recognises |
|---|---|---|
| 5. Name of complainant | The narrator's full name | English: after "my name is" / "I am", or with a title. Hindi: `मेरा नाम … है`. Other phrasings depend on the English BERT model |
| 6. Address | The narrator's own address | "House No. N", "Sector N", `मकान नंबर N`, `सेक्टर N`; in English, a capitalised place after near/at/in/from |
| 7. Contact number | One ten-digit placeholder number | A continuous 10-digit run, or 5+5, in the transcript. It must be the first such number spoken |
| 2(a). Date of occurrence | A calendar date | Day number with month name, or numeric `d/m/y`. Relative days and dates in words are not recognised |
| 2(b). Time of occurrence | A clock time | `h:mm`, `h AM/PM`, or part of day plus `N बजे` |
| 8(b). Place of occurrence | Named place of the incident | Same patterns as the address |
| 10. Narrative | What happened, in sequence | Any speech; reproduced verbatim |

Whether a date, time or number arrives as digits depends on the ASR engine's
formatting. Reference transcripts write numbers as words (annotation
guidelines, section 5), so **extraction run on a reference transcript will
find fewer dates, times and phone numbers than extraction run on ASR output
that formats digits.** This must be allowed for when separating ASR errors
from extraction errors (`benchmark_normalization.md`, section 4.4).

### 8.2 Facts for fields the officer must complete from the statement

Items 9, 11 and 12 are never filled automatically. A recording tests them
only by putting the facts into the narrative, where the officer would read
them. For a "sufficiently complete" draft the corpus should contain
statements that give:

- accused: name if known, or a description (build, clothing, vehicle,
  direction of escape), or an explicit statement that the person is unknown;
- property: each item, an identifying description, and a value;
- witnesses: name and how they can be identified, or an explicit statement
  that nobody saw it.

Scoring for these is transcript accuracy on those words (entity recall in
the benchmark policy), not FIR field accuracy.

### 8.3 Details that should be explicitly unknown in selected scenarios

Each of these has a defined expected outcome in the current implementation:

| Unknown detail | Expected result |
|---|---|
| Accused not seen or not known | Item 9 marker; narrative carries "did not see who" |
| No witness | Item 12 marker |
| Exact time not known ("sometime in the evening") | 2(b) `[Not found in complaint]` |
| Date given only relatively | 2(a) `[Not found in complaint]` |
| Narrator gives no phone number | Item 7 `[Not found in complaint]` |
| Narrator gives no name | Item 5 `[Not found in complaint]`, or other people's names offered as candidates |
| Place known only vaguely | 8(b) missing marker or partial candidates |
| Value of property not known | No effect on any field; narrative only |

### 8.4 Distinguishing complainant, victim, accused and witness

The implementation cannot make these distinctions, so the corpus should
measure how the lack of them shows up. Across the scenario set include:

- narrator is the victim, with no other person named;
- narrator is the victim and names an accused;
- narrator reports on behalf of a different victim (for example a family
  member), naming both;
- narrator is a witness, not the victim (already present as SCN-08);
- a statement naming three or more people in different roles.

In every multi-person case the expected current output is all names listed
as complainant candidates. Recording that is the point of the test.

### 8.5 Date, time and location variations

- A date as day number plus month name; a date with the year; a date as an
  ordinal; a date given only as a weekday; a purely relative date.
- Two different times in one statement (occurrence and discovery).
- An occurrence spanning a night or two dates.
- A statement in which the date of reporting is said aloud and differs from
  the date of occurrence. Both will be offered as occurrence dates.
- The narrator's address and the place of occurrence both stated and
  different. Both will appear under items 6 and 8(b).
- Places with a recognised suffix (Market, Nagar, Colony, Sector, Road,
  Street, Station) and places without one.
- In Hindi, place names that are not in the fixed word list, which is the
  normal case for invented names.

The existing scenario bank already varies date presentation (its section 4).
What it does not yet vary systematically is address versus place of
occurrence, and reporting date versus occurrence date.

### 8.6 Property and financial values

- A single item with a value; several items with separate values; a total.
- Amounts in different spoken forms (the bank already notes "forty-five
  hundred", "साढ़े चार हज़ार").
- Identifying details: colour, make, a serial-like detail that is invented.
- At least one scenario with no property at all, so that item 11's marker is
  the correct final state.

### 8.7 Evidence and witnesses

There is no evidence field. Statements can mention supporting material (a
receipt, a photograph, CCTV at a shop, a message received) so that transcript
accuracy on those words is measured. Witness mentions should range from a
named witness to "a shopkeeper nearby" to none.

### 8.8 Delayed reporting

There is no field for delay or its explanation. To cover it, selected
statements should state how long after the event the report is being made
and why. The expected effect is only in the narrative, plus an extra date
candidate under 2(a) if the reporting date is spoken.

### 8.9 Self-corrections and repeated information

- A corrected date, time or amount ("on the fourth, no, the fifth"). Both
  values remain in the verbatim narrative, and both can appear as candidates.
- A name or place repeated several times. Extraction removes exact
  duplicates; a differently transcribed repetition appears as a second
  candidate, which is a visible ASR effect worth measuring.
- A phone number said twice, or said and then corrected. Only the first
  10-digit run is used.

### 8.10 Missing information and ambiguous statements

- A phone number that belongs to someone other than the narrator (for
  example a caller in a fraud scenario). The current implementation would
  print it under the complainant's `CONTACT NUMBER` as a candidate.
- A person referred to only by relationship or role ("my neighbour", "the
  driver"). Nothing is extracted.
- A place referred to only relatively ("near my office").
- A capitalised word after "in" or "from" that is not a place (a month or a
  weekday). By code reading the English location pattern would accept it.
- A statement that contains the words "incident", "property", "witness",
  "details", `घटना` or `पुलिस`, to expose the PDF heading behaviour in 7.3.

### 8.11 Language requirements

| Language | Application support | Requirement for recordings |
|---|---|---|
| Hindi | Language `hi`; Hindi template; narrow Hindi regex; English model largely ineffective on Devanagari | Conversational Hindi. Include the name-introducing phrase in some recordings and omit it in others |
| English | Language `en`; English template; model plus regex | Conversational Indian English. Same variation in how the name is introduced |
| Hinglish | Not a language in the application. Detection files it as `hi` or `en`, which also selects the template | Natural mixing. Record which language the application assigns, as an outcome |

The in-app recording guide (`Upload.jsx`) tells informants to state eight
points one at a time, with example sentences: full name, address, date and
time, location, accused, witnesses, description, police station. That is
close to read speech. The ASR corpus specification requires unscripted
narration. Scenario prompts should keep to the corpus rule and must not hand
speakers the guide's example sentences; the eight points are useful only as
a list of content to cover.

A spoken police station name has no dedicated handling. At most it would be
picked up as a location candidate.

---

## 9. Legal and human-verification boundaries

| Topic | How the implementation handles it |
|---|---|
| Unknown accused | Item 9 always prints the "officer to record from statement" marker. The system never writes "unknown persons" or any name there |
| Missing information | Four distinct markers (section 3). Nothing is invented; tests enforce this |
| Legal sections | None are generated, inferred or suggested. The only legal text is the configurable line under the title, which prints a marker when unset. No offence classification appears in generated text |
| Police-entered information | No dedicated inputs in the UI. The officer types into the FIR text. Three API parameters exist but are unused by the UI |
| Officer verification | A status change to REVIEWED with a typed name. The draft carries a banner saying verification is required |
| Approval | A status change to APPROVED with a typed name; locks further edits of the FIR text |
| Registration | Not implemented |
| PDF | Produced from the current text at any status |

### Mismatches with the requirement that only authorized police personnel approve and officially register an FIR

1. **No authentication or authorization exists.** No login, token, session,
   user table or role check appears in the backend or frontend. Every
   endpoint, including status changes, is open to any caller.
2. **The officer's identity is an unverified string.** The server accepts a
   status change with no name at all; only the browser asks for one.
3. **Approval has no preconditions.** A draft with every marker unresolved,
   or with the DRAFT banner intact, can be approved.
4. **Approval is not registration.** No FIR number, registration date,
   registering officer or station is recorded as data. The approver's name
   is not printed on the document.
5. **The approved state can be undone through the generate route.**
   `POST /api/fir/generate/{case_id}` overwrites the draft and resets the
   status to DRAFT without checking for APPROVED (`routes/fir.py` lines
   91-115). Only the separate `regenerate` route makes that check. Entity
   and transcript updates are likewise not blocked after approval.
6. **A PDF titled "First Information Report" can be exported before any
   review**, and the draft banner is ordinary editable text that can be
   deleted.
7. **There is no record of what was changed.** Edits overwrite the text; the
   system-generated draft is not retained for comparison.

No legal conclusion should be drawn from fictional scenarios, and none is
drawn by the current code. That property should be preserved in any later
work.

---

## 10. Recommendations for designing the ASR recording corpus

These concern corpus design only. No application change is proposed here.

1. **Treat item 10 as the primary target.** The verbatim narrative is the
   one place where everything the informant says reaches the FIR. Word and
   character error rate on the full statement, and entity recall on names,
   places, dates, times, amounts, phone numbers and objects, are the
   measures that correspond to FIR quality in the current system.
2. **Treat the seven speech-populated fields as a secondary target**, and
   define for each recording, in advance, the expected content of each: the
   exact candidates, or the missing marker. That gives a field-level
   expectation that can be checked without inventing a new format.
3. **Record expected markers as correct outcomes.** For items 9, 11 and 12,
   and for all officer-entered fields, the correct system output is the
   marker. A scenario "passes" when the facts needed by the officer are
   intact in the narrative.
4. **Add role variety to the scenario bank.** Seven of the eight existing
   scenarios have the narrator as victim or owner. Add coverage for a
   narrator reporting on behalf of someone else and for statements naming an
   accused and a witness, so that the candidate-list behaviour is observed.
5. **Add the two variations the bank lacks:** narrator's address distinct
   from place of occurrence, and a stated reporting delay.
6. **Vary how the narrator introduces their name.** Half with an explicit
   "my name is" form, half without, so that regex-dependent and
   model-dependent extraction are both exercised in each language.
7. **Keep unscripted narration.** Do not adopt the in-app recording guide's
   example sentences as prompts.
8. **Plan for the digits-versus-words difference** between reference
   transcripts and ASR output when interpreting extraction results.
9. **State Hinglish handling explicitly in results.** For each Hinglish
   recording, report which language and template the application chose.
10. **Keep everything fictional and placeholder-based**, as already required.
    Note that the phone placeholder form (ten digits beginning `000`) is
    compatible with the application's phone pattern.
11. **Do not attach legal sections or offence labels to scenarios** beyond
    the existing neutral `scenario` manifest values.
12. **Keep the pilot recordings separate.** `CS-HI-001` and `CS-HI-002` are
    one pilot speaker's recordings of SCN-01 and SCN-02 and predate this
    audit; they do not cover the role, address and delay variations above.

### Open questions for the project owner

- Is there an external FIR proforma the template was meant to follow? None
  is in the repository, so the template is the only reference.
- Is the benchmark meant to evaluate the current extraction, or only ASR
  output quality with extraction as context? Recommendations 1 to 3 assume
  both, with the narrative first.
- Should the access-control gaps in section 9 be raised as a separate work
  item? They are outside ASR corpus design but bear on the stated
  requirement about authorized personnel.
