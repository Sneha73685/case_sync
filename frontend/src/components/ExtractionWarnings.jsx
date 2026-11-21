/**
 * Extraction review warnings, shown beside the FIR draft.
 *
 * The warnings are read from the extraction's raw_entities. They are kept
 * apart from the FIR fields and only report: nothing here changes the
 * transcript, the extracted amounts or the FIR draft. When there are no
 * warnings the section is not shown at all.
 */

import { amountWarnings, formatRupees } from "../utils/reviewWarnings";

export const VERIFICATION_LABEL = "Officer verification required";

const TRANSACTION_LABELS = {
  outflow: "money taken from an account",
  payment: "payments made",
};

const NOT_AVAILABLE = "not available";

function Amount({ value }) {
  if (!value) return <span className="italic text-gray-500">{NOT_AVAILABLE}</span>;
  return (
    <>
      <q className="font-medium">{value.word}</q>{" "}
      {value.normalized === null ? (
        <span className="text-gray-600">(could not be read as one number)</span>
      ) : (
        <span className="text-gray-600">(read as {formatRupees(value.normalized)})</span>
      )}
      {value.approximate && <span className="text-gray-600"> — stated as approximate</span>}
    </>
  );
}

function Discrepancy({ value }) {
  if (value === null) return <span className="italic text-gray-500">{NOT_AVAILABLE}</span>;
  const size = formatRupees(Math.abs(value));
  if (value < 0) return <>{formatRupees(value)} (the stated total is {size} less than the sum)</>;
  if (value > 0) return <>+{formatRupees(value)} (the stated total is {size} more than the sum)</>;
  return <>{formatRupees(0)}</>;
}

function AmountWarning({ warning, index }) {
  const isMismatch = warning.status === "mismatch";
  const titleId = `extraction-warning-${index}`;
  return (
    <li
      className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm"
      aria-labelledby={titleId}
      data-testid="extraction-warning"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p id={titleId} className="font-semibold text-amber-900">
          {isMismatch
            ? "Stated total does not match the amounts"
            : "Stated total could not be checked"}
        </p>
        <span className="badge bg-amber-200 text-amber-900">{VERIFICATION_LABEL}</span>
      </div>

      <p className="mt-1 text-gray-700">
        {isMismatch
          ? "The amounts described as parts of the total add up to a different figure."
          : "An amount could not be read as one number, so the total was not compared."}
        {warning.transaction && TRANSACTION_LABELS[warning.transaction] &&
          ` Kind of transaction: ${TRANSACTION_LABELS[warning.transaction]}.`}
        {" "}This may be an error in the complaint or in the transcription; check
        it against the recording or with the complainant.
      </p>

      <dl className="mt-2 space-y-1">
        <div>
          <dt className="inline font-medium text-gray-900">Original wording: </dt>
          <dd className="inline">
            {warning.wording ? (
              <q className="text-gray-800">{warning.wording}</q>
            ) : (
              <span className="italic text-gray-500">{NOT_AVAILABLE}</span>
            )}
          </dd>
        </div>
        <div>
          <dt className="font-medium text-gray-900">Component amounts:</dt>
          <dd>
            {warning.components.length === 0 ? (
              <span className="italic text-gray-500">{NOT_AVAILABLE}</span>
            ) : (
              <ul className="ml-5 list-disc" aria-label="Component amounts">
                {warning.components.map((component, i) => (
                  <li key={i}>
                    <Amount value={component} />
                  </li>
                ))}
              </ul>
            )}
          </dd>
        </div>
        <div>
          <dt className="inline font-medium text-gray-900">Stated total: </dt>
          <dd className="inline">
            <Amount value={warning.statedTotal} />
          </dd>
        </div>
        <div>
          <dt className="inline font-medium text-gray-900">Calculated sum: </dt>
          <dd className="inline">
            {warning.calculatedSum === null ? (
              <span className="italic text-gray-500">{NOT_AVAILABLE}</span>
            ) : (
              formatRupees(warning.calculatedSum)
            )}
          </dd>
        </div>
        <div>
          <dt className="inline font-medium text-gray-900">Discrepancy: </dt>
          <dd className="inline">
            <Discrepancy value={warning.discrepancy} />
          </dd>
        </div>
      </dl>

      {warning.approximate && (
        <p className="mt-2 text-gray-700">
          At least one amount was stated as approximate.
        </p>
      )}
    </li>
  );
}

function ExtractionWarnings({ entities }) {
  const warnings = amountWarnings(entities?.raw_entities);
  if (warnings.length === 0) return null;

  return (
    <section className="card" aria-labelledby="extraction-warnings-heading">
      <h3
        id="extraction-warnings-heading"
        className="text-lg font-semibold text-gray-900 mb-1"
      >
        Extraction review warnings
      </h3>
      <p className="mb-3 text-sm text-gray-600">
        Found while reading the transcript. These are not FIR fields. Nothing
        has been corrected: the transcript, the amounts and the FIR draft are
        left as stated. The officer must verify each warning before the draft
        is approved.
      </p>
      {entities?.is_stale === true && (
        <p className="mb-3 text-sm text-yellow-800">
          These warnings come from an earlier transcript version (or its
          source is unknown).
        </p>
      )}
      <ul className="space-y-3">
        {warnings.map((warning, index) => (
          <AmountWarning key={index} warning={warning} index={index} />
        ))}
      </ul>
    </section>
  );
}

export default ExtractionWarnings;
