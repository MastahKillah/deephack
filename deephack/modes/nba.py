"""Sports: the two most recent results and the next two games, for one team or a whole league.

It began as the NBA mode, and is still saved as "nba". The leagues it knows, and what differs from one
sport to another, are in leagues.py (issue #68): the NFL and the NHL have the NBA's pages with their own
periods; football (soccer) has the home team first, the minute as the feed writes it for a clock, and its
goals with their scorers where the others have points per period. An NFL game that is on has its down and
distance under the score, and a ball beside the team that has it (issue #73).

With a team picked, its games in progress take over the screen as a big scoreboard. On DeepCool's own
firmware it is redrawn every few minutes (never play by play: every redraw is a write to the cooler's flash).

**A game that is followed** (direct drawing firmware; issue #26). There a picture costs nothing, so the game
is asked for every five to ten seconds: its own address in the feed answers in 4 KB, and the feed says how
long an answer is good for (the day's scoreboard is made anew every ten seconds). The score, the period and
the points per period are redrawn as they change. The game clock on the screen runs down to the feed's, a
second a second, and stops there: it is an answer behind and never jumps back, however often the game
stops. A basket lights its team's score in the team's colour for three seconds, and the pump head's lights
on that team's side with it. The final score stays for ten minutes, then the list of games is back.

**A second team** (issue #74) can be picked beside the first, of any league: a football club and an NBA
team. Each is its own requests to the feed. The list has each one's last game and its next (pick_of), under
a heading that names both, and every game says which league it is of. Either one's game takes over the
screen, and Auto's claim counts for both. When both play at once the one that began first has the screen,
and the other's score stands in a line under the scoreboard: that game is asked for every half minute. When
the first is over, its final score stays a minute and the other game has the screen. Each one's last game
has its highlights, the older game's first.

Data and logos come from ESPN's public (undocumented) scoreboard feed. Logos are downloaded on first use
and cached in %APPDATA%\\deephack\\cache, a folder for each league; nothing is bundled with the app.

**Highlights** (a setting, off unless switched on; needs the direct drawing firmware; every league but the
WNBA: issue #75). When the picked team's game is over, its highlights are looked for on YouTube (highlights.py:
both teams and the day in the title, or the NFL's season and week, or a football match's on the league's
or a club's own channel by the day they were put up, or none), every ten minutes until they are there, and
played once, between the final score above and the points per period below (football's goals). Then the
scores are back. The "Highlights" button plays the last game's again, or ends them.
"""
from __future__ import annotations

import asyncio
import gzip
import io
import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter

from .. import highlights, light, net, render
from ..config import config_dir
from ..render import H, W
from . import video
from .base import Mode, Part, Setting
from .leagues import BY_KEY, LEAGUES, NBA, League

API = NBA.api            # (the NBA's: every league has its own, League.api)
LOGO_HOST_SUFFIX = ".espncdn.com"
RETRY_SECONDS = 120
GAME_HOURS = NBA.sport.game_hours      # roughly how long a game lasts, tip-off to final (each sport has its own)
# A game that is followed (direct drawing firmware)
LIVE_ASK = 10.0          # seconds between two looks at a game that is on, at most: the day's scoreboard is made anew
                         # every ten seconds, so there is nothing newer to be had from it sooner ...
LIVE_QUICK = 5.0         # ... and at least: the game's own address says its answers are good for a second or two
HALF_ASK = 30.0          # ... at halftime
TIPOFF_ASK = 30.0        # ... while a game should have begun and the feed does not say so yet
TIPOFF_HOUR = 3600.0     # ... which is believed for this long after the time it was to begin (a game that was put
                         # off stays in the list as one to come)
LEAGUE_ASK = 60.0        # the league's page, or a team's that keeps the list, while one of its games is on
LIVE_RETRY = 30.0        # after the feed could not be reached during a game
FINAL_SECONDS = 600.0    # the scoreboard stays this long after the final
ASK_WAIT = 0.02          # seconds a picture waits for the feed's answer (it is asked beside the drawing, so that the
                         # clock goes on running meanwhile); the answer is drawn by the picture after it
CHASE_MAX = 20.0         # the clock on the screen is never more than this behind the feed's, in seconds of the game
BESIDE_ASK = 30.0        # a second team's game that is on at the same time: seconds between two looks at it (it is a
                         # line under the scoreboard, without a clock)
FINAL_BESIDE = 60.0      # ... and the final score stays for this long, when that other game is still on: then it
                         # has the screen
BESIDE_TOP = 592         # ... where its line begins on the scoreboard
FLASH, FLASH_HOLD, FLASH_TICK = 3.0, 0.8, 0.05     # seconds a basket is lit, how long at full, between its pictures
CLOCK_TICK, LAST_MINUTE_TICK = 0.2, 0.1            # seconds between two looks at a clock that runs (it is drawn when
                                                   # what it says changes: every second, every tenth in the last minute)
HEAD_TOP, HEAD_ROWS = 16, 48                       # the rows the clock is written in: all a running clock changes,
                                                   # and multiples of 16, so that they alone are sent (base.Part)
# Highlights
REEL_HOURS = 24          # hours after tip-off in which a game's highlights are played by themselves (a game
                         # in the American evening is over at breakfast in Europe, and seen after work)
LOOK_EVERY = 600.0       # seconds between two looks for them: they come half an hour to an hour after the final,
                         # and YouTube's search does not find them every time
REEL_TOP, REEL_SIZE = 176, (W, 270)       # where the video is on its page: the whole width, as wide pictures are
REEL_PART = 288          # rows of the page that change while it plays: the video and the line under it. A multiple
                         # of 16, so that a cooler that can is sent these rows only (base.Part)

TEAMS = tuple((team.key, team.name) for team in NBA.teams)        # the NBA's, as they always were
# what the feed calls a game that stands still (status.type.name), whatever words it has for it
BREAKS = ("STATUS_HALFTIME", "STATUS_END_PERIOD", "STATUS_DELAYED", "STATUS_RAIN_DELAY", "STATUS_SUSPENDED",
          "STATUS_END_OF_REGULATION", "STATUS_END_OF_EXTRATIME")

BG_TOP, BG_BOTTOM = (22, 28, 48), (10, 12, 22)
CARD = (255, 255, 255, 18)
TEXT, MUTED, DIM = (244, 246, 252), (150, 158, 180), (112, 120, 142)
RED_ZONE = (255, 138, 128)       # the NFL's down and distance, inside the 20
ORANGE, LIVE, OVER = (238, 122, 48), (240, 84, 84), (84, 92, 118)


@dataclass(frozen=True)
class Side:
    abbr: str
    score: str | None
    winner: bool
    logo: str | None
    record: str | None = None          # "11-4"
    lines: tuple[int, ...] = ()        # points per period
    color: str | None = None           # hex, without '#'
    id: str = ""                       # the feed's number for the team
    key: str = ""                      # what the team is called in the settings, when that is not `abbr` (two
                                       # teams of a league with one abbreviation: League.key_of)
    name: str = ""                     # the feed's names for the team, whole and short ("Manchester United",
    short: str = ""                    # "Man Utd"): what a football match's highlights are looked for by


def _key(side: Side) -> str:
    """What a side's team is called in the settings."""
    return side.key or side.abbr


@dataclass(frozen=True)
class Game:
    when: datetime          # local time
    state: str              # pre | in | post, and "off" for one that was called off or put off
    detail: str             # "Final", "Final/OT", "7:32 - 3rd", "Halftime", "FT", "HT", ...
    period: int
    away: Side
    home: Side
    clock: str = ""         # game clock in the current period, "7:32"
    left: float | None = None      # ... in seconds, when the feed says it so (and the clock runs down)
    id: str = ""            # the feed's number for the game
    league: League = NBA
    status: str = ""        # the feed's name for where the game is: "STATUS_HALFTIME"
    notes: tuple = ()       # football: the goals, as (home | away, the minute as the feed writes it, who, pen | og | "")
    playoff: bool = False   # (hockey: a fifth period is overtime again, and not the shootout)
    cup: str = ""           # football: the competition, when it is another than the league picked ("Champions League")
    down: str = ""          # the NFL, between two plays: "1st & 10 at CAR 28", as the feed writes it
    ball: str = ""          # ... and who has the ball: home | away
    red: bool = False       # ... inside the other team's 20 yards
    week: int = 0           # the NFL: the feed's number for the week of the season, or of the playoffs (its
                            # highlights are titled by it); 0 before the season
    of: str = ""            # football: `cup` as the feed's own name for that competition ("uefa.champions"): whose
                            # channel the match's highlights are on goes by it


def sides(game: Game) -> tuple[Side, Side]:
    """The two teams as they are written: the one on the left first. Away at home, but football's home
    team comes first."""
    return (game.home, game.away) if game.league.sport.home_first else (game.away, game.home)


def versus(game: Game) -> str:
    """'MEM @ GS', and football's 'ARS v CHE'."""
    one, two = sides(game)
    return f"{one.abbr} {'v' if game.league.sport.home_first else '@'} {two.abbr}"


def score_line(game: Game) -> str:
    """'MEM 83 – 78 GS'."""
    one, two = sides(game)
    return f"{one.abbr} {one.score or 0} – {two.score or 0} {two.abbr}"


