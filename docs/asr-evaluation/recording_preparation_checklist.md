# Recording Preparation Checklist

Version 1.1

For the project owner. Work through this from top to bottom when preparing and
collecting the 24 recordings (or the 12-recording fallback). It complements
`dataset_specification.md`, which remains the authoritative standard.

**Nothing on this list has been done yet.** No participant has been recorded
and the evaluation corpus does not exist.

## Two separate places

Keep these apart at all times.

| Place | Contains | Never contains |
|---|---|---|
| **Private participant register** (outside the dataset, outside Git, access limited to the project owner) | Signed consent forms; the list linking each `SPK` code to a person; consent choices; withdrawal and deletion dates | Audio, transcripts |
| **Evaluation dataset directory** (outside Git and outside `backend/uploads/`; see `dataset_specification.md`, section 4) | Audio, transcripts, annotations, `manifest.csv` with `SPK` codes only | Names, signed forms, the code-to-person list, contact details |

The validator treats any file it does not expect in the dataset as an error,
so a consent form or register saved there by mistake will be reported.

## 1. Before recruiting anyone

- [ ] Decide the dataset owner and who else will have access (annotators,
      anyone running the benchmark).
- [ ] Decide where the evaluation dataset directory will live.
- [ ] Decide where the private participant register will live, separately.
- [ ] Decide the retention period for recordings and for consent records.
- [ ] Find out what review or approval your institution requires for
      recording volunteers, obtain it if needed, and state the outcome
      truthfully in section 2 of the consent form. These documents do not
      claim that any approval exists.
- [ ] Decide the secure hand-over method for audio and write it into the
      recording instructions.
- [ ] **Compensation.** Write exactly one of the two permitted statements in
      section 13 of the consent form: "Compensation is provided:" with the
      details, or "No compensation is provided." Do not leave it open.

### External processing: the initial benchmark is local-only

- [ ] **No recording is sent to Deepgram or any other external provider during
      the initial benchmark.** This holds for every recording, whatever its
      consent status.
- [ ] Consent to local processing (Part B) does not authorise external
      processing.
- [ ] Part C of the consent form is kept for a possible later comparison. It
      has effect only if one provider is named on the form **before** the
      participant signs, and then only for the specific recordings ticked
      "Yes".
- [ ] A blank, unticked or struck-out Part C means external processing of that
      participant's recordings is prohibited.
- [ ] If no provider is proposed, write "None" in the three
      `OPTIONAL FUTURE PROVIDER` fields and strike out Part C.

### Owner fields and the readiness gate

The consent form and the recording instructions mark owner fields in three
groups:

| Marker | When | Where |
|---|---|---|
| `[PROJECT OWNER TO COMPLETE, BEFORE RECRUITMENT: …]` | Before anyone is shown the documents | 16 in the consent form, 2 in the recording instructions |
| `[PROJECT OWNER TO COMPLETE, OPTIONAL FUTURE PROVIDER: …]` | Before recruitment: either one named provider, or "None" | 3 in the consent form |
| `[PROJECT OWNER TO COMPLETE, DURING DATASET PREPARATION: …]` | Per participant, at or after signing | 9 on the owner-only page of the consent form |

**Do not mark the documents ready for recruitment until all of these are
true:**

- [ ] No `BEFORE RECRUITMENT` marker remains in either document. Search both
      files for `BEFORE RECRUITMENT`.
- [ ] The compensation statement is one of the two permitted statements. An
      incomplete compensation field blocks recruitment.
- [ ] The `OPTIONAL FUTURE PROVIDER` fields name one provider or say "None".
- [ ] The review and approval question above has been answered.
- [ ] The "Note for the project owner" block has been removed from the
      participant's copy of the consent form.
- [ ] No field has been filled with a guess or a placeholder.

## 2. Scenario preparation

- [ ] Assign a value to each symbolic placeholder in
      `fictional_scenario_bank.md`, section 3:
  - [ ] three phone placeholders, each in the non-dialable form defined in
        `annotation_guidelines.md`, section 7;
  - [ ] three vehicle registration placeholders, each invented and
        deliberately not in a valid real format.
