"""ESPN keyless site API client.

Verified behaviour (probed 2026-10-06/09):
- The default scoreboard returns the CURRENT round only (pre/post mixed).
- ?dates=YYYYMM returns the WHOLE month (past results + future pre events);
  verified on sco.2/bel.1/gre.1 etc. Range format (YYYYMMDD-YYYYMMDD) -> HTTP 400.
- Scheduled matches carry score "0" on competitors, so scores are only
  trusted when the match is completed (state == "post").
- Goal minutes come from /summary?event=<id> keyEvents (top-5 leagues only).
"""
from __future__ import annotations
import json
import os
from httpx_util import get_json

CACHE_DIR = os.path.join(".cache", "espn_summary")

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"


def _num(v) -> int | None:
    """Score parser: ESPN serves scores as numeric strings — CSVs must get ints."""
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


SEASON = 2026  # 2026/27; skip events from stale previous-season boards

# Aug (season start) -> following May; month-by-month is the only reliable
# ESPN filter (default board = current round only).
_SEASON_MONTHS = [f"{y}{m:02d}"
                  for y in (SEASON, SEASON + 1)
                  for m in range(1, 13)
                  if (y == SEASON and m >= 8) or (y == SEASON + 1 and m <= 5)]

# Calendar-year leagues (MLS/BRA/ARG/MEX/CHN/JPN): season runs inside one
# calendar year — fetch Jan-Dec of SEASON so nothing is missed.
_CALENDAR_MONTHS = [f"{SEASON}{m:02d}" for m in range(1, 13)]


def fetch_league(slug: str, calendar_year: bool = False) -> list[dict]:
    """Return normalised matches for one league, fetched month-by-month
    across the whole season. calendar_year=True widens the window to
    Jan-Dec (for leagues whose season is a single calendar year)."""
    out = []
    seen: set[str] = set()
    months = _CALENDAR_MONTHS if calendar_year else _SEASON_MONTHS
    for ym in months:
        try:
            d = get_json(f"{BASE}/{slug}/scoreboard?dates={ym}")
        except RuntimeError:
            continue  # transient/month-empty; other months still fill the gap
        for ev in d.get("events", []):
            eid = str(ev["id"])
            if eid in seen:
                continue
            seen.add(eid)
            if (ev.get("season") or {}).get("year") not in (None, SEASON):
                continue  # league off-season replays last season's board
            comp = ev["competitions"][0]
            state = ev["status"]["type"]["state"]  # pre | in | post
            completed = bool(ev["status"]["type"].get("completed"))
            home = away = None
            for t in comp.get("competitors", []):
                if t.get("homeAway") == "home":
                    home = t
                else:
                    away = t
            if not home or not away:
                continue
            # future cup rounds are published as "TBD Home"/"TBD Away"
            # placeholders — skip until the draw fills the teams in
            hname = home["team"].get("displayName", "")
            aname = away["team"].get("displayName", "")
            if not hname or not aname or hname.startswith("TBD") or aname.startswith("TBD"):
                continue
            ft_h = ft_a = None
            if completed:  # only trust scores of finished matches
                ft_h = _num(home.get("score"))
                ft_a = _num(away.get("score"))
            out.append({
                "source": "espn",
                "source_id": eid,
                "date": ev.get("date", "")[:10],
                "kickoff_utc": ev.get("date"),
                "home": hname,
                "away": aname,
                "ft_home": ft_h,
                "ft_away": ft_a,
                "ht_home": None,
                "ht_away": None,
                "status": state,
            })
    return out


def _parse_clock_minute(clock: str) -> int:
    """Fold injury time into an integer minute (e.g. "90'+2'" -> 92)."""
    if not clock:
        return 0
    base = "".join(ch for ch in clock.split("'")[0] if ch.isdigit())
    extra = "".join(ch for ch in clock.split("+")[-1].strip("'") if ch.isdigit()) if "+" in clock else ""
    return int(base or 0) + (int(extra) if extra else 0)


def _stat_num(val, as_float: bool = False):
    if val is None or val == "":
        return None
    try:
        n = float(str(val).replace("%", "").strip())
        return round(n, 1) if as_float else int(round(n))
    except (TypeError, ValueError):
        return None