def _max_age(header: str | None) -> float | None:
    """For how many seconds an answer is good, by its Cache-Control header."""
    for part in (header or "").split(","):
        name, _, value = part.strip().partition("=")
        if name.lower() == "max-age":
            try:
                return float(value)
            except ValueError:
                return None
    return None


def _get(url: str) -> tuple[dict, float | None]:
    """An answer of the feed, and for how many seconds the feed calls it good. Asked for packed: the day's
    scoreboard is 118 KB as it is and 11 KB so."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (deephack)", "Accept-Encoding": "gzip"})
    with net.urlopen(req, timeout=12) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw), _max_age(r.headers.get("Cache-Control"))


def _get_json(url: str) -> dict:
    return _get(url)[0]


def _score(value) -> str | None:
    if isinstance(value, dict):
        value = value.get("displayValue")
    return str(value) if value not in (None, "") else None


def _agreed(score: str | None, lines: tuple[int, ...], period: int) -> tuple[str | None, tuple[int, ...]]:
    """A side's score and its points per period while the game is on, made to say the same. The feed changes
    the two some six seconds apart, and either of them first (measured on a game, 29 Nov 2026): for that
    long after a basket the table did not add up to the number above it. The higher of the two is the newer
    one, so a basket is also known as soon as either has it."""
    if not lines or score is None or not score.isdigit():
        return score, lines
    points, told = int(score), sum(lines)
    if points > told:
        lines = lines + (0,) * (period - len(lines))       # a period that has just begun has no line yet
        lines = lines[:-1] + (lines[-1] + points - told,)
    return str(max(points, told)), lines


def _notes(comp: dict) -> tuple:
    """Football: a match's goals from its `details`, in the order they fell. An own goal is filed under the
    team it counts for (so a team's goals add up to its score: 118 matches of November 2026 looked at), with
    the player who put it in. Those of a shootout are not goals of the match."""
    where = {str(c["team"].get("id")): c["homeAway"] for c in comp["competitors"]}
    out = []
    for d in comp.get("details") or []:
        if not isinstance(d, dict) or not d.get("scoringPlay") or d.get("shootout"):
            continue
        side = where.get(str((d.get("team") or {}).get("id")))
        who = next((a.get("shortName") or a.get("displayName") or "" for a in d.get("athletesInvolved") or [] if isinstance(a, dict)), "")
        if side:
            out.append((side, str((d.get("clock") or {}).get("displayValue") or ""), who,
                        "og" if d.get("ownGoal") else "pen" if d.get("penaltyKick") else ""))
    return tuple(out)


def _counted(score: str | None, goals: int) -> str | None:
    """Football while the match is on: a side's score is at least the goals the feed has filed for it. The two
    are changed apart, as basketball's score and points per quarter are (_agreed): on a match of 30 Nov 2026 a
    goal's scorer stood under a score of 0 – 0 for ten seconds. The goals filed add up to the score in every
    finished match looked at (_notes), so the higher of the two is the newer."""
    if score is None or not score.isdigit():
        return score
    return str(max(int(score), goals))


def _cup(event: dict, league: League) -> str:
    """Football: the competition a club's match is of, when it is not the league the club was picked under.
    Only a team's list of games says so; a match's own address does not (fetch_one keeps what was known)."""
    of = event.get("league")
    if not league.sport.by_number or not isinstance(of, dict) or of.get("slug") in (None, league.key):
        return ""
    return str(of.get("abbreviation") or of.get("name") or "").removeprefix("UEFA ")


def _of(event: dict, league: League) -> str:
    """Football: the feed's own name for that competition ("esp.1"), when it is another than the league picked."""
    return str((event.get("league") or {}).get("slug") or "") if _cup(event, league) else ""


def _down(comp: dict, state: str, status: str, period: int) -> tuple[str, str, bool]:
    """The NFL between two plays: the down and distance in the feed's words, which side has the ball, and
    whether it is in the red zone. From the game's `situation`, which changes once a play (every 40 seconds
    or so) and says where the next one begins. Read on a recorded game (Carolina at Tampa Bay, 1 Dec 2026):

    - after a score there is no down until the kick-off. The feed gives none at first, then for the three
      minutes of the break one that never was ("1st & 10 at TB 20", the team that scored on the ball, in
      the red zone). The last play's drive says it ended in a score: no down then, but for the kick-off
    - a kick-off names nobody on the ball; its play is filed under the team that caught it
    - the break after the first and third quarter keeps the down, as the game does; the half and the end
      of regulation do not (a kick-off follows)
    """
    s = comp.get("situation")
    if state != "in" or not isinstance(s, dict) or status in ("STATUS_HALFTIME", "STATUS_END_OF_REGULATION") \
            or (status == "STATUS_END_PERIOD" and period % 2 == 0):
        return "", "", False
    last = s.get("lastPlay") if isinstance(s.get("lastPlay"), dict) else {}
    kickoff = (last.get("type") or {}).get("text") == "Kickoff"
    result = str((last.get("drive") or {}).get("result") or "").upper()
    words = str(s.get("downDistanceText") or "")
    if not words or (not kickoff and ("TD" in result or result.startswith("FG") or result in ("SF", "SAFETY"))):
        return "", "", False
    where = {str(c["team"].get("id")): c["homeAway"] for c in comp["competitors"]}
    has = s.get("possession") or ((last.get("team") or {}).get("id") if kickoff else None)
    return words, where.get(str(has), ""), bool(s.get("isRedZone"))


def _season(event: dict) -> tuple[bool, int]:
    """Whether a game is of the playoffs, and the feed's number for its week (the NFL's: of the season, or of
    the playoffs; 0 before the season, and where there are no weeks). Which part of the season it is, the
    scoreboard says under `season` and a team's list of games under `seasonType`."""
    part = (event.get("seasonType") or {}).get("type") or (event.get("season") or {}).get("type")
    week = (event.get("week") or {}).get("number")
    return part == 3, week if part in (2, 3) and isinstance(week, int) else 0


def parse_event(event: dict, league: League = NBA) -> Game | None:
    """Normalise an event from either the scoreboard or a team schedule (their shapes differ slightly)."""
    try:
        comp = event["competitions"][0]
        status = comp.get("status") or event["status"]
        kind = status["type"]
        state, period = kind["state"], int(status.get("period") or 0)
        if state == "post" and kind.get("completed") is False:
            state = "off"                                  # called off or put off: no result, and not to come
        notes = () if league.sport.table else _notes(comp)
        sides = {}
        for c in comp["competitors"]:
            team = c["team"]
            logo = team.get("logo") or next((l.get("href") for l in team.get("logos") or [] if l.get("href")), None)
            records = c.get("records") or c.get("record") or []
            record = next((r["summary"] for r in records if isinstance(r, dict) and r.get("summary")), None)
            lines = tuple(int(l.get("value") or 0) for l in c.get("linescores") or [] if isinstance(l, dict))
            score = _score(c.get("score"))
            if state == "in":
                score, lines = _agreed(score, lines, period)
                if notes:
                    score = _counted(score, sum(1 for note in notes if note[0] == c["homeAway"]))
            number = str(team.get("id") or "")
            key = league.key_of(number, team["abbreviation"])
            called = (str(team.get("displayName") or ""), str(team.get("shortDisplayName") or "")) if league.sport.by_number else ("", "")
            sides[c["homeAway"]] = Side(team["abbreviation"], score, bool(c.get("winner")), logo,
                                        record, lines, team.get("color"), number, key if key != team["abbreviation"] else "", *called)
        when = datetime.fromisoformat(event["date"].replace("Z", "+00:00")).astimezone()
        left = status.get("clock") if league.sport.counts_down else None
        down = _down(comp, state, str(kind.get("name") or ""), period) if league.sport.downs else ("", "", False)
        playoff, week = _season(event)
        return Game(when, state, kind.get("shortDetail") or "", period,
                    sides["away"], sides["home"], str(status.get("displayClock") or ""),
                    float(left) if isinstance(left, (int, float)) else None, str(event.get("id") or ""),
                    league, str(kind.get("name") or ""), notes,
                    playoff, _cup(event, league), *down, week, _of(event, league))
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None


def period_name(period: int, league: League = NBA, playoff: bool = False) -> str:
    return league.period_name(period, playoff)


def at_half(game: Game) -> bool:
    return game.status == "STATUS_HALFTIME" or "Half" in game.detail or game.detail == "HT"


def on_break(game: Game) -> bool:
    """The feed has words for where the game is ('Halftime', 'End of 3rd', 'HT') and no clock that runs."""
    return (not game.period or game.status in BREAKS or game.detail == "HT"
            or any(w in game.detail for w in ("Half", "End", "Delayed", "Postponed")))


def clock_text(left: float, tenths: bool = True) -> str:
    """Seconds on the game clock as a scoreboard writes them: 7:32, and 45.3 in a period's last minute
    where the sport counts tenths (basketball)."""
    if left >= 60 or not tenths:
        whole = math.ceil(left - 1e-6)
        return f"{whole // 60}:{whole % 60:02d}"
    return f"{math.floor(left * 10 + 1e-6) / 10:.1f}"


def live_label(game: Game, left: float | None = None) -> str:
    """'Q3 · 7:32', or the feed's own words for breaks ('Halftime', 'End of 3rd'). `left`: the seconds on
    the clock as the screen has them, when that is not the feed's own clock (a game that is followed).
    Football's clock is the minute as the feed writes it: 67', 90'+4'."""
    if on_break(game):
        return game.detail or "Live"
    sport = game.league.sport
    if not sport.counts_down:
        return game.clock or game.detail or "Live"
    if left is None:
        clock = game.clock if game.clock not in ("", "0.0", "0:00") else ""
    else:
        clock = clock_text(left, sport.tenths) if left > 0 else ""
    return game.league.period_name(game.period, game.playoff) + (f" · {clock}" if clock else "")


def pick(games: list[Game]) -> tuple[list[Game], list[Game]]:
    """(two most recent finished games, oldest first; next two games, live ones first)."""
    games = sorted(games, key=lambda g: g.when)
    past = [g for g in games if g.state == "post"][-2:]
    upcoming = [g for g in games if g.state in ("pre", "in")][:2]
    return past, upcoming


def same_game(game: Game) -> tuple:
    """What tells one game from every other, whichever team's list it is from."""
    if game.id:
        return (game.league.sport.name, game.id)
    return (game.league.key, game.when, _key(game.away), _key(game.home))


def pick_of(picked: list[tuple[list[Game], list[Game]]]) -> tuple[list[Game], list[Game]]:
    """One list of two results and two games to come out of several teams' (each as pick() gives it; issue
    #74): every team's last game and every team's next before any team's second, so that the team that
    plays once a week is not crowded out by the one that plays every other day. A game between two of the
    teams is there once."""
    def two(lists: list[list[Game]], newest: bool) -> list[Game]:
        chosen: dict[tuple, Game] = {}
        for rank in (0, 1):                                # (each list: the nearest game first)
            for game in sorted((games[rank] for games in lists if len(games) > rank), key=lambda g: g.when, reverse=newest):
                chosen.setdefault(same_game(game), game)
        return sorted(list(chosen.values())[:2], key=lambda g: g.when)

    return two([past[::-1] for past, _ in picked], True), two([upcoming for _, upcoming in picked], False)


def fetch_games(team: str, league: League = NBA) -> list[Game]:
    def parse(event: dict) -> Game | None:
        return parse_event(event, league)

    if team != "all":
        known = league.team(team)
        if league.sport.by_number and known is not None:    # football: by the team's number, and what is to
            address = league.wide + f"teams/{urllib.parse.quote(known.id)}/schedule"      # come is a list of its own.
            events = _get_json(address).get("events", []) + _get_json(address + "?fixture=true").get("events", [])
            games = {g.id or i: g for i, g in enumerate(map(parse, events)) if g}         # The club's matches of every
            return list(games.values())                                                   # competition, each one once
        events = _get_json(league.api + f"teams/{urllib.parse.quote(team.lower())}/schedule").get("events", [])
        return [g for g in map(parse, events) if g]
    # league wide: walk outwards from today, one day per request, until both lists are full
    games: dict[tuple, Game] = {}
    today = datetime.now().date()
    days = league.sport.search_days
    for offset in [0, -1, 1] + [s * d for d in range(2, days + 1) for s in (-1, 1)]:
        past, upcoming = pick(list(games.values()))
        if (offset < 0 and len(past) >= 2) or (offset > 0 and len(upcoming) >= 2):
            continue
        day = today + timedelta(days=offset)
        for event in _get_json(league.api + f"scoreboard?dates={day:%Y%m%d}").get("events", []):
            g = parse(event)
            if g:
                games[(g.when, _key(g.away), _key(g.home))] = g
    return list(games.values())


def live_candidate(upcoming: list[Game], now: datetime | None = None) -> Game | None:
    """The game in progress, or one that should be by its start time (the schedule can lag behind tip-off)."""
    now = now or datetime.now().astimezone()
    return next((g for g in upcoming if g.state == "in" or (g.state == "pre" and g.when <= now)), None)


def fetch_live(team: str, game: Game) -> Game | None:
    """Fresh state of one team's game from the scoreboard, which carries the clock and points per period."""
    us_date = (game.when.astimezone(timezone.utc) - timedelta(hours=5)).date()     # the feed files games by US date
    api = game.league.api
    if game.league.sport.by_number and game.id:            # football: a club's match of another competition is not
        try:                                               # on its league's scoreboard, but at its own address
            g = parse_event(_get_json(api + f"scoreboard/{urllib.parse.quote(game.id)}"), game.league)
        except urllib.error.HTTPError:
            g = None
        if g and team in (_key(g.away), _key(g.home)):
            return replace(g, cup=game.cup, of=game.of)
    for url in (api + "scoreboard", api + f"scoreboard?dates={us_date:%Y%m%d}"):
        for event in _get_json(url).get("events", []):
            g = parse_event(event, game.league)
            if g and team in (_key(g.away), _key(g.home)) and abs((g.when - game.when).total_seconds()) < 12 * 3600:
                return g
    return None


def fetch_one(team: str, game: Game) -> tuple[Game | None, float | None]:
    """A game that is on, as the feed has it this moment, and for how many seconds the feed calls that
    answer good (None: it did not say). From the game's own address, which is a thirtieth of the day's
    scoreboard; that address is written down nowhere, so when it does not answer the scoreboard is asked."""
    if game.id:
        try:
            data, good = _get(game.league.api + f"scoreboard/{urllib.parse.quote(game.id)}")
        except urllib.error.HTTPError:
            data = None
        g = parse_event(data, game.league) if isinstance(data, dict) else None
        if g and team in (_key(g.away), _key(g.home)):
            return replace(g, cup=game.cup, of=game.of), good
    return fetch_live(team, game), None


def ask_pace(game: Game, good: float | None) -> float:
    """Seconds until a game that is on is asked for again: when the answer is no longer good, within limits.
    Seldom at the half, and in hockey's intermissions, which are as long."""
    if at_half(game) or (game.league.sport.long_breaks and on_break(game)):
        return HALF_ASK
    return LIVE_ASK if good is None else min(LIVE_ASK, max(LIVE_QUICK, good + 0.5))


def due(upcoming: list[Game], now: datetime | None = None) -> bool:
    """A game is on, or was to begin within the last hour: the feed is worth asking often."""
    now = now or datetime.now().astimezone()
    return any(game.state == "in" or (game.state == "pre" and 0 <= (now - game.when).total_seconds() < TIPOFF_HOUR)
               for game in upcoming)


def scored(before: Game, after: Game) -> tuple[tuple[str, int], ...]:
    """Who has more points than at the last look, and how many more: (("GS", 3),)."""
    out = []
    for old, new in ((before.away, after.away), (before.home, after.home)):
        more = _points(new.score) - _points(old.score)
        if _key(old) == _key(new) and more > 0:
            out.append((_key(new), more))
    return tuple(out)


def glow(age: float) -> float:
    """How lit a basket is, `age` seconds after it was seen: full for a moment, then fading out."""
    if age <= FLASH_HOLD:
        return 1.0
    return max(0.0, 1 - (age - FLASH_HOLD) / (FLASH - FLASH_HOLD)) ** 1.5


def played_on(game: Game) -> date:
    """The day a game was played, as it is counted in the United States (and written in a video's title)."""
    return (game.when.astimezone(timezone.utc) - timedelta(hours=5)).date()


def reel_key(game: Game) -> str:
    """What a game's highlights are kept under. The NBA's as they always were; another league's with its
    name (Carolina at Tampa Bay is a game of the NFL and of the NHL)."""
    of = "" if game.league is NBA else f"{game.league.key}:"
    return f"{of}{played_on(game)}:{game.away.abbr}@{game.home.abbr}"


def asked_for(game: Game) -> highlights.Played:
    """A finished game as its highlights are looked for: the teams by their full names. A football match
    with what else its clubs are called (the feed's short name, and the words of a club's names that no
    other club of the league has in its own: "Celta" is one club, "Real" and "Madrid" are several) and
    with its score, which a title often has. It is asked for as a match of the competition it is of, when
    that is one whose channel is known: a club picked under the Champions League plays at home most weeks."""
    league = game.league

    def name(side: Side) -> str:
        team = league.team(_key(side))
        return side.name or (team.name if team is not None else side.abbr)
    if not league.sport.by_number:
        return highlights.Played(name(game.away), name(game.home), played_on(game), league.key, game.week, game.playoff)
    of = BY_KEY[game.of] if game.of in BY_KEY and game.of in highlights.RULES else league

    def also(side: Side) -> tuple[str, ...]:
        names = [n for n in (side.short, name(side)) if n]
        taken = {word for team in of.teams if team.id != side.id for word in highlights.plain(team.name).split()}
        words = [word for n in names for word in highlights.plain(n).split()
                 if len(word) >= 4 and word not in highlights.FORMS and word not in taken]
        return tuple(dict.fromkeys([*names[:1], *words]))
    score = (_points(game.home.score), _points(game.away.score)) if game.state == "post" else None
    return highlights.Played(name(game.away), name(game.home), played_on(game), of.key, also=(also(game.away), also(game.home)), score=score)


# ------------------------------------------------------------------ logos
def logo(side: Side, size: int, league: League = NBA) -> Image.Image | None:
    cache = config_dir() / "cache" / "".join(ch for ch in league.key if ch.isalnum())
    path = cache / f"{''.join(ch for ch in _key(side).lower() if ch.isalnum())}.png"
    if not path.exists():
        url = urllib.parse.urlparse(side.logo or "")
        if url.scheme != "https" or not (url.hostname or "").endswith(LOGO_HOST_SUFFIX):
            return None
        try:
            req = urllib.request.Request(side.logo, headers={"User-Agent": "Mozilla/5.0 (deephack)"})
            with net.urlopen(req, timeout=12) as r:
                data = r.read(2_000_000)
            Image.open(io.BytesIO(data)).verify()
            cache.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except (OSError, ValueError, SyntaxError):
            return None
    try:
        img = Image.open(path).convert("RGBA")
    except OSError:
        return None
    img.thumbnail((size, size), Image.LANCZOS)
    return img


# ------------------------------------------------------------------ rendering
def _day_label(when: datetime) -> str:
    delta = (when.date() - datetime.now().date()).days
    return {0: "Today", 1: "Tomorrow", -1: "Yesterday"}.get(delta, when.strftime("%a %d %b"))


def _team(img: Image.Image, d: ImageDraw.ImageDraw, side: Side, cx: int, y: int, league: League = NBA) -> ImageDraw.ImageDraw:
    mark = logo(side, 66, league)
    if mark is not None:
        img.alpha_composite(mark, (cx - mark.width // 2, y + 8 + (66 - mark.height) // 2))
        d = ImageDraw.Draw(img)
    else:
        d.ellipse([cx - 30, y + 11, cx + 30, y + 71], fill=(60, 68, 96))
    d.text((cx, y + 80), side.abbr, font=render.font(render.SEMIBOLD, 18), fill=TEXT, anchor="ma")
    return d


def stands_at(game: Game) -> str:
    """Where a game that is on stands, in what does not change by the second: the period of a clock that
    runs down ("Q3"), football's minute, the feed's words for a break."""
    if not game.league.sport.counts_down or on_break(game):
        return live_label(game)
    return game.league.period_name(game.period, game.playoff) if game.period else ""


def beside_line(game: Game) -> tuple[str, str, str]:
    """Another game that is on, or just over, as the line under the scoreboard has it:
    ("LIVE", "ARS 1 – 0 CHE", "67'")."""
    if game.state == "post":
        return ("FINAL", score_line(game), "")
    return ("LIVE", score_line(game), stands_at(game))


def _card(img: Image.Image, game: Game, y: int, mark: str = "") -> None:
    """One game of the list. `mark`: its league's name, where the list has games of two."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle([20, y, W - 20, y + 112], radius=16, fill=CARD)
    img.alpha_composite(layer)
    d = ImageDraw.Draw(img)
    left, right = sides(game)
    d = _team(img, d, left, 76, y, game.league)
    d = _team(img, d, right, W - 76, y, game.league)
    mid = W // 2
    big, sub = render.font(render.BOLD, 40), render.font(render.REGULAR, 17)
    if game.cup or mark:                                   # a club's match of another competition says which
        small = render.font(render.BOLD, 12)
        d.text((mid, y + 13), render.fit(d, (game.cup or mark).upper(), small, 230), font=small, fill=MUTED, anchor="mm")
    if game.state == "pre":
        d.text((mid, y + 44), game.when.strftime("%H:%M"), font=big, fill=TEXT, anchor="mm")
        d.text((mid, y + 82), _day_label(game.when), font=sub, fill=MUTED, anchor="mm")
        return
    live = game.state == "in"
    level = not (left.winner or right.winner)              # it ended level (football): neither side is the loser
    for side, x, anchor in ((left, mid - 16, "rm"), (right, mid + 16, "lm")):
        colour = LIVE if live else TEXT if side.winner or level else DIM
        d.text((x, y + 44), side.score or "-", font=big, fill=colour, anchor=anchor)
    d.text((mid, y + 42), "–", font=render.font(render.REGULAR, 28), fill=DIM, anchor="mm")
    if live:
        at = (live_label(game) if not game.league.sport.counts_down else
              game.league.period_name(game.period, game.playoff) if game.period else "")
        label = "LIVE" + (f" · {at}" if at else "")
        d.text((mid, y + 82), label, font=render.font(render.SEMIBOLD, 17), fill=LIVE, anchor="mm")
    else:
        d.text((mid, y + 82), f"{game.detail or 'Final'} · {_day_label(game.when)}", font=sub, fill=MUTED, anchor="mm")


def _ball(d: ImageDraw.ImageDraw, sport: str) -> None:
    """What the sport is played with, small, at the top left of the list of games."""
    if sport == "football":                                # (the American one)
        d.ellipse([22, 25, 62, 51], fill=(150, 84, 40))
        d.line([34, 38, 50, 38], fill=(244, 240, 232), width=2)
        for x in (37, 42, 47):
            d.line([x, 34, x, 42], fill=(244, 240, 232), width=2)
    elif sport == "hockey":                                # a puck, seen from a little above
        d.ellipse([24, 30, 60, 54], fill=(44, 50, 68))
        d.rectangle([24, 34, 60, 42], fill=(44, 50, 68))
        d.ellipse([24, 22, 60, 46], fill=(92, 100, 126))
    elif sport == "soccer":
        d.ellipse([24, 20, 60, 56], fill=(236, 238, 244))
        d.regular_polygon((42, 38, 8), 5, rotation=180, fill=(40, 44, 58))
        for dx, dy in ((0, -17), (16, -5), (10, 14), (-10, 14), (-16, -5)):
            d.ellipse([42 + dx - 4, 38 + dy - 4, 42 + dx + 4, 38 + dy + 4], fill=(40, 44, 58))
        d.ellipse([24, 20, 60, 56], outline=(236, 238, 244), width=3)
    else:                                                  # a basketball
        d.ellipse([24, 20, 60, 56], fill=ORANGE)
        d.line([42, 20, 42, 56], fill=(120, 56, 20), width=2)
        d.line([24, 38, 60, 38], fill=(120, 56, 20), width=2)
        d.arc([8, 20, 36, 56], -60, 60, fill=(120, 56, 20), width=2)
        d.arc([48, 20, 76, 56], 120, 240, fill=(120, 56, 20), width=2)


@lru_cache(maxsize=8)
def _small_ball(sport: str) -> Image.Image:
    """The sport's ball at half its size, for a line of the two teams' heading."""
    big = Image.new("RGBA", (84, 76), (0, 0, 0, 0))
    _ball(ImageDraw.Draw(big), sport)
    return big.crop((20, 16, 64, 60)).resize((22, 22), Image.LANCZOS)


def render_games(team: str, past: list[Game], upcoming: list[Game], league: League = NBA,
                 also: tuple[League, str] | None = None) -> Image.Image:
    """The list of games. `also`: a second team (its league, and the team), whose games are in the two
    lists with the first one's: the heading names both, and every game says which league it is of."""
    img = render.vertical_gradient(BG_TOP, BG_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)
    known = league.team(team)
    second = also[0].team(also[1]) if also is not None else None
    if known is not None and second is not None:           # two teams: a line for each, its ball, name and league
        name, small = render.font(render.SEMIBOLD, 19), render.font(render.REGULAR, 15)
        for (of, which), y in (((league, known), 25), ((also[0], second), 53)):
            img.alpha_composite(_small_ball(of.sport.name), (24, y - 11))
            d = ImageDraw.Draw(img)
            room = W - 24 - 56 - d.textlength(of.name, font=small) - 14
            d.text((56, y), render.fit(d, which.name, name, max(60, round(room))), font=name, fill=TEXT, anchor="lm")
            d.text((W - 24, y + 1), of.name, font=small, fill=MUTED, anchor="rm")
    else:
        _ball(d, league.sport.name)
        name = render.font(render.BOLD, 30 if len(league.name) <= 6 else 22)
        d.text((72, 38), league.name, font=name, fill=TEXT, anchor="lm")
        title, small = known.name if known is not None else "Around the league", render.font(render.REGULAR, 19)
        room = W - 24 - 72 - d.textlength(league.name, font=name) - 18
        d.text((W - 24, 40), render.fit(d, title, small, max(60, round(room))), font=small, fill=MUTED, anchor="rm")

    y = 70
    for label, games, empty in (("RECENT", past, "No recent games"), ("UPCOMING", upcoming, "No games scheduled")):
        d = ImageDraw.Draw(img)
        d.text((24, y + 12), label, font=render.font(render.BOLD, 15), fill=MUTED, anchor="lm")
        y += 26
        if not games:
            d.text((W / 2, y + 112), empty, font=render.font(render.REGULAR, 20), fill=DIM, anchor="mm")
        for i, game in enumerate(games[:2]):
            _card(img, game, y + i * 120, game.league.name if second is not None and known is not None else "")
        y += 240 + 4
    return img.convert("RGB")


def _rgb(color: str | None, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    try:
        return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))
    except (TypeError, ValueError, IndexError):
        return fallback


def _points(score: str | None) -> int:
    try:
        return int(score or 0)
    except ValueError:
        return 0


def live_lights(game: Game, lit: tuple = (), shine: float = 0.0) -> list:
    """The pump head's lights while a game is on (firmware patch 16): each side in the colour of the team
    whose score stands on it, the away team's on the left, and the side that is behind dimmer, as its score
    is. A team whose colour is black gets white. `lit`: who has just scored (scored()), whose side is at
    full for as far as `shine` says (1 to 0), and the other side nearly dark."""
    one, two = sides(game)                                 # (as on the scoreboard: football's home team on the left)
    a, h = _points(one.score), _points(two.score)
    halves, flash = [], dict(lit) if shine else {}
    for side, behind in ((one, a < h), (two, h < a)):
        colour = _rgb(side.color, (255, 255, 255))
        power = 0.3 if behind else 0.8
        if flash:
            power += ((1.0 if _key(side) in flash else 0.05) - power) * shine
        halves.append([light.led(colour if max(colour) >= 40 else (255, 255, 255), power)] * light.SIDE)
    return light.arrange(*halves)


def _bright(colour: tuple[int, int, int]) -> tuple[int, int, int]:
    """A team's colour as text on the dark page: many of them are a navy that would not show."""
    top = max(colour)
    if top < 40:
        return (255, 255, 255)
    scale = max(1.0, 210 / top)
    return tuple(round(min(255, c * scale) * 0.72 + 255 * 0.28) for c in colour)


def _write_label(d: ImageDraw.ImageDraw, label: str, top: int = 0) -> None:
    """The period and the clock, at the top right of the scoreboard (`top`: of a strip that begins there)."""
    d.text((W - 24, 41 - top), label, font=render.font(render.SEMIBOLD, 26), fill=TEXT, anchor="rm")


def render_live(team: str, game: Game, label: str | None = None, lit: tuple = (), final: bool = False,
                beside: tuple = ()) -> Image.Image:
    """Big scoreboard for a game in progress, tinted with the picked team's colour. `label`: what stands
    where the clock is, when it is not the feed's own; `lit`: who has just scored (scored()); `final`: the
    game is over; `beside`: a second team's game that is on at the same time (beside_line()), in a line
    under the scoreboard."""
    img = _board(team, game, lit, final, beside).copy()
    _write_label(ImageDraw.Draw(img), (game.detail or "Final") if final and label is None else live_label(game) if label is None else label)
    return img


def draw_clock(page: Image.Image, label: str) -> Part:
    """The scoreboard `page` (_board) with the period and the clock on it, as the rows of the page they
    are written in: all that a clock which runs changes."""
    out = page.crop((0, HEAD_TOP, W, HEAD_TOP + HEAD_ROWS))
    _write_label(ImageDraw.Draw(out), label, HEAD_TOP)
    return Part(page, out, (0, HEAD_TOP))


def _board(team: str, game: Game, lit: tuple = (), final: bool = False, beside: tuple = ()) -> Image.Image:
    """The scoreboard without its clock: the same picture, and the same object, until a number on it
    changes. It is kept (a clock that runs is written on the same one a few hundred times, and a cooler is
    sent it once), so it must not be drawn on."""
    return _drawn_board(team, replace(game, state="", detail="", period=0, clock="", left=None, status=""), lit, final, beside)


def _tint(colour: str | None) -> tuple[int, int, int]:
    """The picked team's colour as the page is tinted with it. A light one is taken down (football has clubs
    whose colour is white): the page's writing is white."""
    tint = _rgb(colour, BG_TOP)
    k = min(1.0, 480 / max(1, sum(tint)))
    return tuple(round(c * k) for c in tint)


def _write_down(d: ImageDraw.ImageDraw, game: Game, places) -> None:
    """The NFL: where the next play begins, between the score and the points per quarter, and a ball beside
    the name of the team that has it."""
    d.text((W / 2, 459), game.down, font=render.font(render.SEMIBOLD, 21), fill=RED_ZONE if game.red else TEXT, anchor="mm")
    for side, cx, _ in places:
        if game.ball and side is getattr(game, game.ball):
            x = cx + d.textlength(side.abbr, font=render.font(render.BOLD, 28)) / 2 + 20
            d.ellipse([x - 12, 257, x + 12, 273], fill=(176, 100, 50))
            d.line([x - 6, 265, x + 6, 265], fill=(244, 240, 232), width=2)
            for dx in (-4, 0, 4):
                d.line([x + dx, 262, x + dx, 268], fill=(244, 240, 232), width=1)


def _write_goals(d: ImageDraw.ImageDraw, game: Game, middle: int = 549, most: int = 5) -> None:
    """Football has no points per period. Under the score stand its goals, each team's on its side, with the
    minute and who scored: the last five of a team, should there be more (`most`; round `middle`)."""
    if not game.notes:                                     # (a friendly's goals are not filed, and a goal's score can
        if not _points(game.home.score) + _points(game.away.score):                # come before its scorer)
            d.text((W / 2, middle), "No goals", font=render.font(render.REGULAR, 20), fill=DIM, anchor="mm")
        return
    font = render.font(render.REGULAR, 19)
    first, second = ("home", "away") if game.league.sport.home_first else ("away", "home")
    for which, x, anchor in ((first, 40, "lm"), (second, W - 40, "rm")):
        rows = [f"{minute} {who}".strip() + (f" ({kind})" if kind else "") for side, minute, who, kind in game.notes if side == which][-most:]
        top = middle - 12 * (len(rows) - 1)
        for i, row in enumerate(rows):
            d.text((x, top + 24 * i), render.fit(d, row, font, 196), font=font, fill=TEXT, anchor=anchor)


def _write_beside(img: Image.Image, beside: tuple) -> ImageDraw.ImageDraw:
    """The line under the scoreboard: the second team's game that is on as well (beside_line())."""
    kind, line, at = beside
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle([20, BESIDE_TOP, W - 20, H - 14], radius=14, fill=CARD)
    img.alpha_composite(layer)
    d = ImageDraw.Draw(img)
    y = (BESIDE_TOP + H - 14) // 2
    tag, text, small = render.font(render.BOLD, 13), render.font(render.SEMIBOLD, 18), render.font(render.REGULAR, 16)
    d.text((36, y), kind, font=tag, fill=LIVE if kind == "LIVE" else MUTED, anchor="lm")
    room = W - 72 - 2 * max(d.textlength(kind, font=tag), d.textlength(at, font=small)) - 24
    d.text((W / 2, y), render.fit(d, line, text, max(120, round(room))), font=text, fill=TEXT, anchor="mm")
    d.text((W - 36, y), at, font=small, fill=MUTED, anchor="rm")
    return d


@lru_cache(maxsize=6)
def _drawn_board(team: str, game: Game, lit: tuple, final: bool, beside: tuple = ()) -> Image.Image:
    league, sport = game.league, game.league.sport
    left, right = sides(game)
    ours = left if _key(left) == team else right
    tint = _tint(ours.color)
    img = render.vertical_gradient(tuple(round(c * 0.45 + b * 0.55) for c, b in zip(tint, BG_TOP)), BG_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)
    f = render.font

    # header: the LIVE pill (the game clock is written beside it)
    d.rounded_rectangle([24, 24, 104 if not final else 116, 58], radius=17, fill=OVER if final else LIVE)
    d.text((64 if not final else 70, 41), "FINAL" if final else "LIVE", font=f(render.BOLD, 19), fill=(255, 255, 255), anchor="mm")
    if game.cup:
        d.text((W / 2, 41), render.fit(d, game.cup.upper(), f(render.BOLD, 13), 200), font=f(render.BOLD, 13), fill=MUTED, anchor="mm")

    # teams: logo, abbreviation, record, score (the trailing team dimmed, one that has just scored in its colour)
    a, h = _points(left.score), _points(right.score)
    flash = dict(lit)
    places = ((left, 128, a < h), (right, W - 128, h < a))
    for side, cx, _ in places:
        if _key(side) in flash:
            halo = Image.new("RGBA", img.size, (0, 0, 0, 0))
            ImageDraw.Draw(halo).ellipse([cx - 112, 338, cx + 112, 450], fill=_bright(_rgb(side.color, (255, 255, 255))) + (96,))
            img.alpha_composite(halo.filter(ImageFilter.GaussianBlur(26)))
            d = ImageDraw.Draw(img)
    size = 104
    while size > 60 and max(d.textlength(s.score or "0", font=f(render.BOLD, size)) for s in (left, right)) > 172:
        size -= 4                                   # three-digit scores must leave room for the dash
    for side, cx, behind in places:
        mark = logo(side, 132, league)
        if mark is not None:
            img.alpha_composite(mark, (cx - mark.width // 2, 96 + (132 - mark.height) // 2))
            d = ImageDraw.Draw(img)
        else:
            d.ellipse([cx - 60, 102, cx + 60, 222], fill=(60, 68, 96))
        d.text((cx, 248), side.abbr, font=f(render.BOLD, 28), fill=TEXT, anchor="ma")
        d.text((cx, 286), side.record or "", font=f(render.REGULAR, 18), fill=MUTED, anchor="ma")
        colour = _bright(_rgb(side.color, (255, 255, 255))) if _key(side) in flash else DIM if behind else TEXT
        d.text((cx, 392), side.score or "0", font=f(render.BOLD, size), fill=colour, anchor="mm")
        if _key(side) in flash:                     # "+3", or the sport's word for it
            d.text((cx, 326), sport.goal or f"+{flash[_key(side)]}", font=f(render.BOLD, 26), fill=colour, anchor="mm")
    if not sport.home_first:
        d.text((W / 2, 162), "@", font=f(render.REGULAR, 26), fill=DIM, anchor="mm")
    d.text((W / 2, 388), "–", font=f(render.LIGHT, 60), fill=DIM, anchor="mm")
    if game.down and not final:
        _write_down(d, game, places)

    # points per period, or football's goals; with another game's line under them they move together
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle([20, 478, W - 20, BESIDE_TOP - 8 if beside else H - 20], radius=16, fill=CARD)
    img.alpha_composite(layer)
    d = _write_beside(img, beside) if beside else ImageDraw.Draw(img)
    if not sport.table:
        _write_goals(d, game, *((531, 4) if beside else ()))
        return img.convert("RGB")
    periods = max(len(left.lines), len(right.lines), sport.periods)
    first, last = 120, W - 112
    step = (last - first) / (periods - 1)
    head, num = f(render.SEMIBOLD, 15), f(render.REGULAR, 21)
    top, rows = (497, (530, 564)) if beside else (502, (544, 590))
    for i in range(periods):
        x = first + step * i
        d.text((x, top), league.period_name(i + 1, game.playoff), font=head, fill=MUTED, anchor="mm")
        for side, y in zip((left, right), rows):
            played = i < len(side.lines)
            d.text((x, y), str(side.lines[i]) if played else "–", font=num, fill=TEXT if played else DIM, anchor="mm")
    d.text((W - 50, top), "T", font=head, fill=MUTED, anchor="mm")
    for side, y in zip((left, right), rows):
        d.text((44, y), side.abbr, font=f(render.SEMIBOLD, 19), fill=TEXT, anchor="lm")
        d.text((W - 50, y), side.score or "0", font=f(render.BOLD, 21), fill=TEXT, anchor="mm")
    return img.convert("RGB")


def render_reel(team: str, game: Game) -> Image.Image:
    """The page a finished game's highlights play on: the teams and the final score above, room for the
    video in the middle, the points per period below (as on the scoreboard)."""
    board = render_live(team, game)
    ours = game.away if _key(game.away) == team else game.home
    tint = _tint(ours.color)
    img = render.vertical_gradient(tuple(round(c * 0.45 + b * 0.55) for c, b in zip(tint, BG_TOP)), BG_BOTTOM).convert("RGBA")
    img.paste(board.crop((0, 468, W, H)), (0, 468))
    d = ImageDraw.Draw(img)
    f = render.font
    left, right = sides(game)                              # (as on the scoreboard: football's home team on the left)
    a, h = _points(left.score), _points(right.score)
    for side, cx, behind in ((left, 60, a < h), (right, W - 60, h < a)):
        mark = logo(side, 76, game.league)
        if mark is not None:
            img.alpha_composite(mark, (cx - mark.width // 2, 22 + (76 - mark.height) // 2))
            d = ImageDraw.Draw(img)
        else:
            d.ellipse([cx - 34, 26, cx + 34, 94], fill=(60, 68, 96))
        d.text((cx, 108), side.abbr, font=f(render.BOLD, 22), fill=TEXT, anchor="ma")
        d.text((W / 2 + (-62 if side is left else 62), 62), side.score or "0", font=f(render.BOLD, 46),
               fill=DIM if behind else TEXT, anchor="mm")
    d.text((W / 2, 58), "–", font=f(render.LIGHT, 36), fill=DIM, anchor="mm")
    d.text((W / 2, 118), f"{game.detail or 'Final'} · highlights".upper(), font=f(render.BOLD, 15), fill=MUTED, anchor="mm")
    d.rectangle([0, REEL_TOP, W, REEL_TOP + REEL_SIZE[1] - 1], fill=(0, 0, 0))
    return img.convert("RGB")


def draw_reel(page: Image.Image, frame, at: float, length: float) -> Part:
    """The page with a frame of the video on it, and a line under it for how far the video is: as the
    rows of the page that this changes, which is all a cooler with the newest patch is sent."""
    out = page.crop((0, REEL_TOP, W, REEL_TOP + REEL_PART))
    out.paste(video.picture(frame, "fit", REEL_SIZE), (0, 0))
    if length > 0:
        y = REEL_SIZE[1] + 6
        d = ImageDraw.Draw(out)
        d.rectangle([20, y, W - 20, y + 3], fill=(60, 66, 88))
        d.rectangle([20, y, 20 + (W - 40) * min(1.0, max(0.0, at / length)), y + 3], fill=ORANGE)
    return Part(page, out, (0, REEL_TOP))


def team_choices(league: League) -> tuple[tuple[str, str], ...]:
    return (("all", "All teams"),) + tuple((team.key, team.name) for team in league.teams)


def second_choices(league: League | None) -> tuple[tuple[str, str], ...]:
    """What a second team can be: one of its league's, once that is picked."""
    if league is None:
        return (("", "Pick its league first"),)
    return (("", "Pick a team"),) + tuple((team.key, team.name) for team in league.teams)


class Nba(Mode):
    id = "nba"                     # its first name: the NBA was the one league it knew, and what is saved is under it
    title = "Sports"
    description = "Results, fixtures, live scores"
    glyph = "\ue916"
    claims = "team playing"
    settings = (
        Setting("league", "League", "choice", NBA.key, tuple((league.key, league.name) for league in LEAGUES), resets=("team",),
                hint="A football club has its matches of every competition: its cup ties and European nights too."),
        Setting("team", "Team", "choice", "all", team_choices(NBA),
                options=lambda values: team_choices(BY_KEY.get(values.get("league"), NBA))),
        Setting("league2", "A second team: its league", "choice", "",
                (("", "No second team"),) + tuple((league.key, league.name) for league in LEAGUES), resets=("team2",)),
        Setting("team2", "A second team", "choice", "", second_choices(None),
                options=lambda values: second_choices(BY_KEY.get(values.get("league2"))),
                hint="Beside a team picked above: a football club and an NBA team, say. The list has each one's last "
                     "game and its next; either one's game takes over the screen, and Auto counts both. When both "
                     "play at once, the game that began first has the screen, with the other's score in a line "
                     "under it. The Claude Pet cheers for the first."),
        Setting("refresh", "Refresh every", "choice", "30", (("15", "15 minutes"), ("30", "30 minutes"), ("60", "1 hour")),
                hint="Scores and logos come from ESPN's public feed. The display is rewritten only when something changed."),
        Setting("live", "During your team's games", "choice", "5",
                (("3", "Scoreboard, every 3 minutes"), ("5", "Scoreboard, every 5 minutes"),
                 ("10", "Scoreboard, every 10 minutes"), ("off", "Keep this view")),
                hint="With a team picked, its games in progress show as a big scoreboard. On DeepCool's own "
                     "firmware each update is a write to the cooler's flash, hence the minutes. With the direct "
                     "drawing firmware the scoreboard follows the game whichever of them is picked: the feed is "
                     "asked every five to ten seconds, the clock runs, and a score lights up in its team's colour."),
        Setting("highlights", "After your team's game", "choice", "off",
                (("off", "The score"), ("play", "Its highlights, once, when YouTube has them")), live=True,
                hint="Looked for every ten minutes after the final: a video that names both teams and the day (the "
                     "NFL's: the season and the week), the whole game's if there is one, from the league's own "
                     "channel where it has every game (the NHL, the NFL), else from any channel YouTube has "
                     "verified. A football match's are the league's own or one of the two clubs' own, put up "
                     "when the match was played: most leagues have every match, the Premier League's and the "
                     "European cups' are the clubs' own and not always there. Then the scores again. The "
                     "Highlights button plays the last game's any time, or ends them. Needs the direct drawing "
                     "firmware. Not for the WNBA, so far."),
        video.SOUND,
        Setting("highlights_key", "Key for the highlights", "shortcut", "", action="highlights",
                hint="Plays the last game's highlights, or ends them: whatever window is in front, while this mode "
                     "is on the cooler. Empty: no key."),
    )
    actions = (("highlights", "Highlights"),)

    def __init__(self, values=None):
        super().__init__(values)
        self._next = 0.0
        self._shown = None
        self._games: tuple[list[Game], list[Game], Game | None] | None = None
        self.league = BY_KEY.get(self.values["league"], NBA)
        self.team = self.values["team"] if self.league.team(self.values["team"]) is not None else "all"    # (one of
        self.placeholder = (self.league.name, "Fetching games…")                       # another league: all of this one)
        # a second team, beside a first (issue #74): (its league, the team). Not the same one again, which a
        # football club picked under two of its competitions would be
        self.second: tuple[League, str] | None = None
        also, first = BY_KEY.get(self.values["league2"]), self.league.team(self.team)
        second = also.team(self.values["team2"]) if also is not None else None
        if first is not None and second is not None and (also, second.key) != (self.league, first.key) \
                and not (also.sport.by_number and self.league.sport.by_number and second.id == first.id):
            self.second = (also, second.key)
        self.follows = ((self.league, self.team),) + ((self.second,) if self.second else ())
        self._picked: list[tuple[list[Game], list[Game]]] = []     # each of them: its results and its games to come
        self._on = None                                    # the game that has the screen (same_game), while one is on
        # highlights:
        self._seen = highlights.Seen(config_dir() / "nba-highlights.json")
        self._find, self._make_player, self._details = highlights.find, video.Player, fetch_live
        self._reel = None                                  # the video's player, while highlights play
        self._reel_of: tuple[str, Image.Image, Game] | None = None     # (which game's, the page they play on, the game)
        self._reel_over = False                            # the video ended (said by its player, in its thread)
        self._reel_seq = 0                                 # the frame shown last
        self._looking: tuple[str, asyncio.Future] | None = None    # the search, while it runs: (which game's, it)
        self._next_look: dict[str, float] = {}             # when a game's next one may begin (none: now)
        self._asked = False                                # the button: play them now, whatever the setting says
        self._note, self._note_until = "", 0.0             # what the status line says about them, and how long
        self._said = ""                                    # the status line without it
        # a game that is followed (a cooler that is drawn on):
        self._watch: Game | None = None                    # the game, as the feed last had it
        self._watch_team = self.team                       # ... and which of the picked teams it is a game of
        self._other: tuple[str, Game] | None = None        # the other picked team and its game that is on at the same
                                                           # time, or its next one: asked for now and then (_glanced)
        self._glancing: asyncio.Future | None = None       # ... a look at it, while it is under way
        self._next_glance = 0.0                            # ... when the next one is due
        self._beside_until = 0.0                           # ... its final score stays in its line until then
        self._one = fetch_one                              # how it is asked for
        self._asking: asyncio.Future | None = None         # a look at the feed, while it is under way
        self._next_ask = 0.0                               # when the next one is due
        self._final_until = 0.0                            # the final score stays on the screen until then
        self._clock: tuple[float, float] | None = None     # (the seconds on the game clock as the screen had
                                                           # them, when that was): see _left
        self._flash: tuple[tuple, float] | None = None     # (who scored, when it was seen)
        self._page: Image.Image | None = None              # the scoreboard the last picture was written on ...
        self._label = ""                                   # ... and what was written
        self._down = ""                                    # the feed cannot be reached: the status line's beginning
        self._drawn_on = False                             # the cooler was drawn on when the games were last loaded

    @property
    def live_minutes(self) -> int | None:
        """Scoreboard refresh while the picked team plays; None when there is no live view."""
        if self.team == "all" or self.values["live"] == "off":
            return None
        return int(self.values["live"])

    def _load(self) -> tuple[list, list[Game], list[Game], list[tuple[int, Game]], Image.Image]:
        """Each picked team's games (pick()), the two lists the page has, the teams' games that are on (each
        with which team's it is; the one that has the screen first: it is the one that had it, else the one
        that began first) and the picture."""
        picked = [pick(fetch_games(team, league)) for league, team in self.follows]
        past, upcoming = picked[0] if len(picked) == 1 else pick_of(picked)
        lives: list[tuple[int, Game]] = []
        for index, (_, coming) in enumerate(picked if self.live_minutes else ()):
            candidate = live_candidate(coming)
            live = fetch_live(self.follows[index][1], candidate) if candidate else None
            if live is not None and live.state == "in" and all(same_game(live) != same_game(on) for _, on in lives):
                lives.append((index, live))
        lives.sort(key=lambda on: (same_game(on[1]) != self._on, on[1].when))
        if lives:
            (index, live), others = lives[0], lives[1:]
            image = render_live(self.follows[index][1], live, beside=beside_line(others[0][1]) if others else ())
            return picked, past, upcoming, lives, image
        return picked, past, upcoming, lives, render_games(self.team, past, upcoming, self.league, self.second)

    def _schedule(self, upcoming: list[Game], live: Game | None) -> None:
        now, refresh = time.monotonic(), int(self.values["refresh"]) * 60
        if self.live_minutes is None:                       # the list is all there is: on a cooler that is drawn
            self._next = now + (LEAGUE_ASK if self.direct and due(upcoming) else refresh)      # on, its scores move
        elif self.direct and due(upcoming):
            self._next = now + TIPOFF_ASK                   # (a game that is on is asked for by _follow)
        elif live is not None or live_candidate(upcoming):
            self._next = now + self.live_minutes * 60       # in progress, or should have started by now
        else:
            # wake up at the next tip-off instead of up to a whole refresh interval later
            starts = [(g.when - datetime.now().astimezone()).total_seconds() for g in upcoming if g.state == "pre"]
            soon = [s for s in starts if 0 < s < refresh]
            self._next = now + (min(soon) + 30 if soon else refresh)

    # ------------------------------------------------------------ highlights
    def act(self, action: str) -> None:
        if action == "highlights":
            if self._reel is not None:                     # playing: that is enough of them
                self._reel_over = True
            else:
                self._asked, self._note = True, ""
                self._next_look.clear()

    def _tell(self, note: str) -> None:
        """Say something about the highlights at the end of the status line, until the next look and a bit."""
        self._note, self._note_until = note, time.monotonic() + LOOK_EVERY + 30

    def _noted(self) -> str:
        return self._note if time.monotonic() < self._note_until else ""

    def _last_games(self) -> list[tuple[str, Game]]:
        """Each picked team with its last finished game, the newest game first."""
        out: list[tuple[str, Game]] = []
        if self.team != "all":
            for (_, team), (past, _) in zip(self.follows, self._picked):
                game = next((g for g in reversed(past) if team in (_key(g.away), _key(g.home))), None)
                if game is not None and all(same_game(game) != same_game(other) for _, other in out):
                    out.append((team, game))
        return sorted(out, key=lambda last: last[1].when, reverse=True)

    def _end_reel(self, played: bool) -> None:
        reel, self._reel = self._reel, None
        if reel is not None:
            reel.stop()
            if played and self._reel_of:
                self._seen.put(self._reel_of[0], played=True)
        self._reel_of, self._reel_over, self._asked = None, False, False
        self._shown, self._next = None, 0.0                # the scores again, at once

    def _reel_ended(self) -> None:                         # (in the player's thread)
        self._reel_over = True

    async def _highlights(self) -> bool:
        """Look for the last game's highlights when they are due, and start them. True while they play.
        With two teams picked, each one's last game has its own: the older game's first."""
        known = any(league.key in highlights.RULES for league, _ in self.follows)      # (how a league's videos are
        if self._asked and not known:                                       # named is all the search knows: highlights.py)
            self._tell(f" · no highlights for the {self.league.name}, so far")              # the button, with another picked
        games = [last for last in self._last_games() if last[1].league.key in highlights.RULES]
        if not games or not self.direct:
            if self._reel is not None:
                self._end_reel(False)
            self._asked = False
            return False
        if self._reel is not None:
            return True
        now = time.monotonic()
        if self._looking is not None and self._looking[1].done():      # a search has come back
            (sought, looking), self._looking = self._looking, None
            self._next_look[sought] = now + LOOK_EVERY
            try:
                found = looking.result()
            except Exception:                              # noqa: BLE001  (no net: later)
                found = None
            if found is not None:
                self._seen.put(sought, link=found.link)
            else:
                self._asked = False
                self._tell(" · no highlights on YouTube yet")
        if self._asked:
            team, game = games[0]                          # the button: the newest game's
        else:
            today = datetime.now().astimezone()
            due = [(team, game) for team, game in reversed(games)
                   if self.values["highlights"] == "play" and today - game.when <= timedelta(hours=REEL_HOURS)
                   and not self._seen.get(reel_key(game)).get("played")]
            if not due:
                return False
            team, game = next((last for last in due if self._seen.get(reel_key(last[1])).get("link")      # one whose video
                               or now >= self._next_look.get(reel_key(last[1]), 0.0)), due[0])            # is known, or may
        key = reel_key(game)                                                                             # be looked for
        link = self._seen.get(key).get("link")
        if not link:
            if self._looking is None and now >= self._next_look.get(key, 0.0):
                self._tell(" · looking for the highlights")
                self._looking = (key, asyncio.ensure_future(asyncio.to_thread(self._find, asked_for(game))))
            return False
        self._note = ""
        try:                                               # the scoreboard knows the points per period; the
            game = await asyncio.to_thread(self._details, team, game) or game        # team's list of games does not
        except (OSError, ValueError):
            pass
        self._reel = self._make_player(link, on_end=self._reel_ended)
        self._reel_of, self._reel_over, self._reel_seq = (key, render_reel(team, game), game), False, 0
        return True

    def _reel_frame(self) -> Part | None:
        """The highlights' next picture, when there is one. Ends them when the video has."""
        reel = self._reel
        if self._reel_over or reel.state == "failed":
            if not self._reel_over:                        # it will not play: forget which video it was, and look
                self._seen.put(self._reel_of[0], link="")  # again later (not at once: it would fail over and over)
                self._next_look[self._reel_of[0]] = time.monotonic() + LOOK_EVERY
                self._tell(" · the highlights would not play")
            self._end_reel(played=self._reel_over)
            return None
        try:
            level = min(100, max(0, int(self.values.get("sound") or 0))) / 100
        except ValueError:
            level = 0.0
        reel.set_sound(bool(level) and self.audible)
        reel.volume = level
        reel.ask()
        seq, frame = reel.latest()
        game = self._reel_of[2]
        named = versus(game) if game.league.sport.home_first else f"{game.away.abbr} at {game.home.abbr}"
        self.status = f"Highlights: {named}" + (
            f" · {video.clock_text(reel.position)} of {video.clock_text(reel.duration)}" if reel.duration else " · opening…")
        if frame is None or seq == self._reel_seq:
            return None
        self._reel_seq = seq
        return draw_reel(self._reel_of[1], frame, reel.position, reel.duration)

    # ------------------------------------------------------------ a game that is followed
    def _start(self, game: Game, team: str | None = None, other: tuple[str, Game] | None = None) -> None:
        """Follow `game`, which is the picked `team`'s. `other`: the second picked team with its game that is
        on as well, or its next one."""
        now = time.monotonic()
        self._watch, self._flash, self._page, self._label, self._down = game, None, None, "", ""
        self._watch_team = team or self.team
        self._other, self._next_glance, self._beside_until = other, now + BESIDE_ASK, 0.0
        self._clock = None if game.left is None else (game.left, now)
        self._next_ask = now + LIVE_QUICK

    def _beside_of(self, index: int, live: Game, lives: list, picked: list) -> tuple[str, Game] | None:
        """The other picked team with its game to keep an eye on while `live`, the game of team `index`, has
        the screen: the one that is on as well, else its next."""
        if len(self.follows) < 2:
            return None
        if len(lives) > 1:
            return self.follows[lives[1][0]][1], lives[1][1]
        game = next((g for g in picked[1 - index][1] if same_game(g) != same_game(live)), None)
        return (self.follows[1 - index][1], game) if game is not None else None

    def _unwatch(self) -> None:
        """The list of games again, loaded anew by the next picture."""
        for asking in (self._asking, self._glancing):
            if asking is not None:
                asking.cancel()
        self._watch, self._asking, self._clock, self._flash, self._page = None, None, None, None, None
        self._other, self._glancing = None, None
        self._shown, self._next, self.tick = None, 0.0, None

    async def _glanced(self, now: float) -> tuple:
        """The second team's game as the line under the scoreboard has it (beside_line()), or () while it has
        nothing to say. It is asked for every half minute from the time it is to begin, beside the drawing
        as the game above it is."""
        if self._other is None:
            return ()
        team, game = self._other
        if self._glancing is not None and self._glancing.cancelled():
            self._glancing = None
        if self._glancing is None and now >= self._next_glance and due([game]):
            self._glancing = asyncio.ensure_future(asyncio.to_thread(self._one, team, game))
        if self._glancing is not None:
            await asyncio.wait({self._glancing}, timeout=ASK_WAIT)
            if self._glancing.done():
                glancing, self._glancing = self._glancing, None
                self._next_glance = time.monotonic() + BESIDE_ASK
                try:
                    answer = glancing.result()[0]
                except (OSError, ValueError):              # (its line stays as it was)
                    answer = None
                if answer is not None:
                    if answer.state == "post" and game.state != "post":
                        self._beside_until = now + FINAL_SECONDS
                    game = answer
                    self._other = (team, game)
        if game.state == "in" or (game.state == "post" and now < self._beside_until):
            return beside_line(game)
        return ()

    def _left(self, now: float) -> float | None:
        """The seconds on the game clock as the screen has them: they run down to the feed's, a second a
        second, and stop there. So the clock is an answer of the feed behind, and never ahead of it: a game
        stops every half minute, and a clock that ran on by itself would jump back each time."""
        game = self._watch
        if self._clock is None or game.left is None:
            return game.left
        shown, at = self._clock
        return max(game.left, shown - (now - at))

    def _take(self, game: Game, now: float) -> None:
        """What the feed says of the game now."""
        before, left = self._watch, self._left(now)
        self._watch = game
        if game.state == "post" and before.state != "post":
            self._final_until = now + FINAL_SECONDS
        if game.left is None:
            self._clock = None
        elif left is None or on_break(game) or game.period != before.period or game.left > left:
            self._clock = (game.left, now)                 # another period, or the clock was put back: as it is
        else:
            self._clock = (min(left, game.left + CHASE_MAX), now)
        who = scored(before, game)
        if who and game.state == "in":
            self._flash = (who, now)

    async def _looked(self, now: float) -> tuple[Game | None, float | None] | None:
        """The feed's answer when a look at the game is due and has come back. It is asked beside the
        drawing: an answer takes a quarter of a second, and the clock runs meanwhile."""
        if self._asking is not None and self._asking.cancelled():
            self._asking = None
        if self._asking is None:
            if now < self._next_ask or self._watch.state == "post":
                return None
            self._asking = asyncio.ensure_future(asyncio.to_thread(self._one, self._watch_team, self._watch))
        await asyncio.wait({self._asking}, timeout=ASK_WAIT)
        if not self._asking.done():
            return None
        asking, self._asking = self._asking, None
        return asking.result()

    async def _follow(self):
        """The next picture of the game that is on, if there is anything new to show."""
        now, team = time.monotonic(), self._watch_team
        beside = await self._glanced(now)
        hold = FINAL_BESIDE if self._other is not None and self._other[1].state == "in" else FINAL_SECONDS
        if self._watch.state == "post" and now >= self._final_until - FINAL_SECONDS + hold:
            self._unwatch()                                # (the other team's game is still on: it has the screen now)
            return None
        try:
            answer = await self._looked(now)
        except (OSError, ValueError) as e:                 # the scoreboard stays, and says so
            self._down, self._next_ask, answer = f"Score feed unreachable ({type(e).__name__}) · ", time.monotonic() + LIVE_RETRY, None
        if answer is not None:
            self._down = ""
            if answer[0] is not None:
                self._take(answer[0], now)
            self._next_ask = time.monotonic() + ask_pace(self._watch, answer[1])
        game = self._watch
        final = game.state == "post"
        left = None if final else self._left(now)
        label = (game.detail or "Final") if final else live_label(game, left)
        self.status = (f"{self._down}{'FINAL' if final else 'LIVE'} {score_line(game)}" + ("" if final else f" · {label}")
                       + (f" · {game.down}" if game.down and not final else "") + (f" · also {beside[1]}" if beside else ""))
        lit, shine = (), 0.0
        if self._flash is not None:
            lit, shine = self._flash[0], glow(now - self._flash[1])
            if not shine:
                self._flash, lit = None, ()
        self.lights, self.lights_fade = live_lights(game, lit, shine), 0.15 if shine else 0.6
        running = left is not None and game.left is not None and left > game.left
        tenths = running and left < 60 and game.league.sport.tenths
        self.tick = FLASH_TICK if shine else (LAST_MINUTE_TICK if tenths else CLOCK_TICK) if running else None
        page = _board(team, game, (), final, beside)
        if shine:                                          # a basket: its glow fades over the whole picture
            self._page = None
            picture = Image.blend(page, _board(team, game, lit, final, beside), shine)
            _write_label(ImageDraw.Draw(picture), label)
            return picture
        if page is self._page and label == self._label:
            return None
        self._page, self._label = page, label
        return draw_clock(page, label)

    async def close(self) -> None:
        if self._reel is not None:
            self._reel.stop()
        for asking in (self._asking, self._glancing):
            if asking is not None:
                asking.cancel()

    def claiming(self, now: datetime | None = None) -> bool:
        """For Auto: from an hour before the picked team's tip-off until about an hour after the final, and
        while its highlights play. With two teams picked, for either one's game."""
        if self._reel is not None or self._watch is not None:
            return True
        if self.team == "all" or self._games is None:
            return False
        past, upcoming, live = self._games
        now = now or datetime.now().astimezone()
        starting = any(g.when - now <= timedelta(hours=1) for g in upcoming[:1])
        just_played = any(now - g.when <= timedelta(hours=g.league.sport.game_hours + 1)       # (each one's last: a game
                          for g in past[-len(self.follows):])                                  # is as long as its sport's)
        return live is not None or starting or just_played

    async def frame(self):
        self.active = self.claiming()
        if await self._highlights():
            self.lights = None                             # (the video's own edge)
            self.tick = video.TICK                         # as sharp as the cooler can take in the video's time
            self.quality = video.quality_for(self.quality or video.QUALITY, self.sent_bytes, self._reel.rate, self.fast, self.turn)
            return self._reel_frame()
        self.tick, self.quality = None, None
        if self._watch is not None:
            if self.direct:
                return await self._follow()
            self._unwatch()
        if self.direct != self._drawn_on:                  # the cooler was found (after the first picture, as a rule)
            self._drawn_on, self._next = self.direct, 0.0  # or lost: what is asked for, and how often, goes by it
        if self._said:                                     # (the scores are fetched now and then; what is said
            self.status = self._said + self._noted()       # about the highlights changes in between)
        if time.monotonic() < self._next:
            return None
        try:
            picked, past, upcoming, lives, image = await asyncio.to_thread(self._load)
        except (OSError, ValueError) as e:
            self.status, self._said = f"Score feed unreachable ({type(e).__name__})", ""
            self._next = time.monotonic() + RETRY_SECONDS
            return None
        index, live = lives[0] if lives else (0, None)     # (two teams, both playing: the first of them has the screen)
        self._schedule(upcoming, live)
        self._games, self._picked = (past, upcoming, live), picked
        self._on = same_game(live) if live is not None else None
        if live is not None and self.direct:               # followed from here on, until ten minutes after it
            self._start(live, self.follows[index][1], self._beside_of(index, live, lives, picked))
            self._said, self.active = "", True
            return await self._follow()
        self.lights, self.lights_fade = (live_lights(live), 0.6) if live is not None else (None, None)
        self.active = self.claiming()
        if live is not None:
            beside = beside_line(lives[1][1]) if len(lives) > 1 else ()
            self.status = f"LIVE {score_line(live)} · {live_label(live)}" + (f" · also {beside[1]}" if beside else "")
            self._said = ""
            if ("live", live, beside) == self._shown:
                return None
            self._shown = ("live", live, beside)
            return image
        nxt = upcoming[0] if upcoming else None
        self._said = (f"Next: {versus(nxt)}, {_day_label(nxt.when).lower()} {nxt.when:%H:%M}" if nxt
                      else "No upcoming games")
        self.status = self._said + self._noted()
        key = (self.follows, tuple(past), tuple(upcoming), datetime.now().date())     # the date: "Today" labels roll over
        if key == self._shown:
            return None
        self._shown = key
        return image
