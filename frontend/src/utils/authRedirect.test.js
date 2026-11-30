import { describe, expect, it } from "vitest";
import { DEFAULT_AFTER_SIGN_IN, loginPathFor, safeNextPath } from "./authRedirect";

describe("safeNextPath", () => {
  it.each([
    ["/dashboard", "/dashboard"],
    ["/dashboard?status=DRAFT&page=2", "/dashboard?status=DRAFT&page=2"],
    ["/review/3f2a6c1e-0000-0000-0000-000000000001", "/review/3f2a6c1e-0000-0000-0000-000000000001"],
    ["/cases/new#top", "/cases/new#top"],
    ["/review/abc/../../dashboard", "/dashboard"], // normalised, still inside the application
  ])("follows the in-application path %s", (raw, expected) => {
    expect(safeNextPath(raw)).toBe(expected);
  });

  it.each([
    null, undefined, 42, "", "dashboard",
    "//evil.example", "//evil.example/dashboard", "///evil.example",
    "/\\evil.example", "\\\\evil.example", "/\\/evil.example",
    "https://evil.example/", "http:/evil.example", "javascript:alert(1)", "data:text/html,x",
    "/\tdashboard", "/dash\nboard", "/ dashboard", "/\u0000",
    "/login", "/login?next=%2Fdashboard", "/login/", "/" + "a".repeat(2048),
  ])("refuses %j and uses the default", (raw) => {
    expect(safeNextPath(raw)).toBe(DEFAULT_AFTER_SIGN_IN);
  });
});

describe("loginPathFor", () => {
  it("remembers the current page", () => {
    expect(loginPathFor({ pathname: "/dashboard", search: "?status=DRAFT", hash: "" }))
      .toBe(`/login?next=${encodeURIComponent("/dashboard?status=DRAFT")}`);
  });

  it("adds nothing for the default page", () => {
    expect(loginPathFor({ pathname: "/", search: "", hash: "" })).toBe("/login");
  });

  it("never carries an unsafe path", () => {
    expect(loginPathFor({ pathname: "//evil.example", search: "", hash: "" })).toBe("/login");
  });
});
