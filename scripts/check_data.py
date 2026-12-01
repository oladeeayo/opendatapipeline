"""Validate data/ folder correctness (run after build.py).

Usage: python scripts/check_data.py [--season 2627] [--grace-days 7]

Exit code 1 only when a problem is FATAL:

  * the league produced no data at all (nothing to publish for it), or
  * the problem has been present for --grace-days days already, or
  * many leagues fail at once (a shared source outage).

Everything else is TOLERATED for the grace period: it is printed, recorded in
build_state.json and does NOT block the publish. A brand-new single-league
hiccup costs a warning line, not the day's dataset.

DATA ERRORS (reported; tolerated unless wholesale/systemic or older than the
grace period)
  - results row without date or FT score; goals out of range 0..25
  - HT score exceeding FT score in a component
  - fixture row without a date
  - exact duplicate rows inside one file
  - pinned full-season league totals mismatch (results+fixtures)
  - build_summary.json reporting league errors
WARNINGS (never fatal)
  - fixture dated in the past but still unplayed (stale postponement)
  - result dated in the future
  - a league pairing appearing more than twice (cups/UEFA excluded)
  - goal-minute row missing date/minute
  - a data/ folder that is not in leagues.py
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys
from collections import Counter

# scripts/ is sys.path[0] when run as a script; the totals live in leagues.py
# at the repo root so the builder and this gate can never disagree.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from leagues import ALL, EXPECTED_TOTALS as PINNED_TOTALS  # noqa: E402
import health  # noqa: E402

KNOWN_FOLDERS = {lg.folder for lg in ALL}
SEASON = "2627"
TODAY = dt.date.today()

# (folder, category, detail) — category is stable, detail is for humans
problems: list[tuple[str, str, str]] = []
warnings: list[str] = []


def load(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def problem(folder: str, category: str, detail: str) -> None:
    problems.append((folder, category, detail))


def check_results(folder: str, rows: list[dict]) -> None:
    for i, r in enumerate(rows, start=2):
        where = f"results[{i}] {r.get('home','')} v {r.get('away','')}"
        if not r.get("date"):
            problem(folder, "result_row", f"{where} — missing date")
        if r.get("ft_home") in (None, "") or r.get("ft_away") in (None, ""):
            problem(folder, "result_row", f"{where} — missing FT score")
        else:
            try:
                fh, fa = int(r["ft_home"]), int(r["ft_away"])
                if not (0 <= fh <= 25 and 0 <= fa <= 25):
                    problem(folder, "result_row", f"{where} — FT out of range {fh}-{fa}")
                if r.get("ht_home") not in (None, "") and r.get("ht_away") not in (None, ""):
                    hth, hta = int(r["ht_home"]), int(r["ht_away"])
                    if hth > fh or hta > fa:
                        problem(folder, "result_row",
                                f"{where} — HT {hth}-{hta} exceeds FT {fh}-{fa}")
            except ValueError:
                problem(folder, "result_row", f"{where} — non-integer score")
        d = r.get("date")
        if d:
            try:
                rd = dt.date.fromisoformat(d)
                if rd > TODAY + dt.timedelta(days=1):
                    problem(folder, "result_future", f"{where} — result dated in the future ({d})")
            except ValueError:
                problem(folder, "result_row", f"{where} — bad date {d!r}")


def check_fixtures(folder: str, rows: list[dict]) -> None:
    pairs: Counter = Counter()
    no_time: list[str] = []
    for i, r in enumerate(rows, start=2):
        where = f"fixtures[{i}] {r.get('home','')} v {r.get('away','')}"
        d = r.get("date")
        if not d:
            problem(folder, "fixture_row", f"{where} — missing date")
            continue
        try:
            fd = dt.date.fromisoformat(d)
        except ValueError:
            problem(folder, "fixture_row", f"{where} — bad date {d!r}")
            continue
        if fd < TODAY - dt.timedelta(days=2):
            warnings.append(f"{folder}: {where} — past-dated unplayed fixture ({d}), stale postponement?")
        pairs[(r.get("home", ""), r.get("away", ""))] += 1
        if not r.get("time"):
            no_time.append(f"{r.get('home', '')} v {r.get('away', '')}")
    if no_time:
        warnings.append(
            f"{folder}: {len(no_time)}/{len(rows)} fixtures have no kickoff time "
            f"(e.g. {no_time[0]})"
        )
    if "CUP" not in folder and not folder.startswith("UEFA"):
        for (h, a), n in pairs.items():
            if n > 2:
                warnings.append(f"{folder}: pairing '{h} v {a}' appears {n} times (expected 2)")


def check_goals(folder: str, rows: list[dict]) -> None:
    for i, r in enumerate(rows, start=2):
        where = f"goals[{i}] {r.get('home','')} v {r.get('away','')}"
        if not r.get("date"):
            problem(folder, "goals_row", f"{where} — missing date")
        if not r.get("minute"):
            problem(folder, "goals_row", f"{where} — missing minute")


def main() -> int:
    global SEASON
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", default=SEASON,
                    help="season tag used in the CSV filenames (default 2627)")
    ap.add_argument("--grace-days", type=int, default=7,
                    help="days a problem may persist before it fails the build (default 7)")
    ap.add_argument("--state", default=os.path.join(ROOT, health.DEFAULT_STATE),
                    help="path to the build health ledger")
    ap.add_argument("--strict", action="store_true",
                    help="no grace: every problem is fatal (use for one-off audits)")
    args = ap.parse_args()
    SEASON = args.season
    grace_days = 0 if args.strict else args.grace_days

    if not os.path.isdir("data"):
        print("ERROR: data/ not found — run build.py first")
        return 1

    totals: Counter = Counter()
    for folder in sorted(os.listdir("data")):
        fdir = os.path.join("data", folder)
        if not os.path.isdir(fdir):
            continue
        res_path = os.path.join(fdir, f"results_{SEASON}.csv")
        fix_path = os.path.join(fdir, f"fixtures_{SEASON}.csv")
        goals_path = os.path.join(fdir, f"goals_{SEASON}.csv")

        if not os.path.exists(res_path):
            if folder in KNOWN_FOLDERS:
                # whole league absent: fatal immediately, there is nothing
                # to publish for it
                problem(folder, "missing_results", f"missing results_{SEASON}.csv")
            else:
                warnings.append(f"{folder}: not in leagues.py and has no "
                                f"results_{SEASON}.csv (stale folder?)")
            continue
        res_rows = load(res_path)
        totals[folder] += len(res_rows)
        if not res_rows and not os.path.exists(fix_path):
            problem(folder, "empty_board", "league has no results and no fixtures")
        check_results(folder, res_rows)
        seen = Counter(tuple(sorted(r.items())) for r in res_rows)
        for row, n in seen.items():
            if n > 1:
                problem(folder, "duplicate_rows",
                        f"{n} identical result rows ({row[:6]}…)")

        fix_rows = load(fix_path) if os.path.exists(fix_path) else []
        totals[folder] += len(fix_rows)
        check_fixtures(folder, fix_rows)

        if os.path.exists(goals_path):
            check_goals(folder, load(goals_path))

    for folder, want in PINNED_TOTALS.items():
        got = totals.get(folder, 0)
        if got != want:
            problem(folder, "pinned_total", f"total rows {got} != pinned {want}")

    if os.path.exists("build_summary.json"):
        with open("build_summary.json", encoding="utf-8") as fh:
            summary = json.load(fh)
        if summary.get("errors"):
            problem("build_summary", "build_error", f"summary errors: {summary['errors']}")
        for league in summary.get("leagues", []):
            folder = league.get("folder", league.get("league", "unknown"))
            if league.get("errors"):
                problem(folder, "build_error", f"build errors: {league['errors']}")
            for warn in league.get("warnings") or []:
                warnings.append(f"{folder}: {warn}")
        issues = summary.get("issues") or summary.get("data_issues") or []
        if issues:
            problem("build_summary", "build_error", f"data issues: {issues}")
    else:
        warnings.append("build_summary.json missing")

    state = health.load(args.state)
    before = health.signature(state)
    fatal, tolerated = health.compare(
        state, problems, grace_days=max(grace_days, 0), universe=len(totals)
    )
    health.save(state, args.state)
    # only a NEW or CLEARED problem is worth a commit back to the repo
    flag = os.path.join(ROOT, ".cache", "build_state_changed")
    try:
        if health.signature(state) != before:
            os.makedirs(os.path.dirname(flag), exist_ok=True)
            open(flag, "w").close()
        elif os.path.exists(flag):
            os.remove(flag)
    except OSError:
        pass

    lines = [f"### data check — {TODAY.isoformat()}", ""]
    lines.append(f"- folders: {len(totals)}  rows: {sum(totals.values())}")
    lines.append(f"- fatal: **{len(fatal)}**  within grace: {len(tolerated)}  "
                 f"warnings: {len(warnings)}")
    if tolerated:
        lines += ["", f"#### Within the {grace_days}-day grace period (publishes anyway)"]
        for e in tolerated[:50]:
            lines.append(f"- {e['folder']}: {e['detail']} — {e['why']}")
    if fatal:
        lines += ["", "#### FATAL"]
        for e in fatal[:100]:
            lines.append(f"- {e['folder']}: {e['detail']} — {e['why']}")
    if warnings:
        lines += ["", "#### Warnings"] + [f"- {w}" for w in warnings[:100]]
    report = "\n".join(lines)
    print(report)

    for e in tolerated:
        print(f"::warning::{e['folder']} ({e['category']}): {e['detail']} — {e['why']}")
    for e in fatal:
        print(f"::error::{e['folder']} ({e['category']}): {e['detail']} — {e['why']}")

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(report + "\n")
    return 1 if fatal else 0


if __name__ == "__main__":
    sys.exit(main())
