"""Salt and potassium in the food diary next to home blood pressure (deterministic, no model).

What it does, and what it can't:
- intake per day comes from the food diary (v_food_nutrients): sodium and potassium in mg, and
  their molar ratio (Na/K). WHO's adult guidance — under 2 g of sodium and at least 3.51 g of
  potassium a day (WHO guidelines on sodium intake and on potassium intake, 2012) — works out to a
  molar ratio of about 1; the ratio is given against that line, as a reference, not a diagnosis;
- a day counts only when at least MIN_MEALS meals were logged on it: one logged snack is not a
  day's sodium. Diary amounts are usually estimates;
- blood pressure is every approved, complete home reading (systolic AND diastolic) of the NEXT
  day, averaged. The next day, because a salty dinner can't show in that morning's reading
  before it. Whether readings followed the ESH protocol is the Vitals page's question, not this one;
- the comparison is an ASSOCIATION over the user's own days: days with more sodium against days
  with less (split at the median), and a Spearman rank correlation once there are MIN_PAIRS
  paired days. Blood pressure changes with salt over weeks, and with sleep, stress, alcohol,
  medicines and the time of measurement — none of which this takes into account. It never says
  that salt raised or lowered anyone's pressure.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import text

MIN_MEALS = 2          # meals logged on a day for its intake to count
MIN_PAIRS = 10         # paired days before any comparison is made
SODIUM_MG_PER_MMOL = 22.99
POTASSIUM_MG_PER_MMOL = 39.10
WHO_SODIUM_MAX_MG = 2000
WHO_POTASSIUM_MIN_MG = 3510
WHO_RATIO = round((WHO_SODIUM_MAX_MG / SODIUM_MG_PER_MMOL)
                  / (WHO_POTASSIUM_MIN_MG / POTASSIUM_MG_PER_MMOL), 2)   # ≈ 0.97
SOURCE = ("WHO. Guideline: Sodium intake for adults and children; Guideline: Potassium intake "
          "for adults and children. Geneva: World Health Organization, 2012.")


def molar_ratio(sodium_mg: float | None, potassium_mg: float | None) -> float | None:
    if not sodium_mg or not potassium_mg:
        return None
    return round((sodium_mg / SODIUM_MG_PER_MMOL) / (potassium_mg / POTASSIUM_MG_PER_MMOL), 2)


def _ranks(values: list[float]) -> list[float]:
    """1-based ranks, ties get their mean rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: list[float], ys: list[float]) -> float | None:
    """Spearman's rho (Pearson on ranks, so ties are handled); None when either side is flat."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if not vx or not vy:
        return None
    return round(cov / (vx * vy) ** 0.5, 2)


def strength(rho: float | None) -> str | None:
    """Words for |rho| (a convention for describing size only, not a test of significance)."""
    if rho is None:
        return None
    a = abs(rho)
    return "none" if a < 0.1 else "weak" if a < 0.3 else "moderate" if a < 0.5 else "strong"


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def intake_days(conn, uid: str, days: int) -> list[dict]:
    """Per logged day: meals, sodium and potassium in mg (None when no amount was logged)."""
    rows = conn.execute(text(
        """SELECT f.eaten_at::date AS day, count(DISTINCT f.id) AS meals,
                  sum(n.amount) FILTER (WHERE n.nutrient_code = 'sodium') AS sodium,
                  sum(n.amount) FILTER (WHERE n.nutrient_code = 'potassium') AS potassium
           FROM v_food_log f
           LEFT JOIN v_food_nutrients n ON n.food_log_id = f.id
                AND n.nutrient_code IN ('sodium', 'potassium')
           WHERE f.user_id = :u AND f.eaten_at >= now() - make_interval(days => :d)
             AND f.eaten_at <= now() + interval '1 day'
           GROUP BY 1 ORDER BY 1"""), {"u": uid, "d": days}).mappings().all()
    return [{"day": r["day"], "meals": r["meals"],
             "sodium_mg": float(r["sodium"]) if r["sodium"] is not None else None,
             "potassium_mg": float(r["potassium"]) if r["potassium"] is not None else None}
            for r in rows]


def bp_days(conn, uid: str, days: int, tz: ZoneInfo | None) -> dict[date, dict]:
    """Per day (in `tz`, else the database's zone): the mean of its complete approved readings."""
    from web.vitals import BP_CODES, _db_zone, pair_readings

    day_zone = _db_zone(conn)
    rows = conn.execute(text(
        """SELECT type_code, effective_at, value_canonical, group_id, time_precision
           FROM v_observations
           WHERE user_id = :u AND type_code = ANY(:codes) AND value_canonical IS NOT NULL
             AND effective_at >= now() - make_interval(days => :d)
           ORDER BY effective_at, id"""),
        {"u": uid, "codes": list(BP_CODES), "d": days + 2}).all()
    by_day: dict[date, list[dict]] = defaultdict(list)
    for r in pair_readings(rows, tz or day_zone, day_zone):
        if r["complete"]:
            by_day[r["day"]].append(r)
    return {d: {"systolic": _mean([r["systolic"] for r in rs]),
                "diastolic": _mean([r["diastolic"] for r in rs]), "readings": len(rs)}
            for d, rs in by_day.items()}


def _compare(pairs: list[dict]) -> dict:
    """Higher- vs lower-sodium days (split at the median) and Spearman's rho, per BP side."""
    sodium = sorted(p["sodium_mg"] for p in pairs)
    median = (sodium[(len(sodium) - 1) // 2] + sodium[len(sodium) // 2]) / 2
    high = [p for p in pairs if p["sodium_mg"] > median]
    low = [p for p in pairs if p["sodium_mg"] <= median]
    out = {"sodium_median_mg": round(median), "higher_sodium_days": len(high),
           "lower_sodium_days": len(low)}
    for side in ("systolic", "diastolic"):
        rho = spearman([p["sodium_mg"] for p in pairs], [p["next_day_bp"][side] for p in pairs])
        out[side] = {
            "mean_after_higher_sodium": _mean([p["next_day_bp"][side] for p in high]),
            "mean_after_lower_sodium": _mean([p["next_day_bp"][side] for p in low]),
            "spearman_rho": rho,
            "strength": strength(rho),
        }
    ratio_pairs = [p for p in pairs if p["na_k_ratio"] is not None]
    if len(ratio_pairs) >= MIN_PAIRS:
        rho = spearman([p["na_k_ratio"] for p in ratio_pairs],
                       [p["next_day_bp"]["systolic"] for p in ratio_pairs])
        out["na_k_ratio_vs_systolic"] = {"pairs": len(ratio_pairs), "spearman_rho": rho,
                                         "strength": strength(rho)}
    return out


def build(conn, uid: str, days: int = 90, tz: ZoneInfo | None = None) -> dict:
    intake = intake_days(conn, uid, days)
    full = [d for d in intake if d["meals"] >= MIN_MEALS and d["sodium_mg"] is not None]
    bp = bp_days(conn, uid, days, tz)

    pairs = []
    for d in full:
        nxt = bp.get(d["day"] + timedelta(days=1))
        if nxt and nxt["systolic"] is not None and nxt["diastolic"] is not None:
            pairs.append({"day": d["day"], "sodium_mg": round(d["sodium_mg"]),
                          "potassium_mg": round(d["potassium_mg"]) if d["potassium_mg"] else None,
                          "na_k_ratio": molar_ratio(d["sodium_mg"], d["potassium_mg"]),
                          "next_day_bp": nxt})

    with_k = [d for d in full if d["potassium_mg"]]
    avg_na = _mean([d["sodium_mg"] for d in full])
    avg_k = _mean([d["potassium_mg"] for d in with_k])
    out = {
        "period_days": days,
        "days_with_meals": len(intake),
        "days_counted": len(full),
        "min_meals_per_day": MIN_MEALS,
        "days_with_home_bp": len(bp),
        "paired_days": len(pairs),
        "intake": {
            "sodium_mg_per_day": round(avg_na) if avg_na is not None else None,
            "potassium_mg_per_day": round(avg_k) if avg_k is not None else None,
            "na_k_molar_ratio": molar_ratio(avg_na, avg_k),
            "reference": {"sodium_max_mg": WHO_SODIUM_MAX_MG,
                          "potassium_min_mg": WHO_POTASSIUM_MIN_MG,
                          "na_k_molar_ratio_about": WHO_RATIO, "source": SOURCE},
        },
        "comparison": None,
        "pairs": pairs,
    }
    if len(pairs) >= MIN_PAIRS:
        out["comparison"] = _compare(pairs)
        out["status"] = "compared"
    else:
        out["status"] = "too_few_paired_days"
        out["needed_paired_days"] = MIN_PAIRS
    out["note"] = (
        "ASSOCIATION over your own days, not cause and effect. Intake is from the food diary "
        f"(days with at least {MIN_MEALS} meals logged; amounts are usually estimates); blood "
        "pressure is the mean of the NEXT day's complete approved home readings, protocol or not. "
        "Sleep, stress, alcohol, medicines and when you measured are not taken into account, and "
        "salt acts on blood pressure over weeks more than overnight. 'strength' describes the "
        "size of the rank correlation only; it is not a significance test. Discuss any change "
        "of diet or treatment with a doctor.")
    return out
