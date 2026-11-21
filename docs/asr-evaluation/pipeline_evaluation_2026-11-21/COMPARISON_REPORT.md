# CaseSync pipeline evaluation: after the extraction fixes (2026-11-21)

The same three synthetic recordings were rerun through the real pipeline after
the fixes to extraction and FIR field mapping. The baseline is in
`BASELINE_REPORT.md` and `baseline/`; the new outputs are in `after_fixes/`
(same file layout).

## Setup

Identical to the baseline:

- the same driver (`run_pipeline.py`), the real FastAPI app and Deepgram
  `nova-2` with language detection;
- a fresh scratch SQLite database built with `alembic upgrade head` on the
  scratch file only; the persistent database was not opened;
- the originals' SHA-256 unchanged.

**ASR variation between runs.** The CS-HI-003 and CS-HI-004 transcripts are
byte-identical to the baseline. CS-HI-005 differs by one comma ("बजे," → "बजे").
No extracted value depends on it. All differences below therefore come from
the code changes, not from the ASR.

## What changed in the code

- `backend/services/complaint_values.py` (new): reads Hindi number words,
  Latin/Devanagari month names, dates, times, relative dates and amounts;
  assigns place roles from context.
- `backend/services/ner_service.py`:
  - fixed the time fragment, the bare "Sector" and the bare generic Hindi
    place words;
  - added named Hindi places;
  - merges overlapping places;
  - records the reading, review reason and role in `raw_entities`.
- `backend/services/fir_service.py`:
  - address and place of occurrence are filled by role;
  - date/time values carry their reading or review reason;
  - new marker for "places mentioned, none identified for this field".

There is no schema change and no migration. New information lives in the
existing `raw_entities` JSON.

## Before and after

### CS-HI-003: Hinglish, online payment fraud

| Item | Baseline | After fixes |
|---|---|---|
| Complainant name | नेहा वर्मा | नेहा वर्मा (unchanged) |
| Locations | नोएडा; sector 62 | नोएडा sector 62 (merged), role: residence |
| Dates | none | अठारह November दो हज़ार छब्बीस → 2026-11-18 |
| Amounts (`raw_entities`) | none | 25,999; 15,000; 3,900 |
| FIR 2(a) Date | `[शिकायत में नहीं मिला]` (wrong) | candidate with `[पढ़ा गया: 18 नवंबर 2026]` |
| FIR 2(b) Time | missing | missing (correct: no time is stated) |
| FIR 6 Address | नोएडा; sector 62 | नोएडा sector 62 (unconfirmed) |
| FIR 8(b) Place | नोएडा; sector 62 (copied from address) | "places mentioned, none identified for this field" |

### CS-HI-004: English, physical assault

| Item | Baseline | After fixes |
|---|---|---|
| Complainant name | Arjun Mehta | Arjun Mehta (unchanged) |
| Locations | Sector 15; **Sector**; Sector 15, Noida; Noida | Sector 15, Noida, role: residence |
| Dates/times | 11/19/2026; 08:15PM; **15PM** | 11/19/2026 → 2026-11-19; 08:15PM → 20:15 |
| FIR 2(a) Date | 11/19/2026 | 11/19/2026 `[read as 19 November 2026]` |
| FIR 2(b) Time | 08:15PM; **15PM** | 08:15PM |
| FIR 6 Address | four variants including "Sector" | Sector 15, Noida (unconfirmed) |
| FIR 8(b) Place | four variants (copied from address) | "places mentioned, none identified for this field" |

### CS-HI-005: Hindi, mobile snatching

