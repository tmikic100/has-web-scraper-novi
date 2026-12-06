# Website (`docs/`)

Plain HTML + jQuery + Bootstrap, no build step. GitHub Pages serves the folder
as it is.

## Pages

| Page | Shows | API |
|---|---|---|
| `index.html` | home: search mode preference, links | — |
| `pages/athleteCareer.html` | one row per event, one column per year, PB | `/athletes/{id}/career` |
| `pages/athleteSingleYear.html` | one season: season best per event, each race expandable | `/athletes/{id}/{year}` |
| `pages/clubStatistics.html` | a club's WA-points ranking for a season; loads on its own, reloads when the year changes | `/clubs/{club}/statistics` |
| `pages/clubRecords.html` | club records: loads all tables at once, then switches sex / category / outdoor-indoor tabs instantly | `/clubs/{club}/records/all` |
| `pages/admin.html` | login, club visibility, preview; **local testing only** | `/admin/*` |

Each page in `pages/` loads `templates/navbar.html` into `#navbar`; `index.html`
has its own copy of the navbar (different relative links), so change both. Outdoor and indoor
("Dvorana") are shown as separate tabs or sections, the way has.hr separates
them.

## Shared JS (`docs/js/`)

| File | Purpose |
|---|---|
| `config.js` | `LOCAL_TESTING` (opened from localhost) and `API_BASE_URL` (local API or Railway); shows `.local-only` elements like the Admin link when testing locally |
| `data-cache.js` | `getDataVersion()` (for `?v=` cacheable requests); athlete/club lists cached in localStorage until the data version or shown clubs change; the admin preview cookie + banner; the search-mode preference |
| `search-input.js` | search box in "dropdown" (autocomplete) or "classic" (button + list) mode |
| `render-table.js` | DataTables setup and the "Download Excel" button |
| `discipline-order.js` | has.hr's event order; a copy of `discipline_sort_key` in `app/api.py` |
| `autocomplete.js`, `*.min.js` | third-party libraries (don't edit) |

Styles: `css/theme.css` (site), `css/navbar.css`, plus Bootstrap.

## Running it locally

```
python -m tools.serve_docs 8080      # http://127.0.0.1:8080, caching off
uvicorn app.api:app --reload         # the API it talks to on :8000
```
