"""A finished game's highlights: which YouTube video they are (highlights.py), and the Sports mode playing
them. YouTube and the score feed are stood in for."""
import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import av
import pytest

from deephack import highlights
from deephack.highlights import Look, Played, Seen, judge, pick
from deephack.modes import nba, video
from deephack.modes.base import Part
from deephack.modes.leagues import BY_KEY, NBA
from deephack.musicvideo import Candidate

AWAY, HOME, DAY = "Boston Celtics", "Golden State Warriors", date(2026, 11, 22)
GAME = Played(AWAY, HOME, DAY)
NFL = BY_KEY["nfl"]
WHOLE = Candidate("w", "Golden State Warriors vs Boston Celtics Full Game Highlights - November 22, 2026 | NBA Season",
                  "GAMETIME HIGHLIGHTS", 594, 300_000, True)
ENDING = Candidate("e", "Final 3:11 DRAMATIC ENDING Celtics at Warriors | November 22, 2026", "NBA", 597, 900_000, True)
TEAMS_OWN = Candidate("t", "Boston Celtics at Golden State Warriors (November 22, 2026) | FULL GAME HIGHLIGHTS", "Boston Celtics", 120, 50_000, True)
OFFICIAL = Candidate("o", "CELTICS at WARRIORS | FULL GAME HIGHLIGHTS | November 22, 2026", "NBA", 600, 2_000_000, True)


# ---------------------------------------------------------------- which video
def test_the_search_is_asked_in_two_ways_and_has_each_video_once(monkeypatch):
    asked = []

    def search(words, most):                               # (ytdlp.search: an answer without channels is asked again there)
        asked.append((words, most))
        return [{"id": "w", "title": WHOLE.title, "channel": "GAMETIME HIGHLIGHTS", "duration": 594, "view_count": 300_000,
                 "channel_is_verified": True}, {"id": f"n{len(asked)}", "title": "Another", "uploader": "Somebody"}]

    monkeypatch.setattr(highlights.ytdlp, "search", search)
    found = highlights.search(GAME)
    assert asked == [(words, highlights.SEARCH) for words in highlights.questions(GAME)] and len(asked) == 2
    assert found == [WHOLE, Candidate("n1", "Another", "Somebody", 0.0, 0, False), Candidate("n2", "Another", "Somebody", 0.0, 0, False)]


def test_a_video_that_names_both_teams_and_the_day_is_the_games():
    for candidate in (WHOLE, ENDING, TEAMS_OWN, OFFICIAL):
        assert judge(candidate, GAME) is not None, candidate.title
    short = Candidate("s", "Game Highlights: Portland Trail Blazers 124, Milwaukee Bucks 114 | Nov. 19, 2026", "Portland Trail Blazers", 120, 1, True)
    assert judge(short, Played("Portland Trail Blazers", "Milwaukee Bucks", date(2026, 11, 19))) is not None        # "Nov. 19, 2026" is a day too
    blazers = Candidate("b", "Final 3:15 INSANE ENDING Blazers at 76ers | November 17, 2026", "NBA", 400, 1, True)
    assert judge(blazers, Played("Portland Trail Blazers", "Philadelphia 76ers", date(2026, 11, 17))) is not None     # what they are also called
    sixers = Candidate("x", "Sixers vs Trail Blazers Full Game Highlights | November 17, 2026", "GAMETIME HIGHLIGHTS", 590, 1, True)
    assert judge(sixers, Played("Portland Trail Blazers", "Philadelphia 76ers", date(2026, 11, 17))) is not None
    assert highlights.nickname("LA Clippers") == "Clippers" and highlights.nickname("Portland Trail Blazers") == "Trail Blazers"


@pytest.mark.parametrize("candidate, why", [
    (Candidate("a", "Golden State Warriors vs Boston Celtics Full Game Highlights - November 20, 2026", "GAMETIME HIGHLIGHTS", 594, 1, True), "another day's game"),
    (Candidate("b", "Golden State Warriors vs Los Angeles Lakers Full Game Highlights - November 22, 2026", "GAMETIME HIGHLIGHTS", 594, 1, True), "another game"),
    (Candidate("c", "FlightReacts To CELTICS at WARRIORS | FULL GAME HIGHLIGHTS | November 22, 2026!", "NotYourAverageFlight", 990, 1, True), "somebody watching them"),
    (Candidate("d", "Golden State Warriors vs Boston Celtics Full Game Highlights - November 22, 2026", "some fan", 594, 1, False), "a channel nobody vouches for"),
    (Candidate("e", "CELTICS vs WARRIORS | LAS VEGAS SUMMER LEAGUE | FULL GAME HIGHLIGHTS | November 22, 2026", "NBA", 640, 1, True), "the summer league"),
    (Candidate("f", "Celtics at Warriors Full Game | November 22, 2026", "NBA", 2 * 3600, 1, True), "the whole game, two hours of it"),
    (Candidate("g", "Celtics at Warriors Full Game Highlights | November 22, 2026", "NBA", 20, 1, True), "a few seconds"),
    (Candidate("h", "Celtics vs Warriors Preview & Prediction | November 22, 2026", "ESPN", 400, 1, True), "before the game"),
    (Candidate("i", "Jayson Tatum 40 PTS vs Warriors | November 22, 2026", "NBA", 300, 1, True), "one player, and one team named"),
    (Candidate("j", "Celtics at Warriors postgame press conference highlights | November 22, 2026", "NBC Sports Boston", 600, 1, True), "talking"),
    (Candidate("k", "NBA 2K27 Celtics at Warriors Full Game Highlights | November 22, 2026", "Gamer", 600, 1, True), "a video game"),
])
def test_what_is_not_the_games_highlights(candidate, why):
    assert judge(candidate, GAME) is None, why


