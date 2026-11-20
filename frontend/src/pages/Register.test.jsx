import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Register from "./Register";
import useStore from "../store/useStore";
import { registerCase } from "../api/api";
import { renderRoute } from "../test/renderRoute";

vi.mock("../api/api", () => ({ registerCase: vi.fn() }));

function apiError(message, status, fieldErrors = {}) {
  return Object.assign(new Error(message), { status, fieldErrors });
}

const setup = () => {
  const user = userEvent.setup();
  const view = renderRoute("/cases/new", <Register />);
  return { user, ...view };
};

const fillRequired = async (user) => {
  await user.type(screen.getByLabelText(/Police station/), "Civil Lines");
  await user.type(screen.getByLabelText(/Complainant name/), "Asha Verma");
};

beforeEach(() => {
  vi.mocked(registerCase).mockReset();
});

describe("registration form", () => {
  it("shows the three groups with labelled fields", () => {
    setup();
    for (const group of ["Police station details", "Complainant details", "Incident details"]) {
      expect(screen.getByRole("group", { name: group })).toBeTruthy();
    }
    expect(screen.getByLabelText(/Police station/).getAttribute("aria-required")).toBe("true");
    expect(screen.getByLabelText(/Date of incident/).type).toBe("date");
    expect(screen.getByLabelText(/Time of incident/).type).toBe("time");
    expect(screen.getByLabelText(/Statement language/).value).toBe("en");
  });

  it("blocks submission with inline errors and focuses the first invalid field", async () => {
    const { user } = setup();
    await user.type(screen.getByLabelText(/Phone number/), "98765x");
    await user.click(screen.getByRole("button", { name: "Register case" }));

    expect(registerCase).not.toHaveBeenCalled();
    const station = screen.getByLabelText(/Police station/);
    expect(station.getAttribute("aria-invalid")).toBe("true");
    expect(document.activeElement).toBe(station);
    expect(screen.getAllByText("This field is required.")).toHaveLength(2);
    expect(screen.getByText(/Use digits only/)).toBeTruthy();
    // The error is announced and tied to the field
    expect(station.getAttribute("aria-describedby")).toContain("registration-police_station-error");
  });

  it("does not drop a partly typed date: the browser reports it as empty", async () => {
    const { user } = setup();
    await fillRequired(user);
    // What a browser reports for a date input holding e.g. "25/mm/yyyy"
    const date = screen.getByLabelText(/Date of incident/);
    Object.defineProperty(date, "validity", { value: { badInput: true } });
    await user.click(screen.getByRole("button", { name: "Register case" }));

    expect(registerCase).not.toHaveBeenCalled();
    expect(screen.getByText("The date is incomplete. Complete it or clear it.")).toBeTruthy();
    expect(document.activeElement).toBe(date);
  });

  it("registers, shows a success message and replaces the form with the case page", async () => {
    vi.mocked(registerCase).mockResolvedValue({ id: "case-123" });
    const { user, router } = setup();
    await fillRequired(user);
    await user.type(screen.getByLabelText(/District/), "  Prayagraj  ");
    await user.click(screen.getByRole("button", { name: "Register case" }));

    await screen.findByText("Review page for case-123");
    expect(registerCase).toHaveBeenCalledWith({
      language: "en",
      police_station: "Civil Lines",
      district: "Prayagraj",
      complainant_name: "Asha Verma",
    });
    expect(useStore.getState().successMessage).toMatch(/Case registered/);
    // replace: Back leads to the page before the form, not to the form
    await act(() => router.navigate(-1));
    expect(screen.getByText("Elsewhere page")).toBeTruthy();
  });

  it("sends a request only once however often the button is pressed", async () => {
    let finish;
    vi.mocked(registerCase).mockReturnValue(new Promise((resolve) => (finish = resolve)));
    const { user } = setup();
    await fillRequired(user);

    const button = screen.getByRole("button", { name: "Register case" });
    await user.click(button);
    await user.click(button);
    // Submitting again with Enter is ignored too
    screen.getByRole("button", { name: "Registering…" }).form.requestSubmit();

    expect(registerCase).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Registering…" }).disabled).toBe(true);

    await act(async () => finish({ id: "case-1" }));
    await screen.findByText("Review page for case-1");
    expect(registerCase).toHaveBeenCalledTimes(1);
  });

  it("puts the server's 422 messages next to the fields they name", async () => {
    vi.mocked(registerCase).mockRejectedValue(
      apiError("Complainant phone: must contain only digits", 422, {
        complainant_phone: "must contain only digits, an optional leading +, spaces and hyphens",
      }),
    );
    const { user } = setup();
    await fillRequired(user);
    await user.click(screen.getByRole("button", { name: "Register case" }));

    const phone = screen.getByLabelText(/Phone number/);
    await waitFor(() => expect(phone.getAttribute("aria-invalid")).toBe("true"));
    expect(screen.getByText(/must contain only digits, an optional leading/)).toBeTruthy();
    expect(document.activeElement).toBe(phone);
    expect(screen.getByRole("alert").textContent).toMatch(/was not registered/);
    // Still on the form, and it can be submitted again
    expect(screen.getByRole("button", { name: "Register case" }).disabled).toBe(false);
  });

  it("reports other failures without leaving the form", async () => {
    vi.mocked(registerCase).mockRejectedValue(
      apiError("An internal server error occurred.", 500),
    );
    const { user } = setup();
    await fillRequired(user);
    await user.click(screen.getByRole("button", { name: "Register case" }));

    expect(await screen.findByText(/not registered. An internal server error occurred./)).toBeTruthy();
    expect(screen.getByLabelText(/Complainant name/).value).toBe("Asha Verma");
  });

  it("asks before leaving with unsaved entries", async () => {
    const { user } = setup();
    await user.type(screen.getByLabelText(/Complainant name/), "Asha");
    await user.click(screen.getByRole("link", { name: "Cancel" }));

    const dialog = screen.getByRole("alertdialog");
    expect(dialog.textContent).toMatch(/registration has not been saved/);
    await user.click(screen.getByRole("button", { name: "Stay and keep editing" }));
    expect(screen.getByLabelText(/Complainant name/).value).toBe("Asha");

    await user.click(screen.getByRole("link", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Leave without saving" }));
    expect(screen.getByText("Dashboard page")).toBeTruthy();
  });

  it("leaves an untouched form without asking", async () => {
    const { user } = setup();
    await user.click(screen.getByRole("link", { name: "Cancel" }));
    expect(screen.getByText("Dashboard page")).toBeTruthy();
  });
});
