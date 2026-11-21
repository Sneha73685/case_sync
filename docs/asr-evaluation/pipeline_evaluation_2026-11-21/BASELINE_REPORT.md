# CaseSync pipeline evaluation: baseline (2026-11-21)

Functional evaluation of the existing audio-to-FIR pipeline on three synthetic
recordings. This is **not** a formal dataset evaluation: no dataset intake
was run, and the recordings have no annotated reference beyond the scenario
bank (section 6 of `../fictional_scenario_bank.md` defines only the fictional
complainant name and the scenario category for SCN-09 to SCN-11).

## Run metadata

| Item | Value |
|---|---|
| Date | 2026-11-21 |
| Code | branch `phase-3` at `4fe2630`, with the uncommitted working tree of that day |
| Path exercised | `POST /api/upload/audio` → `POST /api/ner/extract/{id}` → `POST /api/fir/generate/{id}` (real FastAPI app via `TestClient`) |
| ASR | Deepgram `nova-2`, `detect_language=true`, `smart_format`, `punctuate`, `mip_opt_out=true` (external service, authorised for these recordings) |
| NER | `dslim/bert-base-NER` from the local Hugging Face cache (`HF_HUB_OFFLINE=1`) plus the regex rules |
| FIR | template generator, no legal reference configured |
| Storage | scratch SQLite database built with `alembic upgrade head` on the scratch file only; scratch upload and PDF directories. The persistent database was not opened |
| Originals | SHA-256 unchanged before and after the run (see `baseline/results.json`) |
| Driver | `run_pipeline.py` (reads no secrets; the Deepgram key is loaded by the application's own settings) |

Recording mapping (from `../dataset_intake.md`, section 13):

| File | Planned ID | Language | Scenario | Fictional complainant |
|---|---|---|---|---|
| `CS-HI-003.m4a` | CS-HG-009 | Hinglish | SCN-09 online payment fraud | Neha Verma |
| `CS-HI-004.m4a` | CS-EN-009 | English | SCN-10 physical assault | Arjun Mehta |
| `CS-HI-005.m4a` | CS-HI-009 | Hindi | SCN-11 mobile snatching | Rohit Sharma |

## Files

`baseline/` holds the raw outputs exactly as produced:

- `CS-HI-00N_transcript.txt`: the ASR transcript (version 1).
- `CS-HI-00N_fir.txt`: the generated FIR draft.
- `results.json`: per recording, the audio metadata, upload response, transcript
  record with ASR metadata, extraction response (including `raw_entities`),
  FIR response, timings and the approval-gate check.

Case IDs in these files belong to the discarded scratch database.

## Results

| | CS-HI-003 (Hinglish) | CS-HI-004 (English) | CS-HI-005 (Hindi) |
|---|---|---|---|
| Audio | 78.27 s, AAC 44.1 kHz mono | 68.52 s, AAC 44.1 kHz mono | 111.36 s, AAC 44.1 kHz mono |
| Detected language / template | hi / Hindi | en / English | hi / Hindi |
| Upload + ASR time | 3.80 s | 3.56 s | 4.23 s |
| Extraction time | 3.05 s (includes model load) | 0.37 s | 0.12 s |
| Complainant name (reference) | नेहा वर्मा ✔ | Arjun Mehta ✔ | रोहित शर्मा ✔ |
| Locations | नोएडा; sector 62 | Sector 15; **Sector**; Sector 15, Noida; Noida | गाजियाबाद only |
| Dates/times | **none** | 11/19/2026; 08:15PM; **15PM** | **none** |
| FIR 2(a)/(b) | "Not found in complaint" (wrong: the date is stated) | 11/19/2026 / 08:15PM; 15PM | "Not found in complaint" (wrong: the date and time are stated) |
| FIR 6 and 8(b) | the same list in both fields | the same list in both fields | Ghaziabad in both fields |
| Approval from DRAFT | refused (400) | refused (400) | refused (400) |

Explicitly stated in the transcripts but not extracted:

- **CS-HI-003:** the date "अठारह November दो हज़ार छब्बीस" (18 November 2026);
  the amounts "चौबीस हज़ार उन्नीस सौ निन्यानवे" and "पंद्रह हज़ार रुपए"; "total
  3900 rupees".
- **CS-HI-004:** the place of occurrence ("near the entrance of my residential
  society"; not a proper name). Also the accused description, the injuries
  and the security-guard witness.
- **CS-HI-005:** the date "बीस November दो हज़ार छब्बीस" and the relative "कल";
  the time "शाम करीब साढ़े सात बजे"; the residence "इंदिरापुरम"; the place of
  occurrence "अभय खंड market"; the amount "60 हज़ार रुपए".

Fabrication: none. Every filled value was a span of the transcript, marked as
unconfirmed.

## Findings

1. **Hindi date/time patterns never matched the ASR output.** Deepgram writes
   Hindi numbers as words and month names in Latin script. The Hindi patterns
   required digits and Devanagari month names.
2. **Time regex fragment.** `\b(\d{1,2}\s*(?:AM|PM))\b` matched "15PM" inside
   "08:15PM".
3. **Bare "Sector".** The preposition pattern stopped before the sector
   number ("in Sector 15" → "Sector").
4. **Overlapping locations were not merged.** "Sector 15", "Sector 15, Noida"
   and "Noida" were all listed.
5. **No location roles.** The same list filled the complainant address and the
   place of occurrence.
6. **Misleading missing markers.** "Not found in complaint" was shown for dates
   and times the statement contains.
7. **English NER fragments.** The model output was split into word pieces
   ("A" + "rjun Mehta", "No" + "ida"). These were correctly not promoted, so
   the model contributed almost nothing. Not addressed in this round.
8. **US date format from ASR.** `smart_format` wrote "11/19/2026" (MM/DD).

Suspected ASR errors. These were judged from the transcript only and have
**not** been checked against the audio:

- **CS-HI-003:** the stated total "3900 rupees" disagrees with the two debits.
  *Correction to the first summary of this run:* the first debit, read
  literally, is "चौबीस हज़ार उन्नीस सौ निन्यानवे" = 24,000 + 1,999 = **25,999**,
  not 24,999. The two debits sum to 40,999.
- **CS-HI-004:** two sentences are cut off ("happened to…", "about…").
- **CS-HI-005:** "Samsung Galaxy S4" priced at about ₹60,000; the place name
  "करनावनी"; "banking आप" (app).

## Review workflow

Approving straight from DRAFT is refused with 400. This is by design: the only
transition from DRAFT is to REVIEWED, and approval also requires the draft
itself to be REVIEWED (`backend/routes/review.py`).