def test_the_whole_game_before_its_last_minutes_and_the_nbas_own_before_anybodys():
    assert pick([ENDING, TEAMS_OWN, WHOLE], GAME) is WHOLE         # ten minutes of all of it
    assert pick([ENDING, TEAMS_OWN, WHOLE, OFFICIAL], GAME) is OFFICIAL
    assert pick([ENDING, TEAMS_OWN], GAME) is TEAMS_OWN
    assert pick([ENDING], GAME) is ENDING
    assert pick([], GAME) is None
    asked = []
    assert highlights.find(GAME, search=lambda game: (asked.append(game), [WHOLE])[1]) is WHOLE
    assert asked == [GAME]
    assert highlights.days(date(2026, 3, 5)) == ("march 5 2026", "mar 5 2026")


def test_which_video_and_whether_it_was_played_is_kept(tmp_path):
    seen = Seen(tmp_path / "seen.json")
    assert seen.get("2026-11-22:BOS@GS") == {}
    seen.put("2026-11-22:BOS@GS", link="https://y/w")
    seen.put("2026-11-22:BOS@GS", played=True)
    kept = Seen(tmp_path / "seen.json").get("2026-11-22:BOS@GS")              # after a restart
    assert kept["link"] == "https://y/w" and kept["played"] is True
    for i in range(Seen.KEEP + 4):
        seen.put(f"game {i}", link="x")
    assert len(Seen(tmp_path / "seen.json")._games) == Seen.KEEP
    assert Seen(tmp_path / "none" / "seen.json").get("x") == {}


# ---------------------------------------------------------------- the NHL's and the NFL's (issue #75)
FLYERS = Played("Philadelphia Flyers", "Toronto Maple Leafs", date(2026, 11, 30), "nhl")
NHLS = Candidate("n", "Flyers vs. Maple Leafs | NHL Highlights | Nov 30, 2026", "NHL", 633, 90_000, True)
SPORTSNET = Candidate("s", "NHL Highlights | Flyers vs. Maple Leafs - November 30, 2026", "SPORTSNET", 623, 200_000, True)
JETS = Played("New York Jets", "Miami Dolphins", date(2026, 11, 29), "nfl", 12)
NFLS = Candidate("f", "New York Jets vs Miami Dolphins Game Highlights | 2026 NFL Season Week 12", "NFL", 907, 1_000_000, True)


def test_the_nhl_has_every_game_on_its_own_channel_by_the_day():
    assert pick([SPORTSNET, NHLS], FLYERS) is NHLS and pick([SPORTSNET], FLYERS) is SPORTSNET
    vegas = Played("Vegas Golden Knights", "Edmonton Oilers", date(2026, 11, 24), "nhl")
    assert highlights.nickname(vegas.away) == "Golden Knights" and highlights.nickname("Detroit Red Wings") == "Red Wings"
    assert judge(Candidate("k", "Knights vs. Oilers | NHL Highlights | Nov 24, 2026", "NHL", 630, 1, True), vegas) is not None     # as two titles of three have them
    teams_own = Candidate("v", "HIGHLIGHTS | Vegas Golden Knights 5, Edmonton Oilers 3 | Nov. 24, 2026", "Vegas Golden Knights", 656, 1, True)
    assert judge(teams_own, vegas) is not None and judge(teams_own, vegas) < judge(replace(NHLS, title="Knights vs. Oilers | NHL Highlights | Nov 24, 2026"), vegas)
    for candidate, why in (
            (replace(NHLS, title="Flyers vs. Maple Leafs | NHL Highlights | March 8, 2026"), "the same two, in spring"),
            (replace(NHLS, channel="GAMETIME HIGHLIGHTS"), "a verified channel that is neither the league's nor a team's"),
            (replace(NHLS, channel="VP Reacts", title=NHLS.title + " - Reaction Video", verified=False), "somebody watching them"),
            (Candidate("h", "Tyrel Bauer vs Tanner Jeannot | Nov 30, 2026 | Philadelphia Flyers at Toronto Maple Leafs", "NHL", 152, 1, True), "a fight"),
            (replace(NHLS, title="Philadelphia Flyers vs Toronto Maple Leafs 11/30/2026 NHL 27 Gameplay Highlights Nov 30, 2026", channel="NHL"), "a video game"),
            (replace(NHLS, channel="NHL and Flyers", verified=False), "posted together, as the search has it")):
        assert judge(candidate, FLYERS) is None, why
    assert judge(NHLS, replace(FLYERS, league="nba")) is not None           # (the NBA's rules take any verified channel)
    assert judge(NHLS, replace(FLYERS, league="wnba")) is None and highlights.find(replace(FLYERS, league="wnba"), search=None) is None
    assert highlights.questions(FLYERS) == ("NHL highlights Flyers vs Maple Leafs November 30, 2026",
                                            "Toronto Maple Leafs vs Philadelphia Flyers highlights November 30, 2026")


