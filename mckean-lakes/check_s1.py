"""Check Sentinel-1 RTC / GRD availability over the McKean Lakes AOI, Nov 2026."""
import os
os.environ.setdefault("GDAL_HTTP_UNSAFESSL", "YES")
from pystac_client import Client

BBOX = [-117.95, 49.74, -117.68, 49.90]
catalog = Client.open("https://planetarycomputer.microsoft.com/api/stac/v1")
for coll in ["sentinel-1-rtc", "sentinel-1-grd"]:
    try:
        s = catalog.search(collections=[coll], bbox=BBOX,
                           datetime="2026-10-25/2026-11-26", max_items=100)
        items = sorted(s.items(), key=lambda i: i.datetime)
        print(f"== {coll}: {len(items)} items")
        for it in items:
            p = it.properties
            print(" ", it.datetime.isoformat()[:16],
                  "| orbit:", p.get("sat:orbit_state"),
                  "| rel orbit:", p.get("sat:relative_orbit"),
                  "| platform:", p.get("platform"),
                  "| assets:", [k for k in it.assets if k.lower() in ("vv", "vh", "data") or "vv" in k.lower()])
    except Exception as e:
        print(f"== {coll}: ERROR {type(e).__name__}: {e}")
