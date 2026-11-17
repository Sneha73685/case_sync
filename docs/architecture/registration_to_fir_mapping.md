# Registration to FIR Draft: Current Mapping and Remaining Work

Status: open. Recorded at the end of Phase 2.2 (frontend case registration)
as input for Phase 2.3/2.4. The FIR template and the backend generation
logic are to be audited before any of the remaining work is implemented.

## What Phase 2.2 does

When an FIR draft is generated for a **registered** case (one with
`registered_at` set), the case page sends three stored registration values
with `POST /api/fir/generate/{case_id}`:

| Request field | Taken from | Used by the template for |
|---|---|---|
| `complainant_name` | `cases.complainant_name` | `complainant_name` (instead of the person-name candidates) |
| `complainant_address` | `cases.complainant_address` | `complainant_address` (instead of the location candidates) |
| `police_station` | `cases.police_station` | `police_station` (instead of "unavailable") |

These are the only three fields `FIRGenerateRequest`
(`backend/schemas/schemas.py`) accepts. A value that was not recorded is not
sent. Nothing is sent for a case created by the audio-first upload, which
has no registration.

Code: `firGenerationOverrides` in `frontend/src/utils/registration.js`, used
by `handleGenerate` in `frontend/src/pages/Review.jsx`.

## What is not mapped yet

`generate_fir_draft` (`backend/services/fir_service.py`) fills these template
values without reading the case's registration:

| Registration column | Template value today | Note |
|---|---|---|
| `incident_description` | `incident_description` = the extracted statement (`entities.incident`, derived from the transcript) | See the product requirement below |
| `district` | "unavailable" | The service reads `additional_info['district']`, but `FIRGenerateRequest` has no `district` field, so a `district` sent by a client is silently ignored by Pydantic |
| `incident_date` | Date candidates from extraction | |
| `incident_time` | Time candidates from extraction | |
| `incident_location` | Location candidates from extraction | |
| `complainant_phone` | `contact_number` = a phone pattern found in the statement | |
| `official_fir_number` | `fir_number` = "unavailable" | Must only ever be the officer-entered value; never generated |
| `registering_officer_label` | `registering_officer` = "unavailable" | A free-text label, not a verified identity; the draft must not present it as one |

The frontend cannot close these gaps: the generate endpoint does not accept
these fields, and the frontend must not invent request fields.

## Product requirement to carry forward

The officer-entered `incident_description` must take precedence over the
transcript-derived statement when the FIR draft is generated.

Constraints that apply when this is implemented:

- The transcript and its versions are not overwritten or altered. The
  officer's description is a separate source, stored on the case.
- Where the transcript-derived statement still appears (if at all) is a
  template decision for the audit.
- The draft should make clear which source each value came from, consistent
  with the provenance work in `iif_i_field_specification.md` and
  `implementation_gap_audit.md`.

## Suggested direction (for the audit to confirm or reject)

Have the backend read the registration from the case row when generating,
instead of relying on the client to send values. That keeps one authority
for the mapping, covers all of the fields above, and needs no new endpoint.
The three request overrides could then be kept for compatibility or retired.
The order of precedence for each field (registration, request override,
extracted candidate) should be decided field by field in the audit.

## Related rule

`PATCH /api/review/case/{case_id}` is refused with 409 once an FIR draft
exists, because the draft was generated from the registration as it was
then. Any mapping change must keep that rule meaningful.
