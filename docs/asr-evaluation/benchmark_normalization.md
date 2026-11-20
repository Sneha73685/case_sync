# Benchmark Text Normalization and Metrics Policy

Policy ID: `casesync-asr-norm`
Version: **1.0**

This policy defines how reference transcripts and ASR output are normalized
before scoring, and which metrics are reported. Every benchmark result records
the policy version it was computed with. Any change to the rules below
requires a new version number, and results computed under different versions
are not compared.

This is a policy document. The scoring code is part of the later benchmark
milestone and must implement these rules exactly, whatever the defaults of the
scoring library it uses.

## 1. Principles

- The same normalization is applied to the reference and to every engine's
  output.
- **Raw output is always preserved.** Each engine's output is stored exactly
  as generated, before any normalization. Normalized text is derived, never
  stored in place of the raw text.
- Primary scoring keeps language and script as they are. Hindi written by an
  engine in Latin letters is *not* converted to Devanagari for the primary
  metric, and is stored as generated.
- Nothing is translated, and no spoken word is removed.
- Primary and supplementary results are reported in separate tables and are
  never merged into one number.

## 2. Primary normalization (v1.0)

Applied in this order:

| Step | Rule |
|---|---|
| P1 | Convert to Unicode **NFC**. |
| P2 | **Lowercase** Latin text (Unicode `lower()`; Devanagari has no case). |
| P3 | Map **Devanagari digits** ० to ९ (U+0966 to U+096F) to ASCII 0 to 9. |
| P4 | Delete apostrophes (U+0027, U+2019) so that `don't` becomes `dont`. |
| P5 | Delete a comma (U+002C) between two digits (`5,000` becomes `5000`). Keep a period (U+002E) between two digits (`3.5` stays `3.5`). |
| P6 | **Remove punctuation**: replace every remaining character whose Unicode general category is punctuation (`Pc`, `Pd`, `Ps`, `Pe`, `Pi`, `Pf`, `Po`) or symbol (`Sm`, `Sc`, `Sk`, `So`) with a space. This includes the danda `।` (U+0964) and double danda `॥` (U+0965). |
| P7 | **Collapse whitespace**: any run of characters with the Unicode `White_Space` property becomes one U+0020 space; strip the ends. |

No other character is removed or changed. In particular, **Unicode format
characters (general category `Cf`) are preserved in primary scoring**,
including:

| Code point | Name |
|---|---|
| U+200C | ZERO WIDTH NON-JOINER (ZWNJ) |
| U+200D | ZERO WIDTH JOINER (ZWJ) |
| U+200B | ZERO WIDTH SPACE |
| U+2060 | WORD JOINER |
| U+FEFF | ZERO WIDTH NO-BREAK SPACE |

ZWJ and ZWNJ select between conjunct forms in Devanagari, so they are part of
how a word is written and are scored as written. None of these characters is
whitespace: a zero-width space does not separate words and is not collapsed by
P7. The effect of format characters on the scores is measured separately by
the supplementary metric in section 4.3, and the dataset validator reports
(without removing) any format character found in a reference transcript.

What primary normalization deliberately does **not** do:

- No transliteration and no script conversion.
- No translation.
- No removal of fillers, repetitions or self-corrections.
- **No number conversion.** Number words stay as words and digits stay as
  digits (apart from P3). If the reference says `पाँच हज़ार` and an engine
  writes `5000`, the primary metric counts that as an error. The effect is
  measured separately by entity-value equivalence (section 4.4).
- No spelling-variant merging (nukta, chandrabindu). See section 4.2.
- No removal of ZWJ, ZWNJ or any other format character. See section 4.3.

Devanagari vowel signs, the virama, the nukta, anusvara and chandrabindu are
combining marks (Unicode `M*`), not punctuation, and are never removed by P6.

Steps P4 and P5 refine "remove punctuation" for two cases where replacing the
mark with a space would split one spoken word or number into two tokens.

## 3. Primary metrics

Computed on primary-normalized text.

- **WER** (word error rate): tokens are the space-separated units after
  normalization. WER = (substitutions + deletions + insertions) / reference
  word count.
- **CER** (character error rate): the units are Unicode code points of the
  normalized string, including the single spaces between words. A Devanagari
  vowel sign counts as one character.
- **Aggregation.** For each engine, model and language, report the
  corpus-level rate (total errors divided by total reference units) and the
  per-recording rates. Do not average per-recording percentages to get the
  corpus figure.
