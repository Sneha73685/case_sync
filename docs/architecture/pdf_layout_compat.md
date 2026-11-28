# PDF layout compatibility hooks (D4)

`backend/services/pdf_layout_compat.py` makes Hindi FIR PDFs lay out and
extract correctly with ReportLab. This page explains why private ReportLab
internals are patched, what is patched, how it fails, and what must happen
before ReportLab or uharfbuzz is upgraded.

**Status:** implemented on `phase-3` (2026-11-21) and validated on the
synthetic corpus (see *Validation*). Implementation completion is **not**
production approval: production use needs a separate review and decision
(see *Before relying on it*). Nothing here is a claim of statutory
compliance or of universal Hindi PDF compatibility.

## Supported configuration

| Item | Requirement |
|---|---|
| Python | 3.11 or later |
| ReportLab | exactly **4.5.0** (`backend/requirements.txt`) |
| uharfbuzz | exactly **0.57.0** |
| Fonts | bundled Mukta Regular and Bold (`backend/services/fonts/`) |
| Paragraph styles | shaping on; long-word splitting on; no hyphenation (`hyphenationLang`, `embeddedHyphenation`), no URI splitting (`uriWasteReduce`), no `wordWrap` (CJK/RTL/LTR), no `endDots`. CaseSync's four text styles are checked before every document |

Any other version makes installation refuse (see *Failure behaviour*).

## Why private internals are patched

ReportLab shapes Devanagari with HarfBuzz, but three private parts of
ReportLab 4.5.0 then lose what shaping produced:

1. **ToUnicode.** Each drawn glyph is written with the first character the
   font maps to it, or with a private-use (PUA) code for a glyph the font does
   not map (conjuncts, reph). Copying text out of a PDF gives PUA characters
   and pre-base vowel signs in visual order.
2. **Re-shaping.** A paragraph split across pages re-enters line breaking with
   already-shaped glyph strings, which are shaped again (crashes with
   `LayoutError`, or `.notdef` boxes / dotted circles).
3. **Long-word splitting.** `paragraph._splitFragWord` cuts a word wider than
   a line character by character, with unshaped widths, into plain strings. It
   can cut inside a HarfBuzz cluster (a pre-base `ि` and its consonant) and it
   discards glyph positions.

ReportLab offers no public setting for any of this, so the functions are
replaced in-process. No installed files are modified.

## What is patched

Exactly three module attributes, installed together at the point where
CaseSync binds its shaping features (`services/pdf_service.py`):

| Attribute | Hook | Role |
|---|---|---|
| `reportlab.platypus.paragraph.shapeFragWord` | A, B, C2 | Wraps CaseSync's `functools.partial(ttfonts.shapeFragWord, features=SHAPING_FEATURES)`. Restores source text before shaping (B), hands HarfBuzz a plain `str`, keeps page/line continuations exactly as shaped (C2), and gives each drawn glyph a private code for (glyph, source text) (A) |
| `reportlab.platypus.paragraph._splitFragWord` | C1 | Cluster-safe long-word splitter |
| `reportlab.pdfbase.ttfonts.makeToUnicodeCMap` | A | Writes the ToUnicode CMap from the private codes |

**Hook A (ToUnicode).** Within a HarfBuzz cluster of *n* glyphs and *m*
characters, the glyphs in drawing order take one character each and the last
takes the rest, so the cluster's codes read back as its exact source text.
A glyph whose share is simply the character the font maps to it keeps that
character. Other glyphs get a code from Supplementary Private Use Area-A
(U+F0000–U+FFFFD), mapped in the CMap to its source text as UTF-16BE
(multi-codepoint where needed), in `bfchar` blocks of at most 100 entries,
destination strings at most 512 bytes. No code maps to a PUA character; no
ActualText is written.

**Hook B (restore).** Before anything is shaped again, the source text is
restored from the codes and passed to HarfBuzz as a plain `str`
(`uharfbuzz.Buffer.add_str` rejects `str` subclasses such as `ShapedStr`).

