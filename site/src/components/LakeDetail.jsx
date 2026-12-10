import { useEffect, useMemo, useRef, useState } from 'react';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import detailData from '../data/helena_detail.json';
import geoData from '../data/helena_geo.json';

const LABEL_COLORS = {
  freeze_candidate: '#ee8822',
  open_like: '#2266aa',
  uncertain: '#ddaa33',
  reference_open_water: '#9aa5b1',
  no_reference: '#cccccc',
};
const LABEL_TEXT = {
  freeze_candidate: 'freeze candidate',
  open_like: 'open-like',
  uncertain: 'uncertain',
  reference_open_water: 'October reference (open water)',
  no_reference: 'no reference',
};

function fmt(v, digits = 2) {
  return v === null || v === undefined ? '—' : Number(v).toFixed(digits);
}
function fmtDelta(v) {
  if (v === null || v === undefined) return '—';
  return `${v >= 0 ? '+' : ''}${Number(v).toFixed(2)}`;
}

// Minimal SVG line chart: one or two series over the pass sequence.
// points: [{x label, value, color, title}] per series key.
function LineChart({ title, series, keys, thresholds = [], height = 170 }) {
  const W = 660;
  const H = height;
  const padL = 40;
  const padR = 10;
  const padT = 12;
  const padB = 22;
  const all = [];
  keys.forEach(({ k }) => {
    series.forEach((s) => {
      if (s[k] !== null && s[k] !== undefined) all.push(s[k]);
    });
  });
  thresholds.forEach((t) => all.push(t.y));
  if (!all.length) return null;
  let lo = Math.min(...all);
  let hi = Math.max(...all);
  if (hi - lo < 1) {
    hi += 0.5;
    lo -= 0.5;
  }
  const pad = (hi - lo) * 0.08;
  lo -= pad;
  hi += pad;
  const x = (i) => padL + (series.length <= 1 ? (W - padL - padR) / 2
    : (i * (W - padL - padR)) / (series.length - 1));
  const y = (v) => padT + ((hi - v) * (H - padT - padB)) / (hi - lo);
  const ticks = [lo + pad, (lo + hi) / 2, hi - pad];
  return (
    <figure className="chart">
      <figcaption>{title}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img">
        {ticks.map((t, i) => (
          <g key={i}>
            <line x1={padL} x2={W - padR} y1={y(t)} y2={y(t)} className="chart-grid" />
            <text x={padL - 5} y={y(t) + 3} className="chart-axis" textAnchor="end">
              {t.toFixed(1)}
            </text>
          </g>
        ))}
        {thresholds.map((t, i) => (
          <g key={i}>
            <line
              x1={padL} x2={W - padR} y1={y(t.y)} y2={y(t.y)}
              className="chart-threshold"
            />
            <text x={W - padR} y={y(t.y) - 4} className="chart-threshold-label" textAnchor="end">
              {t.label}
            </text>
          </g>
        ))}
        {keys.map(({ k, color }) => {
          const pts = series
            .map((s, i) => (s[k] === null || s[k] === undefined ? null : [x(i), y(s[k])]))
            .filter(Boolean);
          if (!pts.length) return null;
          return (
            <polyline
              key={k}
              points={pts.map((p) => p.join(',')).join(' ')}
              fill="none"
              stroke={color}
              strokeWidth="1.6"
            />
          );
        })}
        {keys.map(({ k }) =>
          series.map((s, i) =>
            s[k] === null || s[k] === undefined ? null : (
              <circle
                key={`${k}-${i}`}
                cx={x(i)}
                cy={y(s[k])}
                r="3"
                fill={LABEL_COLORS[s.label] || '#888'}
                stroke="#fff"
                strokeWidth="0.7"
              >
                <title>{`${s.d} · R${s.t} · ${LABEL_TEXT[s.label] || s.label} · ${k.toUpperCase()} ${fmt(s[k])} dB · ${s.n} px`}</title>
              </circle>
            ),
          ),
        )}
        {series.map((s, i) =>
          i % Math.max(1, Math.ceil(series.length / 6)) === 0 ? (
            <text key={i} x={x(i)} y={H - 6} className="chart-axis" textAnchor="middle">
              {s.d.slice(5)}
            </text>
          ) : null,
        )}
      </svg>
    </figure>
  );
}

