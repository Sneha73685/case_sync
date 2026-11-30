import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import PeoplePanel, {
  CONFIRMATION_NOTE,
  EMPTY_MESSAGE,
  FIR_SEPARATION_NOTE,
  ROLE_LABELS,
  attestationText,
  confirmBlockedReason,
  importBlockedReason,
  importSummary,
  labelProblem,
  nameProblem,
  roleLabels,
} from "./PeoplePanel";
import { localDisplay } from "../test/timezone";
import {
  addPerson,
  assignPersonRole,
  confirmPerson,
  deletePerson,
  getPeople,
  getPerson,
  importExtractedPeople,
  removePersonRole,
  renamePerson,
} from "../api/api";

vi.mock("../api/api", () => ({
  getPeople: vi.fn(),
  getPerson: vi.fn(),
  addPerson: vi.fn(),
  importExtractedPeople: vi.fn(),
  renamePerson: vi.fn(),
  deletePerson: vi.fn(),
  assignPersonRole: vi.fn(),
  removePersonRole: vi.fn(),
  confirmPerson: vi.fn(),
}));

// Requests importing, adding or loading must never cause (no role is
// assigned, nobody is renamed, confirmed or deleted as a side effect)
const NOT_OFFERED = [
  getPerson, renamePerson, deletePerson, assignPersonRole, removePersonRole, confirmPerson,
];
// Requests this panel must never send at all (confirmation and deletion are
// not part of it)
const NEVER_SENT = [getPerson, deletePerson, confirmPerson];
// The only controls of a panel that is not final, with no failure shown
const OFFERED_BUTTONS = ["Import people from the extracted information", "Add person"];
const buttonNames = () => screen.queryAllByRole("button").map((b) => b.textContent);

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const STAMP = "2026-11-18T10:05:00Z"; // API contract: ISO 8601 UTC with "Z"

const version = (number) => ({ id: `t${number}`, version_number: number, text: `Statement v${number}` });

const extraction = (overrides = {}) => ({
  id: "e1",
  source_transcript_id: "t1",
  source_version_number: 1,
  extracted_at: STAMP,
  updated_at: STAMP,
  is_stale: false,
  ...overrides,
});

const person = (overrides = {}) => ({
  id: "p1",
  case_id: CASE_ID,
  name: "Asha Verma",
  origin: "EXTRACTED",
  extracted_from_transcript_id: "t1",
  roles: [],
  confirmed_against_transcript_id: null,
  confirmed_at: null,
  confirmed_by_label: null,
  confirmed_by_identity_assurance: null,
  is_confirmation_current: false,
  is_stale: false,
  created_at: STAMP,
  updated_at: STAMP,
  ...overrides,
});

const officerAdded = (overrides = {}) =>
  person({ id: "p2", name: "Meera Iyer", origin: "OFFICER_ADDED", extracted_from_transcript_id: null, ...overrides });

const listing = (people = [], currentTranscriptId = "t1") => ({
  case_id: CASE_ID,
  current_transcript_id: currentTranscriptId,
  people,
});

const failure = (status, message) => Object.assign(new Error(message), { status, fieldErrors: {} });

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const baseProps = (overrides = {}) => ({
  caseId: CASE_ID,
  transcript: version(1),
  entities: extraction(),
  language: "en",
  caseIsFinal: false,
  onRefresh: vi.fn(async () => {}),
  ...overrides,
});

const renderPanel = (overrides = {}) => {
  const props = baseProps(overrides);
  const user = userEvent.setup();
  const view = render(<PeoplePanel {...props} />);
  const rerenderWith = (changes) => {
    Object.assign(props, changes);
    view.rerender(<PeoplePanel {...props} />);
  };
  return { user, props, rerenderWith, ...view };
};

const peopleList = () => screen.getByRole("list", { name: "People of this case" });
const rowOf = (name) =>
  within(peopleList())
    .getAllByRole("listitem")
    .find((item) => within(item).queryByRole("heading", { name }));

beforeEach(() => {
  vi.clearAllMocks();
});

describe("loading", () => {
  it("shows a loading status, then the people", async () => {
    const pending = deferred();
    vi.mocked(getPeople).mockReturnValue(pending.promise);
    renderPanel();

    expect(screen.getByRole("status").textContent).toBe("Loading people…");
    expect(getPeople).toHaveBeenCalledWith(CASE_ID);

    await act(async () => pending.resolve(listing([person(), officerAdded()])));

    expect(within(peopleList()).getAllByRole("heading").map((h) => h.textContent)).toEqual([
      "Asha Verma",
      "Meera Iyer",
    ]);
    expect(screen.queryByText("Loading people…")).toBeNull();
    expect(screen.getByRole("heading", { name: "People and Roles" })).toBeTruthy();
  });

  it("shows one list item per person, in the server's order", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([officerAdded(), person(), person({ id: "p3", name: "Ravi Kumar" })]),
    );
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    const rows = within(peopleList()).getAllByRole("listitem").filter((item) => item.parentElement === peopleList());
    expect(rows).toHaveLength(3);
    expect(rows.map((row) => within(row).getAllByRole("heading")[0].textContent)).toEqual([
      "Meera Iyer", "Asha Verma", "Ravi Kumar",
    ]);
  });

  it("shows the empty state, with only the import and add controls", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    renderPanel();
    expect(await screen.findByText(EMPTY_MESSAGE)).toBeTruthy();
    expect(buttonNames()).toEqual(OFFERED_BUTTONS);
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
  });

  it("uses the Hindi font for names in a Hindi case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ name: "आशा वर्मा" })]));
    renderPanel({ language: "hi" });
    const name = await screen.findByRole("heading", { name: "आशा वर्मा" });
    expect(name.className).toContain("font-hindi");
  });

  it("states that extraction and confirmation are not verification", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    renderPanel();
    await screen.findByText(EMPTY_MESSAGE);
    expect(screen.getByText("AI extraction is not verification by an officer.")).toBeTruthy();
    expect(screen.getByText(CONFIRMATION_NOTE)).toBeTruthy();
  });
});

describe("origin and extraction provenance", () => {
  it("shows a current AI extraction with its version number", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(rowOf("Asha Verma").textContent).toContain(
      "AI-extracted from the current transcript version (version 1).",
    );
    expect(rowOf("Asha Verma").textContent).not.toMatch(/earlier transcript version/);
  });

  it("does not give a version number the page cannot show", async () => {
    // Current according to the server, but not the version displayed
    vi.mocked(getPeople).mockResolvedValue(listing([person({ extracted_from_transcript_id: "t9" })]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(rowOf("Asha Verma").textContent).toContain("AI-extracted from the current transcript version.");
    expect(rowOf("Asha Verma").textContent).not.toContain("(version");
  });

  it("shows a stale AI extraction as from an earlier, not current, version", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({ is_stale: true, extracted_from_transcript_id: "t1" })], "t2"),
    );
    renderPanel({ transcript: version(2) });
    await screen.findByRole("list", { name: "People of this case" });
    const text = rowOf("Asha Verma").textContent;
    expect(text).toContain("AI-extracted from an earlier transcript version — not the current version.");
    expect(text).not.toContain("from the current transcript version");
  });

  it("uses the server's flag, not its own comparison", async () => {
    // Same source as the displayed version, but the server says stale
    vi.mocked(getPeople).mockResolvedValue(listing([person({ is_stale: true })]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(rowOf("Asha Verma").textContent).toContain("earlier transcript version — not the current version");
  });

  it("shows an officer-added person without any extraction label", async () => {
    // Even if a stale flag were sent, it does not apply to officer-added people
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded({ is_stale: true })]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    const text = rowOf("Meera Iyer").textContent;
    expect(text).toContain("Added by an officer.");
    expect(text).not.toMatch(/AI-extracted|earlier transcript version — not the current/);
  });
});

describe("roles", () => {
  it("lists exactly the backend's roles, in its order", async () => {
    const actual = await vi.importActual("../api/api");
    expect(ROLE_LABELS.map(([role]) => role)).toEqual([...actual.PERSON_ROLES]);
    expect(ROLE_LABELS.map(([, label]) => label)).toEqual([
      "Complainant", "Victim", "Accused", "Suspect", "Witness", "Other",
    ]);
  });

  it("shows all six roles in the fixed order, whatever order they arrive in", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({ roles: ["OTHER", "WITNESS", "SUSPECT", "ACCUSED", "VICTIM", "COMPLAINANT"] })]),
    );
    renderPanel();
    const roles = await screen.findByRole("list", { name: "Roles of Asha Verma" });
    expect(within(roles).getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "Complainant", "Victim", "Accused", "Suspect", "Witness", "Other",
    ]);
  });

  it("says when no role is assigned", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(within(rowOf("Asha Verma")).getByText("No role assigned")).toBeTruthy();
  });

  it("keeps an unknown value visible after the known roles", () => {
    expect(roleLabels(["MYSTERY", "WITNESS", "VICTIM"])).toEqual(["Victim", "Witness", "MYSTERY"]);
    expect(roleLabels(null)).toEqual([]);
  });

  it("does not treat a role as a confirmation", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ roles: ["COMPLAINANT"] })]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(rowOf("Asha Verma").textContent).toContain("Not confirmed by an officer.");
  });
});

