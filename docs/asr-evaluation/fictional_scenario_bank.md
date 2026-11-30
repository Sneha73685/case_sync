# Fictional Scenario Bank

Version 1.2

Made-up situations that participants narrate for the CaseSync ASR evaluation
corpus.

- **Core scenarios SCN-01 to SCN-08** (sections 5 onwards): each is recorded
  once in Hindi, once in English and once in Hinglish, by three different
  speakers (see `recording_coverage_matrix.csv`). Unchanged in version 1.2.
- **Supplemental scenarios SCN-09 to SCN-11** (section 6, added in version
  1.2): one recording each, in the supplemental cohort (dataset
  specification, section 1.1).

**Everything here is invented.** The people, places, shops, bank, dates and
amounts do not refer to anyone or anything real. Any resemblance to a real
person or place is coincidental. The dates are details of the stories, not the
dates on which anything is recorded. No core recording has been made yet; the
three supplemental scenarios were recorded before they were written down here
(section 6).

## 1. How to use a scenario

Each scenario gives a background, the facts to get across, and a checklist.
It deliberately gives **no sentences to read out**. The speaker reads the
background, looks at the checklist, puts the page aside and tells the story in
their own words, as they would to a person taking down a complaint.

- Facts may be given in any order, and wording is entirely the speaker's.
- The speaker uses the character name given for the narrator, never their own
  name. Each scenario offers two narrator names; the speaker picks whichever
  they are comfortable with and speaks with their own natural grammatical
  gender.
- If a speaker shares a name with a character, or knows someone with that
  name, the project owner gives them the other name option or a different
  scenario.
- Names and places are listed in Latin and Devanagari spelling. The spelling
  tables are for the annotators, so that every transcript spells a name the
  same way.

## 2. Speaking naturally in each language

The three versions of a scenario are **not translations of one another**. The
facts are the same; the wording should be whatever is natural for the speaker
in that language.

| Recording | What we want | Reference transcript will be written in |
|---|---|---|
| Hindi | Everyday conversational Hindi, not formal or literary Hindi. Common English loanwords are fine where a Hindi speaker would naturally use them. | Devanagari |
| English | Everyday conversational Indian English. | Latin |
| Hinglish | The way the speaker really mixes Hindi and English in one sentence. Not alternating whole sentences, and not forced. | Hindi words in Devanagari, English words in Latin |

To show the difference in style only, here is an unrelated example that is
**not** part of any scenario and must not be used in a recording:

- Hindi: आज सुबह बारिश इतनी तेज़ थी कि मैं दफ़्तर आधा घंटा देर से पहुँचा।
- English: It was raining so heavily this morning that I got to work half an hour late.
- Hinglish: सुबह से rain हो रही थी, इसलिए office पहुँचते-पहुँचते मैं काफ़ी late हो गया।

Each scenario has short language notes listing words a speaker might
naturally use. They are suggestions, not required vocabulary.

## 3. Symbolic placeholders

Phone numbers and vehicle registration numbers are written here as symbolic
placeholders, never as digits. Before recording, the project owner assigns one
value to each placeholder and writes it on the speaker's prompt card. The same
value is used for all three language versions of a scenario.

| Placeholder | Used in | Rule for the assigned value |
|---|---|---|
| `[SYNTHETIC_PHONE_001]` | SCN-02 | Non-dialable phone placeholder in the form defined in `annotation_guidelines.md`, section 7 |
| `[SYNTHETIC_PHONE_002]` | SCN-04 | Same rule |
| `[SYNTHETIC_PHONE_003]` | SCN-08 | Same rule |
| `[SYNTHETIC_VEHICLE_REG_001]` | SCN-03 | Invented registration that is deliberately not in a valid real format (see `annotation_guidelines.md`, section 7) |
| `[SYNTHETIC_VEHICLE_REG_002]` | SCN-03 | Same rule |
| `[SYNTHETIC_VEHICLE_REG_003]` | SCN-08 | Same rule; only the last part is spoken |

No scenario uses a bank account, card, Aadhaar, PAN or other identity number.
Speakers must not add one.

## 4. Scenario dates

Every date below is a **fictional scenario detail**. Nothing happened on these
dates, and they are unrelated to when a recording is made. All fall in 2026.

The prompt cards present the dates in different ways on purpose, so that the
corpus contains a variety of spoken date expressions rather than one fixed
pattern. Speakers say each date however is natural for them in the language
they are speaking; they are not asked to copy the card's wording.

