import { useEffect, useRef, useState } from 'react';

function fmtPct(v) {
  return v === null || v === undefined ? '—' : `${v}%`;
}
function fmtM(v) {
  return v === null || v === undefined ? '—' : `${Number(v).toLocaleString()} m`;
}

function Panel({ title, src, note }) {
  return (
    <figure className="panel">
      <figcaption>{title}</figcaption>
      {src ? (
        <img src={src} alt={title} loading="lazy" />
      ) : (
        <div className="panel-empty">{note || 'No image for this acquisition'}</div>
      )}
    </figure>
  );
}

export default function SnowView({ data, title, subtitle }) {
  const entries = data.entries;
  const [idx, setIdx] = useState(entries.length - 1);
  const [playing, setPlaying] = useState(false);
  const timer = useRef(null);

  useEffect(() => {
    if (!playing) return undefined;
    timer.current = setInterval(() => {
      setIdx((i) => (i + 1) % entries.length);
    }, 1400);
    return () => clearInterval(timer.current);
  }, [playing, entries.length]);

  const e = entries[idx];
  const latest = data.latest;
  const isRadar = e.kind === 'radar';

  return (
    <div className="snow-view">
      <h1>{title}</h1>
      <p className="lede">{subtitle}</p>

      <div className="chips">
        <div className="chip">
          <span className="chip-label">Latest usable basin snow</span>
          <span className="chip-value">
            {fmtPct(latest.basin_snow_pct)} <small>as of {latest.basin_snow_date}</small>
          </span>
        </div>
        <div className="chip">
          <span className="chip-label">Snowline</span>
          <span className="chip-value">{fmtM(latest.snowline_m)}</span>
        </div>
        <div className="chip">
          <span className="chip-label">Latest scene</span>
          <span className="chip-value">{latest.optical_date}</span>
        </div>
        <div className="chip">
          <span className="chip-label">Acquisitions</span>
          <span className="chip-value">{entries.length}</span>
        </div>
      </div>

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
          max={entries.length - 1}
          step={1}
          value={idx}
          onChange={(ev) => {
            setPlaying(false);
            setIdx(Number(ev.target.value));
          }}
          aria-label="Scrub acquisitions"
        />
        <span className="scrub-count">
          {idx + 1} / {entries.length}
        </span>
      </div>

      <div className="readout">
        <span className="readout-date">{e.date}</span>
        <span className={`kind-tag ${isRadar ? 'radar' : 'optical'}`}>
          {isRadar ? 'Sentinel-1 radar' : 'Optical'}
        </span>
        {e.satellite && <span>{e.satellite}</span>}
        {e.orbit && <span>Orbit {e.orbit}</span>}
        {e.time_utc && <span>{e.time_utc} UTC</span>}
        <span>
          Basin snow <strong>{fmtPct(e.basin_snow_pct)}</strong>
        </span>
        <span>
          Snowline <strong>{fmtM(e.snowline_m)}</strong>
        </span>
        {e.visible_pct !== null && e.visible_pct !== undefined && (
          <span>
            Visible <strong>{fmtPct(e.visible_pct)}</strong>
          </span>
        )}
      </div>

      <div className="panels">
        <Panel title="True colour" src={e.img_tc} note={isRadar ? 'Radar acquisition — no optical panels' : 'No true-colour panel'} />
        <Panel title="SWIR (B12/B8A/B4)" src={e.img_swir} note={isRadar ? 'Radar acquisition — no optical panels' : 'No SWIR panel'} />
        <Panel
          title={isRadar ? 'Sentinel-1 SAR' : 'NDSI snow'}
          src={e.img}
          note="No image for this acquisition"
        />
      </div>

      <p className="fineprint">
        Every acquisition is processed — all satellites, both orbits — including cloudy
        days; a scene with no usable snow reading still appears in the scrubber. Snapshot
        generated {data.generated_at.replace('T', ' ').slice(0, 16)} UTC · {data.area}.
      </p>
    </div>
  );
}
