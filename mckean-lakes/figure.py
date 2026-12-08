"""Three-panel figure for the 2026-11-04 scene: true colour, SWIR composite, NDSI snow map."""
import numpy as np
import planetary_computer
import rasterio
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pystac_client import Client
from rasterio.windows import from_bounds
from rasterio.warp import transform_bounds, transform as warp_transform
from rasterio.transform import rowcol

BBOX = [-117.95, 49.74, -117.68, 49.90]
CID = "S2B_MSIL2A_20261104T185549_R113_T11UMR_20261104T205203"
LAKES = (-117.8190, 49.8166)

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
item = next(catalog.search(collections=["sentinel-2-l2a"], ids=[CID]).items())
signed = planetary_computer.sign(item)

def read(asset, shape):
    with rasterio.open(signed.assets[asset].href) as ds:
        b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
        win = from_bounds(*b, transform=ds.transform)
        arr = ds.read(1, window=win, out_shape=shape)
        wtr = ds.window_transform(win)
        crs = ds.crs
    return arr.astype(np.float32) * 0.0001 - 0.1, wtr, crs

with rasterio.open(signed.assets["SCL"].href) as ds:
    b = transform_bounds("EPSG:4326", ds.crs, *BBOX)
    win = from_bounds(*b, transform=ds.transform)
    shape = ds.read(1, window=win).shape
    grid_tr = ds.window_transform(win)  # native 20 m grid transform (for rowcol)

b02, wtr, crs = read("B02", shape)
b03, _, _ = read("B03", shape)
b04, _, _ = read("B04", shape)
b8a, _, _ = read("B8A", shape)
b12, _, _ = read("B12", shape)

g = np.load("grid_2026-11-04.npz")
snow, obscured, water = g["snow"], g["obscured"], g["water"]
assert snow.shape == shape, (snow.shape, shape)

def stretch(x, hi):
    return np.clip(x / hi, 0, 1)

tc = np.dstack([stretch(b04, 0.32), stretch(b03, 0.32), stretch(b02, 0.32)])
swir = np.dstack([stretch(b12, 0.30), stretch(b8a, 0.45), stretch(b04, 0.32)])

snowmap = np.zeros((*shape, 3), dtype=np.float32)
snowmap[:] = (0.23, 0.26, 0.20)                 # visible land, no snow
snowmap[water] = (0.13, 0.33, 0.62)             # water
snowmap[snow] = (0.93, 0.97, 1.00)              # snow
snowmap[obscured] = (0.52, 0.52, 0.52)          # cloud / shadow / nodata

xs, ys = warp_transform("EPSG:4326", crs, [LAKES[0]], [LAKES[1]])
lr, lc = rowcol(grid_tr, xs[0], ys[0])

fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.4))
for ax, img, title in [
    (axes[0], tc, "True colour  (B04 / B03 / B02)"),
    (axes[1], swir, "SWIR composite  (B12 / B8A / B04) — snow is cyan"),
    (axes[2], snowmap, "NDSI snow map  (white = snow, grey = cloud)"),
]:
    ax.imshow(img)
    ax.plot(lc, lr, marker="o", ms=9, mfc="none", mec="#ff5533", mew=2)
    ax.annotate("McKean Lakes", (lc, lr), xytext=(lc + 28, lr + 42),
                color="#ff5533", fontsize=10, fontweight="bold")
    ax.set_title(title, fontsize=11)
    ax.set_xticks([]); ax.set_yticks([])
fig.suptitle("McKean Lakes basin, Valhalla Provincial Park — Sentinel-2B, 4 Nov 2026 (20 m)",
             fontsize=13, fontweight="bold")
fig.tight_layout(rect=[0, 0, 1, 0.94])
fig.savefig("mckean_snow_2026-11-04.png", dpi=150)
print("saved mckean_snow_2026-11-04.png; lakes pixel:", lr, lc, "shape:", shape)
