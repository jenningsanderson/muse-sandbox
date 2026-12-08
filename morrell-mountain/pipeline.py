"""Sentinel-2 snow pipeline for Morrell Mountain, Swan Range, Montana.

Incremental: searches Planetary Computer STAC for all Sentinel-2 L2A scenes
over the AOI from 2026-11-01 to today and processes EVERY acquisition (all
satellites — 2A/2B/2C — and both relative orbits), computing NDSI snow cover,
snowline, and true-colour + SWIR panel arrays per scene. Per-day products
(state.json, grids/<day>.npz, small_multiples.png) are derived from the best
scene of each day (most visible AOI), as before. Safe to re-run: scenes
already in scenes.json are skipped.

Usage: ./venv/bin/python pipeline.py
Prints one line per newly processed scene, then a summary.
"""
import os
os.environ.setdefault("GDAL_HTTP_UNSAFESSL", "YES")  # sandbox egress proxy MITM cert

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.transform import rowcol
from rasterio.warp import Resampling, reproject, transform as warp_transform, transform_bounds
from rasterio.windows import from_bounds

HERE = Path(__file__).parent
BBOX = [-113.49, 47.125, -113.22, 47.285]          # AOI lon/lat — centered on Morrell Mtn summit 47.20494, -113.35563
BASIN = [-113.415, 47.165, -113.295, 47.245]         # Morrell summit core sub-box (high-elevation area around summit)
START = date(2026, 11, 1)
STATE_F = HERE / "state.json"
SCENES_F = HERE / "scene_stats.json"
GRIDS = HERE / "grids"
SCENE_GRIDS = HERE / "scene_grids"
GRIDS.mkdir(exist_ok=True)
SCENE_GRIDS.mkdir(exist_ok=True)

SAT_NAME = {"S2A": "Sentinel-2A", "S2B": "Sentinel-2B", "S2C": "Sentinel-2C"}

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")


def refl(dn):
    return dn.astype(np.float32) * 0.0001 - 0.1


def _retry(fn, what):
    """Retry a flaky HTTPS raster read a few times before giving up."""
    import time
    last = None
    for attempt, wait in enumerate((0, 3, 8, 20)):
        if wait:
            time.sleep(wait)
        try:
            return fn()
        except Exception as e:  # RasterioIOError / CURL drops through the proxy
            last = e
            print(f"  retry {attempt + 1} for {what}: {type(e).__name__}")
    raise last


def scl_window(item, bbox=BBOX):
    """Return (scl array, window transform, crs) for the AOI."""
    href = planetary_computer.sign(item).assets["SCL"].href

    def go():
        with rasterio.open(href) as ds:
            b = transform_bounds("EPSG:4326", ds.crs, *bbox)
            win = from_bounds(*b, transform=ds.transform)
            arr = ds.read(1, window=win)
            return arr, ds.window_transform(win), ds.crs
    return _retry(go, f"SCL {item.id[:30]}")


def band_window(item, asset, shape):
    href = planetary_computer.sign(item).assets[asset].href

    def go():
        with rasterio.open(href) as ds:
            b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
            win = from_bounds(*b, transform=ds.transform)
            return ds.read(1, window=win, out_shape=shape)
    return _retry(go, f"{asset} {item.id[:30]}")


def visible_fraction(scl):
    return float((~np.isin(scl, [0, 3, 8, 9, 10])).mean())


def get_dem(wtr, crs, shape):
    cache = HERE / "dem_cache.npz"
    if cache.exists():
        z = np.load(cache)
        if z["dem"].shape == shape:
            return z["dem"]
    item = next(catalog.search(collections=["cop-dem-glo-30"], bbox=BBOX).items())
    href = planetary_computer.sign(item).assets["data"].href
    dem = np.full(shape, np.nan, dtype=np.float32)

    def go():
        with rasterio.open(href) as ds:
            reproject(source=rasterio.band(ds, 1), destination=dem,
                      src_transform=ds.transform, src_crs=ds.crs,
                      dst_transform=wtr, dst_crs=crs, resampling=Resampling.bilinear)
    _retry(go, "DEM")
    np.savez(cache, dem=dem)
    return dem


def snowline_m(dem, valid_land, snow):
    bands = []
    for lo in range(1000, 2600, 100):
        m = valid_land & (dem >= lo) & (dem < lo + 100)
        if m.sum() > 200:
            bands.append((lo + 50, 100 * float((snow & m).sum() / m.sum())))
    for (e0, p0), (e1, p1) in zip(bands, bands[1:]):
        if p0 < 50 <= p1:
            return round(e0 + (50 - p0) / (p1 - p0) * 100)
    return None