export default function LakeDetail({ lakeId }) {
  const lake = detailData[lakeId];
  const feature = useMemo(
    () => geoData.features.find((f) => f.properties.id === lakeId),
    [lakeId],
  );
  const mapEl = useRef(null);
  const mapRef = useRef(null);
  const chipList = lake ? lake.chips : [];
  const [idx, setIdx] = useState(Math.max(0, chipList.length - 1));
  const [band, setBand] = useState('vv');
  const [playing, setPlaying] = useState(false);
  const timer = useRef(null);
  const [chipData, setChipData] = useState(null);

  // Chips ship as one JSON per lake (base64 WebP data URIs) because the
  // GitHub push path is text-only; fetched lazily when a lake is opened.
  useEffect(() => {
    if (!lakeId || chipList.length === 0) return undefined;
    let cancelled = false;
    setChipData(null);
    fetch(`${import.meta.env.BASE_URL}lake-ice/chips/${lakeId}.json`)
      .then((r) => (r.ok ? r.json() : {}))
      .then((d) => {
        if (!cancelled) setChipData(d);
      })
      .catch(() => {
        if (!cancelled) setChipData({});
      });
    return () => {
      cancelled = true;
    };
  }, [lakeId, chipList.length]);

  useEffect(() => {
    if (!playing || chipList.length < 2) return undefined;
    timer.current = setInterval(() => {
      setIdx((i) => (i + 1) % chipList.length);
    }, 1400);
    return () => clearInterval(timer.current);
  }, [playing, chipList.length]);

  useEffect(() => {
    if (!feature || !mapEl.current || mapRef.current) return undefined;
    const map = L.map(mapEl.current);
    mapRef.current = map;
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors',
      maxZoom: 17,
    }).addTo(map);
    const layer = L.geoJSON(feature, {
      style: { color: '#ee8822', weight: 2, fillColor: '#ee8822', fillOpacity: 0.35 },
    }).addTo(map);
    map.fitBounds(layer.getBounds().pad(0.3));
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, [feature]);

  if (!lake) {
    return (
      <div className="lake-detail">
        <p><a href="#/lake-ice">← All lakes</a></p>
        <h1>Lake not found</h1>
        <p className="lede">No detail data for this polygon id.</p>
      </div>
    );
  }

  const chip = chipList[idx];
  const chipSrc = chip && chipData
    ? chipData[`${chip.date}_R${chip.track}_${band}`]
    : null;
  const hasDerived = lake.series.some((s) => s.ratio !== undefined);
  const refTracks = Object.entries(lake.refs || {});

  return (
    <div className="lake-detail">
      <p className="back-link"><a href="#/lake-ice">← All lakes</a>{' · '}
        <a href={`${import.meta.env.BASE_URL}exports/helena-lake-ice.kml`}>
          Field export (KML)
        </a></p>
      <h1>{lake.name}</h1>
      <p className="lede">
        {lake.subtype} · {lake.area_km2.toFixed(3)} km² · {lake.dist_km.toFixed(1)} km
        from Helena · SAR status <strong>{lake.status}</strong> · confidence tier{' '}
        <strong>{lake.tier}</strong>
      </p>

      <div className="detail-layout">
        <div ref={mapEl} className="detail-map" />
        <div className="detail-side">
          <h2>How to read this</h2>
          <ul className="callouts">
            <li><strong>VV</strong> is the radar echo in the same polarisation it was sent; <strong>VH</strong> is the cross-polarised echo, which jumps when a smooth water surface is replaced by rough, scattering ice.</li>
            <li>Values are <strong>gamma0</strong> backscatter in dB — terrain-corrected, so passes can be compared directly.</li>
            <li>A <strong>VH jump</strong> (with VV also up) signals ice. A <strong>VV-only rise</strong> is usually wind roughening open water.</li>
            <li>Each lake is judged against <strong>its own October baseline</strong> on the same satellite track — never against other lakes.</li>
            <li><strong>Pixel count is the confidence</strong>: more pixels inside the polygon, more trustworthy the median.</li>
          </ul>
          {refTracks.length > 0 && (
            <p className="fineprint">
              October baselines:{' '}
              {refTracks
                .map(([t, r]) => `R${t}: VV ${fmt(r.vv_db)}, VH ${fmt(r.vh_db)} dB (${r.n_scenes} scenes)`)
                .join(' · ')}
            </p>
          )}
        </div>
      </div>

      {chip && (
        <>
          <h2>The actual radar images</h2>
          <p className="fineprint">
            Sentinel-1 RTC clips over this lake, outline in orange. Fixed stretches —
            VV −25…0 dB, VH −32…−5 dB — so brightness is comparable across passes.
            {chip.kind === 'baseline' && ' This is an October baseline pass.'}
            {chip.kind === 'latest' && ' This is the latest pass.'}
          </p>
          <div className="scrubber">
            <button
              type="button"
              className="play-btn"
              onClick={() => setPlaying((p) => !p)}
              aria-label={playing ? 'Pause' : 'Play'}
            >
              {playing ? '❚❚' : '▶'}
            </button>
            <input
              type="range"
              min={0}
              max={chipList.length - 1}
              step={1}
              value={idx}
              onChange={(ev) => {
                setPlaying(false);
                setIdx(Number(ev.target.value));
              }}
              aria-label="Scrub passes"
            />
            <span className="scrub-count">{idx + 1} / {chipList.length}</span>
            <span className="band-toggle">
              <button type="button" className={band === 'vv' ? 'active' : ''} onClick={() => setBand('vv')}>VV</button>
              <button type="button" className={band === 'vh' ? 'active' : ''} onClick={() => setBand('vh')}>VH</button>
            </span>
          </div>
          <div className="readout">
            <span className="readout-date">{chip.date}</span>
            <span>Track R{chip.track}</span>
            <span>{band.toUpperCase()} gamma0</span>
          </div>
          <figure className="panel chip-panel">
            {chipSrc && (
              <img
                src={chipSrc}
                alt={`${lake.name} Sentinel-1 ${band.toUpperCase()} ${chip.date}`}
              />
            )}
          </figure>
        </>
      )}

      <h2>Backscatter time series</h2>
      <LineChart
        title="Median VV and VH (dB) per pass — dots coloured by pass label"
        series={lake.series}
        keys={[
          { k: 'vv', color: '#7a4fd0' },
          { k: 'vh', color: '#1a9e6b' },
        ]}
      />
      <LineChart
        title="Change vs October baseline (dB) — dashed lines are the freeze-candidate thresholds"
        series={lake.series}
        keys={[
          { k: 'dvv', color: '#7a4fd0' },
          { k: 'dvh', color: '#1a9e6b' },
        ]}
        thresholds={[
          { y: 2, label: 'ΔVV +2 dB' },
          { y: 3, label: 'ΔVH +3 dB' },
        ]}
      />
      {hasDerived && (
        <>
          <LineChart
            title="Cross-pol ratio VH − VV (dB)"
            series={lake.series}
            keys={[{ k: 'ratio', color: '#c2517d' }]}
            height={130}
          />
          <LineChart
            title="VV texture — within-polygon interquartile range (dB)"
            series={lake.series}
            keys={[{ k: 'iqr', color: '#38618c' }]}
            height={130}
          />
        </>
      )}
      <div className="legend">
        {Object.entries(LABEL_TEXT).map(([k, v]) => (
          <span key={k} className="legend-item">
            <span className="swatch" style={{ background: LABEL_COLORS[k] }} /> {v}
          </span>
        ))}
      </div>
      <p className="fineprint">
        Freeze candidate = ΔVH ≥ +3 dB and ΔVV ≥ +2 dB vs the lake's own October
        baseline on the same track; frozen = two consecutive candidate passes.
        Chips are the Sentinel-1 RTC renderings the medians above were computed
        from (prototype-lake chips show the eroded core the prototype analyzed;
        other lakes show the full polygon).
      </p>
    </div>
  );
}
