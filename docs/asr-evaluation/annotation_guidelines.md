# Annotation Guidelines: Reference Transcripts and Entities

Version 1.0

These guidelines are for the people who write and check the ground-truth
transcripts for the CaseSync ASR evaluation corpus. Copy this file into the
dataset at `annotations/annotation_guidelines.md` so the exact version used
stays with the data.

## 1. The one rule

**Write down exactly what the speaker said, in the script conventions below.**
The transcript is a record of speech, not a cleaned-up statement. Do not
correct grammar, do not make it formal, and do not turn it into FIR language.

Work only from the audio. **Never look at, start from, or compare with the
output of Deepgram, Whisper or any other speech recognition system.**

## 2. Process

1. **First annotator** listens to the standardized WAV and types a verbatim
   transcript. Status becomes `transcribed`.
2. **Second annotator** independently listens to the full audio while reading
   the transcript, and records every disagreement. They do not silently edit
   the file. Status becomes `reviewed`.
3. **Adjudication.** The two annotators (or a third person) listen again to
   each disputed passage and agree on the final text. The decision is written
   to `annotations/adjudication/<recording_id>.adjudication.md`. If there were
   no disagreements, the record says so. Status becomes `adjudicated`.
4. **Entities** are annotated on the final text (section 6) and checked by the
   second annotator.
5. **Freeze.** Checksums are generated and status becomes `frozen`. After
   this, the files do not change.

The first and second annotator must be different people, and both must be
fluent in the language of the recording.

### Consent and handling of the audio

- Work only on recordings whose manifest `consent_status` is `granted_local`
  or `granted_local_and_external`. If it is `pending` or `withdrawn`, stop and
  tell the dataset owner.
- Speakers consented to transcription by project annotators and to storage on
  project-controlled storage. Keep the audio and transcripts in the dataset
  directory. Do not copy them to personal devices, cloud drives, email or
  chat.
- **Do not upload audio or transcripts to any online service**, including
  transcription, translation, spell-checking or AI tools. That is external
  processing, which needs the speaker's explicit authorization for that
  specific recording and a named provider, and it would also break the rule
  that references are made without ASR.
- If a speaker withdraws, the dataset owner deletes their recordings and
  everything derived from them. Delete any working copies you hold when asked.

The full consent requirements (recording, transcription, benchmarking, local
storage, external processing, retention, withdrawal and deletion) are in
`dataset_specification.md`, section 8.

## 3. Script conventions

| Recording language | How to write it |
|---|---|
| Hindi | Devanagari |
| English | Latin |
| Hinglish | Hindi words in Devanagari, English words in Latin, in the order spoken |

Canonical Hinglish example:

> मैंने अपना phone कल market में खो दिया था।

Rules for mixed speech (they apply to all three languages, since Hindi
recordings often contain a few English words and vice versa):

- **Never translate.** If the speaker said "phone", write `phone`, not
  `फ़ोन` and not `दूरभाष`. If they said "कल", write `कल`, not `yesterday`.
- **A word is written in the script of the language it belongs to**, however
  it was pronounced. An English word in a Hindi sentence is written in Latin
  with normal English spelling: `मेरा wallet चोरी हो गया`.
- **Long-established loanwords** that Hindi dictionaries list as Hindi words
  are written in Devanagari: `स्टेशन`, `पुलिस`, `डॉक्टर`, `बस`. When unsure,
  write the word in Latin and note the decision in the adjudication record, so
  the same word is treated the same way in every transcript.
- **English word with a Hindi ending:** keep the English stem in Latin and
  attach the Hindi ending in Devanagari with no space: `phoneों`,
  `documentों`. These are rare; list each one in the adjudication record.
- **Proper names** follow the language of the surrounding phrase: Devanagari
  in a Hindi stretch, Latin in an English stretch. Use the spelling given in
  the scenario prompt.
- **Abbreviations spoken as letters** are written as capital letters without
  dots or spaces: `ATM`, `FIR`, `OTP`, `SIM`.
- Do not write Hindi in Latin letters (no "maine apna phone kho diya").

## 4. What to preserve

| Spoken | Write |
|---|---|
| Meaningful repetitions ("मैं मैं वहाँ गया") | Both words |
| Self-corrections ("on Monday, no, Tuesday") | Everything said, including the abandoned part |
| Fillers that are words ("मतलब", "actually", "you know") | As spoken |
| Hesitation sounds ("um", "uh", "अं", "अम्") | Use only these four spellings |
| Incomplete word that is clearly identifiable | The part that was said, e.g. `mark` for a cut-off "market" |
| Dialect or non-standard forms | As spoken, not standardized |

Do not write anything that was not spoken: no `[noise]`, `[laughs]`,
`(pause)`, speaker labels, timestamps or comments. If a second voice is
audible in the background, it is not transcribed.

If a word cannot be made out after both annotators have listened several
times, the recording cannot have a reliable reference. Flag it to the dataset
owner so it can be re-recorded. Do not guess, and do not insert a
placeholder.

## 5. Numbers, punctuation and formatting

- **Numbers are written as the words that were spoken**, in the script of the
  language they were spoken in. No digits.
  - "पाँच हज़ार रुपये", not `5000 रुपये` or `₹5000`.
  - "nine eight seven six", not `9876`.
  - "twenty fourteen" stays `twenty fourteen`; "two thousand fourteen" stays
    `two thousand fourteen`.
