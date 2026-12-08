"""Sentinel-2 optical analysis for the 367 MID-SIZE Helena water polygons.

Mid-size = Overture base/water polygons (release 2026-11-18.0, 100 km circle
around Helena) with area in [0.01, 0.1) km2, from
all_water_100km/water_100km.geojson.

Method follows the 3-lake prototype (pipeline_s1.py optical_check):
Sentinel-2 L2A via Planetary Computer, SCL scene classification + NDSI.
Differences, per Jennings' direction: NO erosion - pixels whose centre falls
inside the FULL polygon are used (rasterio geometry_mask, all_touched=False).

SCL classes treated as cloud/shadow (not clear): {0 nodata, 3 cloud shadow,
8 cloud medium prob, 9 cloud high prob, 10 thin cirrus} - same as prototype.
Water = SCL 6, snow/ice = SCL 11, percentages computed among CLEAR pixels.

Minimum-evidence (usable) rule: a polygon-scene counts as evidence when
clear_pixel_count >= 3 AND clear pixels are >= 50% of the polygon's pixels
in that scene.

Classification (per polygon, from its LATEST usable scene; if several usable
scenes share that date, the one with most clear pixels):
  snow/ice >= 50% of clear -> frozen-like
  water    >= 50% of clear -> open-like
  neither dominant -> plurality of the two classes, basis flagged weak
  no usable scene in window -> no-usable-scene
Optical is confirmation, not proof - see README.md.

NDSI is computed (B03/B11, prototype formula, reflectance = DN*0.0001 - 0.1)
in a second pass, only for each polygon's BEST (classification) scene - the
prototype found NDSI unstable over dark water, so classification rests on
SCL and NDSI is reported as auxiliary evidence for that scene only.

Window: 2026-10-01 to 2026-12-07 inclusive (STAC datetime 2026-10-01/2026-12-08).
"""
import os
os.environ.setdefault("GDAL_HTTP_UNSAFESSL", "YES")

import csv
import json
import time
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.warp import transform_bounds
from rasterio.windows import Window, from_bounds
from shapely.geometry import mapping, shape
from shapely.ops import transform as shp_transform

HERE = Path(__file__).parent
ROOT = HERE.parent
OUT = HERE
SEARCH_BBOX = [-113.33, 45.70, -110.71, 47.50]  # 100 km circle bbox, as prototype/STAC searches
DATETIME = "2026-10-01/2026-12-08"
CLOUD_SHADOW = [0, 3, 8, 9, 10]
MIN_CLEAR_PX = 3
MIN_CLEAR_FRAC = 0.50

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")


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


# ---------- load + select the 367 ----------
gj = json.loads((ROOT / "all_water_100km" / "water_100km.geojson").read_text())
polys = []
for f in gj["features"]:
    p = f["properties"]
    if 0.01 <= p["area_km2"] < 0.1:
        polys.append({
            "id": p["id"], "name": p.get("name") or "", "subtype": p["subtype"],
            "class": p["class"], "area_km2": p["area_km2"], "area_m2": p["area_m2"],
            "approx_width_m": p["approx_width_m"],
            "bbox": [p["bbox_xmin"], p["bbox_ymin"], p["bbox_xmax"], p["bbox_ymax"]],
            "geom": shape(f["geometry"]),
        })
assert len(polys) == 367, f"selection is {len(polys)}, expected 367"
print(f"selected {len(polys)} mid-size polygons", flush=True)

# ---------- STAC search ----------
items = sorted(catalog.search(collections=["sentinel-2-l2a"], bbox=SEARCH_BBOX,
                              datetime=DATETIME, max_items=1000).items(),
               key=lambda i: i.datetime)
print(f"STAC items in window: {len(items)}", flush=True)


def candidates_for(item):
    ib = item.bbox
    return [i for i, p in enumerate(polys)
            if not (p["bbox"][2] < ib[0] or p["bbox"][0] > ib[2]
                    or p["bbox"][3] < ib[1] or p["bbox"][1] > ib[3])]


# records[poly_idx] = list of per-scene dicts
records = {i: [] for i in range(len(polys))}
item_meta = []          # per processed item: scene list entry
ndsi_jobs = {}          # item_pos -> {window info, [(poly_idx, record_ref, clear_flat_idx)]}
transformers = {}

