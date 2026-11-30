import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Upload, { QUEUED_NOTICE } from "./Upload";
import { AUDIO_EXTENSIONS, checkAudioFile } from "../components/AttachRecording";
import { CONSENT_STATEMENT } from "../components/RecordingDeclarations";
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
const consentBox = () => screen.getByRole("checkbox", { name: CONSENT_STATEMENT });
const languageSelect = () => screen.getByRole("combobox", { name: /Language of the recording/ });

// The officer's declarations, given explicitly
const declare = async (user, language = "hi") => {
  await user.selectOptions(languageSelect(), language);
  await user.click(consentBox());
};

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
    await declare(user);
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
    await declare(user);
    await user.click(uploadButton());

    await waitFor(() => expect(router.state.location.pathname).toBe(`/review/${CASE_ID}`));
    expect(useStore.getState().transcript).toBeNull();
  });

  it("says honestly that the recording is queued and processed in the background", async () => {
    const { user } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await declare(user);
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
    await declare(user);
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
    await declare(user);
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
    expect(screen.getByText(`statement${extension.toUpperCase()}`)).toBeTruthy();
    expect(useStore.getState().error).toBeNull();
  });

  it("accepts and uploads a FLAC recording", async () => {
    const { user } = openUpload();
    const flac = audio("statement.flac", { type: "audio/flac" });
    await user.upload(input(), flac);
    await declare(user, "en");
    await user.click(uploadButton());
    await screen.findByText(`Review page for ${CASE_ID}`);
    expect(uploadAudio).toHaveBeenCalledWith(flac, { consent: true, declaredLanguage: "en" });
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
    // Declarations alone do not enable the upload
    await declare(user);
    expect(uploadButton().disabled).toBe(true);
    expect(uploadAudio).not.toHaveBeenCalled();
  });
});

describe("recording consent and declared language", () => {
  it("shows the consent unchecked and no language chosen by default", () => {
    openUpload();
    expect(consentBox().checked).toBe(false);
    expect(languageSelect().value).toBe("");
    expect(uploadButton().disabled).toBe(true);
    // The purpose is explained, and the duration limit shown
    expect(document.body.textContent).toMatch(/stores it with your name and the time/);
    expect(document.body.textContent).toMatch(/up to 10 minutes/);
  });

  it("offers exactly Hindi, English and Mixed Hindi-English", () => {
    openUpload();
    const options = [...languageSelect().options]
      .filter((option) => option.value !== "")
      .map((option) => [option.value, option.textContent]);
    expect(options).toEqual([
      ["hi", "Hindi"],
      ["en", "English"],
      ["mixed", "Mixed Hindi-English"],
    ]);
  });

  it("cannot upload without consent", async () => {
    const { user } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await user.selectOptions(languageSelect(), "en");

    expect(uploadButton().disabled).toBe(true);
    expect(screen.getByText(/Before uploading: confirm the recording consent\./)).toBeTruthy();
    await user.click(uploadButton());
    expect(uploadAudio).not.toHaveBeenCalled();
  });

  it("cannot upload without a language", async () => {
    const { user } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await user.click(consentBox());

    expect(uploadButton().disabled).toBe(true);
    expect(screen.getByText(/Before uploading: choose the language of the recording\./)).toBeTruthy();
    await user.click(uploadButton());
    expect(uploadAudio).not.toHaveBeenCalled();
  });

  it("lists everything still missing, and enables the upload once all is given", async () => {
    const { user } = openUpload();
    expect(screen.getByText(
      "Before uploading: choose a recording; confirm the recording consent; choose the language of the recording.",
    )).toBeTruthy();

    await user.upload(input(), audio("complaint.wav"));
    await declare(user, "mixed");

    expect(uploadButton().disabled).toBe(false);
    expect(screen.queryByText(/Before uploading/)).toBeNull();
  });

  it.each(["hi", "en", "mixed"])("submits the declared language %s with consent", async (language) => {
    const { user } = openUpload();
    const file = audio("complaint.wav");
    await user.upload(input(), file);
    await declare(user, language);
    await user.click(uploadButton());

    await screen.findByText(`Review page for ${CASE_ID}`);
    expect(uploadAudio).toHaveBeenCalledWith(file, { consent: true, declaredLanguage: language });
  });

  it("asks for consent again when another recording is chosen", async () => {
    const { user } = openUpload();
    await user.upload(input(), audio("first.wav"));
    await declare(user);
    expect(consentBox().checked).toBe(true);

    await user.upload(input(), audio("second.wav"));
    expect(consentBox().checked).toBe(false);
    expect(uploadButton().disabled).toBe(true);
  });

  it("shows a clear message for a file the server finds too large (413)", async () => {
    vi.mocked(uploadAudio).mockRejectedValue(
      Object.assign(new Error("Request failed with status code 413"), { status: 413 }),
    );
    const { user, router } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await declare(user);
    await user.click(uploadButton());

    await waitFor(() => expect(useStore.getState().error).toBe(
      "The file is too large to upload. Maximum size: 50MB. Nothing was stored.",
    ));
    expect(router.state.location.pathname).toBe("/upload");
    expect(useStore.getState().successMessage).toBeNull();
  });

  it("shows the server's reason for a refused recording (422)", async () => {
    vi.mocked(uploadAudio).mockRejectedValue(Object.assign(
      new Error("The recording is longer than 10 minutes. Nothing was stored."), { status: 422 },
    ));
    const { user, router } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await declare(user);
    await user.click(uploadButton());

    await waitFor(() => expect(useStore.getState().error).toBe(
      "The recording was not accepted: The recording is longer than 10 minutes. Nothing was stored.",
    ));
    expect(router.state.location.pathname).toBe("/upload");
    expect(useStore.getState().successMessage).toBeNull();
    // The officer can correct and try again
    expect(uploadButton().disabled).toBe(false);
  });

  it("does not report success when the session has ended (401)", async () => {
    vi.mocked(uploadAudio).mockRejectedValue(
      Object.assign(new Error("Authentication required."), { status: 401 }),
    );
    const { user, router } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await declare(user);
    await user.click(uploadButton());

    await waitFor(() => expect(useStore.getState().error).toBe("Authentication required."));
    expect(router.state.location.pathname).toBe("/upload");
    expect(useStore.getState().successMessage).toBeNull();
  });

  it("does not open a case page for an answer without a queued case", async () => {
    vi.mocked(uploadAudio).mockResolvedValue({ success: false });
    const { user, router } = openUpload();
    await user.upload(input(), audio("complaint.wav"));
    await declare(user);
    await user.click(uploadButton());

    await waitFor(() => expect(useStore.getState().error).toMatch(/did not confirm/));
    expect(router.state.location.pathname).toBe("/upload");
    expect(useStore.getState().successMessage).toBeNull();
  });
});