- [ ] Check each assigned value yourself: not your own number or
      registration, not anyone's you know, not copied from anywhere.
- [ ] Record the assigned values in one place for the annotators, so that
      `normalized_value` can be filled in consistently.
- [ ] Prepare one prompt card per scenario from the scenario bank, with the
      placeholders replaced by their assigned values. The card contains the
      background, the fictional details table, the speaking instructions and
      the checklist. It does not contain the difficulty notes or the entity
      coverage, which could make speakers self-conscious.
- [ ] Do not add example sentences to the cards.

## 3. Consent completion

For each participant, before any recording:

- [ ] Participant is an adult and has had time to read Part A.
- [ ] Questions answered.
- [ ] Part B: every box ticked. If any box is not ticked, the person does not
      take part.
- [ ] Part C: recorded per recording. A blank row, a row with both boxes
      ticked, or a struck-out Part C is "No". A "Yes" counts only if a
      provider was named on the form before signing. Whatever is ticked,
      nothing is sent anywhere during the initial benchmark.
- [ ] Part D (transcript excerpts): recorded. Without it, no excerpt from that
      participant's transcripts is quoted anywhere.
- [ ] Both signatures and the date are present.
- [ ] Participant has been given a copy.
- [ ] Signed form filed in the private participant register.

## 4. Speaker ID assignment

- [ ] Assign the next unused code, `SPK001` to `SPK008`, when consent is
      complete.
- [ ] Write the code on the owner-only page of the consent form and in the
      private participant register. Nowhere else links the code to the person.
- [ ] Never reuse a code, including after a withdrawal.
- [ ] Do not base codes on initials, order of friendship, or anything that
      hints at identity.

## 5. Scenario and language assignment

- [ ] Use `recording_coverage_matrix.csv`. Each speaker records three
      different scenarios, one per language:

| Speaker | Hindi | English | Hinglish |
|---|---|---|---|
| SPK001 | SCN-01 (`CS-HI-001`, quiet) | SCN-06 (`CS-EN-006`, quiet) | SCN-04 (`CS-HG-004`, moderate noise) |
| SPK002 | SCN-02 (`CS-HI-002`, moderate noise) | SCN-07 (`CS-EN-007`, moderate noise) | SCN-05 (`CS-HG-005`, quiet) |
| SPK003 | SCN-03 (`CS-HI-003`, quiet) | SCN-08 (`CS-EN-008`, quiet) | SCN-06 (`CS-HG-006`, moderate noise) |
| SPK004 | SCN-04 (`CS-HI-004`, moderate noise) | SCN-01 (`CS-EN-001`, moderate noise) | SCN-07 (`CS-HG-007`, quiet) |
| SPK005 | SCN-05 (`CS-HI-005`, quiet) | SCN-02 (`CS-EN-002`, quiet) | SCN-08 (`CS-HG-008`, moderate noise) |
| SPK006 | SCN-06 (`CS-HI-006`, moderate noise) | SCN-03 (`CS-EN-003`, moderate noise) | SCN-01 (`CS-HG-001`, quiet) |
| SPK007 | SCN-07 (`CS-HI-007`, quiet) | SCN-04 (`CS-EN-004`, quiet) | SCN-02 (`CS-HG-002`, moderate noise) |
| SPK008 | SCN-08 (`CS-HI-008`, moderate noise) | SCN-05 (`CS-EN-005`, moderate noise) | SCN-03 (`CS-HG-003`, quiet) |

- [ ] Keep the rotation intact: each speaker one Hindi, one English and one
      Hinglish recording about three different scenarios; each scenario once
      per language with three different speakers; four quiet and four
      moderate-noise recordings per language. Read the methodological note in
      `fictional_scenario_bank.md` (section 5) on what this design does and
      does not allow you to conclude.
