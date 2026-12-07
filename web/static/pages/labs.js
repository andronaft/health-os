// The Labs page: #/labs is the marker table and the panel matrix; #/labs/<code> is one marker's
// history. Approved values are the facts; pending ones are drawn hollow and counted nowhere.

import { ApiError, api } from "../api.js";
import {
  dataTable, el, emptyState, errorState, formatDate, formatRange, formatValue, statusPill,
} from "../components.js";
import { LANG, t } from "../strings.js";
import {
  GAP_MONTHS, ROW_POINTS, baselineText, cellText, chartLabel, detailOption, filterMarkers, isOutOfRange,
  numberRow, qualitative, qualitativeOption, specimenOptions, specimenWord, statusMark, tableRows,
  tn, trendLines, unconverted,
} from "./labs-model.js";
import { openObservation, valueButton, valueCell } from "./observation.js";
import { rangeBarElement } from "./range-bar.js";

const quiet = (text) => el("p", { class: "quiet" }, text);
const section = (title, ...children) =>
  el("section", { class: "labs-section" }, el("h2", {}, title), ...children);
const markerLink = (row) => el("a", { href: `#/labs/${encodeURIComponent(row.code)}` }, row.name);

/**
 * "06·24 2.9 3.1 ┊ 3.8 09·26": the latest values with their first and last month at the edges,
 * the latest in bold, ┊ before a value that came after a long pause. The visible row is drawn for
 * the eye; a screen reader gets the same numbers with their full dates.
 */
function historyRow(marker) {
  const row = numberRow(marker);
  if (!row) return "";
  const numbers = row.items.flatMap((item) => [
    item.gap ? el("span", { class: "labs-row-gap" }, "┊") : null,
    el(item.last ? "strong" : "span", { class: "labs-row-n" }, item.text),
  ].filter(Boolean));
  return el("span", { class: "labs-row", title: row.label },
    el("span", { class: "visually-hidden" }, row.label),
    el("span", { "aria-hidden": "true", class: "labs-row-line" },
      row.more && el("span", { class: "labs-row-gap" }, "…"),
      el("span", { class: "labs-row-date" }, row.from),
      ...numbers,
      row.to && el("span", { class: "labs-row-date" }, row.to),
      row.latestApart && el("span", { class: "labs-row-gap" }, "→"),
      row.unit && el("span", { class: "labs-row-unit" }, row.unit)));
}

/** ▲ high, ▼ low, ● in range, ‼ critical, ◌ pending — the shape and the word, never colour alone. */
function statusElement(status, row) {
  const mark = statusMark(status, row);
  return el("span", { class: "lab-status", "data-status": mark.key },
    mark.shape && el("span", { class: "lab-status-shape", "aria-hidden": "true" }, mark.shape),
    mark.word);
}

function pendingNotice(total) {
  if (!total) return null;
  return el("p", { class: "labs-pending" },
    statusPill("pending"), " ",
    tn("labs.pending_note", { n: total }), " ",
    el("a", { href: "#/review" }, t("overview.pending.queue")));
}

function markerTable(markers) {
  const table = dataTable({
    caption: t("labs.caption.markers"),
    rows: markers,
    sort: { key: "specimen" },
    empty: emptyState({ message: t("labs.none_filtered") }),
    columns: [
      { key: "name", label: t("labs.col.marker"), render: markerLink },
      { key: "specimen", label: t("labs.col.specimen"), value: (row) => specimenWord(row.specimen) },
      { key: "value", label: t("labs.col.latest"), numeric: true, render: (row) => valueCell(row), text: formatValue },
      { key: "status", label: t("labs.col.status"), value: (row) => statusMark(row.status, row).word, render: (row) => statusElement(row.status, row) },
      {
        key: "range",
        label: t("overview.col.range"),
        value: formatRange,
        sortable: false,
        render: (row) => (formatRange(row)
          ? el("span", { class: "range-cell" }, rangeBarElement(row), " ", formatRange(row))
          : ""),
      },
      {
        key: "history",
        label: t("labs.col.history"),
        value: (row) => row.n, // sorts by how many values there are
        text: (row) => numberRow(row)?.items.map((item) => item.text).join(" ") ?? "",
        render: historyRow,
      },
      { key: "at", label: t("labs.col.date"), render: (row) => formatDate(row.at) },
      {
        key: "pending",
        label: t("labs.col.pending"),
        numeric: true,
        value: (row) => row.pending || null,
        render: (row) => (row.pending ? t("labs.pending_badge", { n: row.pending }) : ""),
      },
    ],
  });

  const outOnly = el("input", { type: "checkbox", onchange: update });
  const specimen = el("select", { onchange: update },
    el("option", { value: "" }, t("labs.filter.all")),
    ...specimenOptions(markers).map(({ code, label }) => el("option", { value: code }, label)));
  function update() {
    table.setRows(filterMarkers(markers, { outOfRangeOnly: outOnly.checked, specimen: specimen.value }));
  }
  const outCount = markers.filter(isOutOfRange).length;
  return el("div", {},
    el("div", { class: "labs-filters" },
      el("label", {}, outOnly, " ", t("labs.filter.out_only", { n: outCount })),
      el("label", {}, t("labs.filter.specimen"), " ", specimen)),
    table.element);
}

