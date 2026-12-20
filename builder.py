"""Normalise + merge multi-source rows into the canonical match record, and
write the per-league folder structure:

  data/<COUNTRY>_<TIER>_<league>/
      results_<season>.csv    finished matches (GW, date, teams, FT, HT, minutes)
      fixtures_<season>.csv   upcoming matches
      goals_<season>.csv      goal-by-goal (only leagues with goal-minute data)

Gameweek: OpenLigaDB and fixturedownload supply true round numbers; elsewhere
GW is derived by clustering matches into Mon-Sun weeks (GW1 = first week with
matches). Deterministic across incremental runs.

Results/fixtures split is by score availability: ft scores null => fixture.
"""
from __future__ import annotations
import csv
import os
import re
import time
import unicodedata
import datetime as dt
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import espn_client
import openligadb_client
import fd_client
import fixturedl_client
import soccerway_client
import fotmob_corners
import flashscore_stats
from leagues import League, EXPECTED_TOTALS

CANON = ["gw", "date", "time", "home", "away",
         "ft_home", "ft_away", "ft_result",
         "ht_home", "ht_away", "ht_result",
         "home_shots", "away_shots", "home_target", "away_target",
         "home_fouls", "away_fouls", "home_corners", "away_corners",
         "home_corners_1h", "away_corners_1h",
         "home_corners_2h", "away_corners_2h",
         "home_yellow", "away_yellow", "home_red", "away_red",
         "home_possession", "away_possession",
         "home_blocked_shots", "away_blocked_shots",
         "home_offsides", "away_offsides",
         "home_saves", "away_saves",
         "home_passes", "away_passes",
         "home_passes_acc", "away_passes_acc",
         "home_crosses", "away_crosses",
         "home_crosses_acc", "away_crosses_acc",
         "home_xg", "away_xg",
         "home_xgot", "away_xgot",
         "home_xa", "away_xa",
         "home_big_chances", "away_big_chances",
         "home_box_shots", "away_box_shots",
         "home_box_touches", "away_box_touches",
         "goal_minutes", "source"]

PLAYER_COLS = ["gw", "date", "home", "away", "team", "side", "player_id",
               "name", "position", "starter", "minutes", "goals", "assists",
               "shots", "sot", "fouls_committed", "fouls_suffered",
               "yellow", "red", "own_goals", "saves", "goals_conceded",
               "shots_faced"]

MERGE_STATS: dict = {}


