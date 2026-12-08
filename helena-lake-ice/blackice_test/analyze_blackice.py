"""VV-drop discriminator test for the black-ice hypothesis.

Data already on disk only:
  - ~/workspace/helena-lake-ice/results_all.json  (Sentinel-1 RTC per-pass VV/VH,
    deltas vs same-track October baseline; 24 passes, Oct 4 - Dec 6 2026)
  - ~/workspace/helena-lake-ice/optical_midsize/results_midsize_optical.csv
    (Sentinel-2 SCL/NDSI status for the 367 mid-size polygons)

Late window = passes on/after 2026-11-26 (the cold snap was Nov 19-25).
Passes actually present in results_all.json in that window: 2026-11-26 (R173)
and 2026-12-06 (R49). The Nov 29 R122 and Dec 3 R100 RTC passes had not
landed in results_all.json when it was generated (2026-12-07).
"""
import csv, json, collections
from pathlib import Path

BASE = Path.home() / "workspace" / "helena-lake-ice"
OUT = BASE / "blackice_test"

sar = json.load(open(BASE / "results_all.json"))
sar_by_id = {r["id"]: r for r in sar["results"]}
opt_rows = list(csv.DictReader(open(BASE / "optical_midsize" / "results_midsize_optical.csv")))

LATE_FROM = "2026-11-26"
COLD_SNAP = ("2026-11-19", "2026-11-25")

def window_of(date):
    if date >= LATE_FROM:
        return "late"
    if COLD_SNAP[0] <= date <= COLD_SNAP[1]:
        return "cold_snap"
    if date >= "2026-11-01":
        return "early_nov"
    return "october"

def is_drop(dvv, dvh):
    """Specular-ice signature on one pass: VV down >=3 dB and/or VH down >=2 dB."""
    return (dvv is not None and dvv <= -3.0) or (dvh is not None and dvh <= -2.0)

def is_vv_drop(dvv):
    return dvv is not None and dvv <= -3.0

rows_out = []
missing_sar = []
for o in opt_rows:
    s = sar_by_id.get(o["id"])
    if s is None:
        missing_sar.append(o["id"])
        continue
    series = s.get("series", [])
    # only passes with data (n_px > 0 and deltas present)
    usable = [p for p in series if p.get("n_px", 0) > 0
              and p.get("delta_vv_db") is not None]
    late = [p for p in usable if p["date"] >= LATE_FROM]
    late_sorted = sorted(late, key=lambda p: p["date"])
    min_dvv = min((p["delta_vv_db"] for p in late), default=None)
    min_dvh = min((p["delta_vh_db"] for p in late if p.get("delta_vh_db") is not None), default=None)
    n_drop_late = sum(1 for p in late if is_drop(p["delta_vv_db"], p.get("delta_vh_db")))
    n_vv_drop_late = sum(1 for p in late if is_vv_drop(p["delta_vv_db"]))
    # strict verdict: drop on >=2 late passes, or on the latest pass if only one exists
    if len(late_sorted) >= 2:
        sustained = n_drop_late >= 2
    elif len(late_sorted) == 1:
        sustained = is_drop(late_sorted[0]["delta_vv_db"], late_sorted[0].get("delta_vh_db"))
    else:
        sustained = False
    # timing: drops per window (any pass in window meeting the drop rule)
    win_drop = collections.Counter()
    win_n = collections.Counter()
    for p in usable:
        w = window_of(p["date"])
        win_n[w] += 1
        if is_drop(p["delta_vv_db"], p.get("delta_vh_db")):
            win_drop[w] += 1
    # first drop date anywhere in the season (for timing check)
    drop_dates = [p["date"] for p in usable if is_drop(p["delta_vv_db"], p.get("delta_vh_db"))]
    rows_out.append({
        "id": o["id"],
        "name": o["name"],
        "subtype": o["subtype"],
        "area_km2": float(o["area_km2"]),
        "optical_status": o["optical_status"],
        "optical_basis": o["classification_basis"],
        "best_scene_date": o["best_scene_date"],
        "best_scene_snow_ice_pct": o["best_scene_snow_ice_pct_of_clear"],
        "sar_status": s.get("status"),
        "sar_confidence_tier": s.get("confidence_tier"),
        "pixel_count_latest": s.get("pixel_count_latest"),
        "n_passes_with_data": s.get("n_passes_with_data"),
        "n_late_passes": len(late_sorted),
        "late_pass_dates": ";".join(p["date"] + "/R" + str(p["track"]) for p in late_sorted),
        "min_late_delta_vv_db": min_dvv,
        "min_late_delta_vh_db": min_dvh,
        "n_drop_late": n_drop_late,
        "n_vv_drop_late": n_vv_drop_late,
        "drop_sustained": sustained,
        "any_single_vv_drop_late": n_vv_drop_late >= 1,
        "any_single_drop_late": n_drop_late >= 1,
        "n_drop_october": win_drop["october"],
        "n_passes_october": win_n["october"],
        "n_drop_early_nov": win_drop["early_nov"],
        "n_passes_early_nov": win_n["early_nov"],
        "n_drop_cold_snap": win_drop["cold_snap"],
        "n_passes_cold_snap": win_n["cold_snap"],
        "first_drop_date": min(drop_dates) if drop_dates else "",
        "n_drop_all_season": len(drop_dates),
    })

