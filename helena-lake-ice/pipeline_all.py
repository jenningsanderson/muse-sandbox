"""All-polygon Sentinel-1 RTC lake-ice run for the 100 km Helena inventory.

Jennings' point (2026-12-07): if a polygon has ANY usable pixels, use them.
The 3-lake prototype eroded every polygon by 250 m to get a clean core,
which throws away every small or narrow polygon. This pipeline does NOT
erode. Shoreline / land mixing inside a polygon is roughly constant over
time, so the TEMPORAL CHANGE of a polygon's own backscatter vs its own
same-track October baseline is informative even with few or mixed pixels.
Pixel count is therefore a CONFIDENCE measure, never an inclusion gate:
all 1,326 polygons from all_water_100km/water_100km.geojson are processed.

Method
------
- Planetary Computer STAC, collection sentinel-1-rtc (assets vv, vh),
  2026-10-01 -> 2026-12-08, over the 100 km circle bbox. Scenes grouped
  into passes by (date, relative orbit, orbit state, platform) - tracks
  are never mixed. (The prototype's sar_grids/ are 3-lake CORE clips and
  are NOT sufficient for the full circle, so full scenes are re-fetched
  here, once per pass, at scene level.)
- Reads are done per spatial cluster (0.1-degree cells of polygons), NOT
  per lake: for each RTC item the vv/vh datasets are opened once and each
  cluster window intersecting the item footprint is read once, then zonal
  stats are computed for every polygon in the cluster from that window.
- Analysis grid: RTC read decimated x3 from the 10 m posting -> ~30 m,
  exactly as pipeline_s1.py. Per polygon per pass: median VV and VH (dB)
  over all raster pixels whose CENTRE falls inside the (un-eroded)
  polygon (rasterize with all_touched=False), plus pixel_count. A polygon
  with zero pixel centres on a pass is recorded as no-data for that pass.
  No supersampling / all-touched estimates are used anywhere.
- Slices of the same pass are merged per polygon by keeping the slice
  record with the largest pixel_count (same approach as the prototype).
- Classification (same heuristic family as the prototype), per track:
  October reference = median of that polygon's October per-pass medians
  on that track. Freeze candidate: dVH >= +3 dB AND dVV >= +2 dB vs the
  reference. Frozen: 2 consecutive (data-bearing, same-track) candidates.

Outputs: results_all.json, results_all.csv, summary_all.json,
         snapshot_all.json, all_polygons_timeseries.png
Checkpoint: all_runs/checkpoint.jsonl (one line per item x cluster), so a
re-run resumes instead of re-downloading.
Usage: ../valhalla-snow/venv/bin/python -u pipeline_all.py
"""
import os
os.environ.setdefault("GDAL_HTTP_UNSAFESSL", "YES")
os.environ.setdefault("GDAL_CACHEMAX", "1024")
os.environ.setdefault("GDAL_HTTP_MULTIPLEX", "YES")
os.environ.setdefault("CPL_VSIL_CURL_CACHE_SIZE", "200000000")

import sys
SHARD = int(sys.argv[sys.argv.index("--shard") + 1]) if "--shard" in sys.argv else 0
NSHARDS = int(sys.argv[sys.argv.index("--nshards") + 1]) if "--nshards" in sys.argv else 1
AGGREGATE_ONLY = "--aggregate-only" in sys.argv

import csv
import json
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from pyproj import Transformer
from rasterio.features import rasterize
from rasterio.transform import Affine
from rasterio.warp import transform_bounds
from rasterio.windows import from_bounds
from shapely.geometry import mapping, shape
from shapely.ops import transform as shp_transform
from shapely.strtree import STRtree

HERE = Path(__file__).parent
RUN = HERE / "all_runs"
RUN.mkdir(exist_ok=True)
CKPT = RUN / f"checkpoint_shard{SHARD}.jsonl"
START, END = "2026-10-01", "2026-12-08"
REF_CUTOFF = "2026-11-01"
DECIMATE = 3  # ~30 m analysis grid, as pipeline_s1.py
CIRCLE_BBOX = [-113.34, 45.70, -110.70, 47.50]
CELL = 0.1  # degrees, spatial clusters for shared reads

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")

# ---------------------------------------------------------------- polygons
gj = json.loads((HERE / "all_water_100km" / "water_100km.geojson").read_text())
POLYS = []
for feat in gj["features"]:
    p = feat["properties"]
    POLYS.append({
        "id": p["id"], "name": p.get("name") or "", "subtype": p.get("subtype"),
        "class": p.get("class"), "area_m2": p["area_m2"], "area_km2": p["area_km2"],
        "approx_width_m": p.get("approx_width_m"),
        "distance_km_from_helena": p.get("distance_km_from_helena"),
        "geom": shape(feat["geometry"]),
    })
