"""For recent candidate scenes, compute cloud/obscured fraction over the AOI from the SCL band."""
import json
import numpy as np
import planetary_computer
import rasterio
from pystac_client import Client
from rasterio.windows import from_bounds, transform as win_transform
from rasterio.warp import transform_bounds

BBOX = [-117.95, 49.74, -117.68, 49.90]  # lon/lat
CANDIDATE_IDS = [
    "S2C_MSIL2A_20261122T190711_R013_T11UMR_20261122T202107",
    "S2C_MSIL2A_20261119T185701_R113_T11UMR_20261119T200804",
    "S2B_MSIL2A_20261117T190659_R013_T11UMR_20261117T223135",
    "S2A_MSIL2A_20261111T185821_R113_T11UMR_20261111T214802",
    "S2A_MSIL2A_20261104T190821_R013_T11UMR_20261104T220305",
    "S2B_MSIL2A_20261104T185549_R113_T11UMR_20261104T205203",
    "S2C_MSIL2A_20261102T190541_R013_T11UMR_20261102T202502",
    "S2C_MSIL2A_20261030T185521_R113_T11UMR_20261030T201305",
]

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
results = {}
for cid in CANDIDATE_IDS:
    search = catalog.search(collections=["sentinel-2-l2a"], ids=[cid])
    item = next(search.items())
    signed = planetary_computer.sign(item)
    href = signed.assets["SCL"].href
    with rasterio.open(href) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
        win = from_bounds(*b, transform=ds.transform)
        scl = ds.read(1, window=win)
    total = scl.size
    obscured = np.isin(scl, [3, 8, 9, 10]).sum() / total * 100
    nodata = (scl == 0).sum() / total * 100
    snow_scl = (scl == 11).sum() / total * 100
    water = (scl == 6).sum() / total * 100
    results[cid] = {
        "date": item.datetime.date().isoformat(),
        "tile_cloud_pct": round(item.properties.get("eo:cloud_cover", -1), 1),
        "aoi_obscured_pct": round(float(obscured), 1),
        "aoi_nodata_pct": round(float(nodata), 1),
        "aoi_scl_snow_pct": round(float(snow_scl), 1),
        "aoi_water_pct": round(float(water), 1),
    }
    print(cid[:26], results[cid])
with open("candidates.json", "w") as f:
    json.dump(results, f, indent=1)
