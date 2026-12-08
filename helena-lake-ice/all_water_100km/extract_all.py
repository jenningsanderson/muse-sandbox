"""Extract every Overture base/water polygon >100 m2 within 100 km of Helena.

Source: cached local part file from release 2026-11-18.0 (see ../README.md).
Prune on per-row bbox struct first, decode WKB with shapely, area in
EPSG:32612, 100 km test in a local AEQD projection centred on Helena,
distance via pyproj Geod.
"""
import csv, json
from collections import Counter
from pathlib import Path

import duckdb
from pyproj import Geod, Proj, Transformer
from shapely import wkb
from shapely.geometry import mapping, shape
from shapely.ops import transform as shp_transform

HERE = Path(__file__).parent
PART = HERE.parent / "cache" / "water-part-00005.parquet"
CENTRE_LON, CENTRE_LAT = -112.0207, 46.59805
RADIUS_M = 100_000.0
WIN = (-113.33, 45.70, -110.71, 47.50)  # xmin, ymin, xmax, ymax prune window

to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32612", always_xy=True)
aeqd = Proj(f"+proj=aeqd +lat_0={CENTRE_LAT} +lon_0={CENTRE_LON} +datum=WGS84 +units=m")
to_aeqd = Transformer.from_crs("EPSG:4326", aeqd.srs, always_xy=True)
geod = Geod(ellps="WGS84")

from shapely.geometry import Point
circle_aeqd = Point(0, 0).buffer(RADIUS_M, resolution=256)

