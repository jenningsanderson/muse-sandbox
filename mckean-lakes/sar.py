"""Sentinel-1 RTC wet-snow indicator for the McKean Lakes AOI.

Method (Nagler-style change detection): for each relative orbit track, build a
reference from that track's pre-November 2026 scenes (median VV gamma0, dB).
For each November+ scene, pixels whose backscatter dropped >= 2 dB vs the
same-track reference AND that the nearest optical (Sentinel-2 NDSI) map shows
as snow-covered are flagged 'likely wet snow'. Radar sees through cloud; the
optical constraint is what ties the drop to snow rather than soil/vegetation
change. Steep-terrain radar shadow/layover is not masked (no ls_map asset in
this catalog) - treat the layer as an indicator, not a measurement.

Incremental: dates in sar_state.json are skipped. Run after pipeline.py.
Usage: ./venv/bin/python sar.py [--force]
"""
import os
os.environ.setdefault("GDAL_HTTP_UNSAFESSL", "YES")

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.warp import Resampling, reproject, transform_bounds
from rasterio.windows import from_bounds

from pipeline import BBOX, basin_slice  # shared AOI definitions

HERE = Path(__file__).parent
GRIDS = HERE / "sar_grids"
GRIDS.mkdir(exist_ok=True)
STATE_F = HERE / "sar_state.json"
OPT_GRIDS = HERE / "grids"
REF_CUTOFF = "2026-11-01"
WET_DB = -2.0
REF_SCENE = "S2B_MSIL2A_20261104T185549_R113_T11UMR_20261104T205203"  # defines canonical grid

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")


def canonical_grid():
    cache = HERE / "grid.json"
    if cache.exists():
        g = json.loads(cache.read_text())
        from rasterio.transform import Affine
        return Affine(*g["affine"]), g["crs"], tuple(g["shape"])
    item = next(catalog.search(collections=["sentinel-2-l2a"], ids=[REF_SCENE]).items())
    href = planetary_computer.sign(item).assets["SCL"].href
    with rasterio.open(href) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
        win = from_bounds(*b, transform=ds.transform)
        arr = ds.read(1, window=win)
        wtr, crs = ds.window_transform(win), str(ds.crs)
    cache.write_text(json.dumps({"affine": list(wtr)[:6], "crs": crs, "shape": list(arr.shape)}))
    return wtr, crs, arr.shape


def read_vv_db(item, wtr, crs, shape):
    """Reproject a scene's VV band onto the canonical grid; return dB array (NaN = no data)."""
    href = planetary_computer.sign(item).assets["vv"].href
    with rasterio.open(href) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
        win = from_bounds(*b, transform=ds.transform)
        src = ds.read(1, window=win).astype(np.float32)
        strans = ds.window_transform(win)
        scrs = ds.crs
    dst = np.full(shape, np.nan, dtype=np.float32)
    reproject(source=src, destination=dst, src_transform=strans, src_crs=scrs,
              dst_transform=wtr, dst_crs=crs, resampling=Resampling.bilinear,
              src_nodata=-32768.0, dst_nodata=np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        db = np.where(dst > 0, 10 * np.log10(dst), np.nan)
    return db


def optical_snow_before(day):
    """Snow grid from the latest *usable* optical date <= day.

    Usable = basin at least 15% visible (per state.json); a fully clouded
    optical day confirms almost no snow pixels and would starve the mask.
    Fallback: earliest usable date after, else any date.
    """
    days = sorted(p.stem for p in OPT_GRIDS.glob("*.npz"))
    if not days:
        return None, None
    try:
        ostate = json.loads((HERE / "state.json").read_text())["dates"]
        usable = [d for d in days if ostate.get(d, {}).get("basin_visible_pct", 0) >= 15]
    except Exception:
        usable = days
    pool = usable or days
    prior = [d for d in pool if d <= day]
    pick = prior[-1] if prior else pool[0]
    z = np.load(OPT_GRIDS / f"{pick}.npz")
    return z["snow"], pick


def main():
    force = "--force" in sys.argv
    state = json.loads(STATE_F.read_text()) if STATE_F.exists() else {"dates": {}}
    wtr, crs, shape = canonical_grid()
    bs = basin_slice(wtr, crs, shape)

    today = date.today()
    items = list(catalog.search(collections=["sentinel-1-rtc"], bbox=BBOX,
                                datetime=f"2026-09-15/{(today + timedelta(days=1)).isoformat()}",
                                max_items=100).items())
    # group by (date, track); multiple items = slices of one pass -> nanmean mosaic
    groups = {}
    for it in items:
        key = (it.datetime.date().isoformat(), str(it.properties.get("sat:relative_orbit")))
        groups.setdefault(key, []).append(it)
    grids = {}
    for (day, track), its in sorted(groups.items()):
        stack = [read_vv_db(it, wtr, crs, shape) for it in its]
        grids[(day, track)] = np.nanmean(np.stack(stack), axis=0) if len(stack) > 1 else stack[0]

    # per-track references from pre-November scenes
    refs = {}
    for track in {t for (_, t) in grids}:
        pre = [g for (d, t), g in grids.items() if t == track and d < REF_CUTOFF]
        if pre:
            refs[track] = np.nanmedian(np.stack(pre), axis=0)

    for (day, track), db in sorted(grids.items()):
        if day < REF_CUTOFF or (day in state["dates"] and not force):
            continue
        observed = np.isfinite(db)
        entry = {"date": day, "kind": "radar", "track": track,
                 "coverage_pct": round(100 * float(observed.mean()), 1),
                 "basin_wet_pct": None, "snow_ref_date": None, "note": None}
        if track not in refs:
            entry["note"] = "no same-track autumn reference yet - anomaly not computed"
            np.savez_compressed(GRIDS / f"{day}.npz", wet=np.zeros(shape, bool),
                                observed=observed, snow=np.zeros(shape, bool))
        else:
            snow, snow_day = optical_snow_before(day)
            ratio = db - refs[track]
            wet = observed & snow & np.isfinite(ratio) & (ratio <= WET_DB)
            entry["snow_ref_date"] = snow_day
            den = (observed & snow)[bs]
            entry["basin_wet_pct"] = (round(100 * float(wet[bs].sum() / den.sum()), 1)
                                      if den.sum() > 50 else None)
            entry["aoi_wet_pct"] = round(100 * float(wet.sum() / max((observed & snow).sum(), 1)), 1)
            np.savez_compressed(GRIDS / f"{day}.npz", wet=wet, observed=observed, snow=snow)
        state["dates"][day] = entry
        print(f"SAR {day} (track {track}): coverage {entry['coverage_pct']}% "
              f"basin wet {entry['basin_wet_pct']}% ref-optical {entry['snow_ref_date']}"
              + (f" [{entry['note']}]" if entry["note"] else ""))

    # GRD passes whose RTC is not yet published
    grd = list(catalog.search(collections=["sentinel-1-grd"], bbox=BBOX,
                              datetime=f"2026-11-01/{(today + timedelta(days=1)).isoformat()}",
                              max_items=100).items())
    grd_days = sorted({it.datetime.date().isoformat() for it in grd})
    pending = [d for d in grd_days if d not in state["dates"]]
    if pending:
        print("GRD passes awaiting RTC publication:", ", ".join(pending))
    STATE_F.write_text(json.dumps(state, indent=1))
    print(f"sar dates total: {len(state['dates'])}")


if __name__ == "__main__":
    main()
