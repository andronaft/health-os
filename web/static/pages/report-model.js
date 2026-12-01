// What the doctor-visit report says, from what /api/v1/report sends, in the report's language. Nothing
// here touches the page, so it can be tested without a browser (tests/web_ui.test.mjs). Every function
// takes the translator `tr` from report-strings.js: the report's language is not the UI's.

import { chartRange } from "../components.js";

export const QUESTIONS_KEY = "health-os-report-questions";
export const NAME_KEY = "health-os-report-name";
export const LANG_KEY = "health-os-report-lang";

const has = (value) => value !== null && value !== undefined && value !== "";

/** The date part of what the API sends, as the report's language writes a date: "26 sept 2026". */
export function reportDate(iso, tr) {
  if (!iso) return "";
  const day = String(iso).slice(0, 10); // the offset the API sent decides the day, not this machine
  const at = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(at.getTime())) return day;
  return new Intl.DateTimeFormat(tr.locale, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).format(at);
}

/** A number as the report's language writes it: 5,8 in uk and es. */
export const reportNumber = (n, tr, digits = 3) =>
  new Intl.NumberFormat(tr.locale, { maximumFractionDigits: digits }).format(n);

// unit parts in Ukrainian; µ for u everywhere; IU is UI in Spanish
const UNIT_PARTS = {
  uk: {
    mol: "моль", mmol: "ммоль", umol: "мкмоль", µmol: "мкмоль", nmol: "нмоль", pmol: "пмоль",
    g: "г", mg: "мг", ug: "мкг", µg: "мкг", mcg: "мкг", ng: "нг", pg: "пг", kg: "кг",
    l: "л", dl: "дл", ml: "мл", fl: "фл", iu: "МО", miu: "мМО", uiu: "мкМО", µiu: "мкМО", u: "Од",
    mmhg: "мм рт. ст.", cm: "см", mm: "мм", h: "год", min: "хв", s: "с", bpm: "уд/хв",
  },
  es: { iu: "UI", miu: "mUI", uiu: "µUI", µiu: "µUI", umol: "µmol", ug: "µg", mcg: "µg", bpm: "lpm" },
  en: { umol: "µmol", ug: "µg", mcg: "µg" },
};

/** "umol/L" → "мкмоль/л" (uk), "µmol/L" (en, es). A part it doesn't know stays as printed. */
export function reportUnit(unit, tr) {
  if (!unit) return "";
  const parts = UNIT_PARTS[tr.lang] ?? {};
  return unit.split(/(\/|\s+)/).map((part) => parts[part.toLowerCase()] ?? part).join("");
}

/** "<5 mmol/L", "3,8 ммоль/л"; a non-numeric result's text as printed. */
export function reportValue({ value, comparator, text, unit }, tr) {
  if (!has(value)) return text ?? "";
  return [`${comparator ?? ""}${reportNumber(value, tr)}`, reportUnit(unit, tr)].filter(Boolean).join(" ");
}

/** "0–5,2", "≤ 5,2", "≥ 1,2"; "" when the form printed none. */
export function reportRange({ ref_min: low, ref_max: high }, tr) {
  const n = (v) => reportNumber(v, tr);
  if (has(low) && has(high)) return `${n(low)}–${n(high)}`;
  if (has(high)) return `≤ ${n(high)}`;
  return has(low) ? `≥ ${n(low)}` : "";
}

const STATUSES = ["low", "high", "critical", "normal"];
export const statusText = (status, tr) => tr.t(`status.${STATUSES.includes(status) ? status : "unknown"}`);

/** "↑ high", "↓ low", "‼ critical": a shape and a word, so the status survives a black-and-white copy. */
export function statusMarked(status, tr, row = null) {
  const word = statusText(status, tr);
  if (status === "critical") {
    // ‼ alone says nothing of the way: "‼↑ critical high" when the value and its range tell it
    const dir = criticalDirection(row);
    return dir ? `${tr.t("mark.critical")}${tr.t(`mark.${dir}`)} ${word} ${statusText(dir, tr)}` : `${tr.t("mark.critical")} ${word}`;
  }
  return ["low", "high"].includes(status) ? `${tr.t(`mark.${status}`)} ${word}` : word;
}

