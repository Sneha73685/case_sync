# IIF-I Field Specification for CaseSync

Document status: draft for review, revision 3 (revision 1: initial
specification; revision 2: owner decisions of 2026-11-14 recorded in section
11; revision 3: ADR-FIR-012 approved by the owner)
Specification date: 2026-11-14
Repository state examined: branch `release/v1`, HEAD `01922cf`
Scope: documentation and architecture specification only. No application
code, model, schema, route, test or dataset file was changed to produce it.

**Standing of this document.** CaseSync is an academic prototype. This
specification describes how the prototype intends to mirror the *structure*
of an officially published form. It is not legal advice, it does not claim
that CaseSync or any output of CaseSync complies with any law or rule, and it
does not claim any authorization from, or integration with, Delhi Police,
CCTNS or any other police body.

Two kinds of statement appear below and are kept apart throughout:

- **[OFFICIAL]** what the Gazette source prints. Each such statement carries
  a page reference.
- **[CASESYNC]** a design recommendation or interpretation made for the
  prototype. These are proposals, not requirements of the form.

---

## 0. Source verification record

### 0.1 Source consulted

| Item | Value |
|---|---|
| Document | Delhi Gazette, Extraordinary, Part IV, No. 77 (N.C.T.D. No. 429) |
| Dated | Friday, 28 February 2025 / Phalguna 9, 1946 (p. 1) |
| Issuing department | Home Police-I / Establishment Department, Government of NCT of Delhi (p. 5) |
| Notification | F.No. 1/1/2025/HP-I/Estt./473 to 481, Delhi, 28 February 2025 (p. 5) |
| Rules | "Delhi BNSS (First Information Report) Rules, 2025" (rule 1(i), p. 5) |
| Gazette identifier | SG-DL-E-05032025-261467 (p. 1) |
| URL retrieved | `https://egazette.gov.in/WriteReadData/2025/261467.pdf` |
| Retrieved on | 2026-11-14, HTTP 200, `application/pdf`, 1,751,136 bytes |
| SHA-256 of retrieved file | `9badc53f293890097f1e02e306ef58e2f33ab38721d3214bc42681d3196257a5` |
| Pages | 9 |
| Footer | "Uploaded by Dte. of Printing at Government of India Press, Ring Road, Mayapuri, New Delhi-110064 and Published by the Controller of Publications, Delhi-110054", with a digital signature stamp dated 2025.03.05 (p. 9) |

The PDF was not copied into the repository.

### 0.2 Layout of the source

| Pages | Content |
|---|---|
| 1 to 2 | Notification and rules 1 to 3, Hindi text |
| 2 to 5 | The form, first printed copy (follows the Hindi rules) |
| 5 to 6 | Notification and rules 1 to 3, English text |
| 6 to 9 | The form, second printed copy (follows the English rules) |

The form is bilingual (Hindi label above, English label below) in **both**
copies. The two copies are the same form; the differences found between them
are printing differences and are listed in 0.4.

### 0.3 How the source was read

- English text was taken from the PDF text layer and checked against rendered
  page images of pages 2, 3, 6, 7, 8 and 9.
- The Hindi text in the body of the PDF uses a legacy (non-Unicode) font, so
  its text layer is not readable Hindi. **Every Hindi label in this document
  was transcribed by eye from the rendered page images.** Spellings are kept
  as printed where they could be read (for example `दिजिए`, `संख्य`,
  `धाराऍ`). A second reader should confirm the Hindi transcription before
  any label is used in a user interface or a printed document (see 11.1).
- Pages 4 and 5 (the tail of the first copy) were read from the text layer
  only; pages 8 and 9 (the same content in the second copy) were read from
  both the text layer and the page images.

### 0.4 What the source does and does not establish

**[OFFICIAL] Rules relevant to the form (English text, pp. 5 to 6):**

- Rule 3(i): "Every information received under section 173(1) of the Sanhita
  shall be converted into First Information Report (FIR) on Crime and
  Criminal Tracking Network and Systems (CCTNS) and entered in Integrated
  Investigation Form-I (I.I.F.-I) as at **Annexure-A**."
- Proviso to rule 3(i): "Provided that if the information is received by
  electronic form, the FIR shall be issued only after the informant has
  signed it within three days."
- Rule 3(ii): "A print out of the First Information Report recorded under
  clause 3(i) shall be downloaded/printed and kept in **Register-I** in
  Police Station records."
- Rule 2(1)(ii): "Information" means information received orally, in writing
  or by electronic communication under clauses (i) and (ii) of section
  173(1) of the Sanhita. Rule 2(1)(i) defines "Electronic Communication".

**Findings that correct or qualify earlier working assumptions:**

1. **The printed form is not captioned "Annexure-A" or "I.I.F.-I".** It is
   headed only "FIRST INFORMATION REPORT (Under Section 173 BNSS)". It is the
   only form in the notification and immediately follows rule 3 in both
   language versions, so this document treats it as Annexure-A. That
   identification is an inference from position, not a printed caption.
2. **The form has no victim section.** No item asks for a victim's name or
   particulars. Item 6 is "Complainant/Informant" only.
3. **The form has no witness section.** No item asks for witnesses.
4. **Item 6 asks for a passport, and for no other identity document.** There
   is no field for sex, e-mail address or any other identity number of the
   complainant/informant.
5. **Item 7 is free lines, not structured fields.** The accused's name,
   parentage and address have no separate blanks; the only structured
   accused data is the 19-column attachment.
6. **Items 9 and 10 are single free-text blanks.** The form does not itemise
   property, property type or per-item value.
7. **The Gazette contains no filling instructions.** Nothing in the rules or
   on the form states which blanks are mandatory, which may be left empty,
   what formats to use, or who fills which blank. The only applicability
   wording is what is printed on the form itself: "if any" (item 11), "if
   necessary" (items 7, 9, and the Hindi of 12), "if requested" (English of
   item 12), "In case, outside the limit of this Police Station, then:"
   (item 5(c)), "(If known/seen)" and the closing note of the attachment.
