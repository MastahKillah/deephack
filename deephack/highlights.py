"""The highlights of a finished game: which YouTube video they are, if there is one yet.

For the Sports mode, which can play them once after the picked team's game: the NBA's, the NHL's and the
NFL's. The video is picked by rule, and the rules are not the same for the three, because who posts a
game's highlights and how they are titled is not (RULES):

- **It is this game:** both teams are named in the title, and so is when it was played: the day (as it is
  written in the United States, where the day is the one the game began on there), or the NFL's season
  and week.
- **It is highlights, and not something about them:** no reactions, previews, predictions, simulations,
  watch parties; between one and thirty minutes long; on a verified channel.
- The best of what passes: a whole game's highlights before one team's or the last minutes, the
  league's own before anybody else's, the longer before the shorter.

**The NBA.** Its own channel used to post "Full Game Highlights" of every game; in November 2026 it does
so for one in a great many (it posts the last minutes of close games, a nightly recap, single players).
Whole games' highlights come from other channels YouTube has verified, and short ones from the teams'
own channels. So any verified channel counts. Tried on the 43 games of a week (17 to 22 Nov 2026): 39
found, every one the right game and every one ten minutes of the whole game (36 from one channel, 3 from
another); two and a half seconds a game. The search does not answer the same way twice: the four that
were missed were found in another run, so the mode asks again every ten minutes. An earlier rule let
through somebody watching the highlights ("FlightReacts To ..."), which the words now keep out.

**The NHL** (issue #75). Its own channel has every game, ten minutes of it, titled "Flyers vs. Maple Leafs
| NHL Highlights | Nov 30, 2026"; Sportsnet has the same games under "NHL Highlights | Flyers vs. Maple
Leafs - November 30, 2026". Only those two and the two teams' own channels count: a league that posts
every game needs nobody else, and verified channels that watch the highlights are about here as well.
Vegas is "Knights" in two titles of three.

**The NFL** (issue #75). Its own channel has every game, twelve to nineteen minutes, and its titles do not
name the day: "New York Jets vs Miami Dolphins Game Highlights | 2026 NFL Season Week 12". Two teams of
a division meet twice a season, and last year's game of the same week is found as well, so both the
season and the week have to be there. The playoffs are titled by their round ("NFL 2025 Season Wild
Card", "Divisional Round", "AFC Championship") and the last game by its number ("Super Bowl LX"), read
on the thirteen games of January and February 2026. Only the NFL's and the two teams' own channels
count: other verified channels post half-hour cuts of the broadcast, and one that passed every other
rule was a reaction.

Tried on the 51 NHL games of a week (24 to 30 Nov 2026) and the 29 NFL games of two (weeks 11 and 12):
every one found, every one the right game, all 51 from the NHL and 28 from the NFL. The 29th is on the
NFL's channel too, but posted together with a team ("NFL and Raiders"), and the search says of such a
video neither whose it is nor that the channel is verified. So a video that passes but for that is
looked at by itself, which gives the handle of the channel it is on (`whose`); without that look the
game had the team's own five minutes. Asked for again as the mode does it, from a team's list of
games (1 Dec 2026): 7 of 7 NFL games, the joint one as the NFL's; 7 of 8 NHL games in one run and the
eighth in every run after it, the search being what it is.

When they come: 2.5 to 3.7 hours after tip-off for the nine NBA games measured, most often a little
over three: half an hour to an hour after the final. The NHL's 2.8 to 6.0 hours after the start for
fourteen games, the middle one 3.1; the NFL's 2.9 to 4.1 for fourteen, the middle one 3.6: both within
the hour after the final, as a rule.

Highlights of another game are worse than none: when nothing passes, there are none (yet).
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

from . import ytdlp
from .musicvideo import Candidate, plain

SEARCH = 10
SHORTEST, LONGEST = 60, 30 * 60
NOT_IT = ("react", "preview", "prediction", "predict", "2k", "simulation", "gameplay", "watch party", "live stream", "livestream",
          "podcast", "summer league", "g league", "wnba", "press conference", "postgame", "post game", "interview", "breakdown",
          "film", "odds", "picks", "fantasy", "mix", "career", "top 10", "top 5", "best plays", "top plays")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
TWO_WORDS = ("Trail Blazers", "Golden Knights", "Maple Leafs", "Red Wings", "Blue Jackets")      # nicknames of two words
# what a team is also called in a title
OTHER_NAMES = {"Trail Blazers": ("blazers",), "76ers": ("sixers",), "Golden Knights": ("knights",)}
ROUNDS = {1: "wild card", 2: "divisional", 3: "championship"}       # the NFL's playoffs, by the feed's number for their week


@dataclass(frozen=True)
class Rules:
    """Who has a league's highlights on YouTube, and how their titles say which game they are of."""
    own: str                                   # the league's own channel, plain ...
    handle: str                                # ... and its handle on YouTube, which is nobody else's
    weight: float                              # what the league's own counts for, next to a whole game's 5
    others: tuple[str, ...] | None = ()        # who else may have them, besides the two teams' own channels: these
                                               # (plain); None: any channel YouTube has verified
    whole: tuple[str, ...] = ("game highlights",)      # what a whole game's highlights are called
    weeks: bool = False                        # a title names the season and the week, and not the day