| Scenario | Fictional date (ISO) | Weekday | How the card presents it | Kind of spoken date this tends to produce |
|---|---|---|---|---|
| SCN-01 | 2026-09-05 | Saturday | weekday, day, month, year | weekday with day and month |
| SCN-02 | 2026-09-14 | Monday | day, month, year, weekday as an aside | day and month, weekday optional |
| SCN-03 | 2026-09-24 | Thursday | month first, ordinal day | month-first or ordinal date |
| SCN-04 | 2026-10-07 | Wednesday | full date, with a reason to say the year | complete date including the year |
| SCN-05 | 2026-10-11 and 2026-10-12 | Sunday and Monday | a date for the first incident, "the next morning" for the second | relative day anchored to one stated date |
| SCN-06 | 2026-10-20 | Tuesday | weekday with ordinal day | ordinal day ("the twentieth", "बीस तारीख़") |
| SCN-07 | 2026-10-30 and 2026-10-31 | Friday and Saturday | a full date for closing, a short form for the next morning | two consecutive dates spanning a night |
| SCN-08 | 2026-11-02 | Monday | part of day with the date | part of day plus date |

The ISO column is for annotators, who use it as the `normalized_value` of a
`DATE` entity when the speaker states that date. Relative expressions such as
"the next morning" or "कल" get the ISO date only where this table fixes it.

## 5. Scenario overview

| ID | Title | Manifest `scenario` value | Narrator is |
|---|---|---|---|
| SCN-01 | Wallet stolen in a crowded market | `theft_missing_property` | Victim |
| SCN-02 | Phone left behind on a city bus | `lost_mobile_phone` | Owner |
| SCN-03 | Parked scooter hit by a reversing car | `vehicle_incident` | Owner |
| SCN-04 | Fake bank verification call | `financial_fraud` | Victim |
| SCN-05 | Neighbour dispute over loud music | `harassment_altercation` | Victim |
| SCN-06 | Document folder left in an auto-rickshaw | `missing_documents` | Owner |
| SCN-07 | Shop front damaged overnight | `property_damage` | Shop owner |
| SCN-08 | Witness to a bag snatching | `witness_description` | Witness |
| SCN-09 | Online payment fraud (supplemental) | `online_payment_fraud` | Complainant |
| SCN-10 | Physical assault (supplemental) | `physical_assault` | Complainant |
| SCN-11 | Mobile phone snatching (supplemental) | `mobile_snatching` | Complainant |

### Entity coverage

| Scenario | PERSON | LOCATION | DATE | TIME | PHONE_NUMBER | AMOUNT | VEHICLE | OBJECT | INCIDENT |
|---|---|---|---|---|---|---|---|---|---|
| SCN-01 | yes | yes | yes | yes | - | yes | - | yes | yes |
| SCN-02 | yes | yes | yes | yes | yes | - | - | yes | yes |
| SCN-03 | yes | yes | yes | yes | - | yes | yes | - | yes |
| SCN-04 | yes | - | yes | yes | yes | yes | - | - | yes |
| SCN-05 | yes | yes | yes | yes | - | - | - | - | yes |
| SCN-06 | yes | yes | yes | yes | - | - | yes | yes | yes |
| SCN-07 | yes | yes | yes | yes | - | yes | - | yes | yes |
| SCN-08 | yes | yes | yes | yes | yes | - | yes | yes | yes |
| SCN-09 to SCN-11 | pending: determined from each recording during annotation (section 6) |||||||||
| **Scenarios** | 8 | 7 | 8 | 8 | 3 | 4 | 3 | 5 | 8 |

Person, date, time and incident appear in every scenario because any
complaint naturally has them. The other categories vary on purpose, so that no
recording is an artificial list of every entity type.

### Methodological note: reading results by language

The corpus uses a rotation (`recording_coverage_matrix.csv`): every scenario
is recorded once in each language, each time by a **different** speaker, and
every speaker records one Hindi, one English and one Hinglish recording about
three different scenarios. Noise condition also differs between the language
versions of a scenario.

This has consequences for interpreting results:

- **Language totals are balanced.** Each language's eight recordings contain
  every scenario once and every speaker once, with four quiet and four
  moderate-noise recordings. Differences between the three language totals are
  therefore not caused by one language having easier scenarios or clearer
  speakers overall.
