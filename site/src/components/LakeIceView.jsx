import { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import layersData from '../data/helena_layers.json';
import geoData from '../data/helena_geo.json';

// Group order mirrors the Muse dashboard: most frozen first.
// A polygon lands in the first group whose test it passes: SAR frozen,
// then SAR candidate, then optical frozen-like, then SAR-uncertain,
// then open-like.
const GROUPS = [
  { key: 'sar-frozen', label: 'SAR frozen', color: '#2b7de0' },
  { key: 'sar-candidate', label: 'SAR candidate', color: '#5aa9ff' },
  { key: 'optical-frozen', label: 'Optical frozen-like', color: '#4fd8e8' },
  { key: 'uncertain', label: 'Uncertain', color: '#f0a13c' },
  { key: 'open', label: 'Open-like', color: '#8fa5ba' },
];

function groupIndex(sar, optical) {
  if (sar && sar.status === 'frozen') return 0;
  if (sar && sar.status === 'candidate') return 1;
  if (optical && optical.status === 'frozen-like') return 2;
  if (sar && sar.status === 'uncertain') return 3;
  return 4;
}

function fmtDelta(v) {
  if (v === null || v === undefined) return '—';
  return `${v >= 0 ? '+' : ''}${Number(v).toFixed(2)} dB`;
}

function popupHtml(r) {
  const sar = r.sar;
  const lines = [
    `<strong>${r.name}</strong>`,
    `Status: ${GROUPS[r.group].label}${sar ? ` (SAR: ${sar.status})` : ''}`,
  ];
  if (sar) {
    lines.push(`Latest pass: ${sar.date} · track R${sar.track}`);
    lines.push(`ΔVV ${fmtDelta(sar.dvv)} · ΔVH ${fmtDelta(sar.dvh)}`);
    lines.push(`Tier: ${sar.tier} · ${Number(sar.px).toLocaleString()} px`);
  }
  if (r.optical) {
    lines.push(
      `Optical (${r.optical.date}): ${r.optical.status}, snow/ice ${r.optical.snowIcePct}%`,
    );
  }
  lines.push(`Area: ${r.areaKm2.toFixed(3)} km² · ${r.distanceKm.toFixed(1)} km from Helena`);
  return lines.join('<br/>');
}

export default function LakeIceView() {
  const [query, setQuery] = useState('');
  const [selectedId, setSelectedId] = useState(null);
  const mapEl = useRef(null);
  const mapRef = useRef(null);
  const layerById = useRef(new Map());
  const recordsRef = useRef(new Map());

  const records = useMemo(() => {
    const sarById = new Map(layersData.sar.records.map((r) => [r.id, r]));
    const optById = new Map(layersData.optical.records.map((r) => [r.id, r]));
    const recs = geoData.features.map((f) => {
      const p = f.properties;
      const sar = sarById.get(p.id) || null;
      const optical = optById.get(p.id) || null;
      return {
        id: p.id,
        name: p.name || 'Unnamed',
        named: Boolean(p.name),
        subtype: p.subtype,
        areaKm2: p.area_km2,
        distanceKm: p.distance_km_from_helena,
        sar,
        optical,
        group: groupIndex(sar, optical),
        feature: f,
      };
    });
    recs.sort((a, b) => a.group - b.group || a.distanceKm - b.distanceKm);
    recs.forEach((r, i) => {
      r.rank = i + 1;
    });
    return recs;
  }, []);

  const groupCounts = useMemo(() => {
    const counts = GROUPS.map(() => 0);
    records.forEach((r) => {
      counts[r.group] += 1;
    });
    return counts;
  }, [records]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return records;
    return records.filter((r) => r.name.toLowerCase().includes(q));
  }, [records, query]);

  useEffect(() => {
    recordsRef.current = new Map(records.map((r) => [r.id, r]));
  }, [records]);

  useEffect(() => {
    if (mapRef.current || !mapEl.current) return undefined;
    const map = L.map(mapEl.current).setView([46.6, -112.02], 8);
    mapRef.current = map;
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 17,
    }).addTo(map);

    const baseStyle = (r) => ({
      color: GROUPS[r.group].color,
      weight: 1,
      fillColor: GROUPS[r.group].color,
      fillOpacity: r.group === 4 ? 0.25 : 0.5,
    });

    records.forEach((r) => {
      const layer = L.geoJSON(r.feature, { style: baseStyle(r) });
      layer.bindPopup(() => popupHtml(recordsRef.current.get(r.id) || r));
      layer.on('click', () => {
        window.location.hash = `#/lake-ice/${r.id}`;
      });
      layer.addTo(map);
      layerById.current.set(r.id, { layer, baseStyle: baseStyle(r) });
    });

    const all = L.geoJSON(geoData);
    map.fitBounds(all.getBounds().pad(0.02));
    return () => {
      map.remove();
      mapRef.current = null;
      layerById.current.clear();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const focusRecord = (r) => {
    // Row click opens the per-lake drill-down (series, charts, imagery).
    window.location.hash = `#/lake-ice/${r.id}`;
  };

  useEffect(() => {
    layerById.current.forEach(({ layer, baseStyle }, id) => {
      if (id === selectedId) {
        layer.setStyle({ ...baseStyle, weight: 3, color: '#ffffff', fillOpacity: 0.65 });
        layer.bringToFront();
      } else {
        layer.setStyle(baseStyle);
      }
    });
  }, [selectedId]);

  return (
    <div className="lake-view">
      <h1>Helena Lake Ice</h1>
      <p className="lede">
        Every Overture Maps base water polygon ≥ 10,000 m² within 150 km of Helena,
        Montana. Sentinel-1 radar (SAR) backscatter is compared against each polygon's
        own October baseline — freeze shows as a step up in both VV and VH. Sentinel-2
        optical snow/ice is the cross-check; where the two disagree, smooth black ice
        is the leading suspect. Data as of {layersData.generated_for_date}.
      </p>
      <p className="export-link">
        <a href={`${import.meta.env.BASE_URL}exports/helena-lake-ice.kml`}>
          Field export (KML)
        </a>{' '}
        — frozen/candidate lakes and within-lake rough/smooth zones, for Gaia
        GPS or GIS.
      </p>

      <div className="chips">
        {GROUPS.map((g, i) => (
          <div className="chip" key={g.key}>
            <span className="chip-label">
              <span className="swatch" style={{ background: g.color }} /> {g.label}
            </span>
            <span className="chip-value">{groupCounts[i]}</span>
          </div>
        ))}
        <div className="chip">
          <span className="chip-label">Polygons</span>
          <span className="chip-value">{records.length}</span>
        </div>
      </div>

      <div className="lake-layout">
        <div className="lake-list-wrap">
          <input
            className="search"
            type="search"
            placeholder="Search lakes by name…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <div className="lake-list">
            {visible.map((r) => (
              <button
                type="button"
                key={r.id}
                className={`lake-row${r.id === selectedId ? ' selected' : ''}`}
                onClick={() => focusRecord(r)}
              >
                <span className="lake-rank">{r.rank}</span>
                <span className="lake-main">
                  <span className="lake-name">{r.name}</span>
                  <span className="lake-sub">
                    {r.distanceKm.toFixed(1)} km · {r.areaKm2.toFixed(2)} km²
                    {r.optical ? ` · optical snow/ice ${r.optical.snowIcePct}%` : ''}
                  </span>
                </span>
                <span
                  className="status-chip"
                  style={{ background: `${GROUPS[r.group].color}2e`, color: GROUPS[r.group].color, borderColor: GROUPS[r.group].color }}
                >
                  {GROUPS[r.group].label}
                </span>
              </button>
            ))}
            {visible.length === 0 && <p className="no-results">No lakes match “{query}”.</p>}
          </div>
        </div>
        <div className="lake-map-wrap">
          <div ref={mapEl} className="lake-map" />
          <div className="legend">
            {GROUPS.map((g) => (
              <span key={g.key} className="legend-item">
                <span className="swatch" style={{ background: g.color }} /> {g.label}
              </span>
            ))}
          </div>
        </div>
      </div>

      <p className="fineprint">
        Ranked most frozen first: SAR frozen → SAR candidate → optical frozen-like →
        SAR uncertain → open-like; distance from Helena breaks ties within a group.
        Frozen requires two consecutive same-track candidate passes (ΔVH ≥ +3 dB and
        ΔVV ≥ +2 dB). Pixel count is the confidence measure — no polygon is excluded
        for size beyond the 10,000 m² list minimum.
      </p>
    </div>
  );
}
