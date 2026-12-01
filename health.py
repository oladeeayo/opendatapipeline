"""Failure grace period: one bad league must not block the whole publish.

A problem is identified by ``(folder, category)`` — never by its message,
which changes every day. The day it appears it is TOLERATED: the build
publishes, the problem is reported, and it is recorded in
``build_state.json``. It becomes FATAL only when

  * it is still there ``grace_days`` (default 7) after it was first seen, or
  * it is WHOLESALE — the league produced no data at all, so there is nothing
    to publish for it, or
  * it is SYSTEMIC — many leagues (or one category across many leagues) fail
    at once. Waiting a week would publish a shredded dataset, and a shared
    provider outage is not a single league's problem.

State lives in ``build_state.json`` at the repo root, so it survives the
ephemeral CI runner: the workflow commits it back after every run.
"""
from __future__ import annotations

import datetime as dt
import json
import os

DEFAULT_STATE = "build_state.json"

# Nothing at all to publish for this league -> fatal on day one.
WHOLESALE = {"missing_results", "empty_board"}


def load(path: str = DEFAULT_STATE) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("problems"), dict):
            data.setdefault("version", 1)
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "problems": {}}


def signature(state: dict) -> tuple:
    """The part of the ledger that matters: which problems exist and since when.

    ``last_seen``/``count`` tick every run; committing those would add a
    commit per day for one lingering, tolerated problem.
    """
    return tuple(sorted((k, str(v.get("first_seen")))
                        for k, v in (state.get("problems") or {}).items()))


def save(state: dict, path: str = DEFAULT_STATE) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)


def _iso(d: dt.date) -> str:
    return d.isoformat()


def _date(s) -> dt.date | None:
    try:
        return dt.date.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def compare(state: dict, problems: list[tuple[str, str, str]], *,
            today: dt.date | None = None, grace_days: int = 7,
            universe: int | None = None, systemic_min: int = 10,
            systemic_ratio: float = 0.25) -> tuple[list[dict], list[dict]]:
    """Classify this run's problems against the recorded history.

    ``problems`` is a list of ``(folder, category, detail)``. Returns
    ``(fatal, tolerated)``; each entry is a dict carrying ``why`` plus
    ``first_seen`` / ``escalates_on`` for the report. Mutates ``state``.
    """
    today = today or dt.date.today()
    entries = state.setdefault("problems", {})
    seen: set[str] = set()
    folders: set[str] = set()
    per_category: dict[str, set[str]] = {}
    rows: list[dict] = []

    for folder, category, detail in problems:
        key = f"{folder}|{category}"
        seen.add(key)
        folders.add(folder)
        per_category.setdefault(category, set()).add(folder)
        previous = entries.get(key) or {}
        first = _date(previous.get("first_seen")) or today
        entries[key] = {
            "first_seen": _iso(first),
            "last_seen": _iso(today),
            "detail": detail,
            "count": int(previous.get("count") or 0) + 1,
        }
        rows.append({
            "folder": folder,
            "category": category,
            "detail": detail,
            "first_seen": first,
            "days": (today - first).days,
            "escalates_on": _iso(first + dt.timedelta(days=grace_days)),
        })

    # A shared cause (provider outage, code regression) hits at least a block
    # of leagues, not three or four: those are independent bad rows and they
    # get the same grace period as any other single-league problem.
    if universe and universe >= 10:
        floor = max(systemic_min, int(systemic_ratio * universe))
    else:
        floor = systemic_min
    one_category_widespread = (bool(per_category)
                               and max(len(f) for f in per_category.values()) >= floor)
    systemic = one_category_widespread or len(folders) >= floor

    fatal: list[dict] = []
    tolerated: list[dict] = []
    for row in rows:
        if row["category"] in WHOLESALE:
            row["why"] = "whole league produced no data"
            fatal.append(row)
        elif systemic:
            row["why"] = "systemic: many leagues failing at once"
            fatal.append(row)
        elif row["days"] >= grace_days:
            row["why"] = f"still failing {row['days']}d after first seen"
            fatal.append(row)
        else:
            row["why"] = f"within grace, escalates {row['escalates_on']}"
            tolerated.append(row)

    # forget problems that have been quiet for twice the window
    horizon = today - dt.timedelta(days=2 * max(grace_days, 1))
    for key in list(entries):
        last = _date(entries[key].get("last_seen"))
        if key not in seen and (last is None or last < horizon):
            del entries[key]
    return fatal, tolerated