def test_the_nfl_names_the_season_and_the_week_and_not_the_day():
    assert pick([NFLS], JETS) is NFLS
    teams_own = Candidate("t", "Chargers vs. Jets Full Game Highlights | 2026 Week 11", "Los Angeles Chargers", 497, 1, True)
    plain_one = Candidate("p", "New York Jets vs. Los Angeles Chargers Highlights | NFL 2026 Season Week 11", "NFL", 718, 1, True)
    at_chargers = Played("New York Jets", "Los Angeles Chargers", date(2026, 11, 22), "nfl", 11)
    assert pick([teams_own, plain_one], at_chargers) is plain_one            # the league's own, whatever it calls them
    short_name = Candidate("r", "Las Vegas Raiders Highlights vs. Cleveland Browns | 2026 Regular Season Week 12", "Raiders", 298, 1, True)
    assert judge(short_name, Played("Las Vegas Raiders", "Cleveland Browns", date(2026, 11, 29), "nfl", 12)) is not None      # a team's own
    for candidate, why in (
            (replace(NFLS, title="Miami Dolphins vs. New York Jets Game Highlights | 2026 NFL Season Week 7"), "their other game of the season"),
            (replace(NFLS, title="Miami Dolphins vs. New York Jets | 2023 Week 12 Game Highlights"), "that week of another year"),
            (replace(NFLS, title="Jets vs. Dolphins | NFL Week 12 Game Highlights"), "no year: any year's"),
            (replace(NFLS, title="New York Jets vs Miami Dolphins Game Highlights | 2026 NFL Season Week 1"), "week 1 is not week 12"),
            (replace(NFLS, title="New York Jets vs Miami Dolphins | 2026 Week 12 Game Preview"), "before the game"),
            (replace(NFLS, title="Highlights: Aaron Rodgers' Best Plays vs. Dolphins | 2026 Regular Season Week 12 | New York Jets",
                     channel="New York Jets"), "one player's"),
            (replace(NFLS, title="I'M DEAD INSIDE.. " + NFLS.title, channel="xaive"), "a verified channel watching them"),
            (replace(NFLS, title="New York Jets vs Miami Dolphins Full Game Highlights | Nov 29 | NFL Season 2026 | Week 12",
                     channel="MD KHAN", seconds=1200), "half the broadcast, from nobody")):
        assert judge(candidate, JETS) is None, why
    assert judge(NFLS, replace(JETS, week=0)) is None                        # before the season: no week to tell it by,
    assert highlights.find(replace(JETS, week=0), search=None) is None       # and nothing is asked
    january = Played("Seattle Seahawks", "Carolina Panthers", date(2027, 1, 3), "nfl", 17)
    assert highlights.season(january.day) == 2026 and highlights.stage(january) == "Week 17"
    assert judge(replace(NFLS, title="Seattle Seahawks vs Carolina Panthers Game Highlights | 2026 NFL Season Week 17"), january) is not None
    assert highlights.questions(JETS) == ("New York Jets vs. Miami Dolphins game highlights NFL 2026 season Week 12",
                                          "Jets at Dolphins highlights Week 12")


def test_the_nfls_playoffs_are_titled_by_their_round():
    """As the NFL's channel had those of January and February 2026."""
    def of(title, away, home, day, week):
        return judge(replace(NFLS, title=title), Played(away, home, day, "nfl", week, True))
    rams = ("Los Angeles Rams", "Carolina Panthers", date(2026, 1, 10))
    assert of("Los Angeles Rams vs. Carolina Panthers Game Highlights | NFL 2025 Season Wild Card", *rams, 1) is not None
    assert of("Los Angeles Rams vs Carolina Panthers Game Highlights | 2025 NFL Season Week 13", *rams, 1) is None     # the season's
    assert of("Los Angeles Rams vs. Carolina Panthers Game Highlights | NFL 2024 Season Wild Card", *rams, 1) is None
    assert of("Houston Texans vs New England Patriots Game Highlights | 2025 NFL Season Divisional Round",
              "Houston Texans", "New England Patriots", date(2026, 1, 18), 2) is not None
    assert of("New England Patriots vs Denver Broncos Game Highlights | 2025 NFL Season AFC Championship",
              "New England Patriots", "Denver Broncos", date(2026, 1, 25), 3) is not None
    last = ("Seattle Seahawks", "New England Patriots", date(2026, 2, 8))
    assert highlights.stage(Played(*last, "nfl", 5, True)) == "Super Bowl LX" and highlights.roman(49) == "XLIX"
    assert of("Seattle Seahawks vs New England Patriots | Super Bowl LX Game Highlights", *last, 5) is not None       # no year in it
    assert of("Seattle Seahawks vs New England Patriots | Super Bowl XLIX Game Highlights", *last, 5) is None         # 2015's
    assert of("New England Patriots vs. Seattle Seahawks Game Highlights Week 1 | NFL 2026", *last, 5) is None
    assert of("NFC vs. AFC Flag Football Game Highlights | 2026 Pro Bowl", "NFC", "AFC", date(2026, 2, 3), 4) is None
    assert highlights.find(Played("NFC", "AFC", date(2026, 2, 3), "nfl", 4, True), search=None) is None
    assert highlights.questions(Played(*rams, "nfl", 1, True))[0] == "Los Angeles Rams vs. Carolina Panthers game highlights NFL 2025 season Wild Card"


def test_a_video_the_league_posted_together_with_a_team_is_looked_at_by_itself():
    """The search calls its channel "NFL and Raiders" and does not say it is verified (seen on a game of 29 Nov 2026)."""
    game = Played("Las Vegas Raiders", "Cleveland Browns", date(2026, 11, 29), "nfl", 12)
    joint = Candidate("j", "Las Vegas Raiders vs Cleveland Browns Game Highlights | 2026 NFL Season Week 12", "NFL and Raiders", 975, 1, False)
    teams = Candidate("r", "Las Vegas Raiders Highlights vs. Cleveland Browns | 2026 Regular Season Week 12", "Raiders", 298, 1, True)
    other = Candidate("o", "Fernando Mendoza Every Throw & Run in First Career Win | Week 12", "NFL and Raiders", 343, 1, False)
    asked = []

    def whose(answer):
        def look(candidate):
            asked.append(candidate.id)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return look

    assert pick([joint, teams, other], game) is teams                        # nobody to ask: the team's own five minutes
    best = pick([teams, other, joint], game, whose("@NFL"))
    assert best.id == "j" and best.link == joint.link and asked == ["j"]     # only the one that would be the game's
    assert pick([joint, teams], game, whose("@nflfan")) is teams             # anybody can call a channel that
    assert pick([joint, teams], game, whose(OSError("no net"))) is teams and pick([joint], game, whose("")) is None
    asked.clear()
    assert pick([replace(joint, id=str(i)) for i in range(5)], game, whose("@somebody")) is None and asked == ["0", "1"]      # two looks at most
    assert highlights.find(game, search=lambda played: [joint, teams], whose=whose("@NFL")).id == "j"
    asked.clear()
    assert pick([NFLS, replace(NFLS, id="v", channel="NFL and Jets")], JETS, whose("@NFL")) is NFLS and asked == []       # a verified one is not asked about


