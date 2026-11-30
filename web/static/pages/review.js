// The review page (#58), in plain words: values read from a form (or entered) wait here until a person
// compares them with the form and tells the assistant they match. Written for someone who has never
// seen health-os. Every waiting form carries the pencil stamp ◌; its numbers are set in plain type, not
// italics or hatching. Read-only: confirming happens in the chat with the assistant (MCP), on the
// person's own words, so the page gives them the sentence to send.

import { api } from "../api.js";
import { dataTable, el, emptyState, formatDate, formatRange, stamp, stampDate } from "../components.js";
import { LANG, t } from "../strings.js";
import { copyText } from "./emergency-model.js";
import {
  approvePhrase, formHeading, formIntro, formStamp, lineName, lineNote, mapPhrase, numberText, originalText,
  printedAs, summaryText,
} from "./review-model.js";

const FILTER_ABOVE = 8;
const quiet = (text) => el("p", { class: "quiet" }, text);

/** The old way, for a browser without the Clipboard API: a selected off-screen textarea. */
function execCopy(text) {
  const area = el("textarea", { class: "visually-hidden", readonly: true, "aria-hidden": "true" });
  area.value = text;
  document.body.append(area);
  area.select();
  try {
    return document.execCommand("copy");
  } finally {
    area.remove();
  }
}

/** A sentence to send the assistant, with a Copy button; if copying is blocked, the text is selected. */
function sayThis(text, { copy = true } = {}) {
  const quote = el("blockquote", { class: "review-say-text" }, text);
  const status = el("span", { class: "review-copy-status", role: "status" });
  const button = copy && el("button", {
    type: "button",
    onclick: async () => {
      const result = await copyText(text, navigator.clipboard, execCopy);
      status.textContent = t(result === "copied" ? "review.copied" : "review.copy_failed");
      if (result !== "copied") {
        const range = document.createRange();
        range.selectNodeContents(quote);
        window.getSelection().removeAllRanges();
        window.getSelection().addRange(range);
      }
      clearTimeout(button.timer);
      button.timer = setTimeout(() => { status.textContent = ""; }, 4000);
    },
  }, t("review.copy"));
  return el("div", { class: "review-say" }, quote, copy && el("p", {}, button, " ", status));
}

function nameCell(row) {
  const printed = printedAs(row);
  return printed ? el("span", {}, lineName(row), el("br"), el("span", { class: "quiet" }, printed)) : lineName(row);
}

function linesTable(source) {
  return dataTable({
    caption: t("review.table.caption", { form: formHeading(source) }),
    rows: source.rows,
    filterable: source.rows.length > FILTER_ABOVE,
    columns: [
      { key: "name", label: t("review.col.test"), value: lineName, render: nameCell },
      { key: "number", label: t("review.col.number"), numeric: true, value: (row) => row.value, render: numberText, text: numberText },
      { key: "unit", label: t("review.col.unit"), value: (row) => row.unit ?? null },
      { key: "at", label: t("review.col.date"), value: (row) => formatDate(row.at), render: (row) => stampDate(row.at) },
      { key: "range", label: t("review.col.range"), value: formatRange, sortable: false },
      { key: "note", label: t("review.col.note"), wrap: true, value: lineNote },
      // why a line came back to be checked again, when it says: most lines have no notes
      source.rows.some((row) => row.notes) && { key: "notes", label: t("review.col.notes"), wrap: true, sortable: false },
    ].filter(Boolean),
  });
}

function formSection(source) {
  const unmapped = source.rows.filter((row) => row.unmapped);
  const mapped = source.rows.length - unmapped.length;
  return el("section", { class: "review-source" },
    // names the form (lab, date): data, blurred with the record under the privacy blur
    el("h2", { class: "private" }, formHeading(source)),
    el("p", { class: "review-stamp" }, stamp(formStamp(source))),
    el("p", {}, formIntro(source)),
    el("p", {}, originalText(source)),
    el("h3", {}, t("review.check.title")),
    el("p", { class: "review-check" }, t("review.check.how")),
    linesTable(source).element,
    unmapped.length > 0 && el("div", { class: "review-step" },
      el("h3", {}, t("review.unmapped.title")),
      el("p", {}, t("review.unmapped.how")),
      ...unmapped.map((row) => sayThis(mapPhrase(source, row), { copy: false }))),
    mapped > 0 && el("div", { class: "review-step" },
      el("h3", {}, t("review.match.title")),
      el("p", {}, t(unmapped.length ? "review.match.how_partial" : "review.match.how")),
      sayThis(approvePhrase(source))),
    el("div", { class: "review-step" },
      el("h3", {}, t("review.mismatch.title")),
      el("p", {}, t("review.mismatch.how"))),
    el("details", { class: "review-tech" },
      el("summary", {}, t("review.tech.title")),
      el("p", {}, t("review.tech.id"), " ", el("code", {}, source.source_id)),
      source.channel && el("p", {}, t("review.tech.channel"), " ", el("code", {}, source.channel)),
      el("p", {}, t("review.tech.tools"))));
}

export async function render(view) {
  const data = await api(`review?lang=${LANG}`);
  if (!data.total) {
    view.replaceChildren(emptyState({ message: t("review.none") }));
    return;
  }
  view.replaceChildren(el("div", { class: "review" },
    el("p", { class: "review-summary" }, summaryText(data)),
    data.alarming > 0 && el("p", { class: "review-alarming", role: "alert" },
      t(data.alarming === 1 ? "review.alarming_one" : "review.alarming", { n: data.alarming }), " ",
      el("a", { href: "#/overview" }, t("review.alarming_link"))),
    el("section", { class: "review-what" },
      el("h2", {}, t("review.what.title")),
      el("p", {}, t("review.what.body")),
      el("p", {}, t("review.what.read_only")),
      el("ol", {},
        el("li", {}, t("review.what.step1")),
        el("li", {}, t("review.what.step2")),
        el("li", {}, t("review.what.step3")))),
    ...data.sources.map(formSection)));
}
