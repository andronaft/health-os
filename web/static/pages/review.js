// The review page (#58), in plain words: values read from a form (or entered) wait here until a person
// compares them with the form and tells the assistant they match. Written for someone who has never
// seen health-os. Every waiting form carries the pencil stamp ◌; its numbers are set in plain type, not
// italics or hatching. Read-only: confirming happens in the chat with the assistant (MCP), on the
// person's own words, so the page gives them the sentence to send.

import { api } from "../api.js";
import { dataTable, el, emptyState, stamp } from "../components.js";
import { LANG, t } from "../strings.js";
import { copyText } from "./emergency-model.js";
import {
  approvePhrase, correctPhrase, formHeading, formIntro, formStamp, lineName, linesTableOptions, mapPhrase, numberText,
  originalText, printedAs, rejectPhrase, summaryText,
} from "./review-model.js";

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
  // its own class: the button and its status stay readable under the privacy blur, the sentence doesn't
  return el("div", { class: "review-say" }, quote, copy && el("p", { class: "review-copy" }, button, " ", status));
}

function nameCell(row) {
  const printed = printedAs(row);
  return printed ? el("span", {}, lineName(row), el("br"), el("span", { class: "quiet" }, printed)) : lineName(row);
}

// how a cell is drawn, by column; the columns themselves (what sorts, what filters) are the model's
const RENDER = { name: nameCell, number: numberText };

function linesTable(source) {
  const options = linesTableOptions(source);
  return dataTable({
    ...options,
    columns: options.columns.map((column) => ({ ...column, render: RENDER[column.key] ?? column.show })),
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
      el("p", {}, t("review.mismatch.how")),
      sayThis(correctPhrase(source)),
      sayThis(rejectPhrase(source)),
      el("p", {}, t("review.mismatch.reread"))),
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
