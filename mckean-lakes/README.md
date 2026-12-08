# McKean Lakes Snowpack — Runbook

Sentinel-2 snow-cover monitoring for the **McKean Lakes basin, Valhalla
Provincial Park, BC** (lakes ≈ 49.817°N, 117.819°W; lakes ≈ 2,075–2,100 m).

- AOI: `[-117.95, 49.74, -117.68, 49.90]`; basin sub-box:
  `[-117.87, 49.78, -117.77, 49.86]` (defined in `pipeline.py`).
- Season starts 2026-11-01 (`START` in `pipeline.py`).

## What it does

`pipeline.py` searches Planetary Computer STAC for **every** Sentinel-2 L2A
acquisition over the AOI from the season start to today — satellites 2A/2B/2C,
both relative orbits — and for each scene computes NDSI snow cover, basin and
AOI snow percentages, and a DEM-based snowline, plus true-colour + SWIR
(B12/B8A/B4) panel arrays. It is incremental and safe to re-run: scenes
already recorded in `scene_stats.json` are skipped. Per-day products
(best-scene-of-day grids and the small-multiples figure) are derived from the
scene with the most visible AOI.

`sar.py` adds a Sentinel-1 RTC wet-snow indicator (Nagler-style change
detection): per relative-orbit track, a pre-November median VV reference;
pixels dropping ≥ 2 dB vs their track reference **and** shown snow-covered by
the nearest optical NDSI map are flagged "likely wet snow". Radar sees
through cloud; the optical constraint ties the drop to snow. Steep-terrain
shadow/layover is not masked — treat the SAR layer as an indicator, not a
measurement.

`snapshot.py` merges the optical and radar series into `snapshot.json` — one
chronological entry per acquisition with small map panels as data URIs —
which is what the published page is generated from.

## How to run

```bash
uv sync
uv run python pipeline.py     # incremental Sentinel-2 processing
uv run python sar.py          # Sentinel-1 wet-snow layer (after pipeline.py); --force reprocesses
uv run python snapshot.py     # rebuild snapshot.json
```

Helper / one-off scripts:

- `search_scenes.py` — list Sentinel-2 L2A scenes over the AOI from STAC.
- `check_candidates.py`, `check_s1.py` — scene-candidate and Sentinel-1
  availability checks.
- `analyze.py` — NDSI + snowline analysis for two fixed scenes (Nov 2026
  case study).
- `figure.py` — three-panel figure (true colour / SWIR / NDSI snow map) for
  the 2026-11-04 scene.

## Inputs / outputs

- Inputs: Planetary Computer STAC (`sentinel-2-l2a`, `sentinel-1-rtc`,
  `cop-dem-glo-30` for the DEM/snowline). No local input files.
- Outputs (all git-ignored data products): `state.json`, `scene_stats.json`,
  `scenes.json`, `sar_state.json`, `grids/`, `scene_grids/`, `sar_grids/`,
  `dem_cache.npz`, `small_multiples.png`, and **`snapshot.json`** — the
  publishable product. The static page in `../public_html/valhalla.html` is
  generated from it.

## Schedule

Refreshed every **48 hours** on Muse's infrastructure; a chat note is sent
only when new scene days land.

## Gotchas

- Cloudy scenes are still processed and recorded; the headline snow reading
  is the most recent *usable* scene and can predate the latest acquisition.
- Sandbox egress goes through a MITM proxy: the scripts set
  `GDAL_HTTP_UNSAFESSL=YES` themselves; keep that if raster reads start
  failing with certificate errors.
- Verify generated files after any infrastructure restart — writes can be
  lost across a VM replacement.
