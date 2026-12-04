# Shelter Swipe (proof of concept)

A swipe-style way to browse adoptable dogs from several Bay Area shelters,
starting with Muttville and SF SPCA.

## How it fits together

| Part | What it does |
|---|---|
| `scraper/scrape.py` | Builds `data/pets.json`: Muttville's dogs scraped live, plus any snapshots in `data/manual/`. Keeps each dog's full record (every fact on its page, full story, full page text, all photo URLs), downloads up to 4 photos per dog to `photos/`, and moves dogs that disappear to `data/departed.json` with first/last-seen dates. |
| `.github/workflows/scrape.yml` | Runs the scraper every 6 hours (and on demand) and commits the results. |
| `data/manual/` | Hand-captured snapshots for shelters whose sites block automated access. SF SPCA's site is behind a Cloudflare "verify you are human" check, so its dogs come from a roster export (`sfspca_roster_YYYY-MM-DD.csv`) until SPCA shares a data feed. The newest export is used. |
| `web/index.html` | The app. It reads `pets.json` and the photos next to it. There's no backend; likes and passes are saved in the browser. |

## Record format (`data/pets.json`)

Each pet has normalized fields the app uses (`uid`, `source`, `name`, `sex`,
`age_months`, `weight_lbs`, `size`, `breed`, `location`, `tags`, `photos`),
plus the full source record: `details` (every label and value found on the
page or in the export), `story` (full bio), `page_text`, `photo_urls`, `meta`,
`first_seen` and `last_seen`.

## Run it locally

    pip install -r scraper/requirements.txt
    python scraper/scrape.py --out .
    cp data/pets.json web/ && cp -r photos web/
    cd web && python -m http.server 8000
