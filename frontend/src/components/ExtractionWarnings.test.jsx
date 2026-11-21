import { describe, expect, it } from "vitest";
import { render, screen, within } from "@testing-library/react";
import ExtractionWarnings, { VERIFICATION_LABEL } from "./ExtractionWarnings";
import { amountWarnings, formatRupees } from "../utils/reviewWarnings";

// Synthetic, modelled on the CS-HI-003 transcript (amounts as the backend records them)
const WORDING =
  "चौबीस हज़ार उन्नीस सौ निन्यानवे और फिर पंद्रह हज़ार रुपए debit हो गए. मेरे पास bank ट्रांजैक्शन अलर्ट है total 3900";

const amount = (word, normalized, approximate = false) => ({
  word, start: 0, end: word.length, normalized, approximate,
});

const mismatchWarning = (overrides = {}) => ({
  entity_group: "REVIEW_WARNING",
  word: WORDING,
  score: null,
  source: "rule",
  warning: "amount_total_mismatch",
  status: "mismatch",
  start: 0,
  end: WORDING.length,
  transaction: "outflow",
  components: [amount("चौबीस हज़ार उन्नीस सौ निन्यानवे", 25999), amount("पंद्रह हज़ार", 15000)],
  calculated_sum: 40999,
  stated_total: amount("3900", 3900),
  discrepancy: -37099,
  approximate: false,
  currency: "INR",
  review: "officer_review_required",
  ...overrides,
});

const unverifiableWarning = () => ({
  entity_group: "REVIEW_WARNING",
  word: "दो तीन हज़ार और फिर पांच हज़ार रुपए कट गए. कुल आठ हज़ार",
  score: null,
  source: "rule",
  warning: "amount_total_unverifiable",
  status: "unverifiable",
  start: 0,
  end: 40,
  transaction: "outflow",
  components: [amount("दो तीन हज़ार", null), amount("पांच हज़ार", 5000)],
  calculated_sum: null,
  stated_total: amount("आठ हज़ार", 8000),
  discrepancy: null,
  approximate: false,
  currency: "INR",
  review: "officer_review_required",
});

const ordinarySpans = [
  { entity_group: "PER", word: "नेहा वर्मा", start: 0, end: 10, score: null, source: "regex" },
  { entity_group: "AMOUNT", word: "3900", start: 0, end: 4, normalized: 3900, source: "rule" },
];

const show = (raw, extra = {}) =>
  render(<ExtractionWarnings entities={{ raw_entities: raw, is_stale: false, ...extra }} />);

const field = (card, label) =>
  within(card).getByText(label).closest("div");

describe("extraction review warnings: amount mismatch", () => {
  it("shows the wording, components, total, sum and discrepancy as recorded", () => {
    show([...ordinarySpans, mismatchWarning()]);

    expect(screen.getByRole("heading", { name: "Extraction review warnings" })).toBeTruthy();
    const card = screen.getByTestId("extraction-warning");
    expect(within(card).getByText("Stated total does not match the amounts")).toBeTruthy();
    expect(within(card).getByText(VERIFICATION_LABEL)).toBeTruthy();

    expect(field(card, "Original wording:").textContent).toContain(WORDING);

    const components = within(card).getByRole("list", { name: "Component amounts" });
    const items = within(components).getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual([
      "चौबीस हज़ार उन्नीस सौ निन्यानवे (read as ₹25,999)",
      "पंद्रह हज़ार (read as ₹15,000)",
    ]);
    expect(field(card, "Stated total:").textContent).toBe("Stated total: 3900 (read as ₹3,900)");
    expect(field(card, "Calculated sum:").textContent).toBe("Calculated sum: ₹40,999");
    expect(field(card, "Discrepancy:").textContent).toBe(
      "Discrepancy: −₹37,099 (the stated total is ₹37,099 less than the sum)",
    );
    expect(within(card).getByText(/Kind of transaction: money taken from an account/)).toBeTruthy();
  });

  it("states that nothing was corrected and that these are not FIR fields", () => {
    show([mismatchWarning()]);
    expect(screen.getByText(/These are not FIR fields\. Nothing\s+has been corrected/)).toBeTruthy();
    expect(screen.getByText(/must verify each warning before the draft\s+is approved/)).toBeTruthy();
  });

  it("offers no control that could change a value", () => {
    show([mismatchWarning()]);
    const section = screen.getByRole("region", { name: "Extraction review warnings" });
    expect(within(section).queryAllByRole("button")).toEqual([]);
    expect(within(section).queryAllByRole("textbox")).toEqual([]);
  });

  it("marks approximate amounts", () => {
    show([mismatchWarning({
      approximate: true, stated_total: amount("लगभग 9000", 9000, true), discrepancy: 1000, calculated_sum: 8000,
    })]);
    const card = screen.getByTestId("extraction-warning");
    expect(field(card, "Stated total:").textContent).toContain("stated as approximate");
    expect(field(card, "Discrepancy:").textContent).toContain("+₹1,000 (the stated total is ₹1,000 more than the sum)");
    expect(within(card).getByText("At least one amount was stated as approximate.")).toBeTruthy();
  });

  it("notes when the warnings come from an earlier transcript version", () => {
    show([mismatchWarning()], { is_stale: true });
    expect(screen.getByText(/come from an earlier transcript version/)).toBeTruthy();
  });
});