def basin_slice(wtr, crs, shape):
    xs, ys = warp_transform("EPSG:4326", crs, [BASIN[0], BASIN[2]], [BASIN[3], BASIN[1]])
    r0, c0 = rowcol(wtr, xs[0], ys[0])
    r1, c1 = rowcol(wtr, xs[1], ys[1])
    return (slice(max(min(r0, r1), 0), min(max(r0, r1), shape[0])),
            slice(max(min(c0, c1), 0), min(max(c0, c1), shape[1])))


def scene_key_parts(item):
    parts = item.id.split("_")
    sat = parts[0]
    orbit = next(p for p in parts if p.startswith("R") and len(p) == 4)
    return sat, orbit


def stretch(x, hi):
    return (np.clip(x / hi, 0, 1) ** 0.85 * 255).astype(np.uint8)


def process_scene(item):
    """Full per-scene processing: stats + full-res masks + half-res panels."""
    sat, orbit = scene_key_parts(item)
    day = item.datetime.date().isoformat()
    scl, wtr, crs = scl_window(item)
    shape = scl.shape
    vf = visible_fraction(scl)
    g = refl(band_window(item, "B03", shape))
    n = refl(band_window(item, "B08", shape))
    s = refl(band_window(item, "B11", shape))
    with np.errstate(invalid="ignore", divide="ignore"):
        ndsi = (g - s) / (g + s)
    obscured = np.isin(scl, [0, 3, 8, 9, 10])
    water = scl == 6
    valid_land = ~obscured & ~water
    snow = valid_land & (ndsi >= 0.4) & (n > 0.11)
    dem = get_dem(wtr, crs, shape)
    px_km2 = abs(wtr.a * wtr.e) / 1e6
    bs = basin_slice(wtr, crs, shape)

    def pct(mask_num, mask_den):
        d = int(mask_den.sum())
        return round(100 * int(mask_num.sum()) / d, 1) if d else None

    stats = {
        "date": day,
        "time_utc": item.datetime.strftime("%H:%M"),
        "scene": item.id,
        "satellite": SAT_NAME.get(sat, sat),
        "sat_code": sat,
        "orbit": orbit,
        "visible_pct": round(100 * vf, 1),
        "aoi_snow_pct": pct(snow, valid_land),
        "aoi_snow_km2": round(int(snow.sum()) * px_km2, 1),
        "basin_snow_pct": pct(snow[bs], valid_land[bs]),
        "basin_visible_pct": round(100 * float((~obscured[bs]).mean()), 1),
        "snowline_m": snowline_m(dem, valid_land, snow),
    }
    # Imagery panels (true colour + SWIR composite), half resolution.
    r = refl(band_window(item, "B04", shape))
    b = refl(band_window(item, "B02", shape))
    b8a = refl(band_window(item, "B8A", shape))
    b12 = refl(band_window(item, "B12", shape))
    tc = np.dstack([stretch(r, 0.35), stretch(g, 0.35), stretch(b, 0.35)])[::2, ::2]
    swir = np.dstack([stretch(b12, 0.30), stretch(b8a, 0.35), stretch(r, 0.35)])[::2, ::2]
    return stats, {"snow": snow, "obscured": obscured, "water": water}, {"tc": tc, "swir": swir}


def derive_daily(scenes):
    """Best scene per day -> state.json dict + grids/<day>.npz (full-res masks)."""
    by_day = {}
    for key, st in scenes.items():
        cur = by_day.get(st["date"])
        if cur is None or st["visible_pct"] > cur[1]["visible_pct"]:
            by_day[st["date"]] = (key, st)
    dates = {}
    for day, (key, st) in sorted(by_day.items()):
        dates[day] = {k: st[k] for k in ("date", "scene", "visible_pct", "aoi_snow_pct",
                                         "aoi_snow_km2", "basin_snow_pct",
                                         "basin_visible_pct", "snowline_m")}
        z = np.load(SCENE_GRIDS / f"{key}.npz")
        np.savez_compressed(GRIDS / f"{day}.npz", snow=z["snow"],
                            obscured=z["obscured"], water=z["water"])
    return {"dates": dates}


