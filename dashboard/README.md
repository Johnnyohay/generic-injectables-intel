# Public dashboard

The card dashboard published at https://claude.ai/artifact/AFdB1etpKEoYsA7J7cM8HE.

- `index.html`: the page (overview, opportunities, shortages, competition, world, signals, method).
- `build_data.py`: read-only export of the engine's BigQuery tables (dataset `intel`) into `data/*.json`.
  Needs the service account key at `~/.config/generic-injectables-intel/sa.json` (kept outside the repo).
  Run: `.venv/bin/python dashboard/build_data.py`
- `build_world.py`: one-off. Natural Earth 110m countries (public domain) to `data/world.json` (map shapes)
  and `config/countries.json` (the list the AI analyst checks its country tags against).
  Run: `python3 dashboard/build_world.py <ne_110m_admin_0_countries.geojson> .`
- `data/`: the copy of the run the page shows (here: the Dec 13 run). The page does not update by itself.
