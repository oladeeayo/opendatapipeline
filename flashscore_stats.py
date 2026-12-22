"""Flashscore per-match statistics enricher (stdlib only, no auth).

Uses Flashscore's public feed endpoints (same x-fsign header already used by
flashscore_client.py):
  day feed:   https://local-global.flashscore.ninja/2/x/feed/f_1_<day>_3_en_1
  stats feed: https://local-global.flashscore.ninja/2/x/feed/df_st_1_<event_id>

One stats request returns Match, 1st Half, and 2nd Half statistics including:
  - Expected goals (xG), xG on target (xGOT), Expected assists (xA)
  - Big chances, Shots inside the box, Touches in opposition box
  - Ball possession, Total shots, Shots on target, Blocked shots
  - Corner kicks (full match, 1H, and 2H splits)
  - Passes & Crosses (attempted + accurate), Offsides, Goalkeeper saves

Finished matches are immutable, so parsed stats are cached on disk under
.cache/flashscore_stats/<event_id>.json along with a row -> event_id index.
Like fotmob_corners.py, this is an ENRICHMENT and never raises.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

DAY_FEED = "https://local-global.flashscore.ninja/2/x/feed/f_1_{day}_3_en_1"
STATS_FEED = "https://local-global.flashscore.ninja/2/x/feed/df_st_1_{eid}"
HEADERS = {
    "x-fsign": "SW9D1eZo",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.flashscore.com/",
    "Origin": "https://www.flashscore.com",
    "Accept": "*/*",
}

RESULTS_URLS: dict[str, str] = {
    "ENG_1_premier-league": "https://www.flashscore.com/football/england/premier-league/results/",
    "ESP_1_la-liga": "https://www.flashscore.com/football/spain/laliga/results/",
    "GER_1_bundesliga": "https://www.flashscore.com/football/germany/bundesliga/results/",
    "ITA_1_serie-a": "https://www.flashscore.com/football/italy/serie-a/results/",
    "FRA_1_ligue-1": "https://www.flashscore.com/football/france/ligue-1/results/",
    "NED_1_eredivisie": "https://www.flashscore.com/football/netherlands/eredivisie/results/",
    "POR_1_primeira-liga": "https://www.flashscore.com/football/portugal/liga-portugal/results/",
    "BEL_1_pro-league": "https://www.flashscore.com/football/belgium/jupiler-pro-league/results/",
    "TUR_1_super-lig": "https://www.flashscore.com/football/turkey/super-lig/results/",
    "GRE_1_super-league": "https://www.flashscore.com/football/greece/super-league/results/",
    "ENG_2_championship": "https://www.flashscore.com/football/england/championship/results/",
    "ENG_3_league-one": "https://www.flashscore.com/football/england/league-one/results/",
    "ENG_4_league-two": "https://www.flashscore.com/football/england/league-two/results/",
    "UEFA_1_champions-league": "https://www.flashscore.com/football/europe/champions-league/results/",
    "UEFA_1_europa-league": "https://www.flashscore.com/football/europe/europa-league/results/",
    "UEFA_1_conference-league": "https://www.flashscore.com/football/europe/conference-league/results/",
    # Batch 2: major 2nd tiers, European 1st tiers & global leagues
    "GER_2_2-bundesliga": "https://www.flashscore.com/football/germany/2-bundesliga/results/",
    "ESP_2_segunda-division": "https://www.flashscore.com/football/spain/laliga2/results/",
    "ITA_2_serie-b": "https://www.flashscore.com/football/italy/serie-b/results/",
    "FRA_2_ligue-2": "https://www.flashscore.com/football/france/ligue-2/results/",
    "NED_2_eerste-divisie": "https://www.flashscore.com/football/netherlands/eerste-divisie/results/",
    "SCO_1_premiership": "https://www.flashscore.com/football/scotland/premiership/results/",
    "AUT_1_bundesliga": "https://www.flashscore.com/football/austria/bundesliga/results/",
    "SUI_1_super-league": "https://www.flashscore.com/football/switzerland/super-league/results/",
    "DEN_1_superliga": "https://www.flashscore.com/football/denmark/superliga/results/",
    "SWE_1_allsvenskan": "https://www.flashscore.com/football/sweden/allsvenskan/results/",
    "NOR_1_eliteserien": "https://www.flashscore.com/football/norway/eliteserien/results/",
    "POL_1_ekstraklasa": "https://www.flashscore.com/football/poland/ekstraklasa/results/",
    "CZE_1_chance-liga": "https://www.flashscore.com/football/czech-republic/chance-liga/results/",
    "ROU_1_liga-1": "https://www.flashscore.com/football/romania/superliga/results/",
    "CRO_1_hnl": "https://www.flashscore.com/football/croatia/hnl/results/",
    "BRA_1_serie-a": "https://www.flashscore.com/football/brazil/serie-a-betano/results/",
    "ARG_1_liga-profesional": "https://www.flashscore.com/football/argentina/torneo-betano/results/",
    "USA_1_mls": "https://www.flashscore.com/football/usa/mls/results/",
    "MEX_1_liga-mx": "https://www.flashscore.com/football/mexico/liga-mx/results/",
    "SAU_1_pro-league": "https://www.flashscore.com/football/saudi-arabia/saudi-professional-league/results/",
    "JPN_1_j1-league": "https://www.flashscore.com/football/japan/j1-league/results/",
    # Batch 3: UK & Spain lower tiers (ESP_3 full xG; ENG_5/6, SCO_2-4, ESP_4 pos + 1H/2H corners)
    "ESP_3_primera-federacion-group-1": "https://www.flashscore.com/football/spain/primera-rfef-group-1/results/",
    "ESP_3_primera-federacion-group-2": "https://www.flashscore.com/football/spain/primera-rfef-group-2/results/",
    "ENG_5_national-league": "https://www.flashscore.com/football/england/national-league/results/",
    "ENG_6_national-league-north": "https://www.flashscore.com/football/england/national-league-north/results/",
    "ENG_6_national-league-south": "https://www.flashscore.com/football/england/national-league-south/results/",
    "SCO_2_championship": "https://www.flashscore.com/football/scotland/championship/results/",
    "SCO_3_league-one": "https://www.flashscore.com/football/scotland/league-one/results/",
    "SCO_4_league-two": "https://www.flashscore.com/football/scotland/league-two/results/",
    "ESP_4_segunda-federacion-group-1": "https://www.flashscore.com/football/spain/segunda-rfef-group-1/results/",
    # Batch 4: added from SportyBet gap check
    "ENG_CUP_efl-trophy": "https://www.flashscore.com/football/england/efl-trophy/results/",
    "ALG_1_ligue-1": "https://www.flashscore.com/football/algeria/ligue-1/results/",
    "ITA_CUP_supercoppa": "https://www.flashscore.com/football/italy/super-cup/results/",
}

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache", "flashscore_stats")
INDEX_PATH = os.path.join(CACHE_DIR, "_index.json")

LAST_ERROR: str | None = None
_day_events_loaded = False
_day_events: list[dict] = []
_blocked = False
_fail_streak = 0
FAIL_STREAK_LIMIT = 6

_FOLD = str.maketrans({
    "ı": "i", "ş": "s", "ğ": "g", "ç": "c", "ö": "o", "ü": "u",
    "İ": "i", "Ş": "s", "Ğ": "g", "Ç": "c", "Ö": "o", "Ü": "u", "ñ": "n",
})


def _fold(s: str) -> str:
    s = (s or "").translate(_FOLD)
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def _norm_team(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", _fold(s).lower())


def _row_key(r: dict) -> str:
    return f"{r.get('date') or ''}|{_norm_team(r.get('home', ''))}|{_norm_team(r.get('away', ''))}"


def _get(url: str, timeout: int = 12) -> str:
    global _blocked, _fail_streak
    if _blocked:
        raise RuntimeError("flashscore stats blocked earlier in this run")
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        _fail_streak = 0
        return text
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429):
            _fail_streak += 1
            if _fail_streak >= FAIL_STREAK_LIMIT:
                _blocked = True
        raise


def _parse_int(v: str) -> int | None:
    m = re.search(r"-?\d+", str(v or ""))
    return int(m.group(0)) if m else None


def _parse_float(v: str) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", str(v or ""))
    return round(float(m.group(0)), 2) if m else None


def _parse_ratio(v: str) -> tuple[int | None, int | None]:
    """Parse '78% (296/381)' -> (accurate=296, total=381)."""
    m = re.search(r"\((\d+)\s*/\s*(\d+)\)", str(v or ""))
    if not m:
        return None, None
    return int(m.group(1)), int(m.group(2))


def _parse_day_feed(text: str) -> list[dict]:
    """Extract finished football matches from a Flashscore day feed."""
    out: list[dict] = []
    for chunk in text.split("~AA\xf7")[1:]:
        body = "AA\xf7" + chunk
        fields = dict(re.findall(r"([A-Z0-9]{2})\xf7([^\xac~]+)", body))
        eid = fields.get("AA", "").strip()
        if not eid:
            continue
        # AB=3 means finished match
        if fields.get("AB") != "3":
            continue
        ts_raw = fields.get("AD", "")
        if not ts_raw.isdigit():
            continue
        date_iso = dt.datetime.fromtimestamp(int(ts_raw), tz=dt.timezone.utc).strftime("%Y-%m-%d")
        home = fields.get("AE", "").strip()
        away = fields.get("AF", "").strip()
        fh = _parse_int(fields.get("AG", ""))
        fa = _parse_int(fields.get("AH", ""))
        if not home or not away or fh is None or fa is None:
            continue
        out.append({
            "id": eid,
            "date": date_iso,
            "home": home,
            "away": away,
            "ft": (fh, fa),
        })
    return out


def _load_recent_events(days_back: int = 7) -> list[dict]:
    global _day_events_loaded, _day_events
    if _day_events_loaded:
        return _day_events
    _day_events_loaded = True
    seen: set[str] = set()
    events: list[dict] = []
    for day in range(0, -days_back - 1, -1):
        if _blocked:
            break
        try:
            txt = _get(DAY_FEED.format(day=day), timeout=15)
            for ev in _parse_day_feed(txt):
                if ev["id"] not in seen:
                    seen.add(ev["id"])
                    events.append(ev)
        except Exception:  # noqa: BLE001
            continue
    _day_events = events
    return _day_events


_FULL_STATS_MAP = (
    ("Expected goals (xG)", "xg", _parse_float),
    ("xG on target (xGOT)", "xgot", _parse_float),
    ("Expected assists (xA)", "xa", _parse_float),
    ("Ball possession", "possession", _parse_float),
    ("Big chances", "big_chances", _parse_int),
    ("Shots inside the box", "box_shots", _parse_int),
    ("Touches in opposition box", "box_touches", _parse_int),
    ("Blocked shots", "blocked_shots", _parse_int),
    ("Offsides", "offsides", _parse_int),
    ("Goalkeeper saves", "saves", _parse_int),
    ("Corner kicks", "corners", _parse_int),
    ("Total shots", "shots", _parse_int),
    ("Shots on target", "target", _parse_int),
    ("Yellow cards", "yellow", _parse_int),
    ("Red cards", "red", _parse_int),
)


def parse_stats_feed(text: str) -> dict:
    """Parse Flashscore df_st_1_<eid> text into normalized match stat columns."""
    out: dict = {}
    for blk in text.split("SE\xf7")[1:]:
        period = blk.split("\xac", 1)[0].strip().lower()
        vals = re.findall(r"SG\xf7([^\xac]+)\xacSH\xf7([^\xac]+)\xacSI\xf7([^\xac]+)", blk)
        if not vals:
            continue
        by_name: dict[str, tuple[str, str]] = {}
        for name, hv, av in vals:
            # First occurrence wins (Match summary lists key stats twice).
            if name not in by_name:
                by_name[name] = (hv, av)

        if period == "match":
            for fs_name, suffix, parser in _FULL_STATS_MAP:
                if fs_name not in by_name:
                    continue
                hv, av = parser(by_name[fs_name][0]), parser(by_name[fs_name][1])
                if hv is not None:
                    out[f"home_{suffix}"] = hv
                if av is not None:
                    out[f"away_{suffix}"] = av
            for fs_name, suffix in (("Passes", "passes"), ("Crosses", "crosses")):
                if fs_name not in by_name:
                    continue
                ha, ht = _parse_ratio(by_name[fs_name][0])
                aa, at = _parse_ratio(by_name[fs_name][1])
                if ht is not None:
                    out[f"home_{suffix}"] = ht
                if ha is not None:
                    out[f"home_{suffix}_acc"] = ha
                if at is not None:
                    out[f"away_{suffix}"] = at
                if aa is not None:
                    out[f"away_{suffix}_acc"] = aa
        elif period == "1st half" and "Corner kicks" in by_name:
            hc, ac = _parse_int(by_name["Corner kicks"][0]), _parse_int(by_name["Corner kicks"][1])
            if hc is not None:
                out["home_corners_1h"] = hc
            if ac is not None:
                out["away_corners_1h"] = ac
        elif period == "2nd half" and "Corner kicks" in by_name:
            hc, ac = _parse_int(by_name["Corner kicks"][0]), _parse_int(by_name["Corner kicks"][1])
            if hc is not None:
                out["home_corners_2h"] = hc
            if ac is not None:
                out["away_corners_2h"] = ac
    return out


def fetch_match_stats(event_id: str) -> dict:
    """Fetch and disk-cache Flashscore stats for one finished event."""
    cache_path = os.path.join(CACHE_DIR, f"{event_id}.json")
    try:
        if os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as f:
                cached = json.load(f)
            if isinstance(cached, dict):
                return cached
    except (OSError, ValueError):
        pass
    try:
        txt = _get(STATS_FEED.format(eid=event_id), timeout=10)
        parsed = parse_stats_feed(txt)
    except Exception:  # noqa: BLE001
        return {}
    if parsed:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as f:
                json.dump(parsed, f, separators=(",", ":"))
        except OSError:
            pass
    return parsed


def _load_index() -> dict[str, str]:
    try:
        with open(INDEX_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_index(index: dict[str, str]) -> None:
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = INDEX_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(index, f, separators=(",", ":"))
        os.replace(tmp, INDEX_PATH)
    except OSError:
        pass


def _parse_date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except (TypeError, ValueError):
        return None


def _team_match(a: str, b: str) -> bool:
    na, nb = _norm_team(a), _norm_team(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 4 and short in long:
        return True
    return False


def _match_row_to_event(row: dict, events_by_date: dict[dt.date, list[dict]]) -> str | None:
    d = _parse_date(row.get("date"))
    if d is None:
        return None
    want = (row.get("ft_home"), row.get("ft_away"))
    cands: list[dict] = []
    for delta in (0, -1, 1):
        for ev in events_by_date.get(d + dt.timedelta(days=delta), []):
            if ev["ft"] != want:
                continue
            if _team_match(row.get("home", ""), ev["home"]) and _team_match(row.get("away", ""), ev["away"]):
                cands.append(ev)
    return cands[0]["id"] if len(cands) == 1 else None


def _load_league_results_events(folder: str) -> list[dict]:
    """Fetch finished matches for one league from its public /results/ page."""
    url = RESULTS_URLS.get(folder)
    if not url or _blocked:
        return []
    try:
        html = _get(url, timeout=20)
        return _parse_day_feed(html)
    except Exception:  # noqa: BLE001
        return []


def enrich(rows: list[dict], folder: str = "", use_results_page: bool = False) -> int:
    """Backfill missing xG, xGOT, xA, big chances, box shots, box touches,
    possession, passes, crosses, saves, offsides, and 1H/2H corners on
    finished rows from Flashscore. NEVER raises."""
    global LAST_ERROR
    LAST_ERROR = None
    finished = [r for r in rows if r.get("ft_home") is not None and r.get("ft_away") is not None]
    if not finished:
        return 0

    try:
        events = list(_load_recent_events(days_back=7))
    except Exception as e:  # noqa: BLE001
        events = []
        LAST_ERROR = str(e)

    if use_results_page and folder in RESULTS_URLS:
        seen = {ev["id"] for ev in events}
        for ev in _load_league_results_events(folder):
            if ev["id"] not in seen:
                seen.add(ev["id"])
                events.append(ev)

    events_by_date: dict[dt.date, list[dict]] = {}
    for ev in events:
        d = _parse_date(ev["date"])
        if d:
            events_by_date.setdefault(d, []).append(ev)

    index = _load_index()
    index_changed = False
    todo: list[tuple[dict, str]] = []
    for r in finished:
        rk = _row_key(r)
        eid = index.get(rk)
        if not eid and events_by_date:
            found = _match_row_to_event(r, events_by_date)
            if found:
                eid = found
                index[rk] = found
                index_changed = True
        if eid:
            # Skip only when every high-value Flashscore stat is already filled.
            if r.get("home_xg") in (None, "") or r.get("home_big_chances") in (None, "") or r.get("home_box_shots") in (None, ""):
                todo.append((r, eid))

    if index_changed:
        _save_index(index)
    if not todo:
        return 0

    unique_ids = list(dict.fromkeys(eid for _, eid in todo))
    stats_map: dict[str, dict] = {}
    if not _blocked:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for eid, st in zip(unique_ids, ex.map(fetch_match_stats, unique_ids)):
                if st:
                    stats_map[eid] = st
    else:
        for eid in unique_ids:
            p = os.path.join(CACHE_DIR, f"{eid}.json")
            if os.path.exists(p):
                try:
                    with open(p, encoding="utf-8") as f:
                        stats_map[eid] = json.load(f)
                except (OSError, ValueError):
                    pass

    filled = 0
    for r, eid in todo:
        st = stats_map.get(eid)
        if not st:
            continue
        changed = False
        for k, v in st.items():
            if r.get(k) in (None, "", []):
                r[k] = v
                changed = True
        if changed:
            filled += 1
    return filled
