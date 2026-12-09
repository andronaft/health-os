// What the "where does this value come from" drawer says, from /api/v1/observations/<id>. Pure, so
// tests/web_ui.test.mjs runs it without a browser; observation.js builds the drawer from it.

import { formatDate, formatRange, formatValue } from "../components.js";
import { t } from "../strings.js";

const has = (n) => n !== null && n !== undefined;
const number = (n) => String(Number(n.toPrecision(6)));

/** The printed value as on the form: "<5 mg/L", "negative". */
export const printedText = (data) => formatValue(data.printed);

/**
 * What became of the printed number, said as it is. Never "converted" without a stored canonical
 * value, never a factor that isn't in the conversion table.
 */
export function conversionText({ canonical, printed }) {
  const unit = canonical.unit ?? "";
  switch (canonical.state) {
    case "text":
      return t("obs.conv.text");
    case "no_canonical_unit":
      return t("obs.conv.no_unit");
    case "not_converted":
      return t("obs.conv.not_converted", { unit: printed.unit || t("obs.no_unit"), to: unit || "—" });
    case "same_unit":
      return t("obs.conv.same", { value: `${printed.comparator ?? ""}${number(canonical.value)}`, unit });
    case "converted": {
      const value = `${printed.comparator ?? ""}${number(canonical.value)}`;
      if (!has(canonical.factor)) return t("obs.conv.converted", { value, unit, from: printed.unit ?? "" });
      const how = has(canonical.offset)
        ? t("obs.conv.factor_offset", { factor: number(canonical.factor), offset: number(canonical.offset) })
        : t("obs.conv.factor", { factor: number(canonical.factor) });
      return `${t("obs.conv.converted", { value, unit, from: printed.unit ?? "" })} ${how}`;
    }
    default:
      return t("obs.conv.not_converted", { unit: printed.unit || t("obs.no_unit"), to: unit || "—" });
  }
}

/** The range and where it came from: the form, or none on it. */
export function rangeText({ range }) {
  if (range.source !== "form") return t("obs.range.none");
  const shown = formatRange({ ref_min: range.min, ref_max: range.max });
  return t("obs.range.form", { range: range.unit ? `${shown} ${range.unit}` : shown });
}

/**
 * What the status rests on when the form gave no range: nothing (no status), or for a critical
 * value the critical threshold. "" when the form has a range: the status is the range's.
 */
export function rangeStatusText({ range, status }) {
  if (range.source === "form") return "";
  if (status === null || status === undefined) return t("obs.range.no_status");
  return status === "critical" ? t("obs.range.critical_status") : t("obs.range.other_status");
}

/** The same range in the canonical unit, when it differs from the form's; "" when there is none. */
export function canonicalRangeText({ range, canonical, printed }) {
  const band = range.canonical;
  if (!band || canonical.state !== "converted") return "";
  if (band.unconverted) return t("obs.range.canonical_unconverted", { unit: canonical.unit ?? "" });
  const shown = formatRange({ ref_min: band.min, ref_max: band.max });
  return printed.unit === canonical.unit ? "" : t("obs.range.canonical", { range: `${shown} ${canonical.unit}` });
}

/** A catalog default: "3.9–5.5 mmol/L · fasting · ADA 2023". Its source is shown verbatim. */
export function defaultRangeText(range) {
  const shown = formatRange({ ref_min: range.min, ref_max: range.max });
  const kind = range.kind && range.kind !== "population" ? t(`obs.range.kind.${range.kind}`) : null;
  return [`${shown} ${range.unit}`, kind, range.sex && t(`obs.range.sex.${range.sex}`),
    range.condition, range.source].filter(Boolean).join(" · ");
}

/** Where a value came from, as a stamp says it: a lab's form, by hand, the demo data; null if unknown. */
export function sourceOf({ panel, document: doc, review }) {
  if (panel || review.channel === "mcp") return { kind: "form", lab: panel?.facility ?? null };
  if (review.channel === "manual") return { kind: "hand" };
  if (review.channel === "seed") return { kind: "demo" };
  return doc ? { kind: "form", lab: null } : null;
}

/**
 * The stamps a value carries, oldest first, for the drawer's chain:
 * - ◌ when the machine read it from a form (with the day it was read), or while it is not confirmed;
 * - ● once it is confirmed: "by you" with the row's own approval day when the record has one,
 *   else "stored as confirmed" with no date (a value stored approved had no separate review);
 * - ◉ when the person recorded that they showed it to a doctor (`shown_on`); never inferred.
 * The source goes on the first stamp. A pending value is never stamped as confirmed.
 */
export function stampChain(data) {
  const { review, pending } = data;
  const source = sourceOf(data);
  const chain = [];
  if (review.channel === "mcp" || pending) {
    chain.push({ state: "read", by: review.channel === "mcp" ? "machine" : null, date: review.staged_at });
  }
  if (!pending) {
    const you = review.reviewed_by === "human";
    chain.push({ state: "approved", by: you ? "you" : null, date: you ? review.approved_at : null });
  }
  if (!pending && data.shown_on) {
    chain.push({ state: "shown", date: data.shown_on });
  }
  chain[0].source = source;
  return chain;
}

/**
 * What the chain leaves out, said plainly: the source's last approval when the row has no date of its
 * own (a later approval of the same source moves it, so it is never put on this row's stamp).
 */
export function chainNote({ review, pending }) {
  if (pending || review.approved_at || !review.source_reviewed_at) return "";
  return t("obs.review.source_reviewed", { date: formatDate(review.source_reviewed_at) });
}

/** The source document's line, or that none is stored. */
export function documentText(doc) {
  if (!doc) return t("obs.doc.none");
  return [doc.title || t("obs.doc.untitled"), doc.date && formatDate(doc.date), doc.type]
    .filter(Boolean).join(" · ");
}

/** The panel's line: date, kind, lab, and how many rows the form had. */
export function panelText(panel) {
  const rows = has(panel.rows_in_document)
    ? t("obs.panel.rows", { n: panel.rows_in_document })
    : null;
  return [formatDate(panel.date), panel.type, panel.facility, rows].filter(Boolean).join(" · ");
}

/** What a value cell shows and says; pending only when the caller says so (see valueCell). */
export function valueCellView(row, { pending = false } = {}) {
  const text = formatValue(row) || "—";
  return { text, pending: pending === true, label: t("obs.open_value", { value: text, name: row.name ?? "" }).trim() };
}

/** The heading's date: a form's date has no time of day, so none is invented. */
export const atText = (data) => formatDate(data.at);