describe("confirmation", () => {
  it("shows an unconfirmed person", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    const text = rowOf("Asha Verma").textContent;
    expect(text).toContain("Not confirmed by an officer.");
    expect(text).not.toMatch(/Confirmed against/);
  });

  it("shows a current confirmation, its time in the viewer's timezone and its unverified label", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({
        confirmed_against_transcript_id: "t1",
        confirmed_at: STAMP,
        confirmed_by_label: "SI Sharma",
        confirmed_by_identity_assurance: "UNAUTHENTICATED",
        is_confirmation_current: true,
      })]),
    );
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    const text = rowOf("Asha Verma").textContent;
    expect(text).toContain("Confirmed against the current transcript version (version 1).");
    expect(text).toContain(`Recorded ${localDisplay(2026, 11, 18, 10, 5)}.`);
    expect(text).not.toContain("(UTC");
    expect(text).toContain("Label: SI Sharma (as typed — identity not verified)");
    expect(text).not.toMatch(/\bverified by\b|authenticated officer|identity confirmed|legally/i);
  });

  it("shows a confirmation against an earlier version as no longer current", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([officerAdded({
        confirmed_against_transcript_id: "t1",
        confirmed_at: STAMP,
        confirmed_by_identity_assurance: "UNAUTHENTICATED",
        is_confirmation_current: false,
      })], "t2"),
    );
    renderPanel({ transcript: version(2) });
    await screen.findByRole("list", { name: "People of this case" });
    const text = rowOf("Meera Iyer").textContent;
    expect(text).toContain("Confirmed against an earlier transcript version — no longer current.");
    expect(text).toContain("No label was given (identity not verified).");
    // Extraction staleness does not apply to an officer-added person
    expect(text).toContain("Added by an officer.");
  });

  it("keeps extraction staleness and confirmation currency separate", async () => {
    // Extracted from an earlier version, confirmed against the current one
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({
        is_stale: true,
        confirmed_against_transcript_id: "t2",
        confirmed_at: STAMP,
        is_confirmation_current: true,
      })], "t2"),
    );
    renderPanel({ transcript: version(2) });
    await screen.findByRole("list", { name: "People of this case" });
    const text = rowOf("Asha Verma").textContent;
    expect(text).toContain("AI-extracted from an earlier transcript version — not the current version.");
    expect(text).toContain("Confirmed against the current transcript version (version 2).");
  });

  it("reads a legacy confirmation time without an offset as UTC, not local time", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({
        confirmed_against_transcript_id: "t1",
        confirmed_at: "2026-11-18T23:30:00.123456",
        is_confirmation_current: true,
      })]),
    );
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(rowOf("Asha Verma").textContent).toContain(`Recorded ${localDisplay(2026, 11, 18, 23, 30)}.`);
  });

  it("omits the time line when the time cannot be read", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({ confirmed_against_transcript_id: "t1", confirmed_at: "garbage", is_confirmation_current: true })]),
    );
    renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    expect(rowOf("Asha Verma").textContent).not.toContain("Recorded");
  });
});

describe("transcript version mismatch", () => {
  it("warns, reloads the case once automatically, and then leaves it to the officer", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()], "t3"));
    const { user, props } = renderPanel({ transcript: version(2) });

    const notice = await screen.findByText(/The transcript changed since this page was loaded/);
    expect(notice.closest("[role=status]")).toBeTruthy();
    expect(notice.textContent).toMatch(/can change again at any time/);
    await waitFor(() => expect(props.onRefresh).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));

    // Still disagreeing: no further automatic reloads
    await act(async () => {});
    expect(props.onRefresh).toHaveBeenCalledTimes(1);
    expect(getPeople).toHaveBeenCalledTimes(2);

    await user.click(screen.getByRole("button", { name: "Reload the case and the list of people" }));
    expect(props.onRefresh).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(3));
  });

  it("clears once the reloaded case shows the same version", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ extracted_from_transcript_id: "t3" })], "t3"));
    // A stand-in page whose reload brings in the version the server has
    const onRefresh = vi.fn();
    function Page() {
      const [shown, setShown] = useState(version(2));
      onRefresh.mockImplementation(async () => setShown(version(3)));
      return <PeoplePanel {...baseProps({ transcript: shown, onRefresh })} />;
    }
    render(<Page />);

    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(screen.queryByText(/The transcript changed since this page was loaded/)).toBeNull(),
    );
    expect(rowOf("Asha Verma").textContent).toContain("current transcript version (version 3)");
  });

  it("is not reported while a list for the previous version is being replaced", async () => {
    vi.mocked(getPeople).mockResolvedValueOnce(listing([person()], "t1"));
    const pending = deferred();
    vi.mocked(getPeople).mockReturnValueOnce(pending.promise);
    const { props, rerenderWith } = renderPanel();
    await screen.findByRole("list", { name: "People of this case" });

    rerenderWith({ transcript: version(2) });
    expect(screen.getByRole("status").textContent).toBe("Updating the list of people…");
    expect(screen.queryByText(/The transcript changed since/)).toBeNull();
    await act(async () => pending.resolve(listing([person({ is_stale: true })], "t2")));
    expect(screen.queryByText(/The transcript changed since/)).toBeNull();
    expect(props.onRefresh).not.toHaveBeenCalled();
  });

  it("is not reported for a case without a transcript", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()], null));
    const { props } = renderPanel({ transcript: null, entities: null });
    await screen.findByRole("list", { name: "People of this case" });
    expect(screen.queryByText(/The transcript changed since/)).toBeNull();
    expect(props.onRefresh).not.toHaveBeenCalled();
  });
});

describe("refetching", () => {
  it("loads again after the transcript version changes", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person()], "t1"))
      .mockResolvedValueOnce(listing([person({ is_stale: true })], "t2"));
    const { rerenderWith } = renderPanel();
    await screen.findByRole("list", { name: "People of this case" });

    rerenderWith({ transcript: version(2), entities: extraction({ is_stale: true }) });

    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(await screen.findByText(/AI-extracted from an earlier transcript version/)).toBeTruthy();
  });

  it("loads again when the version number changes under the same id", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([], "t1"));
    const { rerenderWith } = renderPanel();
    await screen.findByText(EMPTY_MESSAGE);
    rerenderWith({ transcript: { ...version(1), version_number: 2 } });
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
  });

  it("loads again after the extraction's source changes", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([], "t2"));
    const { rerenderWith } = renderPanel({
      transcript: version(2),
      entities: extraction({ is_stale: true }),
    });
    await screen.findByText(EMPTY_MESSAGE);

    rerenderWith({ entities: extraction({ source_transcript_id: "t2", extracted_at: "2026-11-18T11:00:00Z" }) });

    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
  });

  it("loads again when the case becomes final", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    const { rerenderWith } = renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    rerenderWith({ caseIsFinal: true });
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
  });

  it("does not load again when the case is re-rendered with the same values", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    const { rerenderWith } = renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    rerenderWith({ transcript: version(1), entities: extraction() });
    await act(async () => {});
    expect(getPeople).toHaveBeenCalledTimes(1);
  });

  it("ignores an older answer that arrives after a newer one", async () => {
    const older = deferred();
    const newer = deferred();
    vi.mocked(getPeople).mockReturnValueOnce(older.promise).mockReturnValueOnce(newer.promise);
    const { rerenderWith } = renderPanel();
    rerenderWith({ transcript: version(2) });

    await act(async () => newer.resolve(listing([person({ name: "Newer Person" })], "t2")));
    await act(async () => older.resolve(listing([person({ name: "Older Person" })], "t1")));

    expect(screen.getByRole("heading", { name: "Newer Person" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Older Person" })).toBeNull();
    expect(screen.queryByText(/The transcript changed since/)).toBeNull();
  });

  it("ignores an older failure that arrives after a newer answer", async () => {
    const older = deferred();
    vi.mocked(getPeople)
      .mockReturnValueOnce(older.promise)
      .mockResolvedValueOnce(listing([person()], "t2"));
    const { props, rerenderWith } = renderPanel();
    rerenderWith({ transcript: version(2) });
    await screen.findByRole("list", { name: "People of this case" });

    await act(async () => older.reject(failure(404, "Case not found")));

    expect(screen.queryByRole("alert")).toBeNull();
    expect(props.onRefresh).not.toHaveBeenCalled();
  });
});

describe("final case", () => {
  it("shows the people read-only", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([person({ roles: ["WITNESS"] }), officerAdded()]),
    );
    renderPanel({ caseIsFinal: true });
    await screen.findByRole("list", { name: "People of this case" });
    expect(screen.getByText("This case is approved. The people below are shown read-only.")).toBeTruthy();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryAllByRole("textbox")).toHaveLength(0);
  });
});

describe("failures", () => {
  it("explains a missing answer and loads again on request", async () => {
    vi.mocked(getPeople)
      .mockRejectedValueOnce(failure(null, "Network Error"))
      .mockResolvedValueOnce(listing([person()]));
    const { user, props } = renderPanel();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain(
      "No answer was received, so the latest list of people could not be confirmed.",
    );
    expect(alert.textContent).not.toContain("Network Error");
    expect(props.onRefresh).not.toHaveBeenCalled();

    await user.click(within(alert).getByRole("button", { name: "Load the list of people again" }));
    expect(await screen.findByRole("heading", { name: "Asha Verma" })).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("keeps the last list, marked as possibly out of date, when a reload fails", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person()]))
      .mockRejectedValueOnce(failure(null, "timeout"));
    const { rerenderWith } = renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    rerenderWith({ caseIsFinal: true });

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The list shown below may be out of date.");
    expect(screen.getByRole("heading", { name: "Asha Verma" })).toBeTruthy();
  });

  it.each([400, 404])("shows the server's message for a %i and reloads the case", async (status) => {
    vi.mocked(getPeople).mockRejectedValue(failure(status, "Case not found"));
    const { props } = renderPanel();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The list of people could not be loaded: Case not found");
    expect(props.onRefresh).toHaveBeenCalledTimes(1);
  });

  it("does not reload the case for other failures", async () => {
    vi.mocked(getPeople).mockRejectedValue(failure(500, "An internal error occurred."));
    const { props } = renderPanel();
    await screen.findByRole("alert");
    expect(props.onRefresh).not.toHaveBeenCalled();
  });

  it("refuses an answer that is not a list of people, without showing it", async () => {
    vi.mocked(getPeople).mockResolvedValue({ unexpected: "<b>raw</b>" });
    renderPanel();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The list of people could not be read.");
    expect(alert.textContent).not.toContain("raw");
  });
});

