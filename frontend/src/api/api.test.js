import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import api, {
  DECLARED_LANGUAGES,
  approveFields,
  downloadPDF,
  getApprovalPreview,
  getFieldReview,
  recordFieldDecision,
  reextractFields,
  PERSON_ORIGINS,
  PERSON_ROLES,
  addPerson,
  assignPersonRole,
  confirmPerson,
  deletePerson,
  extractEntities,
  formatValidationErrors,
  getCaseDetail,
  getPeople,
  getPerson,
  getTranscript,
  getTranscriptVersions,
  generateFIR,
  getCurrentOfficer,
  getProcessingStatus,
  login,
  logout,
  setUnauthorizedHandler,
  updateCaseStatus,
  importExtractedPeople,
  regenerateFIR,
  registerCase,
  retryProcessing,
  uploadAudio,
  removePersonRole,
  renamePerson,
  toApiError,
  updateRegistration,
  updateTranscript,
  uploadAudioToCase,
} from "./api";
import { DECLARED_LANGUAGE_OPTIONS } from "../components/RecordingDeclarations";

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
    await uploadAudioToCase("c1", file, { consent: true, declaredLanguage: "hi" });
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


// ============== Transcript and people APIs ==============

const CASE = "11111111-2222-3333-4444-555555555555";
const PERSON = "66666666-7777-8888-9999-000000000000";
const NAME = "Meera Iyer";
const LABEL = "Desk Officer Sharma";
const STATEMENT = "My name is Asha Verma. I saw Mr. Ravi Kumar near the market.";

// Record each request and answer it with `data` (and `status`)
function recordRequests(data = {}, status = 200) {
  const seen = [];
  useAdapter((config) => {
    seen.push(config);
    return { status, data, headers: {}, config };
  });
  return seen;
}

// The body as the backend receives it: JSON text parsed, nothing for no body
const sentBody = (config) => (config.data === undefined ? undefined : JSON.parse(config.data));

const PERSON_RESPONSE = {
  id: PERSON, case_id: CASE, name: NAME, origin: "OFFICER_ADDED",
  extracted_from_transcript_id: null, roles: ["WITNESS"],
  confirmed_against_transcript_id: null, confirmed_at: null, confirmed_by_label: null,
  confirmed_by_identity_assurance: null, is_confirmation_current: false, is_stale: false,
  created_at: "2026-11-18T10:00:00Z", updated_at: "2026-11-18T10:00:00Z",
};

describe("transcript requests", () => {
  it("corrects a transcript with multipart form fields: text and base_version", async () => {
    const seen = recordRequests({ version_number: 3, version_created: true });

    await expect(updateTranscript(CASE, STATEMENT, 2)).resolves.toEqual({
      version_number: 3, version_created: true,
    });

    const [config] = seen;
    expect(config.method).toBe("put");
    expect(config.url).toBe(`/upload/transcript/${CASE}`);
    // Still FormData when it reaches the adapter: not converted to JSON
    expect(config.data).toBeInstanceOf(FormData);
    expect(config.headers["Content-Type"]).toBe("multipart/form-data");
    expect([...config.data.keys()]).toEqual(["text", "base_version"]);
    expect(config.data.get("text")).toBe(STATEMENT);
    expect(config.data.get("base_version")).toBe("2");
    expect(config.params).toBeUndefined();
  });

  it("sends the optional author label and reason only when given", async () => {
    const seen = recordRequests({});

    await updateTranscript(CASE, STATEMENT, 1, { authorLabel: LABEL, reason: "Name misheard" });
    await updateTranscript(CASE, STATEMENT, 1, { authorLabel: null, reason: undefined });

    expect([...seen[0].data.keys()]).toEqual(["text", "base_version", "author_label", "reason"]);
    expect(seen[0].data.get("author_label")).toBe(LABEL);
    expect(seen[0].data.get("reason")).toBe("Name misheard");
    expect([...seen[1].data.keys()]).toEqual(["text", "base_version"]);
  });

  it("leaves base_version out when it is not given, so the backend reports it", async () => {
    const seen = recordRequests({});
    await updateTranscript(CASE, STATEMENT);
    expect([...seen[0].data.keys()]).toEqual(["text"]);
  });

  it("propagates a stale-version 409 without logging the text", async () => {
    useAdapter((config) => {
      throw httpError(409, {
        detail: "The transcript has changed since the version this correction was based on. "
          + "Nothing was stored. Reload the current version and correct that.",
      }, config);
    });

    const failure = updateTranscript(CASE, STATEMENT, 1, { authorLabel: LABEL });

    await expect(failure).rejects.toMatchObject({ status: 409 });
    await expect(failure).rejects.toThrow("Nothing was stored");
    expect(consoleText()).toContain(`PUT /upload/transcript/${CASE}`);
    for (const value of [STATEMENT, LABEL, "Asha"]) expect(consoleText()).not.toContain(value);
  });

  it("lists the version history with a GET", async () => {
    const history = { case_id: CASE, current_version: 2, total: 2, versions: [] };
    const seen = recordRequests(history);

    await expect(getTranscriptVersions(CASE)).resolves.toEqual(history);
    expect(seen[0].method).toBe("get");
    expect(seen[0].url).toBe(`/upload/transcript/${CASE}/versions`);
    expect(seen[0].data).toBeUndefined();
  });

  it("leaves reading the transcript unchanged", async () => {
    const seen = recordRequests({});
    await getTranscript(CASE);
    expect(seen[0].method).toBe("get");
    expect(seen[0].url).toBe(`/upload/transcript/${CASE}`);
  });
});

