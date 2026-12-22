"""Static league registry: folder names, display names, sources.

Single source of truth for the whole pipeline. Add a league here and the
runner picks it up on the next build. Folder naming convention:
    <COUNTRY-CODE>_<TIER|CUP>_<league-slug>
e.g. ENG_1_premier-league, GER_3_3-liga, UEFA_1_champions-league,
ENG_CUP_efl-cup. Goal-minute scraping is only enabled for the top-5
leagues and UEFA club competitions.
"""
from dataclasses import dataclass


@dataclass
class League:
    # folder name on disk (must be filesystem-safe, sort-friendly)
    folder: str
    # human-readable league name (used in CSVs, README, index)
    name: str
    country: str
    # data sources to pull for this league
    espn: str | None = None          # ESPN league slug, e.g. "eng.1"
    openligadb: str | None = None    # OpenLigaDB league shortcut, e.g. "bl3"
    fd_div: str | None = None        # football-data.co.uk division code, e.g. "E0"
    fixturedl: str | None = None     # fixturedownload.com slug, e.g. "epl-2026"
    soccerway: str | None = None     # soccerway.com league slug, e.g. "allsvenskan" (country/league path)
    # fetch goal minutes via ESPN /summary (top-5 + UEFA club comps)
    goal_minutes: bool = False
    # Jan-Dec calendar-year season (MLS/BRA/ARG/MEX/CHN/JPN) — widen ESPN
    # month window so the WHOLE season is fetched, not just Aug-May.
    calendar_year: bool = False
    # Drop everything (results + fixtures) dated BEFORE this ISO date, and
    # drop undated rows too. Used by UEFA club comps to keep ONLY the main
    # round (league phase) — qualifying-round rows from Soccerway pollute
    # results/tables. Knockout rounds follow the league phase, so they pass.
    main_round_from: str | None = None


# --- top-5 leagues: full detail (goal minutes scraped) -----------------------
TOP5 = [
    League("ENG_1_premier-league",   "Premier League",            "England", espn="eng.1", fd_div="E0", fixturedl="epl-2026", goal_minutes=True),
    League("ESP_1_la-liga",          "La Liga",                   "Spain",   espn="esp.1", fd_div="SP1", fixturedl="la-liga-2026", goal_minutes=True),
    League("GER_1_bundesliga",       "Bundesliga",                "Germany", espn="ger.1", openligadb="bl1", fd_div="D1", fixturedl="bundesliga-2026", goal_minutes=True),
    League("ITA_1_serie-a",          "Serie A",                   "Italy",   espn="ita.1", fd_div="I1", fixturedl="serie-a-2026", goal_minutes=True),
    League("FRA_1_ligue-1",          "Ligue 1",                   "France",  espn="fra.1", fd_div="F1", fixturedl="ligue-1-2026", goal_minutes=True),
]

# --- UEFA club competitions (league phase + knockout as draws land) ---------
# main_round_from = first league-phase matchday (ESPN + fixturedl agree):
# UCL 2026-09-08, UEL 2026-09-16, UECL 2026-10-15. Qualifiers are excluded.
UEFA = [
    League("UEFA_1_champions-league", "UEFA Champions League", "UEFA",
           espn="uefa.champions", fixturedl="champions-league-2026",
           soccerway="europe/champions-league", goal_minutes=True,
           main_round_from="2026-09-08"),
    League("UEFA_1_europa-league", "UEFA Europa League", "UEFA",
           espn="uefa.europa", fixturedl="europa-league-2026",
           soccerway="europe/europa-league", goal_minutes=True,
           main_round_from="2026-09-16"),
    League("UEFA_1_conference-league", "UEFA Conference League", "UEFA",
           espn="uefa.europa.conf", fixturedl="conference-league-2026",
           soccerway="europe/conference-league", goal_minutes=True,
           main_round_from="2026-10-15"),
]

