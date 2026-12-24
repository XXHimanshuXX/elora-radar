# ELORA Radar

**What the internet is warming to — an hourly, zero-budget signal ledger.**

👉 **Live:** [xxhimanshuxx.github.io/elora-radar](https://xxhimanshuxx.github.io/elora-radar/)

Most aggregators give you volume. ELORA Radar gives you a reading. Every hour it reads seven public feeds across the builder / researcher / practitioner web, scores every item on one comparable 0–100 heat scale, and publishes a single static dashboard. No API keys, no servers, no tracking, no subscriptions, no LLM-written summaries.

![ELORA Radar desktop](docs/assets/desktop.png)

<p align="center"><img src="docs/assets/mobile.png" alt="ELORA Radar on a phone" width="300"></p>

## The read, in plain terms

- **Ledger** — every signal ranked by blended heat. Rank 01 is the hottest item of the sweep. Search, filter by feed, sort by heat / freshness / movers, and page through the full list.
- **Movers** — biggest rank gainers and fallers since the previous sweep. New items are marked so a fresh face isn't mistaken for a surge.
- **Source health** — items, top and median heat per feed, plus a sparkline of item counts across stored runs.
- **Pulse & wire** — a small history chart, and a strip of up to 26 recent AI/LLM headlines from Google News, kept beside the index and clearly outside it: headlines are unscored, carry only outlet and age, and never enter the ranking. Reddit is deliberately absent (its public API needs credentials and its voting is easily gamed).
- **Methodology** — the whole formula, printed on the page.

## Seven sources

| Feed | What it measures (raw engagement) | Source cap | Window | Access |
| --- | --- | --- | --- | --- |
| Hacker News | points + 2× comments | 1,500 | item age | Public Firebase API (top 70 stories) |
| GitHub Trending | stars gained today | 2,500 | "today" (no item age) | Public trending page |
| GitHub Rising | stars in first 30 days | 45,000 | item age | Public GitHub search API (`created:>30d stars:>150`) |
| Hugging Face Models | trending score (falls back to likes) | 2,200 | item age | Public HF API |
| Hugging Face Papers | upvotes + 0.5× comments | 60 | item age | Public HF API |
| dev.to | reactions + 2× comments | 500 | item age | Public dev.to API (`tag=ai`, top 7 days) |
| Lobsters | score + 2× comments | 200 | item age | Public Lobsters JSON |

Each feed is isolated: if one endpoint is dead or rate-limited, it is reported offline and the other six still publish. The optional `GITHUB_TOKEN` only raises GitHub API rate limits.

## How the heat index works

For every item:

```
reach      = min(100, 100 × ln(1 + raw) / ln(1 + cap))    log-scaled, capped per feed
recency    = 1.0 up to 12 h old, decaying linearly to 0.72 at 96 h
             (no item age — GitHub Trending — stays at 1.0)
absolute   = reach × recency
standing   = 100 × (n − index) / n     position inside its own feed
score      = round(0.5 × absolute + 0.5 × standing, 1)    the heat shown in the ledger
```

Deltas are computed against the previous snapshot: `rank_delta` (positive = climbing), `score_delta`, and `is_new` for items seen for the first time.

### What the numbers are not

A heat score is a reading of attention across public engagement signals — **not** a forecast, quality judgment, or scientific sample. Rankings shift as feeds reorder and as engagement ages. Treat the index as a lens, not a verdict.

## Data

All data lives in `docs/data/`:

| File | Contents |
| --- | --- |
| `radar.json` | Current snapshot: `generated_at`, `items[]` (each scored item with `rank`, `score`, `source`, engagement `metrics`, `hours`, deltas, `is_new`), `sources[]` health, `by_source`, `wire[]` unscored headlines, `stats` |
| `history.json` | Compact per-run history (`HISTORY_KEEP = 240` runs): item count, live sources, per-feed counts, and the top 30 items per run — used for sparklines and mover deltas |
| `days/YYYY-MM-DD.json` | First snapshot of each calendar day (`DAYS_KEEP = 45` kept) |

`radar.json` and `history.json` are rewritten every run; day files are added once per day. History stores only the top 30 per run — it is a trend record, not a full archive. The dashboard reads these files directly from the same static site.

## Architecture

```
GitHub Actions cron (hourly, minute 7)
  └─ scripts/collect.py  (Python 3.12, stdlib only — a few seconds, ~9 s early run)
        └─ fetch 7 sources → score → write docs/data/*.json
        └─ commit snapshot to main (bot identity, up to 3 push attempts)
  └─ deploy job: upload docs/ → GitHub Pages
```

The `deploy` job checks out `main` fresh, so it always publishes the snapshot the bot just committed.

- **`scripts/collect.py`** — single-file collector, standard library only.
- **`docs/index.html`** — single-file dashboard: inline CSS, vanilla JS, embedded fonts (Instrument Serif, Instrument Sans, JetBrains Mono — SIL Open Font License, via Fontsource). No build step, no external requests; works offline from disk.
- **`.github/workflows/radar.yml`** — hourly cron at minute 7, manual dispatch, and pushes touching `scripts/**`, `docs/index.html`, or the workflow itself. The collector, caps and recency constants live in `scripts/collect.py`.

### Why $0

Everything runs on GitHub's free tier: public-repo Actions minutes and Pages hosting. All seven sources are public endpoints that need no API key. The only optional secret is the automatically provided `GITHUB_TOKEN`, used to raise rate limits. There is nothing to buy, renew, or patch.

## Fork and customise

1. Fork the repo.
2. Edit `SOURCES`, the per-feed `cap` values and source functions in `scripts/collect.py`; tune the scoring in `heat()` / `recency_factor()`; adjust the caps and scoring in `docs/index.html` only if you change the contract.
3. **Settings → Pages → Source: GitHub Actions.**
4. Run `python scripts/collect.py` locally to regenerate data, and preview with `python -m http.server -d docs 8000`. (Opening `docs/index.html` directly also works for the dashboard, but the data fetch needs `http://`.)

The workflow runs on schedule, on manual dispatch, and on pushes that touch the collector, the dashboard, or the workflow itself (data commits are excluded so bot commits cannot retrigger the loop).

## Roadmap

- More feeds behind the same scoring contract (with honest per-feed caps).
- Configurable watchlists and a compact JSON feed for downstream tools.
- Optional archive export for longer-term trend analysis.

## License & disclaimer

MIT — see [LICENSE](LICENSE).

ELORA Radar is an independent project. It is not affiliated with, endorsed by, or sponsored by GitHub, Hacker News, Hugging Face, dev.to, Lobsters, or any outlet in the wire strip. All item titles, links, and metrics belong to their respective owners. Wire headlines are shown unscored and are excluded from the heat index. Fonts are licensed under the SIL Open Font License.