/** "high" or "low" for a critical value, from its number against its range; null when they don't tell. */
export function criticalDirection(row) {
  const v = row?.value;
  if (v === null || v === undefined || !Number.isFinite(Number(v))) return null;
  if (row.ref_max !== null && row.ref_max !== undefined && Number(v) > Number(row.ref_max)) return "high";
  if (row.ref_min !== null && row.ref_min !== undefined && Number(v) < Number(row.ref_min)) return "low";
  return null;
}

/**
 * One of the user's own entries as the sheet prints it: in the sheet's language when the report
 * builder's dictionary knew it (`translated`), else as entered, in the language's quotes: never a
 * word that silently stays in another language. `fallback`: the raw text when no label came.
 */
export function termText(label, fallback, tr) {
  if (!label) return has(fallback) ? tr.t("terms.quote", { text: fallback }) : "";
  return label.translated ? label.text : tr.t("terms.quote", { text: label.text });
}

/** Every label of the user's own words on the sheet; the sheet explains quotes when one is untranslated. */
export function sheetLabels(data) {
  const meds = (rows) => (rows ?? []).flatMap((m) => [m.label, m.prescribed_for_label]);
  const c = data.changes ?? { medications: {}, diagnoses: [] };
  return [
    ...(data.allergies ?? []).flatMap((a) => [a.allergen_label, a.reaction_label]),
    ...meds(data.medications),
    ...(data.diagnoses ?? []).map((d) => d.label),
    ...meds(c.medications?.started), ...meds(c.medications?.stopped), ...meds(c.medications?.stopped_undated),
    ...(c.diagnoses ?? []).map((d) => d.label),
  ].filter(Boolean);
}

export const hasUntranslated = (data) => sheetLabels(data).some((label) => !label.translated);

/**
 * The lines on how the sheet named the user's entries: each only when it did so at least once (a
 * diagnosis given its code's title, a medicine its active substance).
 */
export function termMethods(data) {
  const c = data.changes ?? { medications: {}, diagnoses: [] };
  const diag = [...(data.diagnoses ?? []), ...(c.diagnoses ?? [])].map((d) => d.label);
  const meds = [data.medications, c.medications?.started, c.medications?.stopped, c.medications?.stopped_undated]
    .flatMap((rows) => rows ?? []);
  const keys = [];
  if (diag.some((l) => l?.translated) || meds.some((m) => m.prescribed_for_label?.translated)) keys.push("terms.method_diag");
  if (meds.some((m) => m.label?.translated)) keys.push("terms.method_meds");
  return keys;
}

/**
 * Where a value came from, with ● (confirmed: every value on the sheet is approved): "Demo Lab, form
 * of 1 Oct 2026 ●". The lab and the form's date; else the document; else how it was entered.
 */
export function sourceText(source, tr, at = null) {
  let text;
  if (!source) text = tr.t("source.unknown");
  else if (source.facility && source.date) text = tr.t("source.form", { lab: source.facility, date: reportDate(source.date, tr) });
  else if (source.facility) text = tr.t("source.lab", { lab: source.facility });
  else if (source.document) text = tr.t("source.document", { document: source.document });
  else if (source.channel === "manual") text = tr.t("source.manual");
  else if (source.channel === "mcp") text = tr.t("source.read");
  else text = tr.t("source.unknown");
  // no form date to name: the value's own date, so the column still says when
  if (!(source?.facility && source?.date) && at) text = `${text}, ${reportDate(at, tr)}`;
  return `${text} ●`;
}

/** The ◌ line: values still waiting for the patient's review are not on the sheet, and it says so. */
export function pendingLine(data, tr) {
  const n = data.pending_values ?? 0;
  if (!n) return "";
  const { days = [], more = false } = data.pending_days ?? {};
  let dates = days.map((d) => reportDate(d, tr)).join(", ");
  if (more) dates = tr.t("pending.more", { dates });
  return tr.tn("pending.line", { n, dates });
}

/**
 * Home blood pressure as the Vitals page's ESH summary of the latest diary says it: the mean only
 * when the protocol was followed (or a plain mean, said to be one, when no time of day was kept),
 * then where it stands against the home threshold.
 */
