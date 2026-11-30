/**
 * Review warnings recorded by the extraction in raw_entities
 * (entity_group "REVIEW_WARNING"). They are reports for the officer: they
 * are shown, never applied to the transcript, the extracted values or the
 * FIR draft.
 *
 * raw_entities is free-form JSON, so every field is checked and anything
 * unusable is left out (shown as "not available") rather than guessed.
 */

export const WARNING_GROUP = "REVIEW_WARNING";

// The amount warnings this interface knows how to present
export const AMOUNT_WARNINGS = {
  amount_total_mismatch: "mismatch",
  amount_total_unverifiable: "unverifiable",
};

const isPlainObject = (value) =>
  value !== null && typeof value === "object" && !Array.isArray(value);

const number = (value) =>
  typeof value === "number" && Number.isFinite(value) ? value : null;

const text = (value) => (typeof value === "string" ? value : null);

function amount(value) {
  if (!isPlainObject(value)) return null;
  const word = text(value.word);
  if (word === null) return null;
  return {
    word,
    normalized: number(value.normalized),
    approximate: value.approximate === true,
  };
}

/**
 * The amount warnings in raw_entities, in their recorded order.
 * Returns [] when there are none (or raw_entities is not a list).
 */
export function amountWarnings(rawEntities) {
  if (!Array.isArray(rawEntities)) return [];
  return rawEntities
    .filter(
      (entry) =>
        isPlainObject(entry) &&
        entry.entity_group === WARNING_GROUP &&
        Object.hasOwn(AMOUNT_WARNINGS, entry.warning),
    )
    .map((entry) => {
      const status = AMOUNT_WARNINGS[entry.warning];
      return {
        kind: entry.warning,
        status,
        wording: text(entry.word) ?? text(entry.text),
        components: Array.isArray(entry.components)
          ? entry.components.map(amount).filter(Boolean)
          : [],
        statedTotal: amount(entry.stated_total),
        calculatedSum: number(entry.calculated_sum),
        discrepancy: number(entry.discrepancy),
        approximate: entry.approximate === true,
        transaction: text(entry.transaction),
      };
    });
}

/** "₹25,999" in Indian digit grouping; null stays null. */
export function formatRupees(value) {
  if (value === null || value === undefined) return null;
  const sign = value < 0 ? "−" : "";
  return `${sign}₹${Math.abs(value).toLocaleString("en-IN")}`;
}
