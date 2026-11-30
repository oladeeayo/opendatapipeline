#!/usr/bin/env python3
"""Collect Flashscore pre-match odds and model the next round's over 2.5 goals.

Reads   <data-root>/<league>/fixtures_<season>.csv   (the fixtures already built)
        <data-root>/<league>/results_<season>.csv   (played matches, for the model)
Writes  <data-root>/<league>/odds_fixtures_<season>.csv   upcoming fixture + match id
        <data-root>/<league>/odds_1x2_<season>.csv        1X2, one row per bookmaker
        <data-root>/<league>/odds_markets_<season>.csv    every market and scope
        <data-root>/<league>/over25_<season>.csv          next round, P(over 2.5)

Only leagues the registry knows *and* Flashscore carries get files; anything
else is left exactly as it was. Every bookmaker and every market Flashscore
returns is kept (Bet365/Betway/Betano are normalised to short labels); restrict
the archive with `--bookmakers bet365` or `ODDS_BOOKMAKERS=` if needed.

Usage:
    python odds_build.py                       # all leagues in data/
    python odds_build.py --only ENG_1_premier-league UEFA_1_champions-league
    python odds_build.py --days 21 --full-time-only --refresh
    python odds_build.py --data-root ../open-matchday/data   # publish-ready tree
"""
from __future__ import annotations

import argparse
import csv
import difflib
import math
import os
import re
import sys
import time
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import flashscore_client as fs

MIN_SIM = 0.72
K_LIGHT, K_HEAVY = 4.0, 8.0
CARD_MIN = 0.60          # the over-2.5 card bar

FIX_COLS = ["gw", "date", "time", "home", "away", "match_id", "event_id",
            "kickoff_utc", "n_books", "home_odds", "draw_odds", "away_odds",
            "btts_yes", "over25", "over25_book", "update_utc"]
X12_COLS = ["match_id", "event_id", "bookmaker", "home", "draw", "away",
            "home_open", "draw_open", "away_open"]
MKT_COLS = ["match_id", "event_id", "bookmaker", "market", "scope", "line",
            "selection", "selection_index", "odds", "odds_open"]
O25_COLS = ["gw", "date", "time", "home", "away", "match_id", "p_over25",
            "price_over25", "bookmaker", "ev", "clears_bar"]

SYNONYMS = {"utd": "united", "ath": "athletic", "dep": "deportivo",
            "atl": "atletico", "munchen": "munich", "psg": "paris saint germain",
            "gladbach": "monchengladbach", "wolves": "wolverhampton",
            "inter": "internazionale", "st": "saint", "spurs": "tottenham",
            "qpr": "queens park rangers", "nottm": "nottingham",
            "mancity": "manchester city", "manutd": "manchester united",
            "westbrom": "west bromwich albion", "brighton": "brighton",
            "newcastle": "newcastle", "sheff": "sheffield"}
STOP = {"fc", "cf", "sc", "ac", "afc", "as", "ss", "ssc", "cd", "ud", "rc",
        "club", "de", "of", "the", "calcio", "1900", "1904", "1899", "07",
        "05", "04", "09", "1", "2", "b"}


# ----------------------------------------------------------------- helpers ----
def norm(name: str) -> str:
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ").replace("'", "")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(SYNONYMS.get(t, t) for t in s.split() if t and t not in STOP)


def _covered(short: set[str], long: set[str]) -> float:
    """Share of `short`'s tokens that appear in `long`, abbreviations allowed
    ("man" -> "manchester", "nottm" -> "nottingham")."""
    if not short:
        return 0.0
    hits = 0
    for t in short:
        for w in long:
            if (t == w or (len(t) >= 3 and w.startswith(t))
                    or (len(w) >= 3 and t.startswith(w))):
                hits += 1
                break
    return hits / len(short)


