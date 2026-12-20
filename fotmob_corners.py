"""Fotmob per-match corner scraper for the top-13 European leagues.

Fotmob's keyless public API exposes team match statistics split by period
(All / FirstHalf / SecondHalf). Corners are available in every period, so one
matchDetails request gives home/away corners for the whole match and for each
half. Finished matches are immutable, so responses are cached locally.

Coverage (verified 2026-10-28): all 13 leagues below return corners in all
three periods - the 2026/27 top-10 European first divisions plus the three
English EFL divisions (Championship, League One, League Two; Fotmob ids 48,
108 and 109 - NOT 124/125, which are the Scottish League One/Two). Any league
not listed here is skipped (columns stay empty).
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

from httpx_util import UA

# FotMob fronts these endpoints with an edge/auth gate that answers 401 to
# datacenter IPs (the GitHub-hosted runners) even though the same requests
# work from a home connection. Corners are an ENRICHMENT, never the reason a
# league exists: when the gate closes the build publishes without them and
# records a warning. That 401 used to be appended to the league's errors,
# which made check_data.py fail the entire daily build.
LAST_ERROR: str | None = None
FAIL_STREAK_LIMIT = 4

_blocked = False
_fail_streak = 0


class FotMobUnavailable(RuntimeError):
    """FotMob refused (or stopped answering); stop calling it this run."""

# folder -> Fotmob league id (2026/27 top-10 European first divisions +
# the three English EFL divisions)
CORNER_LEAGUES: dict[str, int] = {
    "ENG_1_premier-league": 47,
    "ESP_1_la-liga": 87,
    "ITA_1_serie-a": 55,
    "GER_1_bundesliga": 54,
    "FRA_1_ligue-1": 53,
    "NED_1_eredivisie": 57,
    "POR_1_primeira-liga": 61,
    "BEL_1_pro-league": 40,
    "TUR_1_super-lig": 71,
    "GRE_1_super-league": 135,
    # England EFL (verified 2026-10-28: totals + 1H/2H splits on finished
    # matches - QPR v Swansea, Sheff Wed v Cambridge, Barnet v York)
    "ENG_2_championship": 48,
    "ENG_3_league-one": 108,
    "ENG_4_league-two": 109,
}

LEAGUE_URL = "https://www.fotmob.com/leagues/{league_id}/overview"
MATCH_URL = "https://www.fotmob.com/api/data/matchDetails?matchId={match_id}"
CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          ".cache", "fotmob_corners.json")

# Turkish dotless i and other letters that NFKD cannot fold to ASCII.
_FOLD = str.maketrans({"ı": "i", "ş": "s", "ğ": "g", "ç": "c", "ö": "o",
                       "ü": "u", "İ": "i", "Ş": "s", "Ğ": "g", "Ç": "c",
                       "Ö": "o", "Ü": "u", "ñ": "n"})


def _fold(s: str) -> str:
    s = (s or "").translate(_FOLD)
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def _get(url: str, retries: int = 2) -> str:
    global _blocked, _fail_streak
    if _blocked:
        raise FotMobUnavailable("fotmob blocked earlier in this run; using cache")
    last: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "application/json,text/html,application/xhtml+xml",
                "Accept-Language": "en-GB,en;q=0.9",
                "Referer": "https://www.fotmob.com/",
            })
            with urllib.request.urlopen(req, timeout=30) as r:
                html = r.read().decode("utf-8", errors="replace")
            _fail_streak = 0
            return html
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404):
                break  # permanent gate: retrying cannot help
        except Exception as e:  # noqa: BLE001
            last = e
        if attempt != retries:
            time.sleep(1.5 * attempt)
    _fail_streak += 1
    if _fail_streak >= FAIL_STREAK_LIMIT:
        _blocked = True
    raise FotMobUnavailable(f"{type(last).__name__}: {last}")


def _score(status: dict) -> tuple[int, int] | None:
    """Parse status.scoreStr ("3 - 0") into (home, away); None if absent."""
    parts = re.findall(r"\d+", status.get("scoreStr") or "")
    if len(parts) < 2:
        return None
    return int(parts[0]), int(parts[1])


def _league_matches(league_id: int) -> list[dict]:
    html = _get(LEAGUE_URL.format(league_id=league_id))
    m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>',
                  html, re.DOTALL)
    if not m:
        return []
    data = json.loads(m.group(1))
    fixtures = (data.get("props", {}).get("pageProps", {})
                .get("fixtures", {}) or {}).get("allMatches", [])
    out = []
    for f in fixtures:
        status = f.get("status") or {}
        if not status.get("finished"):
            continue
        out.append({
            "id": f.get("id"),
            "date": (status.get("utcTime") or "")[:10],
            "home": (f.get("home") or {}).get("name", ""),
            "away": (f.get("away") or {}).get("name", ""),
            "ft": _score(status),
        })
    return out


def _corners(md: dict) -> list[int] | None:
    """Return [home_total, away_total, home_1h, away_1h, home_2h, away_2h]."""
    periods = (((md.get("content") or {}).get("stats") or {})
               .get("Periods") or {})

    def period(keys: tuple[str, ...]) -> tuple[int, int] | None:
        for key in keys:
            for section in (periods.get(key) or {}).get("stats", []):
                for stat in section.get("stats", []):
                    if stat.get("key") != "corners" and stat.get("title") != "Corners":
                        continue
                    vals = stat.get("stats") or []
                    if len(vals) >= 2 and vals[0] is not None and vals[1] is not None:
                        return int(vals[0]), int(vals[1])
        return None

    total = period(("All",))
    first = period(("FirstHalf", "First Half"))
    second = period(("SecondHalf", "Second Half"))
    if total is None and first is not None and second is not None:
        total = (first[0] + second[0], first[1] + second[1])
    if total is None and first is None and second is None:
        return None
    h1, a1 = first if first else (None, None)
    h2, a2 = second if second else (None, None)
    ht, at = total if total else (None, None)
    return [ht, at, h1, a1, h2, a2]


def _pair_float(val) -> float | None:
    try:
        return round(float(str(val).replace("%", "").strip()), 2)
    except (TypeError, ValueError):
        return None


def _pair_int(val) -> int | None:
    try:
        return int(round(float(str(val).replace("%", "").strip())))
    except (TypeError, ValueError):
        return None


def _extra_stats(md: dict) -> dict:
    """Extract xG, big chances, shots inside box, and possession from the
    same FotMob matchDetails payload (no extra HTTP requests)."""
    periods = (((md.get("content") or {}).get("stats") or {})
               .get("Periods") or {})
    out: dict = {}
    mapping = {
        "expected_goals": ("xg", _pair_float),
        "big_chance": ("big_chances", _pair_int),
        "shots_inside_box": ("box_shots", _pair_int),
        "BallPossesion": ("possession", _pair_float),
    }
    for section in (periods.get("All") or {}).get("stats", []):
        for stat in section.get("stats", []):
            key = stat.get("key")
            if key not in mapping:
                continue
            vals = stat.get("stats") or []
            if len(vals) < 2:
                continue
            suffix, parser = mapping[key]
            hv, av = parser(vals[0]), parser(vals[1])
            if hv is not None:
                out[f"home_{suffix}"] = hv
            if av is not None:
                out[f"away_{suffix}"] = av
    return out


def _complete(c) -> bool:
    """All six corner values present. Accepts legacy 6-element list or dict
    {'corners': [...], 'stats': {...}}. Partial responses are never cached."""
    if isinstance(c, dict):
        c = c.get("corners")
    return isinstance(c, list) and len(c) == 6 and all(v is not None for v in c)


def _load_cache() -> dict[str, list | None]:
    try:
        with open(CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict[str, list | None]) -> None:
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f, separators=(",", ":"))
    os.replace(tmp, CACHE_PATH)


def _fetch_one(match_id: int) -> dict | None:
    md = json.loads(_get(MATCH_URL.format(match_id=match_id)))
    corners = _corners(md)
    if corners is None:
        return None
    return {"corners": corners, "stats": _extra_stats(md)}


def _parse(date_iso) -> dt.date:
    return dt.date.fromisoformat(date_iso)


def _same(r: dict, m: dict) -> bool:
    import builder  # lazy: builder imports this module at module load

    if builder._same_match(r, m):
        return True
    a = {**r, "home": _fold(r.get("home", "")), "away": _fold(r.get("away", ""))}
    b = {**m, "home": _fold(m.get("home", "")), "away": _fold(m.get("away", ""))}
    return builder._same_match(a, b)


def _loose(r: dict, m: dict) -> bool:
    """Score-aware fallback: same ±3d window and at least one shared team
    token on each side. Needed when the builder's conservative matcher
    refuses an ambiguous short name ("Deportivo" = Deportivo A Coruña, not
    Deportivo Alavés); callers only accept the result when the FT score
    leaves exactly one candidate."""
    try:
        if abs((_parse(r["date"]) - _parse(m["date"])).days) > 3:
            return False
    except (KeyError, TypeError, ValueError):
        return False

    def team(a: str, b: str) -> bool:
        na = re.sub(r"[^a-z0-9]", "", _fold(a).lower())
        nb = re.sub(r"[^a-z0-9]", "", _fold(b).lower())
        if not na or not nb:
            return False
        if na == nb:
            return True
        short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
        if len(short) >= 4 and short in long:
            return True
        generic = {"real", "club", "fc", "cf", "sc", "ac", "as", "ss", "us", "ud"}
        ta = {t for t in _fold(a).lower().split() if len(t) >= 4 and t not in generic}
        tb = {t for t in _fold(b).lower().split() if len(t) >= 4 and t not in generic}
        return bool(ta & tb)

    return team(r.get("home", ""), m.get("home", "")) and \
        team(r.get("away", ""), m.get("away", ""))


def _row_key(r: dict) -> str:
    """Stable cache key: the builder row's own date and teams, folded.

    Recorded on every successful match so a later run can attach cached
    corners WITHOUT reaching FotMob's league page at all.
    """
    return (f"{r.get('date') or ''}|{_fold(r.get('home', '')).lower()}"
            f"|{_fold(r.get('away', '')).lower()}")


def _fetch_safe(match_id: int) -> list[int] | None:
    try:
        return _fetch_one(match_id)
    except Exception:  # noqa: BLE001 - enrichment only, never fatal
        return None


def _pair(finished: list[dict], matches: list[dict]) -> list[tuple[dict, int]]:
    """(builder row, Fotmob match id) for every row with a unique candidate."""
    used: set[int] = set()
    todo: list[tuple[dict, int]] = []
    for r in finished:
        want = (r.get("ft_home"), r.get("ft_away"))
        cands = [m for m in matches if m["id"] not in used and _same(r, m)]
        if len(cands) != 1:
            # Exact-score fallback: short names collide inside a round
            # ("Deportivo" could be Deportivo A Coruña or Deportivo Alavés),
            # so accept only a unique candidate with the same final score.
            scored = [m for m in matches
                      if m["id"] not in used and m.get("ft") == want
                      and _loose(r, m)]
            if len(scored) == 1:
                cands = scored
        if len(cands) > 1:
            scored = [m for m in cands if m.get("ft") == want]
            pool = sorted(scored or cands, key=lambda m: abs(
                (_parse(m["date"]) - _parse(r.get("date"))).days))
            if len(pool) == 1 or pool[0]["date"] != pool[1]["date"]:
                cands = pool[:1]
        if len(cands) != 1:
            continue
        used.add(cands[0]["id"])
        todo.append((r, cands[0]["id"]))
    return todo


def enrich(rows: list[dict], folder: str) -> int:
    """Attach 1H/2H/total corner columns to finished rows. Returns match count.

    NEVER raises: a FotMob outage sets LAST_ERROR for the caller to record as
    a warning. Cached corners (and the row -> match index) are replayed even
    when no network call succeeds, so a blocked runner keeps the columns it
    already knew.
    """
    global LAST_ERROR
    LAST_ERROR = None
    league_id = CORNER_LEAGUES.get(folder)
    if not league_id:
        return 0
    finished = [r for r in rows if r.get("ft_home") is not None]
    if not finished:
        return 0

    cache = _load_cache()
    index = cache.get("_index")
    if not isinstance(index, dict):
        index = {}

    todo: list[tuple[dict, int]] = []
    is_new_index = False
    try:
        matches = _league_matches(league_id)
    except Exception as e:  # noqa: BLE001 - optional source
        matches = []
        LAST_ERROR = str(e)
    if matches:
        todo = _pair(finished, matches)
        for row, mid in todo:
            key = _row_key(row)
            if index.get(key) != mid:
                index[key] = mid
                is_new_index = True
    if not todo:
        # No live fixture list (blocked / empty page): fall back to the ids
        # this pipeline already recorded for these exact rows.
        todo = [(r, index[k]) for r in finished
                if isinstance(index.get(k := _row_key(r)), int)]

    missing = list(dict.fromkeys(mid for _, mid in todo
                                 if not _complete(cache.get(str(mid)))))
    if missing and not _blocked:
        with ThreadPoolExecutor(max_workers=6) as ex:
            for mid, corners in zip(missing, ex.map(_fetch_safe, missing)):
                if _complete(corners):
                    cache[str(mid)] = corners
    if is_new_index:
        cache["_index"] = index
    try:
        _save_cache(cache)
    except OSError:
        pass

    filled = 0
    for row, mid in todo:
        entry = cache.get(str(mid))
        if not _complete(entry):
            continue
        c = entry["corners"] if isinstance(entry, dict) else entry
        (row["home_corners"], row["away_corners"],
         row["home_corners_1h"], row["away_corners_1h"],
         row["home_corners_2h"], row["away_corners_2h"]) = c
        if isinstance(entry, dict):
            for k, v in (entry.get("stats") or {}).items():
                if row.get(k) in (None, "", []):
                    row[k] = v
        filled += 1
    return filled
