import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import api, {
  formatValidationErrors,
  getCaseDetail,
  registerCase,
  toApiError,
  updateRegistration,
  uploadAudioToCase,
} from "./api";

const PERSONAL = {
  complainant_name: "Ramesh Kumar Singh",
  complainant_phone: "+91 98765 43210",
  incident_description: "He snatched my bag near the temple",
};

// An axios-shaped failure with the given HTTP response
function httpError(status, data, config = { method: "post", url: "/review/cases" }) {
  const error = new Error(`Request failed with status code ${status}`);
  error.config = config;
  error.response = { status, data, config };
  error.isAxiosError = true;
  return error;
}

// Answer every request through the axios instance with `respond(config)`
function useAdapter(respond) {
  api.defaults.adapter = async (config) => respond(config);
}

const originalAdapter = api.defaults.adapter;
let consoleError;
let consoleLog;

beforeEach(() => {
  consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
  consoleLog = vi.spyOn(console, "log").mockImplementation(() => {});
});

afterEach(() => {
  api.defaults.adapter = originalAdapter;
  vi.restoreAllMocks();
});

// Everything written to the console, as one string
const consoleText = () =>
  [...consoleError.mock.calls, ...consoleLog.mock.calls]
    .flat()
    .map((arg) => (typeof arg === "string" ? arg : JSON.stringify(arg) ?? String(arg)))
    .join("\n");

describe("error formatting", () => {
  it("keeps a string detail as the message", async () => {
    const error = await toApiError(httpError(404, { detail: "Case not found" }));
    expect(error.message).toBe("Case not found");
    expect(error.status).toBe(404);
    expect(error.fieldErrors).toEqual({});
  });

  it("uses the generic error's message", async () => {
    const error = await toApiError(
      httpError(500, { success: false, message: "An internal server error occurred.", detail: null }),
    );
    expect(error.message).toBe("An internal server error occurred.");
    expect(error.status).toBe(500);
  });

  it("falls back to the transport message when there is no response", async () => {
    const failure = new Error("timeout of 300000ms exceeded");
    failure.config = { method: "post", url: "/upload/audio/x" };
    const error = await toApiError(failure);
    expect(error.message).toBe("timeout of 300000ms exceeded");
    expect(error.status).toBeNull();
  });

  it("reads a JSON error delivered as a Blob (file downloads)", async () => {
    const json = JSON.stringify({ detail: "FIR draft not found. Please generate FIR first." });
    const blob = new Blob([json]);
    // jsdom's Blob lacks text(), which every browser's Blob has
    blob.text = async () => json;
    const error = await toApiError(httpError(404, blob));
    expect(error.message).toBe("FIR draft not found. Please generate FIR first.");
  });

  it("turns a FastAPI 422 list into field messages without the submitted values", async () => {
    const detail = [
      {
        type: "value_error",
        loc: ["body", "complainant_phone"],
        msg: "Value error, must contain only digits, an optional leading +, spaces and hyphens",
        input: PERSONAL.complainant_phone,
      },
      {
        type: "value_error",
        loc: ["body", "complainant_name"],
        msg: "Value error, must not be blank",
        input: "   ",
      },
      {
        type: "extra_forbidden",
        loc: ["body", "registered_at"],
        msg: "Extra inputs are not permitted",
        input: "2026-01-01",
      },
    ];
    const error = await toApiError(httpError(422, { detail }));

    expect(error.status).toBe(422);
    expect(error.fieldErrors).toEqual({
      complainant_phone: "must contain only digits, an optional leading +, spaces and hyphens",
      complainant_name: "must not be blank",
      registered_at: "Extra inputs are not permitted",
    });
    expect(error.message).toBe(
      "Complainant phone: must contain only digits, an optional leading +, spaces and hyphens; " +
        "Complainant name: must not be blank; Registered at: Extra inputs are not permitted",
    );
    expect(error.message).not.toContain(PERSONAL.complainant_phone);
  });

  it("handles errors about the whole body and malformed items", () => {
    expect(
      formatValidationErrors([
        { loc: ["body"], msg: "Input should be a valid dictionary", input: "x" },
        null,
        { loc: ["body", "x"] },
      ]),
    ).toEqual({ message: "Input should be a valid dictionary", fieldErrors: {} });
    expect(formatValidationErrors([]).message).toBe("The request was not valid.");
  });

  it("names a query parameter by its name", () => {
    const { fieldErrors } = formatValidationErrors([
      { loc: ["query", "status"], msg: "Input should be 'DRAFT'", input: "x" },
    ]);
    expect(fieldErrors).toEqual({ status: "Input should be 'DRAFT'" });
  });
});