describe("people constants", () => {
  it("lists exactly the backend's roles and origins, in the backend's order", () => {
    // backend/schemas/schemas.py: PersonRoleEnum and PersonOriginEnum
    expect(PERSON_ROLES).toEqual(["COMPLAINANT", "VICTIM", "ACCUSED", "SUSPECT", "WITNESS", "OTHER"]);
    expect(PERSON_ORIGINS).toEqual(["EXTRACTED", "OFFICER_ADDED"]);
    expect(Object.isFrozen(PERSON_ROLES)).toBe(true);
    expect(Object.isFrozen(PERSON_ORIGINS)).toBe(true);
  });
});

describe("people requests", () => {
  const cases = [
    ["getPeople", () => getPeople(CASE), "get", `/people/${CASE}`, undefined],
    ["getPerson", () => getPerson(CASE, PERSON), "get", `/people/${CASE}/${PERSON}`, undefined],
    ["addPerson", () => addPerson(CASE, NAME), "post", `/people/${CASE}`, { name: NAME }],
    ["importExtractedPeople", () => importExtractedPeople(CASE), "post", `/people/${CASE}/import`, undefined],
    ["renamePerson", () => renamePerson(CASE, PERSON, NAME), "put", `/people/${CASE}/${PERSON}`, { name: NAME }],
    ["deletePerson", () => deletePerson(CASE, PERSON), "delete", `/people/${CASE}/${PERSON}`, undefined],
    ["assignPersonRole", () => assignPersonRole(CASE, PERSON, "WITNESS"), "post",
      `/people/${CASE}/${PERSON}/roles`, { role: "WITNESS" }],
    ["removePersonRole", () => removePersonRole(CASE, PERSON, "WITNESS"), "delete",
      `/people/${CASE}/${PERSON}/roles/WITNESS`, undefined],
    ["confirmPerson", () => confirmPerson(CASE, PERSON, LABEL), "post",
      `/people/${CASE}/${PERSON}/confirm`, { confirmed_by_label: LABEL }],
  ];

  it.each(cases)("%s sends exactly the method, URL and body", async (_name, call, method, url, body) => {
    const seen = recordRequests({});

    await call();

    expect(seen).toHaveLength(1);
    expect(seen[0].method).toBe(method);
    expect(seen[0].url).toBe(url);
    expect(sentBody(seen[0])).toEqual(body);
    expect(seen[0].params).toBeUndefined();
  });

  it.each(cases)("%s resolves with response.data", async (_name, call) => {
    const data = { ...PERSON_RESPONSE, marker: "response data" };
    recordRequests(data, 201);
    await expect(call()).resolves.toEqual(data);
  });

  it("imports with no request body at all", async () => {
    const seen = recordRequests({ created_count: 0 });
    await importExtractedPeople(CASE);
    expect(seen[0].data).toBeUndefined();
  });

  it("confirms with only the label, and with a null label when none is given", async () => {
    const seen = recordRequests(PERSON_RESPONSE);

    await confirmPerson(CASE, PERSON);
    await confirmPerson(CASE, PERSON, null);

    for (const config of seen) {
      expect(sentBody(config)).toEqual({ confirmed_by_label: null });
      expect(Object.keys(sentBody(config))).toEqual(["confirmed_by_label"]);
    }
  });

  it("renames with PUT, never PATCH", async () => {
    const seen = recordRequests(PERSON_RESPONSE);
    await renamePerson(CASE, PERSON, NAME);
    expect(seen[0].method).toBe("put");
  });

  it("sends no server-controlled field, whatever the arguments", async () => {
    const seen = recordRequests(PERSON_RESPONSE);
    const extra = { origin: "EXTRACTED", extracted_from_transcript_id: "t1", confirmed_at: "x" };

    await addPerson(CASE, NAME, extra);
    await renamePerson(CASE, PERSON, NAME, extra);
    await assignPersonRole(CASE, PERSON, "VICTIM", extra);
    await confirmPerson(CASE, PERSON, LABEL, extra);
    await importExtractedPeople(CASE, extra);

    expect(seen.map(sentBody)).toEqual([
      { name: NAME }, { name: NAME }, { role: "VICTIM" }, { confirmed_by_label: LABEL }, undefined,
    ]);
  });

  it("encodes every path segment", async () => {
    const seen = recordRequests(PERSON_RESPONSE);

    await removePersonRole("case/../x", "p?q#r", "WITNESS/../ACCUSED");
    await getPerson("a b", "c%d");

    expect(seen[0].url).toBe("/people/case%2F..%2Fx/p%3Fq%23r/roles/WITNESS%2F..%2FACCUSED");
    expect(seen[1].url).toBe("/people/a%20b/c%25d");
  });

  it("never puts a name or label in the URL", async () => {
    const seen = recordRequests(PERSON_RESPONSE);

    await addPerson(CASE, NAME);
    await renamePerson(CASE, PERSON, NAME);
    await confirmPerson(CASE, PERSON, LABEL);

    for (const config of seen) {
      expect(config.url).not.toContain("Meera");
      expect(config.url).not.toContain("Sharma");
      expect(config.params).toBeUndefined();
    }
  });
});

