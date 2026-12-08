import meta from '../data/meta.json';

const cards = [
  {
    href: '#/valhalla',
    title: 'McKean Lakes Snowpack',
    desc: 'Sentinel-2 snow cover for the McKean Lakes basin, Valhalla Provincial Park, BC — every acquisition since the start of November, optical and radar.',
    meta: `Latest scene ${meta.mckean.latest.optical_date} · basin snow ${meta.mckean.latest.basin_snow_pct}% (as of ${meta.mckean.latest.basin_snow_date}) · snapshot ${meta.mckean.generated_at.slice(0, 10)}`,
  },
  {
    href: '#/morrell',
    title: 'Morrell Mountain Snowpack',
    desc: 'Sentinel-2 snow cover around Morrell Mountain, Swan Range, Montana — same pipeline as McKean, summit-area snow and snowline per scene.',
    meta: `Latest scene ${meta.morrell.latest.optical_date} · basin snow ${meta.morrell.latest.basin_snow_pct}% (as of ${meta.morrell.latest.basin_snow_date}) · snapshot ${meta.morrell.generated_at.slice(0, 10)}`,
  },
  {
    href: '#/lake-ice',
    title: 'Helena Lake Ice',
    desc: 'Ice status of every Overture water polygon ≥ 10,000 m² within 150 km of Helena, MT — Sentinel-1 radar backscatter against each polygon\u2019s own October baseline, cross-checked with Sentinel-2 optical.',
    meta: `${meta.helena.n_polygons} polygons · SAR data as of ${meta.helena.generated_for_date}`,
  },
];

export default function Home() {
  return (
    <div className="home">
      <h1>Satellite Imagery</h1>
      <p className="lede">
        Static published outputs from three Sentinel monitoring projects. All processing
        runs on Muse's infrastructure; the code and runbooks live in this repository,
        and these pages are regenerated from the project snapshots.
      </p>
      <div className="card-grid">
        {cards.map((c) => (
          <a key={c.href} className="card" href={c.href}>
            <h2>{c.title}</h2>
            <p>{c.desc}</p>
            <p className="card-meta">{c.meta}</p>
            <span className="card-link">Open dashboard →</span>
          </a>
        ))}
      </div>
    </div>
  );
}