**Hook C1 (split).** The indivisible unit is a complete HarfBuzz cluster,
measured with its shaped advances. A break is also refused before a combining
mark (Mn/Mc/Me) or ZWJ/ZWNJ and after a virama or ZWJ. Line filling is
ReportLab's greedy algorithm (head piece in the remaining width of the current
line, empty when the word should start on the next line). Pieces are
`ShapedStr` slices, so each glyph keeps the advances and offsets of the
whole-word shaping. Before splitting, the restored source is shaped again and
must reproduce ReportLab's glyph IDs and clusters exactly; afterwards the
pieces must reproduce the word exactly.

**Hook C2 (continuations).** A continuation that ReportLab hands back as
rejoined, still-shaped pieces is wrapped with ReportLab's own
`makeShapedFragWord` and never shaped again. On the corpus every
continuation took this path (no fragment was ever re-shaped).

### Allocation lifecycle (Hook A)

Private codes belong to one document. `PDFService.generate_pdf` runs
`doc.build` inside `pdf_layout_compat.document_context()`:

* the context is created fresh for the document, and every shaping, splitting
  and CMap call of that document uses it (calls outside a context are
  refused);
* codes are registered on the shared Mukta font faces only while the document
  is built, and removed when the context ends, on success and on any
  exception;
* the next document starts again at U+F0000, so documents cannot see each
  other's codes, and nothing grows with the number of documents;
* exhausting the 65,534 codes of one document fails closed (HTTP 422);
* a process-wide lock serialises documents, because the font faces are
  shared. Today the routes call `generate_pdf` synchronously from `async`
  handlers, so documents are already generated one at a time on the event
  loop; the lock keeps this correct if generation moves to worker threads
  (tested with 12 concurrent threads). Contexts cannot be nested.

ReportLab's own glyph-name cache (`TTFont.__addPrivate`, BMP PUA codes for
unmapped glyphs) is unchanged stock behaviour: process-wide but bounded by the
font's glyph count, and its codes are never drawn once Hook A is in place.

## Failure behaviour

There is no fallback to unhooked ReportLab and no switch that bypasses the
hooks.

| Situation | Exception | Result |
|---|---|---|
| Installation guard fails: Python < 3.11, ReportLab/uharfbuzz not the pinned version, any of the 19 pinned source digests or signatures, a required call pattern, the CaseSync binding or its features, HarfBuzz `GlyphFlags`/cluster levels missing, an attribute already replaced | `HookAssumptionError` (nothing patched; atomic) | Import still succeeds. `readiness_problem()` reports the reason code and installed versions in the server log; every PDF request gets the existing **HTTP 503** ("a required font or the text-shaping component is not installed") |
| A patched attribute replaced after installation, or a style enabling an unvalidated setting | detected by `verify_installed()` / `check_paragraph_styles()` before each document | **HTTP 503**, as above |
| A run-time expectation fails (re-shape differs, pieces do not reproduce the word, unknown code, …) | `HookIntegrityError` | Generic **HTTP 500**; the log has the reason code and code location only |
| Text that cannot be laid out safely: one syllable/cluster wider than a line; an inline image or anchor in shaped text; right-to-left or non-ascending clusters (e.g. Hebrew, Arabic); one word in two fonts; a cluster with more glyphs than characters (e.g. a vowel sign with no consonant, which HarfBuzz would draw with a dotted circle); private-use characters, surrogates, noncharacters or the soft hyphen (U+00AD) in the text; more than 65,534 private codes | `LayoutContentError` | **HTTP 422** with a fixed message that never quotes the text; no file is left behind |

**422 vs 503.** 422 means *this text* cannot be printed safely and the officer
can fix it by editing the draft. 503 means *this server* is not in the
validated configuration and no PDF can be produced until it is fixed.

Every exception carries only a stable reason code (`type(exc).reason`; the
message is `D4[<reason>]`). ReportLab's `annotateException` re-creates
exceptions as `type(exc)(text)` with flowable contents appended; the
constructor discards that text, so case content never reaches a log or a
response.

## Before upgrading ReportLab or uharfbuzz

The hooks depend on private ReportLab 4.5.0 behaviour, including one observed
behaviour that is not a documented contract (C2 relies on ReportLab's
processed-frag rejoin path keeping `ShapedStr`). An upgrade will (correctly)
make installation refuse. Before moving either pin:

1. Read the new versions of the 19 internals listed in `PINNED_INTERNALS` and
   the call patterns in `REQUIRED_CALL_PATTERNS`; adapt the hooks if needed.
