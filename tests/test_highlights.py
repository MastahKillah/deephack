"""A finished game's highlights: which YouTube video they are (highlights.py), and the Sports mode playing
them. YouTube and the score feed are stood in for."""
import asyncio
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import av
import pytest

from deephack import highlights
from deephack.highlights import Played, Seen, judge, pick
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
    assert judge(NHLS, replace(FLYERS, league="eng.1")) is None and highlights.find(replace(FLYERS, league="eng.1"), search=None) is None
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