# --- domestic cups (added when a source actually has the fixtures) ----------
CUPS = [
    League("ENG_CUP_efl-cup", "EFL Cup (Carabao Cup)", "England", espn="eng.league_cup"),
    League("ENG_CUP_fa-cup", "FA Cup", "England", espn="eng.fa", soccerway="england/fa-cup"),
    League("ESP_CUP_copa-del-rey", "Copa del Rey", "Spain",
           espn="esp.copa_del_rey", soccerway="spain/copa-del-rey"),
    League("ITA_CUP_coppa-italia", "Coppa Italia", "Italy",
           espn="ita.coppa_italia", soccerway="italy/coppa-italia"),
    League("GER_CUP_dfb-pokal", "DFB-Pokal", "Germany",
           espn="ger.dfb_pokal", soccerway="germany/dfb-pokal"),
    League("NED_CUP_knvb-beker", "KNVB Beker", "Netherlands",
           espn="ned.cup", soccerway="netherlands/knvb-beker"),
    League("POR_CUP_taca-de-portugal", "Taça de Portugal", "Portugal",
           soccerway="portugal/taca-de-portugal"),
    League("SCO_CUP_scottish-cup", "Scottish Cup", "Scotland",
           espn="sco.tennents", soccerway="scotland/fa-cup"),
    League("SCO_CUP_league-cup", "Scottish League Cup", "Scotland",
           espn="sco.cis", soccerway="scotland/league-cup"),
    League("AUT_CUP_ofb-cup", "OFB Cup", "Austria", soccerway="austria/ofb-cup"),
    League("SUI_CUP_swiss-cup", "Swiss Cup", "Switzerland", soccerway="switzerland/swiss-cup"),
    # --- added 2026-12-12: cups the book carries (Soccerway only) ----------
    League("FRA_CUP_coupe-de-france", "Coupe de France", "France",
           soccerway="france/coupe-de-france"),
    League("ENG_CUP_fa-trophy", "FA Trophy", "England",
           soccerway="england/fa-trophy"),
    League("ENG_CUP_efl-trophy", "EFL Trophy", "England",
           espn="eng.trophy", soccerway="england/football-league-trophy"),
    League("ITA_CUP_supercoppa", "Supercoppa Italiana", "Italy",
           espn="ita.super_cup", soccerway="italy/super-cup"),
]

