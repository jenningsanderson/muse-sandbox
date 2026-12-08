import SnowView from '../components/SnowView.jsx';
import data from '../data/mckean.json';

export default function McKeanView() {
  return (
    <SnowView
      data={data}
      title="McKean Lakes Snowpack"
      subtitle="McKean Lakes basin, Valhalla Provincial Park, British Columbia (49.817°N, 117.819°W; lakes ~2,075–2,100 m). Sentinel-2 snow cover, NDSI + snowline, with Sentinel-1 radar fill-ins."
    />
  );
}
