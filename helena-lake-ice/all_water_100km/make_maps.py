"""Static overview map + self-contained Leaflet HTML for water_100km.geojson."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MplPath
from matplotlib.collections import PatchCollection
from pyproj import Transformer
from shapely.geometry import shape, Point, mapping
from shapely.ops import transform as shp_transform

HERE = Path(__file__).parent
CENTRE_LON, CENTRE_LAT = -112.0207, 46.59805
gj = json.loads((HERE / "water_100km.geojson").read_text())
feats = gj["features"]
print(f"features: {len(feats)}")

# 100 km circle in WGS84 via AEQD inverse
to_aeqd = Transformer.from_crs("EPSG:4326", "+proj=aeqd +lat_0=46.59805 +lon_0=-112.0207 +datum=WGS84 +units=m", always_xy=True)
from_aeqd = Transformer.from_crs("+proj=aeqd +lat_0=46.59805 +lon_0=-112.0207 +datum=WGS84 +units=m", "EPSG:4326", always_xy=True)
circle_wgs = shp_transform(from_aeqd.transform, Point(0, 0).buffer(100_000, resolution=256))
cx, cy = circle_wgs.exterior.xy

COLORS = {"lake": "#2166ac", "reservoir": "#1b9e77", "pond": "#67a9cf", "water": "#4393c3",
          "river": "#e08214", "physical": "#8c6bb0", "wastewater": "#999999", "human_made": "#d6604d"}

def patches_for(geom):
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    out = []
    for poly in polys:
        verts, codes = [], []
        for ring in [poly.exterior, *poly.interiors]:
            xy = list(ring.coords)
            verts.extend(xy)
            codes.extend([MplPath.MOVETO] + [MplPath.LINETO] * (len(xy) - 2) + [MplPath.CLOSEPOLY])
        out.append(PathPatch(MplPath(verts, codes)))
    return out

fig, ax = plt.subplots(figsize=(13, 12))
for f in feats:
    geom = shape(f["geometry"])
    c = COLORS.get(f["properties"]["subtype"], "#4393c3")
    pc = PatchCollection(patches_for(geom), facecolor=c, edgecolor=c, alpha=0.55, linewidths=0.1)
    ax.add_collection(pc)
ax.plot(cx, cy, color="#c51b8a", lw=2, label="100 km circle")
ax.plot([CENTRE_LON], [CENTRE_LAT], marker="*", ms=22, color="#c51b8a", mec="white", mew=0.8, label="Helena, MT")
OFFSETS = {"Hauser Lake": (28, 10), "Lake Helena": (-38, -16), "Canyon Ferry Lake": (0, 6),
           "Holter Lake": (0, 6), "Park Lake": (0, 6)}
for name in ["Canyon Ferry Lake", "Holter Lake", "Hauser Lake", "Lake Helena", "Park Lake"]:
    f = next((x for x in feats if x["properties"]["name"] == name), None)
    if f:
        p = f["properties"]
        ax.annotate(name, (p["centroid_lon"], p["centroid_lat"]), fontsize=9, fontweight="bold",
                    ha="center", xytext=OFFSETS.get(name, (0, 6)), textcoords="offset points")
ax.set_xlim(-113.45, -110.60); ax.set_ylim(45.62, 47.58)
ax.set_aspect(1.46)  # equal ground scale at 46.6N: 1 deg lat ~111 km, 1 deg lon ~76 km
ax.set_xlabel("Longitude"); ax.set_ylabel("Latitude")
ax.set_title("All Overture base-theme water polygons > 100 m² within 100 km of Helena, MT\n"
             f"n = {len(feats)} polygons · Overture release 2026-11-18.0 · colour = subtype", fontsize=13)
handles = [plt.Line2D([], [], marker="s", ls="", color=c, ms=9,
                       label=("river/stream polygons (potential skateable creeks)" if s == "river" else s))
           for s, c in COLORS.items()]
handles += [plt.Line2D([], [], color="#c51b8a", lw=2, label="100 km circle"),
            plt.Line2D([], [], marker="*", ls="", color="#c51b8a", ms=16, label="Helena, MT")]
ax.legend(handles=handles, loc="lower left", fontsize=9, framealpha=0.9)
ax.grid(alpha=0.25)
fig.tight_layout()
fig.savefig(HERE / "map_overview.png", dpi=150)
print("wrote map_overview.png")

# --- Interactive HTML: simplify for size, round coords ---
def simp_mapping(geom, tol=0.0002):
    g = geom.simplify(tol, preserve_topology=True)
    if g.is_empty:
        g = geom  # keep tiny features unsimplified rather than dropping them
    m = mapping(g)
    def rnd(obj):
        if isinstance(obj, (list, tuple)):
            return [rnd(x) for x in obj]
        if isinstance(obj, float):
            return round(obj, 5)
        return obj
    m = {"type": m["type"], "coordinates": rnd(m["coordinates"])}
    return m

html_feats = []
by_subtype = {}
for f in feats:
    geom = shape(f["geometry"])
    nf = {"type": "Feature", "properties": f["properties"], "geometry": simp_mapping(geom)}
    html_feats.append(nf)
    by_subtype.setdefault(f["properties"]["subtype"], []).append(nf)

circle_geo = mapping(circle_wgs)
data_js = json.dumps({"type": "FeatureCollection", "features": html_feats})
subtype_js = json.dumps({k: {"type": "FeatureCollection", "features": v} for k, v in by_subtype.items()})
circle_js = json.dumps(circle_geo)
colors_js = json.dumps(COLORS)

html = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Water polygons within 100 km of Helena, MT</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#map{height:100%;margin:0} .info{background:white;padding:8px 10px;border-radius:6px;box-shadow:0 1px 5px rgba(0,0,0,.3);font:13px/1.4 sans-serif;max-width:300px}</style>
</head><body><div id="map"></div>
<script>
const DATA = __DATA__;
const BY_SUBTYPE = __SUBTYPES__;
const CIRCLE = __CIRCLE__;
const COLORS = __COLORS__;
const map = L.map('map').setView([46.59805,-112.0207], 8);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'&copy; OpenStreetMap contributors | Water: Overture Maps 2026-11-18.0 (base theme)'}).addTo(map);
function styleFor(f){return {color:COLORS[f.properties.subtype]||'#4393c3', weight:0.4, fillColor:COLORS[f.properties.subtype]||'#4393c3', fillOpacity:0.5};}
function popup(e){const p=e.target.feature.properties;
 e.target.bindPopup('<b>'+(p.name||'(unnamed)')+'</b><br>GERS id: '+p.id+'<br>Subtype: '+p.subtype+' / Class: '+p.class+'<br>Area: '+p.area_km2+' km\\u00b2 ('+p.area_m2+' m\\u00b2)<br>Length (longest axis): '+p.length_km+' km &middot; Approx. width: '+p.approx_width_m+' m<br>Centroid distance from Helena: '+p.distance_km_from_helena+' km').openPopup();}
const overlays = {};
for (const [sub, fc] of Object.entries(BY_SUBTYPE)){
  const layer = L.geoJSON(fc,{style:styleFor, onEachFeature:(f,l)=>l.on('click',popup)});
  const label = (sub==='river') ? 'river/stream polygons (potential skateable creeks)' : sub;
  overlays[label+' ('+fc.features.length+')'] = layer; layer.addTo(map);
}
L.geoJSON(CIRCLE,{style:{color:'#c51b8a',weight:2,fill:false}}).addTo(map);
L.marker([46.59805,-112.0207]).addTo(map).bindPopup('<b>Helena, MT</b><br>Centre of the 100 km circle');
L.control.layers(null, overlays, {collapsed:false}).addTo(map);
const info = L.control({position:'topright'});
info.onAdd = function(){const d=L.DomUtil.create('div','info'); d.innerHTML='<b>Water polygons &gt; 100 m\\u00b2 within 100 km of Helena</b><br>'+DATA.features.length+' polygons, Overture base theme water, release 2026-11-18.0.<br>Geometries simplified (~0.0002\\u00b0) for this web map; full polygons are in water_100km.geojson.<br>Click any polygon for name / GERS id / subtype / area / distance.'; return d;};
info.addTo(map);
</script></body></html>"""
html = html.replace("__DATA__", data_js).replace("__SUBTYPES__", subtype_js).replace("__CIRCLE__", circle_js).replace("__COLORS__", colors_js)
(HERE / "map_interactive.html").write_text(html)
print(f"wrote map_interactive.html: {(HERE/'map_interactive.html').stat().st_size/1e6:.2f} MB")