export function bpLines(bp, tr) {
  const lines = [];
  const d = bp?.diary;
  const unit = reportUnit(bp?.unit ?? "mmHg", tr);
  if (!d) lines.push(tr.t("bp.none"));
  else {
    const m = d.mean;
    const pair = m && { sys: reportNumber(m.systolic, tr, 0), dia: reportNumber(m.diastolic, tr, 0) };
    const span = { from: reportDate(m?.from_day ?? d.first_day, tr), to: reportDate(d.last_day, tr) };
    if (d.timing === "unrecorded") {
      lines.push(m ? tr.tn("bp.plain", { ...pair, ...span, unit, n: m.n }) : tr.t("bp.plain_none", { ...span, from: reportDate(d.first_day, tr) }));
    } else if (m) {
      lines.push(tr.tn("bp.mean", { ...pair, ...span, unit, n: m.n, first: reportDate(d.first_day, tr) }));
      if (bp.above_threshold !== null && bp.above_threshold !== undefined) {
        const limit = `${bp.threshold.systolic}/${bp.threshold.diastolic}`;
        lines.push(tr.t(bp.above_threshold ? "bp.above" : "bp.below", { limit, unit }));
      }
    } else {
      lines.push(tr.t("bp.not_followed", { from: reportDate(d.first_day, tr), to: reportDate(d.last_day, tr), min: bp.min_days, n: d.counted_days ?? 0 }));
    }
  }
  return { lines, pending: bp?.pending_values ? tr.tn("bp.pending", { n: bp.pending_values }) : "" };
}

/** "born 12 Apr 1985"; Spanish and Ukrainian say it in the patient's grammatical gender. */
function bornText(sex, born, tr) {
  const vars = { date: reportDate(born, tr) };
  return tr.t(tr.has(`profile.born.${sex}`) ? `profile.born.${sex}` : "profile.born", vars);
}

/** "Female, 41 years (born 12 Apr 1985) · blood type A+ · height 168 cm" */
export function profileLine(profile, tr) {
  if (!profile || (!profile.sex && !has(profile.age) && !profile.blood_type && !has(profile.height_cm))) {
    return tr.t("profile.missing");
  }
  const { sex, age, date_of_birth: born, blood_type: blood, rh_factor: rh, height_cm: height } = profile;
  const who = [
    sex && (["female", "male"].includes(sex) ? tr.t(`sex.${sex}`) : tr.t("sex.other", { sex })),
    has(age) && tr.t("profile.age", { age }),
  ].filter(Boolean).join(", ");
  return [
    [who, born && `(${bornText(sex, born, tr)})`].filter(Boolean).join(" "),
    blood && tr.t("profile.blood", { type: `${blood}${rh ?? ""}` }),
    has(height) && tr.t("profile.height", { height: `${reportNumber(height, tr, 1)} ${reportUnit("cm", tr)}` }),
  ].filter(Boolean).join(" · ");
}

/** "reaction: rash · moderate · not verified": the reaction in the sheet's language when known, else quoted. */
export function allergyDetail({ reaction, reaction_label: label, severity, verified }, tr) {
  const sevKey = severity && `severity.${severity.toLowerCase()}`;
  return [
    (label || reaction) && tr.t("allergies.reaction", { text: termText(label, reaction, tr) }),
    severity && (tr.has(sevKey) ? tr.t(sevKey) : tr.t("terms.quote", { text: severity })),
    !verified && tr.t("allergies.unverified"),
  ].filter(Boolean).join(" · ");
}

/** "2000 IU, 1× a day · supplement · since 29 Jan 2026 · for: …" (the name is printed on its own). */
export function medicationDetail(med, tr, { stopped = false } = {}) {
  const dose = has(med.dose_amount) ? `${reportNumber(med.dose_amount, tr)} ${reportUnit(med.dose_unit ?? "", tr)}`.trim() : "";
  const perDay = has(med.times_per_day) ? tr.t("meds.per_day", { n: reportNumber(med.times_per_day, tr) }) : "";
  const product = med.product_type && tr.has(`product.${med.product_type}`) && tr.t(`product.${med.product_type}`);
  let when = med.start_date && tr.t("meds.since", { date: reportDate(med.start_date, tr) });
  if (stopped && med.end_date) when = tr.t("meds.until", { from: reportDate(med.start_date, tr), to: reportDate(med.end_date, tr) });
  else if (stopped) when = [when, tr.t("meds.stopped_undated")].filter(Boolean).join(" · ");
  return [
    [dose, perDay].filter(Boolean).join(", "),
    product,
    when,
    (med.prescribed_for_label || med.prescribed_for) && tr.t("meds.for", { text: reasonText(med, tr) }),
  ].filter(Boolean).join(" · ");
}

