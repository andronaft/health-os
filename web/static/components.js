// The pieces every page is built from: status pill, sortable and filterable table, empty and
// error states. Nothing here touches the page until it is called, so the logic can be tested
// without a browser (tests/web_ui.test.mjs).

import { LANG, STAMP_LOCALES, t, tStamp } from "./strings.js";

/**
 * Build an element. Text always goes in as text, never parsed as HTML: records can hold anything.
 * The CSP blocks a `style` attribute: use a class.
 */
export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else node.setAttribute(name, value === true ? "" : value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

// Keys are the values core/normalize.py and the critical-value check store, plus "pending" for a
// value not yet reviewed.
const STATUS_ICONS = { low: "↓", normal: "↔", high: "↑", critical: "‼", pending: "…", unknown: "–" };

/** Anything unrecognised is "unknown": a missing or new status must never pass as in range. */
export function statusKey(status) {
  return Object.hasOwn(STATUS_ICONS, status) ? status : "unknown";
}

export const statusWord = (status) => t(`status.${statusKey(status)}`);

export const statusIcon = (status) => STATUS_ICONS[statusKey(status)];

/** The word and the icon say it; the colour only repeats it. */
export function statusPill(status) {
  const key = statusKey(status);
  return el("span", { class: "pill", "data-status": key },
    el("span", { class: "pill-icon", "aria-hidden": "true" }, statusIcon(key)),
    statusWord(key));
}

// ---- the three stamps: who put a value down -----------------------------------------------------
// ◌ pencil: read by the machine (or entered), not confirmed, counts nowhere
// ● ink:    confirmed: by you, or stored as confirmed with no separate review
// ◉ seal:   shown to a doctor, and only ever set by the person (never "seen by": they know they
//           showed it, not what the doctor read)
// Always with a word: the word carries the status, then the shape; colour never does.

export const STAMP_STATES = ["read", "approved", "shown"];

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attributes, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** The shape alone, drawn in the text's colour: a dotted ring, a dot, a dot in a ring. */
function stampMark(state) {
  const shapes = {
    read: () => [svg("circle", { cx: 8, cy: 8, r: 5.5, fill: "none", stroke: "currentColor", "stroke-width": 1.5, "stroke-dasharray": "2 2.3" })],
    approved: () => [svg("circle", { cx: 8, cy: 8, r: 5.5, fill: "currentColor" })],
    shown: () => [
      svg("circle", { cx: 8, cy: 8, r: 6.75, fill: "none", stroke: "currentColor", "stroke-width": 1.5 }),
      svg("circle", { cx: 8, cy: 8, r: 3.75, fill: "currentColor" }),
    ],
  };
  return svg("svg", { class: "stamp-mark", viewBox: "0 0 16 16", width: 16, height: 16, "aria-hidden": "true", focusable: "false" },
    ...shapes[state]());
}

/** Anything unrecognised is the pencil: a stamp must never claim more than the record says. */
export const stampState = (state) => (STAMP_STATES.includes(state) ? state : "read");

/**
 * "27 November" in `lang`; the year only when it isn't this year's.
 * A moment (an ISO string with a time: when a form was read in, when a value was confirmed) is the
 * day it was in `timeZone`, by default the browser's: the database sends it in its own zone (UTC),
 * where a form read in just after midnight in Valencia is still the day before. A bare date, or any
 * date with `calendar: true` (a form's date, stored as midnight UTC), is that calendar day as sent.
 */
export function stampDate(iso, lang = LANG, today = new Date(), { calendar = false, timeZone } = {}) {
  const text = iso ? String(iso) : "";
  const locale = STAMP_LOCALES[lang] ?? STAMP_LOCALES.en;
  let date;
  let zone = "UTC";
  if (!calendar && /^\d{4}-\d{2}-\d{2}T\d/.test(text)) {
    date = new Date(text);
    zone = timeZone;
  } else {
    const day = formatDate(text);
    if (/^\d{4}-\d{2}-\d{2}$/.test(day)) date = new Date(`${day}T00:00:00Z`);
  }
  if (!date || Number.isNaN(date.getTime())) return "";
  const year = (d) => new Intl.DateTimeFormat("en", { year: "numeric", timeZone: zone }).format(d);
  const nowYear = new Intl.DateTimeFormat("en", { year: "numeric", timeZone }).format(today);
  const options = { day: "numeric", month: "long", timeZone: zone };
  if (year(date) !== nowYear) options.year = "numeric";
  return new Intl.DateTimeFormat(locale, options).format(date);
}

/** Where a value came from, in a stamp's words: { kind: "form", lab } | { kind: "hand" | "demo" }. */
export function stampSource(source, lang = LANG) {
  if (!source) return "";
  if (source.kind === "form") {
    return source.lab ? tStamp(lang, "stamp.source.form", { lab: source.lab }) : tStamp(lang, "stamp.source.form_unnamed");
  }
  return source.kind === "hand" || source.kind === "demo" ? tStamp(lang, `stamp.source.${source.kind}`) : "";
}

/**
 * What a stamp says: { word, detail, text }, text = word + detail, e.g. "confirmed by you on
 * 27 November, from the Demo Lab form". `by`: for "read", "machine" (else it was entered and is only
 * "not confirmed yet"); for "approved", "you" (else it was stored as confirmed, with no review).
 * An unconfirmed value or one stored as confirmed has no date to give: none is invented.
 */
export function stampText({ state, by, date, source } = {}, { lang = LANG, today = new Date(), timeZone } = {}) {
  const key = stampState(state);
  let wordKey = "stamp.shown";
  if (key === "read") wordKey = by === "machine" ? "stamp.read" : "stamp.unconfirmed";
  if (key === "approved") wordKey = by === "you" ? "stamp.approved_you" : "stamp.approved_stored";
  const word = tStamp(lang, wordKey);
  const dated = wordKey === "stamp.unconfirmed" || wordKey === "stamp.approved_stored" ? "" : stampDate(date, lang, today, { timeZone });
  let text = dated ? tStamp(lang, "stamp.dated", { word, date: dated }) : word;
  const from = stampSource(source, lang);
  if (from) text = tStamp(lang, "stamp.sourced", { text, source: from });
  return { word, detail: text.slice(word.length), text };
}

/**
 * A stamp: its shape (hidden from screen readers) and its words, which a screen reader reads as one
 * sentence. The date and source sit in .stamp-detail, which the privacy blur covers.
 */
export function stamp(info = {}, options = {}) {
  const state = stampState(info.state);
  const { word, detail } = stampText(info, options);
  return el("span", { class: "stamp", "data-stamp": state },
    stampMark(state),
    el("span", { class: "stamp-word" }, word),
    detail ? el("span", { class: "stamp-detail" }, detail) : null);
}

const MIN_SPAN_SHARE = 0.05;

/**
 * [low, high] for a small chart's value axis: the data's own range, widened around its middle to
 * at least 5% of the values' size. Stretching min..max over the full height would draw 68.35 →
 * 68.4 kg as a cliff; a series that never changes still sits on the middle line.
 */
export function chartRange(values, share = MIN_SPAN_SHARE) {
  const finite = values.filter(Number.isFinite);
  if (!finite.length) return null;
  const [low, high] = [Math.min(...finite), Math.max(...finite)];
  const middle = (low + high) / 2;
  const span = Math.max(high - low, Math.abs(middle) * share);
  return span ? [middle - span / 2, middle + span / 2] : [low, high];
}

/** The date part of what the API sends: the same date get_health_summary prints for that value. */
export const formatDate = (iso) => (iso ? String(iso).slice(0, 10) : "");

/** "<5 mmol/L" from a row's value, comparator and unit; the text of a non-numeric result. */
export function formatValue({ value, comparator, text, unit }) {
  if (value === null || value === undefined) return text ?? "";
  return [`${comparator ?? ""}${value}`, unit].filter(Boolean).join(" ");
}

/** The range printed on the form: "0–5.2", "≤ 5.2", "≥ 1.2"; "" if it had none. */
export function formatRange({ ref_min: low, ref_max: high }) {
  const has = (bound) => bound !== null && bound !== undefined;
  if (has(low) && has(high)) return `${low}–${high}`;
  if (has(high)) return `≤ ${high}`;
  return has(low) ? `≥ ${low}` : "";
}

/** Nothing to show. The note is on by default: an empty list must never read as "all is well". */
export function emptyState({ title = t("empty.title"), message, note = true } = {}) {
  return el("div", { class: "state" },
    el("p", { class: "state-title" }, title),
    message && el("p", {}, message),
    note && el("p", { class: "state-note" }, t("empty.note")));
}

export function errorState({ title = t("error.title"), message, onRetry } = {}) {
  return el("div", { class: "state state-error", role: "alert" },
    el("p", { class: "state-title" },
      el("span", { class: "state-icon", "aria-hidden": "true" }, "!"), title),
    message && el("p", {}, message),
    onRetry && el("button", { type: "button", onclick: onRetry }, t("error.retry")));
}

const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
const isMissing = (value) =>
  value === null || value === undefined || value === "" || Number.isNaN(value);
const fold = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase();

export const cellValue = (column, row) => (column.value ? column.value(row) : row[column.key]);

/** Missing values go last in both directions: a blank must not look like the lowest result. */
export function sortRows(rows, column, direction = "asc") {
  const sign = direction === "desc" ? -1 : 1;
  return [...rows].sort((x, y) => {
    const a = cellValue(column, x);
    const b = cellValue(column, y);
    if (isMissing(a) || isMissing(b)) return isMissing(a) - isMissing(b);
    if (typeof a === "number" && typeof b === "number") return sign * (a - b);
    return sign * collator.compare(String(a), String(b));
  });
}

/** Rows holding every word of the query somewhere; case and accents don't matter. */
export function filterRows(rows, columns, query) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  if (!words.length) return rows;
  return rows.filter((row) => {
    const texts = columns.map((column) =>
      fold(String((column.text ? column.text(row) : cellValue(column, row)) ?? "")));
    return words.every((word) => texts.some((text) => text.includes(word)));
  });
}

