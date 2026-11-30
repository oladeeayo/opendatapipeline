"""Flashscore pre-match odds client (standard library only).

Two Flashscore surfaces, no browser and no cookies:

  fixtures  https://local-global.flashscore.ninja/2/x/feed/f_1_<day>_3_en_1
            All football for one day, every competition, ~8 days each way.
            Records are separated by "~", fields by "¬", key/value by "÷".
            Per match: AA (event id), AD (kickoff unix), AE/AF (home/away),
            WU/WV (slugs), JA/JB (home/away event-participant ids),
            AB (1 = scheduled, 2 = live, 3 = finished).

  odds      https://global.ds.lsapp.eu/odds/pq_graphql
            params _hash=oce, eventId=<AA>, projectId=2, geoIpCode=GB,
            geoIpSubdivisionCode=GB-ENG
            JSON: one entry per bookmaker per market, every market Flashscore
            shows, including first-half and second-half scopes.

Home/away are identified by the event-participant ids, not by slot order: the
odds payload labels selections with JA/JB and leaves the draw slot empty, and
bookmaker slot order differs (home/away/draw vs home/draw/away).

Competitions are matched to this repository's league registry by country and
normalised name, so any league the data repo publishes is picked up without a
hard-coded list. Competitions Flashscore carries but the repo does not (youth,
women, reserve, lower divisions outside the registry) are skipped.

Usage:
    from flashscore_client import fetch_upcoming, fetch_odds
    fixtures = fetch_upcoming(days=14)
    x12, markets = fetch_odds(fixtures[0])
"""

from __future__ import annotations

import difflib
import gzip
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DAY_FEED = "https://local-global.flashscore.ninja/2/x/feed/f_1_{day}_3_en_1"
ODDS_URL = "https://global.ds.lsapp.eu/odds/pq_graphql"
GEO = {"geoIpCode": "GB", "geoIpSubdivisionCode": "GB-ENG"}

HEADERS = {
    "x-fsign": "SW9D1eZo",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.flashscore.com/",
    "Origin": "https://www.flashscore.com",
    "Accept": "*/*",
    "Accept-Language": "en-GB,en;q=0.9",
}

# Extra reach for competitions whose next round sits past the day-feed window
# (UCL matchdays are 2-3 weeks out). Optional: failures are ignored.
PAGES = {
    "UEFA_1_champions-league":
        "https://www.flashscore.com/football/europe/champions-league/fixtures/",
    "UEFA_1_europa-league":
        "https://www.flashscore.com/football/europe/europa-league/fixtures/",
    "UEFA_1_conference-league":
        "https://www.flashscore.com/football/europe/conference-league/fixtures/",
}

# Flashscore bookmaker name -> the label written to the CSVs. Known names are
# normalised to a short label; every other book Flashscore returns is kept under
# its own name, because a single-book archive cannot measure agreement, best
# price or closing-line value. Restrict with ODDS_BOOKMAKERS="bet365,Betway"
# (or odds_build.py --bookmakers ...) if a narrower archive is ever wanted.
BOOKMAKERS = {
    "bet365": "bet365",
    "Betway": "Betway",
    "Betano.uk": "Betano",
}

_BOOK_KEEP: set[str] | None = None


def book_label(name: str) -> str:
    n = (name or "").strip()
    if not n:
        return ""
    return BOOKMAKERS.get(n, n)


def set_bookmakers(names) -> None:
    """Keep only these books (labels from the CSVs); None/empty keeps every book."""
    global _BOOK_KEEP
    labels = {book_label(n) for n in (names or []) if n}
    _BOOK_KEEP = labels or None


def _keep_book(label: str) -> bool:
    if not label:
        return False
    return _BOOK_KEEP is None or label in _BOOK_KEEP


_env_books = os.environ.get("ODDS_BOOKMAKERS", "").strip()
if _env_books:
    set_bookmakers([b for b in _env_books.split(",") if b.strip()])

CACHE = Path(".cache") / "flashscore"
TIMEOUT = 30
DELAY_S = 0.3

# a competition is skipped when it is not the senior side of the registry entry
JUNIOR = re.compile(r"\b(u1[5-9]|u2[0-3]|women|woman|womens|ladies|reserve|"
                    r"youth|juniors?|academy|b team|ii)\b", re.I)