describe("people errors", () => {
  it.each([
    [400, "This case is approved and can no longer be changed.", () => addPerson(CASE, NAME)],
    [404, "Person not found for this case", () => getPerson(CASE, PERSON)],
    [409, "The extracted information was not extracted from the current transcript version "
      + "(or its source is unknown). Re-extract it from the current transcript, then import "
      + "the people. Nothing was changed.", () => importExtractedPeople(CASE)],
    [409, "The name of an extracted person is the name the extraction found and cannot be "
      + "changed. Add the person under the correct name instead. Nothing was changed.",
    () => renamePerson(CASE, PERSON, NAME)],
    [409, "The person already has the role WITNESS. Nothing was changed.",
      () => assignPersonRole(CASE, PERSON, "WITNESS")],
    [409, "The transcript was changed while this request was being stored. Nothing was "
      + "changed. Reload the case and try again.", () => confirmPerson(CASE, PERSON, LABEL)],
    [404, "The person does not have the role VICTIM", () => removePersonRole(CASE, PERSON, "VICTIM")],
  ])("propagates a %i with the backend's message", async (status, detail, call) => {
    useAdapter((config) => {
      throw httpError(status, { detail }, config);
    });

    const failure = call();

    await expect(failure).rejects.toMatchObject({ status, message: detail, fieldErrors: {} });
  });

  it("turns a 422 for the name into fieldErrors.name without the submitted name", async () => {
    useAdapter((config) => {
      throw httpError(422, {
        detail: [{
          type: "value_error", loc: ["body", "name"],
          msg: "Value error, must not contain control characters", input: NAME,
        }],
      }, config);
    });

    const failure = addPerson(CASE, NAME);

    await expect(failure).rejects.toMatchObject({
      status: 422,
      fieldErrors: { name: "must not contain control characters" },
      message: "Name: must not contain control characters",
    });
    await expect(failure).rejects.not.toThrow(NAME);
  });

  it("turns a 422 for an invalid role into fieldErrors.role", async () => {
    useAdapter((config) => {
      throw httpError(422, {
        detail: [{ type: "enum", loc: ["body", "role"], msg: "Input should be 'COMPLAINANT', ...", input: "X" }],
      }, config);
    });
    await expect(assignPersonRole(CASE, PERSON, "X")).rejects.toMatchObject({
      status: 422, fieldErrors: { role: "Input should be 'COMPLAINANT', ..." },
    });
  });

  it("logs only method, URL and status: never names, labels or response bodies", async () => {
    useAdapter((config) => {
      throw httpError(409, { detail: `Conflict about ${NAME} confirmed by ${LABEL}` }, config);
    });

    await expect(confirmPerson(CASE, PERSON, LABEL)).rejects.toThrow(NAME);
    await expect(renamePerson(CASE, PERSON, NAME)).rejects.toMatchObject({ status: 409 });

    const logged = consoleText();
    expect(logged).toContain(`POST /people/${CASE}/${PERSON}/confirm`);
    expect(logged).toContain(`PUT /people/${CASE}/${PERSON}`);
    expect(logged).toContain("409");
    for (const value of [NAME, LABEL, "Conflict", "detail"]) expect(logged).not.toContain(value);
  });
});