const ACTIVE = ["active", "recurrence", "relapse"];
const IN_QUESTION = ["provisional", "suspected", "differential"];

/** A diagnosis status word in the sheet's language; one it has no word for, in quotes. */
function statusWord(prefix, value, tr) {
  return tr.has(`${prefix}.${value}`) ? tr.t(`${prefix}.${value}`) : tr.t("terms.quote", { text: value });
}

/** The marks a diagnosis carries beyond "active, confirmed": past, in question… */
function diagnosisMarks(d, tr) {
  return [
    d.clinical_status && d.clinical_status !== "active" && statusWord("clinical", d.clinical_status, tr),
    d.verification_status && d.verification_status !== "confirmed" && statusWord("verification", d.verification_status, tr),
  ].filter(Boolean);
}

/** A medication's "for: …": the diagnosis it names keeps its marks ("(suspected)"), as in the list. */
function reasonText(med, tr) {
  const text = termText(med.prescribed_for_label, med.prescribed_for, tr);
  const marks = med.prescribed_for_status ? diagnosisMarks(med.prescribed_for_status, tr) : [];
  return marks.length ? `${text} (${marks.join(", ")})` : text;
}

/**
 * Diagnoses by status: confirmed (and active), in question, past. A refuted one is left out: it is
 * not a diagnosis. A diagnosis with no clinical status counts as current, never as past.
 */
export function groupDiagnoses(diagnoses) {
  const groups = { confirmed: [], in_question: [], past: [] };
  for (const d of diagnoses ?? []) {
    if (d.verification_status === "refuted") continue;
    if (d.clinical_status && !ACTIVE.includes(d.clinical_status)) groups.past.push(d);
    else if (IN_QUESTION.includes(d.verification_status)) groups.in_question.push(d);
    else groups.confirmed.push(d);
  }
  return groups;
}

/** "E78.0 · suspected · since 26 Oct 2026" */
export function diagnosisDetail(d, tr) {
  return [
    d.icd10,
    ...diagnosisMarks(d, tr),
    d.at && tr.t("diag.since", { date: reportDate(d.at, tr) }),
  ].filter(Boolean).join(" · ");
}

/** "+8,6 %" */
export function percentText(percent, tr) {
  const sign = percent > 0 ? "+" : percent < 0 ? "−" : "±";
  return `${sign}${reportNumber(Math.abs(percent), tr, 1)} %`;
}

/** The sentence on a change between two results; "" when no cited number exists for the marker. */
export function changeText(change, tr) {
  if (!change) return "";
  const vars = { pct: percentText(change.percent, tr), rcv: `${reportNumber(change.rcv, tr, 1)} %` };
  return tr.t(change.significant ? "change.significant" : "change.within", vars);
}

/** The trend chart's short form: "last change +8,6 %, RCV 22,9 %". */
export function changeShort(change, tr) {
  if (!change) return "";
  const vars = { pct: percentText(change.percent, tr), rcv: `${reportNumber(change.rcv, tr, 1)} %` };
  return tr.t(change.significant ? "change.short_significant" : "change.short", vars);
}

/** "since 5 Dec 2024 (4 values in a row)" */
export const streakText = (row, tr) =>
  (row.since ? tr.tn("out.streak", { n: row.streak ?? 1, date: reportDate(row.since, tr) }) : "");

/** The lead of the out-of-range section; it counts what it can see and never says "all is well". */
export function outLead(out, tr) {
  const n = out?.lab_markers_seen ?? 0;
  return tr.tn(out?.rows?.length ? "out.lead" : "out.none", { n });
}

/** "LDL 3,5 → 3,8 mmol/L"-style parts of a "what changed" row. */
export function resultChange(row, tr) {
  return {
    now: reportValue(row, tr),
    status: row.status && row.status !== "normal" ? statusMarked(row.status, tr, row) : "",
    before: row.before
      ? tr.t("changes.before", { value: reportValue(row.before, tr), date: reportDate(row.before.at, tr) })
      : tr.t("changes.first"),
    moved: row.moved ? tr.t(`changes.moved.${row.moved}`) : "",
    change: changeText(row.change, tr),
  };
}

