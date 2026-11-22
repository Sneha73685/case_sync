import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import useProcessingStatus, { MAX_POLL_FAILURES, POLL_INTERVAL_MS } from "./useProcessingStatus";
import useAuth from "../store/useAuth";
import { getProcessingStatus, retryProcessing } from "../api/api";

vi.mock("../api/api", () => ({
  getProcessingStatus: vi.fn(),
  retryProcessing: vi.fn(),
}));

const CASE_ID = "33333333-0000-0000-0000-000000000003";
const at = (status, extra = {}) => ({
  case_id: CASE_ID, processing_status: status, processing_error_code: null,
  processing_error_message: null, processing_attempts: 1,
  processing_updated_at: "2026-11-22T10:00:00Z", ...extra,
});
const failure = (status, message = "failed") => Object.assign(new Error(message), { status });

// Advance fake time and let the awaited request callbacks run
const advance = (ms) => act(async () => {
  await vi.advanceTimersByTimeAsync(ms);
});

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const follow = (initial, options) =>
  renderHook((props) => useProcessingStatus(CASE_ID, props.initial, options), {
    initialProps: { initial },
  });

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  useAuth.setState({ status: "authenticated", officer: { id: "o", name: "N", badge_id: "B" } });
});

afterEach(() => {
  vi.useRealTimers();
  useAuth.getState().reset();
});

describe("polling", () => {
  it("polls every 2 seconds while the case is queued, transcribing or extracting", async () => {
    vi.mocked(getProcessingStatus)
      .mockResolvedValueOnce(at("queued"))
      .mockResolvedValueOnce(at("transcribing"))
      .mockResolvedValueOnce(at("extracting"));
    const { result } = follow(at("queued"));

    expect(POLL_INTERVAL_MS).toBe(2000);
    await advance(1999);
    expect(getProcessingStatus).not.toHaveBeenCalled();
    await advance(1);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
    expect(getProcessingStatus).toHaveBeenCalledWith(CASE_ID);
    await advance(2000);
    expect(result.current.status).toBe("transcribing");
    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(3);
    expect(result.current.status).toBe("extracting");
    expect(result.current.active).toBe(true);
  });

  it.each(["ready", "failed"])("stops when the case becomes %s, and reports it once", async (end) => {
    vi.mocked(getProcessingStatus)
      .mockResolvedValueOnce(at("extracting"))
      .mockResolvedValueOnce(at(end, end === "failed"
        ? { processing_error_code: "asr_timeout", processing_error_message: "Did not answer in time." }
        : {}));
    const onSettled = vi.fn();
    const { result } = follow(at("transcribing"), { onSettled });

    await advance(4000);
    expect(result.current.status).toBe(end);
    expect(result.current.active).toBe(false);
    await advance(20000);

    expect(getProcessingStatus).toHaveBeenCalledTimes(2);
    expect(onSettled).toHaveBeenCalledTimes(1);
    expect(onSettled).toHaveBeenCalledWith(end);
  });

  it.each([null, "ready"])("does not poll a case whose status is %s", async (status) => {
    follow(status === null ? null : at(status));
    await advance(10000);
    expect(getProcessingStatus).not.toHaveBeenCalled();
  });

  it("stops when the component unmounts", async () => {
    vi.mocked(getProcessingStatus).mockResolvedValue(at("transcribing"));
    const { unmount } = follow(at("queued"));
    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);

    unmount();
    await advance(20000);

    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
  });

  it("stops when the officer is signed out", async () => {
    vi.mocked(getProcessingStatus).mockResolvedValue(at("transcribing"));
    follow(at("queued"));
    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);

    act(() => useAuth.setState({ status: "anonymous", officer: null }));
    await advance(20000);

    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
  });

  it("stops at once when the session has ended (401)", async () => {
    vi.mocked(getProcessingStatus).mockRejectedValue(failure(401, "Authentication required."));
    follow(at("queued"));
    await advance(2000);
    await advance(60000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
  });

  it("never has two requests out at the same time", async () => {
    const slow = deferred();
    vi.mocked(getProcessingStatus).mockReturnValueOnce(slow.promise).mockResolvedValue(at("extracting"));
    follow(at("queued"));

    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
    // The answer takes 30 seconds: no further request meanwhile
    await advance(30000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);

    await act(async () => slow.resolve(at("transcribing")));
    await advance(1999);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(getProcessingStatus).toHaveBeenCalledTimes(2);
  });

  it("backs off after a failed poll and pauses after repeated failures", async () => {
    vi.mocked(getProcessingStatus).mockRejectedValue(failure(null, "Network Error"));
    const { result } = follow(at("transcribing"));

    // 2 s, then waits of 4, 8, 15 (capped) and 15 seconds
    const waits = [2000, 4000, 8000, 15000, 15000];
    for (const [index, wait] of waits.entries()) {
      await advance(wait - 1);
      expect(getProcessingStatus).toHaveBeenCalledTimes(index);
      await advance(1);
      expect(getProcessingStatus).toHaveBeenCalledTimes(index + 1);
    }
    expect(MAX_POLL_FAILURES).toBe(5);
    expect(result.current.paused).toBe(true);
    await advance(120000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(5);

    // "Check again" resumes polling
    vi.mocked(getProcessingStatus).mockResolvedValue(at("ready"));
    act(() => result.current.resume());
    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(6);
    expect(result.current.status).toBe("ready");
    expect(result.current.paused).toBe(false);
  });

  it("recovers after a single failed poll", async () => {
    vi.mocked(getProcessingStatus)
      .mockRejectedValueOnce(failure(503, "Service unavailable"))
      .mockResolvedValueOnce(at("ready"));
    const { result } = follow(at("extracting"));
    await advance(2000);
    await advance(4000);
    expect(result.current.status).toBe("ready");
    expect(result.current.paused).toBe(false);
  });
});