ckpt = OUT / "checkpoint_pass1.jsonl"
done_items = set()
if ckpt.exists():
    for line in ckpt.read_text().splitlines():
        if line.strip():
            d = json.loads(line)
            done_items.add(d["item_pos"])
            item_meta.append(d["meta"])
            for r in d["records"]:
                rec = {k: v for k, v in r.items() if k != "clear_idx"}
                records[r["poly"]].append(rec)
                if r.get("clear_idx") is not None:
                    ndsi_jobs.setdefault(d["item_pos"], {"jobs": []})["jobs"].append(
                        (r["poly"], rec, np.array(r["clear_idx"], dtype=np.int64)))
    print(f"resumed: {len(done_items)} items from checkpoint", flush=True)

ck = ckpt.open("a")

for pos, it in enumerate(items):
    if pos in done_items:
        continue
    cand = candidates_for(it)
    if not cand:
        item_meta.append({"date": it.datetime.date().isoformat(), "scene": it.id,
                            "tile": it.properties.get("s2:mgrs_tile"),
                            "status": "skipped-no-midsize-polygons"})
        continue
    date = it.datetime.date().isoformat()
    meta = {"date": date, "scene": it.id, "tile": it.properties.get("s2:mgrs_tile"),
            "status": "processed"}
    try:
        signed = planetary_computer.sign(it)
        href = signed.assets["SCL"].href
        ub = [min(polys[i]["bbox"][0] for i in cand), min(polys[i]["bbox"][1] for i in cand),
              max(polys[i]["bbox"][2] for i in cand), max(polys[i]["bbox"][3] for i in cand)]
        ib = it.bbox
        ub = [max(ub[0], ib[0]), max(ub[1], ib[1]), min(ub[2], ib[2]), min(ub[3], ib[3])]

        def go_scl(href=href, ub=ub):
            with rasterio.open(href) as ds:
                b = transform_bounds("EPSG:4326", ds.crs, *ub)
                win = from_bounds(*b, transform=ds.transform).round_offsets().round_lengths()
                win = win.intersection(Window(0, 0, ds.width, ds.height))
                return (ds.read(1, window=win), ds.window_transform(win),
                        str(ds.crs))
        scl, wtr, crs = retry(go_scl, f"SCL {it.id}")
        shp = scl.shape
        if crs not in transformers:
            transformers[crs] = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        tr = transformers[crs]
        clear2d = ~np.isin(scl, CLOUD_SHADOW)
        new_records = []
        for i in cand:
            geom = shp_transform(tr.transform, polys[i]["geom"])
            mask = geometry_mask([mapping(geom)], out_shape=shp, transform=wtr,
                                 invert=True)
            total = int(mask.sum())
            if total == 0:
                continue
            sc = scl[mask]
            clear = ~np.isin(sc, CLOUD_SHADOW)
            nclear = int(clear.sum())
            rec = {"poly": i, "date": date, "scene": it.id,
                   "tile": it.properties.get("s2:mgrs_tile"),
                   "total_pixel_count": total,
                   "clear_pixel_count": nclear,
                   "cloud_shadow_pct": round(100 * float((~clear).mean()), 1),
                   "clear_pct": round(100 * float(clear.mean()), 1),
                   "water_pct_of_clear": (round(100 * float((sc[clear] == 6).mean()), 1)
                                          if nclear else None),
                   "snow_ice_pct_of_clear": (round(100 * float((sc[clear] == 11).mean()), 1)
                                             if nclear else None),
                   "ndsi_median_clear": None}
            usable = nclear >= MIN_CLEAR_PX and (nclear / total) >= MIN_CLEAR_FRAC
            rec["usable"] = bool(usable)
            records[i].append(rec)
            out_rec = dict(rec)
            if usable:
                flat_idx = np.flatnonzero((mask & clear2d).ravel())
                out_rec["clear_idx"] = flat_idx.tolist()
                ndsi_jobs.setdefault(pos, {"jobs": [], "ub": ub, "shape": shp})
                ndsi_jobs[pos]["jobs"].append((i, rec, flat_idx))
                ndsi_jobs[pos]["ub"] = ub
                ndsi_jobs[pos]["shape"] = shp
            new_records.append(out_rec)
        item_meta.append(meta)
        ck.write(json.dumps({"item_pos": pos, "meta": meta,
                             "records": new_records}) + "\n")
        ck.flush()
        print(f"[{pos+1}/{len(items)}] {date} {it.id[-20:]} cand={len(cand)} "
              f"recs={len(new_records)}", flush=True)
    except Exception as e:
        meta["status"] = f"failed: {type(e).__name__}: {e}"
        item_meta.append(meta)
        ck.write(json.dumps({"item_pos": pos, "meta": meta, "records": []}) + "\n")
        ck.flush()
        print(f"[{pos+1}/{len(items)}] {date} {it.id} FAILED {type(e).__name__}: {e}",
              flush=True)