2. Update the pins in `requirements.txt` and `pdf_layout_compat.py` together.
3. Run the whole backend suite, including `tests/test_pdf_layout_compat.py` and
   `tests/test_pdf_layout_corpus.py`.
4. Run `tests/d4_validation.py` on macOS and in the Docker validation image
   (`backend/Dockerfile.d4-validation`), and compare with the results below.

## Tests and validation tools

* `tests/test_pdf_layout_compat.py` — hooks, guards (every digest and
  signature, versions, binding, flags, styles, inspection errors, atomic
  failure), installation (fresh-process import of `main`, import order,
  idempotence, uninstall/reinstall), document lifecycle (100 sequential
  documents, isolation, failed generation, threads), HTTP 422/500/503 mapping.
* `tests/test_pdf_layout_corpus.py` — the 32-document synthetic corpus
  (`tests/fixtures/d4c_test_inputs.json`, a copy of the D4 research corpus)
  checked from the PDF bytes alone with `tests/d4_pdf_tools.py`: drawn glyphs
  against fresh HarfBuzz shaping (glyph identity by subset-outline matching to
  Mukta, advances, offsets and baselines within 0.02 pt), breaks inside words
  only at cluster boundaries allowed by the Unicode rule, continuations at the
  margin, ToUnicode structure and per-cluster text, pypdf/pdfminer/PDFium
  extraction, pixel identity of ordinary documents with the unhooked renderer,
  and negative controls showing the checker detects broken PDFs.
* `tests/d4_validation.py` — standalone platform run: environment record,
  seven-engine extraction matrix, three-renderer pixel comparison with
  long-word region analysis, performance and allocator growth.

## Validation (2026-11-21)

Synthetic corpus: 32 documents, 252,792 characters. Platforms:

| Platform | Python | Test suite | Notes |
|---|---|---|---|
| macOS 27.2.1, arm64 (isolated venv) | 3.11.15 | 1350 passed, 0 failed | Poppler 26.11.0, MuPDF 1.28.6 (isolated conda prefix), Apple PDFKit |
| Linux, x86_64 (`linux/amd64`, Docker; production image built unchanged + `Dockerfile.d4-validation`) | 3.11.18 | 1350 passed, 0 failed | Debian Poppler 25.03.0, mutool 1.25.1. `reportlab-4.5.0` (pure-Python wheel) and `uharfbuzz-0.57.0` (binary manylinux x86_64 wheel) |
| Linux, aarch64 (`linux/arm64`, Docker) | 3.11.18 | 1350 passed, 0 failed | The production Dockerfile does not build on arm64 for a pre-existing, unrelated reason (`torch==2.2.2+cpu` has no arm64 build); validated on a mirror of it differing only in `torch==2.2.2`. `uharfbuzz-0.57.0` binary manylinux aarch64 wheel |

The repository-configuration tests read `docker-compose.yml`,
`frontend/nginx.conf` and `setup-casesync.bat`, which are outside the backend
image; the Docker runs bind-mount those three files read-only.

Results, identical on every platform unless stated:

* **Generation:** 32/32 with the hooks (unhooked ReportLab: 8/32, the rest
  `LayoutError`). 2,630 split decisions, 1,104 continuations kept without
  re-shaping, 0 fragments re-shaped from restored text.
* **Independent glyph check:** 32/32 documents fully correct; 154,484 glyphs
  identical to fresh HarfBuzz shaping; 137,138 glyph pairs (26,593 with GPOS
  offsets) with 0 advance, offset or baseline errors at 0.02 pt; 684 breaks
  inside words (22 at page boundaries), 0 inside a cluster, 0 violating the
  mark/virama/ZWJ rule, 0 continuations off the margin; 0 dotted circles,
  0 `.notdef`. Positive control: unhooked `core`/`en_mixed` give 0 errors
  over 1,157 pairs.
* **ToUnicode:** 65 subset fonts, 10,480 entries (1,203 multi-codepoint),
  5,520 drawn codes; 0 unmapped, 0 malformed, 0 duplicate, 0 PUA, 0 collisions,
  largest block 100; every cluster's codes read back as its source text;
  0 ActualText, 0 marked-content operators.
