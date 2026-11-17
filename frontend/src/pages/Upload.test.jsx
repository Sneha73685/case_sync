import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Upload from "./Upload";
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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(uploadAudio).mockResolvedValue({
    case_id: CASE_ID,
    transcript: "Statement",
    detected_language: "en",
    audio_filename: "complaint.wav",
  });
  vi.mocked(extractEntities).mockResolvedValue({ entities: {} });
  vi.mocked(generateFIR).mockResolvedValue({ fir_content: "FIR", status: "DRAFT" });
});

describe("legacy audio-first upload", () => {
  it("still creates a case from audio and runs the whole chain", async () => {
    const user = userEvent.setup();
    renderRoute("/", <Upload />);

    expect(screen.getByRole("heading", { name: "Upload Audio Recording" })).toBeTruthy();
    await user.upload(
      document.getElementById("audio-upload"),
      new File(["sound"], "complaint.wav", { type: "audio/wav" }),
    );
    await user.click(screen.getByRole("button", { name: "Process Audio & Generate FIR" }));

    expect(await screen.findByText(`Review page for ${CASE_ID}`, {}, { timeout: 3000 })).toBeTruthy();
    expect(uploadAudio).toHaveBeenCalledTimes(1);
    // The case-specific route is used only for registered cases
    expect(uploadAudioToCase).not.toHaveBeenCalled();
    expect(extractEntities).toHaveBeenCalledWith(CASE_ID);
    // No registration exists, so nothing extra is sent for the draft
    expect(generateFIR).toHaveBeenCalledWith(CASE_ID);
  });
});