def main():
    con = duckdb.connect()
    rows = con.execute(f"""
        SELECT id, names.primary AS name, subtype, class,
               bbox.xmin, bbox.ymin, bbox.xmax, bbox.ymax, geometry
        FROM read_parquet('{PART}')
        WHERE bbox.xmax >= {WIN[0]} AND bbox.xmin <= {WIN[2]}
          AND bbox.ymax >= {WIN[1]} AND bbox.ymin <= {WIN[3]}
    """).fetchall()
    print(f"rows after bbox prune: {len(rows)}", flush=True)

    feats = []  # dicts with props + geom (shapely, WGS84)
    skipped_type = Counter()
    for gid, name, subtype, cls, xmin, ymin, xmax, ymax, geom_wkb in rows:
        geom = wkb.loads(geom_wkb)
        if geom.geom_type not in ("Polygon", "MultiPolygon"):
            skipped_type[geom.geom_type] += 1
            continue
        if geom.is_empty or not geom.is_valid:
            geom = geom.buffer(0) if not geom.is_empty else geom
            if geom.is_empty:
                continue
        # 100 km intersection test in AEQD
        geom_aeqd = shp_transform(to_aeqd.transform, geom)
        if not geom_aeqd.intersects(circle_aeqd):
            continue
        geom_utm = shp_transform(to_utm.transform, geom)
        area_m2 = geom_utm.area
        if not (area_m2 > 100.0):
            continue
        cent = geom.centroid
        _, _, dist_m = geod.inv(CENTRE_LON, CENTRE_LAT, cent.x, cent.y)
        props = {
            "id": gid,
            "name": name or "",
            "subtype": subtype or "",
            "class": cls or "",
            "area_m2": round(area_m2, 1),
            "area_km2": round(area_m2 / 1e6, 6),
            "bbox_xmin": xmin, "bbox_ymin": ymin, "bbox_xmax": xmax, "bbox_ymax": ymax,
            "centroid_lon": round(cent.x, 6), "centroid_lat": round(cent.y, 6),
            "distance_km_from_helena": round(dist_m / 1000.0, 2),
            "is_named": bool(name),
        }
        feats.append((props, geom))
    print(f"kept >100m2 within 100km: {len(feats)}; skipped geom types: {dict(skipped_type)}", flush=True)
    feats.sort(key=lambda x: -x[0]["area_m2"])

    # CSV
    fields = ["id","name","subtype","class","area_m2","area_km2","bbox_xmin","bbox_ymin","bbox_xmax","bbox_ymax","centroid_lon","centroid_lat","distance_km_from_helena","is_named"]
    with open(HERE / "water_100km.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for p, _ in feats:
            w.writerow({k: p[k] for k in fields})

    # Full GeoJSON
    gj = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": p, "geometry": mapping(g)} for p, g in feats]}
    (HERE / "water_100km.geojson").write_text(json.dumps(gj))
    size_mb = (HERE / "water_100km.geojson").stat().st_size / 1e6
    print(f"full geojson: {size_mb:.1f} MB", flush=True)

    simplified_path = None
    if size_mb > 150:
        sg = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": p, "geometry": mapping(g.simplify(0.0001, preserve_topology=True))}
            for p, g in feats]}
        (HERE / "water_100km_simplified.geojson").write_text(json.dumps(sg))
        simplified_path = "water_100km_simplified.geojson"
        print(f"simplified geojson: {(HERE/simplified_path).stat().st_size/1e6:.1f} MB", flush=True)

    # Summary
    FLOWING = {"river", "stream", "canal"}  # subtypes counted as flowing (checked against observed below)
    observed_subtypes = sorted({p["subtype"] for p, _ in feats})
    print("observed subtypes:", observed_subtypes)
    bands = [("100m2-0.01km2", 100, 10_000), ("0.01-0.1km2", 10_000, 100_000),
             ("0.1-1km2", 100_000, 1_000_000), ("1-10km2", 1_000_000, 10_000_000),
             (">10km2", 10_000_000, float("inf"))]
    def band_counts(items):
        return {label: sum(1 for p in items if lo < p["area_m2"] <= hi or (label.startswith("100") and p["area_m2"] > lo and p["area_m2"] <= hi))
                for label, lo, hi in bands}
    # simpler band count: area > lo and area <= hi, with first band lo=100 exclusive handled same
    def bc(items):
        out = {}
        for label, lo, hi in bands:
            out[label] = sum(1 for p in items if lo < p["area_m2"] <= hi) if label != "100m2-0.01km2" else sum(1 for p in items if 100 < p["area_m2"] <= 10_000)
        return out
    allp = [p for p, _ in feats]
    standing = [p for p in allp if p["subtype"] not in FLOWING]
    flowing_items = [p for p in allp if p["subtype"] in FLOWING]
    summary = {
        "centre": {"lat": CENTRE_LAT, "lon": CENTRE_LON, "name": "Helena, MT"},
        "radius_km": 100,
        "area_threshold_m2_exclusive": 100,
        "overture_release": "2026-11-18.0", "theme": "base", "type": "water",
        "source_file": "cache/water-part-00005.parquet (local, previously downloaded)",
        "total_count": len(allp),
        "count_by_subtype": dict(Counter(p["subtype"] for p in allp)),
        "count_by_class": dict(Counter(p["class"] for p in allp)),
        "named": sum(1 for p in allp if p["is_named"]),
        "unnamed": sum(1 for p in allp if not p["is_named"]),
        "size_bands": bc(allp),
        "total_water_area_km2": round(sum(p["area_km2"] for p in allp), 3),
        "largest_20": [{"name": p["name"], "id": p["id"], "area_km2": p["area_km2"], "area_m2": p["area_m2"], "subtype": p["subtype"], "class": p["class"]} for p in allp[:20]],
        "flowing_subtypes_defined": sorted(FLOWING),
        "observed_subtypes": observed_subtypes,
        "flowing_count": len(flowing_items),
        "standing_water_only": {
            "total_count": len(standing),
            "count_by_subtype": dict(Counter(p["subtype"] for p in standing)),
            "count_by_class": dict(Counter(p["class"] for p in standing)),
            "named": sum(1 for p in standing if p["is_named"]),
            "unnamed": sum(1 for p in standing if not p["is_named"]),
            "size_bands": bc(standing),
            "total_water_area_km2": round(sum(p["area_km2"] for p in standing), 3),
        },
        "full_geojson_mb": round(size_mb, 1),
        "simplified_geojson": simplified_path,
    }
    (HERE / "summary.json").write_text(json.dumps(summary, indent=1))
    # stash feats for map step via geojson already written
    print(json.dumps({k: summary[k] for k in ("total_count","count_by_subtype","total_water_area_km2")}, indent=1))

if __name__ == "__main__":
    main()
