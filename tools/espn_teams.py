"""Write deephack/modes/league_teams.py: the teams of every league the Sports mode knows, from ESPN's feed.

    python tools/espn_teams.py

Run it when a season begins: football's leagues change with promotion and relegation, and the Champions
League and the Europa League have other clubs every year. A team is saved in the settings by its
abbreviation; where two of a league share one (Celta Vigo and Celtic in the Europa League), the second
gets its number added. The NBA's are kept in the feed's own spelling (GS, NO, NY, SA, UTAH, WSH).
"""
from __future__ import annotations

import gzip
import json
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deephack.modes import leagues  # noqa: E402

OUT = ROOT / "deephack" / "modes" / "league_teams.py"


def get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (deephack)", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=20) as r:
        raw = r.read()
        return json.loads(gzip.decompress(raw) if r.headers.get("Content-Encoding") == "gzip" else raw)


def teams_of(league: leagues.League) -> list[tuple[str, str, str]]:
    data = get(league.api + "teams?limit=1000")
    out, taken = [], set()
    listed = [t["team"] for t in data["sports"][0]["leagues"][0]["teams"]]
    for team in sorted(listed, key=lambda t: t["displayName"].casefold()):
        key = team["abbreviation"]
        if key in taken:
            key = f"{key}.{team['id']}"
        taken.add(key)
        out.append((key, str(team["id"]), team["displayName"]))
    return out


def main() -> None:
    lines = ['"""The teams of each league, as (what the settings save, the feed\'s number, the name).',
             "", "Written by tools/espn_teams.py from ESPN's feed: do not edit by hand.", '"""', "", "TEAMS = {"]
    for league in leagues.LEAGUES:
        teams = teams_of(league)
        print(f"{league.name}: {len(teams)} teams")
        lines.append(f"    {league.key!r}: (")
        for key, number, name in teams:
            lines.append(f"        ({json.dumps(key, ensure_ascii=False)}, {json.dumps(number)}, {json.dumps(name, ensure_ascii=False)}),")
        lines.append("    ),")
    lines.append("}")
    OUT.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    print("written:", OUT)


if __name__ == "__main__":
    main()