function matrixCell(cell) {
  if (!cell) return el("td", { class: "matrix-empty" }, el("span", { class: "visually-hidden" }, t("labs.matrix.no_value")));
  const mark = statusMark(cell.status);
  return el("td", { class: "matrix-cell", "data-status": mark.key },
    valueButton(cell.id, el("span", {}, cellText(cell))), " ",
    el("span", { class: "lab-status-shape", "aria-hidden": "true" }, mark.shape),
    el("span", { class: "visually-hidden" }, ` ${mark.word}`));
}

function matrixSection({ dates, older_dates: older, rows }) {
  if (!rows.length) return null;
  return section(t("labs.matrix.title"),
    quiet(t("labs.matrix.note", { n: dates.length })),
    older > 0 && quiet(tn("labs.matrix.older", { n: older })),
    el("div", { class: "table-scroll", role: "region", "aria-label": t("labs.matrix.title"), tabindex: "0" },
      el("table", { class: "matrix" },
        el("caption", { class: "visually-hidden" }, t("labs.matrix.caption")),
        el("thead", {}, el("tr", {},
          el("th", { scope: "col" }, t("labs.col.marker")),
          ...dates.map((date) => el("th", { scope: "col", class: "num" }, formatDate(date))))),
        el("tbody", {}, ...rows.map((row) => el("tr", {},
          el("th", { scope: "row" }, markerLink(row)),
          ...dates.map((date) => matrixCell(row.cells[date]))))))));
}

const byName = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

async function renderIndex(view) {
  const data = await api(`labs?lang=${LANG}`);
  // the table sorts by specimen and keeps this order inside each group: alphabetical
  data.markers.sort((a, b) => byName.compare(a.name, b.name));
  if (!data.markers.length) {
    view.replaceChildren(pendingNotice(data.pending) ?? "", emptyState({ message: t("labs.none") }));
    return;
  }
  view.replaceChildren(el("div", { class: "labs" },
    pendingNotice(data.pending),
    quiet(t("labs.note")),
    markerTable(data.markers),
    quiet(t("labs.row.note", { n: ROW_POINTS, months: GAP_MONTHS })),
    matrixSection(data.matrix)));
}

function valuesTable(data) {
  return dataTable({
    caption: t("labs.caption.values", { name: data.name }),
    rows: tableRows(data),
    pending: (row) => row.pending,
    filterable: false,
    sort: { key: "at", direction: "desc" },
    columns: [
      { key: "at", label: t("labs.col.date"), render: (row) => formatDate(row.at) },
      {
        key: "value",
        label: data.unit ? t("labs.col.value_in", { unit: data.unit }) : t("labs.col.value"),
        numeric: true,
        value: (row) => row.value,
        render: (row) => valueButton(row.id,
          el("span", { class: row.pending ? "value-pending" : null }, String(row.value ?? row.original.text ?? ""))),
      },
      { key: "form", label: t("labs.col.on_form"), value: (row) => formatValue(row.original) },
      {
        key: "range",
        label: t("overview.col.range"),
        sortable: false,
        value: (row) => formatRange(row.original),
        render: (row) => (formatRange(row.original)
          ? el("span", { class: "range-cell" }, rangeBarElement({ ...row.original, status: row.status }, { pending: row.pending }), " ", formatRange(row.original))
          : ""),
      },
      {
        key: "status",
        label: t("labs.col.status"),
        value: (row) => statusMark(row.pending ? "pending" : row.status, row.original).word,
        render: (row) => statusElement(row.pending ? "pending" : row.status, row.original),
      },
    ],
  });
}

let repaintOnTheme = null;