ck.close()

# ---------- pass 2: NDSI for each polygon's BEST usable scene only ----------
# (Full union-window NDSI for every usable polygon-scene proved far too slow:
#  ~1.5 min/item x 211 items. NDSI is auxiliary - the prototype found it
#  unstable over dark water and rested the verdict on SCL - so it is computed
#  only for the scene each polygon's classification rests on, using a small
#  per-polygon window read of SCL + B03 + B11.)
items_by_id = {it.id: it for it in items}
best_map = {}
for i in range(len(polys)):
    usable = [r for r in records[i] if r["usable"]]
    if usable:
        best_map[i] = sorted(usable, key=lambda r: (r["date"], r["clear_pixel_count"]))[-1]
print(f"NDSI pass: best scenes for {len(best_map)} polygons", flush=True)
ndsi_done = 0
for i, rec in best_map.items():
    if rec.get("ndsi_median_clear") is not None:
        ndsi_done += 1
        continue
    it = items_by_id[rec["scene"]]
    p = polys[i]
    ub = [max(p["bbox"][0], it.bbox[0]), max(p["bbox"][1], it.bbox[1]),
          min(p["bbox"][2], it.bbox[2]), min(p["bbox"][3], it.bbox[3])]
    try:
        def read_win(asset, it=it, ub=ub, out_shape=None):
            h = planetary_computer.sign(it).assets[asset].href

            def go(h=h):
                with rasterio.open(h) as ds:
                    b = transform_bounds("EPSG:4326", ds.crs, *ub)
                    win = from_bounds(*b, transform=ds.transform).round_offsets().round_lengths()
                    win = win.intersection(Window(0, 0, ds.width, ds.height))
                    arr = ds.read(1, window=win, out_shape=out_shape) if out_shape \
                        else ds.read(1, window=win)
                    return arr, ds.window_transform(win), str(ds.crs)
            return retry(go, asset)
        scl2, wtr2, crs2 = read_win("SCL")
        shp2 = scl2.shape
        if crs2 not in transformers:
            transformers[crs2] = Transformer.from_crs("EPSG:4326", crs2, always_xy=True)
        geom = shp_transform(transformers[crs2].transform, p["geom"])
        mask = geometry_mask([mapping(geom)], out_shape=shp2, transform=wtr2,
                             invert=True)
        clear2d = ~np.isin(scl2, CLOUD_SHADOW)
        sel = mask & clear2d
        if sel.sum() == 0:
            continue
        g, _, _ = read_win("B03", out_shape=shp2)
        s11, _, _ = read_win("B11", out_shape=shp2)
        g = g * 0.0001 - 0.1
        s11 = s11 * 0.0001 - 0.1
        with np.errstate(invalid="ignore", divide="ignore"):
            nd = (g - s11) / (g + s11)
        vals = nd[sel]
        vals = vals[np.isfinite(vals)]
        rec["ndsi_median_clear"] = (round(float(np.median(vals)), 3)
                                     if vals.size else None)
        ndsi_done += 1
        if ndsi_done % 25 == 0:
            print(f"NDSI best-scene: {ndsi_done}/{len(best_map)}", flush=True)
    except Exception as e:
        print(f"NDSI FAILED {p['id']}: {type(e).__name__}: {e}", flush=True)
print(f"NDSI pass done: {ndsi_done} polygons with NDSI", flush=True)

# ---------- classification ----------
rows = []
for i, p in enumerate(polys):
    recs = sorted(records[i], key=lambda r: (r["date"], r["clear_pixel_count"]))
    usable = [r for r in recs if r["usable"]]
    if usable:
        best = usable[-1]  # latest date; tie -> most clear px (sort key)
        si, wa = best["snow_ice_pct_of_clear"], best["water_pct_of_clear"]
        if si >= 50:
            status, basis = "frozen-like", "snow/ice >= 50% of clear in latest usable scene"
        elif wa >= 50:
            status, basis = "open-like", "water >= 50% of clear in latest usable scene"
        elif si > wa:
            status, basis = "frozen-like", "WEAK plurality (neither class >= 50%) in latest usable scene"
        else:
            status, basis = "open-like", "WEAK plurality (neither class >= 50%) in latest usable scene"
    else:
        best, status, basis = None, "no-usable-scene", "no scene met minimum-evidence rule"
    rows.append({
        "id": p["id"], "name": p["name"], "subtype": p["subtype"], "class": p["class"],
        "area_km2": p["area_km2"], "area_m2": p["area_m2"],
        "approx_width_m": p["approx_width_m"],
        "optical_status": status, "classification_basis": basis,
        "best_scene_date": best["date"] if best else None,
        "best_scene_id": best["scene"] if best else None,
        "best_scene_clear_pct": best["clear_pct"] if best else None,
        "best_scene_cloud_shadow_pct": best["cloud_shadow_pct"] if best else None,
        "best_scene_water_pct_of_clear": best["water_pct_of_clear"] if best else None,
        "best_scene_snow_ice_pct_of_clear": best["snow_ice_pct_of_clear"] if best else None,
        "best_scene_ndsi_median_clear": best["ndsi_median_clear"] if best else None,
        "best_scene_clear_pixel_count": best["clear_pixel_count"] if best else None,
        "best_scene_total_pixel_count": best["total_pixel_count"] if best else None,
        "n_scenes_total": len(recs), "n_scenes_usable": len(usable),
        "series": [{k: v for k, v in r.items() if k != "poly"} for r in recs],
    })