describe("what is not offered", () => {
  it("changes nothing by itself, and blocks confirming while the versions differ", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([
        person({ roles: ["VICTIM"], confirmed_against_transcript_id: "t1", confirmed_at: STAMP, is_confirmation_current: true }),
        officerAdded({ roles: ["COMPLAINANT", "WITNESS"] }),
      ]),
    );
    const { rerenderWith } = renderPanel();
    await screen.findByRole("list", { name: "People of this case" });
    rerenderWith({ transcript: version(2), entities: extraction({ is_stale: true }) });
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));

    // Six role checkboxes per person; no other checkbox
    expect(screen.getAllByRole("checkbox")).toHaveLength(12);
    expect(screen.getAllByRole("textbox").map((box) => box.closest("label").textContent)).toEqual([
      "Name of the person",
    ]);
    // The page now shows version 2 while the list says version 1: the
    // mismatch reload (Unit 1), import, add; per person, confirming (only
    // for the person whose confirmation is not current), renaming (only the
    // officer-added person) and removing. Nothing else.
    expect(buttonNames()).toEqual([
      "Reload the case and the list of people", ...OFFERED_BUTTONS,
      "Remove person (Asha Verma)",
      "Confirm Meera Iyer", "Rename Meera Iyer", "Remove person (Meera Iyer)",
    ]);
    // Confirming is not possible while the list and the page disagree
    expect(screen.getByRole("button", { name: "Confirm Meera Iyer" }).disabled).toBe(true);
    for (const request of NOT_OFFERED) expect(request).not.toHaveBeenCalled();
    expect(addPerson).not.toHaveBeenCalled();
    expect(importExtractedPeople).not.toHaveBeenCalled();
  });
});

// ============== Unit 2: importing and adding ==============

const importButton = () => screen.getByRole("button", { name: /Import people from the extracted information|Importing…/ });
const nameInput = () => screen.getByLabelText("Name of the person");
const addButton = () => screen.getByRole("button", { name: /^(Add person|Adding…)$/ });

const importResult = (overrides = {}) => ({
  success: true,
  case_id: CASE_ID,
  source_transcript_id: "t1",
  already_imported: false,
  created_count: 2,
  skipped_count: 0,
  unverified_count: 0,
  people: [person(), person({ id: "p3", name: "Ravi Kumar" })],
  ...overrides,
});

// Ready to import: current extraction of the displayed version, list loaded
async function readyPanel(overrides = {}) {
  const view = renderPanel(overrides);
  await waitFor(() => expect(getPeople).toHaveBeenCalled());
  await screen.findByText(EMPTY_MESSAGE);
  return view;
}

describe("import availability", () => {
  it("is offered for current information of the displayed transcript", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    await readyPanel();
    expect(importButton().disabled).toBe(false);
  });

  it.each([
    ["stale information", { entities: extraction({ is_stale: true }) },
      "The extracted information comes from an earlier transcript version. Extract it again from the current transcript first."],
    ["information of unknown source", { entities: extraction({ source_transcript_id: null, is_stale: true }) },
      "The source of the extracted information is unknown. Extract it again from the current transcript first."],
    ["no transcript", { transcript: null, entities: null },
      "There is no transcript, so nothing has been extracted to import."],
    ["no extracted information", { entities: null },
      "Extract the information from the transcript first."],
  ])("is not offered for %s, and says why", async (_name, overrides, reason) => {
    vi.mocked(getPeople).mockResolvedValue(listing([], overrides.transcript === null ? null : "t1"));
    await readyPanel(overrides);
    const button = importButton();
    expect(button.disabled).toBe(true);
    expect(screen.getByText(reason)).toBeTruthy();
    expect(button.getAttribute("aria-describedby")).toBe(screen.getByText(reason).id);
  });

  it("is not offered while the list of people is from another transcript version", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([], "t2"));
    renderPanel();
    expect(
      await screen.findByText(
        "Reload the case first: the list of people is from a different transcript version (see above).",
      ),
    ).toBeTruthy();
    expect(importButton().disabled).toBe(true);
  });

  it("is not offered before the list of people has loaded", async () => {
    vi.mocked(getPeople).mockReturnValue(new Promise(() => {}));
    renderPanel();
    expect(importButton().disabled).toBe(true);
    expect(screen.getByText("Wait until the list of people has been loaded.")).toBeTruthy();
  });

  it("is not offered at all in a final case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    renderPanel({ caseIsFinal: true });
    await screen.findByText(EMPTY_MESSAGE);
    expect(screen.queryByRole("button", { name: /Import/ })).toBeNull();
    expect(screen.queryByLabelText("Name of the person")).toBeNull();
  });

  it("decides from the page's state in the documented order", () => {
    const ready = { caseIsFinal: false, transcript: version(1), entities: extraction(), listReady: true, mismatch: false };
    expect(importBlockedReason(ready)).toBeNull();
    expect(importBlockedReason({ ...ready, caseIsFinal: true })).toMatch(/approved/);
    expect(importBlockedReason({ ...ready, entities: extraction({ source_transcript_id: "t9" }) }))
      .toMatch(/not from the transcript version shown/);
    expect(importBlockedReason({ ...ready, listReady: false })).toMatch(/Wait until/);
    expect(importBlockedReason({ ...ready, mismatch: true })).toMatch(/different transcript version/);
  });
});

describe("importing", () => {
  it("sends nothing but the case, then shows the server's counts and reloads", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([person(), person({ id: "p3", name: "Ravi Kumar" })]));
    vi.mocked(importExtractedPeople).mockResolvedValue(
      importResult({ created_count: 2, skipped_count: 1, unverified_count: 2 }),
    );
    const { user } = await readyPanel();

    await user.click(importButton());

    expect(vi.mocked(importExtractedPeople).mock.calls).toEqual([[CASE_ID]]);
    const result = await screen.findByText("2 people were imported as AI-extracted.");
    const status = result.closest("[role=status]");
    expect(status.textContent).toContain(
      "1 entry in the extracted information was not a usable name and was skipped.",
    );
    expect(status.textContent).toContain(
      "2 names in the extracted information are not backed by the AI extraction (for example, typed or " +
        "changed by an officer), so they were not imported as AI-extracted.",
    );
    expect(status.textContent).toContain('add them with "Add person"');
    expect(status.textContent).toContain("No role was assigned and nobody was confirmed.");
    await screen.findByRole("heading", { name: "Ravi Kumar" });
    expect(getPeople).toHaveBeenCalledTimes(2);
    for (const request of NOT_OFFERED) expect(request).not.toHaveBeenCalled();
  });

  it("reports an import that was already done, without counting anything as new", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(importExtractedPeople).mockResolvedValue(
      importResult({ already_imported: true, created_count: 0, unverified_count: 1 }),
    );
    const { user } = await readyPanel();
    await user.click(importButton());

    const status = (await screen.findByText(/were already imported/)).closest("[role=status]");
    expect(status.textContent).toContain(
      "People from this extraction were already imported. Nothing new was added.",
    );
    expect(status.textContent).toContain("1 name in the extracted information is not backed");
    expect(status.textContent).not.toMatch(/imported as AI-extracted\.$|people were imported/);
  });

  it("summarises from the counts alone", () => {
    expect(importSummary(importResult({ created_count: 1 }))[0]).toBe("1 person was imported as AI-extracted.");
    expect(importSummary(importResult({ created_count: 0 }))[0]).toBe("No people were imported.");
    expect(importSummary(importResult({ created_count: 0 })).join(" ")).not.toMatch(/skipped|not backed/);
    expect(importSummary({ created_count: "2" })).toEqual([
      "The import finished, but its result could not be read. The list of people has been reloaded.",
    ]);
    expect(importSummary(null)).toHaveLength(1);
  });

  it("starts one import however often it is pressed", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    const pending = deferred();
    vi.mocked(importExtractedPeople).mockReturnValue(pending.promise);
    const { user } = await readyPanel();

    const button = importButton();
    await user.click(button);
    fireEvent.click(button);
    fireEvent.click(button);
    expect(importButton().textContent).toBe("Importing…");
    expect(importButton().disabled).toBe(true);
    await act(async () => pending.resolve(importResult()));
    expect(importExtractedPeople).toHaveBeenCalledTimes(1);
  });

  it.each([
    [404, "Entities not found. Please run entity extraction first.", false],
    [409, "The extracted information was not extracted from the current transcript version.", true],
    [400, "This case is approved and can no longer be changed.", true],
  ])("shows a %i with the server's message and reloads", async (status, message, reloadsCase) => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(importExtractedPeople).mockRejectedValue(failure(status, message));
    const { user, props } = await readyPanel();
    await user.click(importButton());

    const alert = await screen.findByText(`Not imported: ${message}`);
    expect(alert.getAttribute("role")).toBe("alert");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(props.onRefresh).toHaveBeenCalledTimes(reloadsCase ? 1 : 0);
    expect(importExtractedPeople).toHaveBeenCalledTimes(1);
  });

  it("says when the outcome is unknown, reloads, and never sends it again", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(importExtractedPeople).mockRejectedValue(failure(null, "timeout of 60000ms exceeded"));
    const { user } = await readyPanel();
    await user.click(importButton());

    const alert = await screen.findByText(/it is not known whether any people were imported/);
    expect(alert.textContent).toContain("Nothing was resubmitted.");
    expect(alert.textContent).not.toContain("timeout");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(importExtractedPeople).toHaveBeenCalledTimes(1);
  });
});