def render(state):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    days = sorted(state["dates"])
    if not days:
        return
    ncol = 6
    nrow = (len(days) + ncol - 1) // ncol
    fig = plt.figure(figsize=(16, nrow * 2.9 + 2.6))
    gs = fig.add_gridspec(nrow + 1, ncol, height_ratios=[1] * nrow + [0.55], hspace=0.42, wspace=0.08)
    for i, d in enumerate(days):
        ax = fig.add_subplot(gs[i // ncol, i % ncol])
        z = np.load(GRIDS / f"{d}.npz")
        img = np.zeros((*z["snow"].shape, 3), dtype=np.float32)
        img[:] = (0.23, 0.26, 0.20)
        img[z["water"]] = (0.13, 0.33, 0.62)
        img[z["snow"]] = (0.93, 0.97, 1.00)
        img[z["obscured"]] = (0.52, 0.52, 0.52)
        ax.imshow(img, interpolation="nearest")
        st = state["dates"][d]
        dt = date.fromisoformat(d).strftime("%b %d")
        snow_txt = f"{st['basin_snow_pct']}%" if st["basin_visible_pct"] >= 15 else "—"
        ax.set_title(f"{dt} · vis {st['visible_pct']:.0f}%\nsummit-area snow {snow_txt}",
                     fontsize=9)
        ax.set_xticks([]); ax.set_yticks([])
    for j in range(len(days), nrow * ncol):
        fig.add_subplot(gs[j // ncol, j % ncol]).axis("off")

    ax = fig.add_subplot(gs[nrow, :])
    xs = [date.fromisoformat(d) for d in days]
    vis = [state["dates"][d]["visible_pct"] for d in days]
    ax.bar(xs, vis, width=1.6, color="0.75", label="visible % of area")
    ax.set_ylim(0, 115); ax.set_ylabel("visible %", fontsize=9)
    ax2 = ax.twinx()
    bx = [date.fromisoformat(d) for d in days if state["dates"][d]["basin_visible_pct"] >= 15]
    by = [state["dates"][d]["basin_snow_pct"] for d in days if state["dates"][d]["basin_visible_pct"] >= 15]
    lx = [date.fromisoformat(d) for d in days if state["dates"][d]["snowline_m"] and state["dates"][d]["visible_pct"] >= 15]
    ly = [state["dates"][d]["snowline_m"] for d in days if state["dates"][d]["snowline_m"] and state["dates"][d]["visible_pct"] >= 15]
    ax2.plot(bx, by, "o-", color="#2266aa", ms=4, lw=1.4, label="summit-area snow % of visible land")
    ax2.set_ylim(0, 100)
    ax2.set_ylabel("summit-area snow %", fontsize=9, color="#2266aa")
    ax3 = ax.twinx()
    ax3.spines["right"].set_position(("outward", 48))
    ax3.plot(lx, ly, "s--", color="#cc7722", ms=4, lw=1.2, label="snowline (m)")
    ax3.set_ylim(1100, 2500)
    ax3.set_ylabel("snowline (m)", fontsize=9, color="#cc7722")
    ax3.tick_params(labelsize=8, colors="#cc7722")
    ax.set_title("Bars: how much of the area was visible · Blue: summit-area snow cover · Orange dashed: snowline elevation",
                 fontsize=10)
    ax.tick_params(labelsize=8); ax2.tick_params(labelsize=8)
    fig.suptitle("Morrell Mountain, Swan Range — snowpack build-up, Sentinel-2 NDSI (white = snow, grey = cloud)",
                 fontsize=14, fontweight="bold")
    fig.savefig(HERE / "small_multiples.png", dpi=130, bbox_inches="tight")
    plt.close(fig)


def main():
    scenes = json.loads(SCENES_F.read_text())["scenes"] if SCENES_F.exists() else {}
    today = date.today()
    search = catalog.search(collections=["sentinel-2-l2a"], bbox=BBOX,
                            datetime=f"{START.isoformat()}/{(today + timedelta(days=1)).isoformat()}",
                            max_items=300)
    items = sorted(search.items(), key=lambda i: i.datetime)
    items = [i for i in items if "_T12TUT_" in i.id]  # canonical tile; AOI also appears in overlapping T11TQN tile with same key
    new = []
    failed = []
    for it in items:
        sat, orbit = scene_key_parts(it)
        day = it.datetime.date().isoformat()
        key = f"{day}_{sat}_{orbit}"
        if key in scenes:
            continue
        try:
            stats, masks, panels = process_scene(it)
        except Exception as e:
            failed.append(key)
            print(f"FAILED {key}: {type(e).__name__}: {e}")
            continue
        np.savez_compressed(SCENE_GRIDS / f"{key}.npz", **masks, **panels)
        scenes[key] = stats
        SCENES_F.write_text(json.dumps({"scenes": scenes}, indent=1))
        new.append(stats)
        print(f"NEW {day} {stats['satellite']} {orbit} {stats['time_utc']}Z: "
              f"vis {stats['visible_pct']}% AOI snow {stats['aoi_snow_pct']}% "
              f"basin snow {stats['basin_snow_pct']}% snowline {stats['snowline_m']} m", flush=True)
    if failed:
        print(f"scenes failed this run (will retry next run): {failed}")
    state = derive_daily(scenes)
    STATE_F.write_text(json.dumps(state, indent=1))
    render(state)
    print(f"total scenes: {len(scenes)} over {len(state['dates'])} days; new this run: {len(new)}")
    print("figure: small_multiples.png")


if __name__ == "__main__":
    main()
