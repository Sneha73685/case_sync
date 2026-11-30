import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import FieldReviewPanel from "./FieldReviewPanel";
import {
  approveFields,
  getApprovalPreview,
  getFieldReview,
  recordFieldDecision,
  reextractFields,
} from "../api/api";
// Real responses of the C12 API for synthetic cases (backend test data)
import FIXTURES from "../test/fieldReviewFixtures.json";

vi.mock("../api/api", () => ({
  getFieldReview: vi.fn(),
  recordFieldDecision: vi.fn(),
  reextractFields: vi.fn(),
  getApprovalPreview: vi.fn(),
  approveFields: vi.fn(),
}));

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const FULL_TEXT =
  "My name is Asha Verma. My phone number is 9876543210. On 3 March 2026 at 9:30 PM my phone was stolen near Lakeview Market.";
const CONFLICT_TEXT =
  "My name is Asha Verma. It happened at 9:30 PM. No, actually it happened at 10:15 PM.";
const NAME = "IIF1.06A.INF_NAME";
const TIME = "IIF1.03A.OCC_TIME_FROM";
const PHONE = "IIF1.06H.INF_TEL_NO";
const DISTRICT = "IIF1.01.DISTRICT";

const clone = (value) => JSON.parse(JSON.stringify(value));
const fieldIn = (state, id) =>
  state.sections.flatMap((s) => s.fields).find((f) => f.field_id === id);

/** A ready state: every required field has a current decision (from the approved case's fields). */
function readyState() {
  const state = clone(FIXTURES.state_full);
  for (const field of state.sections.flatMap((s) => s.fields)) {
    if (field.required) {
      field.decided = true;
      field.revision = 1;
      field.decision = {
        id: `d-${field.field_id}`, revision: 1, action: "manual", value: `Value of ${field.label}`,
        evidence: null, reason: null, phone_owner_confirmed: null,
        decided_by: { id: "o1", label: "Test Officer (TEST-0001)" }, decided_at: "2026-11-30T08:00:00Z",
        source_transcript_id: state.transcript_id, source_version_number: 1, extractor_version: "c10-v1",
        validity: "current", review_reason: null, ai_candidates_changed: false, history_count: 1,
      };
    }
  }
  state.approval = { ready: true, blocked_by: [], undecided: [], needs_review: [], content_sha256: "a".repeat(64) };
  return state;
}

function renderPanel(props = {}) {
  const user = userEvent.setup();
  const onCaseChanged = vi.fn(async () => {});
  const onEditingChange = vi.fn();
  const view = render(
    <FieldReviewPanel caseId={CASE_ID} transcriptText={FULL_TEXT} refreshKey={0}
                      processingActive={false} blockedReason={null} onCaseChanged={onCaseChanged}
                      onEditingChange={onEditingChange} formatDate={(v) => `at ${v}`} {...props} />,
  );
  return { user, onCaseChanged, onEditingChange, ...view };
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("field review display", () => {
  it("shows all 51 fields under the backend's sections, with status, candidates and evidence", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_full));
    renderPanel();
    await screen.findByText("Field review and approval");
    const rows = document.querySelectorAll('[data-testid^="field-IIF1."]');
    expect(rows.length).toBe(51);
    for (const section of FIXTURES.state_full.sections) {
      expect(screen.getByText(`${section.section}. ${section.title}`, { exact: false })).toBeTruthy();
    }
    const name = screen.getByTestId(`field-${NAME}`);
    expect(within(name).getByText("Extracted")).toBeTruthy();
    // The candidate value, and its evidence quote from the transcript
    expect(within(name).getAllByText("Asha Verma").length).toBe(2);
    expect(within(name).getByText(/characters 11–21/)).toBeTruthy();
    expect(within(name).getByText("No decision yet.")).toBeTruthy();
    // Statuses the backend reported are each shown
    expect(screen.getAllByText("Not assessed").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Not stated").length).toBeGreaterThan(0);
  });

  it("never records a decision by itself: loading sends nothing", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_full));
    renderPanel();
    await screen.findByTestId(`field-${NAME}`);
    expect(recordFieldDecision).not.toHaveBeenCalled();
    expect(approveFields).not.toHaveBeenCalled();
  });

  it("shows conflicting candidates and unassigned mentions", async () => {
    const state = clone(FIXTURES.state_conflict);
    state.unassigned_mentions = [{ entity_group: "LOC", word: "Old Fort", start: 1, end: 9, masked: false,
      reason: "evidence_not_verified" }];
    vi.mocked(getFieldReview).mockResolvedValue(state);
    renderPanel({ transcriptText: CONFLICT_TEXT });
    const time = await screen.findByTestId(`field-${TIME}`);
    expect(within(time).getByText("Conflicting")).toBeTruthy();
    expect(within(time).getByText("21:30")).toBeTruthy();
    expect(within(time).getByText("22:15")).toBeTruthy();
    const unassigned = screen.getByTestId("unassigned");
    expect(within(unassigned).getByText(/Old Fort/)).toBeTruthy();
    expect(within(unassigned).getByText(/not found in the transcript/)).toBeTruthy();
    expect(within(screen.getByTestId("readiness")).getByText(/Unresolved conflicts: Time from/)).toBeTruthy();
  });

  it("explains why approval is blocked, with counts and the missing fields", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_full));
    renderPanel();
    const readiness = await screen.findByTestId("readiness");
    expect(within(readiness).getByText(/Required fields decided: 0 of 9/)).toBeTruthy();
    expect(within(readiness).getByText("Some required fields have no decision yet.")).toBeTruthy();
    expect(within(readiness).getByText(/Missing: District, Police Station/)).toBeTruthy();
    expect(within(readiness).getByRole("button", { name: "Review and approve…" }).disabled).toBe(true);
  });

  it("explains an extraction that is not usable and offers to extract again", async () => {
    const state = clone(FIXTURES.state_full);
    state.state = "stale";
    state.message = "The extraction was made from an earlier transcript version.";
    state.approval = { ready: false, blocked_by: ["stale"], undecided: [], needs_review: [], content_sha256: null };
    vi.mocked(getFieldReview).mockResolvedValue(state);
    renderPanel();
    expect(await screen.findByText(state.message)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Extract fields again" })).toBeTruthy();
    expect(document.querySelectorAll('[data-testid^="field-IIF1."]').length).toBe(0);
  });
});