8. **The form has 15 numbered items plus one attachment** ("Attachment to
   item 7 of First Information Report"), which is printed after item 15 and
   is not itself numbered.

**Printing discrepancies in the source (recorded, not resolved):**

| # | Location | What is printed | Treatment in this document |
|---|---|---|---|
| D1 | Sub-title, pp. 2, 6 | Hindi reads `(भारतीय सुरक्षा संहिता 173 के अन्तर्गत)`; English reads "(Under Section 173 BNSS)". The Hindi omits `नागरिक` and `धारा` | Recorded as printed. See 11.1 |
| D2 | Item 3(a), pp. 3, 6 | English blanks are "Day", "Day from", "Day to". Hindi labels above them are `दिनांक से` (date from) and `दिनांक तक` (date to); there is no Hindi label for a bare "Day" | [CASESYNC] read as Day / Date from / Date to. See 11.1 |
| D3 | Item 5(b), pp. 3, 7 | Printed as `(ख) (b) पता ddress)` | Read as "(b) Address" |
| D4 | Item 6, English sub-item letters | First copy (p. 3): (a), (b), (c), (d), (e), (f), (g), (j). Second copy (p. 7): (d), (e), (f), (d), (h), (i), (j), (k). Hindi letters are `(क)` to `(ज)` consistently in both | Field IDs follow the Hindi sequence, written a to h |
| D5 | Item 7, line numbers | First copy: (1), (2). Second copy: (3), (4) | Treated as two blank lines for a repeating list |
| D6 | Item 7 Hindi | `ज्ञात/संदेहास्पद/अज्ञात सिद्ध दोषियों का पूरा ब्यौरा दिजिए`. The English is "known/suspected/unknown accused". The Hindi and English are not word-for-word equivalents | [CASESYNC] uses the English sense, "accused"; no entry in this item is a finding about any person |
| D7 | Items 9, 10 | Hindi: `चुराई गई/सम्बद्ध सम्पत्ति` (stolen/involved property). English: "properties stolen", "property stolen" | Recorded. See 11.1 |
| D8 | Item 11 | English "Inquest/Report/U.D. case No., if any." Hindi `मृत्यु की जांच रिपोर्ट/ अप्राकृतिक मृत्यु केस संख्य, यदि कोई हो` | Read as inquest report / unnatural death case number |
| D9 | Item 12 | English "(Attach separate sheet, if requested)"; Hindi `(यदि आवश्यक हो, तो अलग पृष्ठ नत्थी करें` (if necessary) | Recorded. See 11.1 |
| D10 | Items 13 and 14, p. 8 | "Name", "Rank", "No." are printed to the right of item 14, below "Signature of Officer in charge, Police Station" | [CASESYNC] attributes them to the officer's signature block, by layout. See 11.1 |
| D11 | Item 1 | "Dated" has no dotted blank after it | Treated as a date blank |

### 0.5 Sources not consulted

- **The Scribd sample** mentioned in the task brief was not available in the
  working session (no link or file was provided) and was not consulted.
  Nothing in this document relies on it.
- No NCRB or CCTNS manual, no BNSS text and no Delhi Police standing order
  was consulted. Statements about what police practice requires are
  therefore absent from this document or listed as open questions.

---

## 1. Purpose and scope

### 1.1 Why IIF-I is the structural reference

The current CaseSync FIR draft follows a 12-item layout embedded as Python
strings in `backend/services/fir_service.py`. The repository cites no source
for that layout (`docs/asr-evaluation/fir_scenario_design_audit.md`, section
2.1). It also contains items the official form does not have (a witness
item, a complainant declaration) and lacks items the official form does have
(acts and sections, General Diary reference, delay reasons, inquest
reference, the action-taken options, despatch to court, the accused
description attachment).

Adopting the form published with the Delhi BNSS (First Information Report)
Rules, 2025 gives the prototype:

- a published, citable structure with stable item numbers;
- a fixed vocabulary for labels in English and Hindi;
- a clear line between what an informant can say and what only the police
  can record, which is the line the prototype's safety rules depend on;
- a defined target for extraction, validation, PDF layout and evaluation.

[CASESYNC] The form is a *structural reference*. The prototype reproduces
its items and terminology. It does not claim that a document produced by the
prototype is an FIR.

### 1.2 FIR document versus CaseSync data model

| | FIR document (IIF-I) | CaseSync internal data model |
|---|---|---|
| What it is | An official record made by the police under the rules cited in 0.4 | Working data held by a prototype while a draft is prepared |
| Who creates it | The police, on CCTNS (rule 3(i)) | The prototype, from audio, extraction and officer input |
| Shape | 15 numbered items and one attachment, mostly free-text blanks | Structured entities with provenance, status and history (sections 4 to 6) |
| Granularity | One blank may hold several facts (item 7, item 9) | One record per person, property item, date, and so on |
| Contains uncertainty? | No. A blank holds a value or is empty | Yes. Candidates, confidence, "unclear", "not provided" |
| Contains provenance? | No | Yes, for every value |
| Persons covered | Complainant/informant; accused | Also victim and witness, which the form does not ask for (0.4, findings 2 and 3) |

Consequences:

- The data model is **richer** than the form. Many internal values have no
  blank of their own and reach the form only inside item 12 (F.I.R.
  contents) or item 7 or 9 as text.
- A **rendering step** maps internal data to the form. Only values that have
  passed the checks in sections 6 and 7 are rendered as content; everything
  else renders as an empty blank or an explicit draft marker.
- The internal model must never be shaped so that a form blank *has* to be
  filled. An empty blank is a valid outcome.

### 1.3 What the prototype is intended to support

- Accepting a complainant/informant's spoken account and transcribing it.
- Extracting candidate values for those form items that an informant can
  supply, each tied to the words it came from.
- Presenting a human reviewer with a structured, IIF-I-shaped draft in which
  every value shows where it came from and what review it has had.
- Letting the reviewer enter the items only the police can supply and
  correct any value. Authenticated officer verification is part of the
  proposed architecture; the current application has no authentication and
  supports unauthenticated human review only (ADR-FIR-005).
- Preparing item 12 as a separate human-reviewed working account, never as
  an automatic copy of the ASR transcript (ADR-FIR-001).
- Producing a draft document laid out like the form, titled "CaseSync FIR
  Draft — Academic Prototype" (ADR-FIR-002), with bilingual labels and the
  statement content in its original language (ADR-FIR-008).
- Evaluating ASR and extraction quality field by field against this
  specification.

### 1.4 Outside the scope of the prototype

- Registering an FIR, or assigning an FIR number, year or date.
- Any connection to CCTNS, or to any police system, register or diary.
- Deciding or suggesting acts and sections, jurisdiction, or the action to
  be taken on the information.
- Creating or looking up General Diary entries.
- Capturing signatures or thumb impressions, or treating any on-screen
  action as equivalent to one.
- Issuing a copy to the complainant/informant, despatch to a court, or the
  three-day signature procedure in the proviso to rule 3(i).
- Authentication of real police personnel. The repository currently has no
  authentication at all (section 9).
- Any use with real complaints or real personal data.

### 1.5 Academic prototype statement

CaseSync is an academic prototype built to study AI-assisted documentation.
It is not an authorized CCTNS integration, has not been reviewed or approved
by any police authority, and must not be presented as producing official
records. Every generated document must say so on its face: it is titled
"CaseSync FIR Draft — Academic Prototype", is never presented as an
officially registered FIR, and carries no statutory sub-title (ADR-FIR-002).

### 1.6 Terminology used in sections 3 to 8

Sections 3 to 8 describe a **proposed** architecture. In them:

- "officer" means an authenticated police officer, a role that exists only
  in the proposed architecture;
- "human operator" or "reviewer" means whoever is using the application.
  In the current application this person is unauthenticated, and a name
  they type is not proof of identity;
- "verification" and the state VERIFIED mean authenticated officer
  verification. Review by an unauthenticated person is "human review"
  (4.7).

Nothing in those sections says that the current application authenticates
anyone or supports officer approval. Section 9 describes what exists.

---

## 2. Official form structure

Everything in this section is **[OFFICIAL]** unless marked otherwise. Page
references are to the Gazette PDF; "p. 2 / p. 6" means the first and second
printed copies. English wording is quoted as printed. Hindi wording is
transcribed from the page images (0.3).

### 2.1 Heading (p. 2 / p. 6)

| Line | Hindi | English |
|---|---|---|
| Title | `प्रथम सूचना रिपोर्ट` | FIRST INFORMATION REPORT |
| Sub-title | `(भारतीय सुरक्षा संहिता 173 के अन्तर्गत)` | (Under Section 173 BNSS) |

[CASESYNC] This heading is recorded as source content. The CaseSync draft
does not use it as its own heading: the draft is titled "CaseSync FIR Draft
— Academic Prototype" and prints no statutory sub-title (ADR-FIR-002).

### 2.2 Item 1 (p. 2 / p. 6)

One line of five blanks.

| Blank | Hindi | English |
|---|---|---|
| District | `जिला` | District |
| Police station | `थाना` | PS |
| Year | `वर्ष` | Year |
| FIR number | `प्र.सू.रि.सं.` | FIR No |
| Date | `दिनांक` | Dated |

### 2.3 Item 2 (p. 2 / p. 6)

Four rows. The item has no heading of its own.

| Row | Hindi | English |
|---|---|---|
| (i) | `अधिनियम` … `धाराऍ` | Act … Sections |
| (ii) | `अधिनियम` … `धाराऍ` | Act … Sections |
| (iii) | `अधिनियम` … `धाराऍ` | Act … Sections |
| (iv) | `अन्य अधिनियम एवं धाराऍ` | (Other Acts & Sections) |

### 2.4 Item 3 (p. 3 / p. 6)

| Sub-item | Hindi | English | Blanks |
|---|---|---|---|
| (a) `(क)` | `अपराध की घटना` | Occurrence of offence | "Day"; "Day from"; "Day to" (Hindi labels: `दिनांक से`, `दिनांक तक`; see D2) |
| (a), second line | `समय सीमा`; `समय से`; `समय तक` | Time Period; Time from; Time to | Three blanks |
| (b) `(ख)` | `थाने में सूचना प्राप्त हुई`; `दिनांक`; `समय` | Information received at P.S.; Date; Time | Two blanks |
| (c) `(ग)` | `सामान्य डायरी संदर्भ: प्रविष्टि सं.`; `समय` | General Diary Reference: (Entry No.); Time | Two blanks |

### 2.5 Item 4 (p. 3 / pp. 6 to 7)

| Hindi | English | Options printed |
|---|---|---|
| `सूचना का प्रकार` | Type of information | `लिखित/मौखिक/इलेक्ट्रॉनिक` — Written/Oral/Electronic |

The form prints the three options on one line. It does not print how one is
to be selected.

### 2.6 Item 5 (p. 3 / p. 7)

| Sub-item | Hindi | English |
|---|---|---|
| Heading | `घटित होने का स्थान` | Place of Occurrence |
| (a) `(क)` | `थाने से फासले एवं से दिशा` | Direction and distance from P.S. |
| (a), same block | `गश्त सं.` | (Beat No.) |
| (b) `(ख)` | `पता` | Address (printed "ddress)"; D3) |
| (c) `(ग)` | `यदि इस थाने की सीमा से बाहर हो, तो` | In case, outside the limit of this Police Station, then: |
| (c), blanks | `थाने का नाम`; `जिला` | Name of P.S.; District |

Sub-item (c) is **conditional as printed**: it applies "in case" the place
is outside the limit of the police station.

### 2.7 Item 6 (p. 3 / p. 7)

Heading: `शिकायतकर्ता/सूचनाकार` — Complainant/Informant.

| Hindi letter | English letter, copy 1 / copy 2 | Hindi | English |
|---|---|---|---|
| `(क)` | (a) / (d) | `नाम` | Name |
| `(ख)` | (b) / (e) | `पिता/पति का नाम` | Father's/Husband's Name |
| `(ग)` | (c) / (f) | `जन्मतिथि/वर्ष` | Date/Year of Birth |
| `(घ)` | (d) / (d) | `राष्ट्रीयता` | Nationality |
| `(ड)` | (e) / (h) | `पारपत्र सं.`; `जारी करने की तिथि`; `जारी करने का स्थान` | Passport No.; Date of issue; Place of issue |
| `(च)` | (f) / (i) | `व्यवसाय` | Occupation |
| `(छ)` | (g) / (j) | `पता` | Address |
| `(ज)` | (j) / (k) | `टेलिफोन नं.` | Tel No |

Ten blanks in eight sub-items. The form prints no condition on any of them;
in particular it does not say when the passport blanks apply.

### 2.8 Item 7 (p. 3 / p. 7)

| Hindi | English |
|---|---|
| `ज्ञात/संदेहास्पद/अज्ञात सिद्ध दोषियों का पूरा ब्यौरा दिजिए (यदि आवश्यक हो, तो अलग पृष्ठ नत्थी करें)` | Details of known/suspected/unknown accused with full particulars (Attach separate sheet, if necessary |

Two numbered dotted lines follow (D5). The form does not define "full
particulars" and prints no separate blanks for name, parentage or address.
The attachment in 2.17 belongs to this item.

### 2.9 Item 8 (p. 3 / p. 7)

| Hindi | English |
|---|---|
| `शिकायतकर्ता/सूचनाकार द्वारा रिपोर्ट विलम्ब से रिपोर्ट करने के कारण` | Reasons for delay in reporting by the complainant/informant |

Three dotted lines. The form does not define what counts as delay.

### 2.10 Item 9 (pp. 3 to 4 / p. 7)

| Hindi | English |
|---|---|
| `चुराई गई/सम्बद्ध सम्पत्ति का ब्यौरा दिजिए (यदि आवश्यक हो, तो अलग पृष्ठ नत्थी करे)` | Particulars of properties stolen (Attach separate sheet, if necessary) |

Three dotted lines.

### 2.11 Item 10 (p. 4 / p. 7)

| Hindi | English |
|---|---|
| `चुराई गई/सम्बद्ध सम्पत्ति का मूल्य` | Total value of property stolen |

One blank. No currency or unit is printed.

### 2.12 Item 11 (p. 4 / p. 7)

| Hindi | English |
|---|---|
| `मृत्यु की जांच रिपोर्ट/ अप्राकृतिक मृत्यु केस संख्य, यदि कोई हो` | Inquest/Report/U.D. case No., if any. |

Conditional as printed ("if any").

### 2.13 Item 12 (p. 4 / p. 7)

| Hindi | English |
|---|---|
| `प्र.सू.रि. (यदि आवश्यक हो, तो अलग पृष्ठ नत्थी करें` | F.I.R. contents (Attach separate sheet, if requested) |

No dotted lines are printed under this item; the content is expected on the
form or on an attached sheet.

### 2.14 Item 13 (p. 4 / p. 8)

Heading and lead-in:

- Hindi: `की गई कार्रवाई` … `चूंकि उक्त सूचना, मद सं. 2 पर उल्लिखित धाराओं
  के अन्तर्गत अपराध होने का पता चलता है:`
- English: "(Action taken) … (Since the above information reveals
  commission of offence(s) u/s as mentioned at Item No. 2) :"

Four alternatives, joined by "or":

| No. | Hindi | English | Blanks |
|---|---|---|---|
| (1) | `मामला पंजीकृत किया और जांच आरम्भ की गई या` | Registered the case and took up the investigation or | None |
| (2) | `श्री/श्रीमती/कु. जांच अधिकारी का नाम` … `पद` … `(सं.)` … `को जांच आरम्भ करने के निर्देश दिये गए या` | Directed Sh./Smt./Km (Name of I.O.) … (Rank) … No … to take up the investigation or | Name of I.O.; Rank; No. |
| (3) | `जिन कारणों से जांच करने से इन्कार किया गया` … `या` | Refused investigation due to … Or | Reason |
| (4) | `मामला स्थानान्तरित किया गया, थाने का नाम` … `जिला` … `क्षेत्राधिकार की दृष्टि से` | Transferred to P.S. … (District) … on point of jurisdiction. | P.S.; District |

Statement printed after the alternatives:

- Hindi: `(प्र.सू.रि. शिकायतकर्ता/इतिला देने वाले को पढ़कर सुनाई गई, जिसने सही
  लेखन की पुष्टि की और शिकायतकर्ता/इतिला देने वाले को एक प्रति निःशुल्क प्रदान
  की गई।)`
- English: "F.I.R. read over to the complainant/informant, admitted to be
  correctly recorded and a copy given to the complainant/informant, free of
  cost"

Followed by `पढ़कर सुनाया और सही पाया गया।` **(R.O.A.C)**.

Signature area, right-aligned:

| Hindi | English |
|---|---|
| `(थाना प्रभारी के हस्ताक्षर)` | Signature of Officer in charge, Police Station |
| `नाम` | (Name) |
| `पद` | (Rank) |
| `संख्या` | (No.) |

The Name, Rank and No. blanks are printed level with item 14 (D10).

### 2.15 Item 14 (p. 4 / p. 8)

| Hindi | English |
|---|---|
| `(शिकायतकर्ता/इतिला देने वाले के हस्ताक्षर/अंगूठे के निशान)` | Signature/Thumb impression of the complainant/informant. |

### 2.16 Item 15 (p. 4 / p. 8)

| Hindi | English |
|---|---|
| `न्यायालय को भेजने की तिथि और समय` | (Date and time of despatch to the court) |

### 2.17 Attachment to item 7 (pp. 4 to 5 / pp. 8 to 9)

Captions:

- `प्रथम सूचना रिपोर्ट की मद संख्या 7 की संलग्नक` — "Attachment to item 7 of
  First Information Report"
- `संदिग्ध/अभियुक्त की शारीरिक बनावट, विकृतियॉ तथा अन्य विवरण (यदि ज्ञात
  हों/देखे गए हों)` — "Physical features, deformities and other details of
  the suspect/accused : (If known/seen)"

Three tables, columns numbered 1 to 19 as printed:

| Col. | Hindi | English | Table |
|---|---|---|---|
| 1 | `क्र. सं.` | Sl. No. | First |
| 2 | `लिंग` | Sex | First |
| 3 | `जन्मतिथि/वर्ष` | Date/Year of Birth | First |
| 4 | `शारीरिक बनावट` | Build | First |
| 5 | `कद (से.मी. में)` | Height (cms.) | First |
| 6 | `रंग` | Complexion | First |
| 7 | `पहचान के चिन्ह` | Identification Mark(s) | First |
| 8 | `विकृतियॉ/विशिष्टियॉ` | Deformities/Peculiarities | Second |
| 9 | `दॉत` | Teeth | Second |
| 10 | `बाल` | Hair | Second |
| 11 | `ऑखे` | Eyes | Second |
| 12 | `आदतें` | Habit(s) | Second |
| 13 | `पहनावा` | Dress Habit(s) | Second |
| 14 | `भाषा/बोली` | Language/Dialect | Third |
| 15 | `जले हुए का` | Burn Mark | Third, under the group heading |
| 16 | `धवल रोग` | Leucoderma | Third, under the group heading |
| 17 | `मस्सा` | Mole | Third, under the group heading |
| 18 | `घाव` | Scar | Third, under the group heading |
| 19 | `गुदे हुए का` | Tattoo | Third, under the group heading |

Group heading over columns 15 to 19: `शरीर के किस हिस्से पर, निम्नलिखित चिन्ह
मौजूद है ?` — "Which place of body the following sign present". Columns 15 to
19 therefore record a **body location** for each kind of mark, not a yes/no.

Closing note (p. 5 / p. 9):

- Hindi: `इन मदों में प्रविष्टि तभी की जाएगी यदि शिकायतकर्ता/इतिला देने वाला
  व्यक्ति, संदिग्ध/अभियुक्त के बारे में एक या एक से अधिक विवरण देता है।`
- English: "These fields will be entered only if complainant/informant gives
  any one or more particulars about the suspect/accused."

This note is the only instruction in the source that states when fields are
to be filled, and it makes the whole attachment conditional on what the
complainant/informant says.

The attachment prints no accused name column. The only link from a row to an
accused in item 7 is the serial number in column 1. The form does not state
that the serial number corresponds to the line number in item 7.

### 2.18 Instructions, declarations, signatures and procedure: summary

| Element | Where | Text or nature |
|---|---|---|
| Statutory reference | Sub-title | (Under Section 173 BNSS) |
| Attach-sheet instructions | Items 7, 9, 12 | "Attach separate sheet, if necessary" (7, 9); "if requested" (12, English) |
| Conditional wording | Items 5(c), 11, attachment | See 2.6, 2.12, 2.17 |
| Premise of action | Item 13 lead-in | "Since the above information reveals commission of offence(s) u/s as mentioned at Item No. 2" |
| Read-over statement | Item 13 | "F.I.R. read over to the complainant/informant, admitted to be correctly recorded and a copy given to the complainant/informant, free of cost"; R.O.A.C |
| Officer signature | Item 13 | Signature of Officer in charge, Police Station; Name; Rank; No. |
| Complainant/informant signature | Item 14 | Signature/Thumb impression |
| Court despatch | Item 15 | Date and time |
| Electronic information | Rule 3(i), proviso | FIR issued only after the informant has signed within three days |
| Record keeping | Rule 3(ii) | Print-out kept in Register-I |

The form prints **no declaration by the complainant/informant** other than
the read-over statement, which is worded as a statement by the police. The
"I hereby declare…" sentence in the current CaseSync template has no
counterpart in the source.

---

## 3. Field-level specification

### 3.1 How to read the tables

Columns 2, 3 and 5 are **[OFFICIAL]** (item number, field name and Hindi
label as printed). Every other column is **[CASESYNC]**.

**Field IDs** have the form `IIF1.<item><sub-item>.<NAME>`. They are stable:
a field keeps its ID if its label, type or rules change. Attachment fields
use `IIF1.07A.<column number>_<NAME>`. Sub-item letters in item 6 follow the
Hindi sequence (D4).

**The source states no mandatory/optional rule for any blank** (0.4, finding
7). The "Requirement" column is therefore a CaseSync classification for
workflow purposes. It must not be read as "the Gazette requires this".

| Column | Codes |
|---|---|
| Type | `text` single line; `text-ml` multi-line; `date`; `time`; `year`; `enum`; `int`; `money`; `ref` reference number kept as text; `mark` a physical signature or impression, never captured as data |
| Card. (cardinality) | `1` exactly one blank on the form; `0..1`; `0..n` repeating in the data model, rendered into one blank or onto an attached sheet |
| Source | `A` informant-provided; `B` police-record; `C` officer legal/procedural; `D` system-generated (defined in section 4) |
| Requirement | `REQ-APP` blank printed without qualifier: expected when applicable. `COND-F` conditional, and the condition is printed on the form. `COND-C` conditional by CaseSync inference only; the source prints no condition. `OPT` optional. `OFF` police/officer-entered. `SYS` system-generated. `N/A` not a data field. Codes combine, e.g. `OFF · REQ-APP` |
| AI | `EXTRACT` may be extracted from speech as a candidate. `SUGGEST` the system may propose a value derived from extracted or verified data, shown as a suggestion. `NONE` the AI neither extracts nor suggests. Section 7 gives the full matrix |
| If missing | `M-NP` state NOT_PROVIDED; blank left empty; nothing inferred. `M-OFF` state OFFICER_ENTRY_REQUIRED; blank left empty until an officer enters it. `M-NA` an officer may mark NOT_APPLICABLE. `M-BLANK` left blank for a physical act |
| Verification | Proposed architecture; "officer" means an authenticated officer (1.6). `V-OFF` an officer must verify the value. `V-ENT` an officer enters it; an authenticated entry is the verification. `V-PHYS` a physical act outside the system. In the current application neither `V-OFF` nor `V-ENT` can be satisfied: only unauthenticated human review exists (ADR-FIR-005; interim rendering rule ADR-FIR-012) |
| Status | Implementation in the repository at HEAD `01922cf`: `IMPL`, `PART`, `NONE`. Detail in section 9 |

**Shared validation rules**

| Rule | Meaning |
|---|---|
| VR-SPAN | An AI-extracted value must be a verbatim span of the transcript, or a normalised form stored together with its span. No span, no value |
| VR-TEXT | Trimmed; not empty when PROVIDED; length limit to be set at implementation |
| VR-DATE | A real calendar date, stored in ISO 8601 with a precision tag (`exact`, `approximate`, `month`, `year`) and the words as spoken |
| VR-TIME | 24-hour `HH:MM`, with a precision tag and the words as spoken |
| VR-ORDER | "from" is not later than "to" |
| VR-SEQ | Occurrence is not later than information received (`IIF1.03B`), when both are present. Warning, not a block |
| VR-ENUM | One of the listed values |
| VR-NUM | Digits only after normalisation; leading zeros preserved |
| VR-NOAI | The value's provenance must not be AI extraction or AI suggestion |

Validation never fills, changes or rejects an informant's words. A failed
rule produces a warning for the officer and sets the availability state to
UNCLEAR where the rule concerns an AI-extracted value.

### 3.2 Item 1: station and registration

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.01.DISTRICT` | 1 | District | District | `जिला` | Police district of the station | text | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | PART: `{district}` placeholder; `FIRService.generate_fir_draft` accepts `additional_info['district']` but no schema or route carries it | A spoken place name must never fill this |
| `IIF1.01.POLICE_STATION` | 1 | PS | Police Station | `थाना` | Station recording the information | text | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | PART: `{police_station}`; `FIRGenerateRequest.police_station`; UI never sends it | A station named by the informant is narrative only |
| `IIF1.01.YEAR` | 1 | Year | Year | `वर्ष` | Year of the FIR | year | 1 | B | Always | OFF · REQ-APP | NONE | Four digits, VR-NOAI | M-OFF | V-ENT | NONE | Relation to `FIR_DATE` not stated by source (11.2) |
| `IIF1.01.FIR_NO` | 1 | FIR No | FIR No. | `प्र.सू.रि.सं.` | Registration number | ref | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI; never generated | M-OFF | V-ENT | PART: `{fir_number}`, always the "unavailable" marker | Out of prototype scope to issue (1.4). Field exists only so the layout is complete |
| `IIF1.01.FIR_DATE` | 1 | Dated | Dated | `दिनांक` | Date of the FIR | date | 1 | B | Always | OFF · REQ-APP | NONE | VR-DATE, VR-NOAI | M-OFF | V-ENT | NONE | Not the server clock |

### 3.3 Item 2: acts and sections

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.02.ACT` | 2(i) to (iii) | Act | Act | `अधिनियम` | Name of an act | text | 0..n (three rows printed) | C | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | NONE | One record per printed row; paired with `SECTIONS` |
| `IIF1.02.SECTIONS` | 2(i) to (iii) | Sections | Sections | `धाराऍ` | Sections of that act | text | 0..n | C | With its `ACT` | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI; not validated against any statute list | M-OFF | V-ENT | NONE | Free text as the officer writes it |
| `IIF1.02.OTHER_ACTS_SECTIONS` | 2(iv) | Other Acts & Sections | Other Acts & Sections | `अन्य अधिनियम एवं धाराऍ` | Further acts and sections | text-ml | 0..1 | C | When more than three acts apply | OFF · COND-C | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | `FIR_LEGAL_REFERENCE_EN/_HI` in `core/config.py` is a title-line setting, not this item |

### 3.4 Item 3: occurrence, receipt, General Diary

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.03A.OCC_DAY` | 3(a) | Occurrence of offence: Day | Day of occurrence | None printed (D2) | Day of the week | enum (Mon to Sun) | 0..1 | A | Single-day occurrence | REQ-APP | EXTRACT if spoken; SUGGEST from a verified single date | VR-ENUM; must agree with `OCC_DATE_FROM` when derived | M-NP | V-OFF | NONE | Reading "Day" as weekday is a CaseSync interpretation (11.1) |
| `IIF1.03A.OCC_DATE_FROM` | 3(a) | Day from | Date from | `दिनांक से` | Start date, or the only date | date | 0..1 | A | Always | REQ-APP | EXTRACT; SUGGEST for a relative date only against a reference date a human has explicitly entered and confirmed, never the recording or upload time (ADR-FIR-007) | VR-SPAN, VR-DATE, VR-SEQ | M-NP | V-OFF | PART: `{incident_date}` lists every extracted date as a candidate | 8.8, 8.9 |
| `IIF1.03A.OCC_DATE_TO` | 3(a) | Day to | Date to | `दिनांक तक` | End date of a range | date | 0..1 | A | Occurrence spans dates or is known only as a range | COND-C | EXTRACT; SUGGEST as for `OCC_DATE_FROM` (ADR-FIR-007) | VR-SPAN, VR-DATE, VR-ORDER | M-NA or M-NP | V-OFF | NONE | Whether a single-day occurrence repeats the date here is not stated (11.2) |
| `IIF1.03A.OCC_TIME_PERIOD` | 3(a) | Time Period | Time period | `समय सीमा` | Meaning not defined by the source | text | 0..1 | A | Unknown | REQ-APP, applicability not established | EXTRACT, verbatim period words only | VR-SPAN | M-NP | V-OFF | NONE | Open question 11.1. Until resolved: holds only the informant's own words ("at night") |
| `IIF1.03A.OCC_TIME_FROM` | 3(a) | Time from | Time from | `समय से` | Start time, or the only time | time | 0..1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-TIME | M-NP | V-OFF | PART: `{incident_time}` via `_looks_like_time` | |
| `IIF1.03A.OCC_TIME_TO` | 3(a) | Time to | Time to | `समय तक` | End time | time | 0..1 | A | Time known as a range | COND-C | EXTRACT | VR-SPAN, VR-TIME, VR-ORDER (with dates) | M-NA or M-NP | V-OFF | NONE | |
| `IIF1.03B.INFO_RECEIVED_DATE` | 3(b) | Information received at P.S.: Date | Information received at P.S.: Date | `थाने में सूचना प्राप्त हुई` / `दिनांक` | Date the station received the information | date | 1 | B | Always | OFF · REQ-APP | NONE | VR-DATE, VR-NOAI | M-OFF | V-ENT | PART: `{report_date}`, always marker | The upload timestamp may be displayed for reference; it is never copied in |
| `IIF1.03B.INFO_RECEIVED_TIME` | 3(b) | Time | Time | `समय` | Time received | time | 1 | B | Always | OFF · REQ-APP | NONE | VR-TIME, VR-NOAI | M-OFF | V-ENT | PART: `{report_time}`, always marker | |
| `IIF1.03C.GD_ENTRY_NO` | 3(c) | General Diary Reference: Entry No. | General Diary entry no. | `सामान्य डायरी संदर्भ: प्रविष्टि सं.` | General Diary entry number | ref | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | NONE | Never generated or looked up |
| `IIF1.03C.GD_TIME` | 3(c) | Time | General Diary time | `समय` | Time of that entry | time | 1 | B | Always | OFF · REQ-APP | NONE | VR-TIME, VR-NOAI | M-OFF | V-ENT | NONE | |

### 3.5 Item 4: type of information

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.04.INFO_TYPE` | 4 | Type of information | Type of information | `सूचना का प्रकार` | How the information was received | enum: WRITTEN, ORAL, ELECTRONIC (`लिखित`, `मौखिक`, `इलेक्ट्रॉनिक`) | 1 | B | Always | OFF · REQ-APP | NONE | VR-ENUM, VR-NOAI | M-OFF | V-ENT | PART: `{info_type}`, always marker; no enumeration | The presence of an audio file does not decide this. ELECTRONIC brings in the proviso to rule 3(i), which is out of scope (11.2) |

### 3.6 Item 5: place of occurrence

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.05A.DIRECTION_DISTANCE` | 5(a) | Direction and distance from P.S. | Direction and distance from P.S. | `थाने से फासले एवं से दिशा` | Bearing and distance of the place from the station | text | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | PART: `{direction_from_ps}`, always marker | Not computed from addresses |
| `IIF1.05A.BEAT_NO` | 5(a) | Beat No. | Beat No. | `गश्त सं.` | Police beat of the place | ref | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | PART: `{beat_no}`, always marker | |
| `IIF1.05B.OCC_ADDRESS` | 5(b) | Address | Address of place of occurrence | `पता` | Where the occurrence took place | text-ml | 1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-TEXT | M-NP | V-OFF | PART: `{incident_location}` receives every extracted location, the same list as the informant's address | Must be kept separate from `IIF1.06G` (8.7) |
| `IIF1.05C.OUTSIDE_PS_NAME` | 5(c) | Name of P.S. | Name of P.S. (if outside limits) | `थाने का नाम` | Station within whose limits the place lies | text | 0..1 | C | "In case, outside the limit of this Police Station" | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | Jurisdiction is an officer determination |
| `IIF1.05C.OUTSIDE_DISTRICT` | 5(c) | District | District (if outside limits) | `जिला` | District of that station | text | 0..1 | C | As above | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | |

### 3.7 Item 6: complainant/informant

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.06A.INF_NAME` | 6 `(क)` | Name | Name of complainant/informant | `नाम` | Full name of the person giving the information | text | 1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-TEXT | M-NP | V-OFF | PART: `{complainant_name}` lists every extracted person name; `FIRGenerateRequest.complainant_name` unused by UI | Role must be resolved before rendering (8.1) |
| `IIF1.06B.INF_RELATIVE_NAME` | 6 `(ख)` | Father's/Husband's Name | Father's/Husband's name | `पिता/पति का नाम` | Name of father or husband | text | 0..1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-TEXT | M-NP | V-OFF | NONE | Data model also records which relation was stated; never guessed |
| `IIF1.06C.INF_DOB_YEAR` | 6 `(ग)` | Date/Year of Birth | Date/Year of birth | `जन्मतिथि/वर्ष` | Date of birth, or year only | date or year | 0..1 | A | Always | REQ-APP | EXTRACT; SUGGEST year from a stated age, tagged approximate | VR-SPAN, VR-DATE; not in the future | M-NP | V-OFF | NONE | A stated age is kept verbatim alongside any derived year |
| `IIF1.06D.INF_NATIONALITY` | 6 `(घ)` | Nationality | Nationality | `राष्ट्रीयता` | Nationality | text | 0..1 | A | Always | REQ-APP | EXTRACT, only if stated | VR-SPAN, VR-TEXT | M-NP | V-OFF | NONE | Never defaulted, and never inferred from language, name or address |
| `IIF1.06E.INF_PASSPORT_NO` | 6 `(ड)` | Passport No. | Passport No. | `पारपत्र सं.` | Passport number | ref | 0..1 | A | Not established by source | REQ-APP, applicability not established | EXTRACT, only if stated | VR-SPAN; no format rule asserted | M-NP or M-NA | V-OFF | NONE | 11.2. Evaluation data must use invented values only |
| `IIF1.06E.INF_PASSPORT_ISSUE_DATE` | 6 `(ड)` | Date of issue | Passport date of issue | `जारी करने की तिथि` | Passport issue date | date | 0..1 | A | With passport number | COND-C | EXTRACT, only if stated | VR-SPAN, VR-DATE | M-NP or M-NA | V-OFF | NONE | |
| `IIF1.06E.INF_PASSPORT_ISSUE_PLACE` | 6 `(ड)` | Place of issue | Passport place of issue | `जारी करने का स्थान` | Passport issue place | text | 0..1 | A | With passport number | COND-C | EXTRACT, only if stated | VR-SPAN, VR-TEXT | M-NP or M-NA | V-OFF | NONE | |
| `IIF1.06F.INF_OCCUPATION` | 6 `(च)` | Occupation | Occupation | `व्यवसाय` | Occupation | text | 0..1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-TEXT | M-NP | V-OFF | NONE | |
| `IIF1.06G.INF_ADDRESS` | 6 `(छ)` | Address | Address of complainant/informant | `पता` | Address of the person giving the information | text-ml | 1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-TEXT | M-NP | V-OFF | PART: `{complainant_address}` lists every extracted location | Kept separate from `IIF1.05B` |
| `IIF1.06H.INF_TEL_NO` | 6 `(ज)` | Tel No | Telephone No. | `टेलिफोन नं.` | Telephone number of the person giving the information | ref | 0..1 | A | Always | REQ-APP | EXTRACT | VR-SPAN, VR-NUM; warn if not 10 digits (optionally after `+91`); never reject | M-NP | V-OFF | PART: `{contact_number}` from `FIRService._extract_phone`, first 10-digit run, owner not established | A number said in the statement may belong to someone else (8.14) |

### 3.8 Items 7 to 12: accused, delay, property, inquest, contents

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.07.ACCUSED_DETAILS` | 7 | Details of known/suspected/unknown accused with full particulars | Details of known/suspected/unknown accused | `ज्ञात/संदेहास्पद/अज्ञात सिद्ध दोषियों का पूरा ब्यौरा दिजिए` | One entry per accused: what the informant states about that person, and whether known, suspected or unknown | text-ml per entry; internal `enum` KNOWN, SUSPECTED, UNKNOWN | 0..n (two lines printed; separate sheet permitted) | A | Always | REQ-APP | EXTRACT particulars; SUGGEST which named person is in the accused role | VR-SPAN; a name appears here only after an officer confirms the role | M-NP: the system does not write "unknown" by itself | V-OFF | PART: `{accused_details}`, always the "undetermined" marker | 8.2 to 8.4. KNOWN/SUSPECTED/UNKNOWN is set by the officer |
| `IIF1.08.DELAY_REASONS` | 8 | Reasons for delay in reporting by the complainant/informant | Reasons for delay in reporting | `शिकायतकर्ता/सूचनाकार द्वारा रिपोर्ट विलम्ब से रिपोर्ट करने के कारण` | The informant's stated reasons | text-ml | 0..1 | A | When reporting was delayed; the source does not define delay | COND-C | EXTRACT stated reasons; the system does not decide that there was delay | VR-SPAN, VR-TEXT | M-NP if delayed and no reason stated; M-NA set by officer | V-OFF | NONE | 8.10 |
| `IIF1.09.PROPERTY_PARTICULARS` | 9 | Particulars of properties stolen | Particulars of properties stolen/involved | `चुराई गई/सम्बद्ध सम्पत्ति का ब्यौरा दिजिए` | Description of each property item | text-ml per item | 0..n (separate sheet permitted) | A | When property is stolen (English) or stolen/involved (Hindi) | COND-C | EXTRACT | VR-SPAN; descriptions are not paraphrased | M-NP or M-NA | V-OFF | PART: `{property_details}`, always marker; extraction removed on purpose (`test_property_extraction_code_is_removed`) | D7; 8.5 |
| `IIF1.10.PROPERTY_TOTAL_VALUE` | 10 | Total value of property stolen | Total value of property stolen/involved | `चुराई गई/सम्बद्ध सम्पत्ति का मूल्य` | Total value | money (amount and the words as spoken); no currency printed on the form | 0..1 | A | With item 9 | COND-C | EXTRACT a stated total; SUGGEST a sum only when every item has a verified value | VR-SPAN; non-negative; suggested sum must equal the verified item values | M-NP; never estimated | V-OFF | NONE | 8.6 |
| `IIF1.11.INQUEST_UD_NO` | 11 | Inquest/Report/U.D. case No., if any | Inquest report / U.D. case No. | `मृत्यु की जांच रिपोर्ट/ अप्राकृतिक मृत्यु केस संख्य, यदि कोई हो` | Reference to an inquest report or unnatural-death case | ref | 0..1 | B | "if any" | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | |
| `IIF1.12.FIR_CONTENTS` | 12 | F.I.R. contents | F.I.R. contents | `प्र.सू.रि.` | The Item 12 working account: a separate human-reviewed account of the information as given (4.6) | text-ml | 1 (separate sheet permitted) | A, prepared by a human operator | Always | REQ-APP | NONE. No transcript becomes the account automatically, and there is no AI summary, rewrite, translation or completion. A human may start the account from a transcript version they select | Must cite the transcript version(s) it was prepared from; original language kept; own revision history | M-NP | V-OFF | PART, and contrary to ADR-FIR-001: `{incident_description}` copies the whole transcript in automatically (current template item 10) | ADR-FIR-001, ADR-FIR-008. What a registered FIR's item 12 must contain is open (Q-LEG-03 in 11.2) |

### 3.9 Items 13 to 15: action, signatures, despatch

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.13.ACTION_TAKEN` | 13 | Action taken | Action taken | `की गई कार्रवाई` | Which of the four printed alternatives applies | enum: REGISTERED_AND_INVESTIGATING (1), DIRECTED_IO (2), REFUSED_INVESTIGATION (3), TRANSFERRED (4) | 1 | C | Always | OFF · REQ-APP | NONE | VR-ENUM, VR-NOAI | M-OFF | V-ENT | PART: a blank `ACTION TAKEN:` line | The printed lead-in is a legal premise. The prototype never asserts it |
| `IIF1.13.2.IO_NAME` | 13(2) | Name of I.O. | Name of Investigating Officer | `जांच अधिकारी का नाम` | Officer directed to investigate | text | 0..1 | C | `ACTION_TAKEN` = DIRECTED_IO | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | PART: a blank `INVESTIGATION OFFICER:` line | |
| `IIF1.13.2.IO_RANK` | 13(2) | Rank | Rank of I.O. | `पद` | Rank | text | 0..1 | C | As above | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | |
| `IIF1.13.2.IO_NO` | 13(2) | No | No. of I.O. | `(सं.)` | Officer number | ref | 0..1 | C | As above | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | |
| `IIF1.13.3.REFUSAL_REASON` | 13(3) | Refused investigation due to | Reason investigation refused | `जिन कारणों से जांच करने से इन्कार किया गया` | Reason | text-ml | 0..1 | C | `ACTION_TAKEN` = REFUSED_INVESTIGATION | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | |
| `IIF1.13.4.TRANSFER_PS` | 13(4) | Transferred to P.S. | Transferred to P.S. | `मामला स्थानान्तरित किया गया, थाने का नाम` | Station transferred to | text | 0..1 | C | `ACTION_TAKEN` = TRANSFERRED | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | Relation to item 5(c) not stated by source (11.2) |
| `IIF1.13.4.TRANSFER_DISTRICT` | 13(4) | District | District transferred to | `जिला` | District of that station | text | 0..1 | C | As above | OFF · COND-F | NONE | VR-TEXT, VR-NOAI | M-NA | V-ENT | NONE | |
| `IIF1.13.ROAC` | 13 | F.I.R. read over … (R.O.A.C) | Read over and admitted correct | `पढ़कर सुनाया और सही पाया गया।` | Fixed printed statement about reading over and giving a copy | N/A (static text) | 1 | C | Always | N/A | NONE | Printed verbatim; no data value stored that asserts it happened | M-BLANK | V-PHYS | NONE; the current template prints a different, unsourced declaration | The prototype has no evidence that a read-over took place |
| `IIF1.13.OIC_SIGNATURE` | 13 | Signature of Officer in charge, Police Station | Signature of Officer in charge, Police Station | `थाना प्रभारी के हस्ताक्षर` | Physical signature | mark | 1 | C | Always | N/A | NONE | Never captured, imaged or simulated | M-BLANK | V-PHYS | PART: a blank `Signature of Officer:` line | Approval in the application is not a signature |
| `IIF1.13.OIC_NAME` | 13/14 (D10) | Name | Name of officer | `नाम` | Name of the signing officer | text | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | PART: `{registering_officer}`, always marker; `FIRDraft.approved_by` holds an unverified typed name that is not printed | Attribution to the officer block is by layout (11.1) |
| `IIF1.13.OIC_RANK` | 13/14 | Rank | Rank | `पद` | Rank of that officer | text | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | PART: `{officer_rank}`, always marker | |
| `IIF1.13.OIC_NO` | 13/14 | No. | No. | `संख्या` | Number of that officer | ref | 1 | B | Always | OFF · REQ-APP | NONE | VR-TEXT, VR-NOAI | M-OFF | V-ENT | NONE | |
| `IIF1.14.INF_SIGNATURE` | 14 | Signature/Thumb impression of the complainant/informant | Signature/Thumb impression of complainant/informant | `शिकायतकर्ता/इतिला देने वाले के हस्ताक्षर/अंगूठे के निशान` | Physical signature or thumb impression | mark | 1 | A (physical act) | Always | N/A | NONE | Never captured, imaged or simulated | M-BLANK | V-PHYS | PART: a blank `Signature of Complainant:` line, plus a `Date:` line the form does not have | |
| `IIF1.15.COURT_DESPATCH_DATETIME` | 15 | Date and time of despatch to the court | Date and time of despatch to the court | `न्यायालय को भेजने की तिथि और समय` | When the FIR was despatched to the court | date and time | 0..1 | B | After registration | OFF · REQ-APP | NONE | VR-DATE, VR-TIME, VR-NOAI | M-OFF | V-ENT | NONE | Outside the prototype workflow (1.4); normally blank in a draft |

### 3.10 Attachment to item 7: physical description of suspect/accused

One row per accused for whom the complainant/informant gives at least one
particular. All 19 fields share these properties unless the row says
otherwise: Item "Att. 7", Card. `0..1` per accused row, Source A,
Applicability "only if the complainant/informant gives any one or more
particulars about the suspect/accused" (printed note, p. 9), Requirement
`COND-F`, If missing `M-NP` (cell left empty), Verification `V-OFF`, Status
`NONE`.

| Field ID | Item | Official field name | English label | Hindi label | Description | Type | Card. | Source | Applicability | Requirement | AI | Validation | If missing | Verification | Status | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `IIF1.07A.01_SL_NO` | Att. 7, col. 1 | Sl. No. | Sl. No. | `क्र. सं.` | Row number | int | 1 per row | D | Row exists | SYS | NONE | Positive, unique, sequential | Not applicable | V-OFF (row order) | NONE | Link to an item 7 entry is held internally; the form does not state the correspondence (11.1) |
| `IIF1.07A.02_SEX` | col. 2 | Sex | Sex | `लिंग` | Sex as described by the informant | text | 0..1 | A | Printed note | COND-F | EXTRACT, only if stated | VR-SPAN; no fixed value list is printed | M-NP | V-OFF | NONE | Not inferred from a name, pronoun or grammatical gender |
| `IIF1.07A.03_DOB_YEAR` | col. 3 | Date/Year of Birth | Date/Year of birth | `जन्मतिथि/वर्ष` | Birth date or year, if the informant knows it | date or year | 0..1 | A | Printed note | COND-F | EXTRACT; SUGGEST year from a stated approximate age, tagged approximate | VR-SPAN, VR-DATE | M-NP | V-OFF | NONE | "About thirty" stays verbatim |
| `IIF1.07A.04_BUILD` | col. 4 | Build | Build | `शारीरिक बनावट` | Body build | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | No value list printed |
| `IIF1.07A.05_HEIGHT_CM` | col. 5 | Height (cms.) | Height (cm) | `कद (से.मी. में)` | Height in centimetres | int, plus words as spoken | 0..1 | A | Printed note | COND-F | EXTRACT; SUGGEST conversion from feet and inches, tagged converted | VR-SPAN; plausible human range, warning only | M-NP | V-OFF | NONE | "Tall", "medium" are not converted to numbers |
| `IIF1.07A.06_COMPLEXION` | col. 6 | Complexion | Complexion | `रंग` | Complexion | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.07_ID_MARKS` | col. 7 | Identification Mark(s) | Identification mark(s) | `पहचान के चिन्ह` | Identifying marks | text-ml | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.08_DEFORMITIES` | col. 8 | Deformities/Peculiarities | Deformities/Peculiarities | `विकृतियॉ/विशिष्टियॉ` | Deformities or peculiarities | text-ml | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.09_TEETH` | col. 9 | Teeth | Teeth | `दॉत` | Description of teeth | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.10_HAIR` | col. 10 | Hair | Hair | `बाल` | Description of hair | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.11_EYES` | col. 11 | Eyes | Eyes | `ऑखे` | Description of eyes | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.12_HABITS` | col. 12 | Habit(s) | Habit(s) | `आदतें` | Habits | text-ml | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.13_DRESS_HABITS` | col. 13 | Dress Habit(s) | Dress habit(s) | `पहनावा` | Dress | text-ml | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | Whether clothing worn at the time belongs here is not stated (11.1) |
| `IIF1.07A.14_LANGUAGE_DIALECT` | col. 14 | Language/Dialect | Language/Dialect | `भाषा/बोली` | Language or dialect spoken by the accused | text | 0..1 | A | Printed note | COND-F | EXTRACT, only if the informant states it | VR-SPAN | M-NP | V-OFF | NONE | Never set from the language of the recording |
| `IIF1.07A.15_BURN_MARK_PLACE` | col. 15 | Burn Mark | Burn mark: place on body | `जले हुए का` | Place on the body of a burn mark | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | A location, not yes/no (2.17) |
| `IIF1.07A.16_LEUCODERMA_PLACE` | col. 16 | Leucoderma | Leucoderma: place on body | `धवल रोग` | Place on the body | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.17_MOLE_PLACE` | col. 17 | Mole | Mole: place on body | `मस्सा` | Place on the body | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.18_SCAR_PLACE` | col. 18 | Scar | Scar: place on body | `घाव` | Place on the body | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |
| `IIF1.07A.19_TATTOO_PLACE` | col. 19 | Tattoo | Tattoo: place on body | `गुदे हुए का` | Place on the body | text | 0..1 | A | Printed note | COND-F | EXTRACT | VR-SPAN | M-NP | V-OFF | NONE | |

### 3.11 Field count

| Group | Fields |
|---|---|
| Item 1 | 5 |
| Item 2 | 3 (two of them repeat over rows (i) to (iii)) |
| Item 3 | 10 |
| Item 4 | 1 |
| Item 5 | 5 |
| Item 6 | 10 |
| Items 7 to 12 | 6 |
| Items 13 to 15 | 14 |
| Attachment to item 7 | 19 |
| **Total** | **73** |

By source class: A informant-provided 41 (including one physical signature);
B police-record 17; C officer legal/procedural 14; D system-generated 1.

### 3.12 CaseSync data with no blank on the form

These are not IIF-I fields. They are listed so that later work does not
invent form positions for them.

| Data | Why it is held | Where it can appear in the document |
|---|---|---|
| Victim particulars (when the victim is not the informant) | Roles must be resolved to fill item 6 correctly | Item 12 working account only, if the human includes it |
| Witness particulars | Present in the current template and scenario bank | Item 12 working account only, if the human includes it |
| Relationship of informant to victim | Role resolution | Item 12 working account only, if the human includes it |
| Per-item property value, type, identifiers | Needed to check item 10 | Item 9 text |
| Vehicle, document and evidence mentions | Evaluation coverage | Item 12 working account only, if the human includes it |
| CaseSync case ID, draft banner, generation timestamp | Traceability and the draft warning | Outside the form body, as a clearly separate draft header and footer |

---

## 4. Information provenance

Everything in sections 4 to 8 is **[CASESYNC]** design. Nothing here is
implemented yet unless section 9 says so.

### 4.1 Four source classes

| Class | Name | Definition | Who may originate a value | Fields |
|---|---|---|---|---|
| A | Informant-provided | A fact the complainant/informant states, in speech or otherwise | The informant. The AI may extract a candidate from the informant's words; an officer may record what the informant says | Items 3(a), 5(b), 6, 7, 8, 9, 10, 12, 14, and the attachment (columns 2 to 19) |
| B | Police-record | A fact that exists in police records or is known to the station, independent of what the informant says | An identified officer only | Items 1, 3(b), 3(c), 4, 5(a), 11, 15, and the officer's name, rank and number |
| C | Officer legal/procedural | A determination or act that the law gives to the police | An identified officer only | Items 2, 5(c), 13 (action, I.O., refusal, transfer, read-over, signature) |
| D | System-generated | A value the software produces deterministically, with no factual claim about the case | The system | Attachment serial number; CaseSync case ID, timestamps and draft markers (not form fields) |

Rules:

1. A value's class is fixed by its field (section 3) and cannot be changed
   by the way the value arrives. An informant who says a police station
   name, an FIR number or "this is a case of theft" has not supplied a class
   B or C value. Those words stay in the transcript, and in the item 12
   working account if the human preparing it includes them.
2. Class B and C fields reject any value whose origin is AI extraction or AI
   suggestion (rule VR-NOAI). This is enforced on the data, not only in the
   user interface.
3. Class D covers only values that say nothing about the facts of the case.
   The system clock is never a source for a class B date or time, and is
   never the reference for resolving a relative date (ADR-FIR-007).
4. "An identified officer only" is a requirement of the proposed
   architecture. The current application cannot identify anyone. A class B
   or C value typed by an unauthenticated operator is recorded as
   human-entered with identity assurance `UNAUTHENTICATED` and is not
   VERIFIED (4.7).

### 4.2 What is preserved for an AI-extracted value

| Element | Requirement |
|---|---|
| Original transcript | The ASR output is stored once, as transcript version 1, and is **immutable**. It records the ASR engine, model and settings, the detected language, the audio reference and, where the engine reports them, confidence figures |
| Corrected transcript | A correction creates a **new transcript version** that points to the version it was made from and records who made it, when and why. Earlier versions remain readable. No operation replaces transcript text in place |
| Source span | For each extracted value: the transcript version, start offset, end offset and the exact text at that span. Offsets are Unicode code point offsets, start inclusive and end exclusive, the convention already used by `docs/asr-evaluation/entity_annotation_schema.json` |
| Extracted value | The span text exactly as it stands, and separately any normalised form (for example an ISO date), with the name of the normalisation applied |
| Extraction confidence | The extractor's score if it produces one, the extractor's identity and version, and the method (`model`, `rule`). A rule-based match has no score; that is recorded as "no score", not as high confidence |
| Candidate status | Whether the value was promoted to a field, left as an unassigned candidate, or discarded, and why |
| Verification status | Section 6 |
| Human corrections | A correction is a **new revision** of the field value. It records the previous revision, the new value, the officer, the time and a reason. The AI-extracted revision is kept |
| Revision history | Append-only. Every field value, role assignment, status change and transcript version can be listed in order. Nothing in the history is edited or deleted while the case exists |

### 4.3 Consequences of correcting a transcript

- Spans are tied to a transcript version. When a new version is created,
  every value whose span lies in the older version is marked **stale** until
  it is re-anchored (the same text is found in the new version) or
  re-extracted.
- A value that was verified against an older version and can no longer be
  anchored returns to PENDING_VERIFICATION.
- The item 12 working account is a separate object (4.6). A new transcript
  version does not change it. It is flagged as prepared from an earlier
  version so that a human can decide whether to revise it.
- The original version 1 is always available beside any corrected version
  on the review screen.

### 4.4 Officer-entered values

A human-entered value has no span and no confidence. Its provenance is who
entered it, with what identity assurance (4.7), the time, and optionally a
note on the basis ("asked the informant", "from station record"). A human
may enter a class A value directly; it is then recorded as human-recorded
informant information, not as AI-extracted.

### 4.5 What provenance does not do

Provenance shows where a value came from. It does not make the value true.
A high extraction confidence never substitutes for verification, and no
confidence threshold promotes a value to VERIFIED.

### 4.6 Item 12: three layers (ADR-FIR-001)

Proposed, not implemented. The three layers are separate objects.

| Layer | What it is | Who changes it | History | Relation to item 12 |
|---|---|---|---|---|
| A. Original ASR transcript | The engine's output: transcript version 1, with the source recording reference and engine metadata where available | Nobody. Immutable | Fixed | Never becomes the item 12 account automatically |
| B. Corrected transcript | A later transcript version made by a human correcting an earlier one | A human operator; each correction is a new version, attributable to its author and time where the system supports that information | Every version is kept, each pointing to the one it was made from | Source material for candidates and for the account |
| C. Item 12 working account | A separate human-reviewed account prepared for item 12 | A human operator, by explicit action; may be edited and corrected | Its own revision history, independent of the transcript's | This, and only this, is what item 12 of the draft shows |

Rules:

1. The working account does not exist until a human creates it. A human
   may start it from a transcript version they select, or write it; either
   way the act is theirs and is recorded.
2. Each revision of the working account records the transcript version or
   versions it was prepared from.
3. The system does not summarise, rewrite, translate or complete the
   account, and keeps it in the language of the statement (ADR-FIR-008).
4. Editing the account never alters any transcript version, and the
   reverse.
5. The working account is working text in a prototype draft. It is not an
   officially registered FIR and carries no legal approval.

### 4.7 Human review and officer verification (ADR-FIR-005)

| | Unauthenticated human review | Authenticated officer verification |
|---|---|---|
| Who | Whoever is using the application | A police officer whose identity the system has established |
| Available in the current application | Yes, in the limited form of section 9 | **No. The application has no authentication** |
| Identity recorded | A typed name, recorded as unverified text. Not proof of identity | An authenticated identity |
| Recorded as | A review record with identity assurance `UNAUTHENTICATED` | A review record with identity assurance `AUTHENTICATED_OFFICER` |
| Effect on the verification axis | None. The field stays PENDING_VERIFICATION | The field may become VERIFIED |

Identity assurance is part of the review record, that is, of provenance.
It is not a third status axis.

---

## 5. Internal data model requirements

Conceptual entities only. This is not a database schema, and no model in
`backend/models/models.py` is changed by this document.

### 5.1 Entities

| Entity | Purpose | Cardinality per case | Key conceptual content | IIF-I items served |
|---|---|---|---|---|
| Case | Container for one intake | 1 | Identifier, language, workflow state, timestamps | None directly |
| Transcript | Versioned text of what the ASR engine produced and of human corrections to it (layers A and B, 4.6) | 1..n versions | Section 4.2; version 1 immutable | None directly. Source of class A candidates and of material for the item 12 working account |
| Item 12 working account | The separate human-reviewed account (layer C, 4.6) | 0..1, with 1..n revisions once created | Text in the original language; the transcript version(s) each revision was prepared from; author and time where supported | 12 |
| Informant | The person giving the information | 1 | Name, father's/husband's name and which relation, date or year of birth, nationality, passport details, occupation, address, telephone | 6, 14 |
| Victim | A person harmed, when stated | 0..n | Name and such particulars as are stated; link to the informant when they are the same person | None (12 only) |
| Occurrence | When and where | 1 | Day, date from/to, time period, time from/to, each with precision and spoken form; address | 3(a), 5(b) |
| Accused | A person the informant accuses or suspects | 0..n | Category (known, suspected, unknown) set by the officer; particulars as stated | 7 |
| Accused physical description | Attachment row | 0..1 per accused | The 18 descriptive columns | Attachment |
| Property | An item of property | 0..n | Description, stated value, identifiers, whether stolen or otherwise involved | 9, 10 |
| Witness | A person said to have seen or know of the occurrence | 0..n | Name or description as stated | None (12 only) |
| Reporting details | How and when the information reached the station | 1 | Information-received date and time, General Diary entry and time, type of information, delay reasons | 3(b), 3(c), 4, 8 |
| Police station details | Station identity and locality data | 1 | District, station, beat, direction and distance, outside-limits station and district | 1, 5(a), 5(c) |
| Legal classification | Acts and sections | 0..n rows | Act, sections, other acts and sections | 2 |
| Investigation action | Action taken and related entries | 1 | Chosen alternative, I.O. name/rank/number, refusal reason, transfer station and district, inquest/U.D. reference, court despatch | 11, 13, 15 |
| Registration details | FIR number, year, date; officer name, rank, number | 1 | Officer-entered only; never generated | 1, 13 |
| Extracted entity | A candidate found in a transcript | 0..n | Type, span, extractor, score, candidate status | Feeds class A fields |
| Field provenance | Origin of each field value revision | 1 per revision | Section 4 | All |
| Field value | The current and past values of one field | 1 per field instance | Value, availability state, verification state, revisions | All |
| Review record | An act of review | 0..n | Reviewer, identity assurance (`UNAUTHENTICATED` or `AUTHENTICATED_OFFICER`, 4.7), time, scope (field, section or document), outcome, notes | All |
| FIR document | A rendered "CaseSync FIR Draft — Academic Prototype" (ADR-FIR-002) | 0..n versions | The field value revisions and the item 12 account revision it was rendered from, layout version, draft marking, file reference | Whole form |

### 5.2 Requirements on the model

1. **Informant and victim are separate.** A victim record may point to the
   informant ("the informant is the victim") but the model never assumes
   it. With no statement either way, the relationship is NOT_ASSESSED.
2. **Roles are assignments, not properties of a name.** A person mentioned
   in the transcript is first an unassigned candidate. A role (informant,
   victim, accused, witness, other) is a separate, revisable assignment
   with its own provenance and verification. One person may hold more than
   one role.
3. **Multiple accused, victims, witnesses and property items** are
   supported, in the order the officer sets.
4. **One-to-many data renders into single blanks.** Items 7 and 9 receive
   an ordered rendering of their records; overflow goes to a separate
   sheet, as the form permits.
5. **Class B and C entities hold no AI-originated data** (4.1, rule 2).
6. **Every field value carries the two states of section 6** and at least
   one provenance record.
7. **Nothing is overwritten.** Transcript versions, field value revisions,
   role assignments, review records and document versions are append-only.
8. **Address is stored per owner.** The informant's address and the place
   of occurrence are different fields of different entities, even when the
   text is identical.
9. **A document version is reproducible.** It records exactly which
   revisions it rendered, so that the same inputs give the same document.
10. **Victim and witness data never acquire a form position** unless a
    verified source for one is found (3.12).

---

## 6. Field status model

### 6.1 Evaluation of the seven candidate states

The candidate list mixes three different questions:

| Candidate | Question it answers |
|---|---|
| PROVIDED, NOT_PROVIDED, UNCLEAR, NOT_APPLICABLE | Is there a value, and if not, why not? |
| OFFICER_ENTRY_REQUIRED | Who must supply it? (also implies no value yet) |
| PENDING_VERIFICATION, VERIFIED | Has an officer confirmed it? |

As one mutually exclusive list these contradict each other or lose
information. A name extracted from speech is PROVIDED *and*
PENDING_VERIFICATION. "The informant gave no phone number", once an officer
confirms it, is NOT_PROVIDED *and* VERIFIED. A single list can express
neither.

### 6.2 Recommended model: two axes and an origin

**Axis 1, availability** (exactly one per field):

| State | Meaning | Allowed for classes |
|---|---|---|
| NOT_ASSESSED | Nothing has yet looked for this value. The initial state | A, B, C |
| PROVIDED | A single value is present | A, B, C, D |
| UNCLEAR | Something was found but it is not usable as a single value. Carries a reason: `MULTIPLE_CANDIDATES`, `ROLE_UNRESOLVED`, `CONTRADICTORY`, `LOW_CONFIDENCE`, `UNINTELLIGIBLE`, `STALE_SPAN`, `VALIDATION_WARNING` | A |
| NOT_PROVIDED | The informant did not supply it | A |
| NOT_APPLICABLE | The field does not apply to this case | A, B, C |
| OFFICER_ENTRY_REQUIRED | An officer must supply it and has not yet | B, C |

NOT_ASSESSED is an addition to the candidate list. Without it, a field the
system never tried to extract would have to be shown as NOT_PROVIDED, which
would be a false statement about the informant.

**Axis 2, verification** (exactly one per field):

| State | Meaning |
|---|---|
| PENDING_VERIFICATION | No authenticated officer has confirmed the current availability state and value. A field that has had only unauthenticated human review is still in this state |
| VERIFIED | An authenticated officer has confirmed exactly the current revision. Not reachable in the current application, which has no authentication (ADR-FIR-005) |

The AI never sets VERIFIED (ADR-FIR-003). Unauthenticated human review is
recorded in the review record (4.7) and shown in the review interface, but
it does not move this axis.

**Origin** is not a status. It is the provenance of the current revision
(section 4): `AI_EXTRACTED`, `AI_SUGGESTED`, `HUMAN_ENTERED`,
`SYSTEM_GENERATED`. Who entered a `HUMAN_ENTERED` value, and with what
identity assurance (`UNAUTHENTICATED` or `AUTHENTICATED_OFFICER`), is part
of the same provenance (4.7). Human review of an AI value is a separate
review record: it does not change the value's origin, which stays
`AI_EXTRACTED` or `AI_SUGGESTED`, and it does not change the verification
axis. Human entry, human review and AI extraction therefore remain
distinguishable for every revision (ADR-FIR-012). No origin or review by an
unauthenticated operator implies that the operator is a police officer.

### 6.3 Allowed combinations

| Availability | PENDING_VERIFICATION | VERIFIED |
|---|---|---|
| NOT_ASSESSED | Yes | No |
| PROVIDED | Yes | Yes |
| UNCLEAR | Yes | No. It must first be resolved to another state |
| NOT_PROVIDED | Yes (the system found nothing) | Yes (an officer confirms the informant did not state it) |
| NOT_APPLICABLE | No | Yes. Set only by an officer, or by a fixed dependency on an officer-entered field (for example item 13(2) fields when another alternative is chosen) |
| OFFICER_ENTRY_REQUIRED | Yes | No |

Further rules:

1. Any change of value or availability resets verification to
   PENDING_VERIFICATION, unless the change is made by the officer as part
   of the verifying act.
2. The AI may set only NOT_ASSESSED → PROVIDED, UNCLEAR or NOT_PROVIDED, and
   only on class A fields. It never sets NOT_APPLICABLE or VERIFIED.
3. A class B or C field entered by an authenticated officer becomes
   PROVIDED and VERIFIED in one act (V-ENT in section 3). Entered by an
   unauthenticated operator, it becomes PROVIDED and stays
   PENDING_VERIFICATION.
4. Class D values are PROVIDED; their verification is the officer's
   confirmation of the thing they number or label.
5. Rendering.
   - *Target rule (proposed architecture):* only `PROVIDED + VERIFIED`
     renders as content in the document.
   - *Interim rule (ADR-FIR-012, owner-approved), for the current
     unauthenticated prototype:* a PROVIDED value renders as content when
     its origin is `HUMAN_ENTERED`, or when its origin is `AI_EXTRACTED` or
     `AI_SUGGESTED` and a review record shows that a human explicitly
     reviewed and accepted that revision. An AI value with no such
     acceptance never renders. A rendered value is still
     PENDING_VERIFICATION: rendering depends on provenance and the review
     record, not on the verification axis. The document visibly identifies
     itself as an academic prototype and states that no field has
     undergone authenticated officer verification.
   - *Missing and not-applicable fields (ADR-FIR-006):* the explicit status
     is shown in the review interface, and the form blank is left empty in
     the rendered document. No "Nil", dash or "Not stated" is printed.
   - Any field that does not render keeps the document's outstanding-field
     list non-empty.

### 6.4 Relation to the existing markers

| Marker in `FIRService._get_default` | Nearest state in this model |
|---|---|
| `missing` — "[Not found in complaint]" | NOT_PROVIDED + PENDING_VERIFICATION |
| `unavailable` — "[Not available - to be entered by officer]" | OFFICER_ENTRY_REQUIRED |
| `unresolved` — "[Unresolved - officer to confirm] Mentioned in statement: …" | UNCLEAR (`MULTIPLE_CANDIDATES` or `ROLE_UNRESOLVED`) |
| `undetermined` — "[Unresolved - not determined automatically; officer to record from statement]" | NOT_ASSESSED |
| `legal_reference_unset` | Not a field state; concerns the sub-title, which the draft does not print (ADR-FIR-002) |

The existing markers are text inside the draft. This model makes them data.

### 6.5 Document-level state

The document's state is derived from its fields and is not a field status.
The existing `CaseStatusEnum` (DRAFT, REVIEWED, APPROVED, REJECTED) is a
workflow state of the case and stays separate (ADR-FIR-004). Its APPROVED
value records that an unauthenticated person pressed "approve"; it is not
authenticated officer approval and does not make any field VERIFIED. How
the two relate (for example, whether a case may leave DRAFT while a field
is NOT_ASSESSED or UNCLEAR) is not decided and is left to implementation
design (ADR-FIR-004, open remainder).

---

## 7. AI and human responsibility matrix

Columns:

- **Extract**: can the AI extract it from speech as a candidate?
- **Suggest**: can the system suggest a value not literally spoken?
- **Officer enters**: must an officer enter it?
- **Officer verifies**: must an authenticated officer verify it? This
  column describes the proposed architecture. The current application
  offers unauthenticated human review only (4.7).
- **Auto-populate**: may the system place the value in the document without
  retyping? In the proposed architecture, once an authenticated officer has
  verified it. In the current unauthenticated prototype, under the interim
  rule of ADR-FIR-012: once a human has entered it, or has explicitly
  reviewed and accepted an AI-extracted or AI-suggested value. Such a value
  is still PENDING_VERIFICATION, and the document says that no field has
  undergone authenticated officer verification. "Yes" in this column never
  means that an AI value may render without human acceptance.

"No" in Extract and Suggest is absolute: the AI must not determine legal
sections, FIR numbers, police jurisdiction, General Diary records, official
registration details or investigation actions, whatever the transcript
contains.

| Field(s) | Extract | Suggest | Officer enters | Officer verifies | Auto-populate |
|---|---|---|---|---|---|
| `IIF1.01.DISTRICT`, `IIF1.01.POLICE_STATION` | No | No | Yes | Entry is verification | Yes |
| `IIF1.01.YEAR`, `IIF1.01.FIR_NO`, `IIF1.01.FIR_DATE` | No | No | Yes | Entry is verification | Yes |
| `IIF1.02.ACT`, `IIF1.02.SECTIONS`, `IIF1.02.OTHER_ACTS_SECTIONS` | No | No | Yes | Entry is verification | Yes |
| `IIF1.03A.OCC_DAY` | Yes, if spoken | Yes: weekday computed from a verified single date | No | Yes | Yes |
| `IIF1.03A.OCC_DATE_FROM`, `IIF1.03A.OCC_DATE_TO` | Yes | Yes: a relative date resolved only against a reference date a human has explicitly entered and confirmed, never the recording or upload time; the spoken expression is kept and the value tagged as resolved (ADR-FIR-007) | No | Yes | Yes |
| `IIF1.03A.OCC_TIME_PERIOD` | Yes, verbatim | No | No | Yes | Yes |
| `IIF1.03A.OCC_TIME_FROM`, `IIF1.03A.OCC_TIME_TO` | Yes | No | No | Yes | Yes |
| `IIF1.03B.INFO_RECEIVED_DATE`, `IIF1.03B.INFO_RECEIVED_TIME` | No | No | Yes | Entry is verification | Yes |
| `IIF1.03C.GD_ENTRY_NO`, `IIF1.03C.GD_TIME` | No | No | Yes | Entry is verification | Yes |
| `IIF1.04.INFO_TYPE` | No | No | Yes | Entry is verification | Yes |
| `IIF1.05A.DIRECTION_DISTANCE`, `IIF1.05A.BEAT_NO` | No | No | Yes | Entry is verification | Yes |
| `IIF1.05B.OCC_ADDRESS` | Yes | No | No | Yes | Yes |
| `IIF1.05C.OUTSIDE_PS_NAME`, `IIF1.05C.OUTSIDE_DISTRICT` | No | No | Yes, when applicable | Entry is verification | Yes |
| `IIF1.06A.INF_NAME` | Yes | Yes: which mentioned person is the informant (a role suggestion, not a new value) | No | Yes | Yes |
| `IIF1.06B.INF_RELATIVE_NAME` | Yes | No | No | Yes | Yes |
| `IIF1.06C.INF_DOB_YEAR` | Yes | Yes: year from a stated age, tagged approximate | No | Yes | Yes |
| `IIF1.06D.INF_NATIONALITY` | Yes, only if stated | No | No | Yes | Yes |
| `IIF1.06E.*` (passport number, issue date, issue place) | Yes, only if stated | No | No | Yes | Yes |
| `IIF1.06F.INF_OCCUPATION` | Yes | No | No | Yes | Yes |
| `IIF1.06G.INF_ADDRESS` | Yes | Yes: which mentioned address is the informant's own | No | Yes | Yes |
| `IIF1.06H.INF_TEL_NO` | Yes | Yes: which mentioned number is the informant's own | No | Yes | Yes |
| `IIF1.07.ACCUSED_DETAILS` | Yes: particulars as stated | Yes: which mentioned persons are in the accused role. Never the category known/suspected/unknown | Officer sets the category | Yes | Yes |
| `IIF1.07A.02` to `IIF1.07A.19` | Yes | Only unit conversion for height and year from stated age, both tagged | No | Yes | Yes |
| `IIF1.07A.01_SL_NO` | No | System-generated | No | Row order confirmed by officer | Yes |
| `IIF1.08.DELAY_REASONS` | Yes: reasons as stated | No. Whether there was delay is not decided by the system | Officer decides applicability | Yes | Yes |
| `IIF1.09.PROPERTY_PARTICULARS` | Yes | No | No | Yes | Yes |
| `IIF1.10.PROPERTY_TOTAL_VALUE` | Yes: a total the informant states | Yes: arithmetic sum, only when every item value is verified | No | Yes | Yes |
| `IIF1.11.INQUEST_UD_NO` | No | No | Yes, if any | Entry is verification | Yes |
| `IIF1.12.FIR_CONTENTS` (Item 12 working account) | No. The transcript never becomes the account automatically (ADR-FIR-001) | No summary, rewrite, translation or completion | A human prepares, edits and corrects it, by explicit action | Yes | Yes: the reviewed account revision, with the transcript version(s) it was prepared from recorded |
| `IIF1.13.ACTION_TAKEN` and all `IIF1.13.2.*`, `IIF1.13.3.*`, `IIF1.13.4.*` | No | No | Yes | Entry is verification | Yes |
| `IIF1.13.ROAC` | No | No | Physical act; not recorded as data | Not applicable | Static text only |
| `IIF1.13.OIC_SIGNATURE`, `IIF1.14.INF_SIGNATURE` | No | No | Physical act | Not applicable | Never. The space is left blank |
| `IIF1.13.OIC_NAME`, `IIF1.13.OIC_RANK`, `IIF1.13.OIC_NO` | No | No | Yes | Entry is verification | Yes |
| `IIF1.15.COURT_DESPATCH_DATETIME` | No | No | Yes | Entry is verification | Yes |

Limits on "Suggest":

- A suggestion is always shown as a suggestion, with the rule that produced
  it, and never enters a field without an officer's action.
- Suggestions are limited to the four kinds in the table: role assignment
  among people, addresses or numbers actually mentioned; calendar
  arithmetic; unit conversion; summation of verified amounts. No suggestion
  introduces a fact that is not in the transcript or in verified data.

---

## 8. Validation and edge cases

General rule for every case below: **no missing fact is invented**, the
informant's words are kept verbatim in the transcript, and the outcome is
expressed with the states of section 6.

| # | Case | Handling |
|---|---|---|
| 8.1 | Different informant and victim | Two person records with separate role assignments. Item 6 takes the informant only. The victim's particulars have no blank on the form and can appear only within the item 12 working account. If it is not stated whether the informant is the victim, the relationship is NOT_ASSESSED and the officer is prompted; the system does not assume either answer |
| 8.2 | Multiple accused | One Accused record per person, ordered by the officer. Item 7 renders them as numbered entries; beyond the printed lines, a separate sheet. One attachment row per accused who has at least one described particular |
| 8.3 | Unknown accused | When the informant says they do not know or did not see who it was, that statement is extracted with its span and offered to the officer. The category UNKNOWN is set by the officer. With no statement about the accused at all, item 7 is NOT_PROVIDED pending the officer. The system never writes "unknown persons" by itself |
| 8.4 | Partially identified accused | Whatever is stated (a first name, a nickname, "my neighbour", a vehicle, clothing) is stored as stated. Missing parts are NOT_PROVIDED individually. No full name is built from a partial one, and two partial mentions are not merged into one person without the officer |
| 8.5 | Multiple properties | One Property record per item. Item 9 renders an ordered list. Items are not merged or summarised |
| 8.6 | Missing property values | The item's value is NOT_PROVIDED. Item 10 is then not suggested by summation. A total stated by the informant may still be extracted for item 10. If the stated total and the sum of stated item values differ, item 10 is UNCLEAR (`CONTRADICTORY`) and both figures are shown |
| 8.7 | Different informant and occurrence addresses | `IIF1.06G` and `IIF1.05B` are filled independently. Each extracted location is an unassigned candidate until assigned to one of them, or to neither. One location is never copied into both by default, which is what the current generator does |
| 8.8 | Approximate dates and times | The value is stored with precision `approximate` and the words as spoken ("around nine at night", "last week"). The document shows the approximation. An approximate value is PROVIDED, not UNCLEAR. A phrase too vague to give any date stays in the transcript (and in the item 12 account if the human includes it) and the date field is NOT_PROVIDED. A relative expression ("yesterday", `कल`) is resolved only against a reference date a human has explicitly entered and confirmed, never against the recording or upload time; until then the field is UNCLEAR and the expression is kept with its span (ADR-FIR-007) |
| 8.9 | Date ranges | `OCC_DATE_FROM` and `OCC_DATE_TO` are both filled, with times where stated; VR-ORDER applies. "Between Friday night and Monday morning" gives a range, not a single date. `OCC_DAY` is left NOT_APPLICABLE for a range unless the open question in 11.1 is answered otherwise |
| 8.10 | Delayed reporting | The system does not decide that a report is delayed. It shows the occurrence dates and, once the officer has entered it, the information-received date. Reasons stated by the informant are extracted for item 8. If the officer treats the report as delayed and no reason was stated, item 8 is NOT_PROVIDED and the officer is prompted to ask |
| 8.11 | Uncertain statements | Hedged statements ("I think", "maybe", "शायद") are extracted with the hedge inside the span. The field is UNCLEAR (`LOW_CONFIDENCE`) until the officer resolves it. The hedge is kept in every transcript version, and the system never removes it from the item 12 working account |
| 8.12 | Contradictory statements | All conflicting values are kept as candidates with their spans. The field is UNCLEAR (`CONTRADICTORY`). The system does not choose, by position, frequency or confidence |
| 8.13 | Corrected information | *Self-correction in speech* ("on the fourth, no, the fifth"): both values are candidates; the later one may be suggested as the informant's correction, with both spans shown; the field stays UNCLEAR until the officer confirms. *Correction by the officer*: a new revision (4.2). *Correction of the transcript*: a new transcript version (4.3). The original is never overwritten |
| 8.14 | Missing phone number | `IIF1.06H` is NOT_PROVIDED. No number is taken from elsewhere. A number that is spoken but may belong to another person (a caller in a fraud account, a relative) is an unassigned candidate and fills `IIF1.06H` only when the officer assigns it |
| 8.15 | No witnesses | The form has no witness item, so there is nothing to mark. A statement that nobody saw the occurrence stays in the transcript, and in the item 12 working account if the human includes it. Internally the witness list is empty with the statement's span attached. The system does not add a witness section to the document |
| 8.16 | Not-applicable fields | NOT_APPLICABLE is set by an officer, or follows mechanically from an officer-entered field (the unused alternatives of item 13; item 5(c) when the officer records the place as within limits). The AI never sets it. The status is shown explicitly in the review interface and the form blank is left empty in the rendered draft (ADR-FIR-006) |
| 8.17 | Information requiring police verification | Every class A value needs officer verification before it is rendered. In addition, statements whose truth the police would have to establish (identity of the accused, ownership and value of property, the address of a place) are rendered, when verified, as what the informant stated. Verification in CaseSync means "the officer confirms this is what the informant said and that it is recorded in the right field". It does not mean the fact has been investigated. In the current application, which has no authentication, the most that can be recorded is unauthenticated human review (4.7) |

Additional validation rules:

1. A class B or C field can never be populated from the transcript, even
   when the transcript contains matching words.
2. No field has a default value. In particular: nationality, type of
   information, district, police station, action taken.
3. Dates of occurrence later than the information-received date, a "from"
   later than a "to", and a date of birth in the future raise warnings; none
   is silently corrected.
4. Numbers are kept as spoken and as normalised. ASR output that formats
   digits and a reference transcript that writes numbers as words must both
   resolve to the same normalised value (see
   `docs/asr-evaluation/benchmark_normalization.md`).
5. Hindi, English and mixed speech are all valid input. The language of the
   recording never determines the value of any field.

---

## 9. Existing implementation gap analysis

Based on reading the files listed in the task brief at HEAD `01922cf`, plus
`backend/routes/ner.py`, `backend/routes/upload.py`, `backend/core/config.py`,
`backend/main.py` and `frontend/src/api/api.js` in part. No code was run.
"Requires verification" marks points that reading alone cannot settle.

The earlier audit (`docs/asr-evaluation/fir_scenario_design_audit.md`) was
checked against the code. Its description of the template, data model,
routes and review screen still matches the files read.

### 9.1 Current functionality

| Capability | Status | Evidence |
|---|---|---|
| Audio upload and cloud transcription | Implemented | `frontend/src/pages/Upload.jsx` `handleUpload`; `backend/routes/upload.py` `upload_audio` |
| Original transcript preserved immutably | Not implemented | `Transcript.text` is one column (`models.py`). `update_transcript` (`routes/upload.py`) replaces it in place, with no version, no author and no status check |
| ASR confidence stored | Not implemented | `Transcript` has no confidence column |
| Entity extraction with source spans | Partially implemented | `NERService._collect` and `_real_extract` record `start`, `end`, `source`, `score`, `promoted` in `Entity.raw_entities`. Only PER, LOC and date patterns; values are three flat lists |
| Extraction limited to verbatim spans | Implemented | `NERService._source_span`; `NER_MIN_CONFIDENCE = 0.6` |
| Role assignment (informant, victim, accused, witness) | Not implemented | `FIRService.generate_fir_draft` prints all names as complainant candidates |
| Separate informant address and place of occurrence | Not implemented | The same `locations` list fills `{complainant_address}` and `{incident_location}` |
| Telephone extraction with owner | Partially implemented | `FIRService._extract_phone` takes the first 10-digit run; no span stored, no owner |
| Structured FIR record | Not implemented | `FIRDraft.content` is one `Text` column |
| Item 12 as a separate human-reviewed working account (ADR-FIR-001) | Not implemented; current behaviour is contrary to the decision | `FIRService.generate_fir_draft` puts `entities['incident']`, which `NERService._extract_incident_summary` sets to the whole transcript, into `{incident_description}` with no human step. There is no account object, no link to a transcript version and no account history |
| Document identity "CaseSync FIR Draft — Academic Prototype" (ADR-FIR-002) | Partially implemented | The template is titled "FIRST INFORMATION REPORT" with a draft banner beneath; `PDFService._build_pdf_elements` adds the title "FIRST INFORMATION REPORT (FIR)". No statutory sub-title is printed unless `FIR_LEGAL_REFERENCE_EN/_HI` is configured |
| Authenticated officer verification (ADR-FIR-005) | Not implemented | No authentication anywhere. "Reviewed" and "Approved" in `update_case_status` are status flags set by any caller; the name stored in `FIRDraft.reviewed_by` / `approved_by` is unverified free text |
| Relative-date resolution against a confirmed reference date (ADR-FIR-007) | Not implemented | Relative dates are not recognised at all (`NERService` date patterns) |
| IIF-I item structure | Not implemented | `FIRService._get_english_template` / `_get_hindi_template` hold a 12-item layout with no cited source |
| No invented values | Implemented | Markers in `FIRService._get_default`; `backend/tests/test_fir_correctness.py` |
| No legal sections generated | Implemented | Same tests; `FIRService._legal_reference` prints only configured text |
| Field status as data | Not implemented | Four marker strings inside the text (6.4) |
| Per-field verification | Not implemented | Only case-level `CaseStatusEnum` in `routes/review.py` `update_case_status` |
| Officer entry of police-record fields | Partially implemented | `FIRGenerateRequest` has `complainant_name`, `complainant_address`, `police_station`; `Upload.jsx` calls `generateFIR(case_id)` with no options; otherwise the officer types into one textarea in `frontend/src/pages/Review.jsx` |
| Human corrections kept alongside the original | Not implemented | `update_fir_draft` (`routes/fir.py`), `edit_fir_content` (`routes/review.py`) and `update_entities` (`routes/ner.py`) overwrite. `update_entities` does not touch `raw_entities`, so spans and lists can diverge |
| Revision history | Not implemented | Only `officer_notes`, appended with a timestamp in `edit_fir_content` |
| Document versions | Not implemented | One draft per case (`fir_drafts.case_id` unique). PDFs are separate files (`services/pdf_service.py` `_finalize_pdf`) not tied to a content revision |
| Officer identity | Not implemented | `ReviewStatusUpdate.officer_name` is an optional free-text string; no authentication dependency appears in `backend/main.py` or in any route read |
| Protection of an approved draft | Partially implemented | `update_fir_draft`, `edit_fir_content`, `regenerate_fir` and the PDF delete/regenerate routes refuse when APPROVED. `generate_fir` (`routes/fir.py`) overwrites the draft and resets it to DRAFT without that check; `update_entities` and `update_transcript` have no check |
| PDF export | Implemented, not form-shaped | `PDFService._build_pdf_elements` re-flows the text line by line. `routes/pdf.py` `generate_pdf` does not check status |
| Bilingual form (Hindi over English on one form) | Not implemented | One template per case language |
| Hindi rendering in PDF | Requires verification | `PDFService.__init__` calls `_setup_styles` before `_register_fonts`, so by reading the `HindiText` style is created before any Devanagari font is registered. Not confirmed by running |
| Draft marking on the document | Partially implemented | A banner line in the template text, which is editable and can be deleted |

### 9.2 IIF-I coverage of the current template

| IIF-I item | In current template? |
|---|---|
| Sub-title "(Under Section 173 BNSS)" | Configurable line only (`FIR_LEGAL_REFERENCE_EN/_HI`), marker when unset |
| 1 District, PS, Year, FIR No., Dated | District, P.S. and FIR No. as placeholders; Year and Dated absent |
| 2 Acts and sections | Absent |
| 3(a) Occurrence | Single date and single time; no day, range or period |
| 3(b) Information received | Present as "DATE & TIME OF REPORT" |
| 3(c) General Diary reference | Absent |
| 4 Type of information | Present; "Electronic" not modelled |
| 5(a), 5(b) | Present |
| 5(c) Outside limits | Absent |
| 6 Complainant/Informant | Name, address, contact number only. Seven of ten blanks absent |
| 7 Accused | One free-text slot |
| Attachment to item 7 | Absent |
| 8 Delay reasons | Absent |
| 9 Property particulars | One free-text slot |
| 10 Total value | Absent |
| 11 Inquest/U.D. | Absent |
| 12 F.I.R. contents | Present as item 10, the verbatim transcript |
| 13 Action taken | Blank lines; the four alternatives, I.O. rank and number, read-over statement absent |
| 14 Signature/Thumb impression | Blank line |
| 15 Despatch to court | Absent |

Present in the current template and **not** on the form: `CASE ID`; the
draft banner; item 12 "WITNESSES (if any)"; the complainant's "I hereby
declare…" sentence and its date line; `STATION` in the police block; the
generation footer.

### 9.3 Points that later work must handle deliberately

1. **The form's sub-title is not printed, and the existing tests already
   agree.** `backend/tests/test_fir_correctness.py` asserts that generated
   text contains none of "BNSS", "Section", "173" and similar unless
   configured (around lines 101 and 196). The form prints "(Under Section
   173 BNSS)" as fixed text, but ADR-FIR-002 decides that the draft prints
   no statutory sub-title. Those tests therefore stay valid. The
   `FIR_LEGAL_REFERENCE_EN/_HI` settings can still put a legal reference on
   the draft if someone configures them; whether to keep that path is an
   implementation question for later work.
2. **The in-app recording guide does not match item 6.** `recordingGuide` in
   `Upload.jsx` asks for name, address, date and time, location, accused,
   witnesses, description and police station. It does not prompt for
   father's/husband's name, date of birth, occupation, telephone, delay
   reasons or property, and it does prompt for two things that are not
   informant-supplied form fields (witnesses, police station).
3. **The configured NER model has no date label** and is English-only
   (`dslim/bert-base-NER` hard-coded in `NERService._load_model`;
   `settings.NER_MODEL` unused). Most class A fields in section 3 have no
   extractor of any kind today.
4. **`Entity` is one row of three lists per case.** It cannot represent
   roles, repeated persons, property or per-value status.
5. **The mapping from `docs/asr-evaluation/entity_annotation_schema.json`
   categories to field IDs has not been made.** Requires verification
   before the evaluation set is tied to this specification.

### 9.4 Proposed future architecture (not current functionality)

Sections 4 to 8 are proposals. None of the following exists in the
repository: transcript versions; the item 12 working account and its
history; field values with two-axis status; role assignments; provenance
records; review records with identity assurance; entry forms for class B
and C fields; an IIF-I layout renderer with bilingual labels; document
versions; authentication.

The decisions in section 11.3 govern this proposed architecture. Recording
a decision there does not mean the application implements it.

---

## 10. Acceptance criteria

The field specification is complete when all of the following hold.

**Source fidelity**

1. Every numbered item 1 to 15 and the attachment to item 7 appears in
   section 2 with its English wording, Hindi wording and Gazette page.
2. Every blank printed on the form maps to exactly one field ID in section
   3, and every field ID maps to a printed blank or printed static text.
3. An independent reader, comparing section 2 with Gazette pages 6 to 9,
   finds no missing or added item, sub-item or attachment column.
4. A reader of Hindi has confirmed the Hindi transcription against the page
   images, or the differences are recorded.
5. Every discrepancy in the source that affects a field is listed in 0.4
   and is either resolved by a cited source or carried in section 11.

**Specification completeness**

6. Each of the 73 field IDs has all 17 columns filled, with no cell reading
   "TBD".
7. No field is classified mandatory on the basis of its presence alone;
   every `COND-F` cites wording printed on the form and every `COND-C` is
   visibly a CaseSync inference.
8. Every class B and C field has AI eligibility `NONE` in section 3 and
   "No / No" in section 7.
9. Every one of the seventeen edge cases in section 8 names the resulting
   field states.
10. The status model in section 6 admits no combination that section 6.3
    forbids, checked by enumerating all twelve pairs.
11. Section 9 gives a status and a file reference for every capability the
    specification depends on.

**Usability for later work**

12. A backend developer can list, from sections 3 and 5 alone, the entities
    and fields to implement, without consulting the Gazette.
13. A frontend developer can derive from section 3 which fields are officer
    inputs, which are AI candidates to confirm, and which are physical
    blanks.
14. An evaluator can derive from sections 3 and 7 the expected outcome for
    each field of a scenario, including fields whose correct outcome is
    NOT_PROVIDED or OFFICER_ENTRY_REQUIRED.
15. Field IDs are used unchanged in at least the next implementation
    design; any rename is recorded here.

**Governance**

16. The project owner has reviewed section 11, and every entry there has a
    status (RESOLVED, PROVISIONAL or OPEN) and a stated authority. Entries
    left OPEN are acceptable; entries with no status are not.
17. The document contains no claim of legal compliance or police
    authorization.

**Interim rendering (ADR-FIR-012)**

18. The rendering rules in 6.3 let no AI-extracted or AI-suggested value
    render without a recorded, explicit human acceptance, and let no
    rendered value be VERIFIED in the unauthenticated prototype.
19. Nowhere does the specification treat human entry, human review or
    acceptance as authenticated officer verification, or describe an
    unauthenticated operator as a police officer.
20. The specification requires the generated document to identify itself
    visibly as an academic prototype and to state that no field has
    undergone authenticated officer verification, and requires provenance
    that distinguishes human entry, human review and AI extraction.

Criteria 1, 2, 5 to 11 and 17 to 20 were checked by the author. Criteria 3,
4 and 12 to 15 need other people and are not yet met. Criterion 16 is met:
every entry in section 11 has a status and an authority, and ADR-FIR-012
has been approved by the owner. Entries that remain OPEN or PROVISIONAL
there are still unsettled.

---

## 11. Decision register, open questions and assumptions

### 11.0 How to read this register

Register date: 2026-11-14 (revision 3 of this document; the register was
introduced in revision 2).

Every question that appeared in section 11 of revision 1 is still here, with
its original number, so that references such as "11.1, question 3" elsewhere
in the document stay valid. Section 11.5 lists them one by one.

**Status**

| Status | Meaning |
|---|---|
| RESOLVED | A decision has been made by someone entitled to make it, and the document has been brought into line with it |
| PROVISIONAL | A working convention is in use so that work can proceed. It is not settled, and may be replaced without that counting as a change of requirements |
| OPEN | Not decided. Nothing in the document may depend on a particular answer |

**Authority**

| Authority | Meaning |
|---|---|
| Owner-approved | Decided by the project owner (decisions communicated on 2026-11-14) |
| Author's convention | Chosen by the author of this document as an engineering convention. Not approved by the owner and not derived from the source |
| None | Nobody has decided |

**Limits that apply to every entry**

- A decision here is a decision about the CaseSync academic prototype. None
  is a statement of what the law, the Gazette or police practice requires.
- The project owner has not authorized answers to legal or procedural
  questions. Where the Gazette does not settle such a question it stays
  OPEN, and any holding convention beside it is an engineering convention
  only.
- No entry reinterprets the Gazette wording. Section 2 and the discrepancy
  table in 0.4 continue to record the source as printed, including its
  ambiguities.
- IDs are stable. A superseded decision keeps its ID and is marked
  superseded; IDs are not reused.

### 11.1 Source-reading questions

| ID | Question (number in revision 1) | Status | Authority | Holding convention in CaseSync | Rationale and source |
|---|---|---|---|---|---|
| Q-SRC-01 | (1) Is the form on pages 2 to 5 and 6 to 9 the "Annexure-A" of rule 3(i)? | PROVISIONAL | Author's convention | Treated as Annexure-A | Rule 3(i) (p. 6) refers to "Annexure-A"; the form carries no such caption (0.4, finding 1). It is the only form in the notification and follows rule 3 in both language versions. An inference from position, not a printed fact |
| Q-SRC-02 | (2) Item 3(a): what do "Day", "Day from" and "Day to" mean? | PROVISIONAL | Author's convention | Read as weekday, date from, date to (`OCC_DAY`, `OCC_DATE_FROM`, `OCC_DATE_TO`) | English prints "Day / Day from / Day to"; Hindi prints `दिनांक से` / `दिनांक तक` (pp. 3, 6; D2). The Gazette gives no explanation. A filled specimen or a CCTNS manual could settle it; none was consulted |
| Q-SRC-03 | (3) Item 3(a): what is "Time Period" (`समय सीमा`)? | OPEN | None | Field holds only the informant's own period words, verbatim; nothing is coded or derived | The Gazette prints the label with no explanation (pp. 3, 6) |
| Q-SRC-04 | (4) Hindi sub-title omits `नागरिक` and `धारा`. Should a rendered Hindi sub-title reproduce the Gazette exactly? | RESOLVED for rendering; the source discrepancy is preserved | Owner-approved (ADR-FIR-002) | No statutory sub-title is printed on the CaseSync draft, in either language | The owner decided not to print an unverified statutory sub-title, so the rendering question no longer arises. Discrepancy D1 remains recorded as printed (pp. 2, 6) and is not corrected or explained here |
| Q-SRC-05 | (5) Items 9 and 10: does the item cover property that is involved but not stolen? | OPEN | None | Labels are kept as printed in each language; the data model records whether an item was said to be stolen or otherwise involved; the system does not exclude either | Hindi `चुराई गई/सम्बद्ध सम्पत्ति`; English "properties stolen", "property stolen" (pp. 3 to 4, 7; D7) |
| Q-SRC-06 | (6) Item 12: "if requested" (English) or "if necessary" (Hindi)? | OPEN | None | Both printed forms of the label are kept; the system attaches no behaviour to either wording | pp. 4, 7; D9 |
| Q-SRC-07 | (7) Items 13/14: do "Name", "Rank", "No." belong to the officer in charge? | PROVISIONAL | Author's convention | Attributed to the signing officer's block (`IIF1.13.OIC_NAME`, `_RANK`, `_NO`) | They are printed level with item 14 and directly below "Signature of Officer in charge, Police Station" (p. 8; D10). Layout inference only |
| Q-SRC-08 | (8) Item 6 lettering differs between the two printed copies. Is there an authoritative lettering? | PROVISIONAL | Author's convention | Field IDs follow the Hindi sequence `(क)` to `(ज)`, written a to h | The Hindi letters agree in both copies; the English letters do not (pp. 3, 7; D4). This is a naming convention for field IDs. It makes no claim about the correct English lettering |
| Q-SRC-09 | (9) Attachment column 1: does "Sl. No." correspond to the entry number in item 7? | OPEN | None | The link between an attachment row and an accused is held internally; the rendered serial number is a row number and asserts no correspondence | The form prints no accused name column and no statement linking the two (pp. 4 to 5, 8 to 9) |
| Q-SRC-10 | (10) Attachment column 13, "Dress Habit(s)": habitual dress only, or also what the person wore at the time? | OPEN | None | Whatever the informant states about dress is kept verbatim with its span; the system does not classify it | Label only; no explanation (p. 8) |
| Q-SRC-11 | (11) Attachment columns 2, 4, 6, 9 to 11: does CCTNS use fixed value lists? | OPEN | None | Free text as stated; no value list is imposed | None is printed (pp. 8 to 9). No CCTNS documentation was consulted |
| Q-SRC-12 | (12) The Hindi transcription was made by eye and has not been checked by a second reader | OPEN (action outstanding) | None | Hindi labels in sections 2 and 3 are marked as transcribed, not verified | 0.3. ADR-FIR-008 depends on this: labels cannot be "consistent with the source form" until the transcription is confirmed |

### 11.2 Legal and procedural questions

None of these is answered by this document. Where a holding convention is
given, it describes what the prototype does while the question is open. It
is not a statement of what is legally or procedurally correct.

| ID | Question (number in revision 1) | Status | Authority | Holding convention in CaseSync | Rationale and source |
|---|---|---|---|---|---|
| Q-LEG-01 | (1) Which blanks does police practice treat as mandatory? | OPEN | None | No blank is treated as mandatory because it is printed. "Requirement" in section 3 is a workflow classification only | The Gazette states no mandatory or optional rule (0.4, finding 7) |
| Q-LEG-02 | (2) Should the prototype print "(Under Section 173 BNSS)"? | RESOLVED as a prototype design decision | Owner-approved (ADR-FIR-002) | Not printed | A decision about what the prototype's draft displays. It is not a determination about the statutory basis of any FIR |
| Q-LEG-03 | (3) Who authors item 12: the informant's statement verbatim, an officer's record of it, or the written complaint? May a mixed-language transcript be used as it stands? | Split. Prototype behaviour: RESOLVED. What a registered FIR's item 12 must contain, and whether mixed-language text is acceptable there: OPEN | Owner-approved for prototype behaviour (ADR-FIR-001, ADR-FIR-008); None for the legal question | The prototype's item 12 is a separate human-reviewed working account, traceable to transcript versions, in the original language of the statement | The Gazette prints only "F.I.R. contents" (pp. 4, 7). The owner's decision governs the prototype's data and draft; it does not say what the law requires of item 12 |
| Q-LEG-04 | (4) When does the passport sub-item apply? | OPEN | None | Extracted only if the informant states it; otherwise NOT_PROVIDED; never requested by default | The form prints the blanks without condition (pp. 3, 7) |
| Q-LEG-05 | (5) What counts as "delay" for item 8, and who decides? | OPEN | None | The system never decides that reporting was delayed; it extracts reasons the informant states | The form prints the heading without definition (pp. 3, 7) |
| Q-LEG-06 | (6) Is `IIF1.01.YEAR` always the year of `IIF1.01.FIR_DATE`? | OPEN | None | No cross-check is enforced | Not stated by the source |
| Q-LEG-07 | (7) For a single-day occurrence, is "to" left blank or repeated? | OPEN | None | `OCC_DATE_TO` is never filled automatically; it holds a value only if a range was stated | Not stated by the source |
| Q-LEG-08 | (8) How do item 5(c) and alternative (4) of item 13 relate? | OPEN | None | The two are independent human-entered fields; the system derives neither from the other | Not stated by the source |
| Q-LEG-09 | (9) Does speaking to a recording device make the information "oral" or "electronic" under rule 2(1)? | OPEN | None | Item 4 is never set by the system; the presence of an audio file decides nothing | Rule 2(1)(i) and (ii) and the proviso to rule 3(i) (p. 6). Interpretation is outside this document |
| Q-LEG-10 | (10) Where, if anywhere, do victim and witness particulars belong outside item 12? | OPEN | None | They are held in the data model and can appear only within the item 12 working account; no form position is created for them | The form has no victim or witness item (0.4, findings 2 and 3) |
| Q-LEG-11 | (11) May a prototype store personal data of accused persons, including physical descriptions, and under what safeguards? | OPEN | None | Fictional data only in evaluation and demonstration | Outside the Gazette. Needs a decision by the project owner with appropriate advice |

### 11.3 Architectural decisions

Each decision concerns the **proposed** architecture. None is implemented
at HEAD `01922cf` unless its "Consequences" say so; section 9 gives the
current state.

#### ADR-FIR-001 — Item 12 is a separate human-reviewed working account

- **Decision.** Three distinct layers are kept. (A) *Original ASR
  transcript*: the engine output, preserved immutably with its source
  recording reference and engine metadata where available; never silently
  overwritten. (B) *Corrected transcript*: a human correction creates a new
  transcript version; the original and the revision history are preserved;
  a correction is attributable to its author and time where the system
  supports that information. (C) *Item 12 working account*: a separate
  human-reviewed account, traceable to the transcript version or versions
  used to prepare it, editable by the human operator, with its own revision
  history. The original ASR transcript never automatically becomes the
  item 12 account.
- **Status.** RESOLVED.
- **Authority.** Owner-approved.
- **Rationale.** ASR output contains recognition errors and is not a
  reviewed statement. Keeping the layers apart keeps the evidence of what
  the engine produced, shows what a human changed, and makes clear that the
  text in item 12 is something a person prepared and reviewed.
- **Consequences.** Sections 3.8, 4.6, 5.1 and 7 describe the three
  layers. The working account is not described as an officially registered
  FIR and implies no legal approval. The current generator does the
  opposite: `FIRService.generate_fir_draft` copies the transcript into
  `{incident_description}` automatically (section 9). Answers revision 1
  question 11.3(4) and the prototype part of Q-LEG-03.
- **Open remainder.** How traceability to transcript versions is shown on
  the rendered draft. What a registered FIR's item 12 must contain
  (Q-LEG-03).

#### ADR-FIR-002 — Document identity

- **Decision.** The generated document is titled and clearly labelled
  "CaseSync FIR Draft — Academic Prototype". It is not presented as an
  officially registered FIR. No unverified statutory sub-title is printed.
- **Status.** RESOLVED.
- **Authority.** Owner-approved.
- **Rationale.** The prototype registers nothing and has no authorization
  (1.4, 1.5). A statutory reference on its output would suggest a legal
  standing it does not have.
- **Consequences.** The Gazette heading in 2.1 is documented as source
  content and is not used as the draft's heading. This agrees with the
  existing behaviour of `FIRService._legal_reference` and with the existing
  tests that forbid an assumed legal reference (9.3). Answers Q-SRC-04 (for
  rendering) and Q-LEG-02.
- **Open remainder.** None.

#### ADR-FIR-003 — Two-axis field status; provenance separate; AI never verifies

- **Decision.** The availability axis and the verification axis of section
  6 are retained. Provenance is recorded separately from status. The AI
  must never mark a field VERIFIED.
- **Status.** RESOLVED.
- **Authority.** Owner-approved.
- **Rationale.** Section 6.1: a single list cannot express "provided but
  unverified" or "confirmed as not provided" without contradiction.
- **Consequences.** Section 6.2 to 6.4 stand. No confidence score or rule
  changes the verification axis (4.5).
- **Open remainder.** None.

#### ADR-FIR-004 — Document workflow state is separate from field state

- **Decision.** The workflow state of a case or document is kept separate
  from field-level availability and verification.
- **Status.** RESOLVED as to separation.
- **Authority.** Owner-approved.
- **Rationale.** A document-level flag such as the existing
  `CaseStatusEnum` says nothing about any individual field, and a field
  state says nothing about where the document is in a workflow.
- **Consequences.** Section 6.5. Answers the first half of revision 1
  question 11.3(2).
- **Open remainder (OPEN, no authority).** The rules that relate the two,
  for example which field states prevent a workflow transition. This needs
  implementation design.

#### ADR-FIR-005 — Human review is distinct from authenticated officer verification

- **Decision.** Unauthenticated human review and authenticated officer
  verification are different things and are recorded differently. A typed
  name is not proof of officer identity. The current application is not
  described as supporting authenticated officer approval.
- **Status.** RESOLVED as to the distinction.
- **Authority.** Owner-approved.
- **Rationale.** The repository has no authentication (section 9). Calling
  an action by an unidentified person "officer verification" would be
  false.
- **Consequences.** VERIFIED on the verification axis means authenticated
  officer verification and cannot be reached in the current application.
  Unauthenticated review is recorded in the review record with its identity
  assurance and leaves the field at PENDING_VERIFICATION (4.7, 6.2). The
  codes `V-OFF` and `V-ENT` in section 3 describe the proposed architecture.
  Answers revision 1 question 11.3(5) in part.
- **Open remainder (OPEN, no authority).** Whether and how authentication
  is added, and what would identify an officer.

#### ADR-FIR-006 — Missing and not-applicable fields

- **Decision.** The explicit status (for example NOT_PROVIDED,
  NOT_APPLICABLE) is shown in the review interface. In the rendered
  document the corresponding form blank is left empty, unless a later
  documented decision establishes another rendering convention.
- **Status.** RESOLVED.
- **Authority.** Owner-approved.
- **Rationale.** The form prescribes no mark for an empty blank. Printing
  "Nil" or "Not stated" would add wording the source does not have.
- **Consequences.** Section 6.3, rule 5, and 8.16. Answers revision 1
  question 11.3(1).
- **Open remainder.** None.

#### ADR-FIR-007 — Relative dates

- **Decision.** A relative date ("yesterday", "last Friday", `कल`) is not
  resolved automatically against the recording time or the upload time.
  Resolution requires a reference date that a human has explicitly entered
  and confirmed. The original spoken expression and its provenance are
  preserved.
- **Status.** RESOLVED.
- **Authority.** Owner-approved.
- **Rationale.** The time a file was recorded or uploaded is not
  necessarily the day the informant was speaking about "today". Using it
  silently would invent a date.
- **Consequences.** Sections 3.4, 7 and 8.8. Without a confirmed reference
  date the date field stays UNCLEAR or NOT_PROVIDED and the expression
  remains in the transcript and, if the human includes it, the item 12
  account. Answers revision 1 question 11.3(6).
- **Open remainder.** None.

#### ADR-FIR-008 — Bilingual labels; statement content in its original language

- **Decision.** Field labels are bilingual, consistent with the source
  form. Statement content is preserved in its original language. The
  original statement is not translated or rewritten automatically.
- **Status.** RESOLVED.
- **Authority.** Owner-approved.
- **Rationale.** The Gazette form is bilingual in both printed copies
  (0.2). Automatic translation or rewriting would change the informant's
  words.
- **Consequences.** Labels come from sections 2 and 3. Content fields,
  including the item 12 working account, keep the language spoken, mixed
  language included. Answers revision 1 question 11.3(3).
- **Open remainder.** The Hindi labels are unverified transcriptions
  (Q-SRC-12). Whether mixed-language text is acceptable in a registered
  FIR is a legal question (Q-LEG-03).

#### ADR-FIR-009 — Attachment to item 7 layout

- **Decision.** The three-table, 19-column structure of section 2.17 is
  retained as the working layout interpretation. Unresolved source
  ambiguities are preserved.
- **Status.** RESOLVED as a working interpretation.
- **Authority.** Owner-approved.
- **Rationale.** It is how the Gazette prints the attachment (pp. 8 to 9).
- **Consequences.** Section 3.10 keeps 19 fields per accused row. Answers
  revision 1 question 11.3(7).
- **Open remainder.** Q-SRC-09, Q-SRC-10 and Q-SRC-11 stay OPEN.

#### ADR-FIR-010 — Character limits

- **Decision.** Length limits and permitted character sets for free-text
  fields are an implementation decision that still requires specification.
  No limit is set by this document.
- **Status.** OPEN.
- **Authority.** Owner-approved as to recording it as outstanding; no
  values decided.
- **Rationale.** The source prints no limits, and no technical constraint
  has been analysed.
- **Consequences.** Rule VR-TEXT in 3.1 names a limit without a value.
  Answers nothing; carries revision 1 question 11.3(8) forward.

#### ADR-FIR-011 — Retention and cascading deletion

- **Decision.** Retention of transcript versions, item 12 account
  revisions and document revisions, and what case deletion removes, are
  implementation decisions that still require design. No retention period
  is set by this document.
- **Status.** OPEN.
- **Authority.** Owner-approved as to recording it as outstanding; no
  periods decided.
- **Rationale.** Retention has privacy and evidential aspects that have
  not been examined. An arbitrary period would be an invented requirement.
- **Consequences.** "Append-only … while the case exists" in 4.2 and 5.2
  describes behaviour within the life of a case and says nothing about how
  long a case lives. The existing `delete_case_and_files` is unchanged.
  Carries revision 1 question 11.3(9) forward.

#### ADR-FIR-012 — What the draft renders before authentication exists

- **Decision.** In the current unauthenticated prototype the draft renders
  field values under this interim convention:
  1. A human-entered field value may render in the academic prototype
     draft.
  2. An AI-extracted or AI-suggested value does not render until a human
     explicitly reviews and accepts it.
  3. Human review or acceptance is not authenticated officer verification.
  4. A human-reviewed value remains PENDING_VERIFICATION.
  5. VERIFIED remains unreachable in the current unauthenticated
     prototype.
  6. The generated document visibly identifies itself as an academic
     prototype and states that no field has undergone authenticated
     officer verification.
  7. Provenance is preserved and distinguishes human entry, human review
     and AI extraction.
  8. Nothing implies that a human operator is an authenticated police
     officer merely because they entered or reviewed information.
- **Status.** RESOLVED.
- **Authority.** Owner-approved (approval given after revision 2; the entry
  was PROVISIONAL, author's convention, in revision 2).
- **Rationale.** ADR-FIR-005 makes VERIFIED unreachable in the current
  application. Under the target rule of section 6.3 (only VERIFIED values
  render) every draft would be empty, which would defeat review and
  evaluation. Rendering human-entered and human-accepted values, with the
  limitation stated on the document, keeps the draft useful without
  overstating what any review means.
- **Consequences.** Section 6.3, rule 5, gives both the target rule and
  this interim rule. Whether a value renders is decided from its
  provenance and review record, not from the verification axis, so the
  two-axis model of ADR-FIR-003 is unchanged and human review is not
  collapsed into VERIFIED. Section 7 ("Auto-populate") and acceptance
  criteria 18 to 20 follow this rule. The convention introduces no
  authentication and gives the draft no official standing: it is not a
  verified or registered FIR. The legal and procedural questions in 11.2
  are unaffected.
- **Open remainder.** The exact wording and placement of the statement on
  the document. The rule that applies once authentication exists is the
  target rule of 6.3; when and whether authentication is added stays OPEN
  under ADR-FIR-005.

### 11.4 Assumptions made in this document

Each is a working assumption, not a finding.

| ID | Assumption (number in revision 1) | Status | Authority | Related entry |
|---|---|---|---|---|
| A-01 | (1) The form printed in the Gazette is Annexure-A | PROVISIONAL | Author's convention | Q-SRC-01 |
| A-02 | (2) Field IDs follow the Hindi lettering of item 6 | PROVISIONAL | Author's convention | Q-SRC-08 |
| A-03 | (3) "Day" is a weekday; "Day from/to" are dates | PROVISIONAL | Author's convention | Q-SRC-02 |
| A-04 | (4) Name, Rank and No. beside item 14 belong to the officer in charge | PROVISIONAL | Author's convention | Q-SRC-07 |
| A-05 | (5) Source class assignments (A, B, C, D) in section 3 are CaseSync's reading of who can know each fact. The Gazette does not assign blanks to people | PROVISIONAL | Author's convention | Q-LEG-01 |
| A-06 | (6) "Verification" means confirmation by an authenticated officer that a value is what the informant said and is in the right field. It makes no claim that the value is true. Review by an unauthenticated person is "human review", not verification | RESOLVED (reworded from revision 1) | Owner-approved | ADR-FIR-005 |
| A-07 | (7) All evaluation and demonstration data is fictional | RESOLVED, as existing project practice | Existing project documentation (`docs/asr-evaluation/`) | Q-LEG-11 |

### 11.5 Traceability from revision 1

| Revision 1 question | Register entry | Status |
|---|---|---|
| 11.1 (1) to (12) | Q-SRC-01 to Q-SRC-12, same order | 4 PROVISIONAL (01, 02, 07, 08); 1 RESOLVED for rendering (04); 7 OPEN (03, 05, 06, 09, 10, 11, 12) |
| 11.2 (1) | Q-LEG-01 | OPEN |
| 11.2 (2) | Q-LEG-02, ADR-FIR-002 | RESOLVED (prototype design) |
| 11.2 (3) | Q-LEG-03, ADR-FIR-001, ADR-FIR-008 | Prototype behaviour RESOLVED; legal question OPEN |
| 11.2 (4) to (11) | Q-LEG-04 to Q-LEG-11, same order | OPEN |
| 11.3 (1) Rendering of not-applicable and not-provided blanks | ADR-FIR-006 | RESOLVED |
| 11.3 (2) Workflow state and field state | ADR-FIR-004 | Separation RESOLVED; relating rules OPEN |
| 11.3 (3) Bilingual or case language | ADR-FIR-008 | RESOLVED |
| 11.3 (4) Item 12 and corrected transcripts | ADR-FIR-001 | RESOLVED; display of traceability OPEN |
| 11.3 (5) Officer identity without authentication | ADR-FIR-005 | Distinction RESOLVED; authentication OPEN |
| 11.3 (6) Reference for relative dates | ADR-FIR-007 | RESOLVED |
| 11.3 (7) Attachment layout | ADR-FIR-009 | RESOLVED as working interpretation |
| 11.3 (8) Length limits and character sets | ADR-FIR-010 | OPEN |
| 11.3 (9) Retention and deletion | ADR-FIR-011 | OPEN |
| 11.4 (1) to (7) | A-01 to A-07, same order | 5 PROVISIONAL; 2 RESOLVED |
| New in revision 2 | ADR-FIR-003 (status model confirmed) | RESOLVED |
| New in revision 2 | ADR-FIR-012 (interim rendering rule) | RESOLVED, owner-approved (was PROVISIONAL in revision 2) |
