import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Upload, { QUEUED_NOTICE } from "./Upload";
import { AUDIO_EXTENSIONS, checkAudioFile } from "../components/AttachRecording";
import useStore from "../store/useStore";
import {
  extractEntities,
  generateFIR,
  uploadAudio,
  uploadAudioToCase,
} from "../api/api";
import { renderRoute } from "../test/renderRoute";

vi.mock("../api/api", () => ({
  uploadAudio: vi.fn(),
  uploadAudioToCase: vi.fn(),
  extractEntities: vi.fn(),
  generateFIR: vi.fn(),
}));

const CASE_ID = "99999999-0000-0000-0000-000000000009";

const audio = (name, { type = "", size } = {}) => {
  const file = new File(["sound"], name, { type });
  if (size !== undefined) Object.defineProperty(file, "size", { value: size });
  return file;
};

const input = () => document.getElementById("audio-upload");
const uploadButton = () => screen.queryByRole("button", { name: "Upload recording" });

// Files are offered whatever the input's accept list says, so that the
// page's own check is what is tested
const openUpload = () => {
  const user = userEvent.setup({ applyAccept: false });
  const view = renderRoute("/upload", <Upload />);
  return { user, ...view };
};

function deferred() {
  let resolve;
  const promise = new Promise((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

beforeEach(() => {
  vi.clearAllMocks();
  // HTTP 202: stored and queued; processing runs in the background
  vi.mocked(uploadAudio).mockResolvedValue({
    success: true,
    message: "Recording stored.",
    case_id: CASE_ID,
    processing_status: "queued",
  });
});

describe("audio-first upload", () => {
  it("opens the case page as soon as the upload is accepted (202), and starts nothing itself", async () => {
    const { user, router } = openUpload();

    expect(screen.getByRole("heading", { name: "Upload Audio Recording" })).toBeTruthy();
    await user.upload(input(), audio("complaint.wav", { type: "audio/wav" }));
    await user.click(uploadButton());

    expect(await screen.findByText(`Review page for ${CASE_ID}`)).toBeTruthy();
    expect(router.state.location.pathname).toBe(`/review/${CASE_ID}`);
    expect(uploadAudio).toHaveBeenCalledTimes(1);
    // The case-specific route is used only for registered cases
    expect(uploadAudioToCase).not.toHaveBeenCalled();
    // Processing runs on the server; the FIR draft stays the officer's action
    expect(extractEntities).not.toHaveBeenCalled();
    expect(generateFIR).not.toHaveBeenCalled();
    // What is known now: the case is queued (the case page loads it again)
    expect(useStore.getState().currentCase).toEqual({
      id: CASE_ID, status: "DRAFT", processing_status: "queued",
    });
  });

  it("navigates without waiting for transcription or extraction", async () => {
    // The answer carries no transcript: the page must not wait for one
    const { user, router } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await user.click(uploadButton());

    await waitFor(() => expect(router.state.location.pathname).toBe(`/review/${CASE_ID}`));
    expect(useStore.getState().transcript).toBeNull();
  });

  it("says honestly that the recording is queued and processed in the background", async () => {
    const { user } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await user.click(uploadButton());
    await screen.findByText(`Review page for ${CASE_ID}`);

    expect(useStore.getState().successMessage).toBe(QUEUED_NOTICE);
    expect(QUEUED_NOTICE).toMatch(/being transcribed in the background/);
    expect(QUEUED_NOTICE).not.toMatch(/(uploaded|recording) and transcribed|has been transcribed/i);
    expect(QUEUED_NOTICE).not.toMatch(/draft (was |has been )?generated|draft is ready/i);
    expect(useStore.getState().error).toBeNull();
  });

  it("describes the workflow without promising a draft", () => {
    openUpload();
    const page = document.body.textContent;
    expect(page).not.toMatch(/automatically transcribe, extract entities, and generate/);
    expect(page).not.toMatch(/Generate FIR/);
    expect(page).toMatch(/generate the FIR draft yourself/);
    expect(page).toMatch(/in the background/);
  });

  it("stays on the page, with the server's message, when the upload itself fails", async () => {
    vi.mocked(uploadAudio).mockRejectedValue(Object.assign(new Error("Audio processing failed due to an internal error."), { status: 500 }));
    const { user, router } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await user.click(uploadButton());

    await waitFor(() => expect(useStore.getState().error).toBe("Audio processing failed due to an internal error."));
    expect(router.state.location.pathname).toBe("/upload");
    // The file is kept: uploading again is the officer's choice
    expect(uploadButton()).toBeTruthy();
    expect(uploadAudio).toHaveBeenCalledTimes(1);
  });

  it("uploads once however often the button is pressed", async () => {
    const pending = deferred();
    vi.mocked(uploadAudio).mockReturnValue(pending.promise);
    const { user } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    const button = uploadButton();
    const onClick = button[Object.keys(button).find((key) => key.startsWith("__reactProps"))].onClick;

    await act(async () => {
      onClick();
      onClick();
    });
    expect(uploadButton()).toBeNull();
    // Only the upload is waited for: no progress percentage, no "transcribing"
    expect(screen.getByRole("status").textContent).toMatch(/Uploading the recording/);
    expect(document.body.textContent).not.toMatch(/transcribing audio|\d+%/i);
    await act(async () =>
      pending.resolve({ success: true, message: "", case_id: CASE_ID, processing_status: "queued" }),
    );
    expect(uploadAudio).toHaveBeenCalledTimes(1);
  });
});

describe("file check", () => {
  it("is the same check as attaching a recording to a registered case", () => {
    openUpload();
    expect(AUDIO_EXTENSIONS).toEqual([".wav", ".mp3", ".m4a", ".webm", ".ogg", ".flac", ".mp4"]);
    expect(input().getAttribute("accept")).toBe(AUDIO_EXTENSIONS.join(","));
    expect(screen.getByText(`Supported: ${AUDIO_EXTENSIONS.join(", ")} (max 50MB)`)).toBeTruthy();
  });

  it.each(AUDIO_EXTENSIONS)("accepts a %s file, whatever type the browser reports", async (extension) => {
    const { user } = openUpload();
    await user.upload(input(), audio(`statement${extension.toUpperCase()}`, { type: "" }));
    expect(uploadButton()).toBeTruthy();
    expect(useStore.getState().error).toBeNull();
  });

  it("accepts and uploads a FLAC recording", async () => {
    const { user } = openUpload();
    const flac = audio("statement.flac", { type: "audio/flac" });
    await user.upload(input(), flac);
    await user.click(uploadButton());
    await screen.findByText(`Review page for ${CASE_ID}`);
    expect(uploadAudio).toHaveBeenCalledWith(flac);
  });

  it.each([
    ["an unsupported format", audio("statement.aac", { type: "audio/aac" })],
    ["a file without an extension", audio("statement", { type: "audio/wav" })],
    ["a file over 50MB", audio("statement.wav", { type: "audio/wav", size: 50 * 1024 * 1024 + 1 })],
  ])("refuses %s with the shared message, and uploads nothing", async (_name, file) => {
    const { user } = openUpload();
    await user.upload(input(), file);
    expect(useStore.getState().error).toBe(checkAudioFile(file));
    expect(checkAudioFile(file)).not.toBeNull();
    expect(uploadButton()).toBeNull();
    expect(uploadAudio).not.toHaveBeenCalled();
  });
});