describe("officer decisions", () => {
  it("accepts an AI candidate only on the officer's action, with the revision and transcript seen", async () => {
    const state = clone(FIXTURES.state_full);
    vi.mocked(getFieldReview).mockResolvedValue(state);
    vi.mocked(recordFieldDecision).mockResolvedValue({});
    const { user, onEditingChange } = renderPanel();
    const name = await screen.findByTestId(`field-${NAME}`);
    await user.click(within(name).getByRole("button", { name: /Decide: Name of complainant/ }));
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(within(name).getByRole("button", { name: "Record decision" }));
    await waitFor(() => expect(recordFieldDecision).toHaveBeenCalledTimes(1));
    const candidate = fieldIn(state, NAME).candidates[0];
    expect(recordFieldDecision).toHaveBeenCalledWith(CASE_ID, {
      field_id: NAME, action: "accept", source_transcript_id: state.transcript_id,
      expected_revision: null, candidate_id: candidate.candidate_id,
    });
    await waitFor(() => expect(getFieldReview).toHaveBeenCalledTimes(2)); // reloaded from the server
  });

  it("requires a reason to choose between conflicting candidates", async () => {
    const state = clone(FIXTURES.state_conflict);
    vi.mocked(getFieldReview).mockResolvedValue(state);
    vi.mocked(recordFieldDecision).mockResolvedValue({});
    const { user } = renderPanel({ transcriptText: CONFLICT_TEXT });
    const time = await screen.findByTestId(`field-${TIME}`);
    await user.click(within(time).getByRole("button", { name: /Decide: Time from/ }));
    const form = within(time).getByRole("form", { name: "Decision for Time from" });
    expect(within(form).getByLabelText("Choose a candidate").checked).toBe(true);
    const submit = within(form).getByRole("button", { name: "Record decision" });
    expect(submit.disabled).toBe(true);
    await user.click(within(form).getByLabelText(/22:15/));
    expect(within(form).getByText("A reason is required for this decision.")).toBeTruthy();
    await user.type(within(form).getByLabelText(/Reason \(required\)/), "The informant corrected the time.");
    await user.click(submit);
    const second = fieldIn(state, TIME).candidates[1];
    await waitFor(() => expect(recordFieldDecision).toHaveBeenCalledWith(CASE_ID, {
      field_id: TIME, action: "choose", source_transcript_id: state.transcript_id, expected_revision: null,
      candidate_id: second.candidate_id, reason: "The informant corrected the time.",
    }));
  });

  it("edits a value with a reason, and enters a manual value where there is no candidate", async () => {
    const state = clone(FIXTURES.state_full);
    vi.mocked(getFieldReview).mockResolvedValue(state);
    vi.mocked(recordFieldDecision).mockResolvedValue({});
    const { user } = renderPanel();
    const name = await screen.findByTestId(`field-${NAME}`);
    await user.click(within(name).getByRole("button", { name: /Decide: Name/ }));
    await user.click(within(name).getByLabelText("Edit the value"));
    const value = within(name).getByRole("textbox", { name: "Value" });
    await user.clear(value);
    await user.type(value, "Asha R. Verma");
    await user.type(within(name).getByLabelText(/Reason \(required\)/), "Full name given later.");
    await user.click(within(name).getByRole("button", { name: "Record decision" }));
    await waitFor(() => expect(recordFieldDecision).toHaveBeenLastCalledWith(CASE_ID, expect.objectContaining({
      field_id: NAME, action: "edit", value: "Asha R. Verma", reason: "Full name given later.",
      expected_revision: null,
    })));

    const district = screen.getByTestId(`field-${DISTRICT}`);
    await user.click(within(district).getByRole("button", { name: /Decide: District/ }));
    expect(within(district).getByLabelText("Enter a value").checked).toBe(true);
    expect(within(district).queryByLabelText("Not stated by the informant")).toBeNull(); // not assessed
    await user.type(within(district).getByRole("textbox", { name: "Value" }), "Synthetic District");
    await user.click(within(district).getByRole("button", { name: "Record decision" }));
    await waitFor(() => expect(recordFieldDecision).toHaveBeenLastCalledWith(CASE_ID, {
      field_id: DISTRICT, action: "manual", source_transcript_id: state.transcript_id,
      expected_revision: null, value: "Synthetic District",
    }));
  });

  it("asks who owns a telephone number before recording it", async () => {
    const state = clone(FIXTURES.state_full);
    vi.mocked(getFieldReview).mockResolvedValue(state);
    vi.mocked(recordFieldDecision).mockResolvedValue({});
    const { user } = renderPanel();
    const phone = await screen.findByTestId(`field-${PHONE}`);
    await user.click(within(phone).getByRole("button", { name: /Decide: Telephone/ }));
    const submit = within(phone).getByRole("button", { name: "Record decision" });
    expect(submit.disabled).toBe(true);
    await user.click(within(phone).getByLabelText("The number belongs to the informant"));
    await user.click(submit);
    await waitFor(() => expect(recordFieldDecision).toHaveBeenCalledWith(CASE_ID, expect.objectContaining({
      field_id: PHONE, action: "accept", phone_owner_confirmed: true,
    })));
  });

  it("marks a field not stated, with the reason the server requires beside a candidate", async () => {
    const state = clone(FIXTURES.state_full);
    vi.mocked(getFieldReview).mockResolvedValue(state);
    vi.mocked(recordFieldDecision).mockResolvedValue({});
    const { user } = renderPanel();
    const name = await screen.findByTestId(`field-${NAME}`);
    await user.click(within(name).getByRole("button", { name: /Decide: Name/ }));
    await user.click(within(name).getByLabelText("Not stated by the informant"));
    await user.type(within(name).getByLabelText(/Reason \(required\)/), "Not the informant's name.");
    await user.click(within(name).getByRole("button", { name: "Record decision" }));
    await waitFor(() => expect(recordFieldDecision).toHaveBeenCalledWith(CASE_ID, {
      field_id: NAME, action: "not_stated", source_transcript_id: state.transcript_id, expected_revision: null,
      reason: "Not the informant's name.",
    }));
  });

  it("reconfirms a decision on an earlier transcript with fresh evidence from the current one", async () => {
    const state = clone(FIXTURES.state_full);
    const name = fieldIn(state, NAME);
    name.revision = 1;
    name.decision = { ...FIXTURES.state_approved.sections.flatMap((s) => s.fields)
      .find((f) => f.field_id === NAME).decision, validity: "needs_review", review_reason: "transcript_changed" };
    name.decision.evidence = { start: 11, end: 21, quote: "Asha Verma" };
    vi.mocked(getFieldReview).mockResolvedValue(state);
    vi.mocked(recordFieldDecision).mockResolvedValue({});
    const corrected = `Statement recorded. ${FULL_TEXT}`;
    const { user } = renderPanel({ transcriptText: corrected });
    const row = await screen.findByTestId(`field-${NAME}`);
    expect(within(row).getByText(/Needs review: The transcript was corrected/)).toBeTruthy();
    await user.click(within(row).getByRole("button", { name: /Change decision|Review decision/ }));
    await user.click(within(row).getByLabelText("Reconfirm"));
    await user.click(within(row).getByRole("button", { name: "Record decision" }));
    const start = corrected.indexOf("Asha Verma");
    await waitFor(() => expect(recordFieldDecision).toHaveBeenCalledWith(CASE_ID, expect.objectContaining({
      field_id: NAME, action: "reconfirm", expected_revision: 1,
      evidence: { start, end: start + 10, quote: "Asha Verma" },
    })));
  });

  it("never overwrites a newer decision: a stale revision reloads the field and says so", async () => {
    const before = clone(FIXTURES.state_full);
    const after = clone(FIXTURES.state_full);
    const decided = FIXTURES.state_approved.sections.flatMap((s) => s.fields).find((f) => f.field_id === NAME);
    Object.assign(fieldIn(after, NAME), { decision: decided.decision, revision: 1, decided: true });
    vi.mocked(getFieldReview).mockResolvedValueOnce(before).mockResolvedValue(after);
    const refused = Object.assign(new Error("This field was decided by someone else in the meantime."), { status: 409 });
    vi.mocked(recordFieldDecision).mockRejectedValue(refused);
    const { user } = renderPanel();
    const name = await screen.findByTestId(`field-${NAME}`);
    await user.click(within(name).getByRole("button", { name: /Decide: Name/ }));
    await user.click(within(name).getByRole("button", { name: "Record decision" }));
    const row = await screen.findByTestId(`field-${NAME}`);
    await waitFor(() => expect(within(row).getByRole("alert").textContent).toMatch(/changed after you opened it/));
    expect(recordFieldDecision).toHaveBeenCalledTimes(1);              // never retried
    expect(within(row).queryByRole("form")).toBeNull();                 // editor closed
    expect(within(row).getByText(/Revision 1 by Test Officer/)).toBeTruthy(); // the newer decision is shown
  });

  it("shows the server's refusal of an invalid value and keeps the editor open", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_full));
    vi.mocked(recordFieldDecision).mockRejectedValue(Object.assign(
      new Error("The value must be a calendar date written YYYY-MM-DD."), { status: 422 }));
    const { user } = renderPanel();
    const district = await screen.findByTestId(`field-${DISTRICT}`);
    await user.click(within(district).getByRole("button", { name: /Decide: District/ }));
    await user.type(within(district).getByRole("textbox", { name: "Value" }), "x");
    await user.click(within(district).getByRole("button", { name: "Record decision" }));
    expect(await within(district).findByText(/calendar date/)).toBeTruthy();
    expect(within(district).getByRole("form")).toBeTruthy();
  });

  it("offers no decision while processing runs or other changes are unsaved", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_full));
    renderPanel({ processingActive: true });
    await screen.findByTestId(`field-${NAME}`);
    expect(screen.queryAllByRole("button", { name: /^Decide/ })).toEqual([]);
    expect(screen.getByText("The recording is still being processed.")).toBeTruthy();
  });
});

