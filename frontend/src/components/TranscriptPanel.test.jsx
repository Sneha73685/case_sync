import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import TranscriptPanel, { AUTHOR_LABEL_MAX_LENGTH, CORRECTION_REASON_MAX_LENGTH } from "./TranscriptPanel";
import { getTranscriptVersions, updateTranscript } from "../api/api";
import { localDisplay } from "../test/timezone";

vi.mock("../api/api", () => ({
  getTranscriptVersions: vi.fn(),
  updateTranscript: vi.fn(),
}));

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const STAMP = "2026-11-17T10:00:00Z"; // API contract: ISO 8601 UTC with "Z"

const version = (number, overrides = {}) => ({
  id: `t${number}`,
  case_id: CASE_ID,
  text: `Statement version ${number}`,
  version_number: number,
  origin: number === 1 ? "ASR_ORIGINAL" : "HUMAN_CORRECTION",
  parent_version_id: number === 1 ? null : `t${number - 1}`,
  is_current: true,
  author_label: null,
  identity_assurance: number === 1 ? null : "UNAUTHENTICATED",
  correction_reason: null,
  audio_filename: "statement.flac",
  duration_seconds: "125.4",
  created_at: STAMP,
  ...overrides,
});

const history = (...versions) => ({
  case_id: CASE_ID,
  current_version: versions[versions.length - 1].version_number,
  total: versions.length,
  versions: versions.map((v, i) => ({ ...v, is_current: i === versions.length - 1 })),
});

const httpFailure = (status, message, fieldErrors = {}) =>
  Object.assign(new Error(message), { status, fieldErrors });

/**
 * The panel inside a stand-in page: onRefresh "reloads" the case by showing
 * whatever version the test says the server now has.
 */
function Harness({ initial, server, onDirty, ...props }) {
  const [transcript, setTranscript] = useState(initial);
  // One mock for the panel's whole life, as the page's refreshCase is stable
  const [onRefresh] = useState(() =>
    vi.fn(async () => {
      setTranscript(server.current);
      return {};
    }),
  );
  Harness.onRefresh = onRefresh;
  return (
    <TranscriptPanel
      caseId={CASE_ID}
      transcript={transcript}
      language="en"
      canEdit
      onRefresh={onRefresh}
      onEditingChange={onDirty}
      {...props}
    />
  );
}

const renderPanel = ({ initial = version(1), server = { current: initial }, ...props } = {}) => {
  const onDirty = vi.fn();
  const user = userEvent.setup();
  const view = render(<Harness initial={initial} server={server} onDirty={onDirty} {...props} />);
  return { user, onDirty, server, ...view };
};

const startCorrection = async (user, text = " corrected") => {
  await user.click(screen.getByRole("button", { name: "Correct transcript" }));
  const editor = screen.getByLabelText("Corrected transcript text");
  if (text) await user.type(editor, text);
  return editor;
};

const saveButton = () => screen.getByRole("button", { name: "Save as new version" });

beforeEach(() => {
  vi.clearAllMocks();
});

describe("current transcript", () => {
  it("shows the text, version number and origin of the current version", () => {
    renderPanel();
    expect(screen.getByTestId("current-transcript").textContent).toBe("Statement version 1");
    expect(screen.getByText("Version 1 (current)")).toBeTruthy();
    expect(screen.getByText(/Automatic transcription — not independently verified/)).toBeTruthy();
  });

  it("never presents an automatic transcription as verified", () => {
    const { container } = renderPanel();
    const text = container.textContent.replace(/not independently verified/g, "");
    expect(text).not.toMatch(/\bverified\b|certified|official/i);
  });

  it("labels an officer correction, its unverified label and its reason", () => {
    renderPanel({
      initial: version(2, { author_label: "Desk 4", correction_reason: "Name misheard" }),
    });
    expect(screen.getByText(/Officer correction/)).toBeTruthy();
    expect(screen.getByText(/Desk 4/).parentElement.textContent).toMatch(
      /label as typed — identity not verified/,
    );
    expect(screen.getByText("Reason: Name misheard")).toBeTruthy();
  });

  it("says so when a correction has no label", () => {
    renderPanel({ initial: version(2) });
    expect(screen.getByText("Corrected by: no label given (identity not verified)")).toBeTruthy();
  });

  it("labels a transcript from before version tracking", () => {
    renderPanel({ initial: version(1, { origin: "LEGACY_UNVERSIONED" }) });
    expect(screen.getByText(/Transcript from before version tracking/)).toBeTruthy();
  });

  it("shows the recording and that corrections never change it", () => {
    renderPanel();
    expect(screen.getByText(/Recording:/).textContent).toBe("Recording: statement.flac (2:05)");
    expect(
      screen.getByText(/never changes the original\s+recording or any earlier version/),
    ).toBeTruthy();
  });

  it("uses the Hindi font for a Hindi case", () => {
    renderPanel({ language: "hi" });
    expect(screen.getByTestId("current-transcript").className).toContain("font-hindi");
  });

  it("is read-only for a final case", () => {
    renderPanel({ canEdit: false });
    expect(screen.queryByRole("button", { name: "Correct transcript" })).toBeNull();
    expect(screen.getByRole("button", { name: "Show version history" })).toBeTruthy();
  });
});