describe("adding a person", () => {
  it("sends only the trimmed name, reloads, and clears the field once the person is listed", async () => {
    const added = officerAdded();
    const reloaded = deferred();
    vi.mocked(getPeople).mockResolvedValueOnce(listing([])).mockReturnValueOnce(reloaded.promise);
    vi.mocked(addPerson).mockResolvedValue(added);
    const onEditingChange = vi.fn();
    const { user } = await readyPanel({ onEditingChange });

    await user.type(nameInput(), "  Meera Iyer  ");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(addButton());

    expect(vi.mocked(addPerson).mock.calls).toEqual([[CASE_ID, "Meera Iyer"]]);
    // Added, but not yet shown in a reloaded list: the text stays
    expect(nameInput().value).toBe("  Meera Iyer  ");
    expect(addButton().disabled).toBe(true);
    expect(onEditingChange).not.toHaveBeenLastCalledWith(false);

    await act(async () => reloaded.resolve(listing([added])));

    expect(nameInput().value).toBe("");
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    expect(screen.getByRole("heading", { name: "Meera Iyer" })).toBeTruthy();
    expect(
      screen.getByText(
        "Meera Iyer was added as entered by an officer. No role was assigned and the person is not confirmed.",
      ).getAttribute("role"),
    ).toBe("status");
    expect(getPeople).toHaveBeenCalledTimes(2);
    for (const request of NOT_OFFERED) expect(request).not.toHaveBeenCalled();
    expect(importExtractedPeople).not.toHaveBeenCalled();
  });

  it("keeps the text, and blocks adding again, when the list cannot be reloaded afterwards", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([]))
      .mockRejectedValueOnce(failure(null, "Network Error"))
      .mockResolvedValueOnce(listing([officerAdded()]));
    vi.mocked(addPerson).mockResolvedValue(officerAdded());
    const { user } = await readyPanel();

    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());

    expect(await screen.findByText(/The person was added, but the list could not be reloaded/)).toBeTruthy();
    expect(nameInput().value).toBe("Meera Iyer");
    expect(addButton().disabled).toBe(true);

    await user.click(screen.getByRole("button", { name: "Load the list of people again" }));
    await screen.findByRole("heading", { name: "Meera Iyer" });
    expect(nameInput().value).toBe("");
    expect(addPerson).toHaveBeenCalledTimes(1);
  });

  it("keeps the text when the added person is not in the reloaded list", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(addPerson).mockResolvedValue(officerAdded());
    const { user } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());

    expect(await screen.findByText(/is not in the reloaded list/)).toBeTruthy();
    expect(nameInput().value).toBe("Meera Iyer");
  });

  it("shows a refused name next to the field and keeps the text", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(addPerson).mockRejectedValue(
      Object.assign(new Error("Name: must be at most 255 characters"), {
        status: 422,
        fieldErrors: { name: "must be at most 255 characters" },
      }),
    );
    const { user, props } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toBe("Name: must be at most 255 characters");
    expect(nameInput().value).toBe("Meera Iyer");
    expect(nameInput().getAttribute("aria-invalid")).toBe("true");
    expect(props.onRefresh).not.toHaveBeenCalled();
    expect(getPeople).toHaveBeenCalledTimes(1);
  });

  it.each([
    [400, "This case is approved and can no longer be changed.", true],
    [404, "Case not found", false],
  ])("shows a %i, keeps the text and reloads", async (status, message, reloadsCase) => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(addPerson).mockRejectedValue(failure(status, message));
    const { user, props } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());

    expect(await screen.findByText(`Not added: ${message}`)).toBeTruthy();
    expect(nameInput().value).toBe("Meera Iyer");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(props.onRefresh).toHaveBeenCalledTimes(reloadsCase ? 1 : 0);
  });

  it("says when the outcome is unknown and adds again only after the officer has checked", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    vi.mocked(addPerson).mockRejectedValueOnce(failure(null, "Network Error")).mockResolvedValueOnce(officerAdded());
    const { user } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());

    const alert = await screen.findByText(/it is not known whether the person was added/);
    expect(alert.textContent).toContain("Nothing was resubmitted.");
    expect(nameInput().value).toBe("Meera Iyer");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(addButton().disabled).toBe(true);
    // Submitting the form (Enter) does not send it either
    fireEvent.submit(addButton().closest("form"));
    await act(async () => {});
    expect(addPerson).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "I have checked the list" }));
    expect(addButton().disabled).toBe(false);
    expect(addPerson).toHaveBeenCalledTimes(1);
    await user.click(addButton());
    expect(addPerson).toHaveBeenCalledTimes(2);
  });

  it("sends one request however often it is submitted", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    const pending = deferred();
    vi.mocked(addPerson).mockReturnValue(pending.promise);
    const { user } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");

    await user.click(addButton());
    fireEvent.submit(nameInput().closest("form"));
    fireEvent.click(addButton());
    expect(addButton().textContent).toBe("Adding…");
    expect(nameInput().readOnly).toBe(true);
    await act(async () => pending.resolve(officerAdded()));
    expect(addPerson).toHaveBeenCalledTimes(1);
  });

  it("refuses names the backend would refuse, without sending them", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    const { user } = await readyPanel();

    expect(addButton().disabled).toBe(true);
    await user.type(nameInput(), "   ");
    expect(addButton().disabled).toBe(true);

    fireEvent.change(nameInput(), { target: { value: "x".repeat(256) } });
    expect(screen.getByText("The name must be at most 255 characters.")).toBeTruthy();
    expect(addButton().disabled).toBe(true);

    fireEvent.change(nameInput(), { target: { value: "Meera\u0007Iyer" } });
    expect(screen.getByText("The name must not contain control characters.")).toBeTruthy();
    fireEvent.submit(nameInput().closest("form"));
    await act(async () => {});
    expect(addPerson).not.toHaveBeenCalled();
  });

  it("counts characters as the backend does", () => {
    expect(nameProblem("  ")).toBe("Enter a name.");
    expect(nameProblem("x".repeat(255))).toBeNull();
    expect(nameProblem(` ${"x".repeat(255)} `)).toBeNull();
    // 255 characters outside the Basic Multilingual Plane: 510 UTF-16 units
    expect(nameProblem("😀".repeat(255))).toBeNull();
    expect(nameProblem("😀".repeat(256))).toMatch(/at most 255/);
    expect(nameProblem("आशा वर्मा")).toBeNull();
  });

  it("keeps typed text when the list is reloaded", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([], "t1"));
    const { user, rerenderWith } = await readyPanel();
    await user.type(nameInput(), "Meera");

    vi.mocked(getPeople).mockResolvedValue(listing([person({ is_stale: true })], "t2"));
    rerenderWith({ transcript: version(2), entities: extraction({ is_stale: true }) });
    await screen.findByRole("heading", { name: "Asha Verma" });

    expect(nameInput().value).toBe("Meera");
    await user.type(nameInput(), " Iyer");
    expect(nameInput().value).toBe("Meera Iyer");
  });

  it("reports typed text as unsaved, and blank text as not", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    const onEditingChange = vi.fn();
    const { user } = await readyPanel({ onEditingChange });
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    await user.type(nameInput(), "  ");
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    await user.type(nameInput(), "M");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.clear(nameInput());
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
  });

  it("lets a name typed before approval be discarded, never added", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    const onEditingChange = vi.fn();
    const { user, rerenderWith } = await readyPanel({ onEditingChange });
    await user.type(nameInput(), "Meera Iyer");

    rerenderWith({ caseIsFinal: true });
    expect(screen.getByText("This case is approved. The name below was not added.")).toBeTruthy();
    expect(nameInput().readOnly).toBe(true);
    expect(screen.queryByRole("button", { name: "Add person" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Discard this name" }));
    expect(screen.queryByLabelText("Name of the person")).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    expect(addPerson).not.toHaveBeenCalled();
  });

  it("ignores an answer that arrives after the panel is gone", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([]));
    const pending = deferred();
    vi.mocked(addPerson).mockReturnValue(pending.promise);
    const { user, unmount } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());

    unmount();
    await act(async () => pending.resolve(officerAdded()));
    expect(getPeople).toHaveBeenCalledTimes(1);
  });
});

// ============== Unit 3: roles and renaming ==============

const roleBox = (personName, label) => screen.getByRole("checkbox", { name: `${label} (${personName})` });
const roleGroup = (personName) => screen.getByRole("group", { name: `Assign or remove roles for ${personName}` });
const isDisabled = (element) => element.matches(":disabled");
const confirmed = {
  confirmed_against_transcript_id: "t1",
  confirmed_at: STAMP,
  confirmed_by_label: "SI Sharma",
  confirmed_by_identity_assurance: "UNAUTHENTICATED",
  is_confirmation_current: true,
};

async function panelWith(people, overrides = {}) {
  const view = renderPanel(overrides);
  await screen.findByRole("list", { name: "People of this case" });
  return view;
}

