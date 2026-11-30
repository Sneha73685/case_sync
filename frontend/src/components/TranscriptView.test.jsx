import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import TranscriptView, { STALE_EXTRACTION_MESSAGE, segmentAt } from "./TranscriptView";
import { PLAYER_MESSAGES, formatClock } from "./AudioPlayer";
import {
  createTranscriptRevision,
  getExtractionStaleness,
  getTranscriptSegments,
  getTranscriptVersions,
} from "../api/api";

vi.mock("../api/api", () => ({
  getTranscriptVersions: vi.fn(),
  getTranscriptSegments: vi.fn(),
  getExtractionStaleness: vi.fn(),
  createTranscriptRevision: vi.fn(),
  caseAudioUrl: (caseId) => `/api/cases/${caseId}/audio`,
}));

const CASE_ID = "11111111-2222-3333-4444-555555555555";
const STAMP = "2026-11-17T10:00:00Z";

const V1_TEXT = "My name is Asha Verma. It happened near Lakeview Market. Then I went home.";
const V2_TEXT = "My name is Asha Verma. It happened near Lakeside Market. Then I went home.";

const version = (number, overrides = {}) => ({
  id: `t${number}`,
  case_id: CASE_ID,
  text: number === 1 ? V1_TEXT : V2_TEXT,
  audio_filename: "statement.wav",
  duration_seconds: "70.0",
  created_at: STAMP,
  version_number: number,
  origin: number === 1 ? "ASR_ORIGINAL" : "HUMAN_CORRECTION",
  parent_version_id: number === 1 ? null : `t${number - 1}`,
  is_current: false,
  author_label: null,
  identity_assurance: number === 1 ? null : "UNAUTHENTICATED",
  correction_reason: number === 1 ? null : "Market name misheard",
  ...overrides,
});

// Deliberately returned out of time order by nothing: the server orders
// them; the view must keep that order.
const segmentsOf = (number) => [
  { index: 0, start_seconds: 0, end_seconds: 2.5, char_start: 0, char_end: 22, text: "My name is Asha Verma.", flags: null },
  {
    index: 1, start_seconds: 2.5, end_seconds: 6, char_start: 23, char_end: 56,
    text: number === 1 ? "It happened near Lakeview Market." : "It happened near Lakeside Market.",
    flags: null,
  },
  { index: 2, start_seconds: 65, end_seconds: 70, char_start: 57, char_end: 74, text: "Then I went home.", flags: null },
];

const segmentsResponse = (number, current = 2) => ({
  case_id: CASE_ID, version_number: number, current_version: current,
  origin: number === 1 ? "ASR_ORIGINAL" : "HUMAN_CORRECTION",
  derived: number !== 1, has_recording: true, segments: segmentsOf(number),
});

const notStale = {
  case_id: CASE_ID, current_version: 2, stale: false,
  entities: { exists: true, source_version: 2, stale: false },
  fir_draft: { exists: false, source_version: null, stale: false },
  people: { exists: false, source_version: null, stale: false },
};

const history = (current = 2) => ({
  case_id: CASE_ID,
  current_version: current,
  total: current,
  versions: Array.from({ length: current }, (_, i) =>
    version(i + 1, { is_current: i + 1 === current })),
});

let playSpy;

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getTranscriptVersions).mockResolvedValue(history(2));
  vi.mocked(getTranscriptSegments).mockImplementation(async (_caseId, number) =>
    segmentsResponse(number));
  vi.mocked(getExtractionStaleness).mockResolvedValue(notStale);
  // jsdom does not play media
  playSpy = vi.spyOn(window.HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
});

afterEach(() => {
  playSpy.mockRestore();
});

const renderView = (props = {}) => {
  const onRefresh = props.onRefresh ?? vi.fn(async () => {});
  const user = userEvent.setup();
  const view = render(
    <TranscriptView
      caseId={CASE_ID}
      transcript={version(2, { is_current: true })}
      language="en"
      canEdit
      onRefresh={onRefresh}
      {...props}
    />,
  );
  return { user, onRefresh, ...view };
};

/** The <audio> element, with the browser behaviour jsdom lacks. */
function mediaElement({ loaded = true } = {}) {
  const audio = screen.getByLabelText("Complaint recording");
  const seeks = [];
  let position = 0;
  Object.defineProperty(audio, "currentTime", {
    configurable: true,
    get: () => position,
    set: (value) => {
      position = value;
      seeks.push(value);
    },
  });
  Object.defineProperty(audio, "duration", { configurable: true, value: 70 });
  Object.defineProperty(audio, "readyState", { configurable: true, writable: true, value: loaded ? 1 : 0 });
  if (loaded) fireEvent.loadedMetadata(audio);
  return { audio, seeks };
}