def norm_team(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def result(h, a):
    if h is None or a is None:
        return ""
    return "H" if h > a else ("A" if h < a else "D")


def _parse_date(s) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def _week_monday(date_iso: str) -> dt.date | None:
    d = _parse_date(date_iso)
    return d - dt.timedelta(days=d.weekday()) if d else None


# --- team-name resolution ----------------------------------------------------
# Keys are norm_team() forms (lowercase, no spaces/punct). Values are display
# names, chosen to equal the fixturedownload spine name where known so the
# alias-resolved equality path fires. Extend freely.
_TEAM_ALIASES = {
    # England (fd.co.uk + ESPN short forms)
    "manutd": "Manchester United", "manunited": "Manchester United",
    "mancity": "Manchester City",
    "manchesterunited": "Manchester United", "manchestercity": "Manchester City",
    "spurs": "Tottenham Hotspur", "tottenhamhotspur": "Tottenham Hotspur",
    "wolverhampton": "Wolverhampton Wanderers",
    "nottinghamforest": "Nottingham Forest",
    "brightonhovealbion": "Brighton and Hove Albion",
    "nottmforest": "Nottingham Forest", "nottforest": "Nottingham Forest",
    "wolves": "Wolverhampton Wanderers", "spurs": "Tottenham Hotspur",
    "tottenham": "Tottenham Hotspur", "westbrom": "West Bromwich Albion",
    "sheffieldutd": "Sheffield United", "sheffieldwed": "Sheffield Wednesday",
    "preston": "Preston North End", "qpr": "Queens Park Rangers",
    "stoke": "Stoke City", "hull": "Hull City", "derby": "Derby County",
    "charlton": "Charlton Athletic", "blackburn": "Blackburn Rovers",
    "coventry": "Coventry City", "norwich": "Norwich City",
    "watford": "Watford", "millwall": "Millwall", "birmingham": "Birmingham City",
    "huddersfield": "Huddersfield Town", "bolton": "Bolton Wanderers",
    "ipswich": "Ipswich Town", "portsmouth": "Portsmouth",
    "southampton": "Southampton", "leeds": "Leeds United",
    "brighton": "Brighton and Hove Albion", "bournemouth": "AFC Bournemouth",
    "crystalpalace": "Crystal Palace", "newcastle": "Newcastle United",
    "sunderland": "Sunderland", "middlesbrough": "Middlesbrough",
    "wrexham": "Wrexham",
    # fd.co.uk abbreviations that are NOT substrings of the spine name
    "westham": "West Ham United", "york": "York City",
    "mkdons": "MK Dons", "miltonkeynesdons": "MK Dons",
    "sheffieldweds": "Sheffield Wednesday", "bristolrvs": "Bristol Rovers",
    "leicester": "Leicester City", "bradford": "Bradford City",
    "wycombe": "Wycombe Wanderers", "wigan": "Wigan Athletic",
    "stockport": "Stockport County", "oxford": "Oxford United",
    "rotherham": "Rotherham United", "cheltenham": "Cheltenham Town",
    "crewe": "Crewe Alexandra", "grimsby": "Grimsby Town",
    "swindon": "Swindon Town", "exeter": "Exeter City",
    "colchester": "Colchester United", "ayr": "Ayr United",
    # ESPN display names that differ from the spine
    "racingsantander": "R. Racing Club", "fccologne": "1. FC Köln",
    "hamburgsv": "Hamburger SV", "amedsfk": "Amedspor",
    "erzurumbb": "Erzurumspor",
    # fd vs ESPN Greek spellings
    "aek": "AEK Athens", "olympiakos": "Olympiacos",
    "levadeiakos": "Levadiakos",
    # Spain (fd abbreviations)
    "athmadrid": "Atletico Madrid", "athbilbao": "Athletic Bilbao",
    "athleticclub": "Athletic Bilbao", "athletic": "Athletic Bilbao",
    "espanol": "Espanyol", "vallecano": "Rayo Vallecano",
    "betis": "Real Betis", "sociedad": "Real Sociedad",
    "celta": "Celta Vigo", "alaves": "Deportivo Alaves",
    "lacoruna": "RC Deportivo", "santander": "R. Racing Club",
    # Deportivo La Coruña arrives as "Deportivo" (ESPN/fd), "RC Deportivo"
    # (fixturedl/Soccerway) and "Deportivo A Coruña" (Fotmob); one canonical
    # so the merge does not keep both spellings as separate matches.
    "deportivo": "RC Deportivo", "rcdeportivo": "RC Deportivo",
    "deportivoacoruna": "RC Deportivo", "deportivolacoruna": "RC Deportivo",
    "malaga": "Malaga CF", "elche": "Elche CF", "getafe": "Getafe CF",
    "barcelona": "FC Barcelona", "sevilla": "Sevilla FC",
    "valencia": "Valencia CF", "villarreal": "Villarreal CF",
    "osasuna": "CA Osasuna", "levante": "Levante UD",
    # Germany (fd abbreviations; umlaut clubs alias straight to spine names)
    "dortmund": "Borussia Dortmund", "hamburg": "Hamburger SV",
    "mgladbach": "Borussia Monchengladbach", "gladbach": "Borussia Monchengladbach",
    "mainz": "Mainz 05", "koln": "FC Koln", "fckoln": "FC Koln",
    "koeln": "FC Koln", "bayern": "FC Bayern Munchen",
    "bayernmunich": "FC Bayern Munchen", "bayernmunchen": "FC Bayern Munchen",
    "leverkusen": "Bayer Leverkusen", "bremen": "Werder Bremen",
    "stuttgart": "VfB Stuttgart", "hoffenheim": "TSG Hoffenheim",
    "paderborn": "SC Paderborn 07", "augsburg": "FC Augsburg",
    "elversberg": "SV Elversberg", "freiburg": "SC Freiburg",
    "unionberlin": "FC Union Berlin", "stpauli": "FC St. Pauli",
    "heidenheim": "FC Heidenheim", "darmstadt": "Darmstadt 98",
    "hannover": "Hannover 96", "herthabsc": "Hertha BSC", "hertha": "Hertha BSC",
    "fortunadusseldorf": "Fortuna Dusseldorf", "nurnberg": "1. FC Nurnberg",
    "karlsruher": "Karlsruher SC", "duisburg": "MSV Duisburg",
    # France (fd abbreviations)
    "parissg": "Paris Saint-Germain", "parissaintgermain": "Paris Saint-Germain",
    "lyon": "Olympique Lyonnais", "marseille": "Olympique de Marseille",
    "monaco": "AS Monaco", "lille": "LOSC Lille", "lens": "RC Lens",
    "rennes": "Stade Rennais FC", "nice": "OGC Nice",
    "angers": "Angers SCO", "auxerre": "AJ Auxerre", "toulouse": "Toulouse FC",
    "lehavre": "Le Havre", "lorient": "FC Lorient",
    "strasbourg": "RC Strasbourg Alsace", "troyes": "Estac Troyes",
    "nantes": "FC Nantes", "metz": "FC Metz",
    # Netherlands (fd abbreviations)
    "psv": "PSV", "psveindhoven": "PSV", "azalkmaar": "AZ", "az": "AZ",
    "feyenoord": "Feyenoord", "ajax": "Ajax",
    "forsittard": "Fortuna Sittard", "denhaag": "ADO Den Haag",
    "goaheadeagles": "Go Ahead Eagles", "spartarotterdam": "Sparta Rotterdam",
    "twente": "FC Twente", "utrecht": "FC Utrecht",
    "groningen": "FC Groningen", "heerenveen": "sc Heerenveen",
    "willemii": "Willem II", "excelsior": "Excelsior Rotterdam",
    "telstar": "Telstar", "zwolle": "PEC Zwolle", "cambuur": "SC Cambuur",
    # Portugal (fd abbreviations)
    "academico": "Academico Viseu",
    # ESPN spells the club out ('Académico de Viseu' / 'Vitória de Guimaraes')
    # where fixturedl says 'Académico' / 'Vitória SC'. Keys are norm_team()
    # forms, so the accented 'é'/'ó' are gone: acadmi…, vitri… — which is why
    # the obvious ASCII spellings would never fire.
    "acadmicodeviseu": "Académico",
    "estoril": "Estoril Praia",
    "alverca": "FC Alverca", "rioave": "Rio Ave FC", "riove": "Rio Ave FC",
    "gilvicente": "Gil Vicente FC", "gilvicentefc": "Gil Vicente FC",
    "guimaraes": "Vitória SC", "vguimaraes": "Vitória SC",
    "vitoriasc": "Vitória SC", "vitriadeguimaraes": "Vitória SC",
    "maritimo": "Maritimo M.", "benfica": "SL Benfica",
    "casapia": "Casa Pia AC", "moreirense": "Moreirense FC",
    "nacional": "CD Nacional", "santaclara": "Santa Clara",
    "famalicao": "FC Famalicão", "arouca": "FC Arouca",
    "splisbon": "Sporting CP", "spbraga": "SC Braga",
    "porto": "FC Porto", "estrela": "Estrela Amadora",
    "academicoviseu": "Academico Viseu",
    # Turkey (fd abbreviations)
    "buyuksehyr": "Basaksehir", "goztep": "Goztepe",
    "gaziantep": "Gaziantep FK", "genclerbirligi": "Genclerbirligi",
    "kasimpasa": "Kasimpasa", "kocaelispor": "Kocaelispor",
    "rizespor": "Rizespor", "samsunspor": "Samsunspor",
    "trabzonspor": "Trabzonspor", "alanyaspor": "Alanyaspor",
    "amedspor": "Amedspor", "galatasaray": "Galatasaray",
    "fenerbahce": "Fenerbahce", "besiktas": "Besiktas",
    # Greece (fd uses short forms)
    "olympiacos": "Olympiacos", "panathinaikos": "Panathinaikos",
    "aekathens": "AEK Athens", "paok": "PAOK",
    # France Ligue 2 (ESPN short forms vs fixturedl long forms)
    "pau": "Pau FC", "paufc": "Pau FC",
    "annecy": "FC Annecy", "fcannecy": "FC Annecy",
    "guingamp": "EN Avant Guingamp", "eaguingamp": "EN Avant Guingamp",
    "sochaux": "FC Sochaux-Montbeliard",
    "saintetienne": "AS Saint-Etienne",
    "montpellier": "Montpellier Herault SC",
    "reims": "Stade de Reims", "stadedereims": "Stade de Reims",
    "grenoble": "Grenoble Foot 38", "grenoblefoot38": "Grenoble Foot 38",
    "boulogne": "US Boulogne CO", "usboulogne": "US Boulogne CO",
    "dunkerque": "USL Dunkerque", "usldunkerque": "USL Dunkerque",
    "rodez": "Rodez Aveyron Football", "rodezaveyron": "Rodez Aveyron Football",
    "laval": "Stade Lavallois MFC", "stadelavallois": "Stade Lavallois MFC",
    "clermont": "Clermont Foot 63", "clermontfoot63": "Clermont Foot 63",
    "nancylorraine": "AS Nancy Lorraine", "asnancylorraine": "AS Nancy Lorraine",
    "redstar": "Red Star FC", "redstarfc93": "Red Star FC",
    # UEFA (spine = fixturedl spelling; ESPN/Soccerway variants)
    "atlmadrid": "Atleti", "atlticomadrid": "Atleti",
    "paris": "Paris Saint-Germain", "psg": "Paris Saint-Germain",
    "manchestercity": "Manchester City",
    "manchesterutd": "Manchester United",
    "manchesterunited": "Manchester United",
    "hapoelbeer": "H. Beer-Sheva",
    "dinzagreb": "GNK Dinamo", "dinamozagreb": "GNK Dinamo",
    "nec": "NEC Nijmegen", "lillestrom": "Lillestrøm",
    "aarhus": "AGF", "redstarbelgrade": "Crvena Zvezda",
    "lincolnredimps": "L. Red Imps", "fckbenhavn": "Copenhagen",
    "nordsjaelland": "Nordsjælland", "kaunozalgiris": "Kauno Žalgiris",
    "mjallby": "Mjällby",
}

# Tokens that alone must never confirm a match: two different clubs can share
# them (Paris FC vs PSG, FC Barcelona vs Espanyol de Barcelona, Real vs
# Atletico Madrid, Sheffield Utd vs Sheffield Wednesday, Man Utd vs ... Utd).
_AMBIG_TOKENS = {"paris", "barcelona", "madrid", "sheffield", "bristol",
                 "nottingham", "united", "dundee",
                 "manchester", "real", "sporting", "athletic", "racing",
                 "deportivo", "city", "town", "county", "rovers",
                 "wanderers", "dynamo", "spartak", "lokomotiv", "national"}
# "dundee" is ambiguous in Scotland: Dundee and Dundee United are separate
# clubs in the SAME league, so the containment rule ("dundee" ⊂ "dundeeunited")
# merged "Hibernian v Dundee United" (played 2026-11-21) onto the unplayed
# "Hibernian v Dundee" (2026-11-24) and published a future-dated 0-4 result —
# check_data.py failed the 2026-11-22 daily run on it.

# tokens too generic to distinguish clubs (short ones dropped by length)
_GENERIC_TOKENS = {"club", "the", "calcio", "fussball", "football", "futbol"}


def _tokens(name: str) -> set[str]:
    """Accent-folded significant tokens of a team name."""
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", " ", s.lower())
    return {t for t in s.split() if len(t) >= 4 and t not in _GENERIC_TOKENS}


def _same_team(a: str, b: str) -> bool:
    """Team-name match: resolve aliases, then (1) normalised equality,
    (2) token-set equality, (3) >=2 shared tokens, (4) ONE shared token only
    if it is >=5 chars and not generic/ambiguous (malaga, brest, porto...),
    (5) single-significant-token side contained in the other side's name.
    'Stoke City' vs 'Manchester City' share only the generic 'city' -> no."""
    na, nb = norm_team(a or ""), norm_team(b or "")
    ra = _TEAM_ALIASES.get(na, a or "")
    rb = _TEAM_ALIASES.get(nb, b or "")
    if norm_team(ra) and norm_team(ra) == norm_team(rb):
        return True
    # rule 1b: full-name containment — the SHORTER name (min 4 chars, so
    # 'Ayr' needs the alias table but 'York'/'West Ham'/'Rio Ave' work
    # standalone) is a substring of the longer one: 'york' ⊂ 'yorkcity',
    # 'rioave' ⊂ 'rioavefc'. Same-pairing + date-window guards in
    # _same_match make cross-club false positives (differing cities)
    # practically impossible.
    short, long = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 4 and short not in _AMBIG_TOKENS and short in long:
        return True
    ta, tb = _tokens(ra), _tokens(rb)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    inter = ta & tb
    if len(inter) >= 2:
        return True
    if len(inter) == 1:
        tok = next(iter(inter))
        # One shared token only confirms the match when one side IS that token
        # ("Excelsior" vs "Excelsior Rotterdam"). Two different clubs from the
        # same city ("Excelsior Rotterdam" vs "Sparta Rotterdam") share only
        # the city, and that must never merge them: it made the Eredivisie
        # stale-postponed pass drop ADO Den Haag v Excelsior Rotterdam.
        if len(tok) >= 5 and tok not in _AMBIG_TOKENS and (ta == inter or tb == inter):
            return True
    # rule 5: one side is a SINGLE significant token -> test it against the
    # OTHER side's name/tokens only (never its own - that self-matched and
    # collapsed whole leagues).
    sa = next(iter(ta)) if len(ta) == 1 else None
    sb = next(iter(tb)) if len(tb) == 1 else None
    for s, other_norm, other_tokens in (
            (sa, norm_team(rb), tb),
            (sb, norm_team(ra), ta)):
        if not s or s in _AMBIG_TOKENS or len(s) < 5:
            continue
        if s in other_norm:  # 'malaga' in 'malagacf'
            return True
        for o in other_tokens:
            if o == s:
                continue
            if (len(s) >= 5 and (o.startswith(s) or o.endswith(s))) or \
               (len(o) >= 5 and (s.startswith(o) or s.endswith(o))):
                return True  # 'hamburg'/'hamburger', 'brest'/'brestois'
    return False


def _same_match(x: dict, y: dict, tol_days: int = 3) -> bool:
    """Date (+/- tol for provider schedule drift) + fuzzy team-name match.
    ±3d: generous enough for kickoff-day moves, far enough from the next GW
    (~1 week later) that the same pairing can never be conflated."""
    dx, dy = _parse_date(x.get("date")), _parse_date(y.get("date"))
    if not dx or not dy or abs((dx - dy).days) > tol_days:
        return False
    return (_same_team(x.get("home", ""), y.get("home", ""))
            and _same_team(x.get("away", ""), y.get("away", "")))


def assign_gw(rows: list[dict]) -> None:
    """Fill rows[i]['gw'] by Mon-Sun clustering (only rows lacking a gw)."""
    weeks = sorted({w for r in rows if (w := _week_monday(r.get("date") or ""))})
    week_no = {w: i + 1 for i, w in enumerate(weeks)}
    for r in rows:
        if r.get("gw") in (None, ""):
            w = _week_monday(r.get("date") or "")
            r["gw"] = week_no.get(w, "")


def utc_to_cet_time(kickoff: str | None, fd_time: str | None) -> str:
    if fd_time:
        return fd_time
    if not kickoff:
        return ""
    try:
        t = dt.datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
        # CET-1 display convention (matches football-data.co.uk files)
        return (t + dt.timedelta(hours=1)).strftime("%H:%M")
    except ValueError:
        return ""


def merge(rows: list[dict]) -> list[dict]:
    """Priority: openligadb (authoritative DE) > fixturedl (true GW + season
    coverage) > espn (freshest FT) > fd.co.uk (stats/HT backfill).

    fd rows are merged when they match EXACTLY ONE already-merged row; on
    ambiguity (e.g. both Madrid clubs on one day) they are dropped so they
    can never corrupt a spine row. Non-fd sources are appended on no-match.
    """
    rank = {"openligadb": 0, "fixturedl": 1, "espn": 2, "fd.co.uk": 3}
    merged: list[dict] = []
    dropped_fd = 0
    for r in sorted(rows, key=lambda x: rank.get(x.get("source"), 9)):
        src = r.get("source")
        cands = [m for m in merged if _same_match(m, r)]
        if src == "fd.co.uk" and len(cands) > 1:
            dropped_fd += 1
            continue
        tgt = cands[0] if cands else None
        if tgt is None:
            merged.append(dict(r))
            continue
        for f, v in r.items():
            if f in ("source", "source_id", "goals"):
                continue
            if v in (None, "", []):
                continue
            if tgt.get(f) in (None, "", []):
                tgt[f] = v
            elif f in ("ft_home", "ft_away", "ht_home", "ht_away"):
                tgt[f] = v  # fresher source wins for scores
    MERGE_STATS["dropped_fd"] = dropped_fd
    return merged


def drop_undated_score_dupes(rows: list[dict]) -> list[dict]:
    """Soccerway sometimes serves a played match twice: once with a timestamp
    and once without (no AO/AD field). The undated copy slips past
    _same_match (which needs both dates) and dedupe_fixtures (±2d window).
    Drop undated played rows whose teams AND full-time score match a dated
    played row."""
    dated = [r for r in rows
             if _parse_date(r.get("date")) and r.get("ft_home") is not None]
    kept: list[dict] = []
    for r in rows:
        if r.get("ft_home") is not None and not _parse_date(r.get("date")):
            if any(_same_team(r.get("home", ""), d.get("home", ""))
                   and _same_team(r.get("away", ""), d.get("away", ""))
                   and r.get("ft_home") == d.get("ft_home")
                   and r.get("ft_away") == d.get("ft_away")
                   for d in dated):
                continue
        kept.append(r)
    return kept


def dedupe_fixtures(rows: list[dict]) -> tuple[list[dict], int]:
    """Same-pairing matches: drop EXACT beating-fuzzy duplicates only, with a
    strict ±2d date window (GW spacing ~1 week means a wider window risks
    eating the *next* legit meeting of the same pair). "+/-": a postponed
    match keeps its fresh re-arranged result; the stale pre-move fixture
    (dates within ±2d of a real result) is dropped instead."""
    def exact(x, y):
        dx, dy = _parse_date(x.get("date")), _parse_date(y.get("date"))
        if not dx or not dy or abs((dx - dy).days) > 2:
            return False
        return (norm_team(x.get("home", "")) == norm_team(y.get("home", ""))
                and norm_team(x.get("away", "")) == norm_team(y.get("away", "")))

    def fuzzy2(x, y):
        dx, dy = _parse_date(x.get("date")), _parse_date(y.get("date"))
        if not dx or not dy or abs((dx - dy).days) > 2:
            return False
        return _same_match(x, y, tol_days=2)

    rank = {"openligadb": 0, "fixturedl": 1, "espn": 2, "fd.co.uk": 3}
    rows_by_rank = sorted(rows, key=lambda x: rank.get(x.get("source"), 9))
    played = [k for k in rows_by_rank if k.get("ft_result") in ("H", "D", "A")]
    kept: list[dict] = []
    dropped = 0
    for r in rows_by_rank:
        if r.get("ft_result") in ("H", "D", "A"):
            if any(exact(k, r) or fuzzy2(k, r) for k in kept if k.get("ft_result") in ("H", "D", "A")):
                dropped += 1
                continue
        else:
            # stale fixture of a played match: drop in favour of the result
            if any(fuzzy2(k, r) for k in played):
                dropped += 1
                continue
            dup = [k for k in kept if k.get("ft_result") not in ("H", "D", "A") and fuzzy2(k, r)]
            if dup:
                dropped += 1
                continue
        kept.append(r)
    return kept, dropped


def drop_reversed_fixture_dupes(rows: list[dict]) -> tuple[list[dict], int]:
    """fixturedl occasionally publishes a fixture with the WRONG venue:
    the same pairing appears twice within ~1 day with home/away swapped
    (e.g. FRA_1 2026/27: Rennes-PSG listed as Rennes home by fixturedl AND
    PSG home by ESPN on consecutive days). _same_match requires matching
    orientation, so these slipped past merge and dedupe_fixtures and
    inflated the league by one row.

    For two UNPLAYED rows of the same pairing reversed within ±2d, keep
    the row whose HOME side differs from the season's first meeting of the
    pair (double round-robin invariant: the rematch flips the venue);
    fall back to source rank when no earlier meeting exists."""
    rank = {"openligadb": 0, "fixturedl": 1, "espn": 2, "fd.co.uk": 3}
    unplayed = [r for r in rows if r.get("ft_home") is None]
    dead: set[int] = set()

    dropped = 0
    for i, a in enumerate(unplayed):
        if id(a) in dead:
            continue
        da = _parse_date(a.get("date"))
        if not da:
            continue
        for b in unplayed[i + 1:]:
            if id(b) in dead:
                continue
            db = _parse_date(b.get("date"))
            if not db or abs((da - db).days) > 2:
                continue
            if not (_same_team(a.get("home", ""), b.get("away", ""))
                    and _same_team(a.get("away", ""), b.get("home", ""))):
                continue
            # season's first meeting of this pairing (either orientation)
            first_home = None
            for m in rows:
                if m is a or m is b or m.get("ft_home") is None:
                    continue
                dm = _parse_date(m.get("date"))
                if not dm or dm > min(da, db):
                    continue
                same_dir = (_same_team(m.get("home", ""), a.get("home", ""))
                            and _same_team(m.get("away", ""), a.get("away", "")))
                rev_dir = (_same_team(m.get("home", ""), a.get("away", ""))
                           and _same_team(m.get("away", ""), a.get("home", "")))
                if same_dir or rev_dir:
                    first_home = m.get("home", "")
                    break
            a_ok = first_home is not None and not _same_team(a.get("home", ""), first_home)
            b_ok = first_home is not None and not _same_team(b.get("home", ""), first_home)
            if a_ok == b_ok:
                # no orientation signal: keep higher-priority source
                drop = b if rank.get(b.get("source"), 9) >= rank.get(a.get("source"), 9) else a
            else:
                drop = b if a_ok else a
            dead.add(id(drop))
            dropped += 1
    if not dead:
        return rows, 0
    return [r for r in rows if id(r) not in dead], dropped


def drop_stale_postponed_fixtures(rows: list[dict]) -> tuple[list[dict], int]:
    """Postponement handling: a moved match is republished under its NEW
    date while a lagging source may still carry the old slot. Drop a
    PAST-dated unplayed row when the SAME orientation pairing (home stays
    home) also has either a future unplayed row OR any played row — the
    newer listing / result supersedes the stale slot. Two-leg cup ties
    have REVERSED orientation and are never touched by the future-row
    branch; the played-row branch only fires for same orientation, so a
    played first leg cannot eat its reversed-orientation second leg."""
    today = dt.date.today()
    past = [r for r in rows
            if r.get("ft_home") is None
            and (d := _parse_date(r.get("date"))) is not None and d < today]
    if not past:
        return rows, 0
    past_ids = {id(r) for r in past}
    others = [r for r in rows if id(r) not in past_ids]
    dead: set[int] = set()
    for p in past:
        for o in others:
            if id(o) in dead:
                continue
            if not (_same_team(p.get("home", ""), o.get("home", ""))
                    and _same_team(p.get("away", ""), o.get("away", ""))):
                continue
            o_date = _parse_date(o.get("date"))
            o_played = o.get("ft_home") is not None
            o_future = o_date is not None and o_date >= today
            if o_played or o_future:
                dead.add(id(p))
                break
    if not dead:
        return rows, 0
    return [r for r in rows if id(r) not in dead], len(dead)


def drop_cross_source_pairing_dupes(rows: list[dict], folder: str) -> tuple[list[dict], int]:
    """fixturedl and ESPN can list the SAME fixture at dates far enough apart
    (> +/-3d) that merge() and every date-window pass keep both: the league
    total then overshoots its pinned full-season count and check_data.py fails
    the whole build (2026-11-13: ENG_3/ENG_4 at 554 vs pinned 552 - 'Luton
    Town v Cambridge United' fixturedl 2026-11-14 vs ESPN 2027-02-02).

    Group rows by EXACT normalized ordered pairing (never fuzzy: _same_team
    links 'Stade Brestois 29' to 'Stade Rennais' on the shared generic token
    'stade' and would eat a real fixture - that cost FRA_1 its 306th row in
    testing). All observed cross-source duplicates carry identical canonical
    names from both providers.

    A group of ONLY unplayed rows in which each source appears AT MOST ONCE
    but >=2 sources are present holds competing descriptions of ONE fixture:
    keep the highest-priority row (same rank as merge()).

    Three guards keep real fixtures safe:
    - a source listing the pairing twice+ => untouched: split-season leagues
      (A-League, HNL, Scottish lower tiers, Prva liga) legitimately meet the
      same pairing twice with the same orientation, and grouping is
      season-wide so a full-coverage source always trips this guard;
    - any played row in the group => untouched: an autumn result + spring
      rematch of the same orientation is exactly those leagues' structure
      (results are never dropped here - dedupe_fixtures already owns that);
    - cups/UEFA excluded (two-leg and neutral-venue ties), like the
      check_fixtures pairing warning."""
    if "CUP" in folder or folder.startswith("UEFA"):
        return rows, 0
    rank = {"openligadb": 0, "fixturedl": 1, "espn": 2, "fd.co.uk": 3}
    groups: dict[tuple[str, str], list[int]] = {}
    for i, r in enumerate(rows):
        key = (_alias_norm(r.get("home", "")), _alias_norm(r.get("away", "")))
        if all(key):
            groups.setdefault(key, []).append(i)

    dead: set[int] = set()
    for idxs in groups.values():
        if len(idxs) < 2:
            continue
        if any(rows[i].get("ft_home") is not None for i in idxs):
            continue  # played row involved -> not ours to resolve
        src_count = Counter(rows[i].get("source") for i in idxs)
        if any(n > 1 for n in src_count.values()):
            continue  # one source lists it twice+ -> legit multi-meeting
        if len(src_count) < 2:
            continue  # single source -> not our conflict to resolve
        keep = min(idxs, key=lambda i: rank.get(rows[i].get("source"), 9))
        dead.update(i for i in idxs if i != keep)
    if not dead:
        return rows, 0
    return [r for i, r in enumerate(rows) if i not in dead], len(dead)


def reconcile_overshoot(rows: list[dict], folder: str) -> tuple[list[dict], int]:
    """Last-resort de-duplication for a PINNED league holding more rows than
    a full season can contain.

    Every pass above this one matches on names and dates, so each provider
    spelling or schedule drift it misses turns into another pinned-total
    failure plus another hand-curated alias: FRA_2 307 (2026-11-22), POR_1
    308 (2026-11-27 — ESPN 'Académico de Viseu'/'Vitória de Guimaraes' a
    week away from fixturedl's slot for the same round). Correctness that
    depends on somebody noticing each variant is the actual defect.

    This pass ignores naming: it only fires when the league is OVER its
    known full-season total, so a complete or short league is never touched
    and nothing can be lost from it. Two rows are the same fixture when both
    sides match under _same_team (aliases + token rules), their dates are the
    closest of any candidate pair, and each source lists this pairing only
    once — a provider listing it twice is a real second meeting, and split-
    season leagues (the ones that legitimately repeat a pairing) are not
    pinned at all. The lower-priority source is dropped, matching merge().
    """
    want = EXPECTED_TOTALS.get(folder)
    if not want or len(rows) <= want:
        return rows, 0
    rank = {"openligadb": 0, "fixturedl": 1, "espn": 2, "fd.co.uk": 3}
    kept = list(rows)
    dropped = 0

    def same_pairing(a: dict, b: dict) -> bool:
        return (_same_team(a.get("home", ""), b.get("home", ""))
                and _same_team(a.get("away", ""), b.get("away", "")))

    def provider_repeats(row: dict) -> bool:
        """Does one provider list this EXACT pairing more than once?

        Exact (alias-resolved) names, deliberately not _same_team: the fuzzy
        matcher links any two clubs sharing a significant token, so it counted
        unrelated rounds as repeats and stopped this pass from ever firing.
        """
        key = (_alias_norm(row.get("home", "")), _alias_norm(row.get("away", "")))
        if not all(key):
            return False
        return sum(1 for r in kept
                   if r.get("source") == row.get("source")
                   and (_alias_norm(r.get("home", "")),
                        _alias_norm(r.get("away", ""))) == key) > 1

    while len(kept) > want:
        best: tuple[tuple[int, int, int], int, dict] | None = None
        for x, a in enumerate(kept):
            for j in range(x + 1, len(kept)):
                b = kept[j]
                sa, sb = a.get("source"), b.get("source")
                if not sa or not sb or sa == sb:
                    continue
                if not same_pairing(a, b):
                    continue
                if provider_repeats(a) or provider_repeats(b):
                    continue  # that provider lists this pairing twice: real
                a_played = a.get("ft_home") is not None
                b_played = b.get("ft_home") is not None
                if a_played and b_played:
                    # Two RESULTS for one slot can only be the same match if
                    # every source agrees on the score; a disagreement means
                    # these are different matches and must both stay.
                    if (a.get("ft_home"), a.get("ft_away")) != \
                            (b.get("ft_home"), b.get("ft_away")):
                        continue
                    tier = 0
                elif a_played != b_played:
                    tier = 1  # a result always supersedes a fixture of it
                else:
                    tier = 2
                da, db = _parse_date(a.get("date")), _parse_date(b.get("date"))
                gap = abs((da - db).days) if da and db else 10 ** 4
                # keep the higher-priority row; among equals keep the result
                if a_played and not b_played:
                    drop = b
                elif b_played and not a_played:
                    drop = a
                else:
                    drop = b if rank.get(sb, 9) >= rank.get(sa, 9) else a
                key = (tier, gap, rank.get(drop["source"], 9))
                if best is None or key < best[0]:
                    best = (key, j if drop is b else x, drop)
        if best is None:
            break  # nothing left that can only be a duplicate; the gate decides
        del kept[best[1]]
        dropped += 1
    return kept, dropped


def _alias_norm(name: str) -> str:
    """norm_team() AFTER alias resolution.

    Sources name the same club differently (ESPN 'Pau' / 'Stade de Reims' vs
    fixturedl 'Pau FC' / 'Stade DE Reims'), so raw norm_team() grouping left
    the SAME fixture in two groups when their dates had drifted >3d apart:
    2026-11-22 Ligue 2 kept ESPN 'Pau v Stade de Reims' 2027-01-18 next to
    fixturedl 'Pau FC v Stade DE Reims' 2027-01-14 and reached 307 rows vs the
    pinned 306. Aliases are curated one-to-one (short form -> spine name), so
    resolving them cannot collapse two different clubs.
    """
    n = norm_team(name)
    return norm_team(_TEAM_ALIASES.get(n, name))


def finalize(rows: list[dict]) -> list[dict]:
    for r in rows:
        for f in ("ft_home", "ft_away", "ht_home", "ht_away"):
            v = r.get(f)
            if isinstance(v, float) and v == int(v):
                r[f] = int(v)  # sources must not leak "1.0" into CSVs
        has_ft = r.get("ft_home") is not None and r.get("ft_away") is not None
        if not has_ft:  # unplayed: scrub any leaked score fields
            r["ft_home"] = r["ft_away"] = None
            r["ft_result"] = ""
        else:
            r["ft_result"] = result(r.get("ft_home"), r.get("ft_away"))
        r["ht_result"] = result(r.get("ht_home"), r.get("ht_away"))
        r["time"] = utc_to_cet_time(r.get("kickoff_utc"), r.get("time"))
        g = r.get("goals")
        if isinstance(g, list):
            r["goal_minutes"] = ",".join(str(x.get("minute")) for x in g if x.get("minute"))
            r["_goals"] = g
        else:
            r["goal_minutes"] = r.get("goal_minutes") or ""
    assign_gw(rows)
    return sorted(rows, key=lambda r: (r.get("date") or "", r.get("time") or "", r.get("home") or ""))


def fetch_goal_minutes_threaded(lg: League, matches: list[dict]) -> None:
    """Attach goal events, team stats (possession, passes, etc.), and player
    box scores to finished ESPN matches in one /summary request per game."""
    todo = [m for m in matches
            if m.get("source") == "espn" and m.get("status") == "post"
            and m.get("ft_home") is not None and not m.get("goal_minutes")]
    if not todo:
        return

    def work(m):
        return m, espn_client.fetch_match_summary(lg.espn, m["source_id"])

    with ThreadPoolExecutor(max_workers=8) as ex:
        for m, summary in ex.map(work, todo):
            mins = summary.get("goal_minutes") or []
            if mins:
                m["goal_minutes"] = ",".join(str(x) for x in mins)
            if summary.get("goals") and not m.get("_goals"):
                m["_goals"] = summary["goals"]
            for k, v in (summary.get("team_stats") or {}).items():
                if m.get(k) in (None, "", []):
                    m[k] = v
            if summary.get("players"):
                m["_players"] = summary["players"]


def _write_results(f, results: list[dict]) -> None:
    w = csv.DictWriter(f, fieldnames=CANON, extrasaction="ignore")
    w.writeheader()
    w.writerows({c: r.get(c, "") for c in CANON} for r in results)


def _write_fixtures(f, fixtures: list[dict]) -> None:
    w = csv.writer(f)
    w.writerow(["gw", "date", "time", "home", "away"])
    for r in fixtures:
        w.writerow([r.get(c, "") for c in ("gw", "date", "time", "home", "away")])


def _write_goals(f, results: list[dict]) -> None:
    w = csv.writer(f)
    w.writerow(["gw", "date", "home", "away", "minute",
                "score_home", "score_away", "scorer", "side", "assist", "type"])
    for r in results:
        for g in r.get("_goals") or []:
            w.writerow([r.get("gw"), r.get("date"), r.get("home"), r.get("away"),
                        g.get("minute"), g.get("score_h"), g.get("score_a"),
                        g.get("scorer"), g.get("side", ""), g.get("assist", ""),
                        g.get("type", "")])
        if r.get("goal_minutes") and not (r.get("_goals")):
            for m in str(r["goal_minutes"]).split(","):
                if m:
                    w.writerow([r.get("gw"), r.get("date"), r.get("home"),
                                r.get("away"), m, "", "", "", "", "", ""])


def _write_players(f, results: list[dict]) -> None:
    w = csv.DictWriter(f, fieldnames=PLAYER_COLS, extrasaction="ignore")
    w.writeheader()
    for r in results:
        for p in r.get("_players") or []:
            row = {c: p.get(c, "") for c in PLAYER_COLS}
            row["gw"] = r.get("gw", "")
            row["date"] = r.get("date", "")
            row["home"] = r.get("home", "")
            row["away"] = r.get("away", "")
            w.writerow(row)


def _load_rows(path: str) -> list[dict]:
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _atomic_write(path: str, write) -> None:
    """Temp file + rename: an unattended run that dies mid-write must never
    leave a truncated CSV for the next step to publish."""
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        write(f)
    os.replace(tmp, path)


def _csv_row_count(path: str) -> int:
    try:
        with open(path, newline="", encoding="utf-8") as f:
            return max(0, sum(1 for _ in csv.reader(f)) - 1)
    except OSError:
        return 0


def _fetch_source(name: str, fetch, fallback: list[dict],
                  warnings: list[str]) -> list[dict]:
    """One provider, one retry, then DEGRADE instead of failing the league.

    A provider outage is reported as a warning: the other sources still
    describe the same league, and a source that really is broken keeps
    failing daily until somebody reads the warning. Failing the whole
    publish on a transient outage (or, worse, on an optional enrichment)
    is what made the daily build look "always broken".
    """
    try:
        return fetch()
    except Exception as first:  # noqa: BLE001
        time.sleep(2)
        try:
            return fetch()
        except Exception as second:  # noqa: BLE001
            warnings.append(f"{name}: {second}" if str(second) == str(first)
                            else f"{name}: {first} / retry: {second}")
            return fallback


def build_league(lg: League, season: str) -> dict:
    rows: list[dict] = []
    errors: list[str] = []
    warnings: list[str] = []

    if lg.openligadb:
        rows += _fetch_source("openligadb",
                              lambda: openligadb_client.fetch_league(lg.openligadb),
                              [], warnings)
    if lg.fixturedl:
        rows += _fetch_source("fixturedl",
                              lambda: fixturedl_client.fetch(lg.fixturedl),
                              [], warnings)
    if lg.espn:
        def espn_rows():
            got = espn_client.fetch_league(lg.espn, calendar_year=lg.calendar_year)
            if lg.espn:
                fetch_goal_minutes_threaded(lg, got)
            return got
        rows += _fetch_source("espn", espn_rows, [], warnings)
    if lg.fd_div:
        rows += _fetch_source("fd",
                              lambda: fd_client.fetch_division(lg.fd_div, season),
                              [], warnings)
    if lg.soccerway:
        rows += _fetch_source("soccerway",
                              lambda: soccerway_client.fetch_league(lg.soccerway),
                              [], warnings)

    rows = merge(rows)
    if lg.main_round_from:
        # UEFA main-round-only: drop qualifying rows (dated before the
        # league-phase opener) and any undated row (qualifier leftovers —
        # every main-round match is dated by the fixturedl spine).
        cutoff = dt.date.fromisoformat(lg.main_round_from)
        rows = [r for r in rows
                if (d := _parse_date(r.get("date"))) is not None
                and d >= cutoff]
    rows = drop_undated_score_dupes(rows)
    rows, dup_fx = dedupe_fixtures(rows)
    rows, dup_rev = drop_reversed_fixture_dupes(rows)
    rows, stale_fx = drop_stale_postponed_fixtures(rows)
    rows, cross_fx = drop_cross_source_pairing_dupes(rows, lg.folder)
    rows, over_fx = reconcile_overshoot(rows, lg.folder)
    rows = finalize(rows)
    dropped = MERGE_STATS.pop("dropped_fd", 0)

    corners = 0
    if os.environ.get("ENABLE_FOTMOB") == "1" and lg.folder in fotmob_corners.CORNER_LEAGUES:
        try:
            corners = fotmob_corners.enrich(rows, lg.folder)
        except Exception as e:  # noqa: BLE001 - enrichment only
            warnings.append(f"fotmob corners: {e}")
        else:
            if fotmob_corners.LAST_ERROR:
                warnings.append(f"fotmob corners: {fotmob_corners.LAST_ERROR}")

    fs_enriched = 0
    try:
        fs_enriched = flashscore_stats.enrich(rows, lg.folder)
    except Exception as e:  # noqa: BLE001 - enrichment only
        warnings.append(f"flashscore stats: {e}")
    else:
        if flashscore_stats.LAST_ERROR:
            warnings.append(f"flashscore stats: {flashscore_stats.LAST_ERROR}")

    results = [r for r in rows if r.get("ft_result") in ("H", "D", "A")]
    fixtures = [r for r in rows if r.get("ft_result") not in ("H", "D", "A")]

    folder = os.path.join("data", lg.folder)
    os.makedirs(folder, exist_ok=True)

    res_path = os.path.join(folder, f"results_{season}.csv")
    fix_path = os.path.join(folder, f"fixtures_{season}.csv")
    if not rows:
        # Total blackout for this league. Never overwrite a good board with
        # empty files (each rsync --delete would publish that emptiness).
        old_results = _csv_row_count(res_path)
        old_fixtures = _csv_row_count(fix_path)
        if old_results or old_fixtures:
            warnings.append("no rows from any source this run; kept previous CSVs")
            return {"league": lg.name, "folder": folder, "dropped_fd": dropped,
                    "corners": 0, "results": old_results,
                    "fixtures": old_fixtures, "errors": errors,
                    "warnings": warnings,
                    "latest": max((r.get("date") or "") for r in
                                  _load_rows(res_path)) if old_results else ""}
        errors.append("no rows from any source")

    _atomic_write(res_path, lambda f: _write_results(f, results))
    _atomic_write(fix_path, lambda f: _write_fixtures(f, fixtures))

    write_goals = lg.goal_minutes or lg.openligadb or bool(lg.espn)  # OpenLigaDB & ESPN carry goal data
    if write_goals:
        _atomic_write(os.path.join(folder, f"goals_{season}.csv"),
                      lambda f: _write_goals(f, results))

    if any(r.get("_players") for r in results):
        _atomic_write(os.path.join(folder, f"players_{season}.csv"),
                      lambda f: _write_players(f, results))

    return {"league": lg.name, "folder": folder, "dropped_fd": dropped,
            "dropped_dup_fixtures": dup_fx, "dropped_reversed_dupes": dup_rev,
            "dropped_stale_postponed": stale_fx,
            "dropped_cross_source_dupes": cross_fx,
            "dropped_overshoot": over_fx, "corners": corners,
            "flashscore_stats": fs_enriched,
            "results": len(results),
            "fixtures": len(fixtures), "errors": errors,
            "warnings": warnings,
            "latest": max((r.get("date") or "") for r in results) if results else ""}