RULES = {
    "nba": Rules("nba", "@NBA", 3.0, None),
    "nhl": Rules("nhl", "@NHL", 6.0, ("sportsnet",), ("game highlights", "nhl highlights")),
    "nfl": Rules("nfl", "@NFL", 6.0, weeks=True),
}


@dataclass(frozen=True)
class Played:
    """A finished game, as its highlights are asked for."""
    away: str                      # the teams by their full names
    home: str
    day: date                      # the day it was played, as it is counted in the United States
    league: str = "nba"
    week: int = 0                  # the NFL: the week of its season, or of its playoffs, as the feed counts it
    playoff: bool = False


def nickname(team: str) -> str:
    """ "Portland Trail Blazers" -> "Trail Blazers"; "LA Clippers" -> "Clippers"."""
    return next((two for two in TWO_WORDS if team.endswith(two)), team.split()[-1])


def names(team: str) -> tuple[str, ...]:
    """What a team may be called in a title, plain: its nickname, and what else people say."""
    nick = nickname(team)
    return (plain(nick), *OTHER_NAMES.get(nick, ()))


def days(played: date) -> tuple[str, ...]:
    """The day as a title writes it, plain: "november 22 2026", "nov 22 2026"."""
    month = MONTHS[played.month - 1]
    return (plain(f"{month} {played.day}, {played.year}"), plain(f"{month[:3]} {played.day}, {played.year}"))


def season(played: date) -> int:
    """The year an NFL season is called by: the one it began in (its last games are in January and February)."""
    return played.year if played.month >= 8 else played.year - 1


