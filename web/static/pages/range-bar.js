// The form's ruler (#64, design PR 3): a small inline bar with the reference range as a grey band
// and the value as a shape on it — ▲ above, ▼ below, ● inside, ‼ critical, ◌ not reviewed yet,
// with a chevron beside a limit and a double one for a value off the bar (range-model.js
// rangeMark). Plain DOM and CSS (styles.css, "the form's ruler").
// Positions are set through the CSSOM (node.style.left): the CSP blocks a style attribute, not
// that.

import { el } from "../components.js";
import { rangeBar, rangeMark } from "./range-model.js";

/**
 * The bar for a value with its form's range; "" when there is nothing to draw. row: { value,
 * comparator, text, unit, ref_min, ref_max, status? } — the status only decides ‼ for a critical
 * value. A pending value's mark is the pencil circle ◌: it is not a fact yet.
 */
export function rangeBarElement(row, { wide = false, pending = false } = {}) {
  const bar = rangeBar(row);
  if (bar.kind !== "bar") return "";
  const band = el("span", {
    class: "range-bar-band",
    "data-open-low": bar.band.openLow,
    "data-open-high": bar.band.openHigh,
  });
  band.style.left = `${bar.band.from}%`;
  band.style.width = `${Math.max(0, bar.band.to - bar.band.from)}%`;
  const { text, critical, label } = rangeMark(bar, row, { pending });
  const mark = el("span", {
    class: "range-bar-mark",
    "data-clamped": bar.clamped,
    "data-limit": bar.limit && (bar.limit.startsWith(">") ? "above" : "below"),
    "data-critical": critical,
  }, text);
  mark.style.left = `${bar.at}%`;
  return el("span", {
    class: wide ? "range-bar range-bar-wide" : "range-bar",
    "data-position": bar.position,
    "data-pending": pending,
    "data-critical": critical,
    role: "img",
    "aria-label": label,
    title: label,
  }, el("span", { class: "range-bar-track", "aria-hidden": "true" }, band, mark));
}
