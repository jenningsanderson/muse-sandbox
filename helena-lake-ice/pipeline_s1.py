"""Sentinel-1 RTC lake-ice prototype for Canyon Ferry, Hauser & Lake Helena.

Lake geometries are Overture Maps base/theme=water polygons (release
2026-11-18.0, see lakes.json / extract_overture.py). Extents come from
the GeoParquet per-row `bbox` struct column; stats are computed inside
each polygon eroded 250 m inward (lakes_core.geojson) to avoid shoreline
mixed pixels - NOT inside a rectangular box.

Method: group Sentinel-1 RTC scenes by (date, relative orbit, orbit
state). Per track, the October 2026 scenes form a pre-freeze (open-water)
reference: the reference value per lake/track/polarisation is the median
of the October per-scene core medians. For each Nov-Dec scene we report
core median VV dB, VH dB, VH-VV, coverage, and deltas vs the same-track
October reference. Heuristic classification (transparent, not universal):
a scene is a *freeze candidate* when dVH >= +3 dB AND dVV >= +2 dB vs
reference; a lake is *definitively frozen* (on that track) after 2
consecutive same-track freeze candidates. Anything between open-water
reference levels and the candidate thresholds is *uncertain*.

Also: a light Sentinel-2 optical check (SCL + NDSI over the same cores)
and Helena freezing degree-days from the Open-Meteo archive API with a
Stefan's-law modelled thickness RANGE (model, not a measurement).

Usage: ../valhalla-snow/venv/bin/python pipeline_s1.py
Outputs: results.json, snapshot.json, small_multiples.png, fdd.json,
         optical.json, sar_grids/*.npz
"""
import os
os.environ.setdefault("GDAL_HTTP_UNSAFESSL", "YES")

import json
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
import requests
from pystac_client import Client
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from shapely.geometry import mapping, shape
from shapely.ops import transform as shp_transform

HERE = Path(__file__).parent
GRIDS = HERE / "sar_grids"
GRIDS.mkdir(exist_ok=True)
START, END = "2026-10-01", "2026-12-08"  # END = today+1 for STAC datetime
REF_CUTOFF = "2026-11-01"
DECIMATE = 3  # read RTC at ~30 m (native 10 m) - median stats are robust

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32612", always_xy=True)

LAKES = json.loads((HERE / "lakes.json").read_text())["lakes"]
CORES = {}
for feat in json.loads((HERE / "lakes_core.geojson").read_text())["features"]:
    CORES[feat["properties"]["name"]] = shape(feat["geometry"])
# read groups: lakes sharing one raster read (union of Overture bboxes)
READ_GROUPS = [["Canyon Ferry Lake"], ["Hauser Lake", "Lake Helena"]]


def retry(fn, what):
    last = None
    for wait in (0, 3, 8, 20):
        if wait:
            time.sleep(wait)
        try:
            return fn()
        except Exception as e:
            last = e
            print(f"  retry for {what}: {type(e).__name__}", flush=True)
    raise last