# ---------------------------------------------------------------- football's (issue #75)
DERBY = Played("Liverpool", "Everton", date(2026, 11, 29), "eng.1", also=(("Liverpool",), ("Everton",)), score=(1, 1))
CELTA = Played("Villarreal", "Celta Vigo", date(2026, 11, 29), "esp.1", also=(("Villarreal",), ("Celta Vigo", "celta", "vigo")), score=(1, 2))
LALIGA = Candidate("l", "CELTA 1 - 2 VILLARREAL CF | HIGHLIGHTS LALIGA EA SPORTS", "LALIGA EA SPORTS", 195, 300_000, True)
REDS = Candidate("r", "Highlights: Everton 1-1 Liverpool | Szoboszlai Scores In Merseyside Derby | Premier League", "Liverpool FC", 120, 400_000, True)
LONG = Candidate("x", "Extended Highlights: Everton 1-1 Liverpool | Premier League", "Liverpool FC", 597, 150_000, True)


def test_a_football_matchs_highlights_are_the_leagues_own_or_one_of_the_two_clubs_own():
    """Titles as they were on YouTube on 1 Dec 2026, for the matches of 25 to 30 November."""
    assert judge(LALIGA, CELTA) is not None and judge(REDS, DERBY) is not None and judge(LONG, DERBY) > judge(REDS, DERBY)
    for title, channel, game in (
            ("ANGERS SCO - RC LENS (2-5) | Week 12 - Ligue 1 McDonald's 26/27", "Ligue 1 McDonald’s",       # the score, and no word for it
             Played("Lens", "Angers", date(2026, 11, 28), "fra.1", also=(("Lens",), ("Angers",)), score=(2, 5))),
            ("OLYMPIQUE LYONNAIS - AS MONACO (1-3) | Week 12 - Ligue 1 McDonald's 26/27", "Ligue 1 McDonald’s",
             Played("AS Monaco", "Lyon", date(2026, 11, 29), "fra.1", also=(("Monaco", "monaco"), ("Lyon", "lyon")), score=(1, 3))),
            ("Thuram Scores Twice in Inter Haul! | INTER-GENOA | HIGHLIGHTS | Serie A 2026/27", "Serie A",
             Played("Genoa", "Internazionale", date(2026, 11, 28), "ita.1", also=(("Genoa", "genoa"), ("Inter Milan", "internazionale")), score=(4, 0))),
            ("Resumo: Benfica 4-0 Famalicão (Liga 26/27 #12)", "VSPORTS - Liga Portugal",
             Played("FC Famalicao", "Benfica", date(2026, 11, 30), "por.1", also=(("FC Famalicao", "famalicao"), ("Benfica", "benfica")), score=(4, 0))),
            ("Huge Point Against Bayern! | HAMBURGER SV - FC BAYERN | Highlights | Matchday 11 – Bundesliga 26/27", "Bundesliga",
             Played("Bayern Munich", "Hamburg SV", date(2026, 11, 28), "ger.1", also=(("Bayern", "bayern", "munich"), ("Hamburg", "hamburg")), score=(0, 0))),
            ("Columbus Crew vs. Inter Miami CF | Full Match Highlights | 2026 Audi MLS Cup Playoffs", "Major League Soccer",
             Played("Inter Miami CF", "Columbus Crew", date(2026, 11, 28), "usa.1", also=(("Miami", "miami"), ("Columbus", "columbus", "crew")), score=(1, 0))),
            ("Brighton & Hove Albion 0 Newcastle United 1 | EXTENDED Premier League Highlights", "Newcastle United",      # no score as one
             Played("Newcastle United", "Brighton & Hove Albion", date(2026, 11, 29), "eng.1", also=(("Newcastle", "newcastle"), ("Brighton", "brighton", "hove", "albion")), score=(0, 1))),
            ("Manchester United 0-4 Brentford | Wilson, Ajer & Schade score 🎯 | Extended Premier League Highlights", "Brentford Football Club",
             Played("Brentford", "Manchester United", date(2026, 11, 28), "eng.1", also=(("Brentford", "brentford"), ("Man Utd",)), score=(0, 4))),
            ("Man Utd 0-4 Brentford | Highlights", "Manchester United",
             Played("Brentford", "Manchester United", date(2026, 11, 28), "eng.1", also=(("Brentford", "brentford"), ("Man Utd",)), score=(0, 4))),
            ("PSG 2-2 ROMA | UCL HIGHLIGHTS 2026-27", "AS Roma",                                           # a season is not a score
             Played("AS Roma", "Paris Saint-Germain", date(2026, 11, 25), "uefa.champions", also=(("AS Roma", "roma"), ("PSG", "paris", "saint", "germain")), score=(2, 2))),
            ("Atlético de Madrid 2-0 Viking | ⚽ Sørloth & Julián Alvarez | HIGHLIGHTS, UCL - MD5", "Atlético de Madrid",
             Played("Viking FK", "Atlético Madrid", date(2026, 11, 25), "uefa.champions", also=(("Viking FK", "viking"), ("Atlético", "atletico")), score=(2, 0)))):
        assert judge(Candidate("v", title, channel, 200, 1, True), game) is not None, title


