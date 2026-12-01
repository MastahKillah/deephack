"""The leagues the Sports mode knows, and what differs from one sport to another on its pages.

All of them come from ESPN's public (undocumented) feed, which has one shape for every league:
`site.api.espn.com/apis/site/v2/sports/{sport}/{league}/` with `scoreboard`, `scoreboard/{game}` and
`teams/{team}/schedule`. What was found to differ (probed 30 Nov 2026, issue #68):

- **the NFL's** scoreboard is a week and not a day; overtime is a fifth period. A game that is on has a
  `situation`: the down and distance as words, who has the ball, the last play (nba.py: _down)
- **the NHL** has three periods, overtime as a fourth and the shootout as a fifth (in the regular season)
- **football** (soccer): the home team is named first; a match can end level; the clock counts up and is
  given as the feed writes it (`67'`, `90'+6'`); there are no points per period, but the goals with their
  minute and scorer; a team's games are asked for by its number, and those played and those to come are
  two requests; a match that was called off is "post" and not completed. A club plays in several
  competitions at once: `soccer/all/teams/{number}/schedule` has its matches of all of them, each with a
  `league` that says which, and a match's own address answers under any league's path (probed 1 Dec 2026)

Each league's teams are in league_teams.py, written from the feed by tools/espn_teams.py: football's
change with promotion and relegation, once a season.
"""
from __future__ import annotations

from dataclasses import dataclass

from .league_teams import TEAMS

SITE = "https://site.api.espn.com/apis/site/v2/sports/"


@dataclass(frozen=True)
class Sport:
    name: str
    periods: int                   # in regulation
    game_hours: float              # roughly how long a game lasts, from its start to the final
    search_days: int               # all teams: how many days back and ahead are looked at for two games each
    home_first: bool = False       # the home team is written first, on the left; else "away @ home"
    counts_down: bool = True       # the clock runs down to the end of the period, and is kept running on the
                                   # screen; else it is written as the feed has it
    tenths: bool = False           # ... in tenths of a second in a period's last minute
    table: bool = True             # points per period under the score; else what was scored, and by whom
    goal: str = ""                 # what stands over a score that has just gone up; empty: by how much ("+3")
    long_breaks: bool = False      # every break between periods is a long one (an intermission), not only the half
    by_number: bool = False        # a team's games are asked for by its number, in two requests, and are those
                                   # of all its competitions
    downs: bool = False            # between two plays the game stands at a down, with one team on the ball


BASKETBALL = Sport("basketball", 4, 2.5, 5, tenths=True)
GRIDIRON = Sport("football", 4, 3.5, 8, downs=True)
HOCKEY = Sport("hockey", 3, 2.75, 5, goal="GOAL", long_breaks=True)
FOOTBALL = Sport("soccer", 2, 2.0, 8, home_first=True, counts_down=False, table=False, goal="GOAL", by_number=True)


@dataclass(frozen=True)
class Team:
    key: str                       # as it is saved in the settings: the abbreviation, as a rule
    id: str                        # the feed's number for it
    name: str


@dataclass(frozen=True)
class League:
    key: str                       # as it is saved in the settings
    path: str                      # in the feed's addresses
    name: str
    sport: Sport

    @property
    def api(self) -> str:
        return SITE + self.path + "/"

    @property
    def teams(self) -> tuple[Team, ...]:
        return _teams(self.key)

    def team(self, key: str) -> Team | None:
        return _by_key(self.key).get(key)

    @property
    def wide(self) -> str:
        """Where the sport's teams are asked for whichever competition a game is of (football)."""
        return SITE + self.sport.name + "/all/"

    def key_of(self, number: str, abbr: str) -> str:
        """What a team of the feed is called in the settings: by its number when the league's list has it
        (two teams of a league can share an abbreviation), else its abbreviation. A football club that is not
        of the league (the other side of a cup tie) is told apart by its number as well: Europe has more
        clubs than abbreviations."""
        team = _by_id(self.key).get(number)
        if team is not None:
            return team.key
        return f"{abbr}.{number}" if self.sport.by_number and number else abbr

    def period_name(self, period: int, playoff: bool = False) -> str:
        sport = self.sport
        if sport is HOCKEY:
            if period <= 3:
                return f"P{period}"
            extra = period - 3
            return "SO" if extra == 2 and not playoff else "OT" if extra == 1 else f"{extra}OT"
        if sport is FOOTBALL:
            return {1: "1st half", 2: "2nd half"}.get(period, "Extra time" if period <= 4 else "Penalties")
        if period <= sport.periods:
            return f"Q{period}"
        extra = period - sport.periods
        return "OT" if extra == 1 else f"{extra}OT"


_CACHE: dict[str, tuple] = {}


def _teams(league: str) -> tuple[Team, ...]:
    if league not in _CACHE:
        teams = tuple(Team(*t) for t in TEAMS.get(league, ()))
        _CACHE[league] = (teams, {t.key: t for t in teams}, {t.id: t for t in teams})
    return _CACHE[league][0]


def _by_key(league: str) -> dict[str, Team]:
    _teams(league)
    return _CACHE[league][1]


def _by_id(league: str) -> dict[str, Team]:
    _teams(league)
    return _CACHE[league][2]


NBA = League("nba", "basketball/nba", "NBA", BASKETBALL)
LEAGUES: tuple[League, ...] = (
    NBA,
    League("wnba", "basketball/wnba", "WNBA", BASKETBALL),
    League("nfl", "football/nfl", "NFL", GRIDIRON),
    League("nhl", "hockey/nhl", "NHL", HOCKEY),
    League("eng.1", "soccer/eng.1", "Premier League", FOOTBALL),
    League("esp.1", "soccer/esp.1", "La Liga", FOOTBALL),
    League("ger.1", "soccer/ger.1", "Bundesliga", FOOTBALL),
    League("ita.1", "soccer/ita.1", "Serie A", FOOTBALL),
    League("fra.1", "soccer/fra.1", "Ligue 1", FOOTBALL),
    League("ned.1", "soccer/ned.1", "Eredivisie", FOOTBALL),
    League("por.1", "soccer/por.1", "Primeira Liga", FOOTBALL),
    League("usa.1", "soccer/usa.1", "MLS", FOOTBALL),
    League("uefa.champions", "soccer/uefa.champions", "Champions League", FOOTBALL),
    League("uefa.europa", "soccer/uefa.europa", "Europa League", FOOTBALL),
)
BY_KEY = {league.key: league for league in LEAGUES}