def read_band_db(item, asset, bbox):
    href = planetary_computer.sign(item).assets[asset].href

    def go():
        with rasterio.open(href) as ds:
            b = transform_bounds("EPSG:4326", ds.crs, *bbox)
            win = from_bounds(*b, transform=ds.transform)
            win = win.round_offsets().round_lengths()
            h, w = int(win.height), int(win.width)
            arr = ds.read(1, window=win,
                          out_shape=(max(h // DECIMATE, 1), max(w // DECIMATE, 1)))
            return arr, ds.window_transform(win), ds.crs
    arr, wtr, crs = retry(go, f"{asset} {item.id[:28]}")
    # rescale transform for decimation
    from rasterio.transform import Affine
    wtr = Affine(wtr.a * DECIMATE, wtr.b, wtr.c, wtr.d, wtr.e * DECIMATE, wtr.f)
    with np.errstate(invalid="ignore", divide="ignore"):
        db = np.where(arr > 0, 10 * np.log10(arr.astype(np.float32)), np.nan)
    return db, wtr, crs


def core_mask(name, wtr, crs, shp):
    geom = CORES[name]
    if str(crs) != "EPSG:4326":
        geom = shp_transform(to_utm.transform, geom)
    return geometry_mask([mapping(geom)], out_shape=shp, transform=wtr,
                         invert=True)


def scene_stats_for_item(item):
    """Return {lake: stats} for one RTC item (one slice of a pass)."""
    out = {}
    for group in READ_GROUPS:
        bbox = [min(LAKES[n]["bbox"][0] for n in group),
                min(LAKES[n]["bbox"][1] for n in group),
                max(LAKES[n]["bbox"][2] for n in group),
                max(LAKES[n]["bbox"][3] for n in group)]
        try:
            vv, wtr, crs = read_band_db(item, "vv", bbox)
            vh, _, _ = read_band_db(item, "vh", bbox)
        except Exception as e:
            print(f"  FAILED read {item.id[:40]}: {type(e).__name__}: {e}", flush=True)
            continue
        for name in group:
            mask = core_mask(name, wtr, crs, vv.shape)
            valid = mask & np.isfinite(vv) & np.isfinite(vh)
            cov = round(100 * float(valid.sum() / max(mask.sum(), 1)), 1)
            if valid.sum() < 50:
                out[name] = {"coverage_pct": cov, "n_px": int(valid.sum())}
                continue
            vv_m = float(np.nanmedian(vv[valid])); vh_m = float(np.nanmedian(vh[valid]))
            out[name] = {
                "coverage_pct": cov, "n_px": int(valid.sum()),
                "vv_db": round(vv_m, 2), "vh_db": round(vh_m, 2),
                "vh_minus_vv_db": round(vh_m - vv_m, 2),
                "_vv": vv, "_vh": vh, "_mask": mask, "_wtr": wtr, "_crs": str(crs),
            }
    return out


def s1_timeseries():
    combined = [min(v["bbox"][0] for v in LAKES.values()),
                min(v["bbox"][1] for v in LAKES.values()),
                max(v["bbox"][2] for v in LAKES.values()),
                max(v["bbox"][3] for v in LAKES.values())]
    items = list(catalog.search(collections=["sentinel-1-rtc"], bbox=combined,
                                datetime=f"{START}/{END}", max_items=200).items())
    groups = {}
    for it in items:
        key = (it.datetime.date().isoformat(),
               str(it.properties.get("sat:relative_orbit")),
               it.properties.get("sat:orbit_state"),
               it.properties.get("platform"))
        groups.setdefault(key, []).append(it)
    print(f"S1 RTC: {len(items)} items in {len(groups)} passes", flush=True)

    records = []  # per lake per pass
    for (day, track, orbit_state, platform), its in sorted(groups.items()):
        per_lake = {}
        grid_store = {}
        for it in its:
            st = scene_stats_for_item(it)
            for name, s in st.items():
                if "vv_db" not in s:
                    continue
                # mosaic slices: keep the slice with more valid pixels
                if name not in per_lake or s["n_px"] > per_lake[name]["n_px"]:
                    per_lake[name] = s
                    grid_store[name] = s
        for name, s in per_lake.items():
            rec = {"date": day, "track": track, "orbit_state": orbit_state,
                   "platform": platform, "lake": name,
                   "coverage_pct": s["coverage_pct"], "n_px": s["n_px"],
                   "vv_db": s["vv_db"], "vh_db": s["vh_db"],
                   "vh_minus_vv_db": s["vh_minus_vv_db"]}
            records.append(rec)
            fn = GRIDS / f"{day}_R{track}_{name.replace(' ', '_')}.npz"
            np.savez_compressed(fn, vv_db=s["_vv"].astype(np.float16),
                                vh_db=s["_vh"].astype(np.float16), core=s["_mask"])
            print(f"S1 {day} R{track} {orbit_state[:3]} {name}: "
                  f"VV {s['vv_db']} VH {s['vh_db']} VH-VV {s['vh_minus_vv_db']} "
                  f"cov {s['coverage_pct']}%", flush=True)
    # GRD passes awaiting RTC
    grd = list(catalog.search(collections=["sentinel-1-grd"], bbox=combined,
                              datetime=f"2026-11-01/{END}", max_items=200).items())
    rtc_days = {r["date"] for r in records}
    pending = sorted({it.datetime.date().isoformat() for it in grd} - rtc_days)
    print("GRD passes awaiting RTC publication:", pending, flush=True)
    return records, pending


def classify(records):
    """Add deltas vs same-track October reference + labels; per-lake summary."""
    refs = {}
    for r in records:
        if r["date"] < REF_CUTOFF:
            refs.setdefault((r["lake"], r["track"]), []).append(r)
    ref_val = {}
    for k, rs in refs.items():
        ref_val[k] = {"vv_db": round(float(np.median([r["vv_db"] for r in rs])), 2),
                      "vh_db": round(float(np.median([r["vh_db"] for r in rs])), 2),
                      "n_scenes": len(rs),
                      "dates": [r["date"] for r in rs]}
    for r in records:
        ref = ref_val.get((r["lake"], r["track"]))
        if ref is None:
            r.update({"delta_vv_db": None, "delta_vh_db": None,
                      "label": "no_reference"})
        else:
            dvv = round(r["vv_db"] - ref["vv_db"], 2)
            dvh = round(r["vh_db"] - ref["vh_db"], 2)
            r.update({"delta_vv_db": dvv, "delta_vh_db": dvh})
            if r["date"] < REF_CUTOFF:
                r["label"] = "reference_open_water"
            elif dvh >= 3.0 and dvv >= 2.0:
                r["label"] = "freeze_candidate"
            elif dvh <= 1.0 and dvv <= 1.0:
                r["label"] = "open_like"
            else:
                r["label"] = "uncertain"
    summary = {}
    for name in LAKES:
        rs = [r for r in records if r["lake"] == name and r["date"] >= REF_CUTOFF]
        ice_on, prev_cand = None, {}
        for r in sorted(rs, key=lambda x: (x["date"], x["track"])):
            if r["label"] == "freeze_candidate" and prev_cand.get(r["track"]):
                ice_on = prev_cand[r["track"]]
                break
            prev_cand[r["track"]] = r["date"] if r["label"] == "freeze_candidate" else None
        latest = max(rs, key=lambda x: x["date"]) if rs else None
        summary[name] = {
            "ice_on_candidate_date": ice_on,
            "definitively_frozen": ice_on is not None,
            "latest": latest,
            "n_post_oct_passes": len(rs),
        }
    return ref_val, summary


def fdd_and_thickness(summary):
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {"latitude": 46.59, "longitude": -112.02,
              "start_date": "2026-10-01", "end_date": "2026-12-07",
              "daily": "temperature_2m_mean,temperature_2m_max,temperature_2m_min",
              "timezone": "America/Denver"}
    j = requests.get(url, params=params, timeout=60).json()
    days = j["daily"]
    series, cum, cum_from = [], 0.0, {}
    for t, m in zip(days["time"], days["temperature_2m_mean"]):
        if t >= "2026-11-01" and m is not None:
            cum += max(0.0, 0.0 - m)
        cum_from[t] = round(cum, 1)
        series.append({"date": t, "tmean_c": m, "fdd_cum_from_nov1": round(cum, 1)})
    out = {"source": "Open-Meteo archive API (ERA5/IFS reanalysis), Helena 46.59,-112.02",
           "fdd_total_nov1_to_dec7": round(cum, 1), "daily": series, "lakes": {}}
    for name, s in summary.items():
        ion = s["ice_on_candidate_date"]
        if not ion:
            out["lakes"][name] = {"ice_on": None, "fdd_since_ice_on": 0.0,
                                  "modelled_thickness_cm": [0.0, 0.0],
                                  "note": "no ice-on detected - thickness model not started"}
            continue
        fdd_since = round(cum - cum_from.get(ion, cum), 1)
        # Stefan: h = alpha * sqrt(FDD), alpha 2.5-4.5 cm/sqrt(C-day)
        lo, hi = 2.5 * fdd_since ** 0.5, 4.5 * fdd_since ** 0.5
        out["lakes"][name] = {"ice_on": ion, "fdd_since_ice_on": fdd_since,
                              "modelled_thickness_cm": [round(lo, 1), round(hi, 1)],
                              "note": "Stefan's-law MODEL range (alpha 2.5-4.5), not a measurement"}
    (HERE / "fdd.json").write_text(json.dumps(out, indent=1))
    return out


def optical_check():
    """Light Sentinel-2 check: clearest recent scenes, SCL+NDSI over cores."""
    combined = [min(v["bbox"][0] for v in LAKES.values()),
                min(v["bbox"][1] for v in LAKES.values()),
                max(v["bbox"][2] for v in LAKES.values()),
                max(v["bbox"][3] for v in LAKES.values())]
    items = sorted(catalog.search(collections=["sentinel-2-l2a"], bbox=combined,
                                  datetime=f"2026-11-15/{END}", max_items=100).items(),
                   key=lambda i: i.datetime)
    results = []
    # evaluate at most the 8 most recent distinct dates (light)
    seen_days = []
    for it in reversed(items):
        d = it.datetime.date().isoformat()
        if d in seen_days:
            continue
        seen_days.append(d)
        if len(seen_days) > 8:
            break
        entry = {"date": d, "scene": it.id, "lakes": {}}
        signed = planetary_computer.sign(it)
        try:
            href = signed.assets["SCL"].href

            def go_scl(href=href):
                with rasterio.open(href) as ds:
                    b = transform_bounds("EPSG:4326", ds.crs, *combined)
                    win = from_bounds(*b, transform=ds.transform).round_offsets().round_lengths()
                    return ds.read(1, window=win), ds.window_transform(win), ds.crs
            scl, wtr, crs = retry(go_scl, "SCL")
            shape = scl.shape

            def band(asset):
                h2 = planetary_computer.sign(it).assets[asset].href

                def go(h2=h2):
                    with rasterio.open(h2) as ds:
                        b = transform_bounds("EPSG:4326", ds.crs, *combined)
                        win = from_bounds(*b, transform=ds.transform).round_offsets().round_lengths()
                        return ds.read(1, window=win, out_shape=shape)
                return retry(go, asset) * 0.0001 - 0.1
            g, s11 = band("B03"), band("B11")
            with np.errstate(invalid="ignore", divide="ignore"):
                ndsi = (g - s11) / (g + s11)
            to_crs = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
            for name in LAKES:
                geom = shp_transform(to_crs.transform, CORES[name])
                mask = geometry_mask([mapping(geom)], out_shape=shape,
                                     transform=wtr, invert=True)
                if mask.sum() < 20:
                    continue
                sc = scl[mask]
                clear = ~np.isin(sc, [0, 3, 8, 9, 10])  # 1-D, over core pixels
                clear2d = ~np.isin(scl, [0, 3, 8, 9, 10])  # 2-D, for NDSI indexing
                entry["lakes"][name] = {
                    "core_cloud_or_shadow_pct": round(100 * float((~clear).mean()), 1),
                    "scl_water_pct_of_clear": (round(100 * float((sc[clear] == 6).mean()), 1)
                                               if clear.sum() else None),
                    "scl_snow_ice_pct_of_clear": (round(100 * float((sc[clear] == 11).mean()), 1)
                                                  if clear.sum() else None),
                    "ndsi_median_clear": (round(float(np.nanmedian(ndsi[mask & clear2d])), 3)
                                          if clear.sum() else None),
                }
            results.append(entry)
            print(f"S2 {d}: " + "; ".join(
                f"{n} cloud {v['core_cloud_or_shadow_pct']}% snow/ice {v['scl_snow_ice_pct_of_clear']}%"
                for n, v in entry["lakes"].items()), flush=True)
        except Exception as e:
            print(f"S2 {d} FAILED: {type(e).__name__}: {e}", flush=True)
    (HERE / "optical.json").write_text(json.dumps({"scenes": results}, indent=1))
    return results


def render(records, ref_val):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    names = list(LAKES)
    fig, axes = plt.subplots(len(names), 1, figsize=(11, 3.2 * len(names)), sharex=True)
    for ax, name in zip(axes, names):
        rs = sorted([r for r in records if r["lake"] == name], key=lambda x: x["date"])
        for track, col in [("49", "#2266aa"), ("122", "#cc7722"), ("100", "#339966"), ("173", "#aa3377")]:
            tr = [r for r in rs if r["track"] == track]
            if not tr:
                continue
            xs = [date.fromisoformat(r["date"]) for r in tr]
            ax.plot(xs, [r["vh_db"] for r in tr], "o-", color=col, label=f"VH R{track}", ms=4)
            ax.plot(xs, [r["vv_db"] for r in tr], "s--", color=col, alpha=0.55, label=f"VV R{track}", ms=3)
            ref = ref_val.get((name, track))
            if ref:
                ax.axhline(ref["vh_db"], color=col, lw=0.7, alpha=0.35)
        ax.set_title(f"{name} - core median backscatter (dB), lines = VH (solid) / VV (dashed), "
                     f"faint = Oct reference VH", fontsize=10)
        ax.set_ylabel("dB"); ax.grid(alpha=0.3); ax.legend(fontsize=7, ncol=4)
    axes[-1].set_xlabel("2026")
    fig.suptitle("Helena lakes - Sentinel-1 RTC backscatter evolution, Oct-Dec 2026 "
                 "(Overture core polygons, -250 m)", fontsize=12, fontweight="bold")
    fig.tight_layout()
    fig.savefig(HERE / "small_multiples.png", dpi=130, bbox_inches="tight")
    plt.close(fig)


def main():
    records, pending = s1_timeseries()
    ref_val, summary = classify(records)
    fdd = fdd_and_thickness(summary)
    try:
        optical = optical_check()
    except Exception as e:
        print(f"optical check failed entirely: {type(e).__name__}: {e}", flush=True)
        optical = []
    refs_json = {f"{lake}|R{track}": v for (lake, track), v in ref_val.items()}
    (HERE / "results.json").write_text(json.dumps(
        {"records": records, "references_october": refs_json,
         "grd_passes_awaiting_rtc": pending}, indent=1))
    snapshot = {
        "generated_for_date": "2026-12-07",
        "overture_release": "2026-11-18.0",
        "lakes": {},
        "fdd": {"total_nov1_dec7_c_days": fdd["fdd_total_nov1_to_dec7"],
                "per_lake": fdd["lakes"]},
        "grd_passes_awaiting_rtc": pending,
        "optical_scenes_checked": [{"date": o["date"], "lakes": o["lakes"]} for o in optical],
    }
    for name, info in LAKES.items():
        s = summary[name]
        lat = s["latest"]
        snapshot["lakes"][name] = {
            "overture_id": info["overture_id"], "subtype": info["subtype"],
            "class": info["class"], "bbox": info["bbox"],
            "polygon_area_km2": info["polygon_area_km2"],
            "core_area_km2": info["core_area_km2"],
            "latest_sar": lat,
            "status": ("definitively_frozen" if s["definitively_frozen"]
                       else (lat["label"] if lat else "no_data")),
            "ice_on_candidate_date": s["ice_on_candidate_date"],
            "n_post_oct_passes": s["n_post_oct_passes"],
            "series": sorted([r for r in records if r["lake"] == name],
                             key=lambda x: (x["date"], x["track"])),
        }
    (HERE / "snapshot.json").write_text(json.dumps(snapshot, indent=1))
    render(records, ref_val)
    for name in LAKES:
        s = summary[name]
        print(f"SUMMARY {name}: status={snapshot['lakes'][name]['status']} "
              f"ice_on={s['ice_on_candidate_date']} latest={s['latest']}")
    print("done: results.json snapshot.json small_multiples.png fdd.json optical.json")


if __name__ == "__main__":
    main()