const segmentList = () => screen.findByRole("list", { name: "Transcript segments" });

describe("segments", () => {
  it("are shown in chronological order with their timestamps", async () => {
    renderView();
    const items = within(await segmentList()).getAllByRole("button");
    expect(items.map((item) => item.textContent)).toEqual([
      "0:00–0:02My name is Asha Verma.",
      "0:02–0:06It happened near Lakeside Market.",
      "1:05–1:10Then I went home.",
    ]);
    expect(getTranscriptSegments).toHaveBeenCalledWith(CASE_ID, 2);
  });

  it("formats clock times", () => {
    expect([formatClock(0), formatClock(65.9), formatClock(3725), formatClock(NaN)]).toEqual([
      "0:00", "1:05", "1:02:05", "0:00",
    ]);
  });

  it("finds the segment being played", () => {
    const segments = segmentsOf(1);
    expect(segmentAt(segments, 0)?.index).toBe(0);
    expect(segmentAt(segments, 3)?.index).toBe(1);
    expect(segmentAt(segments, 30)).toBeNull(); // silence between segments
    expect(segmentAt(segments, 66)?.index).toBe(2);
    expect(segmentAt([], 1)).toBeNull();
  });

  it("falls back to the plain text for a version without timed segments", async () => {
    vi.mocked(getTranscriptSegments).mockResolvedValue({ ...segmentsResponse(2), segments: [] });
    renderView();
    expect((await screen.findByTestId("plain-transcript")).textContent).toBe(V2_TEXT);
  });
});

describe("seeking", () => {
  it("clicking a segment seeks the recording to its start and plays it", async () => {
    const { user } = renderView();
    await segmentList();
    const { seeks } = mediaElement();

    await user.click(screen.getByTestId("segment-2"));

    expect(seeks).toEqual([65]);
    expect(playSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("segment-2").getAttribute("aria-current")).toBe("true");
    expect(screen.getByTestId("segment-0").getAttribute("aria-current")).toBeNull();
  });

  it("keeps the highlighted segment in step with playback", async () => {
    renderView();
    await segmentList();
    const { audio } = mediaElement();

    audio.currentTime = 3;
    fireEvent.timeUpdate(audio);
    expect(screen.getByTestId("segment-1").getAttribute("aria-current")).toBe("true");

    audio.currentTime = 66;
    fireEvent.timeUpdate(audio);
    expect(screen.getByTestId("segment-2").getAttribute("aria-current")).toBe("true");
    expect(screen.getByTestId("segment-1").getAttribute("aria-current")).toBeNull();
  });

  it("applies a seek requested before the recording has loaded once it has", async () => {
    const { user } = renderView();
    await segmentList();
    const { audio, seeks } = mediaElement({ loaded: false });

    await user.click(screen.getByTestId("segment-1"));
    expect(seeks).toEqual([]);
    expect(playSpy).not.toHaveBeenCalled();

    audio.readyState = 1;
    fireEvent.loadedMetadata(audio);
    expect(seeks).toEqual([2.5]);
    await waitFor(() => expect(playSpy).toHaveBeenCalledTimes(1));
  });

  it("says so when playback is refused, keeping the position", async () => {
    playSpy.mockRejectedValue(Object.assign(new Error("blocked"), { name: "NotAllowedError" }));
    const { user } = renderView();
    await segmentList();
    const { seeks } = mediaElement();

    await user.click(screen.getByTestId("segment-1"));

    expect(seeks).toEqual([2.5]);
    expect(await screen.findByText(PLAYER_MESSAGES.playRefused)).toBeTruthy();
  });

  it("shows a loading state, then an error when the recording cannot be loaded", async () => {
    renderView();
    await segmentList();
    expect(screen.getByText(PLAYER_MESSAGES.loading)).toBeTruthy();
    fireEvent.error(screen.getByLabelText("Complaint recording"));
    expect(await screen.findByText(PLAYER_MESSAGES.loadError)).toBeTruthy();
    // The transcript itself stays usable
    expect(screen.getByTestId("segment-0")).toBeTruthy();
  });

  it("streams the case's recording from the authenticated endpoint", async () => {
    renderView();
    await segmentList();
    expect(screen.getByLabelText("Complaint recording").getAttribute("src")).toBe(
      `/api/cases/${CASE_ID}/audio`,
    );
  });
});