describe("entity extraction", () => {
  // The backend validates an optional JSON object body: a literal JSON null
  // is refused with 422 ("Input should be a valid dictionary or object...")
  // before extraction runs. An empty object reaches the handler.
  it("posts an empty JSON object, never null, with the long timeout", async () => {
    const seen = recordRequests({ success: true, case_id: CASE });

    await extractEntities(CASE);

    expect(seen).toHaveLength(1);
    expect(seen[0].method).toBe("post");
    expect(seen[0].url).toBe(`/ner/extract/${CASE}`);
    expect(seen[0].data).toBe("{}");
    expect(sentBody(seen[0])).toEqual({});
    expect(seen[0].timeout).toBe(300000);
  });
});

describe("FIR regeneration", () => {
  const OVERRIDES = {
    complainant_name: "Asha Verma",
    complainant_address: "12 Park Road",
    police_station: "Civil Lines",
  };

  it("posts the overrides to /fir/regenerate/{case_id} in the body", async () => {
    const seen = recordRequests({ success: true, case_id: CASE, status: "DRAFT" });

    await expect(regenerateFIR(CASE, OVERRIDES)).resolves.toEqual({
      success: true, case_id: CASE, status: "DRAFT",
    });

    expect(seen[0].method).toBe("post");
    expect(seen[0].url).toBe(`/fir/regenerate/${CASE}`);
    expect(sentBody(seen[0])).toEqual(OVERRIDES);
    expect(seen[0].params).toBeUndefined();
  });

  it("sends an empty body without overrides, as generation does", async () => {
    const seen = recordRequests({});
    await regenerateFIR(CASE);
    await generateFIR(CASE);
    expect(sentBody(seen[0])).toEqual({});
    expect(sentBody(seen[1])).toEqual({});
    expect(seen[1].url).toBe(`/fir/generate/${CASE}`);
  });

  it("encodes the case ID and never puts personal data in the URL", async () => {
    const seen = recordRequests({});
    await regenerateFIR("a/b", OVERRIDES);
    expect(seen[0].url).toBe("/fir/regenerate/a%2Fb");
    for (const value of Object.values(OVERRIDES)) expect(seen[0].url).not.toContain(value);
  });

  it.each([
    [409, "The extracted information was not extracted from the current transcript version "
      + "(or its source is unknown). Re-extract it from the current transcript, then generate "
      + "the FIR draft. Nothing was changed."],
    [400, "This case is approved and can no longer be changed."],
    [404, "Entities not found. Please run entity extraction first."],
  ])("propagates a %i with the backend's message, logging no personal data", async (status, detail) => {
    useAdapter((config) => {
      throw httpError(status, { detail }, config);
    });

    await expect(regenerateFIR(CASE, OVERRIDES)).rejects.toMatchObject({ status, message: detail });

    const logged = consoleText();
    expect(logged).toContain(`POST /fir/regenerate/${CASE}`);
    expect(logged).toContain(String(status));
    for (const value of Object.values(OVERRIDES)) expect(logged).not.toContain(value);
    expect(logged).not.toContain("detail");
  });
});