- **Single cells are not comparable across languages.** The Hindi, English and
  Hinglish versions of one scenario differ in speaker, wording, length and
  noise condition as well as in language. A difference between, say,
  `CS-HI-003` and `CS-EN-003` must not be read as a language effect.
- **Speaker and scenario variation is part of every language figure.** With
  eight recordings per language, one unusually difficult speaker or scenario
  can move a language's error rate noticeably. Report per-recording results
  alongside each language total, and state the range, not only the average.
- **Speaker, scenario and noise effects cannot be separated from one another**
  with this design, because each speaker-scenario pair occurs once. The corpus
  supports comparing engines on identical audio; it supports only cautious
  statements about which language, speaker or scenario is harder.
- **Engine comparisons are the robust result.** Every engine receives exactly
  the same 24 files, so differences between engines on the same recording are
  not affected by any of the above.

The same cautions apply, more strongly, to the 12-recording fallback.

---

## SCN-01: Wallet stolen in a crowded market

**Manifest value:** `theft_missing_property`
**Expected speech duration:** 60 to 80 seconds

### Fictional background

You were shopping in a busy market on a Saturday evening. Near the chowk the
crowd was thick and someone bumped into you. About fifteen minutes later, when
you went to pay at a clothes shop, you found the zip of your bag open and your
wallet gone. You think it was taken in the crowd. You did not see who took it.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Meenal Bakshi / Tarun Bakshi | मीनल बख्शी / तरुण बख्शी |
| Town | Kesarpur | केसरपुर |
| Market | Navkiran Market | नवकिरण मार्केट |
| Where the crowd was | Gulmohar Chowk | गुलमोहर चौक |
| Shop where you noticed | Rangoli Garments | रंगोली गारमेंट्स |
| Date (fictional) | Saturday, 5 September 2026 | |
| Time of the bump | about 6:30 in the evening | |
| Time you noticed | about 6:45 in the evening | |
| What was taken | a brown leather wallet | |
| Inside the wallet | ₹4,500 in cash, your office ID card, a bus pass | |

### Speaking instructions

Speak as the person whose wallet was taken, a little upset but clear. Start
wherever feels natural, for example with what you were doing in the market.
You do not know who did it, so say what you noticed rather than accusing
anyone.

### Information to communicate

Who you are; where and when it happened; how you think the wallet was taken;
when and where you realised; what the wallet looks like and what was in it.

### Suggested entity coverage

PERSON (narrator), LOCATION (market, chowk, shop, town), DATE, TIME (two
times), AMOUNT (cash), OBJECT (wallet, ID card, bus pass), INCIDENT (theft).

### Difficulty characteristics

- Two clock times close together.
- A four-digit amount, usually spoken as "forty-five hundred", "four thousand
  five hundred" or "साढ़े चार हज़ार".
- Several place names in one stretch of speech.
- A list of items inside the wallet.

### Language notes

- **Hindi:** बटुआ or पर्स, भीड़, धक्का लगा, ज़िप खुली थी, चोरी हो गया, नकद.
- **English:** wallet, got bumped, the zip was open, pickpocketed, cash.
- **Hinglish:** words likely to stay English: market, wallet, zip, cash,
  ID card, bus pass, shop, payment.

### Required information checklist

- [ ] Narrator's character name
- [ ] Market and town
- [ ] Date or day
- [ ] Approximate time
- [ ] That the wallet was taken in a crowd, not simply dropped
- [ ] Where and when the loss was noticed
- [ ] Description of the wallet
- [ ] Amount of cash and at least one other item inside

---

## SCN-02: Phone left behind on a city bus

**Manifest value:** `lost_mobile_phone`
**Expected speech duration:** 55 to 75 seconds

### Fictional background

On a Monday morning you took the city bus to work. You were using your phone
on the bus and think you left it on the seat when you got down. You realised
about half an hour later at the office. A colleague rang your number: it rang
twice and then went off. You want the loss on record and you give another
number where you can be reached.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Ishita Rawal / Nikhil Rawal | इशिता रावल / निखिल रावल |
| Boarded at | Shantivan Bus Stand | शांतिवन बस स्टैंड |
| Got down at | Tulsi Vihar | तुलसी विहार |
| Bus | route number 42 | |
| Date (fictional) | 14 September 2026, a Monday | |
| Time you got down | about 9:15 in the morning | |
| Time you noticed | about 9:45 in the morning | |
| The phone | a black Android smartphone with a red back cover and a crack at one corner of the screen | |
| Number where you can be reached | `[SYNTHETIC_PHONE_001]` | |