- [ ] Check that no speaker shares a name with a character in their assigned
      scenarios, or knows someone with that name. If so, give the other
      narrator name or swap scenarios between two speakers **in the same
      language**, and update the matrix.
- [ ] Confirm each speaker is comfortable in all three languages. If a speaker
      cannot do one, do not substitute a different language; recruit another
      speaker for that recording and note the deviation.
- [ ] Vary the order in which speakers record their three languages, so that
      Hinglish is not always last.
- [ ] Give each speaker their three prompt cards, recording IDs, conditions
      and `recording_instructions.md`.

### If only the 12-recording fallback is possible

Use scenarios SCN-01 to SCN-04 with four speakers:

| Speaker | Hindi | English | Hinglish |
|---|---|---|---|
| SPK001 | SCN-01 (`CS-HI-001`, quiet) | SCN-03 (`CS-EN-003`, moderate noise) | SCN-02 (`CS-HG-002`, moderate noise) |
| SPK002 | SCN-02 (`CS-HI-002`, moderate noise) | SCN-04 (`CS-EN-004`, quiet) | SCN-03 (`CS-HG-003`, quiet) |
| SPK003 | SCN-03 (`CS-HI-003`, quiet) | SCN-01 (`CS-EN-001`, moderate noise) | SCN-04 (`CS-HG-004`, moderate noise) |
| SPK004 | SCN-04 (`CS-HI-004`, moderate noise) | SCN-02 (`CS-EN-002`, quiet) | SCN-01 (`CS-HG-001`, quiet) |

Recording IDs and noise conditions are the same as in the full matrix; only
the speakers differ. Each speaker still records three different scenarios and
both noise conditions, and these four scenarios cover all nine entity
categories.

## 6. Recording completion

For each recording received:

- [ ] Listen to it once yourself, on the project computer, without uploading
      it anywhere.
- [ ] One continuous take, not edited.
- [ ] The right language, and for Hinglish, real mixing within sentences.
- [ ] The scenario is recognisable and most checklist items are present.
- [ ] Narrated in the speaker's own words, not read out.
- [ ] **No real personal detail is spoken.** If one is, delete the file and
      ask for a retake. Do not edit it out.
- [ ] No other person's voice is clearly audible.
- [ ] Recording condition matches the assignment.
- [ ] The speaker has deleted their own copies after you confirmed receipt.

Progress tracker (uses codes and IDs only, so it may be kept with the
dataset working files; do not add names):

| Recording ID | Speaker | Scenario | Condition | Received | Checked | Retake needed |
|---|---|---|---|---|---|---|
| | | | | | | |

## 7. Audio format verification

- [ ] Original file kept exactly as received, in `audio/original/`, renamed
      only to `<recording_id>.<ext>`.
- [ ] File extension is one the validator accepts (`.wav`, `.m4a`, `.mp3`,
      `.flac`, `.ogg`, `.opus`, `.webm`, `.aac`, `.mp4`, `.3gp`, `.caf`,
      `.amr`).
- [ ] Original sample rate and channel count read from the file, for the
      manifest:

      ffprobe -v error -select_streams a:0 \
              -show_entries stream=codec_name,sample_rate,channels \
              -of default=noprint_wrappers=1 audio/original/CS-HI-001.m4a

- [ ] Standardized WAV created with the conversion command in
      `dataset_specification.md`, section 3, and saved as
      `audio/normalized/<recording_id>.wav`.
- [ ] Standardized WAV is PCM signed 16-bit, 16,000 Hz, mono. The validator
      checks this.
- [ ] ffmpeg version recorded in the dataset `README.md`.

## 8. Duration verification

- [ ] Duration of the standardized WAV read, for the manifest:

      ffprobe -v error -show_entries format=duration \
              -of default=noprint_wrappers=1:nokey=1 audio/normalized/CS-HI-001.wav

- [ ] Between 45 and 90 seconds. Outside that range, ask for a retake. The
      validator only warns about duration, so this is your decision.
- [ ] No long silence at the start or end, and the speech is not cut off.

## 9. Recording metadata

