import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import EntitiesPanel, { EDITING_NOTE, fromLines } from "./EntitiesPanel";
import { updateEntities } from "../api/api";
import { localDisplay } from "../test/timezone";

vi.mock("../api/api", () => ({ updateEntities: vi.fn() }));

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const TEXT = "My name is Asha Verma. I saw Mr. Ravi Kumar near Lakeview Market.";

function span(word, group = "PER", overrides = {}) {
  const start = TEXT.indexOf(word);
  return { entity_group: group, word, start, end: start + word.length, score: null, source: "regex", ...overrides };
}

const transcript = { id: "t1", version_number: 1, text: TEXT };

const stored = (overrides = {}) => ({
  id: "e1",
  case_id: CASE_ID,
  person_names: ["Asha Verma", "Ravi Kumar"],
  locations: ["Lakeview Market"],
  dates: [],
  incident: TEXT,
  raw_entities: [
    span("Asha Verma"),
    span("Ravi Kumar", "PER", { source: "model", promoted: true, score: 0.934 }),
    span("Lakeview Market", "LOC"),
  ],
  source_transcript_id: "t1",
  source_version_number: 1,
  extracted_at: "2026-11-18T10:00:00Z",
  is_stale: false,
  created_at: "2026-11-18T10:00:00Z",
  updated_at: "2026-11-18T10:00:01Z",
  ...overrides,
});

const httpFailure = (status, message, fieldErrors = {}) =>
  Object.assign(new Error(message), { status, fieldErrors });

// The panel in a stand-in page: onSaved stores the server's answer;
// onRefresh shows whatever the "server" now has
function Harness({ initial, server, onDirty, ...props }) {
  const [entities, setEntities] = useState(initial);
  const [onRefresh] = useState(() => vi.fn(async () => setEntities(server.current)));
  const [onSaved] = useState(() => vi.fn((saved) => setEntities(saved)));
  Harness.onRefresh = onRefresh;
  Harness.onSaved = onSaved;
  Harness.setEntities = setEntities;
  return (
    <EntitiesPanel
      caseId={CASE_ID}
      entities={entities}
      transcript={transcript}
      language="en"
      caseIsFinal={false}
      onSaved={onSaved}
      onRefresh={onRefresh}
      onEditingChange={onDirty}
      {...props}
    />
  );
}

const renderPanel = ({ initial = stored(), server = { current: initial }, ...props } = {}) => {
  const onDirty = vi.fn();
  const user = userEvent.setup();
  const view = render(<Harness initial={initial} server={server} onDirty={onDirty} {...props} />);
  return { user, onDirty, server, ...view };
};

const field = (name) => screen.getByLabelText(name);
const saveButton = () => screen.getByRole("button", { name: "Save changes" });
const openEditor = (user) => user.click(screen.getByRole("button", { name: "Edit extracted information" }));