- **No symbols** for spoken words: write `रुपये`, `percent`, `at`, not `₹`,
  `%`, `@`.
- **Punctuation** is light and for readability only: sentence-final `।` for
  Hindi stretches, `.` and `?` for English stretches, and commas where
  natural. Punctuation is removed before scoring, so annotators should not
  spend time debating it.
- **Capitalization** in Latin text follows normal English usage. It is ignored
  in scoring.
- **Devanagari spelling.** Use standard modern spelling. Write the nukta when
  the standard spelling has one (`ज़`, `फ़`, `ड़`, `ढ़`), and use चंद्रबिंदु
  where standard (`वहाँ`, `पाँच`). Be consistent; variants are handled by a
  supplementary metric, but consistent references make the primary metric
  fairer.
- **Invisible characters.** Do not insert zero-width joiners or non-joiners
  (U+200D, U+200C) or other invisible characters unless the standard spelling
  of the word needs one. Primary scoring keeps these characters, so a stray
  one counts as a difference. The validator lists any it finds, by code point,
  so each can be confirmed or removed before the freeze.
- **File format.** One line of text per recording, single spaces between
  words, no leading or trailing spaces, saved as UTF-8. Use a plain-text
  editor, not a word processor (word processors insert smart quotes and
  hidden characters).

## 6. Entity annotation

For each recording, create `references/entities/<recording_id>.entities.json`
after the transcript text is final. Mark every mention of the categories
below. If the same entity is mentioned three times, annotate all three.

| Category | Annotate | `normalized_value` |
|---|---|---|
| `PERSON` | Names of people, without titles or kinship words | Name in Latin letters as given in the prompt |
| `LOCATION` | Named places, addresses, landmarks | `null`, or the prompt's spelling |
| `DATE` | Calendar dates and relative days ("कल", "last Monday") | ISO `YYYY-MM-DD` if the prompt fixes the date, else `null` |
| `TIME` | Clock times and times of day | 24-hour `HH:MM` if exact, else `null` |
| `PHONE_NUMBER` | Phone numbers, however spoken | Digits only, in the placeholder form of section 7, e.g. `0001234567` |
| `AMOUNT` | Sums of money, with the currency word | Number and ISO currency, e.g. `5000 INR` |
| `VEHICLE` | Vehicle descriptions and registration numbers | Registration without spaces if one is spoken, else `null` |
| `OBJECT` | Items central to the incident (phone, wallet, documents) | `null` |
| `INCIDENT` | The shortest phrase naming what happened ("चोरी हो गया", "was snatched") | One of the eight scenario values |

Rules:

- `exact_text` is copied from the transcript character for character.
- `start_offset` and `end_offset` count **Unicode code points** from 0 in the
  transcript text (without the final newline). The end offset is exclusive.
  In Python: `transcript[start_offset:end_offset] == exact_text`. Do not count
  by hand; compute offsets with a script or the annotation tool, then run the
  validator.
- Spans start and end on word boundaries and do not include surrounding
  spaces or punctuation.
- Spans may overlap when one entity contains another (an `INCIDENT` phrase
  containing an `OBJECT`).
- `entity_id` is `<recording_id>-E001`, `-E002`, … in order of appearance.
- `transcript_sha256` is the SHA-256 of the transcript file
  (`shasum -a 256 references/transcripts/CS-HI-001.txt`).
- Use `annotation_notes` for anything a later reader needs: an unusual
  pronunciation, a self-corrected value ("speaker first said Monday; this is
  the corrected value"), or why a span boundary was chosen.

## 7. Fictional data only

Scenario prompts, transcripts and annotations must contain no real personal
identifiers.

- **Names:** invented full names. Do not use the speaker's own name, or the
  name of anyone they know or of a public figure.
- **Phone numbers:** use only the non-dialable placeholder form: **ten digits
  beginning with `000`**, followed by any seven digits, for example
  `0001234567` (spoken "zero zero zero one two three four five six seven", or
  "शून्य शून्य शून्य एक दो तीन चार पाँच छह सात").
  - Indian mobile numbers are ten digits beginning with 6, 7, 8 or 9. Never
    use a number of that shape, with or without `+91` or a leading `0`: any
    such number may belong to a real person.
  - Ten digits beginning with 1 to 5 are not safe either, because area code
    plus subscriber number can form a real landline number.
  - A number beginning `000` cannot be dialled as a domestic number (`0` is
    the trunk prefix and must be followed by an area code or mobile number)
    or as an international one (`00` must be followed by a country code, and
    no country code begins with `0`).
  - Do not invent "realistic" numbers, do not use your own or anyone else's
    number with digits changed, and do not copy numbers from examples online.
  - The scenario prompt supplies the placeholder number; speakers read out
    that number and no other.
  - The validator warns when a `PHONE_NUMBER` value is not in this form
    (`ENTITY_PHONE_NOT_PLACEHOLDER`) and warns more strongly when it has the
    shape of a mobile number (`ENTITY_PHONE_PLAUSIBLE`). Either warning must
    be resolved before the freeze; the validator cannot tell a real number
    from an invented one.
- **Locations:** invented street and locality names. Real city names may be
  used for realism only when no address detail is attached.
- **Vehicle registrations, account, card, Aadhaar and PAN numbers:** invented,
  and deliberately not in a valid real format (for example, a state code that
  does not exist).

If a speaker accidentally says something real (their own name, a real
number), the recording is discarded and re-recorded. It is not bleeped,
edited or kept.