_TEAM_STAT_MAP = (
    ("possessionPct", "possession", True),
    ("blockedShots", "blocked_shots", False),
    ("offsides", "offsides", False),
    ("saves", "saves", False),
    ("totalPasses", "passes", False),
    ("accuratePasses", "passes_acc", False),
    ("totalCrosses", "crosses", False),
    ("accurateCrosses", "crosses_acc", False),
    ("totalShots", "shots", False),
    ("shotsOnTarget", "target", False),
    ("foulsCommitted", "fouls", False),
    ("wonCorners", "corners", False),
    ("yellowCards", "yellow", False),
    ("redCards", "red", False),
)


def fetch_match_summary(slug: str, event_id: str) -> dict:
    """Fetch one ESPN match summary and extract goal events, team stats,
    and player appearances/stats in a single HTTP request (cached on disk)."""
    empty = {"goal_minutes": [], "goals": [], "team_stats": {}, "players": []}
    cache_path = os.path.join(CACHE_DIR, f"{slug}_{event_id}.json")
    try:
        if os.path.exists(cache_path):
            with open(cache_path, encoding="utf-8") as cf:
                cached = json.load(cf)
            if isinstance(cached, dict) and "team_stats" in cached:
                return cached
    except (OSError, ValueError):
        pass
    try:
        d = get_json(f"{BASE}/{slug}/summary?event={event_id}")
    except RuntimeError:
        return empty

    # Map ESPN team id -> "H" / "A" and displayName.
    team_side: dict[str, str] = {}
    team_name: dict[str, str] = {}
    team_stats: dict = {}
    for t in (d.get("boxscore") or {}).get("teams") or []:
        ha = t.get("homeAway")
        if ha not in ("home", "away"):
            continue
        side = "H" if ha == "home" else "A"
        info = t.get("team") or {}
        tid = str(info.get("id") or "")
        if tid:
            team_side[tid] = side
            team_name[tid] = info.get("displayName") or ""
        raw_stats = {s.get("name"): s.get("displayValue") for s in (t.get("statistics") or []) if s.get("name")}
        for espn_key, col_suffix, as_float in _TEAM_STAT_MAP:
            v = _stat_num(raw_stats.get(espn_key), as_float=as_float)
            if v is not None:
                team_stats[f"{ha}_{col_suffix}"] = v

    # Fallback team side mapping from header competitions if boxscore lacks teams.
    if not team_side:
        for comp in ((d.get("header") or {}).get("competitions") or [])[:1]:
            for t in comp.get("competitors") or []:
                ha = t.get("homeAway")
                info = t.get("team") or {}
                tid = str(info.get("id") or "")
                if tid and ha in ("home", "away"):
                    team_side[tid] = "H" if ha == "home" else "A"
                    team_name[tid] = info.get("displayName") or ""

    # Rich goal events with running score, side, scorer, assist, and type.
    raw_goals: list[dict] = []
    sub_minutes: dict[str, list[int]] = {}
    for k in d.get("keyEvents", []) or []:
        t_text = (k.get("type") or {}).get("text", "")
        clock = (k.get("clock") or {}).get("displayValue", "")
        minute = _parse_clock_minute(clock)
        if t_text in ("Goal", "Penalty - Scored", "Own Goal"):
            tid = str((k.get("team") or {}).get("id") or "")
            side = team_side.get(tid, "")
            parts = k.get("participants") or []
            scorer = ((parts[0].get("athlete") or {}).get("displayName") or "") if len(parts) > 0 else ""
            assist = ((parts[1].get("athlete") or {}).get("displayName") or "") if len(parts) > 1 else ""
            raw_goals.append({
                "minute": minute,
                "side": side,
                "scorer": scorer,
                "assist": assist,
                "type": t_text,
            })
        elif t_text == "Substitution" and minute:
            for p in k.get("participants") or []:
                aid = str((p.get("athlete") or {}).get("id") or "")
                if aid:
                    sub_minutes.setdefault(aid, []).append(minute)

    raw_goals.sort(key=lambda g: g["minute"])
    sh = sa = 0
    goals: list[dict] = []
    minutes: list[int] = []
    for g in raw_goals:
        if g["minute"]:
            minutes.append(g["minute"])
        # For ESPN Own Goal, team.id is the benefiting side on most boards;
        # still guard when side is unknown.
        if g["side"] == "H":
            sh += 1
        elif g["side"] == "A":
            sa += 1
        goals.append({
            "minute": g["minute"],
            "side": g["side"],
            "scorer": g["scorer"],
            "assist": g["assist"],
            "type": g["type"],
            "score_h": sh if g["side"] in ("H", "A") else None,
            "score_a": sa if g["side"] in ("H", "A") else None,
        })

    # Player box stats and estimated minutes played from rosters.
    players: list[dict] = []
    for r in d.get("rosters") or []:
        ha = r.get("homeAway")
        side = "H" if ha == "home" else ("A" if ha == "away" else "")
        t_info = r.get("team") or {}
        tname = t_info.get("displayName") or team_name.get(str(t_info.get("id") or "")) or ""
        for p in r.get("roster") or []:
            starter = bool(p.get("starter"))
            sub_in = bool(p.get("subbedIn"))
            sub_out = bool(p.get("subbedOut"))
            stat_map = {s.get("name"): s.get("value") for s in (p.get("stats") or []) if s.get("name")}
            apps = _stat_num(stat_map.get("appearances")) or 0
            if not (starter or sub_in or apps > 0):
                continue  # unused bench player

            play_mins = sorted(
                m for m in (_parse_clock_minute((pl.get("clock") or {}).get("displayValue", ""))
                            for pl in (p.get("plays") or []))
                if m > 0
            )
            ath = p.get("athlete") or {}
            aid = str(ath.get("id") or "")
            if not play_mins and aid in sub_minutes:
                play_mins = sorted(sub_minutes[aid])

            if starter and not sub_out:
                mins_played = 90
            elif starter and sub_out:
                mins_played = min(90, play_mins[0]) if play_mins else None
            elif sub_in and not sub_out:
                mins_played = max(1, 90 - play_mins[0]) if play_mins else None
            elif sub_in and sub_out and len(play_mins) >= 2:
                mins_played = max(1, play_mins[-1] - play_mins[0])
            else:
                mins_played = None

            pos = (p.get("position") or {}).get("abbreviation") or (p.get("position") or {}).get("name") or ""
            players.append({
                "team": tname,
                "side": side,
                "player_id": aid,
                "name": ath.get("displayName") or "",
                "position": pos,
                "starter": 1 if starter else 0,
                "minutes": mins_played,
                "goals": _stat_num(stat_map.get("totalGoals")) or 0,
                "assists": _stat_num(stat_map.get("goalAssists")) or 0,
                "shots": _stat_num(stat_map.get("totalShots")) or 0,
                "sot": _stat_num(stat_map.get("shotsOnTarget")) or 0,
                "fouls_committed": _stat_num(stat_map.get("foulsCommitted")) or 0,
                "fouls_suffered": _stat_num(stat_map.get("foulsSuffered")) or 0,
                "yellow": _stat_num(stat_map.get("yellowCards")) or 0,
                "red": _stat_num(stat_map.get("redCards")) or 0,
                "own_goals": _stat_num(stat_map.get("ownGoals")) or 0,
                "saves": _stat_num(stat_map.get("saves")) or 0,
                "goals_conceded": _stat_num(stat_map.get("goalsConceded")) or 0,
                "shots_faced": _stat_num(stat_map.get("shotsFaced")) or 0,
            })

    result = {
        "goal_minutes": sorted(minutes),
        "goals": goals,
        "team_stats": team_stats,
        "players": players,
    }
    if team_stats or goals or players:
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(cache_path, "w", encoding="utf-8") as cf:
                json.dump(result, cf, separators=(",", ":"))
        except OSError:
            pass
    return result


def fetch_goal_minutes(slug: str, event_id: str) -> list[int]:
    """Goal minutes (injured time folded in, e.g. 90+2 -> 92) for one match."""
    return fetch_match_summary(slug, event_id)["goal_minutes"]