For each recording, fill one row of `manifest.csv`
(`manifest_schema.json` defines the columns):

- [ ] `recording_id`, `language`, `speaker_id`, `scenario` from the matrix.
- [ ] `duration_seconds` from section 8.
- [ ] `original_filename`, `normalized_filename`.
- [ ] `original_sha256`, `normalized_sha256` (`shasum -a 256 <file>`).
- [ ] `recording_device`: device class and app only, for example "Android
      phone, built-in recorder". No owner name, model serial or phone number.
- [ ] `noise_condition` as actually recorded.
- [ ] `sample_rate`, `channels` of the original, from section 7.
- [ ] `reference_filename`, `entity_annotation_filename` following the naming
      convention.
- [ ] `annotation_status`: `pending` until transcription starts.
- [ ] `consent_status`: `granted_local`, or `granted_local_and_external` only
      if Part C was "Yes" **for this recording**.
- [ ] Run the validator in preparation mode:

      python docs/asr-evaluation/dataset_validator.py "$CASESYNC_ASR_EVAL_DIR" --allow-in-progress

## 10. Secure storage

- [ ] Dataset directory is outside the Git repository, outside
      `backend/uploads/` and outside any cloud-synced folder.
- [ ] Storage is protected as stated in the consent form (for example disk
      encryption and a password).
- [ ] Only the people listed in the consent form have access.
- [ ] Annotators have read the "Consent and handling of the audio" section of
      `annotation_guidelines.md`.
- [ ] No audio or transcript is uploaded to any online service by anyone.
- [ ] The initial benchmark runs local inference only. No recording leaves
      the project computer.
- [ ] Recordings marked `granted_local` are never sent to an external
      provider, now or later. Any later external comparison checks
      `consent_status` per recording first and uses only the provider named on
      that participant's form.
- [ ] No raw audio is ever placed in the Git repository, in
      `backend/uploads/`, or in any report or presentation.
- [ ] Temporary copies made during transfer (USB stick, downloads folder,
      messaging app) are deleted.
- [ ] Private participant register is stored separately and is not backed up
      together with the dataset.

## 11. Withdrawal tracking

Keep this in the **private participant register**, not in the dataset.

| Speaker code | Consent date | Part C (HI / EN / HG) | Part D | Withdrawal requested | Scope of withdrawal | Deletion completed | Participant informed |
|---|---|---|---|---|---|---|---|
| | | | | | | | |

When a participant withdraws completely:

- [ ] Note the date of the request in the register.
- [ ] Delete their files from `audio/original/`, `audio/normalized/`,
      `references/transcripts/`, `references/entities/` and
      `annotations/adjudication/`.
- [ ] Delete any working copies held by annotators.
- [ ] Remove their rows from `manifest.csv` and regenerate
      `checksums/SHA256SUMS`.
- [ ] Set aside or recompute any results in `results/` that used their
      recordings.
- [ ] If any of their audio was sent to an external provider, ask the provider
      to delete it and record the request.
- [ ] Mark the consent form as withdrawn; keep it as the record of withdrawal.
- [ ] Do not reuse the speaker code.
- [ ] Confirm to the participant, within the period promised in the consent
      form, that deletion is complete.
- [ ] Decide whether to recruit a replacement speaker (a new code) for the
      affected recordings, or to proceed with a smaller corpus and say so in
      the results.

When a participant withdraws only Part C (external processing) or Part D
(quotation): update the register, change `consent_status` for the affected
recordings to `granted_local`, request deletion from the provider if audio was
already sent, and remove any quoted excerpts from drafts.

## 12. Ready to hand over to annotation

- [ ] All planned recordings are present, checked and listed in the manifest.
- [ ] Validator passes in `--allow-in-progress` mode with no errors.
- [ ] Every recording has a `granted` consent status.
- [ ] Annotators have the guidelines and the list of assigned placeholder
      values.

Annotation, adjudication and the freeze then follow
`annotation_guidelines.md` and `dataset_specification.md`, section 6.