def test_what_is_not_a_football_matchs_highlights():
    def said(title, channel="Liverpool FC", seconds=200, verified=True, game=DERBY):
        return judge(Candidate("v", title, channel, seconds, 1, verified), game)
    assert said("Highlights: Everton 1-1 Liverpool") is not None and said("Highlights: Everton 1-1 Liverpool", "Everton Football Club") is not None
    for title, channel, why in (
            ("Everton vs Liverpool - Highlights", "Setanta Sports Premier League", "somebody who shows the league somewhere"),
            ("Everton vs Liverpool 1-1 HIGHLIGHTS | Premier League 2026/27", "Dollar VFX", "anybody, verified or not"),
            ("🔴 Everton vs Liverpool 1 - 1 | HIGHLIGHTS & GOALS | Premier League 2026 – Live eFootball Simulation", "Liverpool FC", "a video game"),
            ("EVERTON 1-2 LIVERPOOL | Premier League Highlights", "Everton Football Club", "another season's match, by its score"),
            ("Liverpool Fans MISERABLE 😖 Reactions to Everton 1-1 Liverpool | Highlights", "Liverpool FC", "people watching"),
            ("\"Our finishing wasn't sharp enough.\" | Press Conference | Everton 1-1 Liverpool | Highlights", "Liverpool FC", "the press conference"),
            ("Highlights: Everton Women 1-1 Liverpool Women", "Liverpool FC", "the women's match"),
            ("Highlights: Liverpool U21 1-1 Everton U21", "Liverpool FC", "the reserves'"),
            ("Everton 1-1 Liverpool | Inside Anfield", "Liverpool FC", "not highlights"),
            ("Highlights: Arsenal 1-1 Liverpool", "Liverpool FC", "another match"),
            ("Highlights: Everton 1-1 Liverpool", "Liverpool Fan TV", "not the club's own")):
        assert said(title, channel) is None, why
    assert said("Highlights: Everton 1-1 Liverpool", verified=False) is None and said("Highlights: Everton 1-1 Liverpool", seconds=40) is None
    assert said("CELTA 1 - 2 VILLARREAL CF", "LALIGA EA SPORTS", game=CELTA) is not None              # the league's own may say the score only
    assert said("CELTA 1 - 2 VILLARREAL CF", "RC Celta", game=CELTA) is None                           # a club's has to say what it is
    assert said("RC CELTA 3 - 2 VILLARREAL CF | HIGHLIGHTS LALIGA EA SPORTS", "LALIGA EA SPORTS", game=CELTA) is None
    assert said("Highlights | Celta 1-2 Villarreal", "RC Celta", game=CELTA) is not None              # "Celta" is that club's alone
    assert said("Highlights: Everton 1-1 Liverpool", game=replace(DERBY, league="uefa.champions")) is not None        # any competition's
    assert highlights.its_scores("PSG 2-2 ROMA | UCL 2026-27 (0 - 1 at the half), 3:1 on 27/11/26") == {(2, 2), (0, 1), (3, 1)}
    assert highlights.called("Internazionale", ("Inter Milan",)) == ("internazionale", "inter milan", "inter")
    assert highlights.called("FC Cologne") == ("fc cologne", "cologne", "koln") and highlights.bare("Official Brighton & Hove Albion FC") == "brighton hove albion"


def test_a_football_match_is_told_by_the_day_its_highlights_were_put_up():
    """Two clubs meet every season, and few titles say which season's match they are of."""
    older = replace(LALIGA, id="o", views=900_000)                                 # last season's, with the same score
    days = {"l": Look("@LaLiga", date(2026, 11, 29)), "o": Look("@LaLiga", date(2025, 12, 14))}
    asked = []

    def look(candidate):
        asked.append(candidate.id)
        if isinstance(days[candidate.id], Exception):
            raise days[candidate.id]
        return days[candidate.id]
    assert pick([LALIGA, older], CELTA, look=look) is LALIGA and asked == ["o", "l"]              # the best first, and on until one is it
    assert pick([LALIGA, older], CELTA) is None and highlights.find(CELTA, search=lambda game: [older], look=look) is None
    for put_up, found in ((date(2026, 11, 28), True), (date(2026, 11, 27), False), (date(2026, 12, 3), True), (date(2026, 12, 4), False)):
        days["l"] = Look("@LaLiga", put_up)                # from the day before (a match at night, by America's day) to four after
        assert (pick([LALIGA], CELTA, look=look) is LALIGA) is found
    days["l"] = Look("@laliga-fans", date(2026, 11, 29))                           # a channel that is only called as the league's is
    assert pick([LALIGA], CELTA, look=look) is None
    days["l"] = Look("@LALIGA", date(2026, 11, 29))
    assert pick([LALIGA], CELTA, look=look) is LALIGA
    days.update(l=OSError("no net"), r=Look("@LiverpoolFC", date(2026, 11, 30)), x=Look("@LiverpoolFC", date(2026, 12, 1)))
    assert pick([LALIGA], CELTA, look=look) is None                                # not known to be it: not it
    assert pick([REDS, LONG], DERBY, look=look) is LONG                            # a club's own, whatever its handle; the longer one
    asked.clear()
    many = [replace(REDS, id=str(i), views=i) for i in range(8)]
    days.update({str(i): Look("@LiverpoolFC", date(2024, 4, 24)) for i in range(8)})
    assert pick(many, DERBY, look=look) is None and asked == ["7", "6", "5", "4", "3"]             # five looks at most
    assert highlights.find(DERBY, search=lambda game: [REDS], look=lambda candidate: days["r"]) is REDS