describe("authentication", () => {
  const OFFICER = { id: "o-1", badge_id: "MH-1234", name: "Asha Inspector", police_station: "P.S." };
  const refused = (status, url, method = "get") => () => {
    throw httpError(status, { detail: "Authentication required. Please sign in." }, { method, url });
  };

  afterEach(() => setUnauthorizedHandler(null));

  it("signs in with the badge ID and password as JSON", async () => {
    const seen = recordRequests(OFFICER);

    expect(await login("MH-1234", "synthetic-password")).toEqual(OFFICER);

    expect(seen).toHaveLength(1);
    expect(seen[0].method).toBe("post");
    expect(seen[0].url).toBe("/auth/login");
    expect(sentBody(seen[0])).toEqual({ badge_id: "MH-1234", password: "synthetic-password" });
  });

  it("never writes the password to the console", async () => {
    useAdapter(refused(401, "/auth/login", "post"));
    await expect(login("MH-1234", "synthetic-password")).rejects.toThrow();
    expect(consoleText()).not.toContain("synthetic-password");
  });

  it("signs out with POST /auth/logout and reads the officer from GET /auth/me", async () => {
    const seen = recordRequests(OFFICER);

    await logout();
    expect(await getCurrentOfficer()).toEqual(OFFICER);

    expect(seen.map((config) => [config.method, config.url])).toEqual([
      ["post", "/auth/logout"], ["get", "/auth/me"],
    ]);
  });

  it("sends no officer name with a status change", async () => {
    const seen = recordRequests({});

    await updateCaseStatus(CASE, "APPROVED", "Checked.");

    expect(seen[0].url).toBe(`/review/status/${CASE}`);
    expect(sentBody(seen[0])).toEqual({ status: "APPROVED", notes: "Checked." });
  });

  it("reports a request refused with 401 to the registered handler", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    useAdapter(refused(401, `/review/case/${CASE}`));

    await expect(getCaseDetail(CASE)).rejects.toMatchObject({
      status: 401, message: "Authentication required. Please sign in.",
    });
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("does not treat a failed sign-in as an ended session", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    useAdapter(() => {
      throw httpError(401, { detail: "Sign-in failed. Check the badge ID and password." },
        { method: "post", url: "/auth/login" });
    });

    await expect(login("MH-1234", "wrong")).rejects.toMatchObject({
      status: 401, message: "Sign-in failed. Check the badge ID and password.",
    });
    expect(handler).not.toHaveBeenCalled();
  });

  it.each([403, 404, 500])("does not end the session on HTTP %s", async (status) => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    useAdapter(refused(status, `/review/case/${CASE}`));

    await expect(getCaseDetail(CASE)).rejects.toMatchObject({ status });
    expect(handler).not.toHaveBeenCalled();
  });
});