describe("version history", () => {
  it("loads only when first opened, and only once", async () => {
    vi.mocked(getTranscriptVersions).mockResolvedValue(history(version(1)));
    const { user } = renderPanel();
    expect(getTranscriptVersions).not.toHaveBeenCalled();

    const toggle = screen.getByRole("button", { name: "Show version history" });
    await user.click(toggle);
    await screen.findByRole("list", { name: "Transcript versions" });
    await user.click(screen.getByRole("button", { name: "Hide version history" }));
    await user.click(screen.getByRole("button", { name: "Show version history" }));

    expect(getTranscriptVersions).toHaveBeenCalledTimes(1);
    expect(getTranscriptVersions).toHaveBeenCalledWith(CASE_ID);
  });

  it("shows when each version was saved, in the viewer's timezone", async () => {
    vi.mocked(getTranscriptVersions).mockResolvedValue(
      // version 2 carries a legacy value without an offset: it is UTC too
      history(version(1), version(2, { created_at: "2026-11-17T12:30:00" })),
    );
    const { user } = renderPanel({ initial: version(2) });
    await user.click(screen.getByRole("button", { name: "Show version history" }));

    const items = within(await screen.findByRole("list", { name: "Transcript versions" })).getAllByRole("listitem");
    expect(items[0].textContent).toContain(`Saved: ${localDisplay(2026, 11, 17, 10, 0)}`);
    expect(items[1].textContent).toContain(`Saved: ${localDisplay(2026, 11, 17, 12, 30)}`);
    expect(items.map((item) => item.textContent).join(" ")).not.toContain("2026-11-17T");
  });

  it("shows every version oldest first, marking only the current one", async () => {
    vi.mocked(getTranscriptVersions).mockResolvedValue(
      history(version(1), version(2, { author_label: "Desk 4" }), version(3, { correction_reason: "Typo" })),
    );
    const { user } = renderPanel({ initial: version(3) });
    await user.click(screen.getByRole("button", { name: "Show version history" }));

    const items = within(await screen.findByRole("list", { name: "Transcript versions" })).getAllByRole("listitem");
    expect(items.map((item) => item.textContent.match(/Version \d/)[0])).toEqual([
      "Version 1", "Version 2", "Version 3",
    ]);
    expect(items[0].textContent).toContain("Earlier version — not in use");
    expect(items[1].textContent).toContain("Earlier version — not in use");
    expect(items[2].textContent).toContain("Current version");
    expect(items[2].textContent).not.toContain("not in use");
    expect(items[0].textContent).toContain("Automatic transcription — not independently verified");
    expect(items[1].textContent).toContain("based on version 1");
    expect(items[1].textContent).toContain("Desk 4");
    expect(items[2].textContent).toContain("Reason: Typo");
    // Earlier versions are read-only
    expect(within(items[0]).queryByRole("textbox")).toBeNull();
  });

  it("expands the text of one version at a time on request", async () => {
    vi.mocked(getTranscriptVersions).mockResolvedValue(history(version(1), version(2)));
    const { user } = renderPanel({ initial: version(2) });
    await user.click(screen.getByRole("button", { name: "Show version history" }));
    await screen.findByRole("list", { name: "Transcript versions" });
    expect(screen.queryByText("Statement version 1")).toBeNull();

    await user.click(screen.getByRole("button", { name: "Show text of version 1" }));
    expect(screen.getByText("Statement version 1")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Hide text of version 1" }).getAttribute("aria-expanded")).toBe("true");
  });

  it("reports a history that could not be loaded and can try again", async () => {
    vi.mocked(getTranscriptVersions).mockRejectedValueOnce(httpFailure(404, "Transcript not found"));
    vi.mocked(getTranscriptVersions).mockResolvedValueOnce(history(version(1)));
    const { user } = renderPanel();
    await user.click(screen.getByRole("button", { name: "Show version history" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Transcript not found/);
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("list", { name: "Transcript versions" });
  });
});

describe("correction editor", () => {
  it("starts with the current text and reports unsaved changes", async () => {
    const { user, onDirty } = renderPanel();
    const editor = await startCorrection(user, "");
    expect(editor.value).toBe("Statement version 1");
    expect(screen.getByText(/Correcting version 1\. Saving creates a new version/)).toBeTruthy();
    expect(onDirty).toHaveBeenLastCalledWith(false);

    await user.type(editor, "!");
    expect(onDirty).toHaveBeenLastCalledWith(true);
  });

  it("cannot save blank or unchanged text", async () => {
    const { user } = renderPanel();
    const editor = await startCorrection(user, "");
    expect(saveButton().disabled).toBe(true);
    expect(screen.getByText("The text has not been changed.")).toBeTruthy();

    await user.clear(editor);
    await user.type(editor, "   ");
    expect(saveButton().disabled).toBe(true);
    expect(screen.getByText("The transcript text must not be blank.")).toBeTruthy();
  });

  it("limits the label and the reason to the backend's lengths", async () => {
    const { user } = renderPanel();
    await startCorrection(user);
    expect(screen.getByLabelText(/Your name or label/).maxLength).toBe(AUTHOR_LABEL_MAX_LENGTH);
    expect(screen.getByLabelText(/Reason for the correction/).maxLength).toBe(CORRECTION_REASON_MAX_LENGTH);
    expect([AUTHOR_LABEL_MAX_LENGTH, CORRECTION_REASON_MAX_LENGTH]).toEqual([255, 2000]);
  });

  it("cannot save while the page blocks it", async () => {
    const { user } = renderPanel({ blockedReason: "Save or cancel your changes to the FIR text first." });
    await startCorrection(user);
    expect(saveButton().disabled).toBe(true);
    expect(screen.getByText("Save or cancel your changes to the FIR text first.")).toBeTruthy();
  });

  it("sends the text, the base version and the label and reason", async () => {
    vi.mocked(updateTranscript).mockResolvedValue(version(2, { version_created: true }));
    const { user } = renderPanel();
    await startCorrection(user);
    await user.type(screen.getByLabelText(/Your name or label/), "Desk 4");
    await user.type(screen.getByLabelText(/Reason for the correction/), "Name misheard");
    await user.click(saveButton());

    await waitFor(() => expect(updateTranscript).toHaveBeenCalledTimes(1));
    expect(updateTranscript).toHaveBeenCalledWith(CASE_ID, "Statement version 1 corrected", 1, {
      authorLabel: "Desk 4",
      reason: "Name misheard",
    });
  });

  it("leaves out a blank label and reason", async () => {
    vi.mocked(updateTranscript).mockResolvedValue(version(2, { version_created: true }));
    const { user } = renderPanel();
    await startCorrection(user);
    await user.type(screen.getByLabelText(/Your name or label/), "   ");
    await user.click(saveButton());

    await waitFor(() => expect(updateTranscript).toHaveBeenCalled());
    expect(updateTranscript.mock.calls[0][3]).toEqual({ authorLabel: null, reason: null });
  });

  it("after saving, reloads the case and the history and explains what is out of date", async () => {
    vi.mocked(getTranscriptVersions)
      .mockResolvedValueOnce(history(version(1)))
      .mockResolvedValueOnce(history(version(1), version(2)));
    const server = { current: version(1) };
    vi.mocked(updateTranscript).mockImplementation(async () => {
      server.current = version(2);
      return { ...version(2), version_created: true };
    });
    const { user, onDirty } = renderPanel({ server });
    await user.click(screen.getByRole("button", { name: "Show version history" }));
    await screen.findByRole("list", { name: "Transcript versions" });

    await startCorrection(user);
    await user.click(saveButton());

    const status = await screen.findByText(/Version 2 saved as an officer correction/);
    expect(status.textContent).toMatch(/extract the information again and regenerate the draft/);
    expect(status.textContent).toMatch(/Nothing was redone automatically/);
    expect(Harness.onRefresh).toHaveBeenCalledTimes(1);
    expect(getTranscriptVersions).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Version 2 (current)")).toBeTruthy();
    expect(screen.queryByLabelText("Corrected transcript text")).toBeNull();
    expect(onDirty).toHaveBeenLastCalledWith(false);
  });

  it("reports the server's no-change answer", async () => {
    // e.g. another officer stored the same text meanwhile
    vi.mocked(updateTranscript).mockResolvedValue({ ...version(1), version_created: false });
    const { user } = renderPanel();
    await startCorrection(user);
    await user.click(saveButton());

    expect(await screen.findByText("No change: the text is the same as version 1.")).toBeTruthy();
    expect(screen.queryByText(/saved as an officer correction/)).toBeNull();
    expect(Harness.onRefresh).not.toHaveBeenCalled();
  });
});

describe("conflicts and errors", () => {
  it("on 409 keeps the officer's text, shows the current version and needs an explicit rebase", async () => {
    const server = { current: version(1) };
    vi.mocked(updateTranscript).mockImplementationOnce(async () => {
      server.current = version(2, { text: "Someone else's version 2" });
      throw httpFailure(409, "The transcript has changed since the version this correction was based on.");
    });
    const { user, onDirty } = renderPanel({ server });
    await startCorrection(user, " mine");
    await user.type(screen.getByLabelText(/Your name or label/), "Desk 4");
    await user.type(screen.getByLabelText(/Reason for the correction/), "Typo");
    await user.click(saveButton());

    const alert = await screen.findByText(/A newer version was saved after you started editing/);
    expect(alert.textContent).toMatch(/Nothing was stored by this request/);
    expect(screen.getByText("Someone else's version 2")).toBeTruthy();
    expect(screen.getByLabelText("Corrected transcript text").value).toBe("Statement version 1 mine");
    expect(screen.getByLabelText(/Your name or label/).value).toBe("Desk 4");
    expect(screen.getByLabelText(/Reason for the correction/).value).toBe("Typo");
    expect(onDirty).toHaveBeenLastCalledWith(true);
    // Never retried automatically, and cannot be saved until rebased
    expect(updateTranscript).toHaveBeenCalledTimes(1);
    expect(saveButton().disabled).toBe(true);

    vi.mocked(updateTranscript).mockResolvedValueOnce({ ...version(3), version_created: true });
    await user.click(screen.getByRole("button", { name: "Base my correction on version 2" }));
    expect(updateTranscript).toHaveBeenCalledTimes(1);
    expect(saveButton().disabled).toBe(false);
    await user.click(saveButton());

    await waitFor(() => expect(updateTranscript).toHaveBeenCalledTimes(2));
    expect(updateTranscript.mock.calls[1].slice(1, 3)).toEqual(["Statement version 1 mine", 2]);
  });

  it("keeps the draft and its base when a reload shows a newer version while editing", async () => {
    const server = { current: version(1) };
    const { user, onDirty } = renderPanel({ server });
    await startCorrection(user, " mine");

    // Another page action reloads the case; the server now has version 2
    server.current = version(2, { text: "Someone else's version 2" });
    await act(() => Harness.onRefresh());

    expect(screen.getByLabelText("Corrected transcript text").value).toBe("Statement version 1 mine");
    expect(screen.getByText(/Version 2 was saved after you started editing version 1/)).toBeTruthy();
    expect(screen.getByText(/Correcting version 1./)).toBeTruthy();
    expect(saveButton().disabled).toBe(true);
    expect(onDirty).toHaveBeenLastCalledWith(true);
    expect(screen.getByRole("button", { name: "Base my correction on version 2" })).toBeTruthy();
    expect(updateTranscript).not.toHaveBeenCalled();
  });

  it.each([
    [400, "This case is approved and can no longer be changed."],
    [404, "Transcript not found"],
  ])("on %i shows the message, reloads and keeps the text", async (status, message) => {
    vi.mocked(updateTranscript).mockRejectedValue(httpFailure(status, message));
    const { user } = renderPanel();
    await startCorrection(user, " mine");
    await user.click(saveButton());

    expect((await screen.findByText(`Not saved: ${message}`)).getAttribute("role")).toBe("alert");
    expect(Harness.onRefresh).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Corrected transcript text").value).toBe("Statement version 1 mine");
  });

  it("shows field errors inline on 422 and keeps everything", async () => {
    vi.mocked(updateTranscript).mockRejectedValue(
      httpFailure(422, "Author label: too long", { author_label: "String should have at most 255 characters" }),
    );
    const { user } = renderPanel();
    await startCorrection(user, " mine");
    await user.type(screen.getByLabelText(/Your name or label/), "Desk 4");
    await user.click(saveButton());

    expect(await screen.findByText("String should have at most 255 characters")).toBeTruthy();
    expect(screen.getByLabelText("Corrected transcript text").value).toBe("Statement version 1 mine");
    expect(screen.getByLabelText(/Your name or label/).value).toBe("Desk 4");
    expect(Harness.onRefresh).not.toHaveBeenCalled();
  });

  it("without an answer keeps the draft, reloads and never resubmits", async () => {
    vi.mocked(updateTranscript).mockRejectedValue(httpFailure(null, "Network Error"));
    const { user } = renderPanel();
    await startCorrection(user, " mine");
    await user.click(saveButton());

    expect(await screen.findByText(/it is not known whether the correction was stored/)).toBeTruthy();
    expect(Harness.onRefresh).toHaveBeenCalledTimes(1);
    expect(updateTranscript).toHaveBeenCalledTimes(1);
    expect(screen.getByLabelText("Corrected transcript text").value).toBe("Statement version 1 mine");
  });

  it("after an uncertain save that was stored, requires a rebase before saving again", async () => {
    const server = { current: version(1) };
    vi.mocked(updateTranscript).mockImplementation(async () => {
      server.current = version(2, { text: "Statement version 1 mine" }); // it was stored
      throw httpFailure(null, "timeout of 60000ms exceeded");
    });
    const { user } = renderPanel({ server });
    await startCorrection(user, " mine");
    await user.click(saveButton());

    await screen.findByText(/it is not known whether the correction was stored/);
    expect(saveButton().disabled).toBe(true);
    await user.click(screen.getByRole("button", { name: "Base my correction on version 2" }));
    // The stored text equals the draft: nothing left to save
    expect(saveButton().disabled).toBe(true);
    expect(updateTranscript).toHaveBeenCalledTimes(1);
  });

  it("becomes read-only, keeping the text, when the case turns final", async () => {
    const view = renderPanel();
    await startCorrection(view.user, " mine");
    view.rerender(
      <Harness initial={version(1)} server={{ current: version(1) }} onDirty={vi.fn()} canEdit={false} />,
    );
    expect(screen.getByText(/This case can no longer be changed\. Your text below was not saved\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save as new version" })).toBeNull();
    expect(screen.getByLabelText("Corrected transcript text").readOnly).toBe(true);
    expect(screen.getByLabelText("Corrected transcript text").value).toBe("Statement version 1 mine");
  });
});

describe("out-of-date notice", () => {
  it("names the extracted information and the FIR draft separately", () => {
    renderPanel({ entitiesStale: true, draftStale: true });
    const note = screen.getByRole("note");
    expect(note.textContent).toMatch(/kept, not deleted/);
    expect(note.textContent).toMatch(/The extracted information\. Extract it again/);
    expect(note.textContent).toMatch(/The FIR draft\. It cannot be reviewed or approved until it is regenerated/);
    expect(note.textContent).toMatch(/A regenerated draft must still be reviewed/);
  });

  it("shows only what is out of date", () => {
    renderPanel({ entitiesStale: true });
    expect(screen.getByRole("note").textContent).not.toMatch(/FIR draft/);
  });

  it("is absent when nothing is out of date", () => {
    renderPanel();
    expect(screen.queryByRole("note")).toBeNull();
  });
});
