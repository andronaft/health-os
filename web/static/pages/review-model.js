// What the review page says, from what /api/v1/review sends, in words for someone who has never seen
// health-os (a daughter helping her father): what each waiting form is, what to check, and what to
// say to the assistant. Nothing here touches the page, so it can be tested without a browser
// (tests/web_ui.test.mjs).

import { formatDate, formatRange, formatValue, stampDate } from "../components.js";
import { t } from "../strings.js";
import { tn } from "./labs-model.js";

const day = (iso, today) => stampDate(iso, undefined, today);
// a line's date is the form's date (stored as midnight UTC): its calendar day, as sent
const lineDay = (iso, today) => stampDate(iso, undefined, today, { calendar: true });

/** "Lab results from Demo Lab, dated 24 November"; a staging without a form's date says when it came in. */
export function formHeading({ panel_date: date, facility, staged_at: staged }, today = new Date()) {
  if (!date) return t("review.form.staged", { date: day(staged, today) });
  return facility
    ? t("review.form.lab", { lab: facility, date: day(date, today) })
    : t("review.form.no_lab", { date: day(date, today) });
}

/** The ◌ stamp on a waiting form: who read it in, when, and from where. */
export function formStamp({ channel, staged_at: staged, facility, panel_date: date }) {
  const machine = channel === "mcp";
  let source = null;
  if (machine || date) source = { kind: "form", lab: facility ?? null };
  else if (channel === "manual") source = { kind: "hand" };
  return { state: "read", by: machine ? "machine" : null, date: machine ? staged : null, source };
}

/** What happened to this form, in one sentence. */
export function formIntro({ channel, total }) {
  return tn(channel === "mcp" ? "review.form.intro_machine" : "review.form.intro", { n: total });
}

/** Where the original is: honest that this page can't show it. */
export const originalText = ({ document }) =>
  (document ? t("review.original.file", { doc: document }) : t("review.original.none"));

/** The line's name as the machine read it; a test it didn't recognize keeps the form's words, in quotes. */
export const lineName = (row) => (row.unmapped ? `“${row.raw_name}”` : row.name);

/** The name as printed on the form, when the test it was matched to has another name. */
export const printedAs = ({ raw_name: raw, name, unmapped }) =>
  (raw && !unmapped && raw.trim().toLowerCase() !== name.trim().toLowerCase()
    ? t("review.printed_as", { name: raw })
    : "");

/** The number as read, without its unit ("<5", "5.4", "negative"): the unit is checked on its own. */
export const numberText = (row) => formatValue({ ...row, unit: null });

/** What someone checking this line should know first; "" for an ordinary line. */
export function lineNote({ critical, unverifiable, unmapped, limit }) {
  if (critical) return t("review.line.critical");
  if (unverifiable) return t(limit ? "review.line.limit" : "review.line.unit");
  return unmapped ? t("review.line.unmapped") : "";
}

/**
 * The day(s) of a staging's lines as the assistant's list_pending_reviews shows them (effective_at's
 * date, "2026-11-17"); two days as "first – last". "" when there are no lines.
 */
export function linesDays({ rows = [] }) {
  const days = [...new Set(rows.map((row) => formatDate(row.at)).filter(Boolean))].sort();
  if (!days.length) return "";
  return days.length === 1 ? days[0] : `${days[0]} – ${days.at(-1)}`;
}

/**
 * The sentence to send the assistant once every line matches. It names the staging by its id, the
 * one thing that tells two stagings of the same day apart (approve_staged_source confirms every line
 * of one staging), with the date the assistant's list shows for its lines and the lab, for the
 * person. It says that the person checked: confirming is their decision, never the machine's.
 */
export function approvePhrase(source) {
  const vars = { id: source.source_id, lab: source.facility, date: linesDays(source) };
  if (!source.panel_date) return t("review.say.approve_values", vars);
  return t(source.facility ? "review.say.approve_lab" : "review.say.approve", vars);
}

/** The sentence for a line the machine didn't recognize: the person fills in which test it is. */
export function mapPhrase(source, row) {
  return t("review.say.map", { id: source.source_id, name: row.raw_name });
}

/** The two sentences for a line that doesn't match: the person fills the gaps in from the form. */
export const correctPhrase = (source) => t("review.say.correct", { id: source.source_id });
export const rejectPhrase = (source) => t("review.say.reject", { id: source.source_id });

/**
 * The lines' columns, as dataTable takes them; review.js adds how each cell is drawn. The date is
 * filtered by what it shows ("17 November") as well as by what it sorts by ("2026-11-17").
 */
export function lineColumns(rows, today = new Date()) {
  return [
    { key: "name", label: t("review.col.test"), value: lineName },
    { key: "number", label: t("review.col.number"), numeric: true, value: (row) => row.value, text: numberText },
    { key: "unit", label: t("review.col.unit"), value: (row) => row.unit ?? null },
    { key: "at", label: t("review.col.date"), value: (row) => formatDate(row.at), text: (row) => `${lineDay(row.at, today)} ${formatDate(row.at)}`, show: (row) => lineDay(row.at, today) },
    { key: "range", label: t("review.col.range"), value: formatRange, sortable: false },
    { key: "note", label: t("review.col.note"), wrap: true, value: lineNote },
    // why a line came back to be checked again, when it says: most lines have no notes
    rows.some((row) => row.notes) && { key: "notes", label: t("review.col.notes"), wrap: true, sortable: false },
  ].filter(Boolean);
}

const FILTER_ABOVE = 8;

/**
 * The options of a form's table of lines, for dataTable. Every line is waiting, so every row is
 * `pending`: a screen reader hears it on each row (the look is the ◌ stamp's, not hatching).
 */
export function linesTableOptions(source, today = new Date()) {
  return {
    caption: t("review.table.caption", { form: formHeading(source, today) }),
    rows: source.rows,
    pending: () => true,
    filterable: source.rows.length > FILTER_ABOVE,
    columns: lineColumns(source.rows, today),
  };
}

/** The page's opening line: how many values wait, across how many forms. */
export function summaryText({ total, sources }) {
  return sources.length > 1
    ? tn("review.summary_forms", { n: total, forms: sources.length })
    : tn("review.summary", { n: total });
}