describe("extraction review warnings: unverifiable total", () => {
  it("shows the unclear amount and leaves the sum and discrepancy unavailable", () => {
    show([unverifiableWarning()]);
    const card = screen.getByTestId("extraction-warning");
    expect(within(card).getByText("Stated total could not be checked")).toBeTruthy();
    expect(within(card).getByText(VERIFICATION_LABEL)).toBeTruthy();
    expect(within(card).getByText(/could not be read as one number, so the total was not compared/)).toBeTruthy();

    const items = within(within(card).getByRole("list", { name: "Component amounts" }))
      .getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual([
      "दो तीन हज़ार (could not be read as one number)",
      "पांच हज़ार (read as ₹5,000)",
    ]);
    expect(field(card, "Stated total:").textContent).toBe("Stated total: आठ हज़ार (read as ₹8,000)");
    expect(field(card, "Calculated sum:").textContent).toBe("Calculated sum: not available");
    expect(field(card, "Discrepancy:").textContent).toBe("Discrepancy: not available");
  });

  it("lists several warnings separately, in their recorded order", () => {
    show([mismatchWarning(), unverifiableWarning()]);
    const cards = screen.getAllByTestId("extraction-warning");
    expect(cards.map((card) => within(card).getAllByText(/^Stated total (does|could)/)[0].textContent)).toEqual([
      "Stated total does not match the amounts",
      "Stated total could not be checked",
    ]);
  });
});

describe("extraction review warnings: none", () => {
  it.each([
    ["no warning entries", ordinarySpans],
    ["an empty list", []],
    ["no raw_entities", undefined],
    ["raw_entities not a list", { entity_group: "REVIEW_WARNING" }],
    ["an unknown warning kind", [{ ...mismatchWarning(), warning: "something_else" }]],
  ])("renders nothing for %s", (_, raw) => {
    const { container } = show(raw);
    expect(container.innerHTML).toBe("");
    expect(screen.queryByText("Extraction review warnings")).toBeNull();
  });

  it("renders nothing without extracted information", () => {
    const { container } = render(<ExtractionWarnings entities={null} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("reading warning entries", () => {
  it("leaves malformed fields unavailable instead of guessing", () => {
    const [warning] = amountWarnings([
      mismatchWarning({ calculated_sum: "40999", discrepancy: NaN, stated_total: "3900", components: [{ normalized: 1 }] }),
    ]);
    expect(warning.calculatedSum).toBeNull();
    expect(warning.discrepancy).toBeNull();
    expect(warning.statedTotal).toBeNull();
    expect(warning.components).toEqual([]);
  });

  it("does not alter the entries it reads", () => {
    const raw = [mismatchWarning()];
    const copy = JSON.parse(JSON.stringify(raw));
    amountWarnings(raw);
    show(raw);
    expect(raw).toEqual(copy);
  });

  it("formats rupees with Indian grouping", () => {
    expect(formatRupees(2500000)).toBe("₹25,00,000");
    expect(formatRupees(-37099)).toBe("−₹37,099");
    expect(formatRupees(null)).toBeNull();
  });
});
