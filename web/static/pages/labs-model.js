// What the Labs page says and draws, from what /api/v1/labs and /api/v1/labs/<code> send. Nothing
// here touches the page, so it can be tested without a browser (tests/web_ui.test.mjs).

import { formatDate, formatRange, formatValue, statusKey, statusWord } from "../components.js";
import { t } from "../strings.js";

const OUT = new Set(["low", "high", "critical"]);

/** t() with "<key>_one" for n = 1 ("1 value is", "2 values are"). */
export const tn = (key, vars) => t(vars.n === 1 ? `${key}_one` : key, vars);

/** A latest value outside the range on its form. */
export const isOutOfRange = (marker) => OUT.has(marker.status);

/** A specimen's word; a marker without one is "other", a specimen added later keeps its code. */
export function specimenWord(specimen) {
  if (!specimen) return t("labs.specimen.other");
  const key = `labs.specimen.${specimen}`;
  const word = t(key);
  return word === key ? specimen : word;
}

/** The specimens the table can be narrowed to, in their words' order. */
export function specimenOptions(markers) {
  const codes = [...new Set(markers.map((marker) => marker.specimen ?? ""))];
  return codes
    .map((code) => ({ code, label: specimenWord(code || null) }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** The table's rows under the page's own filters; the text filter is the table's. */
export function filterMarkers(markers, { outOfRangeOnly = false, specimen = "" } = {}) {
  return markers.filter((marker) =>
    (!outOfRangeOnly || isOutOfRange(marker)) && (!specimen || (marker.specimen ?? "") === specimen));
}

/** "5 since 2024-05-31", or the one date when there is a single value. */
export const historyText = ({ n, first_at: first, at }) =>
  (n > 1 ? t("labs.history", { n, date: formatDate(first) }) : t("labs.history_one", { date: formatDate(at) }));

// ---- the row of numbers (the table's history column) -------------------------------------------
// Numbers, not a sparkline: a line through 1–6 points suggests a shape the data can't carry, while
// the numbers can be checked against the forms and read in black and white (docs: design direction,
// "a row of numbers instead of a sparkline").

export const GAP_MONTHS = 9; // a longer pause between two values is marked ┊
export const ROW_POINTS = 6; // as many values as web/labs.py ROW_POINTS sends

/** "06·24": month and year, for the row's edges. */
export function monthYear(iso) {
  const day = formatDate(iso);
  return day ? `${day.slice(5, 7)}·${day.slice(2, 4)}` : "";
}

/**
 * True when `later` is more than `months` calendar months after `earlier`. A day the target month
 * doesn't have is its last day: 31 May + 9 months is 29 February, not 2 March.
 */
export function farApart(earlier, later, months = GAP_MONTHS) {
  const [y, m, d] = formatDate(earlier).split("-").map(Number);
  const lastDay = new Date(Date.UTC(y, m - 1 + months + 1, 0)).getUTCDate();
  const limit = Date.UTC(y, m - 1 + months, Math.min(d, lastDay));
  const [y2, m2, d2] = formatDate(later).split("-").map(Number);
  return Date.UTC(y2, m2 - 1, d2) > limit;
}

/**
 * A number of the row, with its comparator ("<5" is not 5). As stored when it has at most 2
 * decimals, as forms print them ("3.8", "145.35", "12345": a whole number is never rounded);
 * a longer fraction comes from a unit conversion and is cut to 3 significant digits, never
 * fewer than its whole part (4.9959 → "5", 0.012345 → "0.0123", 123.456 → "123").
 */
export function rowNumber({ value, comparator }) {
  const decimals = (String(value).split(".")[1] ?? "").length;
  let shown = String(value);
  if (decimals > 2) {
    const whole = Math.abs(Math.trunc(value));
    shown = whole >= 100 ? String(Math.round(value)) : String(Number(value.toPrecision(3)));
  }
  return `${comparator ?? ""}${shown}`;
}

/**
 * The row of a marker's latest approved values, oldest first:
 *   { from: "06·24", to: "09·26", items: [{ text, at, gap, last }], more, unit, label }
 * `gap` marks a value more than GAP_MONTHS after the one before it; `last` the marker's latest
 * value (the one the status is about), only if it is in the row: a latest result in words or in a
 * unit with no conversion has no number here, and then `latestApart` is true and no number is
 * bold. `more` is true when there are older numbers than the row shows (it then starts with "…");
 * `unit` is set only when the row is not in the latest value's unit.
 * null when there is nothing to show.
 */
export function numberRow(marker) {
  const points = marker.history ?? [];
  if (!points.length) return null;
  const latestApart = points.at(-1).id !== marker.id;
  const items = points.map((p, i) => ({
    text: rowNumber(p),
    at: p.at,
    gap: i > 0 && farApart(points[i - 1].at, p.at),
    last: !latestApart && i === points.length - 1,
  }));
  const unit = marker.history_unit ?? null;
  const values = items.map((item) =>
    `${item.gap ? `${t("labs.row.gap", { months: GAP_MONTHS })}, ` : ""}${item.text} (${formatDate(item.at)})`);
  const more = (marker.history_total ?? items.length) > items.length;
  const label = [
    t(unit ? "labs.row.label_unit" : "labs.row.label",
      { name: marker.name, n: items.length, unit: unit ?? "", values: values.join("; ") }),
    more && t("labs.row.more", { n: marker.history_total }),
    latestApart && t("labs.row.latest_apart", { date: formatDate(marker.at) }),
  ].filter(Boolean).join(". ");
  return {
    from: monthYear(points[0].at),
    to: points.length > 1 ? monthYear(points.at(-1).at) : "",
    items,
    more,
    latestApart,
    unit,
    label,
  };
}

// ---- status by shape -------------------------------------------------------------------------
// ▲ above · ▼ below · ● in range · ‼ critical, always with the word; colour only repeats an
// out-of-range status, and red is the critical one's alone. In range is grey and has no pill, but
// is not silent either: "● in range" is not "no range".

const SHAPES = { low: "▼", normal: "●", high: "▲", critical: "‼", pending: "◌", unknown: "" };

/** The status's shape and word: { key, shape, word }. A value with no range says "no range". */
export function statusMark(status, row = {}) {
  const key = statusKey(status);
  const noRange = key === "unknown" && !formatRange(row) && row.ref_min !== undefined;
  return { key, shape: SHAPES[key], word: noRange ? t("labs.status.no_range") : statusWord(key) };
}

/** A matrix cell: the value without its unit (the marker's page has it), or "" for no value. */
export const cellText = (cell) => (cell ? formatValue({ ...cell, unit: null }) : "");

const formatP = (p) => (p < 0.001 ? "< 0.001" : `≈ ${p.toFixed(3)}`);

/** The trend in words, with what it was computed on. Pending values never count. */
export function trendLines(trend, unit) {
  if (!trend || trend.n < trend.min_n) {
    return [t("labs.trend.too_few", { n: trend?.n ?? 0, min: trend?.min_n ?? 5 })];
  }
  const vars = { n: trend.n, from: formatDate(trend.from), to: formatDate(trend.to) };
  const words = { increasing: "labs.trend.increasing", decreasing: "labs.trend.decreasing" };
  const lines = [t(words[trend.direction] ?? "labs.trend.none", vars)];
  if (trend.p !== null && trend.p !== undefined) lines.push(t("labs.trend.p", { p: formatP(trend.p) }));
  if (trend.slope_per_year !== null && trend.slope_per_year !== undefined) {
    const slope = Number(trend.slope_per_year.toPrecision(3));
    lines.push(t("labs.trend.slope", { slope: slope > 0 ? `+${slope}` : String(slope), unit: unit ?? "" }).trim());
  }
  return lines;
}

const short = (n) => String(Number(n.toPrecision(4)));

/** What the baseline is, or why there is none. */
export function baselineText({ n, min_n: min, mean, low, high, sigmas }, unit) {
  if (mean === null || mean === undefined) return t("labs.baseline.too_few", { n, min });
  return t("labs.baseline.range", {
    low: short(low), high: short(high), mean: short(mean), n, sigmas, unit: unit ?? "",
  });
}

/** Approved values that have a text and no number (qualitative), or none that fits the chart. */
export const qualitative = (points) => points.filter((p) => p.value === null && p.original.text);
/** Approved numbers that couldn't be converted to the chart's unit. */
export const unconverted = (points) => points.filter((p) => p.value === null && p.original.value !== null && p.original.value !== undefined);

/** The point's lines for the chart's tooltip: canonical value, the form's value and range. */
export function pointText(point, unit) {
  const lines = [
    `${formatDate(point.at)}: ${[point.value ?? point.original.text, unit].filter((part) => part !== null && part !== undefined && part !== "").join(" ")}`,
  ];
  const onForm = formatValue(point.original);
  if (point.value !== null && onForm && (point.original.unit ?? "") !== (unit ?? "")) {
    lines.push(t("labs.point.form", { value: onForm }));
  }
  const range = formatRange(point.original);
  if (!range) lines.push(t("labs.point.no_range"));
  else if (point.range?.unconverted) lines.push(t("labs.point.range_unconverted", { range, unit: point.original.unit ?? "" }));
  else lines.push(t("labs.point.range", { range: [range, point.original.unit].filter(Boolean).join(" ") }));
  lines.push(point.pending ? t("labs.point.pending") : statusWord(point.status));
  return lines.join("\n");
}

export function chartLabel(data) {
  const shown = data.points.filter((p) => p.value !== null);
  const pending = data.pending.filter((p) => p.value !== null).length;
  if (!shown.length) return t("labs.chart.label_pending", { name: data.name, pending });
  return t("labs.chart.label", {
    name: data.name,
    n: shown.length,
    first: formatDate(shown[0].at),
    last: formatDate(shown.at(-1).at),
    pending,
  });
}

const HOLLOW = (color) => ({ color: "transparent", borderColor: color, borderWidth: 2 });
const MIN_LINE = 3; // fewer values are dots: a line through two points draws a trend that isn't one

// a point's shape says its status, as everywhere: ▲ high, ▼ low, ● in range; critical is a
// diamond with "‼" over it. A status with no word for it (no range on the form) is hollow.
const LOW_SYMBOL = "path://M0,0 L10,0 L5,9 Z";
const SYMBOLS = { high: "triangle", low: LOW_SYMBOL, normal: "circle", critical: "diamond" };

/** The ECharts symbol and colour of an approved point, from its status. */
export function pointSymbol(status, colors = {}) {
  const key = statusKey(status);
  if (!SYMBOLS[key]) return { symbol: "circle", itemStyle: HOLLOW(colors.ink) };
  const color = { high: colors.high, low: colors.low, critical: colors.critical }[key] ?? colors.ink;
  return {
    symbol: SYMBOLS[key],
    symbolSize: key === "normal" ? 8 : 12,
    itemStyle: { color },
    ...(key === "critical" && { label: { show: true, position: "top", formatter: "‼", color, fontWeight: 700 } }),
  };
}

/**
 * The form's ruler over time: each form's range holds from its value until the next value with a
 * range (the last one to the chart's edge), so a change of lab is a step, not a bar that looks like
 * data. [x, low, high, nextX, label]; an open side (no limit) is NaN.
 */
export function rangeSteps(points) {
  const banded = points.filter((p) => p.value !== null && p.range && !p.range.unconverted);
  return banded.map((p, i) => {
    const next = banded[i + 1];
    const label = formatRange({ ref_min: p.range.min, ref_max: p.range.max });
    const before = banded[i - 1];
    const same = before && before.range.min === p.range.min && before.range.max === p.range.max;
    return [Date.parse(p.at), p.range.min ?? NaN, p.range.max ?? NaN,
      next ? Date.parse(next.at) : NaN, same ? "" : label];
  });
}

/** A fill fading out toward an open side: the band has no limit there, so no edge either. */
const fade = (color, towardTop) => ({
  type: "linear", x: 0, y: 0, x2: 0, y2: 1,
  colorStops: towardTop
    ? [{ offset: 0, color: "transparent" }, { offset: 1, color }]
    : [{ offset: 0, color }, { offset: 1, color: "transparent" }],
});

/**
 * The marker's chart: approved values in ink, each point shaped by its status (colour only when it
 * is out of range); under them the form's ruler, a grey step band with an edge at each printed
 * limit and a fading open side labelled with its limit ("≤ 3"); pending values as hollow dots
 * labelled "unverified", not joined to the line; optionally the personal baseline. Fewer than 3
 * values are dots, not a line. Values are in the marker's canonical unit; the tooltip gives the
 * form's value and unit.
 *
 * colors: { ink, band, edge, low, high, critical, baseline, pending, muted } — from the theme.
 */
export function detailOption(data, { baseline = false, colors = {} } = {}) {
  const approved = data.points.filter((p) => p.value !== null);
  const pending = data.pending.filter((p) => p.value !== null);
  const steps = rangeSteps(approved);
  const item = (p) => ({ value: [Date.parse(p.at), p.value], point: p });
  const base = data.baseline;
  const showBaseline = baseline && base.mean !== null && base.mean !== undefined;

  const series = [
    {
      type: "line",
      z: 3,
      name: t("labs.chart.values"),
      color: colors.ink,
      symbol: "circle",
      symbolSize: 8,
      lineStyle: { width: approved.length < MIN_LINE ? 0 : 2, color: colors.ink },
      data: approved.map((p) => ({ ...item(p), ...pointSymbol(p.status, colors) })),
      ...(showBaseline && {
        markArea: {
          silent: true,
          itemStyle: { color: colors.baseline, opacity: 0.12 },
          data: [[{ yAxis: base.low }, { yAxis: base.high }]],
        },
        markLine: {
          silent: true,
          symbol: "none",
          label: { formatter: t("labs.chart.baseline_mean"), position: "insideStartTop" },
          lineStyle: { color: colors.baseline, type: "dashed" },
          data: [{ yAxis: base.mean }],
        },
      }),
    },
    {
      type: "custom",
      z: 1, // under the values
      name: t("labs.chart.range"),
      silent: true,
      tooltip: { show: false },
      clip: true,
      encode: { x: [0, 3], y: [1, 2] },
      data: steps,
      renderItem(params, api) {
        const [x, low, high, nextX] = [api.value(0), api.value(1), api.value(2), api.value(3)];
        const label = steps[params.dataIndex][4];
        const sys = params.coordSys;
        const left = api.coord([x, Number.isFinite(low) ? low : high])[0];
        const right = Number.isFinite(nextX) ? api.coord([nextX, Number.isFinite(low) ? low : high])[0] : sys.x + sys.width;
        const top = Number.isFinite(high) ? api.coord([x, high])[1] : sys.y;
        const bottom = Number.isFinite(low) ? api.coord([x, low])[1] : sys.y + sys.height;
        const fill = !Number.isFinite(high) ? fade(colors.band, true)
          : !Number.isFinite(low) ? fade(colors.band, false) : colors.band;
        // a faint fill alone is under 3:1 against the background: the printed limits get a solid
        // edge, an open side none
        const edge = (y) => ({
          type: "line",
          shape: { x1: left, y1: y, x2: right, y2: y },
          style: { stroke: colors.edge, lineWidth: 1.5 },
        });
        // the label sits inside the band, under its upper limit (or over its lower one when the
        // top is open), so a limit at the chart's edge doesn't push it out of the picture
        const labelY = Number.isFinite(high) ? top + 4 : bottom - 4;
        return {
          type: "group",
          children: [
            { type: "rect", shape: { x: left, y: top, width: Math.max(0, right - left), height: bottom - top }, style: { fill, opacity: 0.6 } },
            Number.isFinite(high) && edge(top),
            Number.isFinite(low) && edge(bottom),
            label && {
              type: "text",
              x: left + 4,
              y: labelY,
              style: {
                text: label, fill: colors.muted, fontSize: 11,
                verticalAlign: Number.isFinite(high) ? "top" : "bottom",
              },
            },
          ].filter(Boolean),
        };
      },
    },
  ];
  if (pending.length) {
    series.push({
      type: "scatter",
      name: t("labs.chart.pending"),
      z: 3,
      symbol: "circle",
      symbolSize: 11,
      // hollow for real: ECharts fills an "emptyCircle" white, which on a dark theme reads as a
      // filled dot. Grey like the pending pill, not a fact's colour
      itemStyle: HOLLOW(colors.pending),
      label: { show: true, position: "top", formatter: t("labs.chart.unverified") },
      data: pending.map(item),
    });
  }
  return {
    animation: false,
    grid: { left: 56, right: 56, top: 36, bottom: 56 }, // room for an "unverified" label at the edge
    legend: { bottom: 0, data: series.filter((s) => s.type !== "custom").map((s) => s.name) },
    tooltip: { trigger: "item", formatter: (params) => pointText(params.data.point, data.unit) },
    xAxis: { type: "time" },
    yAxis: { type: "value", scale: true, name: data.unit ?? "" },
    series,
  };
}

/** Text results on a categorical axis: one row per distinct result, pending ones hollow. */
export function qualitativeOption(data, { colors = {} } = {}) {
  const approved = qualitative(data.points);
  const pending = qualitative(data.pending);
  const categories = [...new Set([...approved, ...pending].map((p) => p.original.text))];
  const item = (p) => ({ value: [Date.parse(p.at), p.original.text], point: p });
  return {
    animation: false,
    grid: { left: 96, right: 24, top: 16, bottom: 48 },
    legend: { bottom: 0 },
    tooltip: { trigger: "item", formatter: (params) => pointText(params.data.point, null) },
    xAxis: { type: "time" },
    yAxis: { type: "category", data: categories },
    series: [
      { type: "scatter", name: t("labs.chart.values"), symbolSize: 10, data: approved.map(item) },
      ...(pending.length
        ? [{ type: "scatter", name: t("labs.chart.pending"), symbolSize: 11, itemStyle: HOLLOW(colors.pending), data: pending.map(item) }]
        : []),
    ],
  };
}

/** Every value for the table under the chart, newest first; pending ones flagged. */
export const tableRows = (data) =>
  [...data.points, ...data.pending].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
