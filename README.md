# opendatapipeline

Private source repository for building the public [open-matchday](https://github.com/oladeeayo/open-matchday) CSV dataset. This repository contains the fetchers, merge logic, validation, and scheduled GitHub Actions workflow. The public repository keeps the generated data and its reader-facing documentation, not this build pipeline.

## Daily publishing

The workflow runs daily at 00:00 UTC and can also be started manually from **Actions → Daily data build and publish → Run workflow**. It builds and validates the dataset here, then syncs generated CSVs and the generated league index into `open-matchday`. It preserves `data/README.md` and the unrelated `data/harry-kane/` directory in the public repository.

### Publishing credential (already configured)

Cross-repository publishing uses a **deploy key**: an SSH key whose public half is registered as a write-enabled deploy key on `open-matchday`, with the private half stored as the repository secret `OPEN_MATCHDAY_DEPLOY_KEY`. The enable flag is the Actions variable `OPEN_MATCHDAY_PUBLISH_ENABLED` (`true`).

To rotate: generate a new `ssh-keygen -t ed25519` pair, replace the deploy key on `open-matchday`, and update the secret with `gh secret set OPEN_MATCHDAY_DEPLOY_KEY --repo oladeeayo/opendatapipeline < keyfile`.

## Local run

Requires Python 3.10 or later; the pipeline uses only the Python standard library.

```bash
python build.py
python odds_build.py
python scripts/gen_index.py
python scripts/check_data.py
```

To limit a local build to selected competitions:

```bash
python build.py --only ENG_1_premier-league GER_1_bundesliga
```

`data/` and the FotMob response cache are generated locally and are not tracked in this private repository. The CSV schema, usage notes, and provider disclaimer remain documented in the public repository.

## Pre-match odds (`odds_build.py`)

`odds_build.py` adds Flashscore pre-match prices for every competition this pipeline publishes that Flashscore also carries. Competitions it does not carry (or whose names do not match a league in `leagues.py`) are simply skipped and their folders are left exactly as `build.py` wrote them, so the step is safe to run over the whole tree every day.

```bash
python odds_build.py                       # every league in data/
python odds_build.py --only ENG_1_premier-league UEFA_1_champions-league
python odds_build.py --days 21             # default 14
python odds_build.py --full-time-only      # 1X2/totals only, drop 1H/2H
python odds_build.py --refresh             # ignore the local payload cache
```

Per league folder it writes:

| File | Contents |
| --- | --- |
| `odds_fixtures_<season>.csv` | upcoming fixture joined to its `match_id`, event id, kickoff (UTC) and best 1X2 / BTTS / over-2.5 prices |
| `odds_1x2_<season>.csv` | full-time 1X2, one row per bookmaker, current and opening prices |
| `odds_markets_<season>.csv` | every market Flashscore shows, every scope (`full_time`, `first_half`, `second_half`) — 1X2, double chance, over/under with lines, BTTS, draw no bet, Asian/European handicap, odd/even, half-time/full-time |
| `over25_<season>.csv` | next round only: Poisson `p_over25`, best price, EV, and whether it clears the 60% bar |

Three bookmakers are kept: **bet365**, **Betway** and **Betano** (`BOOKMAKERS` in `flashscore_client.py`; every other bookmaker in the feed is dropped). Odds are joined to fixtures by league, date (±1 day) and team-name similarity; home/away come from Flashscore's event-participant ids, never from the odds array order, because bookmakers order selections differently.

`over25_<season>.csv` is a check, not a tip: the model is a venue-adjusted Poisson fit on that league's `results_<season>.csv` (two shrinkage priors, the more conservative of the two is reported). Treat `clears_bar` as "the model is above 60%", never as a guarantee.

Raw payloads are cached in `.cache/flashscore/` (gitignored) so a re-run is cheap; `--refresh` re-downloads from Flashscore.