describe("recording availability", () => {
  it("shows the player when the server reports a stored recording", async () => {
    renderView();
    await segmentList();
    expect(screen.getByTestId("audio-player")).toBeTruthy();
  });

  it("hides the player, and requests no audio, when the recording is not stored", async () => {
    // A legacy transcript that names an audio file the server does not have
    vi.mocked(getTranscriptVersions).mockResolvedValue({
      ...history(1),
      versions: [version(1, { is_current: true, origin: "LEGACY_UNVERSIONED", audio_filename: "legacy.m4a" })],
    });
    vi.mocked(getTranscriptSegments).mockResolvedValue({
      ...segmentsResponse(1, 1), origin: "LEGACY_UNVERSIONED", has_recording: false,
    });
    const { container } = renderView({
      transcript: version(1, {
        is_current: true, origin: "LEGACY_UNVERSIONED", audio_filename: "legacy.m4a",
      }),
    });
    await segmentList();

    expect(screen.queryByTestId("audio-player")).toBeNull();
    // No <audio> element, so the browser never requests the recording
    expect(container.querySelector("audio")).toBeNull();
    expect(container.querySelector(`[src="/api/cases/${CASE_ID}/audio"]`)).toBeNull();
    // The transcript itself stays usable
    expect(screen.getByTestId("segment-0")).toBeTruthy();
  });
});

describe("versions", () => {
  it("shows the current version first and identifies it", async () => {
    renderView();
    expect(
      (await screen.findByTestId("selected-version")).textContent,
    ).toBe("Viewing Version 2 — Officer correction (current version)");
    const buttons = within(screen.getByRole("group", { name: "Transcript versions" })).getAllByRole("button");
    expect(buttons.map((b) => [b.textContent, b.getAttribute("aria-pressed")])).toEqual([
      ["Version 1 (original)", "false"],
      ["Version 2 · current", "true"],
    ]);
    expect(screen.getByText("Reason: Market name misheard")).toBeTruthy();
  });

  it("switches to the original version, read-only, and back", async () => {
    const { user } = renderView();
    await segmentList();
    expect(screen.getByRole("button", { name: "Correct transcript" })).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Version 1 (original)" }));

    expect(screen.getByTestId("selected-version").textContent).toBe(
      "Viewing Version 1 — Original (earlier version — read-only)",
    );
    expect(screen.getByRole("button", { name: "Version 1 (original)" }).getAttribute("aria-pressed")).toBe("true");
    expect(await screen.findByText("It happened near Lakeview Market.")).toBeTruthy();
    expect(getTranscriptSegments).toHaveBeenCalledWith(CASE_ID, 1);
    expect(screen.getByText(/The original transcript is kept exactly as first stored/)).toBeTruthy();
    // An earlier version cannot be corrected
    expect(screen.queryByRole("button", { name: "Correct transcript" })).toBeNull();

    await user.click(screen.getByRole("button", { name: "Version 2 · current" }));
    expect(await screen.findByText("It happened near Lakeside Market.")).toBeTruthy();
    // Already loaded: not fetched again
    expect(vi.mocked(getTranscriptSegments).mock.calls.filter(([, n]) => n === 2)).toHaveLength(1);
  });

  it("shows a loading state while segments load", async () => {
    let resolve;
    vi.mocked(getTranscriptSegments).mockReturnValue(new Promise((r) => { resolve = r; }));
    renderView();
    expect(await screen.findByText("Loading transcript segments…")).toBeTruthy();
    await act(async () => resolve(segmentsResponse(2)));
    expect(await segmentList()).toBeTruthy();
    expect(screen.queryByText("Loading transcript segments…")).toBeNull();
  });

  it("shows an error, the plain text and a retry when segments fail to load", async () => {
    vi.mocked(getTranscriptSegments).mockRejectedValueOnce(new Error("Server unavailable"));
    const { user } = renderView();
    expect(await screen.findByText(/The timed segments could not be loaded: Server unavailable/)).toBeTruthy();
    expect(screen.getByTestId("plain-transcript").textContent).toBe(V2_TEXT);

    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await segmentList()).toBeTruthy();
  });

  it("shows an error when the version list fails to load", async () => {
    vi.mocked(getTranscriptVersions).mockRejectedValueOnce(new Error("Server unavailable"));
    renderView();
    expect(await screen.findByText(/The version list could not be loaded: Server unavailable/)).toBeTruthy();
  });
});