def roman(number: int) -> str:
    out = ""
    for value, letters in ((100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while number >= value:
            out, number = out + letters, number - value
    return out


def stage(game: Played) -> str:
    """Where in its season an NFL game is, as a title says it: "Week 12", "Wild Card", "Super Bowl LXI".
    Empty when it is none of those (before the season; the Pro Bowl)."""
    if not game.playoff:
        return f"Week {game.week}" if game.week > 0 else ""
    if game.week == 5:
        return f"Super Bowl {roman(season(game.day) - 1965)}"
    return ROUNDS.get(game.week, "").title()


def when(game: Played) -> tuple[tuple[str, ...], ...]:
    """What a title has to say of when the game was, plain: one of each group."""
    if not RULES[game.league].weeks:
        return (days(game.day),)
    at = plain(stage(game))
    if not at:
        return ((),)                                                    # nothing can say it
    return ((at,),) if at.startswith("super bowl") else ((at,), (str(season(game.day)),))       # (its number is its year)


def judge(candidate: Candidate, game: Played) -> float | None:
    """How well a video fits a game: None when it does not."""
    rules = RULES.get(game.league)
    its, channel = f" {plain(candidate.title)} ", plain(candidate.channel)
    if rules is None or not candidate.verified or not SHORTEST <= candidate.seconds <= LONGEST:
        return None
    own = any(channel in (plain(team), plain(nickname(team))) for team in (game.away, game.home))      # a team's own
    if rules.others is not None and not (own or channel == rules.own or channel in rules.others):
        return None
    if not all(any(f" {name} " in its for name in names(team)) for team in (game.away, game.home)):
        return None
    if not all(any(f" {said} " in its for said in group) for group in when(game)):
        return None
    if any(word in its for word in NOT_IT) or "highlight" not in its and "ending" not in its:
        return None
    whole = any(words in its for words in rules.whole)
    return (5.0 * whole + rules.weight * (channel == rules.own) + 1.5 * (channel in (rules.others or ())) + 1.0 * own
            + 2.0 * min(candidate.seconds, 600) / 600)


def questions(game: Played) -> tuple[str, ...]:
    """What YouTube is asked for a game: in two ways, as the titles are written."""
    day = f"{MONTHS[game.day.month - 1]} {game.day.day}, {game.day.year}"
    if game.league == "nfl":
        at = f"{season(game.day)} season {stage(game)}"
        return (f"{game.away} vs. {game.home} game highlights NFL {at}", f"{nickname(game.away)} at {nickname(game.home)} highlights {stage(game)}")
    if game.league == "nhl":
        return (f"NHL highlights {nickname(game.away)} vs {nickname(game.home)} {day}", f"{game.home} vs {game.away} highlights {day}")
    return (f"{game.home} vs {game.away} full game highlights {day}", f"{nickname(game.away)} at {nickname(game.home)} highlights {day}")


def search(game: Played) -> list[Candidate]:
    """What YouTube's search gives for a game. Asks the net; two seconds or so.

    Asked in two ways: the same question does not give the same videos every time, and one way alone
    missed one NBA game in six that the other found."""
    yt_dlp = ytdlp.module()
    found: dict[str, Candidate] = {}
    with yt_dlp.YoutubeDL({**ytdlp.QUIET, "extract_flat": True, "skip_download": True}) as ydl:
        for words in questions(game):
            for e in (ydl.extract_info(f"ytsearch{SEARCH}:{words}", download=False) or {}).get("entries") or []:
                if e and e.get("id"):
                    found.setdefault(str(e["id"]), Candidate(
                        str(e["id"]), e.get("title") or "", e.get("channel") or e.get("uploader") or "",
                        float(e.get("duration") or 0), int(e.get("view_count") or 0), bool(e.get("channel_is_verified"))))
    return list(found.values())


def whose(candidate: Candidate) -> str:
    """The handle of the channel a video is on ("@NFL"), from a look at the video by itself. A second or two."""
    yt_dlp = ytdlp.module()
    with yt_dlp.YoutubeDL({**ytdlp.QUIET, "skip_download": True, "noplaylist": True}) as ydl:
        return str((ydl.extract_info(candidate.link, download=False, process=False) or {}).get("uploader_id") or "")


def pick(candidates: list[Candidate], game: Played, whose=None) -> Candidate | None:
    """The best of the candidates that pass, or None. `whose` is asked about a video the league seems to
    have posted together with somebody ("NFL and Raiders"), if it would be the game's as the league's own
    (at most two of them): the search does not say that such a video's channel is verified."""
    rules, looked = RULES.get(game.league), 0
    for i, candidate in enumerate(candidates):
        if whose is None or rules is None or looked == 2 or candidate.verified or not plain(candidate.channel).startswith(rules.own + " and "):
            continue
        as_own = replace(candidate, channel=rules.own, verified=True)
        if judge(as_own, game) is not None:
            looked += 1
            try:
                if whose(candidate).lower() == rules.handle.lower():
                    candidates = [*candidates[:i], as_own, *candidates[i + 1:]]
            except Exception:                                            # noqa: BLE001  (then it stays nobody's)
                pass
    judged = [(score, candidate.views, candidate) for candidate in candidates
              if (score := judge(candidate, game)) is not None]
    return max(judged, key=lambda j: j[:2])[2] if judged else None


def find(game: Played, search=search, whose=whose) -> Candidate | None:
    """The game's highlights, or None when there are none that are surely this game's. Raises what the
    search raises. A game no title could be told by (a league without rules, an NFL game before its
    season) is not asked for."""
    if game.league not in RULES or not all(when(game)):
        return None
    return pick(search(game), game, whose)


class Seen:
    """Which game's highlights are which video, and whether they have been played: kept in a file, so a
    game's highlights play once and are searched for no more than needed."""

    KEEP = 60

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        try:
            self._games: dict[str, dict] = json.loads(path.read_text(encoding="utf8"))
        except (OSError, ValueError):
            self._games = {}

    def get(self, key: str) -> dict:
        with self._lock:
            return dict(self._games.get(key) or {})

    def put(self, key: str, **what) -> None:
        with self._lock:
            self._games[key] = {**(self._games.get(key) or {}), **what, "at": time.time()}
            while len(self._games) > self.KEEP:
                self._games.pop(next(iter(self._games)))
            try:
                self.path.write_text(json.dumps(self._games), encoding="utf8")
            except OSError:
                pass