### Speaking instructions

Speak as someone who is annoyed with themselves and wants this sorted out
quickly. Say the contact number digit by digit, at your normal pace, the way
you would give a number to someone writing it down.

### Information to communicate

Who you are; the bus journey; when you last had the phone and when you noticed
it missing; what happened when the number was called; what the phone looks
like; the number where you can be contacted.

### Suggested entity coverage

PERSON (narrator), LOCATION (two stops), DATE, TIME (two times), PHONE_NUMBER
(contact number), OBJECT (phone, cover), INCIDENT (lost).

### Difficulty characteristics

- A ten-digit number spoken aloud.
- A bus route number next to clock times.
- Descriptive detail (colour, cover, crack).
- Hindi speakers commonly say "phone", "switch off" and "cover" in English.

### Language notes

- **Hindi:** फ़ोन, सीट पर छूट गया, घंटी गई फिर बंद हो गया, दूसरा नंबर.
- **English:** left it on the seat, it rang twice and then went off, switched
  off, the number you can reach me on.
- **Hinglish:** words likely to stay English: phone, bus, seat, office,
  colleague, call, switch off, cover, screen, crack, number.

### Required information checklist

- [ ] Narrator's character name
- [ ] Where you boarded and where you got down
- [ ] Bus route number
- [ ] Date or day
- [ ] Time you got down or time you noticed
- [ ] What happened when the phone was called
- [ ] Description of the phone
- [ ] The contact number, spoken in full

---

## SCN-03: Parked scooter hit by a reversing car

**Manifest value:** `vehicle_incident`
**Expected speech duration:** 65 to 85 seconds

### Fictional background

You parked your scooter outside a medical store and went in. While you were
inside, a car reversing out of the next parking space hit your scooter,
knocked it over and drove away. You did not see it happen. The shop owner did,
and he noted the car's number. Your scooter's rear light is broken and the
mudguard is bent. A mechanic has given you an estimate.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Pallavi Dogra / Sameer Dogra | पल्लवी डोगरा / समीर डोगरा |
| Shop | Sanjeevani Medical Store | संजीवनी मेडिकल स्टोर |
| Road | Amaltas Road | अमलतास रोड |
| Shop owner who saw it | Harbans Nagpal | हरबंस नागपाल |
| Date (fictional) | September 24th, 2026, a Thursday | |
| Time | about 1:40 in the afternoon | |
| Your vehicle | a grey scooter, registration `[SYNTHETIC_VEHICLE_REG_002]` | |
| Other vehicle | a white hatchback car, registration `[SYNTHETIC_VEHICLE_REG_001]` | |
| Damage | rear light broken, mudguard bent | |
| Mechanic's estimate | ₹3,200 | |

### Speaking instructions

Speak as the scooter's owner reporting what you were told and what you found.
Make it clear which parts you saw yourself (the damage) and which parts the
shop owner told you (the car, its number). Say registration numbers slowly
enough to be written down.

### Information to communicate

Who you are; where and when the scooter was parked; what happened according to
the shop owner; the two vehicles and their numbers; the damage; the repair
estimate.

### Suggested entity coverage

PERSON (narrator, shop owner), LOCATION (shop, road), DATE, TIME, VEHICLE (two
vehicles with registrations), AMOUNT (estimate), INCIDENT (hit and drove off).

### Difficulty characteristics