# ------------------------------------------------------------------ transport --
def _get(url: str, tries: int = 3) -> str:
    last = ""
    for attempt in range(tries):
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code} for {url}"
            if exc.code in (400, 401, 404):
                break
        except Exception as exc:  # noqa: BLE001 - one bad day must not stop the run
            last = str(exc)
        time.sleep(1.0 + attempt)
    raise RuntimeError(last or f"request failed: {url}")


# ---------------------------------------------------------- competition map --
def norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", s.lower())


# A competition is a cup when its name says so; a cup never maps onto a league.
CUPISH = {"cup", "cups", "trophy", "supercup", "supercopa", "shield",
          "copa", "coupe", "pokal", "taca", "taça", "coppa", "kupa", "puchar"}


def _cupish(name: str) -> set[str]:
    return {t for t in re.findall(r"[a-z]+", name.lower()) if t in CUPISH}


ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}


def _tier(name: str) -> set[str]:
    """Tier markers, so "III Liga" never lands on "II Liga" ("iiliga" is a
    substring of "iiiliga")."""
    out = set(re.findall(r"\d+", name))
    for w in re.findall(r"[a-z]+", name.lower()):
        if w in ROMAN:
            out.add(str(ROMAN[w]))
    return out


def _words(name: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", name.lower()))


# The feed files European competitions under EUROPE, the repo under UEFA, and
# US competitions under USA, the repo under United States.
COUNTRY_ALIASES = {"europe": "uefa", "world": "international",
                   "southkorea": "korea", "czechia": "czechrepublic",
                   "usa": "unitedstates"}


def build_registry(leagues) -> dict[str, list[tuple[str, str]]]:
    """country_norm -> [(league_raw_name, folder)]."""
    reg: dict[str, list[tuple[str, str]]] = {}
    for lg in leagues:
        reg.setdefault(norm(lg.country), []).append((lg.name, lg.folder))
    return reg


def resolve(tour: str, registry: dict[str, list[tuple[str, str]]]) -> str | None:
    """'ENGLAND: Championship' -> 'ENG_2_championship'.

    Exact normalised name first, then token containment within the same
    country (handles "EFL Championship" vs "Championship"). A competition the
    repo does not publish simply stays unresolved.
    """
    if ":" not in tour:
        return None
    country, _, name = tour.partition(":")
    name = name.split(" - ")[0].strip()
    country = country.strip()
    if JUNIOR.search(name):
        return None

    ckey = norm(country)
    ckey = COUNTRY_ALIASES.get(ckey, ckey)
    entries = registry.get(ckey, [])
    if not entries:
        return None

    nname = norm(name)
    for raw, folder in entries:
        if norm(raw) == nname:
            return folder

    # Repo names carry prefixes the feed drops ("EFL Championship", "UEFA
    # Champions League"), so one normalised name containing the other is a
    # match. Cups, digits and unrelated names must not collide, which keeps
    # "Premier League Cup" and "Southern League Premier Central" off
    # ENG_1_premier-league.
    best, best_score = None, 0.0
    for raw, folder in entries:
        rname = norm(raw)
        if not rname:
            continue
        if _cupish(raw) != _cupish(name) or _tier(raw) != _tier(name):
            continue
        rw, nw = _words(raw), _words(name)
        if not rw or not nw:
            continue
        short = rw if len(rw) <= len(nw) else nw
        if len(short) < 2 and max(len(w) for w in short) < 5:
            continue                            # "Cup" alone matches nothing
        if nw <= rw:                            # feed name inside repo name:
            score = 1.0                         # "Championship" -> "EFL Championship"
        elif rw == nw:                          # spelling variants only
            score = difflib.SequenceMatcher(None, nname, rname).ratio()
        else:
            continue                            # "Derde Divisie" != Eredivisie
        if score > best_score:
            best, best_score = folder, score
    return best if best_score >= 0.85 else None


# --------------------------------------------------------------- feed parsing --
def _fields(section: str) -> dict:
    out = {}
    for part in section.split("\u00ac"):        # ¬
        if "\u00f7" in part:                    # ÷
            k, _, v = part.partition("\u00f7")
            out[k] = v
    return out


def _page_feed(html: str) -> str | None:
    i = html.find('initialFeeds["summary-fixtures"]')
    if i < 0:
        return None
    a = html.find("`", i)
    b = html.find("`", a + 1)
    if a < 0 or b < 0:
        return None
    return html[a + 1:b].replace("\\`", "`").replace("\\\\", "\\")


def _iter_matches(feed_text: str):
    tour = ""
    for section in feed_text.split("~"):
        f = _fields(section)
        if "ZA" in f:
            tour = f["ZA"]
            continue
        if "AA" in f and tour:
            yield tour, f


def fetch_upcoming(days: int = 14, registry: dict | None = None,
                   leagues=None, pages: bool = True) -> list[dict]:
    """Scheduled fixtures for every competition the repo registry covers."""
    if registry is None:
        if leagues is None:
            from leagues import ALL as leagues
        registry = build_registry(leagues)

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days) if days > 0 else None

    feeds: list[str] = []
    feed_days = min(days + 2, 9) if days > 0 else 2      # flashscore allows 0..7
    for day in range(feed_days):
        try:
            feeds.append(_get(DAY_FEED.format(day=day)))
        except RuntimeError:
            continue
    if pages:
        known = {f for entries in registry.values() for _, f in entries}
        for folder, url in PAGES.items():
            if folder not in known:
                continue
            try:
                text = _page_feed(_get(url))
                if text:
                    feeds.append(text)
            except RuntimeError:
                continue

    found: dict[str, dict] = {}
    for text in feeds:
        for tour, f in _iter_matches(text):
            folder = resolve(tour, registry)
            if not folder or f.get("AB") not in ("1", "2"):
                continue
            try:
                kickoff = datetime.fromtimestamp(int(f["AD"]), timezone.utc)
            except (KeyError, ValueError):
                continue
            if kickoff < now - timedelta(hours=3):
                continue
            if horizon and kickoff > horizon:
                continue
            home_slug, away_slug = f.get("WU", ""), f.get("WV", "")
            code = folder.split("_")[0] if "_" in folder else folder
            found[f["AA"]] = {
                "match_id": (f"{code}_{kickoff:%Y%m%dT%H%M}_"
                             f"{home_slug or 'home'}_vs_{away_slug or 'away'}"),
                "league": folder,
                "kickoff": kickoff,
                "date": kickoff.date().isoformat(),
                "time": kickoff.strftime("%H:%M"),
                "home": f.get("AE", ""),
                "away": f.get("AF", ""),
                "home_slug": home_slug,
                "away_slug": away_slug,
                "event_id": f["AA"],
                "stage": tour,
                "home_pid": f.get("JA", ""),
                "away_pid": f.get("JB", ""),
            }
    return sorted(found.values(), key=lambda m: m["kickoff"])