describe("background processing", () => {
  const ACCEPTED = { success: true, message: "Recording stored.", case_id: CASE, processing_status: "queued" };
  const DECLARED = { consent: true, declaredLanguage: "en" };

  afterEach(() => setUnauthorizedHandler(null));

  it("uploads a new recording and returns the 202 answer as it is", async () => {
    const seen = recordRequests(ACCEPTED, 202);
    const file = new File(["sound"], "statement.wav");

    expect(await uploadAudio(file, DECLARED)).toEqual(ACCEPTED);

    expect(seen[0].method).toBe("post");
    expect(seen[0].url).toBe("/upload/audio");
    expect(seen[0].data).toBeInstanceOf(FormData);
    // The limit covers sending the file only: the answer does not wait for transcription
    expect(seen[0].timeout).toBe(300000);
  });

  it("attaches a recording to a case and returns the 202 answer as it is", async () => {
    const seen = recordRequests(ACCEPTED, 202);

    expect(await uploadAudioToCase(CASE, new File(["sound"], "statement.wav"), DECLARED)).toEqual(ACCEPTED);

    expect(seen[0].url).toBe(`/upload/audio/${CASE}`);
  });

  it("reads the processing status of a case", async () => {
    const body = {
      case_id: CASE, processing_status: "failed", processing_error_code: "asr_timeout",
      processing_error_message: "Did not answer in time.", processing_attempts: 1,
      processing_updated_at: "2026-11-22T10:00:00Z",
    };
    const seen = recordRequests(body);

    expect(await getProcessingStatus(CASE)).toEqual(body);

    expect(seen.map((config) => [config.method, config.url])).toEqual([["get", `/cases/${CASE}/processing`]]);
  });

  it("retries a failed case with POST", async () => {
    const seen = recordRequests(ACCEPTED, 202);

    expect(await retryProcessing(CASE)).toEqual(ACCEPTED);

    expect(seen.map((config) => [config.method, config.url])).toEqual([["post", `/cases/${CASE}/retry`]]);
    expect(sentBody(seen[0])).toEqual({});
  });

  it("encodes the case ID in the new routes", async () => {
    const seen = recordRequests({});
    await getProcessingStatus("a/b?c");
    await retryProcessing("a/b?c");
    expect(seen.map((config) => config.url)).toEqual(["/cases/a%2Fb%3Fc/processing", "/cases/a%2Fb%3Fc/retry"]);
  });

  it("still ends the session when a status check is refused with 401", async () => {
    const handler = vi.fn();
    setUnauthorizedHandler(handler);
    useAdapter(() => {
      throw httpError(401, { detail: "Authentication required." }, { method: "get", url: `/cases/${CASE}/processing` });
    });

    await expect(getProcessingStatus(CASE)).rejects.toMatchObject({ status: 401 });
    expect(handler).toHaveBeenCalledTimes(1);
  });
});

describe("recording declarations in uploads", () => {
  const ACCEPTED = { success: true, message: "", case_id: CASE, processing_status: "queued" };
  const file = () => new File(["sound"], "statement.wav");
  const uploads = [
    ["a new recording", (declarations) => uploadAudio(file(), declarations)],
    ["a recording attached to a case", (declarations) => uploadAudioToCase(CASE, file(), declarations)],
  ];

  afterEach(() => setUnauthorizedHandler(null));

  it("accepts the same language values as the form offers", () => {
    expect(DECLARED_LANGUAGES).toEqual(["hi", "en", "mixed"]);
    expect(DECLARED_LANGUAGE_OPTIONS.map((option) => option.value)).toEqual([...DECLARED_LANGUAGES]);
  });

  describe.each(uploads)("for %s", (_name, upload) => {
    it.each(["hi", "en", "mixed"])("sends consent=true and declared_language=%s as form fields", async (language) => {
      const seen = recordRequests(ACCEPTED, 202);

      expect(await upload({ consent: true, declaredLanguage: language })).toEqual(ACCEPTED);

      const body = seen[0].data;
      expect(body).toBeInstanceOf(FormData);
      expect(body.get("file").name).toBe("statement.wav");
      expect(body.get("consent")).toBe("true");
      expect(body.get("declared_language")).toBe(language);
      expect([...body.keys()].sort()).toEqual(["consent", "declared_language", "file"]);
      // Only a hint that keeps axios from sending JSON; no boundary is set
      // here (in the browser axios drops it and the browser adds its own)
      expect(seen[0].headers["Content-Type"]).toBe("multipart/form-data");
    });

    it.each([
      ["without consent", { declaredLanguage: "hi" }],
      ["with consent false", { consent: false, declaredLanguage: "hi" }],
      ["with consent given as text", { consent: "true", declaredLanguage: "hi" }],
      ["without a language", { consent: true }],
      ["with an unknown language", { consent: true, declaredLanguage: "fr" }],
      ["without declarations", undefined],
    ])("sends nothing %s", async (_case, declarations) => {
      const seen = recordRequests(ACCEPTED, 202);
      await expect(upload(declarations)).rejects.toThrow(/Nothing was sent/);
      expect(seen).toEqual([]);
    });

    it.each([
      [413, { detail: "File too large. Maximum size: 50 MB. Nothing was stored." }],
      [422, { detail: "The recording is longer than the 10-minute limit. Nothing was stored." }],
    ])("rejects with the status and the server's message for %s", async (status, data) => {
      useAdapter((config) => {
        throw httpError(status, data, config);
      });
      await expect(upload({ consent: true, declaredLanguage: "hi" })).rejects.toMatchObject({
        status, message: data.detail,
      });
    });

    it("still ends the session when the upload is refused with 401", async () => {
      const handler = vi.fn();
      setUnauthorizedHandler(handler);
      useAdapter((config) => {
        throw httpError(401, { detail: "Authentication required." }, config);
      });

      await expect(upload({ consent: true, declaredLanguage: "en" })).rejects.toMatchObject({ status: 401 });
      expect(handler).toHaveBeenCalledTimes(1);
    });
  });
});