describe("the response interceptor", () => {
  it("rejects with the formatted error and logs only method, URL and status", async () => {
    useAdapter((config) => {
      throw httpError(
        422,
        {
          detail: [
            {
              loc: ["body", "complainant_phone"],
              msg: "Value error, must contain only digits, an optional leading +, spaces and hyphens",
              input: PERSONAL.complainant_phone,
            },
          ],
        },
        config,
      );
    });

    const failure = registerCase(PERSONAL);
    await expect(failure).rejects.toMatchObject({
      status: 422,
      fieldErrors: { complainant_phone: expect.any(String) },
    });

    const logged = consoleText();
    expect(logged).toContain("POST /review/cases");
    expect(logged).toContain("422");
    for (const value of Object.values(PERSONAL)) expect(logged).not.toContain(value);
    expect(logged).not.toContain("detail");
  });

  it("does not log the body of a 500 or of a string-detail error", async () => {
    useAdapter((config) => {
      throw httpError(409, { detail: `Conflict for ${PERSONAL.complainant_name}` }, config);
    });
    await expect(updateRegistration("c1", PERSONAL)).rejects.toThrow(PERSONAL.complainant_name);
    expect(consoleText()).not.toContain(PERSONAL.complainant_name);
    expect(consoleText()).toContain("PATCH /review/case/c1");
  });
});

describe("registration requests", () => {
  it("registers with a JSON POST to /review/cases", async () => {
    let seen;
    useAdapter((config) => {
      seen = config;
      return { status: 201, data: { id: "c1" }, headers: {}, config };
    });
    await expect(registerCase({ complainant_name: "A", police_station: "B" })).resolves.toEqual({ id: "c1" });
    expect(seen.method).toBe("post");
    expect(seen.url).toBe("/review/cases");
    expect(JSON.parse(seen.data)).toEqual({ complainant_name: "A", police_station: "B" });
    // Personal data never travels in the URL
    expect(seen.params).toBeUndefined();
  });

  it("updates with a PATCH carrying only the given fields", async () => {
    let seen;
    useAdapter((config) => {
      seen = config;
      return { status: 200, data: { id: "c1" }, headers: {}, config };
    });
    await updateRegistration("c1", { district: null });
    expect(seen.method).toBe("patch");
    expect(seen.url).toBe("/review/case/c1");
    expect(JSON.parse(seen.data)).toEqual({ district: null });
  });

  it("uploads a recording to the case's own route with the long timeout", async () => {
    let seen;
    useAdapter((config) => {
      seen = config;
      return { status: 200, data: { case_id: "c1" }, headers: {}, config };
    });
    const file = new File(["x"], "statement.flac", { type: "audio/flac" });
    await uploadAudioToCase("c1", file);
    expect(seen.method).toBe("post");
    expect(seen.url).toBe("/upload/audio/c1");
    expect(seen.data).toBeInstanceOf(FormData);
    expect(seen.data.get("file").name).toBe("statement.flac");
    expect(seen.timeout).toBe(300000);
  });

  it("leaves existing calls unchanged", async () => {
    let seen;
    useAdapter((config) => {
      seen = config;
      return { status: 200, data: { case: {} }, headers: {}, config };
    });
    await getCaseDetail("c1");
    expect(seen.url).toBe("/review/case/c1");
  });
});
