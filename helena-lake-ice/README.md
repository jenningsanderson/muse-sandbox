# Helena Lake Ice — Runbook

Lake-ice monitoring for every **Overture Maps base-theme water polygon**
within 100 km of **Helena, MT** (46.59805°N, −112.0207°W). Primary sensor:
**Sentinel-1 C-band SAR** (sees through cloud, works at night), with a
Sentinel-2 optical cross-check. Ice polygons come from the Overture base
theme — geometry and extents from the GeoParquet per-row `bbox` struct.

Current published list: polygons **≥ 10,000 m² → 494 polygons**,
293.03 km² (see `../public_html/lake_ice.html`).

## Method in one paragraph

For each polygon, per Sentinel-1 relative-orbit track, the October 2026
scenes form an open-water baseline. A scene is a **freeze candidate** when
ΔVH ≥ +3 dB **and** ΔVV ≥ +2 dB vs the same-track October reference;
**frozen** = two consecutive same-track candidates. Stats use pixels whose
centre falls inside the **un-eroded** polygon — pixel count is the
confidence measure (tiers: high ≥ 100 px, medium 20–99, low 3–19), never an
exclusion rule. VV-only rises are wind-roughened open water, not ice.

## Pipeline steps

```bash
uv sync
# 1. Extract lake polygons from Overture (release 2026-11-18.0, theme=base, type=water)
uv run python extract_overture.py            # 3 prototype lakes -> lakes.json / lakes.geojson
uv run python all_water_100km/extract_all.py # full 100 km inventory -> all_water_100km/
uv run python all_water_100km/apply_clarification.py  # polygon-only rules (LineStrings excluded)
uv run python all_water_100km/make_maps.py   # overview PNG + interactive Leaflet map

# 2. Sentinel-1 ice classification
uv run python pipeline_s1.py     # prototype: Canyon Ferry, Hauser, Lake Helena (eroded cores)
uv run python pipeline_all.py    # all polygons, no erosion (--shard k --nshards n, --aggregate-only)

# 3. Optical cross-check (Sentinel-2 SCL + NDSI, mid-size 0.01–0.1 km² polygons)
uv run python optical_midsize/run_optical_midsize.py

# 4. Black-ice hypothesis test (offline, reads existing results only)
uv run python blackice_test/analyze_blackice.py
```

## Inputs / outputs

- Inputs: Overture Maps release **2026-11-18.0** (base/water GeoParquet —
  see the extraction note below); Planetary Computer STAC (`sentinel-1-rtc`,
  `sentinel-2-l2a`); Open-Meteo archive API for Helena freezing degree-days
  (Stefan's-law thickness model in `pipeline_s1.py` — a model, not a
  measurement).
- Outputs (git-ignored): `results_all.csv` / `results_all.json`,
  `snapshot_all.json` and the threshold-filtered variants
  (`*_min1000`, `*_min10000`), `all_water_100km/water_100km.{csv,geojson}`,
  `fdd.json`, `optical_midsize/results_midsize_optical.csv`,
  `blackice_test/results_blackice.csv`.

## Known results / open questions (Dec 7–8, 2026)

- The three big reservoirs (Canyon Ferry, Hauser, Lake Helena) were **not
  frozen** as of Dec 7; VH stayed flat all season on every track.
- Exactly one flagged polygon at the ≥ 10,000 m² cut: **Bison Retriever
  Lake** (candidate, 0.019 km², ΔVV +5.84 / ΔVH +4.46, R173, Nov 26).
- SAR vs optical disagree on the 367 mid-size polygons: of 188 optical
  frozen-like, SAR says open-like 118 / uncertain 69 / candidate 1 /
  frozen 0. Unresolved. The black-ice test (sustained VV *drop* as the
  specular-ice signature) leaned **against** black ice as the explanation
  (7/188 frozen-like vs 24/179 open-like controls) but is underpowered —
  re-run once the Nov 29 R122 and Dec 3 R100 RTC passes land.
- No satellite measures ice thickness for small inland lakes; age comes
  from the ice-on date in the SAR time series.

## Gotchas

- **Processing runs on Muse's infrastructure.** Sandbox egress needs
  `GDAL_HTTP_UNSAFESSL=YES` for raster reads (the pipelines set it
  themselves where needed).
- Overture extraction: the documented DuckDB/CLI-over-S3 path fails in the
  sandbox (httpfs cannot parse the egress-proxy URL). What works: STAC over
  HTTPS → identify the covering part file (release 2026-11-18.0 base/water
  item 00005) → download it over HTTPS → query locally with DuckDB. Extents
  come from the GeoParquet per-row `bbox` struct, pruned before geometry is
  decoded.
- Two different polygons are both named "Bison Retriever Lake" — rows are
  per-polygon (GERS id); never merge them.
- River polygons are segmented reaches, and inventory totals use full
  unclipped polygon areas.