// ============== Field review (C12) and the approval flow ==============

describe("field review requests", () => {
  const CASE = "11111111-2222-3333-4444-555555555555";

  it("reads, decides, re-extracts, previews and approves on the field routes only", async () => {
    const seen = [];
    useAdapter(async (config) => {
      seen.push([config.method, config.url, config.data ? JSON.parse(config.data) : undefined, config.timeout]);
      return { status: 200, data: { ok: config.url }, headers: {}, config };
    });
    const decision = { field_id: "IIF1.06A.INF_NAME", action: "accept", source_transcript_id: "t1",
      expected_revision: null, candidate_id: "c".repeat(64) };

    await getFieldReview(CASE);
    await recordFieldDecision(CASE, decision);
    await reextractFields(CASE);
    await getApprovalPreview(CASE);
    await approveFields(CASE, "a".repeat(64));

    expect(seen.map(([m, u]) => [m, u])).toEqual([
      ["get", `/fields/${CASE}`],
      ["post", `/fields/${CASE}/decisions`],
      ["post", `/fields/${CASE}/reextract`],
      ["get", `/fields/${CASE}/approval`],
      ["post", `/fields/${CASE}/approve`],
    ]);
    expect(seen[1][2]).toEqual(decision);
    expect(seen[2][3]).toBe(300000); // re-extraction may load the language model
    // The approval sends the server's hash and nothing else (no officer, no values)
    expect(seen[4][2]).toEqual({ content_sha256: "a".repeat(64) });
    // Approval never goes through the draft status route
    expect(seen.some(([, u]) => u.startsWith("/review/status"))).toBe(false);
  });

  it("keeps a structured refusal (field approval not ready) and shows its message", async () => {
    const detail = { message: "The fields cannot be approved yet. Nothing was changed.",
      blocked_by: ["undecided_fields"], undecided: [{ field_id: "IIF1.01.DISTRICT", label: "District" }],
      needs_review: [] };
    const error = await toApiError(httpError(422, { detail }));
    expect(error.message).toBe(detail.message);
    expect(error.status).toBe(422);
    expect(error.detail).toEqual(detail);
  });

  it("a plain refusal has no structured detail", async () => {
    const error = await toApiError(httpError(409, { detail: "Reload the fields." }));
    expect(error.detail).toBe(null);
    expect(error.message).toBe("Reload the fields.");
  });
});

describe("PDF download", () => {
  it("reports which document the server produced", async () => {
    globalThis.URL.createObjectURL = vi.fn(() => "blob:x");
    globalThis.URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    useAdapter(async (config) => ({
      status: 200, data: new Blob(["%PDF"]), config,
      headers: { "content-disposition": "attachment; filename=FIR_x.pdf",
        "x-casesync-document": "approved-snapshot" },
    }));
    const result = await downloadPDF("11111111-2222-3333-4444-555555555555");
    expect(result).toEqual({ success: true, filename: "FIR_x.pdf", document: "approved-snapshot" });
    click.mockRestore();
  });

  it("shows the server's refusal of an approved case without a snapshot", async () => {
    const body = { detail: "This case is approved but has no approved FIR snapshot, so an approved FIR PDF cannot be produced." };
    useAdapter((config) => {
      throw httpError(409, body, config);
    });
    await expect(downloadPDF("11111111-2222-3333-4444-555555555555")).rejects.toMatchObject({
      status: 409, message: body.detail,
    });
  });
});