/** "What changed since 27 May 2026 (the last six months; no visit on record)" */
export function changesTitle(changes, tr) {
  return tr.t("changes.title", { date: reportDate(changes.since, tr) });
}

/** True when no medication or diagnosis changed: one sentence instead of three empty lists. */
export const noOtherChanges = ({ medications, diagnoses }) =>
  !medications.started.length && !medications.stopped.length &&
  !(medications.stopped_undated ?? []).length && !diagnoses.length;

/** The stopped list: dated ones first, then those stopped on a day nobody recorded. */
export const stoppedMedications = ({ stopped, stopped_undated: undated = [] }) => [...stopped, ...undated];

/** "the last visit on record · 27 May 2026 itself included." */
export const changesNote = (changes, tr) =>
  `${tr.t(`changes.source.${changes.since_source}`)} · ${tr.t("changes.inclusive", { date: reportDate(changes.since, tr) })}`;

/** A list cut at the API's row limit says so: "" when it is whole. */
export const truncatedText = (truncated, key, tr) =>
  (truncated?.[key] ? tr.t("list.truncated", { n: truncated.limit }) : "");

/** The browser's time zone, for the server's "today"; "" when the browser doesn't say. */
export function browserZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

export const footerText = (data, tr) =>
  tr.tn("footer", { n: data.approved_values, date: reportDate(data.generated_at, tr) });

export const methodText = (rcv, tr) =>
  tr.t("method.rcv", { markers: rcv.markers.map((m) => m.name).join(", ") });

/** "5 values, 8 Jun 2024 – 26 Sept 2026" */
export function trendSpan(trend, tr) {
  const { points } = trend;
  return tr.tn("trends.span", {
    n: points.length, from: reportDate(points[0]?.at, tr), to: reportDate(points.at(-1)?.at, tr),
  });
}

/**
 * A trend's mini-chart in a width × height box: the points, the latest form's range as a band
 * (clipped to the box), and the value axis' two ends. The axis spans the values and the band, so
 * the band never hides how far out a value is. Coordinates are rounded to 0.1.
 */
export function miniChart(trend, width, height, pad = 4) {
  const values = trend.points.map((p) => p.value);
  const bounds = [trend.ref_min, trend.ref_max].filter(Number.isFinite);
  const [low, high] = chartRange([...values, ...bounds]);
  const times = trend.points.map((p) => Date.parse(p.at));
  const [t0, t1] = [Math.min(...times), Math.max(...times)];
  const round = (n) => Math.round(n * 10) / 10;
  const x = (time) => round(t1 === t0 ? width / 2 : pad + ((time - t0) / (t1 - t0)) * (width - 2 * pad));
  const y = (value) => round(high === low ? height / 2 : pad + ((high - value) / (high - low)) * (height - 2 * pad));
  const clamp = (v) => Math.min(height, Math.max(0, v));
  let band = null;
  if (bounds.length) {
    const top = clamp(Number.isFinite(trend.ref_max) ? y(trend.ref_max) : 0);
    const bottom = clamp(Number.isFinite(trend.ref_min) ? y(trend.ref_min) : height);
    if (bottom > top) band = { y: top, height: round(bottom - top) };
  }
  return {
    points: trend.points.map((p, i) => ({ x: x(times[i]), y: y(p.value), out: ["low", "high", "critical"].includes(p.status) })),
    band,
    low,
    high,
  };
}

/** What a screen reader hears for a mini-chart: every value with its date. */
export function trendLabel(trend, tr) {
  const values = trend.points.map((p) => `${reportNumber(p.value, tr)} (${reportDate(p.at, tr)})`).join(", ");
  return tr.t("trends.label", { name: trend.name, unit: reportUnit(trend.unit, tr), values });
}

/** The questions box's text from localStorage; storage may be blocked, then it is just empty. */
export function loadQuestions(storage, key = QUESTIONS_KEY) {
  try {
    return storage?.getItem(key) ?? "";
  } catch {
    return "";
  }
}

export function saveQuestions(storage, text, key = QUESTIONS_KEY) {
  try {
    if (text) storage?.setItem(key, text);
    else storage?.removeItem(key);
    return true;
  } catch {
    return false;
  }
}