describe("re-extraction", () => {
  it("explains what re-extraction changes and runs only after confirmation", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_full));
    vi.mocked(reextractFields).mockResolvedValue({ success: true });
    const { user, onCaseChanged } = renderPanel();
    await user.click(await screen.findByRole("button", { name: "Extract fields again" }));
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByText(/decision already recorded is kept/)).toBeTruthy();
    expect(within(dialog).getByText(/candidates may change/)).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(reextractFields).not.toHaveBeenCalled();

    await user.click(screen.getByRole("button", { name: "Extract fields again" }));
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Extract again" }));
    await waitFor(() => expect(reextractFields).toHaveBeenCalledWith(CASE_ID));
    await waitFor(() => expect(onCaseChanged).toHaveBeenCalled());
    expect(await screen.findByText(/Extracted again from the current transcript/)).toBeTruthy();
  });
});

describe("approval", () => {
  it("approves with exactly the server's previewed hash after explicit confirmation", async () => {
    const state = readyState();
    const approvedState = clone(FIXTURES.state_approved);
    vi.mocked(getFieldReview).mockResolvedValueOnce(state).mockResolvedValue(approvedState);
    const preview = { ...clone(FIXTURES.preview), ready: true, content_sha256: "b".repeat(64) };
    vi.mocked(getApprovalPreview).mockResolvedValue(preview);
    vi.mocked(approveFields).mockResolvedValue(clone(FIXTURES.approve));
    const { user, onCaseChanged } = renderPanel();

    const readiness = await screen.findByTestId("readiness");
    expect(within(readiness).getByText(/Required fields decided: 9 of 9/)).toBeTruthy();
    await user.click(within(readiness).getByRole("button", { name: "Review and approve…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByTestId("approval-hash").textContent).toContain("b".repeat(64));
    expect(within(dialog).getByRole("list", { name: "Values to approve" })).toBeTruthy();
    const approve = within(dialog).getByRole("button", { name: "Approve FIR" });
    expect(approve.disabled).toBe(true);                       // explicit confirmation first
    await user.click(within(dialog).getByRole("checkbox"));
    await user.click(approve);

    await waitFor(() => expect(approveFields).toHaveBeenCalledWith(CASE_ID, "b".repeat(64)));
    expect((await screen.findByText(/FIR approved\. Snapshot/)).textContent).toContain(FIXTURES.approve.snapshot_id);
    const summary = await screen.findByTestId("approved-summary");
    expect(within(summary).getByText(FIXTURES.state_approved.snapshot.content_sha256)).toBeTruthy();
    expect(onCaseChanged).toHaveBeenCalled();
    expect(screen.queryAllByRole("button", { name: /^(Decide|Change decision|Review decision)/ })).toEqual([]);
  });

  it("does not open the confirmation when the server says the fields are not ready", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(readyState());
    vi.mocked(getApprovalPreview).mockResolvedValue({
      ...clone(FIXTURES.preview), ready: false, blocked_by: ["needs_review"], content_sha256: "c".repeat(64),
    });
    const { user } = renderPanel();
    await user.click(await screen.findByRole("button", { name: "Review and approve…" }));
    expect(await screen.findByText(/The server refused approval/)).toBeTruthy();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(approveFields).not.toHaveBeenCalled();
  });

  it("reports a hash that no longer matches (fields changed) and reloads", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(readyState());
    vi.mocked(getApprovalPreview).mockResolvedValue({ ...clone(FIXTURES.preview), ready: true });
    vi.mocked(approveFields).mockRejectedValue(Object.assign(
      new Error("The fields changed after they were reviewed: the reviewed hash no longer matches."),
      { status: 409, detail: null }));
    const { user } = renderPanel();
    await user.click(await screen.findByRole("button", { name: "Review and approve…" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("checkbox"));
    await user.click(within(dialog).getByRole("button", { name: "Approve FIR" }));
    expect(await screen.findByText(/reviewed hash no longer matches/)).toBeTruthy();
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(getFieldReview.mock.calls.length).toBeGreaterThanOrEqual(2));
  });

  it("an approved case is shown as locked with its snapshot", async () => {
    vi.mocked(getFieldReview).mockResolvedValue(clone(FIXTURES.state_approved));
    renderPanel();
    const summary = await screen.findByTestId("approved-summary");
    expect(within(summary).getByText(FIXTURES.state_approved.snapshot.id)).toBeTruthy();
    expect(within(summary).getByText(/Approved by Test Officer/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Review and approve…" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Extract fields again" })).toBeNull();
    expect(screen.queryAllByRole("button", { name: /^(Decide|Change decision|Review decision)/ })).toEqual([]);
  });

  it("says when an approved case has no snapshot (approved before field approval)", async () => {
    const state = clone(FIXTURES.state_approved);
    state.snapshot = null;
    vi.mocked(getFieldReview).mockResolvedValue(state);
    renderPanel();
    expect(await screen.findByText(/no approved\s+PDF can be produced/)).toBeTruthy();
  });
});

describe("transcript consistency", () => {
  it("does not offer reconfirmation evidence from a transcript other than the fields'", async () => {
    const state = clone(FIXTURES.state_full);
    const name = fieldIn(state, NAME);
    name.revision = 1;
    name.decision = { ...FIXTURES.state_approved.sections.flatMap((s) => s.fields)
      .find((f) => f.field_id === NAME).decision, validity: "needs_review", review_reason: "transcript_changed",
      evidence: { start: 11, end: 21, quote: "Asha Verma" } };
    vi.mocked(getFieldReview).mockResolvedValue(state);
    const { user } = renderPanel({ transcriptId: "another-version" });
    expect(await screen.findByText(/the transcript shown is not the current one/)).toBeTruthy();
    const row = screen.getByTestId(`field-${NAME}`);
    await user.click(within(row).getByRole("button", { name: /Review decision/ }));
    await user.click(within(row).getByLabelText("Reconfirm"));
    expect(within(row).getByRole("button", { name: "Record decision" }).disabled).toBe(true);
    expect(within(row).getByText("Reload the case first.")).toBeTruthy();
  });
});
