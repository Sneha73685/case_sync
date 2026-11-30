import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ProcessingStatus, { PROCESSING_STAGES, PROCESSING_STAGE_TEXT } from "./ProcessingStatus";

const at = (status, extra = {}) => ({
  case_id: "c", processing_status: status, processing_error_code: null,
  processing_error_message: null, processing_attempts: 1, ...extra,
});

const show = (processing, props = {}) =>
  render(
    <ProcessingStatus
      processing={processing}
      paused={false}
      onResume={vi.fn()}
      onRetry={vi.fn()}
      retrying={false}
      retryError={null}
      {...props}
    />,
  );

describe("while the case is being processed", () => {
  it.each([
    ["queued", "Waiting to start"],
    ["transcribing", "Transcribing the recording"],
    ["extracting", "Extracting the information"],
  ])("names the %s stage", (status, label) => {
    show(at(status));

    const region = screen.getByRole("status");
    expect(region.getAttribute("aria-live")).toBe("polite");
    expect(region.textContent).toContain(`Processing the recording: ${label}`);
    expect(region.textContent).toContain(PROCESSING_STAGE_TEXT[status]);
    // The stage list marks exactly the current stage
    const current = screen.getAllByRole("listitem").filter((item) => item.getAttribute("aria-current") === "step");
    expect(current.map((item) => item.textContent)).toEqual([
      `${PROCESSING_STAGES.findIndex((s) => s.status === status) + 1}. ${label}`,
    ]);
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
  });

  it("offers to check again when the status could not be read", async () => {
    const onResume = vi.fn();
    show(at("transcribing"), { paused: true, onResume });

    expect(screen.getByRole("alert").textContent).toMatch(/could not be checked/);
    await userEvent.click(screen.getByRole("button", { name: "Check again" }));
    expect(onResume).toHaveBeenCalledTimes(1);
  });
});

describe("a failed case", () => {
  it("shows the fixed message and a Retry button", async () => {
    const onRetry = vi.fn();
    show(at("failed", {
      processing_error_code: "asr_timeout",
      processing_error_message: "The speech-to-text service did not answer in time. Retry.",
      processing_attempts: 2,
    }), { onRetry });

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("Processing failed");
    expect(alert.textContent).toContain("The speech-to-text service did not answer in time. Retry.");
    expect(alert.textContent).toContain("Attempts so far: 2");
    await userEvent.click(screen.getByRole("button", { name: "Retry processing" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("disables Retry while the retry is being sent", () => {
    show(at("failed", { processing_error_message: "m" }), { retrying: true });
    expect(screen.getByRole("button", { name: "Retrying…" }).disabled).toBe(true);
  });

  it("shows why a retry was refused", () => {
    show(at("failed", { processing_error_message: "m" }), { retryError: "Only a case whose processing failed can be retried." });
    expect(screen.getAllByRole("alert").map((a) => a.textContent).join(" ")).toContain(
      "Only a case whose processing failed can be retried.");
  });

  it("asks for the recording again instead of offering Retry when it is missing", () => {
    show(at("failed", {
      processing_error_code: "audio_missing",
      processing_error_message: "The stored recording of this case could not be found.",
    }));
    expect(screen.queryByRole("button", { name: /Retry/ })).toBeNull();
    expect(screen.getByText("Attach the recording again to process it.")).toBeTruthy();
  });

  it("still says it failed before its message has been loaded", () => {
    show(at("failed", { processing_error_code: "internal" }));
    expect(screen.getByRole("alert").textContent).toContain("Processing failed.");
  });
});

describe("nothing to show", () => {
  it.each([[null], [at(null)], [at("ready")]])("renders nothing for %j", (processing) => {
    const { container } = show(processing);
    expect(container.textContent).toBe("");
  });
});