- Two registration numbers mixing letters and digits.
- Second-hand reporting ("he told me that…").
- Vehicle part names, usually English even in Hindi speech.
- A time that speakers express in different ways ("one forty", "twenty to
  two", "पौने दो").

### Language notes

- **Hindi:** स्कूटर खड़ा किया था, गाड़ी पीछे कर रहा था, टक्कर मारी, भाग गया,
  दुकानदार ने नंबर नोट किया, मरम्मत का ख़र्च.
- **English:** parked, reversing, knocked it over, drove off, noted down the
  number, repair estimate.
- **Hinglish:** words likely to stay English: scooter, park, reverse, car,
  number, back light, mudguard, mechanic, estimate, damage.

### Required information checklist

- [ ] Narrator's character name
- [ ] Shop and road
- [ ] Date or day, and approximate time
- [ ] That the car reversed into the scooter and left
- [ ] Shop owner's name and that he saw it
- [ ] Description and number of the car
- [ ] Description and number of your scooter
- [ ] Damage and repair estimate

---

## SCN-04: Fake bank verification call

**Manifest value:** `financial_fraud`
**Expected speech duration:** 70 to 90 seconds

### Fictional background

You received a phone call from a man who said he was from your bank's
verification department. He said your account would be blocked that day unless
your details were updated, and he sounded official. He asked you to read out a
code sent to your phone, and you did. Within about ten minutes two amounts
were taken from your account. You then called the bank's helpline and had the
account blocked. You never met the caller and do not know who he really is.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Rukmini Vaidya / Anirudh Vaidya | रुक्मिणी वैद्य / अनिरुद्ध वैद्य |
| Name the caller gave | Vikrant Sehgal | विक्रांत सहगल |
| Bank (fictional) | Indradhanush Bank | इंद्रधनुष बैंक |
| Number the call came from | `[SYNTHETIC_PHONE_002]` | |
| Date (fictional) | Wednesday, 7 October 2026. Give the full date with the year, as a bank would ask for it | |
| Time of the call | about 11:20 in the morning | |
| First amount taken | ₹9,800 | |
| Second amount taken | ₹15,000 | |
| Total | ₹24,800 | |
| Time you had the account blocked | about 12 noon | |

### Speaking instructions

Speak as someone who is worried and somewhat embarrassed at having been
tricked. Tell it in the order it happened. Do not mention any account number,
card number or the code itself: say only that you shared the code.

### Information to communicate

Who you are; when the call came and from which number; who the caller claimed
to be and what he said; that you shared a code; the two amounts and the total;
what you did afterwards.

### Suggested entity coverage

PERSON (narrator, the name the caller gave), DATE, TIME (call, blocking),
PHONE_NUMBER (caller's number), AMOUNT (two amounts and a total), INCIDENT
(fraud). No physical location: the incident happened over the phone.

### Difficulty characteristics

- Abbreviations spoken as letters: OTP, KYC, SMS, and possibly UPI or ATM.
- Three amounts, one a round number and two not.
- A ten-digit number spoken aloud.
- Reported speech ("he said my account would be blocked").
- A sequence of events with short time gaps.

### Language notes

- **Hindi:** खाता बंद हो जाएगा, कोड बता दिया, पैसे कट गए, धोखाधड़ी, बैंक की
  हेल्पलाइन पर फ़ोन किया.
- **English:** verification department, my account would be blocked, I read
  out the code, two debits, I got the account blocked.
- **Hinglish:** words likely to stay English: bank, account, block, verify,
  update, OTP, message, debit, helpline, fraud, transaction.

### Required information checklist

- [ ] Narrator's character name
- [ ] Date or day, and time of the call
- [ ] The number the call came from, spoken in full
- [ ] The name the caller gave and the bank he named
- [ ] What he said would happen
- [ ] That you shared a code
- [ ] Both amounts, or one amount and the total
- [ ] That you contacted the bank and blocked the account
- [ ] No account number, card number or actual code mentioned

---

## SCN-05: Neighbour dispute over loud music

**Manifest value:** `harassment_altercation`
**Expected speech duration:** 60 to 85 seconds

### Fictional background

Your upstairs neighbour was playing very loud music late on a Sunday night.
You went up and asked him to turn it down. He shouted at you, used abusive
language, said he would "see to you", and slammed the door. The next morning
he stood in your way in the parking area and shouted at you again, in front of
the building's security guard. Nobody was hurt, but you feel threatened and
want it recorded. This is not the first time there has been a problem.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Charu Bisht / Mohit Bisht | चारु बिष्ट / मोहित बिष्ट |
| Neighbour | Girdhari Lakhotia | गिरधारी लखोटिया |
| Security guard | Bahadur | बहादुर |
| Building | Parijat Apartments, B block | पारिजात अपार्टमेंट्स |
| Area | Mayur Enclave | मयूर एन्क्लेव |
| Your flat | second floor (the neighbour is on the third) | |
| First incident (fictional date) | Sunday night, 11 October 2026, about 10:45 | |
| Second incident | the next morning (Monday the 12th), about 8 o'clock, in the parking area | |

### Speaking instructions

Speak as someone who is shaken and a bit angry. It is natural here to repeat
yourself, hesitate, or correct yourself; do not smooth that out. Describe the
abusive language in general terms ("he abused me", "गालियाँ दीं"); **do not
repeat actual abusive words**.

### Information to communicate

Who you are and where you live; who the neighbour is; what happened on Sunday
night; what he said and did; what happened the next morning and who saw it;
that you feel threatened.

### Suggested entity coverage

PERSON (narrator, neighbour, guard), LOCATION (building, block, area, parking
area), DATE, TIME (two incidents), INCIDENT (verbal abuse, threat). No
amounts, phone numbers, vehicles or objects.

### Difficulty characteristics

- Emotional, less fluent speech with hesitations and self-corrections.
- Reported speech and a quoted threat.
- Two incidents on consecutive days, with relative time expressions ("next
  morning", "अगले दिन सुबह").
- Floor and block references ("B block", "second floor", "दूसरी मंज़िल").

### Language notes

- **Hindi:** तेज़ आवाज़ में गाने, आवाज़ कम करने को कहा, चिल्लाने लगे, गालियाँ
  दीं, धमकी दी, रास्ता रोका, चौकीदार के सामने.
- **English:** blasting music, asked him to turn it down, started shouting,
  abused me, threatened me, blocked my way, in front of the guard.
- **Hinglish:** words likely to stay English: music, volume, neighbour, floor,
  block, parking, security guard, complaint, threaten.

### Required information checklist

- [ ] Narrator's character name
- [ ] Building and area
- [ ] Neighbour's name and that he lives upstairs
- [ ] Date or day and time of the first incident
- [ ] What you asked and how he reacted
- [ ] That he threatened you
- [ ] The second incident the next morning
- [ ] That the guard saw it
- [ ] No actual abusive words repeated

---

## SCN-06: Document folder left in an auto-rickshaw

**Manifest value:** `missing_documents`
**Expected speech duration:** 60 to 80 seconds

### Fictional background

You took an auto-rickshaw to an office where you had to submit original
documents. You paid, got down, and only at the counter realised that the
folder was still on the seat. You went back out, but the auto had gone. You
did not note its number. You need the loss on record so that you can apply for
duplicate documents.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Sunaina Tomar / Kunal Tomar | सुनैना तोमर / कुणाल तोमर |
| Got in at | Vidya Nagar crossing | विद्या नगर चौराहा |
| Got down at | Shramik Bhavan | श्रमिक भवन |
| Date (fictional) | Tuesday the 20th of October, 2026 | |
| Time | about 3 in the afternoon | |
| The folder | a blue plastic folder with a button clasp | |
| Inside | original Class 12 mark sheet, original graduation degree certificate, driving licence, a few passport-size photographs | |
| Whose name is on the documents | the narrator's | |
| The auto-rickshaw | green and yellow, with a torn rain cover on the left side | |
| The driver | an older man with a white beard, wearing a khaki shirt | |

### Speaking instructions

Speak as someone anxious about losing original certificates. List the
documents as you remember them; it is fine to add one as an afterthought. You
did not see the auto's number, so describe the auto and the driver instead. Do
not invent any document or identity numbers.

### Information to communicate

Who you are; the journey; when it happened; what the folder looks like; which
documents were inside and whose name is on them; what the auto and driver
looked like; why you need this recorded.

### Suggested entity coverage

PERSON (narrator, also as the name on the documents), LOCATION (two places),
DATE, TIME, VEHICLE (auto-rickshaw description, no registration), OBJECT
(folder, each document), INCIDENT (documents lost).

### Difficulty characteristics

- A list of document names, mixing Hindi and English terms.
- "Class 12" spoken as "twelfth", "बारहवीं" or "class twelve".
- A vehicle described without any registration number.
- Afterthoughts and additions are likely ("and also my licence").

### Language notes

- **Hindi:** ऑटो में छूट गया, असली काग़ज़ात or दस्तावेज़, बारहवीं की मार्कशीट,
  डिग्री, नंबर नहीं देखा, डुप्लीकेट बनवाने हैं.
- **English:** left it on the seat, original certificates, mark sheet, degree
  certificate, I didn't get the number, apply for duplicates.
- **Hinglish:** words likely to stay English: auto, folder, original,
  documents, mark sheet, degree, certificate, licence, photos, counter,
  duplicate, apply.

### Required information checklist

- [ ] Narrator's character name
- [ ] Where you got in and where you got down
- [ ] Date or day, and approximate time
- [ ] Description of the folder
- [ ] At least three of the documents inside
- [ ] That the documents are in the narrator's name
- [ ] Description of the auto or the driver
- [ ] That the auto's number is not known
- [ ] No document or identity numbers mentioned

---

## SCN-07: Shop front damaged overnight

**Manifest value:** `property_damage`
**Expected speech duration:** 60 to 85 seconds

### Fictional background

You run a small stationery shop. You closed as usual on Friday night. When you
came to open on Saturday morning, the glass display window was smashed, the
signboard above the shutter was bent, and the shutter lock had been damaged.
Nothing was taken from inside, so it does not look like a burglary. The man
who runs the tea stall next door says he heard a loud noise in the night. You
do not know who did it. You have had a repair estimate made.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Zarina Kazmi / Imran Kazmi | ज़रीना काज़मी / इमरान काज़मी |
| Shop | Akshar Stationers, shop number 7 | अक्षर स्टेशनर्स |
| Market | Madhuban Market | मधुबन मार्केट |
| Tea stall owner | Lachhman | लछमन |
| Closed the shop (fictional date) | Friday, 30 October 2026, about 9:30 at night | |
| Found the damage | the next morning, Saturday the 31st, about 8 o'clock | |
| Noise heard by the tea stall owner | around 1 at night | |
| Damage | glass display window smashed, signboard bent, shutter lock damaged | |
| Repair estimate | glass ₹11,000 and signboard ₹7,500, total ₹18,500 | |

### Speaking instructions

Speak as a shop owner who is frustrated and wants the damage on record, for
example for insurance. Be clear that nothing was stolen. Give the cost either
as the total or as the two parts, whichever comes naturally.

### Information to communicate

Who you are and which shop; when you closed and when you found the damage;
what was damaged; that nothing was stolen; what the tea stall owner heard; the
estimated cost.

### Suggested entity coverage

PERSON (narrator, tea stall owner), LOCATION (shop, market), DATE (two
consecutive dates), TIME (three times), AMOUNT (two parts and a total), OBJECT
(window, signboard, lock), INCIDENT (property damage).

### Difficulty characteristics

- Three different times across two dates, including "1 at night".
- Three amounts where two add up to the third.
- Names containing sounds written with a nukta in Devanagari (ज़).
- A negative statement that matters ("nothing was stolen").

### Language notes

- **Hindi:** दुकान बंद की थी, शीशा टूटा हुआ था, बोर्ड मुड़ा हुआ, ताला तोड़ने की
  कोशिश, कुछ चोरी नहीं हुआ, नुक़सान, ख़र्चा.
- **English:** shut the shop, the glass was smashed, the signboard was bent,
  the lock was tampered with, nothing was taken, repair estimate.
- **Hinglish:** words likely to stay English: shop, shutter, glass, display,
  signboard, lock, damage, estimate, insurance, tea stall.

### Required information checklist

- [ ] Narrator's character name
- [ ] Shop name and market
- [ ] When the shop was closed
- [ ] When the damage was found
- [ ] At least two of the three damaged things
- [ ] That nothing was stolen
- [ ] What the tea stall owner heard, and roughly when
- [ ] The estimated cost

---

## SCN-08: Witness to a bag snatching

**Manifest value:** `witness_description`
**Expected speech duration:** 70 to 90 seconds

### Fictional background

You were standing at a tea stall near a garden gate in the evening when you
saw two men on a motorcycle come up behind an elderly woman who was walking
along the road. The man on the back grabbed her handbag. She fell. The
motorcycle went off towards the flyover. A shopkeeper helped her up. You do
not know the woman. You are not the victim: you are describing what you saw,
and you are willing to give a statement.

### Fictional details

| Detail | Value | Devanagari spelling |
|---|---|---|
| Narrator (choose one) | Jyotsna Kulshreshtha / Devendra Kulshreshtha | ज्योत्स्ना कुलश्रेष्ठ / देवेंद्र कुलश्रेष्ठ |
| Where you were | a tea stall near the gate of Champa Garden | चंपा गार्डन |
| Road | Station Road | स्टेशन रोड |
| Date (fictional) | Monday evening, 2 November 2026 | |
| Time | about 7:10 in the evening | |
| The victim | an elderly woman in a green saree; name not known | |
| What was taken | a brown handbag | |
| The motorcycle | black, registration only partly seen: `[SYNTHETIC_VEHICLE_REG_003]` (last part only) | |
| The rider | no helmet, short beard, dark jacket | |
| The man on the back | red helmet, striped shirt | |
| Direction they went | towards the flyover | |
| Your contact number | `[SYNTHETIC_PHONE_003]` | |

### Speaking instructions

Speak as a bystander trying to be accurate. Say what you are sure of and what
you are not ("I only saw the last part of the number", "शायद"). It is natural
to describe the two men one after the other and to go back and add something.

### Information to communicate

Who you are; where you were and when; what you saw happen; what the two men
and the motorcycle looked like; the part of the number you saw; which way they
went; what happened to the woman; how you can be contacted.

### Suggested entity coverage

PERSON (narrator; the victim is described but not named), LOCATION (garden
gate, road, flyover), DATE, TIME, PHONE_NUMBER (witness contact), VEHICLE
(motorcycle with partial registration), OBJECT (handbag), INCIDENT (bag
snatching).

### Difficulty characteristics

- A name with consonant clusters (ज्योत्स्ना, कुलश्रेष्ठ).
- Descriptions of two different people that are easy to mix up.
- Hedged and uncertain statements.
- A partial registration and a ten-digit number in the same recording.
- Third-person narration, unlike the other seven scenarios.

### Language notes

- **Hindi:** चाय की दुकान पर खड़ा था or खड़ी थी, पीछे बैठे आदमी ने बैग छीना,
  गिर गईं, फ़्लाईओवर की तरफ़ भाग गए, पूरा नंबर नहीं देख पाया or पाई.
- **English:** I was standing at a tea stall, the pillion rider snatched her
  bag, she fell, they sped off towards the flyover, I only caught part of the
  number.
- **Hinglish:** words likely to stay English: tea stall, bike, helmet,
  jacket, handbag, snatch, flyover, number plate, statement, contact.

### Required information checklist

- [ ] Narrator's character name, and that you are a witness
- [ ] Where you were
- [ ] Date or day, and approximate time
- [ ] What happened, in order
- [ ] Description of the motorcycle and the part of the number you saw
- [ ] Description of at least one of the two men
- [ ] Which way they went
- [ ] What was taken and what happened to the woman
- [ ] Your contact number, spoken in full

## 6. Supplemental scenarios (SCN-09 to SCN-11)

These three scenarios belong to the **supplemental cohort**. Unlike SCN-01 to
SCN-08, they were **recorded before they were written down**: the dataset
owner narrated them without a prompt from this bank. This section therefore
records only what is known about them. It does not add details: names,
places, dates, amounts and other facts are whatever the speaker said, and the
annotators take them from the audio. Anything marked *not specified* is not
part of the definition.

All three were spoken by the dataset owner (speaker `PILOT-SPK-001`, dataset
specification section 1.3). The fictional complainant is a character of the
scenario, not the speaker.

| | SCN-09 | SCN-10 | SCN-11 |
|---|---|---|---|
| Title | Online payment fraud | Physical assault | Mobile phone snatching |
| Manifest value | `online_payment_fraud` | `physical_assault` | `mobile_snatching` |
| Cohort | supplemental | supplemental | supplemental |
| Language (recording ID) | Hinglish (CS-HG-009) | English (CS-EN-009) | Hindi (CS-HI-009) |
| Fictional complainant | Neha Verma (नेहा वर्मा) | Arjun Mehta (अर्जुन मेहता) | Rohit Sharma (रोहित शर्मा) |
| Narrator is | The complainant | The complainant | The complainant |
| Related core category | `financial_fraud` (SCN-04); a separate scenario, not a repeat | none (`harassment_altercation` is verbal) | `theft_missing_property` (SCN-01); a separate scenario |
| Duration | 78.3 s | 68.5 s | 111.4 s (named duration exception, specification section 1.1) |
| Other fictional details | not specified | not specified | not specified |
| Scenario date | not specified | not specified | not specified |
| Entity coverage | pending (from the recording) | pending (from the recording) | pending (from the recording) |

The Devanagari spellings of the complainant names are the reference spellings
for annotators, in the same way as the spelling tables of sections 5 onwards.
If the recording uses a different name, the recording is what is transcribed.

### Annotation notes

- These recordings did not follow this bank's prompts, so they may contain
  details that the bank's rules would have replaced: a phone number that is
  not in the `000` placeholder form, a real-sounding address, or a real
  organisation. The annotator checks for this first (`annotation_guidelines.md`,
  section 7; dataset specification section 8). A real personal detail means
  the recording is re-recorded, not edited.
- Hinglish (SCN-09) follows the language conventions of section 2.

### Required information checklist

Not defined for these scenarios: they were not recorded from a checklist.
