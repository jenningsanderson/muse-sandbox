"""Build snapshot.json for the McKean Lakes snowpack web page.

Merges the optical (scenes.json — one entry per satellite acquisition, each
with snow-map, true-colour and SWIR panels) and radar (sar_state.json) series
into one chronological list of observation entries, each with small map
images as data URIs. Run after pipeline.py and sar.py.
"""
import base64
import io
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).parent
OUT_W = 470      # px wide for palette snow/radar panels
PHOTO_W = 440    # px wide for true-colour / SWIR photo panels

OPT_COLORS = {  # class index -> RGB
    0: (59, 66, 51),      # land, no snow
    1: (237, 247, 255),   # snow
    2: (33, 84, 158),     # water
    3: (133, 133, 133),   # cloud / no data
}
SAR_COLORS = {
    0: (59, 66, 51),      # land, not snow-covered (per optical ref)
    1: (190, 215, 240),   # snow-covered, no wet signal
    2: (18, 58, 178),     # likely wet snow
    3: (133, 133, 133),   # not observed by this pass
}


def png_uri(cls, colors):
    """Class-index array -> palette PNG data URI, downscaled to OUT_W wide."""
    h, w = cls.shape
    scale = OUT_W / w
    img = Image.fromarray(cls.astype(np.uint8), mode="P")
    pal = []
    for i in range(256):
        pal.extend(colors.get(i, (0, 0, 0)))
    img.putpalette(pal)
    img = img.resize((OUT_W, max(1, round(h * scale))), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def jpeg_uri(rgb):
    """RGB uint8 array -> JPEG data URI at PHOTO_W wide."""
    img = Image.fromarray(rgb, mode="RGB")
    w, h = img.size
    img = img.resize((PHOTO_W, max(1, round(h * PHOTO_W / w))), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=72)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def optical_entry(key, st):
    z = np.load(HERE / "scene_grids" / f"{key}.npz")
    cls = np.zeros(z["snow"].shape, dtype=np.uint8)
    cls[z["water"]] = 2
    cls[z["snow"]] = 1
    cls[z["obscured"]] = 3
    return {"date": st["date"], "kind": "optical", "img": png_uri(cls, OPT_COLORS),
            "img_tc": jpeg_uri(z["tc"]), "img_swir": jpeg_uri(z["swir"]),
            "satellite": st["satellite"], "orbit": st["orbit"],
            "time_utc": st["time_utc"], "scene": st["scene"],
            "visible_pct": st["visible_pct"], "basin_snow_pct": st["basin_snow_pct"],
            "basin_visible_pct": st["basin_visible_pct"], "aoi_snow_pct": st["aoi_snow_pct"],
            "snowline_m": st["snowline_m"]}


def radar_entry(day, st):
    z = np.load(HERE / "sar_grids" / f"{day}.npz")
    cls = np.zeros(z["wet"].shape, dtype=np.uint8)
    cls[z["snow"]] = 1
    cls[z["wet"]] = 2
    cls[~z["observed"]] = 3
    return {"date": day, "kind": "radar", "img": png_uri(cls, SAR_COLORS),
            "coverage_pct": st["coverage_pct"], "basin_wet_pct": st["basin_wet_pct"],
            "aoi_wet_pct": st.get("aoi_wet_pct"), "snow_ref_date": st["snow_ref_date"],
            "track": st["track"], "note": st["note"]}


def main():
    entries = []
    scenes_f = HERE / "scene_stats.json"
    if scenes_f.exists():
        scenes = json.loads(scenes_f.read_text())["scenes"]
        for key, st in scenes.items():
            entries.append(optical_entry(key, st))
    sar_f = HERE / "sar_state.json"
    if sar_f.exists():
        sar = json.loads(sar_f.read_text())["dates"]
        for day, st in sorted(sar.items()):
            entries.append(radar_entry(day, st))
    entries.sort(key=lambda e: (e["date"], e.get("time_utc") or "99:99",
                                0 if e["kind"] == "optical" else 1))
    opt = json.loads((HERE / "state.json").read_text())["dates"]
    opt_days = sorted(opt)
    usable = [d for d in opt_days if (opt[d]["basin_visible_pct"] or 0) >= 15]
    snap = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "area": "McKean Lakes basin, Valhalla Provincial Park, BC",
        "entries": entries,
        "latest": {
            "optical_date": opt_days[-1] if opt_days else None,
            "basin_snow_pct": opt[usable[-1]]["basin_snow_pct"] if usable else None,
            "basin_snow_date": usable[-1] if usable else None,
            "snowline_m": (opt[usable[-1]]["snowline_m"] if usable else None),
        },
    }
    (HERE / "snapshot.json").write_text(json.dumps(snap))
    total_kb = (HERE / "snapshot.json").stat().st_size // 1024
    n_opt = sum(1 for e in entries if e["kind"] == "optical")
    print(f"snapshot.json: {len(entries)} entries ({n_opt} optical, "
          f"{len(entries) - n_opt} radar), {total_kb} KB")


if __name__ == "__main__":
    main()