describe("a failed case", () => {
  const failedCase = at("failed", { processing_error_code: "asr_timeout" });

  it("fetches the fixed message once, since the case detail has none", async () => {
    vi.mocked(getProcessingStatus).mockResolvedValue(
      at("failed", { processing_error_code: "asr_timeout", processing_error_message: "Did not answer in time." }),
    );
    const { result } = follow(failedCase);
    await advance(0);

    expect(result.current.processing.processing_error_message).toBe("Did not answer in time.");
    await advance(20000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
  });

  it("retries, then polls again from queued", async () => {
    vi.mocked(getProcessingStatus)
      .mockResolvedValueOnce(at("failed", { processing_error_code: "asr_timeout", processing_error_message: "m" }))
      .mockResolvedValueOnce(at("transcribing"))
      .mockResolvedValueOnce(at("ready", { processing_attempts: 2 }));
    vi.mocked(retryProcessing).mockResolvedValue({ case_id: CASE_ID, processing_status: "queued" });
    const { result } = follow(failedCase);
    await advance(0);

    await act(async () => result.current.retry());

    expect(retryProcessing).toHaveBeenCalledWith(CASE_ID);
    expect(result.current.status).toBe("queued");
    expect(result.current.processing.processing_error_message).toBeNull();
    await advance(2000);
    expect(result.current.status).toBe("transcribing");
    await advance(2000);
    expect(result.current.status).toBe("ready");
  });

  it("retries once however often it is asked", async () => {
    const pending = deferred();
    vi.mocked(getProcessingStatus).mockResolvedValue(at("failed", { processing_error_message: "m" }));
    vi.mocked(retryProcessing).mockReturnValue(pending.promise);
    const { result } = follow(failedCase);
    await advance(0);

    act(() => {
      result.current.retry();
      result.current.retry();
    });
    expect(result.current.retrying).toBe(true);
    await act(async () => pending.resolve({ case_id: CASE_ID, processing_status: "queued" }));
    expect(retryProcessing).toHaveBeenCalledTimes(1);
  });

  it("shows why a retry was refused, and the state as stored", async () => {
    vi.mocked(getProcessingStatus)
      .mockResolvedValueOnce(at("failed", { processing_error_code: "asr_timeout", processing_error_message: "m" }))
      .mockResolvedValueOnce(at("failed", {
        processing_error_code: "audio_missing", processing_error_message: "The recording could not be found.",
      }));
    vi.mocked(retryProcessing).mockRejectedValue(failure(409, "The recording could not be found."));
    const { result } = follow(failedCase);
    await advance(0);

    await act(async () => result.current.retry());

    expect(result.current.retryError).toBe("The recording could not be found.");
    expect(result.current.processing.processing_error_code).toBe("audio_missing");
    expect(result.current.status).toBe("failed");
    await advance(20000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(2);
  });
});

describe("following the case as it is loaded", () => {
  it("takes over a newer status when the case is loaded again", async () => {
    vi.mocked(getProcessingStatus).mockResolvedValue(at("transcribing"));
    const { result, rerender } = follow(null);
    expect(result.current.status).toBeNull();

    rerender({ initial: at("queued") });
    expect(result.current.status).toBe("queued");
    await advance(2000);
    expect(getProcessingStatus).toHaveBeenCalledTimes(1);
  });
});
