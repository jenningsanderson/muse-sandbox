import { useEffect, useState, lazy, Suspense } from 'react';
import Home from './components/Home.jsx';

// Lazy so each dashboard's (large) data file lands in its own chunk.
const McKeanView = lazy(() => import('./views/McKeanView.jsx'));
const MorrellView = lazy(() => import('./views/MorrellView.jsx'));
const LakeIceView = lazy(() => import('./components/LakeIceView.jsx'));
const LakeDetail = lazy(() => import('./components/LakeDetail.jsx'));

function routeFromHash() {
  const h = window.location.hash.replace(/^#/, '');
  if (h.startsWith('/valhalla')) return { route: 'valhalla' };
  if (h.startsWith('/morrell')) return { route: 'morrell' };
  const m = h.match(/^\/lake-ice\/(.+)$/);
  if (m) return { route: 'lake-detail', lakeId: decodeURIComponent(m[1]) };
  if (h.startsWith('/lake-ice')) return { route: 'lake-ice' };
  return { route: 'home' };
}

export default function App() {
  const [{ route, lakeId }, setParsed] = useState(routeFromHash);

  useEffect(() => {
    const onChange = () => {
      setParsed(routeFromHash());
      window.scrollTo(0, 0);
    };
    window.addEventListener('hashchange', onChange);
    return () => window.removeEventListener('hashchange', onChange);
  }, []);

  return (
    <div className="app">
      <header className="topbar">
        <a className="brand" href="#/">
          <span className="brand-mark">◈</span> muse-sandbox
          <span className="brand-sub">satellite imagery</span>
        </a>
        <nav className="topnav">
          <a href="#/valhalla" className={route === 'valhalla' ? 'active' : ''}>McKean Lakes</a>
          <a href="#/morrell" className={route === 'morrell' ? 'active' : ''}>Morrell Mountain</a>
          <a href="#/lake-ice" className={route === 'lake-ice' || route === 'lake-detail' ? 'active' : ''}>Helena Lake Ice</a>
        </nav>
      </header>

      <main>
        <Suspense fallback={<div className="loading">Loading data…</div>}>
          {route === 'home' && <Home />}
          {route === 'valhalla' && <McKeanView />}
          {route === 'morrell' && <MorrellView />}
          {route === 'lake-ice' && <LakeIceView />}
          {route === 'lake-detail' && <LakeDetail key={lakeId} lakeId={lakeId} />}
        </Suspense>
      </main>

      <footer className="footer">
        Processing runs on Muse's infrastructure; this site is a static snapshot of the
        pipeline outputs, rebuilt and republished when the data refreshes. Imagery:
        Copernicus Sentinel-1 / Sentinel-2 via Microsoft Planetary Computer. Lake
        polygons: Overture Maps base theme.
      </footer>
    </div>
  );
}