# --------------------------------------------------------------------- odds ----
def _odds_payload(event_id: str, refresh: bool = False) -> dict:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{event_id}.json"
    if path.exists() and not refresh:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    query = urllib.parse.urlencode({"_hash": "oce", "eventId": event_id,
                                    "projectId": "2", **GEO})
    payload = json.loads(_get(f"{ODDS_URL}?{query}"))
    payload["_fetched_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    time.sleep(DELAY_S)
    return payload


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return ""


def parse_odds(payload: dict, event_id: str, home_pid: str = "",
               away_pid: str = "", all_scopes: bool = True):
    """Return (1X2 rows, market rows) from one odds payload."""
    ev = (payload.get("data") or {}).get("findOddsByEventId") or {}
    odds = ev.get("odds") or []
    names = {str(b["bookmaker"]["id"]): b["bookmaker"].get("name", "")
             for b in (ev.get("settings") or {}).get("bookmakers") or []
             if b.get("bookmaker")}
    if not odds:
        return [], []

    if not (home_pid and away_pid):
        for item in odds:
            entries = item.get("odds") or []
            if item.get("bettingType") != "HOME_DRAW_AWAY" or len(entries) != 3:
                continue
            pids = [e.get("eventParticipantId") for e in entries]
            real = [p for p in pids if p]
            if len(real) == 2:
                home_pid, away_pid = pids[0], pids[1]   # feed order: home, away, draw
                break

    def side(pid):
        if not pid:
            return "draw"
        if pid == home_pid:
            return "home"
        if pid == away_pid:
            return "away"
        return ""

    x12, markets = [], []
    for item in odds:
        btype = item.get("bettingType") or ""
        scope = item.get("bettingScope") or ""
        if not all_scopes and scope != "FULL_TIME":
            continue
        bk = book_label(names.get(str(item.get("bookmakerId") or ""), ""))
        if not _keep_book(bk):
            continue
        entries = item.get("odds") or []

        if btype == "HOME_DRAW_AWAY" and scope == "FULL_TIME":
            picked = {}
            for e in entries[:3]:
                key = side(e.get("eventParticipantId"))
                if key and key not in picked:
                    picked[key] = e
            if len(picked) < 3:           # ids unusable: feed order home, away, draw
                picked = dict(zip(("home", "away", "draw"), entries[:3]))
            if {"home", "draw", "away"} <= picked.keys():
                x12.append({
                    "event_id": event_id, "bookmaker": bk,
                    "home": _num(picked["home"].get("value")),
                    "draw": _num(picked["draw"].get("value")),
                    "away": _num(picked["away"].get("value")),
                    "home_open": _num(picked["home"].get("opening")),
                    "draw_open": _num(picked["draw"].get("opening")),
                    "away_open": _num(picked["away"].get("opening")),
                })

        for idx, e in enumerate(entries):
            label = ""
            if btype == "HOME_DRAW_AWAY":
                label = side(e.get("eventParticipantId"))
            elif btype == "OVER_UNDER":
                label = (e.get("selection") or "").lower()
            elif btype == "BOTH_TEAMS_TO_SCORE":
                label = "yes" if e.get("bothTeamsToScore") else "no"
            elif btype == "DOUBLE_CHANCE":
                label = {"home": "1X", "away": "X2", "draw": "12"}.get(
                    side(e.get("eventParticipantId")), "")
            elif btype in ("DRAW_NO_BET", "ASIAN_HANDICAP", "EUROPEAN_HANDICAP"):
                label = side(e.get("eventParticipantId"))
                label = "" if label == "draw" else label
            elif btype == "ODD_OR_EVEN":
                label = (e.get("selection") or "").lower()
            elif btype == "HALF_FULL_TIME":
                label = (e.get("winner") or "").lower()
            elif btype == "CORRECT_SCORE":
                gh, ga = e.get("home"), e.get("away")
                if gh is not None and ga is not None:
                    label = f"{gh}-{ga}"
            elif btype == "OVER_UNDER_CORNERS":
                label = (e.get("selection") or "").lower()
            elif btype == "WINNER" or btype.endswith("_WINNER"):
                label = side(e.get("eventParticipantId"))
            markets.append({
                "event_id": event_id, "bookmaker": bk,
                "market": btype.lower(), "scope": scope.lower(),
                "line": (e.get("handicap") or {}).get("value", "") if e.get("handicap") else "",
                "selection": label, "selection_index": idx,
                "odds": _num(e.get("value")), "odds_open": _num(e.get("opening")),
            })
    return x12, markets


def fetch_odds(fixture: dict, refresh: bool = False, all_scopes: bool = True):
    payload = _odds_payload(fixture["event_id"], refresh=refresh)
    return parse_odds(payload, fixture["event_id"], fixture.get("home_pid", ""),
                      fixture.get("away_pid", ""), all_scopes=all_scopes)


def price_index(payload: dict, event_id: str) -> dict:
    """{(market, line, selection): (price, bookmaker)} — best of every kept book."""
    _, markets = parse_odds(payload, event_id)
    out: dict = {}
    for r in markets:
        key = (r["market"], str(r["line"]), r["selection"])
        price = r["odds"]
        if price in ("", None):
            continue
        if key not in out or float(price) > out[key][0]:
            out[key] = (float(price), r["bookmaker"])
    return out


if __name__ == "__main__":  # smoke test
    fx = fetch_upcoming(days=7)
    print(f"{len(fx)} upcoming fixtures across {len({f['league'] for f in fx})} leagues")
    for f in fx[:8]:
        print(f"  {f['date']} {f['time']} {f['league']:32s} "
              f"{f['home']} v {f['away']}  [{f['event_id']}]")
    if fx:
        x12, mk = fetch_odds(fx[0])
        print(f"{fx[0]['home']} v {fx[0]['away']}: {len(x12)} 1x2 rows, "
              f"{len(mk)} market rows")
