// The home page, "Today": only what needs the user, in DESIGN.md's order — critical values first,
// above everything (they must never be something the user scrolls to), then allergies, what waits
// for review, what is still open, home blood pressure as one number, and a one-line receipt. A
// block with nothing to say is left out rather than shown with a zero: on a quiet day the page is
// short, and that is right.

import { ApiError, api, explain } from "../api.js";
import { el, formatDate, formatRange, formatValue, statusPill } from "../components.js";
import { valueButton } from "./observation.js";
import { LANG, t } from "../strings.js";
import { loadQuestions } from "./report-model.js";
import {
  allergyText, coverageLines, markerHref, outNote, pencilLine, pencilShown, pressureView, profileProblems, receiptLine,
  staleText, todayBlocks, visitQuestions, wordsText,
} from "./overview-model.js";

const quiet = (text) => el("p", { class: "quiet" }, text);

const section = (name, title, ...children) =>
  el("section", { class: `overview-section today-${name}`, "aria-labelledby": `today-${name}` },
    el("h2", { id: `today-${name}` }, title), ...children);

function criticalRow(row) {
  return el("li", { class: "critical-row" },
    el("p", { class: "critical-value" },
      valueButton(row.id, el("strong", { class: row.pending ? "value-pending" : null }, `${row.name} ${formatValue(row)}`)),
      " · ",
      el("span", { class: "nowrap" }, formatDate(row.at)),
      " ",
      !row.unverifiable && statusPill("critical"),
      row.pending && statusPill("pending")),
    row.message && el("p", {}, row.message),
    row.unverifiable && el("p", {}, t(row.limit ? "overview.critical.limit" : "overview.critical.unverifiable")),
    row.pending && !row.unverifiable && el("p", {}, t("overview.critical.pending")));
}

function criticalBlock({ attention: { critical, disclaimer } }) {
  return el("section", { class: "critical", role: "alert" },
    el("h2", {}, el("span", { class: "state-icon", "aria-hidden": "true" }, "‼"), t("overview.critical.title")),
    el("ul", {}, ...critical.map(criticalRow)),
    el("p", { class: "critical-disclaimer" }, disclaimer));
}

function profileBlock({ profile }) {
  return el("section", { class: "profile-problem" },
    el("p", { class: "state-title" }, t("overview.profile.not_filled")),
    el("ul", {}, ...profileProblems(profile).map((text) => el("li", {}, text))),
    el("p", {}, t("overview.profile.fix")));
}

