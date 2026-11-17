import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import App from "./App";

vi.mock("./api/api", () => ({}));

describe("header navigation", () => {
  it("offers Dashboard, New Case (registration) and Upload Audio (audio-first)", () => {
    render(<App />);
    const nav = within(screen.getByRole("navigation"));

    expect(nav.getAllByRole("link").map((link) => link.textContent)).toEqual([
      "Dashboard",
      "New Case",
      "Upload Audio",
    ]);
    expect(nav.getByRole("link", { name: "Dashboard" }).getAttribute("href")).toBe("/dashboard");
    expect(nav.getByRole("link", { name: "New Case" }).getAttribute("href")).toBe("/cases/new");
    expect(nav.getByRole("link", { name: "Upload Audio" }).getAttribute("href")).toBe("/");
    // "/" is still the audio-first upload page
    expect(screen.getByRole("heading", { name: "Upload Audio Recording" })).toBeTruthy();
  });
});