def sim(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    return max(_covered(ta, tb), _covered(tb, ta),
               difflib.SequenceMatcher(None, a, b).ratio() * 0.9)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write_csv(path: Path, cols: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows({c: r.get(c, "") for c in cols} for r in rows)


def fnum(v) -> float | None:
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------- over-2.5 model --
def poisson_over(lam: float, line: float = 2.5) -> float:
    """P(total > line) for a Poisson count with mean `lam`."""
    lam = max(float(lam), 1e-9)
    k_max = int(math.floor(line))
    tail = sum(math.exp(-lam) * lam ** k / math.factorial(k) for k in range(k_max + 1))
    return max(0.0, min(1.0, 1.0 - tail))


def shrink(rate: float, n: float, base: float, k: float) -> float:
    if n <= 0:
        return base
    return (rate * n + base * k) / (n + k)


def league_model(results: list[dict], k: float) -> dict:
    """Venue base rates and per-team multipliers, shrunk toward the league."""
    played = [r for r in results
              if fnum(r.get("ft_home")) is not None and fnum(r.get("ft_away")) is not None]
    if not played:
        return {}
    mu_h = sum(fnum(r["ft_home"]) for r in played) / len(played)
    mu_a = sum(fnum(r["ft_away"]) for r in played) / len(played)
    agg: dict[str, dict] = defaultdict(lambda: dict(nh=0, gh=0, ch=0, na=0, ga=0, ca=0))
    for r in played:
        h, a = r["home"], r["away"]
        gh, ga = fnum(r["ft_home"]), fnum(r["ft_away"])
        agg[h]["nh"] += 1; agg[h]["gh"] += gh; agg[h]["ch"] += ga
        agg[a]["na"] += 1; agg[a]["ga"] += ga; agg[a]["ca"] += gh

    teams = {}
    for team, s in agg.items():
        att_h = shrink(s["gh"] / s["nh"], s["nh"], mu_h, k) / mu_h if s["nh"] else 1.0
        def_h = shrink(s["ch"] / s["nh"], s["nh"], mu_a, k) / mu_a if s["nh"] else 1.0
        att_a = shrink(s["ga"] / s["na"], s["na"], mu_a, k) / mu_a if s["na"] else 1.0
        def_a = shrink(s["ca"] / s["na"], s["na"], mu_h, k) / mu_h if s["na"] else 1.0
        teams[team] = dict(att_h=att_h, def_h=def_h, att_a=att_a, def_a=def_a)
    return dict(mu_h=mu_h, mu_a=mu_a, teams=teams)


def fixture_lambdas(model: dict, home: str, away: str) -> tuple[float, float]:
    t = model["teams"]
    h = t.get(home, dict(att_h=1, def_h=1, att_a=1, def_a=1))
    a = t.get(away, dict(att_h=1, def_h=1, att_a=1, def_a=1))
    lh = model["mu_h"] * h["att_h"] * a["def_a"]
    la = model["mu_a"] * a["att_a"] * h["def_h"]
    return lh, la


def over25(model: dict, home: str, away: str) -> float:
    """P(over 2.5) at the lower of the two priors — the conservative read."""
    p = []
    for k in (K_LIGHT, K_HEAVY):
        m = model.get(k)
        if not m:
            continue
        lh, la = fixture_lambdas(m, home, away)
        p.append(poisson_over(lh + la))
    return min(p) if p else float("nan")


# ------------------------------------------------------------------- joining --
def match_fixtures(venue_rows: list[dict], repo_rows: list[dict]) -> dict[int, dict]:
    """Flashscore fixture index -> repo fixture row (same league, ±1 day, name sim).

    Greedy best-score-first so two similar fixtures on one day cannot claim the
    same repo row.
    """
    candidates = []
    for i, fx in enumerate(venue_rows):
        kick = fx["kickoff"].date()
        for j, row in enumerate(repo_rows):
            try:
                d = date.fromisoformat(row.get("date", ""))
            except ValueError:
                continue
            if abs((d - kick).days) > 1:
                continue
            score = min(sim(fx["home"], row.get("home", "")),
                        sim(fx["away"], row.get("away", "")))
            if score >= MIN_SIM:
                candidates.append((score, i, j))
    out: dict[int, dict] = {}
    used: set[int] = set()
    for score, i, j in sorted(candidates, reverse=True):
        if i in out or j in used:
            continue
        out[i] = repo_rows[j]
        used.add(j)
    return out


# ---------------------------------------------------------------------- main ---
def build(data_root: Path, season: str, days: int, only: list[str] | None,
          refresh: bool, full_time_only: bool, max_events: int) -> int:
    """Collect every league's upcoming odds; bookmaker scope comes from
    flashscore_client (all books by default)."""
    from leagues import BY_FOLDER

    folders = sorted(p.name for p in data_root.iterdir() if p.is_dir())
    if only:
        folders = [f for f in folders if f in only]
    registry = fs.build_registry([BY_FOLDER[f] for f in folders if f in BY_FOLDER])
    mapped = {f for entries in registry.values() for _, f in entries}
    print(f"leagues on disk: {len(folders)} | known to Flashscore mapping: {len(mapped)}")

    print("fetching Flashscore fixtures ...")
    upcoming = fs.fetch_upcoming(days=days, registry=registry)
    by_league: dict[str, list[dict]] = defaultdict(list)
    for fx in upcoming:
        by_league[fx["league"]].append(fx)
    print(f"  {len(upcoming)} upcoming fixtures in {len(by_league)} leagues")

    if max_events and len(upcoming) > max_events:
        print(f"  capping odds fetches at {max_events} events")
        keep = set()
        for fx in upcoming[:max_events]:
            keep.add(fx["event_id"])
        by_league = {lg: [f for f in lg_fx if f["event_id"] in keep]
                     for lg, lg_fx in by_league.items()}

    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    odds_left = 0
    written = 0
    for folder in folders:
        lg_fx = by_league.get(folder, [])
        if not lg_fx:
            continue                     # nothing from Flashscore: leave the folder alone
        base = data_root / folder
        repo_fx = read_csv(base / f"fixtures_{season}.csv")
        if not repo_fx:
            continue
        mapping = match_fixtures(lg_fx, repo_fx)
        if not mapping:
            continue

        fx_rows, x12_rows, mkt_rows = [], [], []
        for i, repo_row in mapping.items():
            fx = lg_fx[i]
            try:
                x12, markets = fs.fetch_odds(fx, refresh=refresh,
                                             all_scopes=not full_time_only)
            except Exception as exc:  # noqa: BLE001 - keep the run going
                print(f"  ! {fx['league']} {fx['home']} v {fx['away']}: {exc}")
                continue
            match_id = fx["match_id"]
            for r in x12:
                r["match_id"] = match_id
            for r in markets:
                r["match_id"] = match_id
            x12_rows += x12
            mkt_rows += markets

            prices: dict[tuple, tuple[float, str]] = {}
            for r in markets:
                if r["odds"] in ("", None) or r.get("scope") != "full_time":
                    continue
                key = (r["market"], str(r["line"]), r["selection"])
                price = float(r["odds"])
                if key not in prices or price > prices[key][0]:
                    prices[key] = (price, r["bookmaker"])
            # best price per 1X2 outcome across every kept book (was: whichever
            # book happened to come first, which is meaningless without a filter)
            best_12 = {}
            for r in x12:
                for k in ("home", "draw", "away"):
                    v = fnum(r.get(k))
                    if v is None or v <= 1:
                        continue
                    if k not in best_12 or v > best_12[k][0]:
                        best_12[k] = (v, r["bookmaker"])
            btts = prices.get(("both_teams_to_score", "", "yes"))
            over = prices.get(("over_under", "2.5", "over"))
            fx_rows.append({
                "gw": repo_row.get("gw", ""), "date": repo_row.get("date", ""),
                "time": repo_row.get("time", ""), "home": repo_row.get("home", ""),
                "away": repo_row.get("away", ""), "match_id": match_id,
                "event_id": fx["event_id"],
                "kickoff_utc": fx["kickoff"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                "n_books": len({r["bookmaker"] for r in x12}),
                "home_odds": best_12.get("home", ("", ""))[0],
                "draw_odds": best_12.get("draw", ("", ""))[0],
                "away_odds": best_12.get("away", ("", ""))[0],
                "btts_yes": "" if not btts else btts[0],
                "over25": "" if not over else over[0],
                "over25_book": "" if not over else over[1],
                "update_utc": stamp,
            })

        if not fx_rows:
            continue
        write_csv(base / f"odds_fixtures_{season}.csv", FIX_COLS, fx_rows)
        write_csv(base / f"odds_1x2_{season}.csv", X12_COLS, x12_rows)
        write_csv(base / f"odds_markets_{season}.csv", MKT_COLS, mkt_rows)

        # ---- next round over 2.5 -------------------------------------------
        results = read_csv(base / f"results_{season}.csv")
        if results:
            model = {k: league_model(results, k) for k in (K_LIGHT, K_HEAVY)}
            if model[K_LIGHT]:
                gws = [int(r["gw"]) for r in fx_rows if str(r.get("gw", "")).isdigit()]
                if gws:
                    gw = min(gws)
                    pool = [r for r in fx_rows
                            if str(r.get("gw", "")).isdigit() and int(r["gw"]) == gw]
                    rows = []
                    for r in pool:
                        p = over25(model, r["home"], r["away"])
                        if not math.isfinite(p):
                            continue
                        price = fnum(r.get("over25"))
                        ev = (p * price - 1) if price else None
                        rows.append(dict(
                            gw=gw, date=r["date"], time=r["time"], home=r["home"],
                            away=r["away"], match_id=r["match_id"],
                            p_over25=f"{p:.4f}",
                            price_over25="" if price is None else f"{price:.2f}",
                            bookmaker=str(r.get("over25_book", "")),
                            ev="" if ev is None else f"{ev:+.4f}",
                            clears_bar="yes" if p >= CARD_MIN else "no",
                        ))
                    if rows:
                        write_csv(base / f"over25_{season}.csv", O25_COLS, rows)
        written += 1
        odds_left = len(folders) - written

    print(f"\nleagues written: {written} | left untouched (no Flashscore data): "
          f"{len(folders) - written}")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", default="data")
    ap.add_argument("--season", default="2627")
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--refresh", action="store_true", help="ignore .cache/flashscore")
    ap.add_argument("--full-time-only", action="store_true")
    ap.add_argument("--max-events", type=int, default=0)
    ap.add_argument("--bookmakers", nargs="*", default=None,
                    help="keep only these book labels; default keeps every book Flashscore returns")
    args = ap.parse_args(argv[1:])

    if args.bookmakers:
        fs.set_bookmakers(args.bookmakers)

    root = Path(args.data_root)
    if not root.is_dir():
        print(f"data root not found: {root}", file=sys.stderr)
        return 2
    return build(root, args.season, args.days, args.only, args.refresh,
                 args.full_time_only, args.max_events)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