print(f"{len(POLYS)} polygons loaded", flush=True)

# clusters: 0.1-degree cells by centroid; window = merged member bbox + pad
cells = defaultdict(list)
for i, pol in enumerate(POLYS):
    c = pol["geom"].centroid
    cells[(int(np.floor(c.x / CELL)), int(np.floor(c.y / CELL)))].append(i)
CLUSTERS = []
for key, idxs in sorted(cells.items()):
    xs = [POLYS[i]["geom"].bounds for i in idxs]
    bbox = [min(b[0] for b in xs) - 0.002, min(b[1] for b in xs) - 0.002,
            max(b[2] for b in xs) + 0.002, max(b[3] for b in xs) + 0.002]
    CLUSTERS.append({"cell": f"{key[0]}_{key[1]}", "idxs": idxs, "bbox": bbox})
print(f"{len(CLUSTERS)} clusters", flush=True)
cell_tree = STRtree([shape({"type": "Polygon", "coordinates": [[
    [c["bbox"][0], c["bbox"][1]], [c["bbox"][2], c["bbox"][1]],
    [c["bbox"][2], c["bbox"][3]], [c["bbox"][0], c["bbox"][3]],
    [c["bbox"][0], c["bbox"][1]]]]}) for c in CLUSTERS])


def retry(fn, what):
    last = None
    for wait in (0, 3, 8, 20):
        if wait:
            time.sleep(wait)
        try:
            return fn()
        except Exception as e:
            last = e
            print(f"  retry {what}: {type(e).__name__}", flush=True)
    raise last


# ------------------------------------------------------------- checkpoint
done = {}
for path in sorted(RUN.glob("checkpoint*.jsonl")):
    for line in path.read_text().splitlines():
        if line.strip():
            rec = json.loads(line)
            done[rec["key"]] = rec["stats"]
print(f"checkpoint: {len(done)} item x cluster records already done", flush=True)
ckpt_fh = CKPT.open("a")


