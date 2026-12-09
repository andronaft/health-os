// What the Overview page says, from what /api/v1/overview sends. Nothing here touches the page, so
// the wording can be tested without a browser (tests/web_ui.test.mjs).

import { formatDate } from "../components.js";
import { t } from "../strings.js";
import { diaryState, pressure } from "./vitals-model.js";

/** Which of date of birth and sex is missing, and what that breaks. Empty if neither. */
export function profileProblems({ missing }) {
  if (!missing.length) return [];
  return [
    ...missing.map((field) => t(`overview.profile.missing.${field}`)),
    t("overview.profile.breaks_screening"),
    t("overview.profile.breaks_ranges"),
  ];
}

export function allergyText({ allergen, reaction, verified }) {
  return [allergen, reaction, !verified && t("overview.allergy.unverified")].filter(Boolean).join(" — ");
}

/** "Out of range: 3 of 9 markers that have a range on their form": counted only among the markers
 * whose own form gives a range (a critical value without one is in the critical block), so the rest
 * doesn't read as all bad, or as all fine. */
export function coverageLines({ recorded, with_range: comparable, out_of_range: out, no_range: noRange }) {
  if (!recorded) return { sentence: t("overview.coverage.none"), rest: [] };
  return {
    sentence: comparable
      ? t("overview.coverage.sentence", { out, comparable })
      : t("overview.coverage.no_comparable", { n: recorded }),
    rest: comparable && noRange ? [t("overview.coverage.no_range", { n: noRange })] : [],
  };
}

export function pendingNote({ critical, unverifiable, unmapped, limit }) {
  if (critical) return t("overview.pending.flag_critical");
  if (unverifiable) return t(limit ? "overview.pending.flag_limit" : "overview.pending.flag_unverifiable");
  return unmapped ? t("overview.pending.flag_unmapped") : "";
}

/** What an out-of-range row adds: how long it has been out of range, a newer value under review. */
export function outNote({ streak, since, newer_pending: newer }) {
  const parts = [];
  if (streak > 1) parts.push(t("overview.out.streak", { n: streak, date: formatDate(since) }));
  if (newer) parts.push(t("overview.out.newer_pending"));
  return parts.join(", ");
}

/**
 * A doctor visit came after out-of-range values: asked once per visit, as a question. The record
 * knows the visit, not whether the values were shown there, still less what the doctor made of it.
 * Each item has the sentence, the observation ids and the visit to send if the person says yes.
 */
export function visitQuestions(rows) {
  const byVisit = new Map();
  for (const row of rows) {
    if (!row.visit_after || !row.id) continue;
    const key = row.visit_id || row.visit_after;
    const cur = byVisit.get(key) ?? {
      date: row.visit_after, visit_id: row.visit_id ?? null, ids: [], names: [],
    };
    cur.ids.push(row.id);
    cur.names.push(row.name);
    byVisit.set(key, cur);
  }
  return [...byVisit.values()].map((group) => ({
    ...group,
    text: t(group.names.length === 1 ? "overview.out.visit_after_one" : "overview.out.visit_after_many", {
      date: formatDate(group.date), names: group.names.join(", "),
    }),
  }));
}

/** A row's name; a marker the system doesn't recognize keeps its wording from the form, in quotes. */
export const pendingName = (row) => (row.unmapped ? `“${row.raw_name}”` : row.name);

export function staleText({ name, last, months }) {
  return last
    ? t("overview.stale.last", { name, date: formatDate(last), months })
    : t("overview.stale.never", { name });
}

/** Where a marker's name links to: its Labs page, if it is a lab marker. */
export const markerHref = ({ code, category }) => (category === "lab" ? `#/labs/${encodeURIComponent(code)}` : null);

const PENCIL_LINES = 5; // forms; the review queue has them all

/** The forms awaiting review that Today names, newest first, and how many more there are. */
export const pencilShown = (sources) =>
  ({ shown: sources.slice(0, PENCIL_LINES), more: Math.max(0, sources.length - PENCIL_LINES) });

/** One staging awaiting review, in a line: where from, which date, how many values. */
export function pencilLine({ facility, document, panel_date: panel, staged_at: staged, total }) {
  const from = facility || document || t("overview.pencil.no_source");
  return [
    from,
    formatDate(panel || staged),
    t("overview.pencil.values", { n: total }),
  ].filter(Boolean).join(" · ");
}

/**
 * Home blood pressure, as the Vitals page reads it: the newest diary's mean by the ESH protocol,
 * the same rounding (vitals-model's pressure), never a plain mean passed off as one. Null when
 * there is nothing to say: no readings at all.
 */
export function pressureView(bp) {
  if (!bp || !bp.readings) return null;
  const view = pressureLines(bp);
  // the browser's zone was unknown to the server: days and sessions were read in another one
  if (bp.unknown_tz) view.lines.push(t("overview.bp.zone_fallback", { asked: bp.unknown_tz, used: bp.tz }));
  return view;
}

function pressureLines(bp) {
  const threshold = t("overview.bp.threshold", bp.threshold);
  const { diary } = bp;
  if (!diary) return { figure: null, lines: [t("overview.bp.no_diary")], threshold };
  const state = diaryState(diary);
  const period = t("overview.bp.period", { first: formatDate(diary.first_day), last: formatDate(diary.last_day) });
  if (state === "followed" && diary.mean) {
    return {
      figure: `${pressure(diary.mean)} ${bp.unit}`,
      lines: [t("overview.bp.protocol", { n: diary.mean.n, period, from: formatDate(diary.mean.from_day) })],
      threshold,
    };
  }
  if (state === "unrecorded") return { figure: null, lines: [t("overview.bp.unrecorded", { period })], threshold };
  return { figure: null, lines: [t("overview.bp.not_followed", { period, min: bp.min_days, n: diary.counted_days })], threshold };
}

/** The person's own words for the doctor, as the visit report keeps them: trimmed, or null if none. */
export const wordsText = (text) => (typeof text === "string" && text.trim()) || null;

/** The one-line receipt: what the critical rules checked in the window, and what they never check. */
export function receiptLine({ checked, panels, fired }, days) {
  const what = checked
    ? t("overview.receipt.checked", { days, n: checked, panels, fired })
    : t("overview.receipt.none", { days });
  return `${what} ${t("overview.receipt.limits")}`;
}

/**
 * The page's blocks, in DESIGN.md's order, and only those with something to say: critical first,
 * always; a block with nothing in it is left out rather than shown with a zero.
 */
export function todayBlocks(data) {
  const { attention } = data;
  const open = attention.out_of_range.length > 0
    || attention.screening.overdue.length > 0
    || attention.screening.no_record.length > 0
    || attention.not_checked.rows.length > 0;
  return [
    attention.critical.length > 0 && "critical",
    data.profile.missing.length > 0 && "profile",
    "words", // never left out: unwritten, it asks for them (DESIGN.md: "not written yet" → the sheet)
    "allergies", // never left out: "none known" is itself something to know, and to doubt
    attention.pending.total > 0 && "pencil",
    open && "open",
    pressureView(data.blood_pressure) && "pressure",
    !open && "counts", // with an open block, its first line
    "receipt",
  ].filter(Boolean);
}