describe("role checkboxes", () => {
  it("shows six labelled checkboxes per person, in the backend's order, checked as stored", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ roles: ["WITNESS", "COMPLAINANT"] })]));
    await panelWith();

    const boxes = within(roleGroup("Asha Verma")).getAllByRole("checkbox");
    expect(boxes.map((box) => box.closest("label").textContent)).toEqual([
      "Complainant (Asha Verma)", "Victim (Asha Verma)", "Accused (Asha Verma)",
      "Suspect (Asha Verma)", "Witness (Asha Verma)", "Other (Asha Verma)",
    ]);
    expect(boxes.map((box) => box.checked)).toEqual([true, false, false, false, true, false]);
    expect(roleGroup("Asha Verma").textContent).toContain(
      "A role does not confirm the person or verify their identity.",
    );
  });

  it("assigns a checked role with exact arguments and shows the server's list afterwards", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person()]))
      .mockResolvedValueOnce(listing([person({ roles: ["WITNESS"] })]));
    vi.mocked(assignPersonRole).mockResolvedValue(person({ roles: ["WITNESS"] }));
    const { user } = await panelWith();

    await user.click(roleBox("Asha Verma", "Witness"));

    expect(vi.mocked(assignPersonRole).mock.calls).toEqual([[CASE_ID, "p1", "WITNESS"]]);
    expect(await screen.findByText("Witness assigned. This does not confirm the person.")).toBeTruthy();
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(roleBox("Asha Verma", "Witness").checked).toBe(true);
    expect(removePersonRole).not.toHaveBeenCalled();
  });

  it("removes an unchecked role with exact arguments", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([officerAdded({ roles: ["VICTIM", "OTHER"] })]))
      .mockResolvedValueOnce(listing([officerAdded({ roles: ["OTHER"] })]));
    vi.mocked(removePersonRole).mockResolvedValue(officerAdded({ roles: ["OTHER"] }));
    const { user } = await panelWith();

    await user.click(roleBox("Meera Iyer", "Victim"));

    expect(vi.mocked(removePersonRole).mock.calls).toEqual([[CASE_ID, "p2", "VICTIM"]]);
    expect(await screen.findByText("Victim removed. This does not confirm the person.")).toBeTruthy();
    expect(roleBox("Meera Iyer", "Victim").checked).toBe(false);
    expect(roleBox("Meera Iyer", "Other").checked).toBe(true);
    expect(getPeople).toHaveBeenCalledTimes(2);
  });

  it("does not show a change before the server confirms it, and sends one request per change", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person(), officerAdded()]));
    const pending = deferred();
    vi.mocked(assignPersonRole).mockReturnValue(pending.promise);
    const { user } = await panelWith();

    const box = roleBox("Asha Verma", "Victim");
    await user.click(box);
    // Rapid repeats, including on another role of the same person
    fireEvent.click(roleBox("Asha Verma", "Victim"));
    fireEvent.click(roleBox("Asha Verma", "Accused"));
    await user.keyboard(" ");

    expect(roleBox("Asha Verma", "Victim").checked).toBe(false);
    expect(isDisabled(roleBox("Asha Verma", "Victim"))).toBe(true);
    expect(isDisabled(roleBox("Asha Verma", "Other"))).toBe(true);
    expect(within(roleGroup("Asha Verma")).getByRole("status").textContent).toBe("Saving the role Victim…");
    // Another person's roles are not held up
    expect(isDisabled(roleBox("Meera Iyer", "Victim"))).toBe(false);

    await act(async () => pending.resolve(person({ roles: ["VICTIM"] })));
    expect(assignPersonRole).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(isDisabled(roleBox("Asha Verma", "Victim"))).toBe(false));
  });

  it("can change the roles of a stale extracted person", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ is_stale: true })], "t2"));
    vi.mocked(assignPersonRole).mockResolvedValue(person({ is_stale: true, roles: ["SUSPECT"] }));
    const { user } = await panelWith([], { transcript: version(2), entities: extraction({ is_stale: true }) });

    expect(isDisabled(roleBox("Asha Verma", "Suspect"))).toBe(false);
    await user.click(roleBox("Asha Verma", "Suspect"));
    expect(vi.mocked(assignPersonRole).mock.calls).toEqual([[CASE_ID, "p1", "SUSPECT"]]);
  });

  it("does not change or claim anything about confirmation", async () => {
    const unconfirmed = person();
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([unconfirmed]))
      .mockResolvedValueOnce(listing([{ ...unconfirmed, roles: ["COMPLAINANT"] }]));
    vi.mocked(assignPersonRole).mockResolvedValue({ ...unconfirmed, roles: ["COMPLAINANT"] });
    const { user } = await panelWith();

    await user.click(roleBox("Asha Verma", "Complainant"));
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));

    const row = rowOf("Asha Verma");
    expect(row.textContent).toContain("Not confirmed by an officer.");
    expect(row.textContent).not.toMatch(/Confirmed against/);
    expect(confirmPerson).not.toHaveBeenCalled();
  });

  it.each([
    [409, "The person already has the role WITNESS. Nothing was changed."],
    [404, "Person not found for this case"],
  ])("shows a %i with the server's message and reloads the list", async (status, message) => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(assignPersonRole).mockRejectedValue(failure(status, message));
    const { user, props } = await panelWith();
    await user.click(roleBox("Asha Verma", "Witness"));

    const alert = await screen.findByText(`Not changed: ${message}`);
    expect(alert.getAttribute("role")).toBe("alert");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(props.onRefresh).not.toHaveBeenCalled();
  });

  it("reloads the case and the list for a 400", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ roles: ["WITNESS"] })]));
    vi.mocked(removePersonRole).mockRejectedValue(failure(400, "This case is approved and can no longer be changed."));
    const { user, props } = await panelWith();
    await user.click(roleBox("Asha Verma", "Witness"));

    expect(await screen.findByText("Not changed: This case is approved and can no longer be changed.")).toBeTruthy();
    expect(props.onRefresh).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
  });

  it("shows a refused role value", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(assignPersonRole).mockRejectedValue(
      Object.assign(new Error("Role: Input should be ..."), { status: 422, fieldErrors: { role: "Input should be ..." } }),
    );
    const { user } = await panelWith();
    await user.click(roleBox("Asha Verma", "Other"));
    expect(await screen.findByText("Not changed. Role: Input should be ...")).toBeTruthy();
  });

  it("says when the outcome is unknown, reloads, and never sends it again", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(assignPersonRole).mockRejectedValue(failure(null, "Network Error"));
    const { user } = await panelWith();
    await user.click(roleBox("Asha Verma", "Victim"));

    const alert = await screen.findByText(/it is not known whether the role Victim was assigned/);
    expect(alert.textContent).toContain("Nothing was resubmitted.");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(assignPersonRole).toHaveBeenCalledTimes(1);
    // The box shows what the reloaded list says
    expect(roleBox("Asha Verma", "Victim").checked).toBe(false);
  });

  it("pauses role changes while the list could not be loaded, keeping the last list", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person({ roles: ["WITNESS"] })]))
      .mockRejectedValueOnce(failure(null, "Network Error"));
    const { rerenderWith } = await panelWith();
    rerenderWith({ entities: extraction({ updated_at: "2026-11-18T11:00:00Z" }) });

    expect(
      await screen.findByText("Role changes are paused until the list of people has been loaded again."),
    ).toBeTruthy();
    expect(roleBox("Asha Verma", "Witness").checked).toBe(true);
    expect(isDisabled(roleBox("Asha Verma", "Witness"))).toBe(true);
    fireEvent.click(roleBox("Asha Verma", "Witness"));
    expect(removePersonRole).not.toHaveBeenCalled();
  });

  it("ignores an answer that arrives after the panel is gone", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    const pending = deferred();
    vi.mocked(assignPersonRole).mockReturnValue(pending.promise);
    const { user, unmount } = await panelWith();
    await user.click(roleBox("Asha Verma", "Witness"));
    unmount();
    await act(async () => pending.resolve(person({ roles: ["WITNESS"] })));
    expect(getPeople).toHaveBeenCalledTimes(1);
  });

  it("offers no role controls in a final case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ roles: ["WITNESS"] })]));
    await panelWith([], { caseIsFinal: true });
    expect(screen.queryAllByRole("checkbox")).toHaveLength(0);
    expect(screen.queryByRole("group")).toBeNull();
    // Still listed, read-only
    expect(within(screen.getByRole("list", { name: "Roles of Asha Verma" })).getByText("Witness")).toBeTruthy();
  });

  it("gives a newly added person no role", async () => {
    vi.mocked(getPeople).mockResolvedValueOnce(listing([])).mockResolvedValueOnce(listing([officerAdded()]));
    vi.mocked(addPerson).mockResolvedValue(officerAdded());
    const { user } = await readyPanel();
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());
    await screen.findByRole("heading", { name: "Meera Iyer" });
    expect(within(roleGroup("Meera Iyer")).getAllByRole("checkbox").every((box) => !box.checked)).toBe(true);
    expect(assignPersonRole).not.toHaveBeenCalled();
  });
});

