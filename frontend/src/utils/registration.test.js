import { describe, expect, it } from "vitest";
import {
  MAX_LENGTHS,
  REGISTRATION_FIELDS,
  buildCreatePayload,
  buildUpdatePayload,
  emptyRegistrationValues,
  firGenerationOverrides,
  hasRegistrationChanges,
  isValidDate,
  isValidTime,
  pyStrip,
  registrationValuesFromCase,
  validateRegistration,
} from "./registration";

const valid = (overrides = {}) => ({
  ...emptyRegistrationValues(),
  complainant_name: "Asha Verma",
  police_station: "Civil Lines",
  ...overrides,
});

describe("required fields", () => {
  it("accepts the two required fields alone", () => {
    expect(validateRegistration(valid())).toEqual({});
  });

  it.each(["complainant_name", "police_station"])("requires %s", (field) => {
    for (const blank of ["", "   ", "\t\n", "　", "\x1c"]) {
      expect(validateRegistration(valid({ [field]: blank }))).toHaveProperty(
        field,
        "This field is required.",
      );
    }
  });

  it("does not treat characters Python keeps as blank", () => {
    // U+FEFF and U+200B are not whitespace to Python's str.strip()
    expect(validateRegistration(valid({ police_station: "﻿" }))).toEqual({});
    expect(validateRegistration(valid({ police_station: "​" }))).toEqual({});
  });
});

describe("length limits", () => {
  it("covers every text field the backend limits", () => {
    // Every field except the date and time, which have formats, not lengths
    expect(Object.keys(MAX_LENGTHS).sort()).toEqual(
      REGISTRATION_FIELDS.filter((f) => f !== "incident_date" && f !== "incident_time").sort(),
    );
  });

  it.each(Object.entries(MAX_LENGTHS))("%s allows %i characters and no more", (field, limit) => {
    const filler = field === "complainant_phone" ? "9" : "a";
    expect(validateRegistration(valid({ [field]: filler.repeat(limit) }))).toEqual({});
    expect(validateRegistration(valid({ [field]: filler.repeat(limit + 1) }))[field]).toMatch(
      `at most ${limit.toLocaleString("en-IN")} characters`,
    );
  });

  it("counts the trimmed value, as the server does", () => {
    const value = `  ${"a".repeat(MAX_LENGTHS.district)}  `;
    expect(validateRegistration(valid({ district: value }))).toEqual({});
  });

  it("counts characters as Python does (code points)", () => {
    // Each emoji is one code point but two UTF-16 units
    const value = "😀".repeat(MAX_LENGTHS.district);
    expect(validateRegistration(valid({ district: value }))).toEqual({});
  });

  it("counts Devanagari text by characters", () => {
    expect(validateRegistration(valid({ district: "क".repeat(255) }))).toEqual({});
    expect(validateRegistration(valid({ district: "क".repeat(256) }))).toHaveProperty("district");
  });
});

describe("phone numbers", () => {
  it.each(["9876543210", "+91 98765 43210", "+91-98765-43210", "0", "  12  "])(
    "accepts %j",
    (phone) => {
      expect(validateRegistration(valid({ complainant_phone: phone }))).toEqual({});
    },
  );

  it.each(["+", "++91", "98765x", "-123", "123-", "(011) 2345", "١٢٣", "+ 91"])("rejects %j", (phone) => {
    expect(validateRegistration(valid({ complainant_phone: phone }))).toHaveProperty(
      "complainant_phone",
    );
  });

  it("is optional", () => {
    expect(validateRegistration(valid({ complainant_phone: "  " }))).toEqual({});
  });
});

describe("dates and times", () => {
  it.each(["2026-03-25", "2024-02-29", "0001-01-01", "9999-12-31", "2099-01-01"])(
    "accepts the date %s (future dates are not restricted)",
    (value) => {
      expect(isValidDate(value)).toBe(true);
      expect(validateRegistration(valid({ incident_date: value }))).toEqual({});
    },
  );

  it.each([
    "2023-02-29",
    "2024-13-01",
    "2024-00-10",
    "2024-01-32",
    "0000-01-01",
    "25-03-2026",
    "2026-3-25",
    "2026/03/25",
    "1711324800",
    " 2026-03-25",
    "2026-03-25\n",
    "२०२६-०३-२५",
  ])("rejects the date %j", (value) => {
    expect(isValidDate(value)).toBe(false);
    expect(validateRegistration(valid({ incident_date: value }))).toHaveProperty(
      "incident_date",
      "Enter a valid date (YYYY-MM-DD).",
    );
  });

  it.each(["00:00", "21:30", "23:59:59", "12:30:15.5", "12:30:15.123456"])(
    "accepts the time %s",
    (value) => {
      expect(isValidTime(value)).toBe(true);
    },
  );

  it.each([
    "24:00",
    "23:60",
    "23:59:60",
    "9:30",
    "12:30:15.1234567",
    "12:30+05:30",
    "12:30Z",
    "1230",
    "12:30 ",
  ])("rejects the time %j", (value) => {
    expect(isValidTime(value)).toBe(false);
    expect(validateRegistration(valid({ incident_time: value }))).toHaveProperty(
      "incident_time",
      "Enter a valid time (HH:MM or HH:MM:SS).",
    );
  });

  it("treats empty date and time as not given", () => {
    expect(validateRegistration(valid({ incident_date: "", incident_time: "" }))).toEqual({});
  });
});