# --- other tracked leagues: results + HT where available ---------------------
OTHERS = [
    # England
    League("ENG_2_championship",     "EFL Championship",          "England", espn="eng.2", fd_div="E1", fixturedl="championship-2026"),
    League("ENG_3_league-one",       "EFL League One",            "England", espn="eng.3", fd_div="E2", fixturedl="efl-league-one-2026"),
    League("ENG_4_league-two",       "EFL League Two",            "England", espn="eng.4", fd_div="E3", fixturedl="efl-league-two-2026"),
    League("ENG_5_national-league",  "National League",           "England", espn="eng.5", fd_div="EC"),
    League("ENG_6_national-league-north",  "National League North",  "England", soccerway="england/national-league-north"),
    League("ENG_6_national-league-south",  "National League South",  "England", soccerway="england/national-league-south"),
    League("ENG_7_northern-premier-league", "Northern Premier League", "England", soccerway="england/northern-premier-league"),
    # Scotland
    League("SCO_1_premiership",      "Scottish Premiership",      "Scotland", espn="sco.1", fd_div="SC0", fixturedl="scottish-premiership-2026"),
    League("SCO_2_championship",     "Scottish Championship",     "Scotland", espn="sco.2", fd_div="SC1", soccerway="scotland/championship"),
    League("SCO_3_league-one",       "Scottish League One",       "Scotland", espn="sco.3", fd_div="SC2", soccerway="scotland/league-one"),
    League("SCO_4_league-two",       "Scottish League Two",       "Scotland", espn="sco.4", fd_div="SC3", soccerway="scotland/league-two"),
    # Germany
    League("GER_2_2-bundesliga",     "2. Bundesliga",             "Germany", espn="ger.2", openligadb="bl2", fd_div="D2"),
    League("GER_3_3-liga",           "3. Liga",                   "Germany", openligadb="bl3"),
    # Rest of Europe (top-20)
    League("POR_1_primeira-liga",    "Primeira Liga",             "Portugal", espn="por.1", fd_div="P1", fixturedl="primeira-liga-2026"),
    League("NED_1_eredivisie",       "Eredivisie",                "Netherlands", espn="ned.1", fd_div="N1", fixturedl="eredivisie-2026"),
    League("BEL_1_pro-league",       "Belgian Pro League",        "Belgium", espn="bel.1", fd_div="B1"),
    League("TUR_1_super-lig",        "Süper Lig",                 "Turkey", espn="tur.1", fd_div="T1", fixturedl="super-lig-2026"),
    League("GRE_1_super-league",     "Super League Greece",       "Greece", espn="gre.1", fd_div="G1"),
    # Previously unavailable for 2026/27 - now using Soccerway as source:
    League("SUI_1_super-league",  "Swiss Super League",   "Switzerland", espn="sui.1", soccerway="switzerland/super-league"),
    League("AUT_1_bundesliga",    "Austrian Bundesliga",  "Austria",     espn="aut.1", soccerway="austria/bundesliga"),
    League("DEN_1_superliga",     "Danish Superliga",     "Denmark",     espn="den.1", soccerway="denmark/superliga"),
    League("SWE_1_allsvenskan",   "Allsvenskan",          "Sweden",      espn="swe.1", calendar_year=True, soccerway="sweden/allsvenskan"),
    League("NOR_1_eliteserien",   "Eliteserien",          "Norway",      espn="nor.1", calendar_year=True, soccerway="norway/eliteserien"),
    League("ROU_1_liga-1",        "Liga I",               "Romania",     espn="rou.1", soccerway="romania/superliga"),
    League("RUS_1_premier-liga",  "Russian Premier Liga", "Russia",      espn="rus.1", soccerway="russia/premier-league"),
    # Ireland
    League("IRE_2_first-division",  "League of Ireland First Division",  "Ireland", soccerway="ireland/division-1"),
    League("IRE_3_national-league", "League of Ireland National League", "Ireland", soccerway="ireland/national-league"),
    # Poland
    League("POL_1_ekstraklasa",  "Ekstraklasa", "Poland", soccerway="poland/ekstraklasa"),
    League("POL_2_division-1",   "I Liga",      "Poland", soccerway="poland/division-1"),
    League("POL_3_division-2",   "II Liga",     "Poland", soccerway="poland/division-2"),
    # Belgium
    League("BEL_U21_pro-league", "Pro League U21", "Belgium", soccerway="belgium/pro-league-u21"),
    # Wales
    League("WAL_1_cymru-premier", "Cymru Premier", "Wales", espn="wal.1", soccerway="wales/cymru-premier"),
    League("WAL_2_cymru-north",   "Cymru North",   "Wales", soccerway="wales/cymru-north"),
    League("WAL_3_cymru-south",   "Cymru South",   "Wales", soccerway="wales/cymru-south"),
    # Additional European leagues (Soccerway — no ESPN/fixturedl coverage)
    League("CRO_1_hnl",          "HNL",                 "Croatia",        soccerway="croatia/hnl"),
    League("CZE_1_chance-liga",  "Chance Liga",         "Czech Republic", soccerway="czech-republic/1-liga"),
    League("UKR_1_premier-league", "Ukrainian Premier League", "Ukraine", soccerway="ukraine/premier-league"),
    League("CYP_1_first-division", "Cyprus League",     "Cyprus",         soccerway="cyprus/first-division"),
    League("SVK_1_nike-liga",    "Nike Liga",           "Slovakia",       soccerway="slovakia/fortuna-liga"),
    League("SVN_1_prva-liga",    "Prva Liga",           "Slovenia",       soccerway="slovenia/prva-liga"),
    League("FIN_1_veikkausliiga", "Veikkausliiga",      "Finland",        soccerway="finland/veikkausliiga"),
    League("KAZ_1_premier-league", "Kazakhstan Premier League", "Kazakhstan", soccerway="kazakhstan/premier-league"),
    # European second tiers (ESPN)
    League("ESP_2_segunda-division", "Segunda División", "Spain",   espn="esp.2"),
    League("ITA_2_serie-b",       "Serie B",            "Italy",   espn="ita.2"),
    League("FRA_2_ligue-2",       "Ligue 2",            "France",  espn="fra.2", fixturedl="ligue-2-2026"),
    League("NED_2_eerste-divisie", "Eerste Divisie",    "Netherlands", espn="ned.2"),
    # Global majors (ESPN; calendar_year = Jan-Dec season window)
    League("BRA_1_serie-a",  "Brasileirão Série A", "Brazil", espn="bra.1", calendar_year=True),
    League("BRA_2_serie-b",  "Série B",             "Brazil", espn="bra.2", calendar_year=True),
    League("ARG_1_liga-profesional", "Liga Profesional", "Argentina", espn="arg.1", calendar_year=True),
    League("ARG_2_primera-nacional", "Primera Nacional", "Argentina", espn="arg.2", calendar_year=True),
    League("MEX_1_liga-mx",  "Liga MX",             "Mexico", espn="mex.1", calendar_year=True),
    League("MEX_2_liga-expansion", "Liga de Expansión MX", "Mexico", espn="mex.2", calendar_year=True),
    League("USA_1_mls",      "Major League Soccer", "United States", espn="usa.1", fixturedl="mls-2026", calendar_year=True),
    League("JPN_1_j1-league", "J1 League",          "Japan", espn="jpn.1", calendar_year=True),
    League("AUS_1_a-league", "A-Leagues",           "Australia", espn="aus.1"),
    League("CHN_1_super-league", "Chinese Super League", "China", espn="chn.1", calendar_year=True),

    # --- bet-friendly additions (verified scrapable 2026-11-28) -------------
    # Liquid pre-match markets and keyless coverage. ESPN rows carry kickoff
    # timestamps and a full month window; Soccerway rows carry the schedule
    # page plus kickoff timestamps (see soccerway_client kickoff_utc).
    League("SAU_1_pro-league",       "Saudi Pro League",           "Saudi Arabia", espn="ksa.1"),
    League("USA_2_usl-championship", "USL Championship",           "United States", espn="usa.usl.1", calendar_year=True),
    League("COL_1_primera-a",        "Categoría Primera A",        "Colombia",     espn="col.1", calendar_year=True),
    League("CHI_1_primera-division", "Primera División",           "Chile",        espn="chi.1", calendar_year=True),
    League("RSA_1_premiership",      "South African Premiership",  "South Africa", espn="rsa.1"),
    League("IND_1_super-league",     "Indian Super League",        "India",        espn="ind.1"),
    League("IRE_1_premier-division", "League of Ireland Premier Division", "Ireland", soccerway="ireland/premier-division"),
    League("ISL_1_besta-deild-karla", "Besta deild karla",         "Iceland",      soccerway="iceland/besta-deild-karla"),
    League("HUN_1_nb-i",             "Nemzeti Bajnokság I",        "Hungary",      soccerway="hungary/nb-i"),
    League("BUL_1_efbet-liga",       "efbet Liga",                 "Bulgaria",     soccerway="bulgaria/parva-liga"),
    League("MKD_1_1-mfl",            "1. MFL",                     "North Macedonia", soccerway="north-macedonia/1-mfl"),
    League("GRE_2_super-league-2",   "Super League 2",             "Greece",       soccerway="greece/super-league-2"),
    League("TUR_2_1-lig",            "1. Lig",                     "Turkey",       soccerway="turkey/1-lig"),
    League("POR_2_liga-portugal-2",  "Liga Portugal 2",            "Portugal",     soccerway="portugal/liga-portugal-2"),
    League("BEL_2_challenger-pro-league", "Challenger Pro League",  "Belgium",     soccerway="belgium/challenger-pro-league"),
    League("EGY_1_premier-league",   "Egyptian Premier League",    "Egypt",        soccerway="egypt/premier-league"),
    League("MAR_1_botola-pro",       "Botola Pro",                 "Morocco",      soccerway="morocco/botola-pro"),
    League("KOR_1_k-league-1",       "K League 1",                 "South Korea",  soccerway="south-korea/k-league-1"),
    League("THA_1_thai-league-1",    "Thai League 1",              "Thailand",     soccerway="thailand/thai-league-1"),
    League("IDN_1_liga-1",           "Liga 1",                     "Indonesia",    soccerway="indonesia/liga-1"),

    # --- added 2026-11-29: Bolivia + England development leagues + USL Two ---
    # Bolivia runs inside one calendar year (ESPN month window = Jan-Dec);
    # Soccerway's round-14-onwards page merges into it. The two England
    # leagues are Soccerway-only: no ESPN slug exists (400 for every guess)
    # and Soccerway carries no round field for them, so `gw` stays empty.
    League("BOL_1_division-profesional", "División Profesional", "Bolivia",
           espn="bol.1", soccerway="bolivia/division-profesional",
           calendar_year=True),
    League("ENG_U21_premier-league-2", "Premier League 2", "England",
           soccerway="england/premier-league-2"),
    League("ENG_U21_professional-development-league",
           "Professional Development League", "England",
           soccerway="england/professional-development-league"),
    # Formerly the Premier Development League; season runs May-July, so the
    # board is a results-only file for most of the year.
    League("USA_3_usl-league-two", "USL League Two", "United States",
           soccerway="usa/usl-league-two"),

    # --- added 2026-12-01: Israel + Hong Kong (Soccerway-only) --------------
    # Soccerway slugs verified live: israel/ligat-ha-al and
    # hong-kong/premier-league. ESPN has no usable board for either
    # (`isr.1` answers 200 with an empty event list, `hkg.1`/`hk.1` answer
    # HTTP 400), so Soccerway is the sole source. Both competitions split
    # after the regular round, so neither is pinned in EXPECTED_TOTALS.
    League("ISR_1_premier-league", "Israeli Premier League", "Israel",
           soccerway="israel/ligat-ha-al"),
    League("HKG_1_premier-league", "Hong Kong Premier League", "Hong Kong",
           soccerway="hong-kong/premier-league"),

    # --- added 2026-12-12: lower leagues the book lists ---------------------
    # Soccerway is the only source for these. A competition that splits into
    # groups gets one folder per group, because each group is a separate page
    # on Soccerway. Only groups that carry the current season are listed:
    # Portugal groups E-H still show 2021/22 and are left out on purpose.
    League("FRA_3_ligue-3", "Ligue 3 (National 1)", "France",
           soccerway="france/ligue-3"),
    League("ESP_3_primera-federacion-group-1", "Primera Federación Group 1", "Spain",
           soccerway="spain/primera-rfef-group-1"),
    League("ESP_3_primera-federacion-group-2", "Primera Federación Group 2", "Spain",
           soccerway="spain/primera-rfef-group-2"),
    League("ESP_4_segunda-federacion-group-1", "Segunda Federación Group 1", "Spain",
           soccerway="spain/segunda-rfef-group-1"),
    League("ESP_4_segunda-federacion-group-2", "Segunda Federación Group 2", "Spain",
           soccerway="spain/segunda-rfef-group-2"),
    League("ESP_4_segunda-federacion-group-3", "Segunda Federación Group 3", "Spain",
           soccerway="spain/segunda-rfef-group-3"),
    League("ESP_4_segunda-federacion-group-4", "Segunda Federación Group 4", "Spain",
           soccerway="spain/segunda-rfef-group-4"),
    League("ESP_4_segunda-federacion-group-5", "Segunda Federación Group 5", "Spain",
           soccerway="spain/segunda-rfef-group-5"),
    League("ITA_3_serie-c-group-a", "Serie C Group A", "Italy",
           soccerway="italy/serie-c-group-a"),
    League("ITA_3_serie-c-group-b", "Serie C Group B", "Italy",
           soccerway="italy/serie-c-group-b"),
    League("ENG_7_southern-league-premier-south", "Southern League Premier South", "England",
           soccerway="england/southern-league-premier-south"),
    League("ENG_7_southern-league-premier-central", "Southern League Premier Central", "England",
           soccerway="england/southern-league-premier-central"),
    League("ENG_7_isthmian-league-premier", "Isthmian League Premier Division", "England",
           soccerway="england/isthmian-league-premier-division"),
    League("POR_3_campeonato-de-portugal-group-a", "Campeonato de Portugal Group A", "Portugal",
           soccerway="portugal/campeonato-de-portugal-group-a"),
    League("POR_3_campeonato-de-portugal-group-b", "Campeonato de Portugal Group B", "Portugal",
           soccerway="portugal/campeonato-de-portugal-group-b"),
    League("POR_3_campeonato-de-portugal-group-c", "Campeonato de Portugal Group C", "Portugal",
           soccerway="portugal/campeonato-de-portugal-group-c"),
    League("POR_3_campeonato-de-portugal-group-d", "Campeonato de Portugal Group D", "Portugal",
           soccerway="portugal/campeonato-de-portugal-group-d"),
    League("GRE_3_gamma-ethniki-group-1", "Gamma Ethniki Group 1", "Greece",
           soccerway="greece/gamma-ethniki-group-1"),
    League("GRE_3_gamma-ethniki-group-2", "Gamma Ethniki Group 2", "Greece",
           soccerway="greece/gamma-ethniki-group-2"),
    League("GRE_3_gamma-ethniki-group-3", "Gamma Ethniki Group 3", "Greece",
           soccerway="greece/gamma-ethniki-group-3"),
    League("GRE_3_gamma-ethniki-group-4", "Gamma Ethniki Group 4", "Greece",
           soccerway="greece/gamma-ethniki-group-4"),
    League("GRE_3_gamma-ethniki-group-5", "Gamma Ethniki Group 5", "Greece",
           soccerway="greece/gamma-ethniki-group-5"),
    League("GRE_3_gamma-ethniki-group-6", "Gamma Ethniki Group 6", "Greece",
           soccerway="greece/gamma-ethniki-group-6"),
    League("GRE_3_gamma-ethniki-group-7", "Gamma Ethniki Group 7", "Greece",
           soccerway="greece/gamma-ethniki-group-7"),
    League("GRE_3_gamma-ethniki-group-8", "Gamma Ethniki Group 8", "Greece",
           soccerway="greece/gamma-ethniki-group-8"),
    League("GRE_3_gamma-ethniki-group-9", "Gamma Ethniki Group 9", "Greece",
           soccerway="greece/gamma-ethniki-group-9"),
    League("GRE_3_gamma-ethniki-group-10", "Gamma Ethniki Group 10", "Greece",
           soccerway="greece/gamma-ethniki-group-10"),

    # --- added 2026-12-13: leagues SportyBet prices in depth ----------------
    # Soccerway slugs checked live on 2026-12-13 (200 on /standings/).
    League("NGA_1_npfl", "Nigeria Premier League", "Nigeria",
           soccerway="nigeria/npfl"),
    League("GHA_1_premier-league", "Ghana Premier League", "Ghana",
           soccerway="ghana/premier-league"),
    League("PER_1_liga-1", "Liga 1", "Peru",
           espn="per.1", calendar_year=True, soccerway="peru/liga-1"),
    League("UAE_1_uae-league", "UAE Pro League", "United Arab Emirates",
           soccerway="united-arab-emirates/uae-league"),
    League("IRQ_1_stars-league", "Iraq Stars League", "Iraq",
           soccerway="iraq/stars-league"),
    League("JOR_1_premier-league", "Jordan Premier League", "Jordan",
           soccerway="jordan/premier-league"),
    League("KUW_1_premier-league", "Kuwait Premier League", "Kuwait",
           soccerway="kuwait/premier-league"),
    League("BHR_1_premier-league", "Bahrain Premier League", "Bahrain",
           soccerway="bahrain/premier-league"),
    League("TAN_1_ligi-kuu-bara", "Ligi Kuu Bara", "Tanzania",
           soccerway="tanzania/ligi-kuu-bara"),
    League("BIH_1_wwin-liga", "WWin Liga BiH", "Bosnia and Herzegovina",
           soccerway="bosnia-and-herzegovina/wwin-liga-bih"),
    League("CRC_1_primera-division", "Primera División", "Costa Rica",
           soccerway="costa-rica/primera-division"),
    League("JAM_1_premier-league", "Jamaica Premier League", "Jamaica",
           soccerway="jamaica/premier-league"),
    League("ECU_1_liga-pro", "LigaPro Serie A", "Ecuador",
           espn="ecu.1", soccerway="ecuador/liga-pro"),
    League("ALB_1_abissnet-superiore", "Abissnet Superiore", "Albania",
           soccerway="albania/abissnet-superiore"),
    League("ITA_3_serie-c-group-c", "Serie C Group C", "Italy",
           soccerway="italy/serie-c-group-c"),
    League("POR_3_liga-3", "Liga 3", "Portugal",
           soccerway="portugal/liga-3"),
    League("UEFA_CUP_nations-league", "UEFA Nations League", "UEFA",
           espn="uefa.nations", soccerway="europe/uefa-nations-league"),
    League("ALG_1_ligue-1", "Ligue 1", "Algeria",
           soccerway="algeria/ligue-1"),
]

ALL: list[League] = TOP5 + UEFA + CUPS + OTHERS

BY_FOLDER: dict[str, League] = {lg.folder: lg for lg in ALL}

# Full-season match counts for the tracked double round-robin leagues.
# Single source of truth: builder.reconcile_overshoot() drops cross-source
# duplicate rows against these, scripts/check_data.py fails the build when a
# league still misses the mark. Add a league here only if its format is a
# fixed double round robin (18 clubs = 306, 20 = 380, 24 = 552).
EXPECTED_TOTALS: dict[str, int] = {
    "ENG_1_premier-league": 380,
    "ENG_2_championship": 552,
    "ENG_3_league-one": 552,
    "ENG_4_league-two": 552,
    "GER_1_bundesliga": 306,
    "GER_2_2-bundesliga": 306,
    "GER_3_3-liga": 380,
    "ESP_1_la-liga": 380,
    "ITA_1_serie-a": 380,
    "FRA_1_ligue-1": 306,
    "FRA_2_ligue-2": 306,
    "POR_1_primeira-liga": 306,
    "NED_1_eredivisie": 306,
    "TUR_1_super-lig": 306,
}