describe("renaming", () => {
  const renameInput = (name = "Meera Iyer") => screen.getByLabelText(`New name for ${name}`);
  const saveName = () => screen.getByRole("button", { name: /^(Save name|Saving…)$/ });

  async function openRename(user, name = "Meera Iyer") {
    await user.click(screen.getByRole("button", { name: `Rename ${name}` }));
    return renameInput(name);
  }

  async function replaceName(user, text, name = "Meera Iyer") {
    const input = renameInput(name);
    await user.clear(input);
    await user.type(input, text);
  }

  it("is offered only for officer-added people", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person(), person({ id: "p4", name: "Old", is_stale: true }), officerAdded()]));
    await panelWith();
    expect(screen.getAllByRole("button", { name: /^Rename / }).map((b) => b.textContent)).toEqual([
      "Rename Meera Iyer",
    ]);
    expect(within(rowOf("Asha Verma")).getByText(/The name of an AI-extracted person cannot be changed/)).toBeTruthy();
    expect(within(rowOf("Old")).getByText(/cannot be changed/)).toBeTruthy();
    expect(screen.queryByLabelText("New name for Asha Verma")).toBeNull();
  });

  it("warns before renaming a confirmed person", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded(confirmed)]));
    const { user } = await panelWith();
    await openRename(user);
    expect(screen.getByRole("note").textContent).toBe("Renaming this person will remove their existing confirmation.");
    expect(screen.getByText("Changing the name removes any confirmation of this person. Roles are kept.")).toBeTruthy();
  });

  it("does not show the confirmation warning for an unconfirmed person, but still explains", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const { user } = await panelWith();
    await openRename(user);
    expect(screen.queryByText("Renaming this person will remove their existing confirmation.")).toBeNull();
    expect(screen.getByText(/Changing the name removes any confirmation/)).toBeTruthy();
  });

  it("sends the person and trimmed name, then closes only once the reloaded list shows it", async () => {
    const reloaded = deferred();
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([officerAdded({ roles: ["WITNESS"], ...confirmed })]))
      .mockReturnValueOnce(reloaded.promise);
    vi.mocked(renamePerson).mockResolvedValue(officerAdded({ name: "Meera R. Iyer", roles: ["WITNESS"] }));
    const onEditingChange = vi.fn();
    const { user } = await panelWith([], { onEditingChange });

    await openRename(user);
    await replaceName(user, "  Meera R. Iyer ");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(saveName());

    expect(vi.mocked(renamePerson).mock.calls).toEqual([[CASE_ID, "p2", "Meera R. Iyer"]]);
    // Stored, but not yet in a reloaded list: the text stays
    expect(renameInput().value).toBe("  Meera R. Iyer ");
    expect(renameInput().readOnly).toBe(true);
    expect(saveName().disabled).toBe(true);

    await act(async () =>
      reloaded.resolve(listing([officerAdded({ name: "Meera R. Iyer", roles: ["WITNESS"] })])),
    );

    expect(screen.queryByLabelText(/New name for/)).toBeNull();
    expect(screen.getByRole("heading", { name: "Meera R. Iyer" })).toBeTruthy();
    expect(
      screen.getByText("Name changed. Any earlier confirmation of this person was removed; roles were not changed."),
    ).toBeTruthy();
    expect(rowOf("Meera R. Iyer").textContent).toContain("Not confirmed by an officer.");
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    for (const request of [assignPersonRole, removePersonRole, confirmPerson, deletePerson]) {
      expect(request).not.toHaveBeenCalled();
    }
  });

  it("sends nothing for an unchanged name, and nothing on Enter", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const onEditingChange = vi.fn();
    const { user } = await panelWith([], { onEditingChange });
    await openRename(user);

    expect(saveName().disabled).toBe(true);
    expect(screen.getByText("The name is unchanged. Nothing will be sent.")).toBeTruthy();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);

    await replaceName(user, "  Meera Iyer  ");
    expect(saveName().disabled).toBe(true);
    expect(onEditingChange).toHaveBeenLastCalledWith(false);

    await replaceName(user, "Meera Rao");
    await user.type(renameInput(), "{Enter}");
    fireEvent.blur(renameInput());
    await act(async () => {});
    expect(renamePerson).not.toHaveBeenCalled();
  });

  it("refuses an invalid name without sending it", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const { user } = await panelWith();
    await openRename(user);
    await user.clear(renameInput());
    expect(saveName().disabled).toBe(true);
    fireEvent.change(renameInput(), { target: { value: "x".repeat(256) } });
    expect(screen.getByText("The name must be at most 255 characters.")).toBeTruthy();
    expect(saveName().disabled).toBe(true);
  });

  it.each([
    [409, "The name of an extracted person is the name the extraction found and cannot be changed. Add the person under the correct name instead. Nothing was changed.", "Not renamed: "],
    [404, "Person not found for this case", "Not renamed: "],
  ])("keeps the typed name after a %i and reloads the list", async (status, message, prefix) => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(renamePerson).mockRejectedValue(failure(status, message));
    const { user, props } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");
    await user.click(saveName());

    expect((await screen.findByText(`${prefix}${message}`)).getAttribute("role")).toBe("alert");
    expect(renameInput().value).toBe("Meera Rao");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(props.onRefresh).not.toHaveBeenCalled();
  });

  it("keeps the typed name after a 400 and reloads the case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(renamePerson).mockRejectedValue(failure(400, "This case is approved and can no longer be changed."));
    const { user, props } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");
    await user.click(saveName());
    expect(await screen.findByText(/Not renamed: This case is approved/)).toBeTruthy();
    expect(renameInput().value).toBe("Meera Rao");
    expect(props.onRefresh).toHaveBeenCalledTimes(1);
  });

  it("shows a refused name next to the field and keeps it", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(renamePerson).mockRejectedValue(
      Object.assign(new Error("Name: must not contain control characters"), {
        status: 422, fieldErrors: { name: "must not contain control characters" },
      }),
    );
    const { user } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");
    await user.click(saveName());

    expect((await screen.findByRole("alert")).textContent).toBe("Name: must not contain control characters");
    expect(renameInput().value).toBe("Meera Rao");
    expect(renameInput().getAttribute("aria-invalid")).toBe("true");
    expect(getPeople).toHaveBeenCalledTimes(1);
  });

  it("keeps the typed name when the outcome is unknown, reloads, and never sends it again", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(renamePerson).mockRejectedValue(failure(null, "Network Error"));
    const { user } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");
    await user.click(saveName());

    const alert = await screen.findByText(/it is not known whether the name was changed/);
    expect(alert.textContent).toContain("Nothing was resubmitted.");
    expect(renameInput().value).toBe("Meera Rao");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(renamePerson).toHaveBeenCalledTimes(1);
  });

  it("sends one request however often Save is pressed", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const pending = deferred();
    vi.mocked(renamePerson).mockReturnValue(pending.promise);
    const { user } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");
    await user.click(saveName());
    fireEvent.click(saveName());
    fireEvent.click(saveName());
    expect(saveName().textContent).toBe("Saving…");
    await act(async () => pending.resolve(officerAdded({ name: "Meera Rao" })));
    expect(renamePerson).toHaveBeenCalledTimes(1);
  });

  it("keeps the typed name when the list is reloaded", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()], "t1"));
    const { user, rerenderWith } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");

    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded({ roles: ["WITNESS"] })], "t2"));
    rerenderWith({ transcript: version(2), entities: extraction({ is_stale: true }) });
    await waitFor(() => expect(roleBox("Meera Iyer", "Witness").checked).toBe(true));
    expect(renameInput().value).toBe("Meera Rao");
  });

  it("keeps the text, and explains, when the person is no longer listed", async () => {
    vi.mocked(getPeople).mockResolvedValueOnce(listing([officerAdded()])).mockResolvedValue(listing([person()]));
    const onEditingChange = vi.fn();
    const { user, rerenderWith } = await panelWith([], { onEditingChange });
    await openRename(user);
    await replaceName(user, "Meera Rao");

    rerenderWith({ entities: extraction({ updated_at: "2026-11-18T11:00:00Z" }) });

    const alert = await screen.findByText(/A person you were renaming \(“Meera Iyer”\) is no longer in the list/);
    expect(alert.closest("[role=alert]")).toBeTruthy();
    expect(screen.getByLabelText("Unsaved name for “Meera Iyer”").value).toBe("Meera Rao");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);

    await user.click(screen.getByRole("button", { name: "Discard this text" }));
    expect(screen.queryByText(/is no longer in the list/)).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    expect(renamePerson).not.toHaveBeenCalled();
  });

  it("keeps the text when the reloaded list shows another name than the one saved", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([officerAdded()]))
      .mockResolvedValueOnce(listing([officerAdded({ name: "Someone Else" })]));
    vi.mocked(renamePerson).mockResolvedValue(officerAdded({ name: "Meera Rao" }));
    const { user } = await panelWith();
    await openRename(user);
    await replaceName(user, "Meera Rao");
    await user.click(saveName());

    expect(await screen.findByText(/The list shows the name “Someone Else”, not the one you saved/)).toBeTruthy();
    expect(renameInput("Someone Else").value).toBe("Meera Rao");
    expect(renamePerson).toHaveBeenCalledTimes(1);
  });

  it("prevents saving once the case is final, and lets the text be discarded", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const onEditingChange = vi.fn();
    const { user, rerenderWith } = await panelWith([], { onEditingChange });
    await openRename(user);
    await replaceName(user, "Meera Rao");

    rerenderWith({ caseIsFinal: true });
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));

    expect(screen.getByText("This case is approved. The name was not changed.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save name" })).toBeNull();
    expect(renameInput().readOnly).toBe(true);
    expect(onEditingChange).toHaveBeenLastCalledWith(true);

    await user.click(screen.getByRole("button", { name: "Discard this name" }));
    expect(screen.queryByLabelText(/New name for/)).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    expect(renamePerson).not.toHaveBeenCalled();
  });

  it("reports a changed name as unsaved until it is cancelled", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const onEditingChange = vi.fn();
    const { user } = await panelWith([], { onEditingChange });
    await openRename(user);
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    await user.type(renameInput(), "x");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText(/New name for/)).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
  });

  it("uses the Hindi font for the rename field in a Hindi case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded({ name: "मीरा" })]));
    const { user } = await panelWith([], { language: "hi" });
    await user.click(screen.getByRole("button", { name: "Rename मीरा" }));
    expect(screen.getByLabelText("New name for मीरा").className).toContain("font-hindi");
  });
});

describe("nothing confirmed or removed as a side effect", () => {
  it("sends no confirmation or deletion request after a role change and opening a rename", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person(confirmed), officerAdded()]));
    vi.mocked(assignPersonRole).mockResolvedValue(person());
    const { user } = await panelWith();
    await user.click(roleBox("Asha Verma", "Victim"));
    await user.click(screen.getByRole("button", { name: "Rename Meera Iyer" }));

    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    // Offered, but nothing happens until the officer uses them
    expect(screen.getAllByRole("button", { name: /^Remove person/ })).toHaveLength(2);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(screen.queryByRole("button", { name: /verify/i })).toBeNull();
    for (const request of NEVER_SENT) expect(request).not.toHaveBeenCalled();
  });
});

// ============== Unit 4: confirmation and removal ==============

const confirmButton = (name) => screen.getByRole("button", { name: `Confirm ${name}` });
const labelInput = () => screen.getByLabelText("Your name or label (not verified)");
const submitConfirm = () => screen.getByRole("button", { name: /^(Confirm|Re-confirm) against|^Saving…$/ });
const removeButton = (name) => screen.getByRole("button", { name: `Remove person (${name})` });
const confirmedNow = (transcriptId = "t1", overrides = {}) => ({
  confirmed_against_transcript_id: transcriptId,
  confirmed_at: STAMP,
  confirmed_by_label: null,
  confirmed_by_identity_assurance: "UNAUTHENTICATED",
  is_confirmation_current: true,
  ...overrides,
});
// The click handler itself, as React holds it: used only to show that the
// handler checks again even when the button would not let it run
const reactOnClick = (element) =>
  element[Object.keys(element).find((key) => key.startsWith("__reactProps"))].onClick;

describe("confirmation availability", () => {
  it("offers confirming an unconfirmed person, and nothing for a current confirmation", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person(), officerAdded(confirmedNow())]));
    await panelWith();
    expect(confirmButton("Asha Verma").disabled).toBe(false);
    expect(screen.queryByRole("button", { name: /Confirm Meera Iyer|Re-confirm Meera Iyer/ })).toBeNull();
    expect(rowOf("Meera Iyer").textContent).toContain("Confirmed against the current transcript version");
  });

  it.each([
    ["no transcript", { transcript: null, entities: null }, null, "There is no transcript to confirm against."],
    ["a version mismatch", {}, "t2",
      "The transcript changed since the list of people was loaded. Reload the case and check the transcript shown above before confirming."],
  ])("is not possible with %s, and says why", async (_name, overrides, listVersion, reason) => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()], listVersion));
    await panelWith([], overrides);
    const button = confirmButton("Meera Iyer");
    expect(button.disabled).toBe(true);
    expect(screen.getByText(reason).id).toBe(button.getAttribute("aria-describedby"));
  });

  it("is not offered in a final case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person(), officerAdded()]));
    await panelWith([], { caseIsFinal: true });
    expect(screen.queryByRole("button", { name: /Confirm|Re-confirm/ })).toBeNull();
    expect(screen.queryByLabelText("Your name or label (not verified)")).toBeNull();
  });

  it("decides in the documented order", () => {
    const ready = { caseIsFinal: false, transcript: version(1), listReady: true, mismatch: false };
    expect(confirmBlockedReason(ready)).toBeNull();
    expect(confirmBlockedReason({ ...ready, caseIsFinal: true })).toMatch(/approved/);
    expect(confirmBlockedReason({ ...ready, listReady: false })).toMatch(/Wait until/);
    expect(confirmBlockedReason({ ...ready, mismatch: true, listReady: false })).toMatch(/transcript changed/);
  });
});

