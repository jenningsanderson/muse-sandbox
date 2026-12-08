"""NDSI snow analysis for two scenes over the McKean Lakes AOI + DEM snowline."""
import json
import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds, reproject, Resampling

BBOX = [-117.95, 49.74, -117.68, 49.90]
BASIN = [-117.87, 49.78, -117.77, 49.86]  # sub-box around the lakes
SCENES = {
    "2026-11-19": "S2C_MSIL2A_20261119T185701_R113_T11UMR_20261119T200804",
    "2026-11-04": "S2B_MSIL2A_20261104T185549_R113_T11UMR_20261104T205203",
}

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")

def get_item(cid):
    return next(catalog.search(collections=["sentinel-2-l2a"], ids=[cid]).items())

def read_window(item, asset, out_shape=None):
    href = planetary_computer.sign(item).assets[asset].href
    with rasterio.open(href) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
        win = from_bounds(*b, transform=ds.transform)
        arr = ds.read(1, window=win, out_shape=out_shape) if out_shape else ds.read(1, window=win)
        wtr = ds.window_transform(win)
        crs = ds.crs
    return arr, wtr, crs

def refl(dn):
    return dn.astype(np.float32) * 0.0001 - 0.1

# --- DEM first (defines nothing; reprojected per scene grid) ---
dem_search = catalog.search(collections=["cop-dem-glo-30"], bbox=BBOX)
dem_item = next(dem_search.items())
dem_href = planetary_computer.sign(dem_item).assets["data"].href
print("DEM item:", dem_item.id)

results = {}
grids = {}
for date, cid in SCENES.items():
    item = get_item(cid)
    scl, wtr, crs = read_window(item, "SCL")
    shape = scl.shape
    b03, _, _ = read_window(item, "B03", out_shape=shape)
    b08, _, _ = read_window(item, "B08", out_shape=shape)
    b11, _, _ = read_window(item, "B11", out_shape=shape)
    g, s, n = refl(b03), refl(b11), refl(b08)
    with np.errstate(invalid="ignore", divide="ignore"):
        ndsi = (g - s) / (g + s)
    obscured = np.isin(scl, [0, 3, 8, 9, 10])
    water = scl == 6
    valid_land = ~obscured & ~water
    snow = valid_land & (ndsi >= 0.4) & (n > 0.11)
    scl_snow = scl == 11

    dem = np.full(shape, np.nan, dtype=np.float32)
    with rasterio.open(dem_href) as ds:
        reproject(source=rasterio.band(ds, 1), destination=dem,
                  src_transform=ds.transform, src_crs=ds.crs,
                  dst_transform=wtr, dst_crs=crs, resampling=Resampling.bilinear)

    px_km2 = abs(wtr.a * wtr.e) / 1e6
    def stats(mask_land, mask_snow):
        land_px = int(mask_land.sum())
        snow_px = int(mask_snow.sum())
        return {
            "land_km2": round(land_px * px_km2, 1),
            "snow_km2": round(snow_px * px_km2, 1),
            "snow_pct_of_visible_land": round(100 * snow_px / land_px, 1) if land_px else None,
        }
    aoi = stats(valid_land, snow)
    aoi["visible_pct_of_aoi"] = round(100 * float((~obscured).mean()), 1)
    aoi["scl_snow_pct_of_visible_land"] = round(100 * float((scl_snow & valid_land).sum() / valid_land.sum()), 1)

    # basin subset via grid indices (convert lon/lat to grid CRS first)
    from rasterio.transform import rowcol
    from rasterio.warp import transform as warp_transform
    xs, ys = warp_transform("EPSG:4326", crs, [BASIN[0], BASIN[2]], [BASIN[3], BASIN[1]])
    r0, c0 = rowcol(wtr, xs[0], ys[0])  # top-left (min lon, max lat)
    r1, c1 = rowcol(wtr, xs[1], ys[1])
    r0, r1 = sorted([max(r0, 0), min(r1, shape[0])])
    c0, c1 = sorted([max(c0, 0), min(c1, shape[1])])
    basin = stats(valid_land[r0:r1, c0:c1], snow[r0:r1, c0:c1])
    basin["visible_pct"] = round(100 * float((~obscured[r0:r1, c0:c1]).mean()), 1)

    # snowline: snow fraction by 100 m elevation band over visible land
    bands = []
    for lo in range(1200, 2800, 100):
        m = valid_land & (dem >= lo) & (dem < lo + 100)
        if m.sum() > 200:
            bands.append({"elev_mid_m": lo + 50, "n_px": int(m.sum()),
                          "snow_pct": round(100 * float((snow & m).sum() / m.sum()), 1)})
    snowline = None
    for a, b in zip(bands, bands[1:]):
        if a["snow_pct"] < 50 <= b["snow_pct"]:
            f = (50 - a["snow_pct"]) / (b["snow_pct"] - a["snow_pct"])
            snowline = round(a["elev_mid_m"] + f * 100)
            break
    results[date] = {"scene": cid, "aoi": aoi, "basin": basin,
                     "snowline_m": snowline, "elev_bands": bands}
    grids[date] = {"snow": snow, "obscured": obscured, "water": water,
                   "scl": scl, "wtr": wtr, "crs": str(crs), "item": item}
    print(date, json.dumps(results[date], indent=1))

with open("results.json", "w") as f:
    json.dump(results, f, indent=1)
np.savez("grid_2026-11-04.npz",
         snow=grids["2026-11-04"]["snow"], obscured=grids["2026-11-04"]["obscured"],
         water=grids["2026-11-04"]["water"])
print("saved results.json and grid npz")