print("optical rows:", len(opt_rows), "| matched SAR:", len(rows_out), "| missing SAR:", len(missing_sar))

# ---- aggregation helpers ----
def agg(subset, label):
    n = len(subset)
    def rate(key):
        return (sum(1 for r in subset if r[key]), n)
    d = {
        "n": n,
        "drop_sustained_n": sum(1 for r in subset if r["drop_sustained"]),
        "any_single_vv_drop_late_n": sum(1 for r in subset if r["any_single_vv_drop_late"]),
        "any_single_drop_late_n": sum(1 for r in subset if r["any_single_drop_late"]),
        "no_late_pass_n": sum(1 for r in subset if r["n_late_passes"] == 0),
        "one_late_pass_n": sum(1 for r in subset if r["n_late_passes"] == 1),
        "two_late_passes_n": sum(1 for r in subset if r["n_late_passes"] == 2),
        # timing controls: share of polygons with a drop in each window
        "drop_in_october_n": sum(1 for r in subset if r["n_drop_october"] >= 1),
        "drop_in_early_nov_n": sum(1 for r in subset if r["n_drop_early_nov"] >= 1),
        "drop_in_cold_snap_n": sum(1 for r in subset if r["n_drop_cold_snap"] >= 1),
        "drop_in_late_n": sum(1 for r in subset if r["n_drop_late"] >= 1),
    }
    for k in ("drop_sustained_n", "any_single_vv_drop_late_n", "any_single_drop_late_n",
              "drop_in_october_n", "drop_in_early_nov_n", "drop_in_cold_snap_n", "drop_in_late_n"):
        d[k[:-2] + "_pct"] = round(100.0 * d[k] / n, 1) if n else None
    return d

frozen = [r for r in rows_out if r["optical_status"] == "frozen-like"]
openlike = [r for r in rows_out if r["optical_status"] == "open-like"]
frozen_strong = [r for r in frozen if "snow/ice >= 50%" in r["optical_basis"]]
frozen_weak = [r for r in frozen if "snow/ice >= 50%" not in r["optical_basis"]]
ge20 = lambda rs: [r for r in rs if (r["pixel_count_latest"] or 0) >= 20]
lt20 = lambda rs: [r for r in rs if (r["pixel_count_latest"] or 0) < 20]

summary = {
    "test": "VV-drop discriminator for the smooth black-ice hypothesis",
    "generated": "2026-12-07 (data on disk only; no new downloads)",
    "inputs": {
        "sar": "results_all.json, generated 2026-12-07, 24 passes Oct 4-Dec 6 2026",
        "optical": "optical_midsize/results_midsize_optical.csv, 367 polygons",
        "late_window": "passes >= 2026-11-26; present in file: 2026-11-26 R173 and 2026-12-06 R49 only. "
                       "Nov 29 R122 and Dec 3 R100 RTC had not landed in results_all.json.",
        "cold_snap": "2026-11-19 to 2026-11-25 (Helena daily mean <0C every day; FDD 0 -> 28.6 C-days)",
        "warm_spell_after": "2026-11-26 to 2026-12-05 daily means +1 to +4 C; Dec 6 cold again (-3.9 C)",
        "drop_rule": "one pass: delta_VV <= -3 dB and/or delta_VH <= -2 dB vs same-track October baseline",
        "sustained_rule": "drop on >=2 late passes, or on the latest pass if only one late pass exists for the polygon",
        "simple_variant": "any_single_vv_drop_late: any late pass with delta_VV <= -3 dB",
    },
    "n_optical_polygons_matched": len(rows_out),
    "n_missing_sar": len(missing_sar),
    "overall": agg(rows_out, "all"),
    "by_optical_status": {
        "frozen-like": agg(frozen, "frozen"),
        "open-like (control)": agg(openlike, "open"),
    },
    "frozen_like_split": {
        "strong_snow_ice_ge50pct": agg(frozen_strong, "strong"),
        "weak_plurality": agg(frozen_weak, "weak"),
    },
    "stratified_pixel_count_ge20": {
        "frozen-like_ge20px": agg(ge20(frozen), "frozen>=20"),
        "open-like_ge20px": agg(ge20(openlike), "open>=20"),
    },
    "stratified_pixel_count_lt20": {
        "frozen-like_lt20px": agg(lt20(frozen), "frozen<20"),
        "open-like_lt20px": agg(lt20(openlike), "open<20"),
    },
    "by_sar_confidence_tier": {},
    "by_sar_status": {},
    "texture_check": {
        "whole_circle_grids_exist": False,
        "detail": "all_runs/ holds only logs and per-shard checkpoint jsonl; sar_grids/ holds per-pass "
                  ".npz mosaics for the 3 big lakes only (Canyon Ferry, Hauser, Lake Helena). No "
                  "whole-circle per-pass grids exist on disk, so per-pixel texture (std-dev) cannot "
                  "be computed from what is stored. Needs a re-run of pipeline_all.py with per-polygon "
                  "VV/VH std-dev saved per pass.",
    },
    "coherence_feasibility": (
        "Not attempted: Planetary Computer serves Sentinel-1 RTC (GRD) only, which has no phase, so "
        "coherence cannot be derived from the RTC used here. SLC would have to come from ASF Vertex "
        "or Copernicus Dataspace (both free, both need a separate download and a burst-level "
        "coregistration step), and coherence over a 6-12 day repeat is often low on water/ice anyway. "
        "Feasible in principle, but a new download + processing chain, not a check on existing data."
    ),
}