describe("confirming", () => {
  it("states the attestation for the version shown, with an empty, unverified label", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()], "t3"));
    const { user } = await panelWith([], { transcript: version(3) });
    await user.click(confirmButton("Meera Iyer"));

    expect(
      screen.getByText(
        "I have checked this person against transcript version 3 (the version shown above). This records " +
          "your statement; it does not verify identity and is not a legal determination.",
      ),
    ).toBeTruthy();
    expect(labelInput().value).toBe("");
    expect(submitConfirm().textContent).toBe("Confirm against version 3");
    expect(confirmPerson).not.toHaveBeenCalled();
    expect(attestationText({ id: "x" })).toContain("against the current transcript version (the version shown above)");
  });

  it("sends only the trimmed label, or none, and nothing else", async () => {
    // The server records each confirmation; the reloaded lists show it
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person(), officerAdded()]))
      .mockResolvedValueOnce(listing([person(confirmedNow()), officerAdded()]))
      .mockResolvedValue(listing([person(confirmedNow()), officerAdded(confirmedNow())]));
    vi.mocked(confirmPerson).mockResolvedValue(person(confirmedNow()));
    const { user } = await panelWith();

    await user.click(confirmButton("Asha Verma"));
    await user.type(labelInput(), "  SI Sharma ");
    await user.click(submitConfirm());
    await waitFor(() => expect(confirmPerson).toHaveBeenCalledTimes(1));
    await screen.findByText(/Confirmation recorded against transcript version 1/);

    await user.click(confirmButton("Meera Iyer"));
    await user.click(submitConfirm());
    await waitFor(() => expect(confirmPerson).toHaveBeenCalledTimes(2));

    expect(vi.mocked(confirmPerson).mock.calls).toEqual([
      [CASE_ID, "p1", "SI Sharma"],
      [CASE_ID, "p2", null],
    ]);
  });

  it("is shown as recorded only once the reloaded list has it, with roles unchanged", async () => {
    const reloaded = deferred();
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person({ roles: ["WITNESS"] })]))
      .mockReturnValueOnce(reloaded.promise);
    vi.mocked(confirmPerson).mockResolvedValue(person({ roles: ["WITNESS"], ...confirmedNow("t1", { confirmed_by_label: "SI Sharma" }) }));
    const onEditingChange = vi.fn();
    const { user } = await panelWith([], { onEditingChange });

    await user.click(confirmButton("Asha Verma"));
    await user.type(labelInput(), "SI Sharma");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(submitConfirm());

    // Stored, but not yet in a reloaded list
    expect(rowOf("Asha Verma").textContent).toContain("Not confirmed by an officer.");
    expect(labelInput().value).toBe("SI Sharma");
    expect(labelInput().readOnly).toBe(true);
    expect(screen.getByText("Waiting for the list of people to show the confirmation…")).toBeTruthy();

    await act(async () =>
      reloaded.resolve(listing([person({ roles: ["WITNESS"], ...confirmedNow("t1", { confirmed_by_label: "SI Sharma" }) })])),
    );

    expect(screen.queryByLabelText("Your name or label (not verified)")).toBeNull();
    const row = rowOf("Asha Verma");
    expect(row.textContent).toContain("Confirmation recorded against transcript version 1. It records your statement; it does not verify identity.");
    expect(row.textContent).toContain("Confirmed against the current transcript version (version 1).");
    expect(row.textContent).toContain("Label: SI Sharma (as typed — identity not verified)");
    expect(roleBox("Asha Verma", "Witness").checked).toBe(true);
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    for (const request of [assignPersonRole, removePersonRole, renamePerson, deletePerson]) {
      expect(request).not.toHaveBeenCalled();
    }
  });

  it("keeps the label when the reloaded list does not show the confirmation", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(confirmPerson).mockResolvedValue(person(confirmedNow()));
    const { user } = await panelWith();
    await user.click(confirmButton("Asha Verma"));
    await user.type(labelInput(), "SI Sharma");
    await user.click(submitConfirm());

    expect(await screen.findByText(/The reloaded list does not show this confirmation/)).toBeTruthy();
    expect(labelInput().value).toBe("SI Sharma");
    expect(submitConfirm().disabled).toBe(true);
    expect(screen.getByRole("button", { name: "I have checked the list" })).toBeTruthy();
    expect(confirmPerson).toHaveBeenCalledTimes(1);
  });

  it("offers explicit re-confirmation of an outdated confirmation, explaining that it replaces it", async () => {
    vi.mocked(getPeople).mockResolvedValue(
      listing([officerAdded(confirmedNow("t1", { is_confirmation_current: false }))], "t2"),
    );
    vi.mocked(confirmPerson).mockResolvedValue(officerAdded(confirmedNow("t2")));
    const { user } = await panelWith([], { transcript: version(2) });

    await user.click(screen.getByRole("button", { name: "Re-confirm Meera Iyer against the current transcript" }));
    expect(
      screen.getByText(
        "This person was confirmed against an earlier transcript version. Re-confirming replaces that " +
          "earlier confirmation record with one against transcript version 2.",
      ),
    ).toBeTruthy();
    expect(submitConfirm().textContent).toBe("Re-confirm against version 2");
    await user.click(submitConfirm());
    expect(vi.mocked(confirmPerson).mock.calls).toEqual([[CASE_ID, "p2", null]]);
  });

  it("can confirm a stale extracted person without calling the extraction current", async () => {
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person({ is_stale: true })], "t2"))
      .mockResolvedValueOnce(listing([person({ is_stale: true, ...confirmedNow("t2") })], "t2"));
    vi.mocked(confirmPerson).mockResolvedValue(person({ is_stale: true, ...confirmedNow("t2") }));
    const { user } = await panelWith([], { transcript: version(2), entities: extraction({ is_stale: true }) });

    await user.click(confirmButton("Asha Verma"));
    expect(screen.getByText(/it does not make the extraction current/)).toBeTruthy();
    await user.click(submitConfirm());

    await screen.findByText(/Confirmation recorded against transcript version 2/);
    const text = rowOf("Asha Verma").textContent;
    expect(text).toContain("AI-extracted from an earlier transcript version — not the current version.");
    expect(text).toContain("Confirmed against the current transcript version (version 2).");
  });

  it("checks the versions again when the confirm handler runs", async () => {
    vi.mocked(getPeople).mockResolvedValueOnce(listing([officerAdded()])).mockReturnValue(new Promise(() => {}));
    const { user, rerenderWith } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    const button = submitConfirm();

    // The page now shows another version; the list for it has not arrived
    rerenderWith({ transcript: version(2) });
    expect(submitConfirm().disabled).toBe(true);
    await act(async () => reactOnClick(button)());

    expect(screen.getByText(/Wait until the list of people has been loaded/, { selector: "[role=alert]" })).toBeTruthy();
    expect(confirmPerson).not.toHaveBeenCalled();
  });

  it("refuses an invalid label without sending it, and nothing is sent on Enter", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const { user } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    fireEvent.change(labelInput(), { target: { value: "x".repeat(256) } });
    expect(screen.getByText("The label must be at most 255 characters.")).toBeTruthy();
    expect(submitConfirm().disabled).toBe(true);
    fireEvent.change(labelInput(), { target: { value: "SI Sharma" } });
    await user.type(labelInput(), "{Enter}");
    await act(async () => {});
    expect(confirmPerson).not.toHaveBeenCalled();
    expect(labelProblem("   ")).toBeNull();
    expect(labelProblem("a\u0007b")).toMatch(/control characters/);
  });

  it.each([
    [404, "Transcript not found for this case", false],
    [400, "This case is approved and can no longer be changed.", true],
  ])("keeps the label after a %i and reloads", async (status, message, reloadsCase) => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(confirmPerson).mockRejectedValue(failure(status, message));
    const { user, props } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    await user.type(labelInput(), "SI Sharma");
    await user.click(submitConfirm());

    expect((await screen.findByText(`Not confirmed: ${message}`)).getAttribute("role")).toBe("alert");
    expect(labelInput().value).toBe("SI Sharma");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(props.onRefresh).toHaveBeenCalledTimes(reloadsCase ? 1 : 0);
  });

  it("after a 409, reloads the case and requires the transcript to be checked before trying again", async () => {
    const message = "The transcript was changed while this request was being stored. Nothing was changed. Reload the case and try again.";
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(confirmPerson).mockRejectedValueOnce(failure(409, message)).mockResolvedValueOnce(officerAdded(confirmedNow()));
    const { user, props } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    await user.type(labelInput(), "SI Sharma");
    await user.click(submitConfirm());

    const alert = await screen.findByText(/The transcript may have changed\. Check the transcript shown above/);
    expect(alert.textContent).toContain(message);
    expect(labelInput().value).toBe("SI Sharma");
    expect(props.onRefresh).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(submitConfirm().disabled).toBe(true);

    await user.click(screen.getByRole("button", { name: "I have checked the transcript shown above" }));
    expect(submitConfirm().disabled).toBe(false);
    expect(confirmPerson).toHaveBeenCalledTimes(1);
    await user.click(submitConfirm());
    expect(confirmPerson).toHaveBeenCalledTimes(2);
  });

  it("shows a refused label next to the field and keeps it", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(confirmPerson).mockRejectedValue(
      Object.assign(new Error("Confirmed by label: must be at most 255 characters"), {
        status: 422, fieldErrors: { confirmed_by_label: "must be at most 255 characters" },
      }),
    );
    const { user } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    await user.type(labelInput(), "SI Sharma");
    await user.click(submitConfirm());

    expect((await screen.findByRole("alert")).textContent).toBe("Label: must be at most 255 characters");
    expect(labelInput().value).toBe("SI Sharma");
    expect(labelInput().getAttribute("aria-invalid")).toBe("true");
    expect(getPeople).toHaveBeenCalledTimes(1);
  });

  it("says when the outcome is unknown, keeps the label, and never sends it again", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    vi.mocked(confirmPerson).mockRejectedValue(failure(null, "Network Error"));
    const { user } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    await user.type(labelInput(), "SI Sharma");
    await user.click(submitConfirm());

    const alert = await screen.findByText(/it is not known whether the confirmation was stored/);
    expect(alert.textContent).toContain("Nothing was resubmitted.");
    expect(labelInput().value).toBe("SI Sharma");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(submitConfirm().disabled).toBe(true);
    await act(async () => {});
    expect(confirmPerson).toHaveBeenCalledTimes(1);
  });

  it("sends one request however often it is pressed", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const pending = deferred();
    vi.mocked(confirmPerson).mockReturnValue(pending.promise);
    const { user } = await panelWith();
    await user.click(confirmButton("Meera Iyer"));
    const button = submitConfirm();
    await user.click(button);
    await act(async () => {
      reactOnClick(button)();
      reactOnClick(button)();
    });
    expect(submitConfirm().textContent).toBe("Saving…");
    await act(async () => pending.resolve(officerAdded(confirmedNow())));
    expect(confirmPerson).toHaveBeenCalledTimes(1);
  });

  it("reports a typed label as unsaved, and an open form without one as not", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const onEditingChange = vi.fn();
    const { user } = await panelWith([], { onEditingChange });
    await user.click(confirmButton("Meera Iyer"));
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    await user.type(labelInput(), "S");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByLabelText("Your name or label (not verified)")).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
  });

  it("prevents confirming once the case is final, and lets the label be discarded", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const onEditingChange = vi.fn();
    const { user, rerenderWith } = await panelWith([], { onEditingChange });
    await user.click(confirmButton("Meera Iyer"));
    await user.type(labelInput(), "SI Sharma");

    rerenderWith({ caseIsFinal: true });
    expect(screen.getByText("This case is approved. Nothing was confirmed.")).toBeTruthy();
    expect(labelInput().readOnly).toBe(true);
    expect(screen.queryByRole("button", { name: /against version/ })).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(true);

    await user.click(screen.getByRole("button", { name: "Discard this label" }));
    expect(screen.queryByLabelText("Your name or label (not verified)")).toBeNull();
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
    expect(confirmPerson).not.toHaveBeenCalled();
  });

  it("is never sent by loading, importing, adding or reloading", async () => {
    vi.mocked(getPeople).mockResolvedValueOnce(listing([])).mockResolvedValue(listing([person(), officerAdded()]));
    vi.mocked(importExtractedPeople).mockResolvedValue(importResult());
    vi.mocked(addPerson).mockResolvedValue(officerAdded());
    const { user, rerenderWith } = await readyPanel();
    await user.click(importButton());
    await user.type(nameInput(), "Meera Iyer");
    await user.click(addButton());
    rerenderWith({ entities: extraction({ updated_at: "2026-11-18T12:00:00Z" }) });
    await waitFor(() => expect(getPeople.mock.calls.length).toBeGreaterThanOrEqual(4));
    expect(confirmPerson).not.toHaveBeenCalled();
    expect(deletePerson).not.toHaveBeenCalled();
  });
});