describe("pyStrip", () => {
  it("strips what Python's str.strip() strips, and nothing else", () => {
    expect(pyStrip("\x1c\x85\xa0　 a b \t\n")).toBe("a b");
    expect(pyStrip("﻿a﻿")).toBe("﻿a﻿");
    expect(pyStrip("​a")).toBe("​a");
  });
});

describe("create payload", () => {
  it("trims text and leaves out blank optional fields", () => {
    const payload = buildCreatePayload(
      valid({
        complainant_name: "  Asha Verma ",
        district: "   ",
        complainant_phone: " +91 98765 43210 ",
        incident_date: "2026-03-25",
        incident_time: "",
        incident_description: "  Bag snatched near the market.  ",
      }),
    );
    expect(payload).toEqual({
      language: "en",
      complainant_name: "Asha Verma",
      police_station: "Civil Lines",
      complainant_phone: "+91 98765 43210",
      incident_date: "2026-03-25",
      incident_description: "Bag snatched near the market.",
    });
  });

  it("sends the chosen language and never server-controlled fields", () => {
    const payload = buildCreatePayload({ ...valid({ language: "hi" }), id: "x", status: "APPROVED", registered_at: "now" });
    expect(payload.language).toBe("hi");
    expect(payload).not.toHaveProperty("id");
    expect(payload).not.toHaveProperty("status");
    expect(payload).not.toHaveProperty("registered_at");
  });
});

describe("update payload", () => {
  const stored = {
    id: "c1",
    language: "en",
    registered_at: "2026-11-17T10:00:00Z",
    complainant_name: "Asha Verma",
    police_station: "Civil Lines",
    district: "Prayagraj",
    complainant_phone: null,
    incident_time: "21:30:00",
    incident_date: "2026-03-25",
  };

  it("starts from the stored values, showing a whole-minute time as HH:MM", () => {
    const values = registrationValuesFromCase(stored);
    expect(values.district).toBe("Prayagraj");
    expect(values.complainant_phone).toBe("");
    expect(values.incident_time).toBe("21:30");
    expect(registrationValuesFromCase({ incident_time: "21:30:15" }).incident_time).toBe("21:30:15");
  });

  it("sends only changed fields", () => {
    const initial = registrationValuesFromCase(stored);
    expect(buildUpdatePayload(initial, initial)).toEqual({});
    expect(buildUpdatePayload(initial, { ...initial, district: "  Kanpur " })).toEqual({
      district: "Kanpur",
    });
  });

  it("does not count added surrounding whitespace as a change", () => {
    const initial = registrationValuesFromCase(stored);
    expect(buildUpdatePayload(initial, { ...initial, district: " Prayagraj " })).toEqual({});
  });

  it("clears an emptied optional field with null", () => {
    const initial = registrationValuesFromCase(stored);
    expect(
      buildUpdatePayload(initial, { ...initial, district: "  ", incident_date: "", incident_time: "" }),
    ).toEqual({ district: null, incident_date: null, incident_time: null });
  });

  it("never sends the language", () => {
    const initial = registrationValuesFromCase(stored);
    expect(buildUpdatePayload(initial, { ...initial, language: "hi" })).toEqual({});
  });

  it("detects unsaved changes", () => {
    const initial = registrationValuesFromCase(stored);
    expect(hasRegistrationChanges(initial, initial)).toBe(false);
    expect(hasRegistrationChanges(initial, { ...initial, district: "X" })).toBe(true);
  });
});

describe("FIR generation overrides", () => {
  it("passes the three supported values of a registered case", () => {
    expect(
      firGenerationOverrides({
        registered_at: "2026-11-17T10:00:00Z",
        complainant_name: "Asha Verma",
        complainant_address: "12 Park Road",
        police_station: "Civil Lines",
        district: "Prayagraj",
        incident_description: "Officer's account",
      }),
    ).toEqual({
      complainant_name: "Asha Verma",
      complainant_address: "12 Park Road",
      police_station: "Civil Lines",
    });
  });

  it("leaves out values that were not recorded", () => {
    expect(
      firGenerationOverrides({
        registered_at: "2026-11-17T10:00:00Z",
        complainant_name: "Asha Verma",
        complainant_address: null,
        police_station: "Civil Lines",
      }),
    ).toEqual({ complainant_name: "Asha Verma", police_station: "Civil Lines" });
  });

  it("sends nothing for a case created by audio upload", () => {
    expect(firGenerationOverrides({ registered_at: null, complainant_name: "X" })).toEqual({});
    expect(firGenerationOverrides(null)).toEqual({});
  });
});
