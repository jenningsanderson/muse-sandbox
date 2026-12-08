"""Search Planetary Computer STAC for Sentinel-2 L2A scenes over McKean Lakes AOI."""
import json
from pystac_client import Client

# McKean Lakes: 49.8166 N, -117.8190 W (GeoNames). AOI ~19 x 18 km around the basin.
BBOX = [-117.95, 49.74, -117.68, 49.90]

catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
search = catalog.search(
    collections=["sentinel-2-l2a"],
    bbox=BBOX,
    datetime="2026-09-01/2026-11-25",
    max_items=60,
)
items = sorted(search.items(), key=lambda i: i.datetime, reverse=True)
out = []
for it in items:
    out.append({
        "id": it.id,
        "datetime": it.datetime.isoformat(),
        "cloud_cover_pct": round(it.properties.get("eo:cloud_cover", -1), 1),
        "tile": it.properties.get("s2:mgrs_tile"),
    })
print(json.dumps(out, indent=1))
with open("scenes.json", "w") as f:
    json.dump(out, f, indent=1)
print(f"total scenes: {len(out)}")