async function replaceText(user, name, text) {
  const box = field(name);
  await user.clear(box);
  if (text) await user.type(box, text);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("record provenance", () => {
  it("names the source version and time, and says it is not officer verification", () => {
    renderPanel();
    const line = screen.getByTestId("entity-provenance").textContent;
    // The extraction time is shown in the viewer's timezone, read as UTC
    expect(line).toContain(`Automatically extracted from transcript version 1 on ${localDisplay(2026, 11, 18, 10, 0)} — the current version`);
    expect(line).toMatch(/Automatic extraction is not verification by an officer/);
  });

  it("never claims verification or officer authorship", () => {
    const { container } = renderPanel();
    const text = container.textContent.replace(/not verification by an officer|independently verified/g, "");
    expect(text).not.toMatch(/\bverified\b|Officer edited|Officer added|certified/i);
  });

  it("says when the source is unknown", () => {
    renderPanel({ initial: stored({ source_transcript_id: null, source_version_number: null, extracted_at: null, is_stale: true }) });
    expect(screen.getByTestId("entity-provenance").textContent).toMatch(/Source unknown/);
  });
});

describe("per-value indicators", () => {
  it("marks values backed by AI spans and the others as not in the AI output", () => {
    renderPanel({ initial: stored({ person_names: ["Asha Verma", "Ravi Kumar", "Meera Iyer"] }) });
    const items = screen.getAllByRole("listitem").map((item) => item.textContent);
    expect(items).toEqual([
      "Asha Verma(In AI output)",
      "Ravi Kumar(In AI output)",
      "Meera Iyer(Not in AI output — added or changed after extraction)",
      "Lakeview Market(In AI output)",
    ]);
  });

  it("shows none for out-of-date information", () => {
    renderPanel({ initial: stored({ is_stale: true }) });
    expect(screen.queryByText(/In AI output/)).toBeNull();
    expect(screen.queryByText(/Not in AI output/)).toBeNull();
  });
});

describe("read-only states", () => {
  it("keeps out-of-date information read-only, with the re-extraction action", () => {
    renderPanel({
      initial: stored({ is_stale: true }),
      staleAction: <button type="button">Extract again from the current transcript</button>,
    });
    const note = screen.getByRole("note");
    expect(note.textContent).toMatch(/kept, but it comes from an earlier transcript version/);
    expect(within(note).getByRole("button", { name: "Extract again from the current transcript" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit extracted information" })).toBeNull();
  });

  it("cannot be edited in a final case", () => {
    renderPanel({ caseIsFinal: true });
    expect(screen.queryByRole("button", { name: "Edit extracted information" })).toBeNull();
  });

  it("never offers editing of the incident statement", async () => {
    const { user } = renderPanel();
    await openEditor(user);
    expect(screen.queryByLabelText(/Incident/)).toBeNull();
    expect(screen.getByTestId("incident-comparison").textContent).toMatch(
      /Same as the text of transcript version 1\.\s+The statement is not edited here; correct its wording through the transcript\./,
    );
  });

  it("reports a statement that differs from the transcript, and makes no claim without it", () => {
    const view = renderPanel({ initial: stored({ incident: "Changed statement" }) });
    expect(screen.getByTestId("incident-comparison").textContent).toMatch(/Differs from the text of transcript version 1/);
    view.unmount();
    renderPanel({ initial: stored({ is_stale: true }) });
    expect(screen.getByTestId("incident-comparison").textContent).toMatch(/Cannot be compared/);
  });

  it("presents masked Aadhaar-like numbers as masking, not as a difference", () => {
    const source = `${TEXT} Aadhaar 2345 6789 0123, UID 987654321098.`;
    const view = renderPanel({
      initial: stored({ incident: `${TEXT} Aadhaar XXXX XXXX 0123, UID XXXXXXXX1098.` }),
      transcript: { ...transcript, text: source },
    });
    const note = screen.getByTestId("incident-comparison").textContent;
    expect(note).toMatch(/Same as transcript version 1, except Aadhaar-like numbers, which are masked\./);
    expect(note).not.toMatch(/Differs/);
    view.unmount();

    renderPanel({
      initial: stored({ incident: `${TEXT} Aadhaar XXXX XXXX 0123, UID changed.` }),
      transcript: { ...transcript, text: source },
    });
    expect(screen.getByTestId("incident-comparison").textContent).toMatch(/Differs from the text of transcript version 1/);
  });
});

describe("editing", () => {
  it("edits one value per line, starting from the stored values", async () => {
    const { user, onDirty } = renderPanel();
    await openEditor(user);
    expect(field("Person Names").value).toBe("Asha Verma\nRavi Kumar");
    expect(field("Locations").value).toBe("Lakeview Market");
    expect(screen.getByText(new RegExp(EDITING_NOTE.slice(0, 40)))).toBeTruthy();
    expect(onDirty).toHaveBeenLastCalledWith(false);
    await user.type(field("Dates/Times"), "12/03/2026");
    expect(onDirty).toHaveBeenLastCalledWith(true);
  });

  it("splits lines only: trims, drops blanks, keeps duplicates and commas", () => {
    expect(fromLines("  12 Park Road, Delhi  \n\n   \nAsha Verma\nAsha Verma\r\nX")).toEqual([
      "12 Park Road, Delhi", "Asha Verma", "Asha Verma", "X",
    ]);
  });

  it("sends only the changed categories, with commas and duplicates kept, and stores the server's answer", async () => {
    const answer = stored({
      locations: ["12 Park Road, Delhi", "Lakeview Market"],
      person_names: ["Asha Verma", "Ravi Kumar", "Asha Verma"],
      updated_at: "2026-11-18T11:00:00Z",
    });
    vi.mocked(updateEntities).mockResolvedValue(answer);
    const { user } = renderPanel();
    await openEditor(user);
    await replaceText(user, "Locations", "12 Park Road, Delhi\n\n  Lakeview Market  ");
    await replaceText(user, "Person Names", "Asha Verma\nRavi Kumar\nAsha Verma");
    await user.click(saveButton());

    await waitFor(() => expect(updateEntities).toHaveBeenCalledTimes(1));
    expect(updateEntities).toHaveBeenCalledWith(CASE_ID, {
      person_names: ["Asha Verma", "Ravi Kumar", "Asha Verma"],
      locations: ["12 Park Road, Delhi", "Lakeview Market"],
    });
    expect(Harness.onSaved).toHaveBeenCalledWith(answer);
    expect(screen.getByText("12 Park Road, Delhi")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toMatch(/FIR draft is not updated automatically/);
  });

  it("cannot save without a change, including whitespace-only differences", async () => {
    const { user } = renderPanel();
    await openEditor(user);
    expect(saveButton().disabled).toBe(true);
    await replaceText(user, "Person Names", " Asha Verma \n\nRavi Kumar");
    expect(saveButton().disabled).toBe(true);
    expect(screen.getByText("Nothing has been changed.")).toBeTruthy();
  });

  it("can clear a category", async () => {
    vi.mocked(updateEntities).mockResolvedValue(stored({ locations: [] }));
    const { user } = renderPanel();
    await openEditor(user);
    await replaceText(user, "Locations", "");
    await user.click(saveButton());
    await waitFor(() => expect(updateEntities).toHaveBeenCalledWith(CASE_ID, { locations: [] }));
  });

  it("keeps the edits when a refresh brings the same stored values", async () => {
    const { user } = renderPanel();
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    await act(() => Harness.onRefresh());
    expect(field("Dates/Times").value).toBe("12/03/2026");
    expect(saveButton().disabled).toBe(false);
  });
});

describe("stored values changing while editing", () => {
  it("keeps the edits, blocks saving and needs an explicit choice", async () => {
    const server = { current: stored() };
    const { user, onDirty } = renderPanel({ server });
    await openEditor(user);
    await replaceText(user, "Person Names", "Asha Verma\nMeera Iyer");

    // Another request changed the stored values
    server.current = stored({ person_names: ["Asha Verma", "Ravi Kumar", "Mohan Das"], updated_at: "x" });
    await act(() => Harness.onRefresh());

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toMatch(/stored information changed while you were editing/);
    expect(alert.textContent).toMatch(/Latest person names: Asha Verma · Ravi Kumar · Mohan Das/);
    expect(field("Person Names").value).toBe("Asha Verma\nMeera Iyer");
    expect(saveButton().disabled).toBe(true);
    expect(onDirty).toHaveBeenLastCalledWith(true);

    // Continue against the latest values: the edit now counts against them
    vi.mocked(updateEntities).mockResolvedValue(stored({ person_names: ["Asha Verma", "Meera Iyer"] }));
    await user.click(screen.getByRole("button", { name: "Continue editing against the latest values" }));
    expect(screen.queryByText(/stored information changed while you were editing/)).toBeNull();
    expect(updateEntities).not.toHaveBeenCalled();
    await user.click(saveButton());
    await waitFor(() =>
      expect(updateEntities).toHaveBeenCalledWith(CASE_ID, { person_names: ["Asha Verma", "Meera Iyer"] }),
    );
  });

  it("can discard the edits instead", async () => {
    const server = { current: stored() };
    const { user, onDirty } = renderPanel({ server });
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    server.current = stored({ dates: ["01/01/2026"] });
    await act(() => Harness.onRefresh());

    await user.click(screen.getByRole("button", { name: "Discard my changes" }));
    expect(screen.queryByLabelText("Dates/Times")).toBeNull();
    expect(screen.getByText("01/01/2026")).toBeTruthy();
    expect(onDirty).toHaveBeenLastCalledWith(false);
    expect(updateEntities).not.toHaveBeenCalled();
  });

  it("becomes read-only, keeping the edits, when the information goes out of date", async () => {
    const server = { current: stored() };
    const { user } = renderPanel({ server });
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    server.current = stored({ is_stale: true });
    await act(() => Harness.onRefresh());

    expect(screen.getByText(/can no longer be edited\. Your changes below were not saved/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(field("Dates/Times").readOnly).toBe(true);
    expect(field("Dates/Times").value).toBe("12/03/2026");
    expect(screen.getByRole("button", { name: "Close and discard my changes" })).toBeTruthy();
  });
});

describe("errors", () => {
  it.each([
    [400, "This case is approved and can no longer be changed."],
    [404, "Entities not found. Please run entity extraction first."],
  ])("on %i shows the message, reloads and keeps the edits", async (status, message) => {
    vi.mocked(updateEntities).mockRejectedValue(httpFailure(status, message));
    const { user } = renderPanel();
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    await user.click(saveButton());

    expect(await screen.findByText(`Not saved: ${message}`)).toBeTruthy();
    expect(Harness.onRefresh).toHaveBeenCalledTimes(1);
    expect(field("Dates/Times").value).toBe("12/03/2026");
  });

  it("shows field errors on 422 and keeps the edits", async () => {
    vi.mocked(updateEntities).mockRejectedValue(
      httpFailure(422, "Dates: Input should be a valid string", { dates: "Input should be a valid string" }),
    );
    const { user } = renderPanel();
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    await user.click(saveButton());

    expect(await screen.findByText("Input should be a valid string")).toBeTruthy();
    expect(Harness.onRefresh).not.toHaveBeenCalled();
    expect(field("Dates/Times").value).toBe("12/03/2026");
  });

  it("without an answer keeps the edits, reloads and never resubmits", async () => {
    vi.mocked(updateEntities).mockRejectedValue(httpFailure(null, "Network Error"));
    const { user } = renderPanel();
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    await user.click(saveButton());

    expect(await screen.findByText(/it is not known whether your changes were saved/)).toBeTruthy();
    expect(Harness.onRefresh).toHaveBeenCalledTimes(1);
    expect(updateEntities).toHaveBeenCalledTimes(1);
    expect(field("Dates/Times").value).toBe("12/03/2026");
  });

  it("after an uncertain save that was stored, has nothing left to save once reconciled", async () => {
    const server = { current: stored() };
    vi.mocked(updateEntities).mockImplementation(async () => {
      server.current = stored({ dates: ["12/03/2026"] }); // it was stored
      throw httpFailure(null, "timeout of 60000ms exceeded");
    });
    const { user } = renderPanel({ server });
    await openEditor(user);
    await user.type(field("Dates/Times"), "12/03/2026");
    await user.click(saveButton());

    await screen.findByText(/stored information changed while you were editing/);
    expect(saveButton().disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Continue editing against the latest values" }));
    expect(saveButton().disabled).toBe(true);
    expect(updateEntities).toHaveBeenCalledTimes(1);
  });
});

describe("extraction details", () => {
  it("are collapsed until opened, read-only, and do not present scores as accuracy", async () => {
    const { user } = renderPanel();
    expect(screen.queryByRole("table", { name: "Extraction details" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Show extraction details" }));
    const table = screen.getByRole("table", { name: "Extraction details" });
    const rows = within(table).getAllByRole("row").slice(1).map((row) => row.textContent);
    expect(rows).toEqual([
      "Asha VermaPERpattern——",
      "Ravi KumarPERmodel0.93yes",
      "Lakeview MarketLOCpattern——",
    ]);
    expect(within(table).queryByRole("textbox")).toBeNull();
    expect(screen.getByText(/not a measure of accuracy or of legal reliability/)).toBeTruthy();
    expect(table.textContent).not.toMatch(/start|end|offset/i);

    await user.click(screen.getByRole("button", { name: "Hide extraction details" }));
    expect(screen.queryByRole("table", { name: "Extraction details" })).toBeNull();
  });
});