* **Pixels (PDFium, Poppler, MuPDF; 100 dpi):** `core` and `en_mixed`
  identical to the unhooked renderer (0 pixels). Of 15 pages comparable with
  the 8 unhooked documents, 10 differ: 6 start at or below the first broken
  long word on the page, 4 follow a page that had already reflowed; 0 differ
  above a long word. Page counts agree across renderers.
* **Extraction (32 documents; "exact" = identical non-whitespace text):**

  | Engine | macOS | Linux x86_64 and aarch64 | Missing / extra / PUA / ◌ | Reordered |
  |---|---|---|---|---|
  | pypdf 7.1.1 | 32/32 | 32/32 | 0 | 0 |
  | PyMuPDF 2.1 (MuPDF 1.28.6) | 32/32 | 32/32 | 0 | 0 |
  | MuPDF mutool | 32/32 (1.28.6) | 32/32 (1.25.1) | 0 | 0 |
  | Poppler pdftotext | 32/32 (26.11.0) | **11/32 (25.03.0)** | 0 | 0 / **3,474** |
  | Apple PDFKit (macOS 27.2.1) | 32/32 | — | 0 | 0 |
  | pdfminer.six 20260107 | 23/32 | 23/32 | 0 | 104 |
  | PDFium 159 (pypdfium2 5.15.2) | 3/32 | 3/32 | 0 | 286 |

  Whitespace-only differences (line breaks inside split words, spaces some
  engines insert at raised marks) are counted separately: about 600 per
  engine. pdfminer and PDFium move raised or lowered marks (anusvara,
  candrabindu, upper vowel signs; PDFium: vowel sign U). **Poppler 25.03**
  (Debian) lifts the raised reph glyph out of its line, so `र्थ` reads `र … ्थ`;
  Poppler 26.11 reads it correctly. No engine loses or adds a character.
* **Mutation checks** (each breaks one behaviour; the D4 tests must fail):
  Unicode rule off 9 failures; Hook A codes off 16 failures and the corpus
  fixture errors; continuations re-shaped 10; allocator not cleaned 15 and the
  corpus fixture errors; CMap blocks over 100 33; splitting per glyph *and*
  rule off 10 and the corpus fixture errors. Splitting per glyph with the rule
  still on is not detected on this corpus: the Unicode rule alone keeps
  Devanagari clusters whole there (the two safeguards are redundant).
* **Performance (macOS arm64, median of 21 runs, build only):** ordinary
  documents `core` 11.7 ms (unhooked 8.3), `en_mixed` 6.2 (4.5); long-word
  documents `para_boundary` 12.6 (7.4), `pbsweep_08` 38.0 (21.8),
  `pagebreak_8` 44.5 (28.2), `page_long_word` 49.2, `clusters` 131.6 (the last
  two do not build unhooked). Peak traced memory at most 3.45 MB per document.
  Over 400 repeated generations the font dictionaries stayed the same size,
  0 private codes remained registered, and traced memory grew by 0.35 MB.
  Linux x86_64 under emulation was roughly 1.6–1.9× slower, same ratios.

## Known limitations

* Private ReportLab API: maintenance risk on every upgrade (see above).
* Whole-word shaping is kept across breaks HarfBuzz marks unsafe-to-break:
  each fragment shows the glyphs exactly as in the unbroken word, which is
  not the same as shaping each fragment on its own (impossible for many
  Mukta words, which have no safe boundary).
* Long words are broken without a hyphen (ReportLab's `splitLongWords`
  behaviour, unchanged); only where a break may fall is constrained.
* Refused rather than supported: the cases listed under *Failure behaviour*
  (HTTP 422). A stray vowel sign, which unhooked ReportLab draws with a dotted
  circle, is refused.
* Extractor behaviour that remains: pdfminer.six and PDFium reorder raised or
  lowered marks (drawn with text rise), and Poppler 25.03 (the Debian
  version) moves the reph out of its syllable; some engines insert spaces at
  raised marks. No character is lost or added. Because the reph glyph is
  drawn after its base, no ToUnicode assignment can satisfy an extractor that
  reorders raised glyphs.
* Evidence base: synthetic corpus only, Mukta Regular and Bold only.
