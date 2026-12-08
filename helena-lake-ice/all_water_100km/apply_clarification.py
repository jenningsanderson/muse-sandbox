"""Clarification pass (Jennings, 2026-12-07):
- count excluded non-polygon features (lines/points) in the window, by type+subtype,
  including how many of them intersect the 100 km circle;
- add length_km + approx_width_m to CSV and GeoJSON properties;
- add a prominent flowing-polygon section to summary.json.
"""
import csv, json
from collections import Counter
from pathlib import Path

import duckdb
from pyproj import Proj, Transformer
from shapely import wkb
from shapely.geometry import Point
from shapely.ops import transform as shp_transform

HERE = Path(__file__).parent
PART = HERE.parent / "cache" / "water-part-00005.parquet"
CENTRE_LON, CENTRE_LAT = -112.0207, 46.59805
WIN = (-113.33, 45.70, -110.71, 47.50)
aeqd = Proj(f"+proj=aeqd +lat_0={CENTRE_LAT} +lon_0={CENTRE_LON} +datum=WGS84 +units=m")
to_aeqd = Transformer.from_crs("EPSG:4326", aeqd.srs, always_xy=True)
circle = Point(0, 0).buffer(100_000, resolution=256)

# ---- 1. excluded non-polygon features ----
con = duckdb.connect()
rows = con.execute(f"""
    SELECT subtype, class, geometry FROM read_parquet('{PART}')
    WHERE bbox.xmax >= {WIN[0]} AND bbox.xmin <= {WIN[2]}
      AND bbox.ymax >= {WIN[1]} AND bbox.ymin <= {WIN[3]}
""").fetchall()
win_by_type, win_by_type_subtype = Counter(), Counter()
circ_by_type, circ_by_type_subtype = Counter(), Counter()
poly_win = 0
for subtype, cls, geom_wkb in rows:
    geom = wkb.loads(geom_wkb)
    t = geom.geom_type
    if t in ("Polygon", "MultiPolygon"):
        poly_win += 1
        continue
    win_by_type[t] += 1
    win_by_type_subtype[f"{t}|{subtype or ''}"] += 1
    try:
        g_aeqd = shp_transform(to_aeqd.transform, geom)
        hit = g_aeqd.intersects(circle)
    except Exception:
        hit = False
    if hit:
        circ_by_type[t] += 1
        circ_by_type_subtype[f"{t}|{subtype or ''}"] += 1
excluded = {
    "note": "Non-polygon features cannot have a polygon area >100 m2, so they are excluded from the list by definition. Most creeks/streams in the base theme are mapped as LineStrings.",
    "in_bbox_prune_window": {
        "total_non_polygon": int(sum(win_by_type.values())),
        "by_geometry_type": dict(win_by_type),
        "by_type_and_subtype": dict(win_by_type_subtype),
        "polygon_features_in_window_for_comparison": poly_win,
    },
    "intersecting_100km_circle": {
        "total_non_polygon": int(sum(circ_by_type.values())),
        "by_geometry_type": dict(circ_by_type),
        "by_type_and_subtype": dict(circ_by_type_subtype),
    },
}
print(json.dumps(excluded, indent=1), flush=True)

# ---- 2. length / width per feature ----
gj = json.loads((HERE / "water_100km.geojson").read_text())
from shapely.geometry import shape
to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32612", always_xy=True)
for f in gj["features"]:
    geom = shape(f["geometry"])
    geom_utm = shp_transform(to_utm.transform, geom)
    mrr = geom_utm.minimum_rotated_rectangle
    coords = list(mrr.exterior.coords)
    edges = []
    for a, b in zip(coords, coords[1:]):
        edges.append(((a[0]-b[0])**2 + (a[1]-b[1])**2) ** 0.5)
    length_m = max(edges) if edges else 0.0
    area = f["properties"]["area_m2"]
    width_m = area / length_m if length_m > 0 else 0.0
    f["properties"]["length_km"] = round(length_m / 1000.0, 3)
    f["properties"]["approx_width_m"] = round(width_m, 1)
(HERE / "water_100km.geojson").write_text(json.dumps(gj))

fields = ["id","name","subtype","class","area_m2","area_km2","length_km","approx_width_m",
          "bbox_xmin","bbox_ymin","bbox_xmax","bbox_ymax","centroid_lon","centroid_lat",
          "distance_km_from_helena","is_named"]
props = [f["properties"] for f in gj["features"]]
with open(HERE / "water_100km.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=fields)
    w.writeheader()
    for p in props:
        w.writerow({k: p.get(k, "") for k in fields})
print(f"csv+geojson updated with length_km/approx_width_m for {len(props)} rows", flush=True)

# ---- 3. summary: flowing polygons section + excluded lines ----
summary = json.loads((HERE / "summary.json").read_text())
FLOWING = {"river", "stream", "canal"}
flowing = sorted([p for p in props if p["subtype"] in FLOWING], key=lambda p: -p["area_m2"])
summary["flowing_water_polygons"] = {
    "definition": "POLYGON/MultiPolygon features (not lines) with subtype in {river, stream, canal}, area >100 m2, polygon intersecting the 100 km circle. These are creek/river reaches mapped as polygons - potentially skateable water, surfaced prominently per Jennings.",
    "subtypes_defined_as_flowing": sorted(FLOWING),
    "observed_flowing_subtypes_among_polygons": sorted({p["subtype"] for p in flowing}),
    "count": len(flowing),
    "total_area_km2": round(sum(p["area_km2"] for p in flowing), 3),
    "largest_20": [{"name": p["name"], "id": p["id"], "subtype": p["subtype"], "class": p["class"],
                    "area_km2": p["area_km2"], "area_m2": p["area_m2"],
                    "length_km": p["length_km"], "approx_width_m": p["approx_width_m"],
                    "distance_km_from_helena": p["distance_km_from_helena"]} for p in flowing[:20]],
}
summary["excluded_non_polygon_features"] = excluded
summary["width_approximation"] = "approx_width_m = area_m2 / length_m, where length_m is the longest edge of the polygon's minimum rotated rectangle computed in EPSG:32612; length_km = length_m/1000. For a long thin polygon this approximates its mean width; for a compact lake it approximates a characteristic width (roughly its shorter dimension)."
(HERE / "summary.json").write_text(json.dumps(summary, indent=1))
print(f"flowing polygons: {len(flowing)}, total {summary['flowing_water_polygons']['total_area_km2']} km2")
for p in flowing[:5]:
    print(" ", p["name"] or "(unnamed)", p["area_km2"], "km2, width", p["approx_width_m"], "m, dist", p["distance_km_from_helena"])
