import SnowView from '../components/SnowView.jsx';
import data from '../data/morrell.json';

export default function MorrellView() {
  return (
    <SnowView
      data={data}
      title="Morrell Mountain Snowpack"
      subtitle="Morrell Mountain, Swan Range, Montana (summit 47.20494°N, −113.35563°W, 2,473 m). Sentinel-2 snow cover, NDSI + snowline — the McKean pipeline pointed at the Swan Range."
    />
  );
}