- **Breakdowns.** By language (`hi`, `en`, `hg`) and by noise condition.
  A single all-language figure may be shown but is not used for the decision
  on its own.
- **Empty or failed output** counts as all reference words deleted (100%
  deletion for that recording) and is also listed in the failure log.

## 4. Supplementary metrics

Each is reported separately, labeled as supplementary, alongside the primary
figure it relates to.

### 4.1 Transliteration-normalized WER and CER

Purpose: measure how much of the primary error is a script choice rather than
a recognition error (for example, an engine writing Hindi in Latin letters, or
writing the English word `phone` as `फ़ोन`).

Method: after primary normalization, convert Devanagari text in both the
reference and the output to Latin with one fixed transliteration scheme, then
compute WER and CER. The scheme, the library and its version are recorded with
the results. Romanization of Hindi is not standardized, so engine-produced
Romanized Hindi may still not match; this metric is an indicator, not a
replacement for raw-script scoring.

### 4.2 Orthographic-variant normalization

Purpose: avoid counting accepted spelling variants as errors.

Applied after primary normalization, to both sides:

- **Nukta:** remove U+093C, so `ज़` and `ज` compare equal. (Under NFC the
  precomposed nukta letters U+0958 to U+095F are already base letter plus
  U+093C.)
- **Chandrabindu:** replace U+0901 with anusvara U+0902, so `वहाँ` and `वहां`
  compare equal.

Other variation (nasal consonant versus anusvara, alternative vowel spellings)
is out of scope for v1.0.

### 4.3 Format-character normalization

Purpose: measure how much of the primary error comes from invisible Unicode
format characters, which engines and keyboards insert inconsistently.

Applied after primary normalization, to both sides. Exactly these five code
points are deleted (not replaced by a space), and no others:

| Code point | Name |
|---|---|
| U+200B | ZERO WIDTH SPACE |
| U+200C | ZERO WIDTH NON-JOINER |
| U+200D | ZERO WIDTH JOINER |
| U+2060 | WORD JOINER |
| U+FEFF | ZERO WIDTH NO-BREAK SPACE |

Report WER and CER under this normalization next to the primary figures, and
report how many of these characters occurred in each engine's raw output. This
metric is evaluated on its own: it is not combined with 4.1 or 4.2 unless a
table says so explicitly, and it never replaces the primary figures.

### 4.4 Entity-value equivalence

Purpose: measure whether the facts CaseSync needs survive transcription,
independently of spelling and number formatting, and separate ASR errors from
downstream extraction errors.

For each annotated reference entity, the entity counts as **recovered** in an
engine's output if either:

- its `exact_text`, primary-normalized, appears in the primary-normalized
  output; or
- it has a `normalized_value` and an equivalent value appears in the output
  under the category's comparison rule:

| Category | Values are equivalent when |
|---|---|
| `PHONE_NUMBER` | The digit sequences match, whether written as digits or as number words |
| `AMOUNT` | The numeric amounts match |
| `DATE`, `TIME` | They denote the same date or time |
| `PERSON`, `LOCATION`, `VEHICLE` | They match after primary, orthographic-variant and transliteration normalization |
| `OBJECT`, `INCIDENT` | Surface match only (`exact_text`) |

Report entity recall per category and per language. The precise matching
procedure for number words is fixed in the benchmark harness and documented
there; if it changes the rules above, this policy's version is increased.

### Separating ASR errors from extraction errors

Run the existing CaseSync entity extraction on (a) the reference transcript
and (b) each engine's raw output, and compare both to the entity annotations:

- Entities missed on the **reference transcript** are extraction errors.
- Entities found on the reference but missed on an engine's output are
  attributable to ASR.

## 5. Reporting requirements

Every results file records:

- policy ID and version (`casesync-asr-norm` 1.0);
- dataset specification version and the SHA-256 of `checksums/SHA256SUMS`;
- engine, model, quantization and decoding settings;
- the raw output for each recording, unmodified;
- primary and supplementary figures in separate sections.

## 6. Change log

| Version | Change |
|---|---|
| 1.0 | Initial policy. Revised during the C3.2 review, before approval and before any result was computed: primary scoring preserves Unicode format characters (the draft removed U+200B, U+200C, U+200D and U+FEFF); their removal is now supplementary metric 4.3. |