function storage() {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

// the person's own words, from the visit report's box: they stay in this browser, never on the server
function wordsBlock() {
  const text = wordsText(loadQuestions(storage()));
  return section("words", t("overview.words.title"),
    text ? el("blockquote", { class: "today-words-text" }, text) : quiet(t("overview.words.empty")),
    el("p", { class: "quiet" },
      el("a", { href: "#/report" }, t(text ? "overview.words.edit" : "overview.words.write")),
      ` · ${t("overview.words.local")}`));
}

// the Record page's ink frame: an allergy is critical information, but not news, so not red
function allergiesBlock({ allergies }) {
  if (!allergies.length) {
    return el("section", { class: "rec-allergies rec-allergies-none" },
      el("h2", {}, t("overview.allergies.title")),
      el("p", {}, t("overview.allergies.none")));
  }
  return el("section", { class: "rec-allergies", "aria-labelledby": "today-allergies" },
    el("h2", { id: "today-allergies" },
      el("span", { class: "state-icon", "aria-hidden": "true" }, "⚠"),
      t("overview.allergies.count", { n: allergies.length })),
    el("ul", {}, ...allergies.map((a) => el("li", {}, el("strong", {}, allergyText(a))))));
}

// "pencil": read by the machine, not facts yet. One line per form, no numbers: those wait on the
// review page, next to the form they came from.
function pencilBlock({ attention: { pending } }) {
  const { shown, more } = pencilShown(pending.sources);
  return section("pencil", t("overview.pencil.title", { n: pending.total }),
    el("ul", { class: "plain today-lines" }, ...shown.map((source) => el("li", {},
      el("span", { class: "today-mark", "aria-hidden": "true" }, "◌ "),
      pencilLine(source),
      source.alarming > 0 && ` · ${t("overview.pencil.alarming", { n: source.alarming })}`))),
    more > 0 && quiet(t("overview.pencil.more", { n: more })),
    el("p", {}, el("a", { href: "#/review" }, t("overview.pencil.review"))));
}

// one line per value: name, value, its status, the form's range, date, how long it has been out
function outRow(row) {
  const href = markerHref(row);
  const range = formatRange(row);
  const note = outNote(row);
  return el("li", { class: "today-value" },
    href ? el("a", { href }, row.name) : row.name,
    " ",
    el("strong", {}, formatValue(row)),
    " ",
    statusPill(row.status),
    el("span", { class: "quiet" },
      range && ` · ${t("overview.out.range", { range })}`,
      ` · ${formatDate(row.at)}`,
      note && ` · ${note}`));
}

const screeningName = ({ code, label }) => {
  const key = `overview.screening.code.${code}`;
  const name = t(key);
  return name === key ? label : name; // a rule added later still shows, if only in English
};

function countsLine({ coverage }) {
  const { sentence, rest } = coverageLines(coverage);
  return el("p", { class: "today-counts" }, [sentence, ...rest].join(" · "));
}

async function markShown(question, view, button) {
  button.disabled = true;
  button.textContent = t("overview.out.shown_saving");
  try {
    const body = {
      observation_ids: question.ids,
      shown_on: String(question.date).slice(0, 10),
    };
    if (question.visit_id) body.visit_id = question.visit_id;
    await api("shown", { method: "POST", body });
  } catch (err) {
    button.disabled = false;
    button.textContent = t("overview.out.shown_yes");
    const note = button.parentElement;
    if (note && !note.querySelector("[data-shown-error]")) {
      note.append(el("p", { class: "quiet", "data-shown-error": "1" },
        err instanceof ApiError ? explain(err) : t("overview.out.shown_error")));
    }
    return;
  }
  if (view?.isConnected) await render(view);
}

function loopQuestion(question, view) {
  return el("div", { class: "today-loop" },
    el("p", {}, question.text),
    el("p", {},
      el("button", { type: "button", onclick: (event) => markShown(question, view, event.currentTarget) },
        t("overview.out.shown_yes")),
      " ",
      el("span", { class: "quiet" }, t("overview.out.shown_note"))));
}

// what is still open: out of range, overdue, not checked for long — each only when there is one
function openBlock(data, view) {
  const { out_of_range: out, screening, not_checked: stale } = data.attention;
  return section("open", t("overview.open.title"),
    countsLine(data),
    out.length > 0 && el("ul", { class: "plain today-lines" }, ...out.map(outRow)),
    ...visitQuestions(out).map((question) => loopQuestion(question, view)),
    screening.overdue.length > 0 && el("p", {},
      t("overview.screening.overdue", { n: screening.overdue.length }), " ",
      screening.overdue.map((row) =>
        `${screeningName(row)} (${t("overview.screening.last_done", { date: formatDate(row.last_done) })})`).join(", ")),
    // due and never recorded: quiet, folded, but here — the home page is the only place for them
    screening.no_record.length > 0 && el("details", {},
      el("summary", {}, t("overview.screening.no_record", { n: screening.no_record.length })),
      el("ul", { class: "plain" }, ...screening.no_record.map((row) => el("li", {}, screeningName(row))))),
    stale.rows.length > 0 && el("p", {},
      t("overview.stale.title", { months: stale.months, n: stale.rows.length }), " ",
      stale.rows.map(staleText).join("; ")));
}

function pressureBlock({ blood_pressure: bp }) {
  const view = pressureView(bp);
  return section("pressure", t("overview.bp.title"),
    view.figure && el("p", { class: "figure" }, view.figure),
    ...view.lines.map((line) => el("p", {}, line)),
    el("p", { class: "quiet" }, view.threshold, " · ", el("a", { href: "#/vitals" }, t("overview.bp.more"))));
}

const countsBlock = (data) => el("section", { class: "overview-section today-counts-only" }, countsLine(data));

const receiptBlock = ({ receipt, window: { days } }) =>
  el("p", { class: "quiet today-receipt" }, receiptLine(receipt, days));

const BLOCKS = {
  critical: criticalBlock,
  profile: profileBlock,
  words: wordsBlock,
  allergies: allergiesBlock,
  pencil: pencilBlock,
  open: openBlock,
  pressure: pressureBlock,
  counts: countsBlock,
  receipt: receiptBlock,
};

export async function render(view) {
  const query = new URLSearchParams({ lang: LANG });
  // the diary's days and its mornings and evenings are read in the browser's zone, as on Vitals
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  if (zone) query.set("tz", zone);
  const data = await api(`overview?${query}`);
  if (!view.isConnected) return;
  view.replaceChildren(el("div", { class: "overview" },
    ...todayBlocks(data).map((block) => BLOCKS[block](data, view))));
}