describe("removing a person", () => {
  it("is offered for both origins, and not in a final case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person(), officerAdded()]));
    const { rerenderWith } = await panelWith();
    expect(removeButton("Asha Verma")).toBeTruthy();
    expect(removeButton("Meera Iyer")).toBeTruthy();
    rerenderWith({ caseIsFinal: true });
    expect(screen.queryByRole("button", { name: /Remove person/ })).toBeNull();
  });

  it("asks first, naming the person, with Cancel focused and the extracted-person warning", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person({ roles: ["WITNESS"] })]));
    const { user } = await panelWith();
    await user.click(removeButton("Asha Verma"));

    const dialog = screen.getByRole("alertdialog", { name: "Remove Asha Verma?" });
    expect(dialog.textContent).toContain(
      "This permanently removes the person record of Asha Verma, all roles assigned to this person, and any confirmation record. This cannot be undone.",
    );
    expect(dialog.textContent).toContain(
      "Deleting this person may prevent them from being imported again from the same extraction.",
    );
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(deletePerson).not.toHaveBeenCalled();
  });

  it("does not show the extracted-person warning for an officer-added person", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded()]));
    const { user } = await panelWith();
    await user.click(removeButton("Meera Iyer"));
    expect(screen.getByRole("alertdialog").textContent).not.toMatch(/imported again/);
  });

  it("sends nothing on Cancel or Escape, and returns focus to the button", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    const { user } = await panelWith();

    await user.click(removeButton("Asha Verma"));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(removeButton("Asha Verma"));

    await user.click(removeButton("Asha Verma"));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(deletePerson).not.toHaveBeenCalled();
  });

  it("removes the row only once the reloaded list no longer has the person", async () => {
    const reloaded = deferred();
    vi.mocked(getPeople)
      .mockResolvedValueOnce(listing([person({ roles: ["WITNESS"] }), officerAdded({ roles: ["VICTIM"] })]))
      .mockReturnValueOnce(reloaded.promise);
    vi.mocked(deletePerson).mockResolvedValue({ success: true, message: "Person deleted successfully" });
    const { user } = await panelWith();

    await user.click(removeButton("Asha Verma"));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    expect(vi.mocked(deletePerson).mock.calls).toEqual([[CASE_ID, "p1"]]);
    // Not hidden before the server's list says so; nothing else can be removed meanwhile
    expect(screen.getByRole("heading", { name: "Asha Verma" })).toBeTruthy();
    expect(removeButton("Meera Iyer").disabled).toBe(true);
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "People and Roles" }));

    await act(async () => reloaded.resolve(listing([officerAdded({ roles: ["VICTIM"] })])));

    expect(screen.queryByRole("heading", { name: "Asha Verma" })).toBeNull();
    expect(
      screen.getByText("Asha Verma was removed, together with their roles and any confirmation.").getAttribute("role"),
    ).toBe("status");
    // The other person is untouched
    expect(roleBox("Meera Iyer", "Victim").checked).toBe(true);
    expect(removeButton("Meera Iyer").disabled).toBe(false);
    for (const request of [assignPersonRole, removePersonRole, renamePerson, confirmPerson]) {
      expect(request).not.toHaveBeenCalled();
    }
  });

  it("keeps the row, and explains, when the reloaded list still has the person", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(deletePerson).mockResolvedValue({ success: true });
    const { user } = await panelWith();
    await user.click(removeButton("Asha Verma"));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    expect(await screen.findByText(/reported Asha Verma as removed, but the reloaded list still shows/)).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Asha Verma" })).toBeTruthy();
    expect(deletePerson).toHaveBeenCalledTimes(1);
  });

  it("sends one request however often Delete is pressed", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    const pending = deferred();
    vi.mocked(deletePerson).mockReturnValue(pending.promise);
    const { user } = await panelWith();
    await user.click(removeButton("Asha Verma"));
    const del = screen.getByRole("button", { name: "Delete" });
    const onDelete = reactOnClick(del);
    await act(async () => {
      onDelete();
      onDelete();
    });
    const removing = screen.getByRole("button", { name: "Removing… (Asha Verma)" });
    expect(removing.disabled).toBe(true);
    fireEvent.click(removing);
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await act(async () => pending.resolve({ success: true }));
    expect(deletePerson).toHaveBeenCalledTimes(1);
  });

  it.each([
    [404, "Person not found for this case", false],
    [400, "This case is approved and can no longer be changed.", true],
    [409, "Conflict", true],
  ])("shows a %i with the server's message and reloads", async (status, message, reloadsCase) => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(deletePerson).mockRejectedValue(failure(status, message));
    const { user, props } = await panelWith();
    await user.click(removeButton("Asha Verma"));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    expect((await screen.findByText(`Not removed: ${message}`)).getAttribute("role")).toBe("alert");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    expect(props.onRefresh).toHaveBeenCalledTimes(reloadsCase ? 1 : 0);
    expect(deletePerson).toHaveBeenCalledTimes(1);
  });

  it("gives a safe message for a 422", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(deletePerson).mockRejectedValue(failure(422, "value is not a valid uuid: <internal>"));
    const { user } = await panelWith();
    await user.click(removeButton("Asha Verma"));
    await user.click(screen.getByRole("button", { name: "Delete" }));
    const alert = await screen.findByText("Not removed: the request was not accepted.");
    expect(alert.textContent).not.toContain("internal");
  });

  it("says when the outcome is unknown, reloads, and never sends it again", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    vi.mocked(deletePerson).mockRejectedValue(failure(null, "Network Error"));
    const { user } = await panelWith();
    await user.click(removeButton("Asha Verma"));
    await user.click(screen.getByRole("button", { name: "Delete" }));

    const alert = await screen.findByText(/it is not known whether Asha Verma was removed/);
    expect(alert.textContent).toContain("Nothing was resubmitted.");
    await waitFor(() => expect(getPeople).toHaveBeenCalledTimes(2));
    await act(async () => {});
    expect(deletePerson).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("heading", { name: "Asha Verma" })).toBeTruthy();
  });

  it("closes the question without removing anyone when the case becomes final", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([person()]));
    const { user, rerenderWith } = await panelWith();
    await user.click(removeButton("Asha Verma"));
    rerenderWith({ caseIsFinal: true });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(deletePerson).not.toHaveBeenCalled();
  });

  it("uses the Hindi font for the confirmation label in a Hindi case", async () => {
    vi.mocked(getPeople).mockResolvedValue(listing([officerAdded({ name: "मीरा" })]));
    const { user } = await panelWith([], { language: "hi" });
    await user.click(screen.getByRole("button", { name: "Confirm मीरा" }));
    expect(labelInput().className).toContain("font-hindi");
  });
});


// ============== People and the FIR draft ==============

describe("people and the FIR draft", () => {
  it("always says that people, roles and confirmations are not used for the FIR draft", async () => {
    expect(FIR_SEPARATION_NOTE).toBe(
      "People, assigned roles and confirmations are recorded for this case but are not currently used to generate the FIR draft.",
    );
    vi.mocked(getPeople).mockResolvedValue(listing([person({ roles: ["ACCUSED"] })]));
    const { rerenderWith } = await panelWith();
    expect(screen.getByText(FIR_SEPARATION_NOTE)).toBeTruthy();

    // Also while loading fails, in a final case, and with no people
    vi.mocked(getPeople).mockRejectedValueOnce(failure(null, "Network Error"));
    rerenderWith({ caseIsFinal: true });
    await screen.findByRole("alert");
    expect(screen.getByText(FIR_SEPARATION_NOTE)).toBeTruthy();
  });

  it("shows the note before anything has loaded, and says nothing about roles changing the draft", async () => {
    vi.mocked(getPeople).mockReturnValue(new Promise(() => {}));
    renderPanel();
    expect(screen.getByText(FIR_SEPARATION_NOTE)).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/(role|confirmation)s? (will |does |do )?(update|change)s? the FIR/i);
  });
});