/**
 * A table the user can sort (click a header) and filter (text box). Returns { element, setRows };
 * setRows keeps the sort and the filter, for pages with filters of their own.
 *
 * columns: { key, label, value?, text?, render?, numeric?, wrap?, sortable? }
 *   value(row)   what it sorts by (default row[key]); give numbers as numbers, blanks as null
 *   text(row)    what the filter looks at, if not the value (a status: its word)
 *   render(row)  what the cell shows, if not the value: a string or a node
 *   wrap         long text (a note) may wrap; other cells stay on one line, the table scrolls
 * caption:   names the table for screen readers
 * pending:   (row) => true for values not yet reviewed; such a row must not look like a fact
 * empty:     shown instead of the table when there are no rows (default: emptyState())
 * sort:      initial { key, direction }
 * filterable: false for a short list, where a filter box is only in the way
 */
export function dataTable({ columns, rows, caption, pending, empty = emptyState(), sort, filterable = true }) {
  let data = rows;
  let sortKey = sort?.key;
  let direction = sort?.direction ?? "asc";

  const input = el("input", { type: "search", oninput: draw });
  const count = el("p", { class: "table-count", role: "status" });
  const controls = el("div", { class: "table-controls" },
    el("label", {}, t("table.filter"), " ", input), count);

  const headers = columns.map((column) => {
    const th = el("th", { scope: "col", class: column.numeric ? "num" : null });
    if (column.sortable === false) {
      th.append(column.label);
      return th;
    }
    th.append(el("button", {
      type: "button",
      class: "sort-button",
      onclick: () => {
        direction = sortKey === column.key && direction === "asc" ? "desc" : "asc";
        sortKey = column.key;
        draw();
      },
    }, column.label, el("span", { class: "sort-icon", "aria-hidden": "true" })));
    return th;
  });

  const tbody = el("tbody");
  // scrolls by itself on a phone, so the page doesn't; focusable to scroll it from the keyboard
  const scroller = el("div", { class: "table-scroll", role: "region", "aria-label": caption, tabindex: "0" },
    el("table", {},
      el("caption", { class: "visually-hidden" }, caption),
      el("thead", {}, el("tr", {}, ...headers)),
      tbody));

  const noMatch = el("div", {},
    emptyState({ title: t("table.no_match"), note: false }),
    el("button", {
      type: "button",
      onclick: () => {
        input.value = "";
        draw();
        input.focus();
      },
    }, t("table.clear_filter")));
  const message = el("div", {});

  function renderRow(row) {
    const isPending = Boolean(pending?.(row));
    return el("tr", { "data-pending": isPending }, ...columns.map((column, i) => {
      const content = column.render ? column.render(row) : cellValue(column, row);
      const classes = [column.numeric && "num", column.wrap && "wrap"].filter(Boolean).join(" ");
      const missing = isMissing(content);
      // the heading rides on each cell, for a phone where a row is laid out as a card (Labs)
      return el("td", { class: classes || null, "data-label": column.label, "data-empty": missing || null },
        isPending && i === 0 && el("span", { class: "visually-hidden" }, `${t("status.pending")}: `),
        missing ? "—" : content);
    }));
  }

  function draw() {
    const shown = filterRows(data, columns, input.value);
    const column = columns.find((candidate) => candidate.key === sortKey);
    const ordered = column ? sortRows(shown, column, direction) : shown;
    tbody.replaceChildren(...ordered.map(renderRow));

    columns.forEach((candidate, i) => {
      const sorted = candidate.key === sortKey;
      if (sorted) headers[i].setAttribute("aria-sort", direction === "asc" ? "ascending" : "descending");
      else headers[i].removeAttribute("aria-sort");
      const icon = headers[i].querySelector(".sort-icon");
      if (icon) icon.textContent = sorted ? (direction === "asc" ? "▲" : "▼") : "";
    });

    count.textContent = t("table.count", { shown: ordered.length, total: data.length });
    controls.hidden = !data.length || !filterable;
    scroller.hidden = !ordered.length;
    if (!data.length) message.replaceChildren(empty);
    else if (!ordered.length) message.replaceChildren(noMatch);
    else message.replaceChildren();
  }

  draw();
  return {
    element: el("div", { class: "data-table" }, controls, scroller, message),
    setRows(next) {
      data = next;
      draw();
    },
  };
}
