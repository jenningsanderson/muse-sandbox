"""Extract the three Helena lakes from Overture Maps base/theme=water.

Documented path tried first (see README): DuckDB / CLI reading
s3://overturemaps-us-west-2/release/2026-11-18.0/theme=base/type=water/*
directly. In this sandbox DuckDB's httpfs fails to parse the egress-proxy
URL (InvalidInputException: Failed to parse http_proxy ...), and the
pyarrow S3/HTTP readers bypass/fail through the proxy the same way the
prior Nov 15-22 Overture work found. Workaround actually used here:
identify the covering part file from the Overture STAC collection
(release 2026-11-18.0, base/water item 00005, bbox
[-122.889, 42.540, -89.712, 56.091]), download that single part file over
HTTPS with curl (which honours the proxy), and query it LOCALLY with
DuckDB.

Per Jennings' note, the per-row `bbox` struct column in the GeoParquet
is used as the authoritative extent: rows are pruned on bbox.xmin/xmax/
ymin/ymax BEFORE geometry is decoded, lakes.json extents are populated
directly from that column, and the SAR/optical STAC searches use it.

Usage: ../valhalla-snow/venv/bin/python extract_overture.py
Outputs: lakes.json, lakes.geojson, lakes_core.geojson (eroded polygons)
"""
import json
from pathlib import Path

import duckdb
from shapely import wkb
from shapely.geometry import mapping, shape
from shapely.ops import transform as shp_transform
from pyproj import Transformer

HERE = Path(__file__).parent
PART = HERE / "cache" / "water-part-00005.parquet"
RELEASE = "2026-11-18.0"
NAMES = ["Canyon Ferry Lake", "Hauser Lake", "Lake Helena"]
# Helena search window used only to prune on the bbox column
WIN = (-112.1, 46.2, -111.3, 46.9)
ERODE_M = 250.0  # inward buffer for core stats polygons

to_utm = Transformer.from_crs("EPSG:4326", "EPSG:32612", always_xy=True)
to_wgs = Transformer.from_crs("EPSG:32612", "EPSG:4326", always_xy=True)


def main():
    con = duckdb.connect()
    # NOTE: no spatial extension - INSTALL spatial itself fails in this
    # sandbox (DuckDB httpfs cannot parse the egress-proxy URL). The
    # GeoParquet `geometry` column is plain WKB BLOB, decoded with
    # shapely below; struct access (names.primary, bbox.xmin) is core DuckDB.
    # Schema first - report the actual bbox struct shape
    schema = con.execute(
        f"DESCRIBE SELECT * FROM read_parquet('{PART}')").fetchall()
    cols = {r[0]: r[1] for r in schema}
    print("columns:", json.dumps(cols, indent=1))
    (HERE / "overture_schema.json").write_text(json.dumps(cols, indent=1))

    names_sql = ", ".join(f"'{n}'" for n in NAMES)
    rows = con.execute(f"""
        SELECT id, names.primary AS name, subtype, class,
               bbox.xmin, bbox.ymin, bbox.xmax, bbox.ymax,
               geometry AS geom_wkb,
               sources, is_intermittent, is_salt
        FROM read_parquet('{PART}')
        WHERE bbox.xmin >= {WIN[0]} AND bbox.xmax <= {WIN[2]}
          AND bbox.ymin >= {WIN[1]} AND bbox.ymax <= {WIN[3]}
          AND names.primary IN ({names_sql})
    """).fetchall()
    print(f"matched rows: {len(rows)}")
    lakes, feats, core_feats = {}, [], []
    for (gid, name, subtype, cls, xmin, ymin, xmax, ymax, geom_wkb,
         sources, is_interm, is_salt) in rows:
        geom = wkb.loads(geom_wkb)
        if geom.geom_type not in ("Polygon", "MultiPolygon"):
            print(f"  skip {name}: geometry type {geom.geom_type}")
            continue
        # area in UTM (EPSG:32612 covers Helena)
        geom_utm = shp_transform(to_utm.transform, geom)
        area_km2 = geom_utm.area / 1e6
        core_utm = geom_utm.buffer(-ERODE_M)
        if core_utm.is_empty:
            raise RuntimeError(f"erosion emptied {name}")
        core = shp_transform(to_wgs.transform, core_utm)
        centre = geom.centroid
        entry = {
            "name": name,
            "overture_id": gid,
            "gers_id": gid,
            "theme": "base",
            "type": "water",
            "subtype": subtype,
            "class": cls,
            "overture_release": RELEASE,
            "bbox_from_geoparquet_bbox_column": [xmin, ymin, xmax, ymax],
            "bbox": [xmin, ymin, xmax, ymax],
            "centre_lonlat": [round(centre.x, 6), round(centre.y, 6)],
            "polygon_area_km2": round(area_km2, 3),
            "polygon_area_acres": round(area_km2 * 247.105, 1),
            "core_area_km2": round(core_utm.area / 1e6, 3),
            "core_erosion_m": ERODE_M,
            "core_bbox": list(core.bounds),
            "is_intermittent": is_interm,
            "is_salt": is_salt,
            "sources": [dict(s) for s in sources] if sources else None,
        }
        lakes[name] = entry
        feats.append({"type": "Feature", "properties": entry,
                      "geometry": mapping(geom)})
        core_feats.append({"type": "Feature", "properties": {"name": name},
                           "geometry": mapping(core)})
        print(f"{name}: id={gid} subtype={subtype} class={cls} "
              f"bbox={[round(v,5) for v in entry['bbox']]} area={area_km2:.2f} km2 "
              f"core={entry['core_area_km2']} km2")
    missing = [n for n in NAMES if n not in lakes]
    if missing:
        raise RuntimeError(f"lakes not found in Overture water: {missing}")
    (HERE / "lakes.json").write_text(json.dumps(
        {"release": RELEASE, "theme": "base", "type": "water",
         "part_file": PART.name, "lakes": lakes}, indent=1))
    (HERE / "lakes.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "features": feats}))
    (HERE / "lakes_core.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "features": core_feats}))
    print("wrote lakes.json, lakes.geojson, lakes_core.geojson")


if __name__ == "__main__":
    main()