# ---------- outputs ----------
csv_fields = ["id", "name", "subtype", "class", "area_km2", "area_m2", "approx_width_m",
              "optical_status", "best_scene_date", "best_scene_id", "best_scene_clear_pct",
              "best_scene_cloud_shadow_pct", "best_scene_water_pct_of_clear",
              "best_scene_snow_ice_pct_of_clear", "best_scene_ndsi_median_clear",
              "best_scene_clear_pixel_count", "best_scene_total_pixel_count",
              "n_scenes_total", "n_scenes_usable", "classification_basis"]
with (OUT / "results_midsize_optical.csv").open("w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=csv_fields)
    w.writeheader()
    for r in rows:
        w.writerow({k: r[k] for k in csv_fields})
(OUT / "results_midsize_optical.json").write_text(json.dumps(
    {"polygons": [{k: v for k, v in r.items()} for r in rows]}, indent=1))

from collections import Counter
status_counts = Counter(r["optical_status"] for r in rows)
total_obs = sum(r["n_scenes_total"] for r in rows)
usable_obs = sum(r["n_scenes_usable"] for r in rows)
frozen = [r for r in rows if r["optical_status"] == "frozen-like"]
summary = {
    "selection": "Overture base/water polygons, 100 km circle around Helena, "
                 "area in [0.01, 0.1) km2, from all_water_100km/water_100km.geojson",
    "n_polygons": len(rows),
    "window": "2026-10-01 to 2026-12-07",
    "minimum_evidence_rule": f"usable scene: clear_pixel_count >= {MIN_CLEAR_PX} "
                             f"and clear fraction >= {int(MIN_CLEAR_FRAC*100)}% of polygon pixels",
    "status_counts": dict(status_counts),
    "n_with_usable_scene": len(rows) - status_counts.get("no-usable-scene", 0),
    "n_no_usable_scene": status_counts.get("no-usable-scene", 0),
    "polygon_scene_observations": total_obs,
    "usable_polygon_scene_observations": usable_obs,
    "usable_rate_pct_of_observations": round(100 * usable_obs / total_obs, 1) if total_obs else None,
    "frozen_like": [{"id": r["id"], "name": r["name"], "subtype": r["subtype"],
                     "area_km2": r["area_km2"], "approx_width_m": r["approx_width_m"],
                     "best_scene_date": r["best_scene_date"],
                     "best_scene_id": r["best_scene_id"],
                     "clear_pct": r["best_scene_clear_pct"],
                     "water_pct_of_clear": r["best_scene_water_pct_of_clear"],
                     "snow_ice_pct_of_clear": r["best_scene_snow_ice_pct_of_clear"],
                     "clear_pixel_count": r["best_scene_clear_pixel_count"],
                     "classification_basis": r["classification_basis"]} for r in frozen],
    "scenes_considered": sorted(item_meta, key=lambda m: (m["date"], m["scene"])),
    "n_stac_items_in_window": len(items),
    "n_items_processed": sum(1 for m in item_meta if m["status"] == "processed"),
    "n_items_skipped_no_polygons": sum(1 for m in item_meta
                                       if m["status"] == "skipped-no-midsize-polygons"),
    "n_items_failed": sum(1 for m in item_meta if m["status"].startswith("failed")),
}
(OUT / "summary_midsize_optical.json").write_text(json.dumps(summary, indent=1))
print(json.dumps({k: summary[k] for k in
                  ["n_polygons", "status_counts", "n_no_usable_scene",
                   "usable_rate_pct_of_observations", "n_items_processed",
                   "n_items_skipped_no_polygons", "n_items_failed"]}, indent=1))
print("DONE")
