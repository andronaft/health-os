// What the review page says, from what /api/v1/review sends, in words for someone who has never seen
// health-os (a daughter helping her father): what each waiting form is, what to check, and what to
// say to the assistant. Nothing here touches the page, so it can be tested without a browser
// (tests/web_ui.test.mjs).

import { formatValue, stampDate } from "../components.js";
import { t } from "../strings.js";
import { tn } from "./labs-model.js";

const day = (iso, today) => stampDate(iso, undefined, today);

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
 * The sentence to send the assistant once every line matches. It names the lab and the form's date,
 * which is how the assistant finds the staging, and says that the person checked: approving is
 * their decision, never the machine's.
 */
export function approvePhrase(source, today = new Date()) {
  const date = day(source.panel_date ?? source.staged_at, today);
  return source.facility
    ? t("review.say.approve_lab", { lab: source.facility, date })
    : t("review.say.approve", { date });
}

/** The sentence for a line the machine didn't recognize: the person fills in which test it is. */
export function mapPhrase(source, row, today = new Date()) {
  const date = day(source.panel_date ?? source.staged_at, today);
  return t(source.facility ? "review.say.map_lab" : "review.say.map", { lab: source.facility, date, name: row.raw_name });
}

/** The page's opening line: how many values wait, across how many forms. */
export function summaryText({ total, sources }) {
  return sources.length > 1
    ? tn("review.summary_forms", { n: total, forms: sources.length })
    : tn("review.summary", { n: total });
}