def test_what_youtube_is_asked_for_a_football_match_and_what_the_mode_knows_of_its_clubs():
    assert highlights.questions(DERBY) == ("Everton vs Liverpool highlights November 29, 2026", "Everton 1-1 Liverpool highlights",
                                           "Premier League highlights Everton Liverpool")
    assert highlights.questions(replace(CELTA, score=None))[1] == "Celta Vigo vs Villarreal highlights"
    premier, laliga = BY_KEY["eng.1"], BY_KEY["esp.1"]

    def match(league, home, away, score=("0", "4")):
        return nba.Game(datetime(2026, 11, 28, 17, 30).astimezone(), "post", "FT", 2,
                        nba.Side(away[0], score[1], True, None, id=away[1], name=away[2], short=away[3]),
                        nba.Side(home[0], score[0], False, None, id=home[1], name=home[2], short=home[3]), league=league)
    asked = nba.asked_for(match(premier, ("MAN", "360", "Manchester United", "Man Utd"), ("BRE", "337", "Brentford", "Brentford")))
    assert (asked.home, asked.away, asked.league, asked.score, asked.day) == ("Manchester United", "Brentford", "eng.1", (0, 4), date(2026, 11, 28))
    assert asked.also == (("Brentford", "brentford"), ("Man Utd",))                # "Manchester" and "United" are other clubs' too
    real = nba.asked_for(match(laliga, ("RMA", "86", "Real Madrid", "Real Madrid"), ("ALA", "96", "Alavés", "Alavés"), ("1", "2")))
    assert real.also == (("Alavés", "alaves"), ("Real Madrid",)) and real.score == (1, 2)
    cup = nba.asked_for(match(premier, ("LIV", "364", "Liverpool", "Liverpool"), ("POR", "437", "FC Porto", "FC Porto")))      # a club of no list
    assert cup.also == (("FC Porto", "porto"), ("Liverpool", "liverpool")) and cup.away == "FC Porto"
    plain = nba.asked_for(match(premier, ("LIV", "364", "", ""), ("EVE", "368", "", "")))        # no names in the feed: the list's
    assert (plain.home, plain.away) == ("Liverpool", "Everton") and plain.also[0][0] == "Everton"
    on = replace(match(premier, ("LIV", "364", "Liverpool", "Liverpool"), ("EVE", "368", "Everton", "Everton")), state="in")
    assert nba.asked_for(on).score is None
    # a club picked under a European cup plays in its own league most weeks, whose channel has that match
    europa = BY_KEY["uefa.europa"]
    basque = match(europa, ("RSO", "89", "Real Sociedad", "Real Sociedad"), ("SEV", "243", "Sevilla", "Sevilla"), ("2", "4"))
    assert nba.asked_for(basque).league == "uefa.europa" and "real" in nba.asked_for(basque).also[1]      # (one "Real" in that cup)
    at_home = nba.asked_for(replace(basque, of="esp.1", cup="LALIGA"))
    assert at_home.league == "esp.1" and at_home.also == (("Sevilla", "sevilla"), ("Real Sociedad", "sociedad"))
    assert nba.asked_for(replace(basque, of="esp.copa_del_rey", cup="Copa del Rey")).league == "uefa.europa"       # a cup of no channel
    night = nba.asked_for(replace(match(premier, ("LIV", "364", "Liverpool", "Liverpool"), ("POR", "437", "FC Porto", "FC Porto")),
                                  of="uefa.champions", cup="Champions League"))
    assert night.league == "uefa.champions" and judge(Candidate("v", "Highlights: Liverpool 0-4 FC Porto", "Liverpool FC", 120, 1, True), night) is not None


# ---------------------------------------------------------------- the mode
class Reel:
    """Stands in for the video's player."""

    def __init__(self, source, on_end=None):
        self.source, self.on_end = source, on_end
        self.state, self.position, self.duration, self.seq, self.stopped, self.sound, self.volume = "playing", 0.0, 592.0, 0, False, None, None
        self.rate = 30.0
        self.frame = av.VideoFrame(640, 360, "yuv420p")
        for plane, value in zip(self.frame.planes, (210, 100, 180)):
            plane.update(bytes([value]) * plane.buffer_size)

    def ask(self):
        self.seq, self.position = self.seq + 1, self.position + 0.04

    def latest(self):
        return self.seq, self.frame

    def set_sound(self, on):
        self.sound = on

    def stop(self):
        self.stopped = True


def side(abbr, score, lines=()):
    return nba.Side(abbr, str(score), False, None, "10-5", tuple(lines), "007a33")


def make(tmp_path, monkeypatch, values=None, found=WHOLE, ended=3.0, direct=True):
    """The mode with BOS picked, whose game ended `ended` hours ago, and a search that finds `found`."""
    game = nba.Game(datetime.now().astimezone() - timedelta(hours=ended), "post", "Final", 4, side("BOS", 87), side("GS", 88))
    world = SimpleNamespace(game=game, searched=[], reels=[], found=found)
    monkeypatch.setattr(nba, "fetch_games", lambda team, league=None: [world.game])
    monkeypatch.setattr(nba, "logo", lambda side, size, league=None: None)

    def find(game):
        world.searched.append(game)
        if isinstance(world.found, Exception):
            raise world.found
        return world.found

    def player(*args, **kwargs):
        world.reels.append(Reel(*args, **kwargs))
        return world.reels[-1]

    mode = nba.Nba({"team": "BOS", "highlights": "play", **(values or {})})
    mode.direct, mode.audible = direct, True
    mode._find, mode._make_player = find, player
    mode._details = lambda team, game: nba.Game(game.when, "post", "Final", 4, side("BOS", 87, (20, 22, 33, 12)), side("GS", 88, (27, 17, 25, 19)))
    mode._seen = Seen(tmp_path / "seen.json")
    return mode, world


async def steps(mode, count=6):
    pictures = []
    for _ in range(count):
        picture = await mode.frame()
        if picture is not None:
            pictures.append(picture)
        await asyncio.sleep(0.01)                                            # the search runs in a thread
    return pictures


def test_highlights_are_off_unless_switched_on_and_only_for_a_picked_team(tmp_path, monkeypatch):
    setting = {s.key: s for s in nba.Nba.settings}["highlights"]
    assert setting.default == "off" and nba.Nba.actions == (("highlights", "Highlights"),)
    for values, direct in (({"highlights": "off"}, True), ({"team": "all"}, True), ({}, False)):
        mode, world = make(tmp_path, monkeypatch, values, direct=direct)
        pictures = asyncio.run(steps(mode))
        assert len(pictures) == 1 and world.searched == [] and world.reels == [] and mode.tick is None      # the scores, once