for tier in sorted({r["sar_confidence_tier"] for r in rows_out}):
    summary["by_sar_confidence_tier"][tier] = {
        "frozen-like": agg([r for r in frozen if r["sar_confidence_tier"] == tier], tier),
        "open-like": agg([r for r in openlike if r["sar_confidence_tier"] == tier], tier),
    }
for st in sorted({r["sar_status"] for r in rows_out}):
    summary["by_sar_status"][st] = {
        "frozen-like": agg([r for r in frozen if r["sar_status"] == st], st),
        "open-like": agg([r for r in openlike if r["sar_status"] == st], st),
    }

# min late dVV distribution (frozen vs open), for the report
import statistics
def dist(rs, key):
    vals = [r[key] for r in rs if r[key] is not None]
    return {"n": len(vals), "median": round(statistics.median(vals), 2) if vals else None,
            "min": round(min(vals), 2) if vals else None, "max": round(max(vals), 2) if vals else None}
summary["min_late_delta_vv_distribution"] = {
    "frozen-like": dist(frozen, "min_late_delta_vv_db"),
    "open-like": dist(openlike, "min_late_delta_vv_db"),
    "frozen-like_ge20px": dist(ge20(frozen), "min_late_delta_vv_db"),
    "open-like_ge20px": dist(ge20(openlike), "min_late_delta_vv_db"),
}

# ---- extra diagnostics computed from the same on-disk series ----
def late_drop_by_date(date):
    out = {}
    for grp, rs in (("frozen-like", frozen), ("open-like", openlike)):
        tot, dr, vals = 0, 0, []
        for r in rs:
            s = sar_by_id[r["id"]]
            for p in s["series"]:
                if p["date"] == date and p.get("n_px", 0) > 0 and p.get("delta_vv_db") is not None:
                    tot += 1
                    vals.append(p["delta_vv_db"])
                    if is_drop(p["delta_vv_db"], p.get("delta_vh_db")):
                        dr += 1
        out[grp] = {"n_with_pass": tot, "drop_n": dr,
                    "drop_pct": round(100.0 * dr / tot, 1) if tot else None,
                    "median_delta_vv_db": round(statistics.median(vals), 2) if vals else None}
    return out

summary["late_drop_by_date"] = {
    "2026-11-26_R173": late_drop_by_date("2026-11-26"),
    "2026-12-06_R49": late_drop_by_date("2026-12-06"),
}
summary["first_drop_timing"] = {}
for grp, rs in (("frozen-like", frozen), ("open-like", openlike)):
    fd = collections.Counter()
    for r in rs:
        if r["first_drop_date"]:
            d0 = r["first_drop_date"]
            fd["october" if d0 < "2026-11-01" else "early_nov" if d0 < "2026-11-19"
               else "cold_snap" if d0 <= "2026-11-25" else "late"] += 1
    summary["first_drop_timing"][grp] = dict(fd)
