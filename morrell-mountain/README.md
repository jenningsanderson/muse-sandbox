# Morrell Mountain Snowpack — Runbook

Sentinel-2 snow-cover monitoring for **Morrell Mountain, Swan Range, MT**
(summit 47.20494°N, −113.35563°W, 2,473 m — USGS). This is a clone of the
McKean Lakes pipeline (`../mckean-lakes/`) retargeted to Morrell.

- AOI: `[-113.49, 47.125, -113.22, 47.285]`; the summit-core box
  `[-113.415, 47.165, -113.295, 47.245]` is reported as "summit-area snow".
- Snowline search range: 1,000–2,600 m.

## What it does

`pipeline.py` processes every Sentinel-2 L2A acquisition over the AOI from
2026-11-01 (satellites 2A/2B/2C, both relative orbits), computing NDSI snow
cover, AOI and summit-area snow percentages, and a DEM snowline, exactly as
in the McKean pipeline. Incremental and safe to re-run.

`snapshot.py` merges the series into `snapshot.json`, the publishable
product behind `../public_html/morrell.html`.

There is **no Sentinel-1 radar series yet** for Morrell — the snapshot
format already supports radar entries, but none are produced.

## How to run

```bash
uv sync
uv run python pipeline.py
uv run python snapshot.py
```

## Inputs / outputs

- Inputs: Planetary Computer STAC (`sentinel-2-l2a`, `cop-dem-glo-30`).
- Outputs (git-ignored): `state.json`, `scene_stats.json`, `grids/`,
  `scene_grids/`, `dem_cache.npz`, `small_multiples.png`, and
  **`snapshot.json`**.

## Schedule

Refreshed every **48 hours** on Muse's infrastructure.

## Gotchas

- **Canonical tile:** the AOI straddles the UTM 11/12 tile overlap. The
  pipeline filters items to the canonical tile **T12TUT** only (the same
  scenes also appear in the overlapping T11TQN tile) — do not remove that
  filter or scenes get double-counted.
- Sandbox egress goes through a MITM proxy: the scripts set
  `GDAL_HTTP_UNSAFESSL=YES` themselves.