def test_the_last_games_highlights_play_once_and_then_the_scores_are_back(tmp_path, monkeypatch):
    async def main():
        mode, world = make(tmp_path, monkeypatch)
        scores = (await steps(mode, 1))[0]
        pictures = await steps(mode, 8)
        assert world.searched == [Played("Boston Celtics", "Golden State Warriors", nba.played_on(world.game))]
        reel = world.reels[0]
        assert reel.source == WHOLE.link and mode.tick == video.TICK and mode.quality == video.QUALITY
        mode.sent_bytes = 60_000                                             # more than the cooler takes in a 30th of a second:
        await steps(mode, 2)
        assert video.LEAST_QUALITY <= mode.quality < video.QUALITY           # less sharp, and not fewer pictures
        assert mode.status.startswith("Highlights: BOS at GS · 0:00 of 9:52") and mode.active       # Auto keeps it on screen
        last = pictures[-1]
        assert isinstance(last, Part) and last.fits and last.at == (0, nba.REEL_TOP)       # only the video's rows change:
        assert last.picture.size == (480, nba.REEL_PART) and all(p.page is last.page for p in pictures)     # one page
        assert nba.REEL_TOP + nba.REEL_PART <= 468                           # (the points per period begin below them)
        page = last.whole
        middle = (240, nba.REEL_TOP + nba.REEL_SIZE[1] // 2)
        assert last.page.getpixel(middle) == (0, 0, 0)                       # the page by itself has a hole there
        assert page.size == (480, 640) and page.getpixel(middle) != scores.getpixel(middle)          # the video, in the middle
        assert page.getpixel((240, 20)) != (0, 0, 0) and page.getpixel((240, 620)) != (0, 0, 0)      # with the score round it
        assert page.getpixel((104, 544)) != page.getpixel((104, 520))        # the points per period, which the feed's
        assert reel.sound is False                                           # list of games does not have. No sound unless set

        reel.on_end()                                                        # the video is over
        back = await steps(mode, 3)
        assert reel.stopped and mode.tick is None and mode.quality is None and len(back) == 1
        assert back[0].tobytes() == scores.tobytes() and not mode.status.startswith("Highlights")
        assert mode._seen.get(nba.reel_key(world.game))["played"] is True
        await steps(mode, 4)
        assert len(world.reels) == 1 and len(world.searched) == 1            # once

        again = nba.Nba({"team": "BOS", "highlights": "play"})               # and not again after a restart
        again.direct, again._find, again._make_player, again._seen = True, mode._find, mode._make_player, Seen(tmp_path / "seen.json")
        await steps(again, 4)
        assert len(world.reels) == 1 and len(world.searched) == 1

    asyncio.run(main())


def test_they_are_looked_for_again_until_youtube_has_them(tmp_path, monkeypatch):
    async def main():
        mode, world = make(tmp_path, monkeypatch, found=None)
        await steps(mode, 5)
        assert len(world.searched) == 1 and world.reels == [] and mode.tick is None
        await steps(mode, 5)
        assert len(world.searched) == 1                                      # not at every look
        world.found = OSError("no net")
        mode._next_look.clear()                                              # ten minutes later
        await steps(mode, 4)
        assert len(world.searched) == 2 and world.reels == []
        world.found = WHOLE
        mode._next_look.clear()
        await steps(mode, 5)
        assert len(world.searched) == 3 and len(world.reels) == 1

    asyncio.run(main())


def test_an_old_game_is_left_alone_but_the_button_plays_it_and_ends_it(tmp_path, monkeypatch):
    async def main():
        mode, world = make(tmp_path, monkeypatch, ended=40.0)                # the day before yesterday
        await steps(mode, 4)
        assert world.searched == [] and world.reels == []
        mode.act("highlights")
        await steps(mode, 5)
        assert len(world.reels) == 1 and mode.status.startswith("Highlights")
        mode.act("highlights")                                               # enough of them
        await steps(mode, 2)
        assert world.reels[0].stopped and mode.tick is None
        mode.act("highlights")                                               # and once more, although they were played
        await steps(mode, 5)
        assert len(world.reels) == 2 and len(world.searched) == 1            # which video it is, is known

        (tmp_path / "other").mkdir()
        off, world = make(tmp_path / "other", monkeypatch, {"highlights": "off"}, found=None)
        await steps(off, 2)
        off.act("highlights")                                                # the button, with the setting off and no video
        await steps(off, 5)
        assert len(world.searched) == 1 and "no highlights on YouTube yet" in off.status
        await steps(off, 5)
        assert len(world.searched) == 1                                      # asked once: the button does not keep looking
        off._note_until = 0.0                                                # and some minutes later it says no more
        await steps(off, 1)
        assert off.status == "No upcoming games"

    asyncio.run(main())


def test_a_video_that_will_not_play_and_a_mode_that_is_closed(tmp_path, monkeypatch):
    async def main():
        mode, world = make(tmp_path, monkeypatch, {"sound": "60"})
        await steps(mode, 6)
        reel = world.reels[0]
        assert reel.sound is True and reel.volume == 0.6                     # as loud as the setting says
        reel.state = "failed"
        back = await steps(mode, 3)
        assert reel.stopped and len(back) == 1 and mode.tick is None
        assert not mode._seen.get(nba.reel_key(world.game)).get("played") and "would not play" in mode.status
        await steps(mode, 6)
        assert len(world.reels) == 1 and len(world.searched) == 1            # not over and over: ten minutes later
        mode.act("highlights")                                               # or when the button asks
        await steps(mode, 5)
        assert len(world.reels) == 2 and len(world.searched) == 2 and not world.reels[1].stopped
        await mode.close()
        assert world.reels[1].stopped

    asyncio.run(main())


def test_another_leagues_highlights_play_in_the_mode(tmp_path, monkeypatch):
    async def main():
        mode, world = make(tmp_path, monkeypatch, {"league": "nfl", "team": "NYJ"})
        game = nba.Game(datetime.now().astimezone() - timedelta(hours=4), "post", "Final", 4, side("NYJ", 23), side("MIA", 12),
                        league=NFL, week=12)
        world.game = game
        mode._details = lambda team, game: replace(game, away=side("NYJ", 23, (7, 3, 10, 3)), home=side("MIA", 12, (0, 6, 0, 6)))
        world.found = NFLS
        await steps(mode, 8)
        assert world.searched == [replace(JETS, day=nba.played_on(game))] and world.reels[0].source == NFLS.link
        assert mode.status.startswith("Highlights: NYJ at MIA")
        assert nba.reel_key(game) == f"nfl:{nba.played_on(game)}:NYJ@MIA"    # Carolina at Tampa Bay is the NHL's game too
        assert nba.reel_key(replace(game, league=NBA)) == f"{nba.played_on(game)}:NYJ@MIA"      # the NBA's as they were kept
        world.reels[0].on_end()
        await steps(mode, 3)
        assert mode._seen.get(nba.reel_key(game))["played"] is True
        assert nba.asked_for(replace(game, playoff=True, week=1)) == replace(JETS, day=nba.played_on(game), week=1, playoff=True)
        unknown = replace(game, away=side("XXX", 1))                         # a team the league's list does not have
        assert nba.asked_for(unknown).away == "XXX"

    asyncio.run(main())


def test_with_two_teams_each_ones_last_game_has_its_highlights_the_older_games_first(tmp_path, monkeypatch):
    """Issue #74."""
    def two(folder, found):
        folder.mkdir()
        mode, world = make(folder, monkeypatch, {"league2": "nfl", "team2": "NYJ"})
        jets = nba.Game(datetime.now().astimezone() - timedelta(hours=6), "post", "Final", 4, side("NYJ", 23), side("MIA", 12),
                        league=NFL, week=12)
        lists = {"BOS": [world.game], "NYJ": [jets]}                         # the Celtics' game ended three hours ago
        monkeypatch.setattr(nba, "fetch_games", lambda team, league=None: lists[team])
        mode._details = lambda team, game: game
        mode._find = lambda played: world.searched.append(played.away) or found.get(played.away)
        return mode, world, jets

    async def main():
        mode, world, jets = two(tmp_path / "both", {"New York Jets": NFLS, "Boston Celtics": WHOLE})
        await steps(mode, 6)
        assert world.searched == ["New York Jets"] and world.reels[0].source == NFLS.link and mode.status.startswith("Highlights: NYJ at MIA")
        world.reels[0].on_end()
        await steps(mode, 6)
        assert world.searched == ["New York Jets", "Boston Celtics"] and world.reels[1].source == WHOLE.link
        assert mode.status.startswith("Highlights: BOS at GS")
        world.reels[1].on_end()
        await steps(mode, 4)
        assert len(world.reels) == 2 and all(mode._seen.get(nba.reel_key(g))["played"] for g in (jets, world.game))
        mode.act("highlights")                                               # the button: the newest game's
        await steps(mode, 4)
        assert world.reels[2].source == WHOLE.link and len(world.searched) == 2

        mode, world, jets = two(tmp_path / "one", {"Boston Celtics": WHOLE})  # the older game's are not on YouTube yet:
        await steps(mode, 8)                                                 # the other's do not wait for them
        assert world.searched == ["New York Jets", "Boston Celtics"] and world.reels[0].source == WHOLE.link
        world.reels[0].on_end()
        await steps(mode, 6)
        assert len(world.searched) == 2 and len(world.reels) == 1            # (and the Jets' are looked for ten minutes later)
        mode._next_look.clear()
        await steps(mode, 3)
        assert world.searched[2:] == ["New York Jets"]

    asyncio.run(main())


def test_a_football_matchs_highlights_play_in_the_mode_with_the_home_team_on_the_left(tmp_path, monkeypatch):
    async def main():
        mode, world = make(tmp_path, monkeypatch, {"league": "eng.1", "team": "LIV"})
        home = nba.Side("LIV", "1", False, None, color="c8102e", id="364", name="Liverpool", short="Liverpool")
        away = nba.Side("EVE", "1", False, None, color="003399", id="368", name="Everton", short="Everton")
        game = nba.Game(datetime.now().astimezone() - timedelta(hours=5), "post", "FT", 2, away, home, league=BY_KEY["eng.1"],
                        notes=(("home", "12'", "M. Salah", ""), ("away", "80'", "J. Tarkowski", "")))
        world.game, world.found = game, REDS
        mode._details = lambda team, game: game
        pictures = await steps(mode, 8)
        asked = world.searched[0]
        assert (asked.home, asked.away, asked.league, asked.score, asked.day) == ("Liverpool", "Everton", "eng.1", (1, 1), nba.played_on(game))
        assert asked.also == (("Everton", "everton"), ("Liverpool", "liverpool"))
        assert world.reels[0].source == REDS.link and mode.status.startswith("Highlights: LIV v EVE · ")
        page = pictures[-1].page
        assert page.tobytes() == nba.render_reel("LIV", game).tobytes()
        american = nba.render_reel("LIV", replace(game, league=NBA))                # the away team on the left there
        assert page.crop((0, 100, 240, 140)).tobytes() != american.crop((0, 100, 240, 140)).tobytes()
        assert page.crop((0, 100, 120, 140)).tobytes() == american.crop((360, 100, 480, 140)).tobytes()      # "LIV", under its mark
        world.reels[0].on_end()
        await steps(mode, 3)
        assert mode._seen.get(nba.reel_key(game))["played"] is True and nba.reel_key(game).startswith("eng.1:")

    asyncio.run(main())


def test_in_auto_the_mode_on_screen_is_the_one_heard_and_packs_its_pictures_its_way():
    from deephack.modes import auto

    async def main():
        mode = auto.Auto({"order": "nba,now_playing", "fallback": "weather"})
        mode.direct, mode.audible = True, True
        seen = {}

        def child(name, active, quality):
            async def frame():
                seen[name] = (it.direct, it.audible)
                it.active = active
                return None
            it = mode.children[name]
            it.frame, it.quality = frame, quality

        child("nba", True, 75)
        child("now_playing", True, None)
        child("weather", False, None)
        mode._latest = {name: (1, None) for name in mode.children}
        mode._faded = lambda img, now: img
        await mode.frame()
        await mode.frame()
        assert mode.chosen == "nba" and mode.quality == 75
        assert seen == {"nba": (True, True), "now_playing": (True, False), "weather": (True, False)}

    asyncio.run(main())