describe("stale extraction banner", () => {
  it("is shown when extraction was made from an older version", async () => {
    vi.mocked(getExtractionStaleness).mockResolvedValue({
      ...notStale,
      stale: true,
      entities: { exists: true, source_version: 1, stale: true },
      fir_draft: { exists: true, source_version: 1, stale: true },
    });
    renderView();
    const banner = await screen.findByTestId("stale-extraction-banner");
    expect(within(banner).getByText(STALE_EXTRACTION_MESSAGE)).toBeTruthy();
    expect(STALE_EXTRACTION_MESSAGE).toBe("Transcript changed — re-run extraction");
    expect(banner.textContent).toMatch(/Extracted information: made from version 1; the current version is 2/);
    expect(banner.textContent).toMatch(/FIR draft: made from version 1/);
  });

  it("is not shown when extraction is current", async () => {
    renderView();
    await segmentList();
    await waitFor(() => expect(getExtractionStaleness).toHaveBeenCalled());
    expect(screen.queryByText(STALE_EXTRACTION_MESSAGE)).toBeNull();
  });

  it("is checked again when the extraction results change", async () => {
    const { rerender } = renderView();
    await waitFor(() => expect(getExtractionStaleness).toHaveBeenCalledTimes(1));
    vi.mocked(getExtractionStaleness).mockResolvedValue({ ...notStale, stale: true,
      entities: { exists: true, source_version: 1, stale: true } });
    rerender(
      <TranscriptView caseId={CASE_ID} transcript={version(2, { is_current: true })} language="en"
        canEdit onRefresh={vi.fn()} stalenessKey="changed" />,
    );
    expect(await screen.findByText(STALE_EXTRACTION_MESSAGE)).toBeTruthy();
  });

  it("is not shown when staleness cannot be determined", async () => {
    vi.mocked(getExtractionStaleness).mockRejectedValue(new Error("down"));
    renderView();
    await segmentList();
    expect(screen.queryByText(STALE_EXTRACTION_MESSAGE)).toBeNull();
  });
});

describe("correcting", () => {
  const segmentBox = (n) => within(screen.getByRole("list", { name: "Segments being corrected" }))
    .getAllByRole("textbox")[n];

  it("stores changed segments as a new version, with a required reason", async () => {
    vi.mocked(createTranscriptRevision).mockResolvedValue({ ...version(3), version_created: true });
    const { user, onRefresh } = renderView();
    await segmentList();
    await user.click(screen.getByRole("button", { name: "Correct transcript" }));

    const save = screen.getByRole("button", { name: "Save as new version" });
    expect(save.disabled).toBe(true);
    await user.clear(segmentBox(2));
    await user.type(segmentBox(2), "Then I went to the police station.");
    expect(save.disabled).toBe(true);
    expect(screen.getByText("Give a reason for the correction.")).toBeTruthy();
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "   ");
    expect(save.disabled).toBe(true);
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "Destination misheard");
    expect(save.disabled).toBe(false);

    await user.click(save);

    expect(createTranscriptRevision).toHaveBeenCalledWith(CASE_ID, {
      baseVersion: 2,
      reason: "   Destination misheard",
      authorLabel: null,
      segmentEdits: [{ index: 2, text: "Then I went to the police station." }],
    });
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Version 3 saved\. Version 1 and every earlier version are unchanged/)).toBeTruthy();
  });

  it("refuses a blank segment", async () => {
    const { user } = renderView();
    await segmentList();
    await user.click(screen.getByRole("button", { name: "Correct transcript" }));
    await user.clear(segmentBox(0));
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "r");
    expect(screen.getByRole("button", { name: "Save as new version" }).disabled).toBe(true);
    expect(screen.getByText("The transcript text must not be blank.")).toBeTruthy();
  });

  it("keeps the officer's text when a newer version was saved meanwhile", async () => {
    vi.mocked(createTranscriptRevision).mockRejectedValue(
      Object.assign(new Error("The transcript has changed"), { status: 409 }),
    );
    const { user, onRefresh } = renderView();
    await segmentList();
    await user.click(screen.getByRole("button", { name: "Correct transcript" }));
    await user.type(segmentBox(0), " Really.");
    await user.type(screen.getByLabelText("Reason for the correction (required)"), "Added");
    await user.click(screen.getByRole("button", { name: "Save as new version" }));

    expect(await screen.findByText(/A newer version was saved after you started/)).toBeTruthy();
    expect(segmentBox(0).value).toBe("My name is Asha Verma. Really.");
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Save as new version" }).disabled).toBe(true);
  });

  it("reports unsaved changes while editing", async () => {
    const onEditingChange = vi.fn();
    const { user } = renderView({ onEditingChange });
    await segmentList();
    await user.click(screen.getByRole("button", { name: "Correct transcript" }));
    await user.type(segmentBox(1), "!");
    expect(onEditingChange).toHaveBeenLastCalledWith(true);
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onEditingChange).toHaveBeenLastCalledWith(false);
  });

  it("offers no correction in a final case", async () => {
    renderView({ canEdit: false });
    await segmentList();
    expect(screen.queryByRole("button", { name: "Correct transcript" })).toBeNull();
  });
});