async function drawDetail(chartBox, toggle, data) {
  const { drawChart, tokenColor } = await import("../chart.js"); // 1 MB: only when there is a chart
  const colors = () => ({
    ink: tokenColor("--fg"), muted: tokenColor("--muted"), band: tokenColor("--band"),
    edge: tokenColor("--control-border"), low: tokenColor("--low"), high: tokenColor("--high"),
    critical: tokenColor("--critical"), baseline: tokenColor("--chart-2"), pending: tokenColor("--pending"),
  });
  const instance = await drawChart(chartBox, detailOption(data, { colors: colors() }), { label: chartLabel(data) });
  // a point opens its drawer; from the keyboard, the values table under the chart does the same
  instance?.on("click", (params) => params.data?.point?.id && openObservation(params.data.point.id, chartBox));
  if (!instance) return instance;
  const redraw = () =>
    instance.setOption(detailOption(data, { baseline: Boolean(toggle?.checked), colors: colors() }), true);
  if (toggle) {
    toggle.disabled = false;
    toggle.addEventListener("change", redraw);
  }
  // the points and the ruler carry the theme's own colours: a theme switch (or printing, which
  // switches to light) repaints them. One listener at a time: the next chart drawn replaces it
  if (repaintOnTheme) document.removeEventListener("themechange", repaintOnTheme);
  repaintOnTheme = () => {
    if (chartBox.isConnected && !instance.isDisposed()) redraw();
  };
  document.addEventListener("themechange", repaintOnTheme);
  return instance;
}

async function renderMarker(view, code) {
  let data;
  try {
    data = await api(`labs/${encodeURIComponent(code)}?lang=${LANG}`);
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) {
      view.replaceChildren(errorState({ title: t("labs.detail.not_found", { code }) }),
        el("p", {}, el("a", { href: "#/labs" }, t("labs.detail.back"))));
      return;
    }
    throw err;
  }
  if (!view.isConnected) return; // the user moved on while it loaded: that page has its own heading
  const heading = view.parentElement.querySelector("h1");
  if (heading) heading.textContent = data.name;
  document.title = `${data.name} · health-os`;

  const numeric = data.points.filter((p) => p.value !== null);
  const numericPending = data.pending.filter((p) => p.value !== null);
  const texts = qualitative(data.points).length + qualitative(data.pending).length;
  const notConverted = unconverted(data.points).length;
  const meta = [specimenWord(data.specimen), data.unit && t("labs.detail.unit", { unit: data.unit }),
    data.loinc && `LOINC ${data.loinc}`].filter(Boolean).join(" · ");

  // focusable by script only: closing a drawer opened from a point gives the focus back here
  const chartBox = numeric.length || numericPending.length ? el("div", { class: "labs-chart", tabindex: "-1" }) : null;
  const textBox = texts ? el("div", { class: "labs-chart labs-chart-text", tabindex: "-1" }) : null;
  const toggle = el("input", { type: "checkbox", disabled: true });
  const hasBaseline = data.baseline.mean !== null && data.baseline.mean !== undefined;

  view.replaceChildren(el("div", { class: "labs-detail" },
    el("p", {}, el("a", { href: "#/labs" }, t("labs.detail.back"))),
    quiet(meta),
    data.pending.length > 0 && el("p", { class: "labs-pending" }, statusPill("pending"), " ",
      tn("labs.detail.pending", { n: data.pending.length })),
    !data.points.length && !data.pending.length && emptyState({ message: t("labs.detail.empty") }),
    chartBox,
    chartBox && quiet(t("labs.detail.range_note")),
    notConverted > 0 && quiet(tn("labs.detail.unconverted", { n: notConverted, unit: data.unit ?? "" })),
    textBox && el("h2", {}, t("labs.detail.qualitative")),
    textBox,
    section(t("labs.trend.title"), ...trendLines(data.trend, data.unit).map((line) => el("p", {}, line)),
      quiet(t("labs.trend.note"))),
    section(t("labs.baseline.title"),
      el("p", {}, baselineText(data.baseline, data.unit)),
      hasBaseline && chartBox && el("label", {}, toggle, " ", t("labs.baseline.toggle", { sigmas: data.baseline.sigmas })),
      quiet(t("labs.baseline.note"))),
    section(t("labs.detail.values"), valuesTable(data).element)));

  if (chartBox) await drawDetail(chartBox, hasBaseline ? toggle : null, data);
  if (textBox) {
    const { drawChart, tokenColor } = await import("../chart.js");
    const text = await drawChart(textBox, qualitativeOption(data, { colors: { pending: tokenColor("--pending") } }),
      { label: t("labs.chart.label_text", { name: data.name, n: texts }) });
    text?.on("click", (params) => params.data?.point?.id && openObservation(params.data.point.id, textBox));
  }
}

export function render(view, [code] = []) {
  return code ? renderMarker(view, code) : renderIndex(view);
}