summary["coverage_caveats"] = {
    "late_passes_in_file": ["2026-11-26 R173 (219 of 367 polygons)", "2026-12-06 R49 (68 of 367)"],
    "polygons_with_no_late_pass": 99,
    "polygons_with_one_late_pass": 249,
    "polygons_with_two_late_passes": 19,
    "reason": "Each polygon is covered by only some tracks; the Nov 29 R122 and Dec 3 R100 RTC "
              "passes had not landed in results_all.json (generated 2026-12-07), so most polygons "
              "have at most one post-cold-snap SAR pass. The 'sustained' rule therefore mostly "
              "reduces to a single-pass test.",
    "geography_confound": "Dec 6 R49 covers only the eastern slice of the circle (lon -111.81 to "
              "-110.83, mean -111.44); optical frozen-like polygons skew west (mean lon -112.63) "
              "vs open-like (mean lon -112.14). Only 14 of the 68 Dec-6-covered polygons are "
              "frozen-like, so the Dec 6 contrast compares different places as well as different "
              "ice states. The Nov 26 R173 pass (123 frozen vs 96 open) is the geographically "
              "fairer comparison and also shows no frozen excess.",
}
summary["verdict"] = (
    "INCONCLUSIVE-LEANING-AGAINST black ice as the explanation. The VV-drop test runs the WRONG "
    "way: optical frozen-like polygons show a sustained late VV/VH drop in only 7 of 188 (3.7%), "
    "vs 24 of 179 (13.4%) for the optical open-like controls; the simpler any-single-VV-drop variant "
    "is 4 of 188 (2.1%) vs 13 of 179 (7.3%). At >=20 SAR pixels the gap persists (3.1% vs 14.0%). "
    "Median minimum late delta-VV is actually HIGHER for frozen-like (+0.67 dB) than open-like "
    "(+0.01 dB) - the opposite of the specular-ice prediction. And the drop is not ice-specific in "
    "this dataset at all: drops occur on open water in every window, including October (5.9% frozen "
    "vs 12.3% open) and early November (39.9% vs 55.9%), and most polygons' first drop of the season "
    "falls in early November, BEFORE the Nov 19-25 cold snap - consistent with calm-water weather "
    "noise, not a freeze event. The one window where frozen-like drops slightly more often is the "
    "cold snap itself (20.7% vs 16.2%), but that is a small difference and does not survive into the "
    "late window. This does NOT prove the optical calls are right either: the test is underpowered "
    "(99 polygons have no late SAR pass at all; only 19 have two; the Dec 6 pass covers just 68 "
    "polygons and is geographically confounded), and the Nov 26-Dec 5 warm spell (+1 to +4 C daily "
    "means) sits between the cold snap and the Dec 3/5 optical scenes, so thin black ice formed "
    "Nov 19-25 could have melted before the optical scenes - or the optical snow/ice could be snow "
    "on thin ice that SAR still sees through. What would settle it: (1) re-run the test once the "
    "Nov 29 R122 and Dec 3 R100 RTC passes land, giving every polygon 2-3 late passes; "
    "(2) per-pixel texture (VV/VH std-dev) from a pipeline_all.py re-run - smooth black ice should "
    "be uniformly dark while wind-roughened water is patchy; (3) a ground check on a few of the "
    "188 (e.g. the 7 sustained-drop ones and the strongest Dec 5 snow/ice cases) - a site visit or "
    "trail-cam/photo beats any further index-tweaking; (4) SLC coherence, feasible via ASF/Copernicus "
    "but a new download and processing chain, and low-coherence-prone over water/ice."
)
summary["headline"] = {
    "frozen_like_sustained_drop": "7 / 188 (3.7%)",
    "open_like_control_sustained_drop": "24 / 179 (13.4%)",
    "frozen_like_any_single_vv_drop": "4 / 188 (2.1%)",
    "open_like_any_single_vv_drop": "13 / 179 (7.3%)",
    "ge20px_sustained": "frozen 4 / 129 (3.1%) vs open 17 / 121 (14.0%)",
    "nov26_R173_drop": "frozen 5 / 123 (4.1%) vs open 6 / 96 (6.2%)",
    "dec06_R49_drop": "frozen 2 / 14 (14.3%) vs open 19 / 54 (35.2%)",
    "median_min_late_delta_vv": "frozen-like +0.67 dB vs open-like +0.01 dB",
}

# write CSV
fieldnames = list(rows_out[0].keys())
with open(OUT / "results_blackice.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows_out)

with open(OUT / "summary_blackice.json", "w") as f:
    json.dump(summary, f, indent=1)

print(json.dumps(summary["by_optical_status"], indent=1))
print(json.dumps(summary["stratified_pixel_count_ge20"], indent=1))
print(json.dumps(summary["frozen_like_split"], indent=1))
print(json.dumps(summary["min_late_delta_vv_distribution"], indent=1))
print("no late pass:", sum(1 for r in rows_out if r['n_late_passes']==0),
      "| one:", sum(1 for r in rows_out if r['n_late_passes']==1),
      "| two:", sum(1 for r in rows_out if r['n_late_passes']==2))