| Item | Baseline | After fixes |
|---|---|---|
| Complainant name | रोहित शर्मा | रोहित शर्मा (unchanged) |
| Locations | गाजियाबाद | गाजियाबाद के इंदिरापुरम (residence); अभय खंड market (place of occurrence) |
| Dates/times | none | कल (relative, flagged); बीस November दो हज़ार छब्बीस → 2026-11-20; शाम करीब साढ़े सात बजे → 19:30 |
| Amounts (`raw_entities`) | none | 60,000 (marked approximate: "लगभग") |
| FIR 2(a) Date | `[शिकायत में नहीं मिला]` (wrong) | कल `[सापेक्ष तिथि - परिवर्तित नहीं; …]`; बीस November … `[पढ़ा गया: 20 नवंबर 2026]` |
| FIR 2(b) Time | `[शिकायत में नहीं मिला]` (wrong) | शाम करीब साढ़े सात बजे `[पढ़ा गया: 19:30]` |
| FIR 6 Address | गाजियाबाद | गाजियाबाद के इंदिरापुरम (unconfirmed) |
| FIR 8(b) Place | गाजियाबाद (the residence city) | अभय खंड market (unconfirmed) |

### Common to all three

- Every value is still a verbatim span of the transcript, shown as unconfirmed
  (`[Unresolved - officer to confirm]`). Nothing was fabricated.
- The drafts are in DRAFT status, and their provenance is current.
- Approving from DRAFT is still refused (400).
- Timings: upload + ASR 2.6–3.5 s; extraction 0.1–0.2 s (2.6 s on the first
  call, which loads the model); draft generation under 10 ms.

## Summary

| Measure (3 recordings) | Baseline | After |
|---|---|---|
| Stated incident dates extracted | 1 of 3 | 3 of 3 |
| Stated incident times extracted | 1 of 2 | 2 of 2 |
| Spurious date/time values | 1 ("15PM") | 0 |
| Bare or redundant location values (CS-HI-004: Sector; Sector 15; Noida) | 3 | 0 |
| Address split into fragments (CS-HI-003: नोएडा; sector 62) | 1 | 0 |
| Residences with the correct role | 0 of 3 | 3 of 3 |
| Named places of occurrence identified | 0 of 1 | 1 of 1 |
| Location copied into both address and place | 3 of 3 | 0 of 3 |
| Wrong "not found" markers for dates/times | 3 | 0 |
| Stated amounts extracted (`raw_entities`) | 0 of 4 | 4 of 4 |
| Fabricated values | 0 | 0 |

## Regressions

None observed. The existing backend test suite still passes, apart from the D4
PDF tests that cannot import their dev dependencies in this environment
(unchanged by this work).

## Remaining issues

1. **Places described by common nouns are not extracted.** For example, "near
   the entrance of my residential society" (CS-HI-004). Item 8(b) now
   correctly says no place was identified, rather than repeating the address.
   CS-HI-003 is an online fraud, so it has no physical place.
2. **"करनावनी" (where the accused fled, CS-HI-005) is not extracted.** It is
   also a suspected ASR error.
3. **Suspected ASR errors are still unverified against the audio.** For
   CS-HI-003, the amounts make the inconsistency visible: 25,999 + 15,000 =
   40,999 against a stated total of 3,900. *Update:* an amount consistency
   check was added after this rerun (`check_amount_totals`). It reports this
   case as an `amount_total_mismatch` review warning in `raw_entities`
   (sum 40,999, stated total 3,900, discrepancy −37,099). It was verified on
   the saved transcript, not by a new ASR run. The values are left as stated.
4. **English NER word-piece fragmentation is unchanged** ("A" + "rjun Mehta",
   "No" + "ida"). The regex rules still cover these names.
5. **Accused, property and witness details are still left to the officer.**
   This is by design. Amounts are not copied into item 11.
6. **Not supported:** romanized Hindi number words ("pandrah hazaar"), English
   number words ("fifteen thousand rupees") and dates written as words in
   English.
7. **Documentation not updated.** `docs/architecture/iif_i_field_specification.md`
   and the protected `fir_scenario_design_audit.md` (which says a relative date
   gives 2(a) "not found") do not yet describe the new marker or the flagged
   relative dates. The protected file was not modified.