def read_band_window(ds, bbox):
    b = transform_bounds("EPSG:4326", ds.crs, *bbox)
    win = from_bounds(*b, transform=ds.transform)
    win = win.round_offsets().round_lengths()
    h, w = int(win.height), int(win.width)
    arr = ds.read(1, window=win,
                  out_shape=(max(h // DECIMATE, 1), max(w // DECIMATE, 1)))
    wtr = ds.window_transform(win)
    wtr = Affine(wtr.a * DECIMATE, wtr.b, wtr.c, wtr.d, wtr.e * DECIMATE, wtr.f)
    with np.errstate(invalid="ignore", divide="ignore"):
        db = np.where(arr > 0, 10 * np.log10(arr.astype(np.float32)), np.nan)
    return db, wtr


def process_item(item):
    """Process one RTC item over every cluster its footprint touches."""
    footprint = shape(item.geometry)
    cand = [CLUSTERS[i] for i in cell_tree.query(footprint, predicate="intersects")]
    signed = planetary_computer.sign(item)
    hrefs = {a: signed.assets[a].href for a in ("vv", "vh")}
    # transformers per raster CRS, built lazily inside first read
    state = {"tr": {}}

    def geoms_for(crs, idxs):
        if crs not in state["tr"]:
            state["tr"][crs] = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        tr = state["tr"][crs]
        return [shp_transform(tr.transform, POLYS[i]["geom"]) for i in idxs]

    with rasterio.open(hrefs["vv"]) as dsv, rasterio.open(hrefs["vh"]) as dsh:
        crs = str(dsv.crs)
        for cluster in cand:
            key = f"{item.id}|{cluster['cell']}"
            if key in done:
                continue
            try:
                vv, wtr = retry(lambda: read_band_window(dsv, cluster["bbox"]),
                                f"vv {item.id[:24]} {cluster['cell']}")
                vh, _ = retry(lambda: read_band_window(dsh, cluster["bbox"]),
                              f"vh {item.id[:24]} {cluster['cell']}")
            except Exception as e:
                print(f"  FAILED {key}: {type(e).__name__}: {e}", flush=True)
                continue
            geoms = geoms_for(crs, cluster["idxs"])
            labels = rasterize(
                ((g, j + 1) for j, g in enumerate(geoms)),
                out_shape=vv.shape, transform=wtr, fill=0, dtype="int32")
            valid = np.isfinite(vv) & np.isfinite(vh)
            stats = {}
            for j, i in enumerate(cluster["idxs"]):
                m = valid & (labels == j + 1)
                n = int(m.sum())
                if n == 0:
                    stats[str(i)] = {"n_px": 0, "vv_db": None, "vh_db": None}
                else:
                    stats[str(i)] = {
                        "n_px": n,
                        "vv_db": round(float(np.median(vv[m])), 2),
                        "vh_db": round(float(np.median(vh[m])), 2),
                    }
            ckpt_fh.write(json.dumps({"key": key, "stats": stats}) + "\n")
            ckpt_fh.flush()
            done[key] = stats
    return len(cand)


def main():
    items = list(catalog.search(collections=["sentinel-1-rtc"], bbox=CIRCLE_BBOX,
                                datetime=f"{START}/{END}", max_items=1000).items())
    passes = {}
    for it in items:
        key = (it.datetime.date().isoformat(),
               str(it.properties.get("sat:relative_orbit")),
               it.properties.get("sat:orbit_state"),
               it.properties.get("platform"))
        passes.setdefault(key, []).append(it)
    print(f"S1 RTC: {len(items)} items in {len(passes)} passes", flush=True)

    if not AGGREGATE_ONLY:
        my_passes = [k for j, k in enumerate(sorted(passes)) if j % NSHARDS == SHARD]
        print(f"shard {SHARD}/{NSHARDS}: {len(my_passes)} passes", flush=True)
        for key in my_passes:
            for it in sorted(passes[key], key=lambda x: x.id):
                n = process_item(it)
                print(f"item {it.id[:44]} pass {key[0]} R{key[1]}: {n} clusters", flush=True)
        print(f"shard {SHARD} downloads complete", flush=True)
        return

    # -------------------------------------------- merge slices into passes
    # rebuild per-item stats from checkpoint, keyed by item id
    item_pass = {}
    for it in items:
        key = (it.datetime.date().isoformat(),
               str(it.properties.get("sat:relative_orbit")),
               it.properties.get("sat:orbit_state"),
               it.properties.get("platform"))
        item_pass[it.id] = key
    # per polygon per pass: keep slice with max n_px; also track attempts
    per_poly = [defaultdict(dict) for _ in POLYS]  # idx -> passkey -> record
    attempts = [dict() for _ in POLYS]             # idx -> passkey -> max n_px seen (incl 0)
    for ckey, stats in done.items():
        item_id = ckey.split("|")[0]
        pk = item_pass.get(item_id)
        if pk is None:
            continue
        for sidx, s in stats.items():
            i = int(sidx)
            attempts[i][pk] = max(attempts[i].get(pk, 0), s["n_px"])
            if s["n_px"] > 0:
                cur = per_poly[i].get(pk)
                if cur is None or s["n_px"] > cur["n_px"]:
                    per_poly[i][pk] = {"date": pk[0], "track": pk[1],
                                       "orbit_state": pk[2], "platform": pk[3],
                                       "n_px": s["n_px"], "vv_db": s["vv_db"],
                                       "vh_db": s["vh_db"]}

    # ------------------------------------------------------- classification
    def tier(n_px, width):
        if n_px is None or n_px == 0:
            return "no-data"
        if n_px >= 100:
            t = "high"
        elif n_px >= 20:
            t = "medium"
        elif n_px >= 3:
            t = "low"
        else:
            t = "minimal"
        # width gate: a polygon narrower than ~2 px cannot carry a high tier
        if width is not None:
            if width < 30 and t in ("high", "medium"):
                t = "low"
            elif width < 60 and t == "high":
                t = "medium"
        return t

    results = []
    for i, pol in enumerate(POLYS):
        by_track = defaultdict(list)
        for pk, rec in per_poly[i].items():
            by_track[pk[1]].append(rec)
        refs = {}
        for track, recs in by_track.items():
            octs = [r for r in recs if r["date"] < REF_CUTOFF]
            if octs:
                refs[track] = {"vv_db": round(float(np.median([r["vv_db"] for r in octs])), 2),
                               "vh_db": round(float(np.median([r["vh_db"] for r in octs])), 2),
                               "n_scenes": len(octs)}
        series = []
        frozen = False
        for track, recs in by_track.items():
            prev_cand = False
            for r in sorted(recs, key=lambda x: x["date"]):
                ref = refs.get(track)
                if ref is None:
                    r = {**r, "delta_vv_db": None, "delta_vh_db": None,
                         "label": "no_reference"}
                else:
                    dvv = round(r["vv_db"] - ref["vv_db"], 2)
                    dvh = round(r["vh_db"] - ref["vh_db"], 2)
                    if r["date"] < REF_CUTOFF:
                        lab = "reference_open_water"
                    elif dvh >= 3.0 and dvv >= 2.0:
                        lab = "freeze_candidate"
                    elif dvh <= 1.0 and dvv <= 1.0:
                        lab = "open_like"
                    else:
                        lab = "uncertain"
                    r = {**r, "delta_vv_db": dvv, "delta_vh_db": dvh, "label": lab}
                series.append(r)
                if r["label"] == "freeze_candidate" and prev_cand:
                    frozen = True
                prev_cand = r["label"] == "freeze_candidate"
        series.sort(key=lambda x: (x["date"], x["track"]))
        post = [r for r in series if r["date"] >= REF_CUTOFF and r["label"] != "no_reference"]
        latest = post[-1] if post else (series[-1] if series else None)
        # last chronological attempt (incl. zero-pixel passes)
        last_attempt = None
        if attempts[i]:
            pk_last = max(attempts[i].keys(), key=lambda k: k[0])
            last_attempt = {"date": pk_last[0], "track": pk_last[1],
                            "n_px": attempts[i][pk_last]}
        if frozen:
            status = "frozen"
        elif not refs or not post:
            status = "insufficient-data"
        elif latest and latest["label"] == "freeze_candidate":
            status = "candidate"
        elif latest and latest["label"] == "open_like":
            status = "open-like"
        else:
            status = "uncertain"
        n_latest = latest["n_px"] if latest else None
        results.append({
            **{k: pol[k] for k in ("id", "name", "subtype", "class", "area_m2",
                                   "area_km2", "approx_width_m",
                                   "distance_km_from_helena")},
            "status": status,
            "latest_date": latest["date"] if latest else None,
            "latest_track": latest["track"] if latest else None,
            "latest_vv_db": latest["vv_db"] if latest else None,
            "latest_vh_db": latest["vh_db"] if latest else None,
            "latest_delta_vv_db": latest.get("delta_vv_db") if latest else None,
            "latest_delta_vh_db": latest.get("delta_vh_db") if latest else None,
            "latest_label": latest.get("label") if latest else None,
            "pixel_count_latest": n_latest,
            "confidence_tier": tier(n_latest, pol["approx_width_m"]),
            "n_passes_with_data": len(series),
            "n_passes_no_data": sum(1 for v in attempts[i].values() if v == 0),
            "last_attempt": last_attempt,
            "references_october": {t: refs[t] for t in refs},
            "series": series,
        })

    # ------------------------------------------------------------ outputs
    (HERE / "results_all.json").write_text(json.dumps(
        {"generated_for_date": "2026-12-07", "n_polygons": len(results),
         "passes_processed": [{"date": k[0], "track": k[1], "orbit_state": k[2],
                               "platform": k[3], "n_items": len(v)}
                              for k, v in sorted(passes.items())],
         "results": results}, indent=1))
    with (HERE / "results_all.csv").open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "name", "subtype", "class", "area_m2", "area_km2",
                    "approx_width_m", "distance_km_from_helena", "status",
                    "latest_date", "latest_track", "latest_vv_db", "latest_vh_db",
                    "latest_delta_vv_db", "latest_delta_vh_db", "latest_label",
                    "pixel_count_latest", "confidence_tier", "n_passes_with_data",
                    "n_passes_no_data"])
        for r in results:
            w.writerow([r[k] for k in ("id", "name", "subtype", "class", "area_m2",
                                       "area_km2", "approx_width_m",
                                       "distance_km_from_helena", "status",
                                       "latest_date", "latest_track", "latest_vv_db",
                                       "latest_vh_db", "latest_delta_vv_db",
                                       "latest_delta_vh_db", "latest_label",
                                       "pixel_count_latest", "confidence_tier",
                                       "n_passes_with_data", "n_passes_no_data")])
    by_status = Counter(r["status"] for r in results)
    by_tier = Counter(r["confidence_tier"] for r in results)
    by_subtype = {}
    for sub in sorted({r["subtype"] for r in results}):
        by_subtype[sub] = dict(Counter(r["status"] for r in results
                                       if r["subtype"] == sub))
    zero_latest = sum(1 for r in results
                      if r["last_attempt"] and r["last_attempt"]["n_px"] == 0)
    never = sum(1 for r in results if r["n_passes_with_data"] == 0)
    summary = {
        "generated_for_date": "2026-12-07",
        "n_polygons": len(results),
        "method_grid": "~30 m (RTC 10 m posting decimated x3, as pipeline_s1.py); "
                       "pixel-centre rule, NO erosion",
        "passes_processed": [{"date": k[0], "track": k[1], "orbit_state": k[2],
                              "platform": k[3], "n_items": len(v)}
                             for k, v in sorted(passes.items())],
        "n_passes": len(passes),
        "counts_by_status": dict(by_status),
        "counts_by_confidence_tier": dict(by_tier),
        "counts_by_subtype_and_status": by_subtype,
        "status_by_tier": {t: dict(Counter(r["status"] for r in results
                                           if r["confidence_tier"] == t))
                           for t in sorted(by_tier)},
        "polygons_zero_px_on_latest_attempt": zero_latest,
        "polygons_never_any_pixel": never,
        "polygons_0_to_2_px_at_latest": sum(
            1 for r in results if r["pixel_count_latest"] is not None
            and r["pixel_count_latest"] <= 2),
        "frozen_or_candidate": [
            {k: r[k] for k in ("id", "name", "subtype", "area_km2", "approx_width_m",
                               "pixel_count_latest", "confidence_tier", "status",
                               "latest_date", "latest_track", "latest_delta_vv_db",
                               "latest_delta_vh_db")}
            for r in results if r["status"] in ("frozen", "candidate")],
    }
    (HERE / "summary_all.json").write_text(json.dumps(summary, indent=1))
    snapshot = {
        "generated_for_date": "2026-12-07",
        "source": "pipeline_all.py - all-polygon Sentinel-1 RTC run, no erosion, "
                  "temporal change vs own October baseline; pixel count = confidence",
        "headline": {"n_polygons": len(results), "counts_by_status": dict(by_status),
                     "counts_by_confidence_tier": dict(by_tier),
                     "n_passes": len(passes)},
        "polygons": [{k: r[k] for k in ("id", "name", "subtype", "class", "area_km2",
                                        "approx_width_m", "distance_km_from_helena",
                                        "status", "latest_date", "latest_track",
                                        "latest_vv_db", "latest_vh_db",
                                        "latest_delta_vv_db", "latest_delta_vh_db",
                                        "pixel_count_latest", "confidence_tier")}
                     for r in results],
    }
    (HERE / "snapshot_all.json").write_text(json.dumps(snapshot, indent=1))

    # ------------------------------------------------------------ chart
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(13, 5.2))
    ax = axes[0]
    colours = {"frozen": "#cc2222", "candidate": "#ee8822", "open-like": "#2266aa",
               "uncertain": "#888888", "insufficient-data": "#cccccc"}
    for status, col in colours.items():
        pts = [r for r in results if r["status"] == status
               and r["latest_delta_vh_db"] is not None]
        if pts:
            ax.scatter([r["latest_delta_vh_db"] for r in pts],
                       [r["latest_delta_vv_db"] for r in pts],
                       s=14, c=col, alpha=0.65, label=f"{status} ({len(pts)})")
    ax.axvline(3.0, color="#cc2222", lw=0.8, ls="--")
    ax.axhline(2.0, color="#cc2222", lw=0.8, ls="--")
    ax.set_xlabel("latest ΔVH vs own October baseline (dB)")
    ax.set_ylabel("latest ΔVV vs own October baseline (dB)")
    ax.set_title("Latest-pass deltas per polygon (dashed = freeze-candidate thresholds)")
    ax.grid(alpha=0.3); ax.legend(fontsize=8)
    ax = axes[1]
    tiers = ["high", "medium", "low", "minimal", "no-data"]
    counts = [by_tier.get(t, 0) for t in tiers]
    ax.bar(tiers, counts, color=["#226644", "#55aa77", "#ddaa33", "#dd6633", "#bbbbbb"])
    ax.set_ylabel("polygons")
    ax.set_title("Confidence tier at latest pass (pixel count on ~30 m grid;\n"
                 "832 of 1,326 polygons are < 0.01 km²)")
    for j, v in enumerate(counts):
        ax.text(j, v + 15, str(v), ha="center", fontsize=9)
    fig.suptitle("All 1,326 Helena-area water polygons - Sentinel-1 RTC, Oct-Dec 2026, "
                 "NO erosion", fontsize=12, fontweight="bold")
    fig.tight_layout()
    fig.savefig(HERE / "all_polygons_timeseries.png", dpi=130, bbox_inches="tight")
    plt.close(fig)
    print("STATUS", dict(by_status), flush=True)
    print("TIERS", dict(by_tier), flush=True)
    print(f"zero-px on latest attempt: {zero_latest}; never any pixel: {never}")
    print("done: results_all.json results_all.csv summary_all.json snapshot_all.json "
          "all_polygons_timeseries.png")


if __name__ == "__main__":
    main()
