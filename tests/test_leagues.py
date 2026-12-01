"""The Sports mode's leagues (issue #68): what differs from the NBA, which tests/test_nba.py covers."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from PIL import Image

from deephack import light
from deephack.modes import base, leagues, nba
from deephack.modes import tamagotchi as pet
from deephack.modes.leagues import BY_KEY, LEAGUES, NBA

NFL, NHL, PREMIER, EUROPA = BY_KEY["nfl"], BY_KEY["nhl"], BY_KEY["eng.1"], BY_KEY["uefa.europa"]


def feed(state="in", detail="", period=1, clock=None, shown="", name="", home=("LIV", "364", "2"), away=("EVE", "368", "1"),
         lines=((), ()), details=(), completed=None, date="2026-11-29T16:30Z", number="700", season=2, of=None, situation=None):
    """A game as the feed has it. `of`: the competition, as a team's list of games names it; `situation`: where an
    NFL game stands (play())."""
    def side(which, team, line):
        return {"homeAway": which, "score": team[2], "winner": False, "records": [{"summary": "6-4-2"}],
                "linescores": [{"value": float(v)} for v in line],
                "team": {"id": team[1], "abbreviation": team[0], "color": "c8102e" if which == "home" else "003399"}}
    kind = {"state": state, "shortDetail": detail, "name": name}
    if completed is not None:
        kind["completed"] = completed
    status = {"period": period, "displayClock": shown, "type": kind}
    if clock is not None:
        status["clock"] = clock
    out = {"id": number, "date": date, "season": {"type": season}, "status": status, "competitions": [
        {"competitors": [side("home", home, lines[0]), side("away", away, lines[1])], "details": list(details)}]}
    if of is not None:
        out["league"] = {"slug": of[0], "abbreviation": of[1], "name": "its whole name"}
    if situation is not None:
        out["competitions"][0]["situation"] = situation
    return out


def event(league, **what):
    return nba.parse_event(feed(**what), league)


def goal(team, minute, who, **kind):
    return {"scoringPlay": True, "team": {"id": team}, "clock": {"displayValue": minute},
            "athletesInvolved": [{"shortName": who, "displayName": "the whole name"}], **kind}


def test_every_league_has_its_teams_and_a_team_is_found_by_what_the_settings_save():
    assert len({league.key for league in LEAGUES}) == len(LEAGUES) and LEAGUES[0] is NBA
    for league in LEAGUES:
        teams = league.teams
        assert len(teams) >= 14, league.name
        assert len({t.key for t in teams}) == len(teams) and len({t.id for t in teams}) == len(teams), league.name
        assert all(league.team(t.key) is t and league.key_of(t.id, "???") == t.key for t in teams)
        assert league.team("all") is None and league.api.startswith("https://site.api.espn.com/apis/site/v2/sports/")
    assert dict(nba.TEAMS)["GS"] == "Golden State Warriors" and len(nba.TEAMS) == 30         # the NBA's, as they always were
    # two clubs of the Europa League have one abbreviation: the second is saved with its number
    assert EUROPA.team("CEL").name == "Celta Vigo" and EUROPA.team("CEL.256").name == "Celtic"
    assert EUROPA.key_of("256", "CEL") == "CEL.256" and EUROPA.key_of("85", "CEL") == "CEL"
    assert NBA.key_of("no such number", "XYZ") == "XYZ"                                       # a team the list does not have


def test_the_periods_have_each_sports_names():
    assert [NBA.period_name(p) for p in range(1, 7)] == ["Q1", "Q2", "Q3", "Q4", "OT", "2OT"]
    assert [NFL.period_name(p) for p in range(1, 6)] == ["Q1", "Q2", "Q3", "Q4", "OT"]
    assert [NHL.period_name(p) for p in range(1, 6)] == ["P1", "P2", "P3", "OT", "SO"]
    assert [NHL.period_name(p, playoff=True) for p in (4, 5, 6)] == ["OT", "2OT", "3OT"]       # no shootout there
    assert nba.period_name(6) == "2OT" and nba.period_name(2, NHL) == "P2"


def test_a_football_match_has_the_home_team_first_the_feeds_minute_and_its_goals():
    match = event(PREMIER, detail="67'", period=2, clock=4020.0, shown="67'", name="STATUS_SECOND_HALF", details=[
        goal("368", "5'", "D. Szoboszlai"), {"scoringPlay": False, "yellowCard": True, "team": {"id": "364"}, "clock": {"displayValue": "9'"}},
        goal("364", "25'", "J. Frimpong", ownGoal=True), goal("364", "61'", "M. Salah", penaltyKick=True),
        goal("364", "120'", "A. Keeper", shootout=True)])
    assert match.league is PREMIER and match.left is None and match.clock == "67'"             # no clock that runs down
    assert match.notes == (("away", "5'", "D. Szoboszlai", ""), ("home", "25'", "J. Frimpong", "og"), ("home", "61'", "M. Salah", "pen"))
    assert [s.abbr for s in nba.sides(match)] == ["LIV", "EVE"] and nba.versus(match) == "LIV v EVE"
    assert nba.score_line(match) == "LIV 2 – 1 EVE" and nba.live_label(match) == "67'"
    assert (match.home.id, match.away.id, match.home.key) == ("364", "368", "")
    # the feed files a goal and changes the score some seconds apart: while the match is on, a goal filed counts
    early = dict(detail="5'", shown="5'", home=("LIV", "364", "0"), away=("EVE", "368", "0"), details=[goal("368", "5'", "D. Szoboszlai")])
    assert nba.score_line(event(PREMIER, **early)) == "LIV 0 – 1 EVE"
    assert nba.score_line(event(PREMIER, **{**early, "home": ("LIV", "364", "2")})) == "LIV 2 – 1 EVE"     # the score first
    assert nba.score_line(event(PREMIER, state="post", **early)) == "LIV 0 – 0 EVE"                        # a result is the feed's
    at_half = event(PREMIER, detail="HT", period=1, shown="45'", name="STATUS_HALFTIME")
    assert nba.on_break(at_half) and nba.at_half(at_half) and nba.live_label(at_half) == "HT"
    assert nba.ask_pace(at_half, 1.0) == nba.HALF_ASK and nba.ask_pace(match, 1.0) == nba.LIVE_QUICK
    game = nba.parse_event({"id": "1", "date": "2026-11-29T16:30Z", "status": {"period": 3, "clock": 452.0, "displayClock": "7:32", "type": {"state": "in"}},
                            "competitions": [{"competitors": [{"homeAway": "home", "team": {"abbreviation": "GS"}}, {"homeAway": "away", "team": {"abbreviation": "MEM"}}]}]})
    assert game.league is NBA and game.notes == () and nba.versus(game) == "MEM @ GS" and game.left == 452.0


def test_two_clubs_with_one_abbreviation_are_told_apart_by_their_numbers():
    match = event(EUROPA, home=("CEL", "256", "2"), away=("CEL", "85", "1"))
    assert (nba._key(match.home), nba._key(match.away)) == ("CEL.256", "CEL") and match.home.abbr == "CEL"
    more = replace(match, home=replace(match.home, score="3"))
    assert nba.scored(match, more) == (("CEL.256", 1),)
    lit = nba.live_lights(more, (("CEL.256", 1),), 1.0)                                        # the home team's side: the left
    assert lit[0] == light.led((0xC8, 0x10, 0x2E), 1.0) and lit[7] == light.led((0x00, 0x33, 0x99), 0.05)


def test_a_match_that_was_called_off_is_neither_a_result_nor_to_come():
    base_day = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)

    def on(days, state, **more):
        return event(PREMIER, state=state, date=(base_day + timedelta(days=days)).strftime("%Y-%m-%dT%H:%MZ"), **more)
    off = on(-1, "post", detail="Canceled", name="STATUS_CANCELED", completed=False)
    assert off.state == "off"
    past, upcoming = nba.pick([on(-3, "post", completed=True), off, on(-2, "post", detail="FT"), on(1, "pre"), on(0, "post", detail="Postponed", completed=False)])
    assert [(g.when - base_day).days for g in past] == [-3, -2] and [g.state for g in upcoming] == ["pre"]


def test_a_teams_games_are_asked_for_as_its_league_has_them(monkeypatch):
    asked = []

    def get(url):
        asked.append(url)
        return {"events": []}
    monkeypatch.setattr(nba, "_get_json", get)
    nba.fetch_games("GS")
    nba.fetch_games("TB", NFL)
    assert asked == [NBA.api + "teams/gs/schedule", "https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/tb/schedule"]
    asked.clear()
    nba.fetch_games("LIV", PREMIER)                          # football: by number, what is to come is another list,
    address = "https://site.api.espn.com/apis/site/v2/sports/soccer/all/teams/364/schedule"       # and of every competition
    assert asked == [address, address + "?fixture=true"]
    asked.clear()
    nba.fetch_games("all", NHL)                              # day by day, outwards from today: five days each way
    assert len(asked) == 11 and all(a.startswith(NHL.api + "scoreboard?dates=") for a in asked)
    asked.clear()
    nba.fetch_games("all", PREMIER)                          # a league that plays at weekends: eight
    assert len(asked) == 17 and asked[0].startswith(PREMIER.api)


def test_a_game_that_is_on_is_asked_for_in_its_own_league(monkeypatch):
    match, asked = event(PREMIER, detail="67'", shown="67'"), []

    def get(url):
        asked.append(url)
        return {"id": "700", "date": "2026-11-29T16:30Z", "status": {"period": 2, "displayClock": "70'", "type": {"state": "in", "shortDetail": "70'"}},
                "competitions": [{"competitors": [{"homeAway": "home", "score": "3", "team": {"id": "364", "abbreviation": "LIV"}},
                                                  {"homeAway": "away", "score": "1", "team": {"id": "368", "abbreviation": "EVE"}}]}]}, 1.0
    monkeypatch.setattr(nba, "_get", get)
    got, good = nba.fetch_one("LIV", match)
    assert asked == [PREMIER.api + "scoreboard/700"] and got.league is PREMIER and got.clock == "70'" and got.home.score == "3"


def test_a_club_has_its_matches_of_every_competition(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    day = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)

    def on(days, number, of, **more):
        return feed(date=(day + timedelta(days=days)).strftime("%Y-%m-%dT%H:%MZ"), number=number, of=of, **more)
    league, europe, cup = ("eng.1", "Premier League"), ("uefa.champions", "UEFA Champions League"), ("eng.league_cup", "Carabao Cup")
    played = [on(-7, "1", league, state="post", detail="FT"), on(-3, "2", europe, state="post", detail="FT", home=("BRU", "570", "0"), away=("LIV", "364", "2"))]
    to_come = [on(0, "3", cup, state="pre", away=("EVE", "368", None), home=("LIV", "364", None)), on(4, "4", league, state="pre"),
               on(0, "3", cup, state="pre")]                                                    # (the feed could have one twice)
    asked = []

    def get(url):
        asked.append(url)
        if "/scoreboard/3" in url:                          # the match's own address: under the league's path, and without
            return on(0, "3", None, detail="12'", shown="12'", period=1)                        # a word of its competition
        return {"events": to_come if "fixture" in url else played}
    monkeypatch.setattr(nba, "_get_json", get)
    games = nba.fetch_games("LIV", PREMIER)
    assert [(g.id, g.cup) for g in games] == [("1", ""), ("2", "Champions League"), ("3", "Carabao Cup"), ("4", "")]
    assert [g.of for g in games] == ["", "uefa.champions", "eng.league_cup", ""]                # (whose channel its highlights are on)
    past, upcoming = nba.pick(games)
    assert [g.id for g in past] == ["1", "2"] and [g.id for g in upcoming] == ["3", "4"]
    # the other side of a European night is not of the league: it is known by its number, and so is its badge
    assert nba._key(past[1].home) == "BRU.570" and past[1].home.abbr == "BRU" and nba._key(past[1].away) == "LIV"
    page = nba.render_games("LIV", past, upcoming, PREMIER)
    plain = nba.render_games("LIV", [past[0], replace(past[1], cup="")], upcoming, PREMIER)
    changed = Image.frombytes("RGB", page.size, bytes(a ^ b for a, b in zip(page.tobytes(), plain.tobytes()))).getbbox()
    assert changed is not None and 216 <= changed[1] and changed[3] <= 240 and 120 <= changed[0] and changed[2] <= 360     # on its card
    # the tie that is on is not on the league's scoreboard: it is asked for at its own address, and stays the cup's
    asked.clear()
    live = nba.fetch_live("LIV", upcoming[0])
    assert asked == [PREMIER.api + "scoreboard/3"] and live.state == "in" and live.cup == "Carabao Cup" and live.clock == "12'"
    monkeypatch.setattr(nba, "_get", lambda url: (get(url), 1.0))
    assert nba.fetch_one("LIV", upcoming[0])[0].cup == "Carabao Cup" and nba.fetch_one("LIV", upcoming[0])[0].of == live.of == "eng.league_cup"
    assert nba._board("LIV", live).tobytes() != nba._board("LIV", replace(live, cup="")).tobytes()
    # the leagues that are asked for by a team's short name know nothing of this
    assert event(NBA, of=("some.cup", "Cup")).cup == "" and event(NBA, of=("some.cup", "Cup")).of == "" and NBA.key_of("570", "BRU") == "BRU"


def test_hockey_and_the_nfl_keep_a_clock_that_runs_without_tenths():
    game = event(NHL, detail="0:45 - 2nd", period=2, clock=45.0, shown="0:45", home=("CHI", "4", "3"), away=("MIN", "30", "2"), lines=((2, 1), (1, 1)))
    assert game.left == 45.0 and nba.live_label(game) == "P2 · 0:45" and nba.live_label(game, 44.2) == "P2 · 0:45"
    assert nba.clock_text(44.2, False) == "0:45" and nba.clock_text(44.2) == "44.2" and nba.clock_text(0.0, False) == "0:00"
    assert nba.versus(game) == "MIN @ CHI" and game.home.lines == (2, 1)
    intermission = replace(game, detail="End of 2nd", left=0.0, status="STATUS_END_PERIOD")
    assert nba.ask_pace(intermission, 1.0) == nba.HALF_ASK                                     # eighteen minutes of nothing
    assert nba.ask_pace(replace(intermission, league=NBA), 1.0) == nba.LIVE_QUICK              # the NBA's are two
    shootout = event(NHL, detail="SO", period=5, clock=0.0, shown="0:00", lines=((1, 1, 1, 0, 0), (1, 1, 1, 0, 1)))
    assert nba.live_label(shootout) == "SO"
    assert nba.live_label(replace(shootout, playoff=True, left=600.0, clock="10:00")) == "2OT · 10:00"


def test_each_sports_scoreboard(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    match = event(PREMIER, detail="67'", period=2, shown="67'", details=[goal("368", "5'", "D. Szoboszlai"), goal("364", "25'", "J. Frimpong", ownGoal=True)])
    page = nba._board("LIV", match)
    assert page.size == (480, 640) and nba._board("LIV", replace(match, clock="68'", detail="68'", status="x")) is page      # the minute is not on it
    another = replace(match, notes=match.notes + (("home", "70'", "M. Salah", ""),))
    assert nba._board("LIV", another) is not page                                               # a goal is: who scored it
    lit = nba._board("LIV", match, (("LIV", 1),))
    changed = Image.frombytes("RGB", page.size, bytes(a ^ b for a, b in zip(page.tobytes(), lit.tobytes()))).getbbox()
    assert changed[2] <= 300 and changed[1] >= 250 and changed[3] <= 520                        # the home team's score, on the left
    hockey = event(NHL, detail="12:00 - 2nd", period=2, clock=720.0, shown="12:00", home=("CHI", "4", "3"), away=("MIN", "30", "2"), lines=((2, 1), (1, 1)))
    nfl = replace(hockey, league=NFL)
    assert nba._board("CHI", hockey).tobytes() != nba._board("CHI", nfl).tobytes()             # three periods, and four
    white = replace(match, home=replace(match.home, color="ffffff"))                           # a club whose colour is white:
    assert max(nba._board("LIV", white).getpixel((240, 4))) < 130                               # the page stays dark under white writing
    assert nba._tint("fdb927") == (0xFD, 0xB9, 0x27) and nba._tint(None) == nba.BG_TOP          # the NBA's are as they were
    def under(game):                                                                            # where the goals stand
        return nba._board("LIV", game).crop((20, 500, 460, 600)).tobytes()
    bare = replace(match, notes=())                                                             # 2 – 1, and no goal filed (a
    level = replace(bare, home=replace(bare.home, score="0"), away=replace(bare.away, score="0"))      # friendly's are not):
    assert under(bare) != under(level) and under(bare) != under(match)                         # "No goals" is for 0 – 0
    assert under(bare) == under(replace(bare, home=replace(bare.home, score="3")))
    for league in LEAGUES[::3]:
        assert nba.render_games("all", [], [], league).size == (480, 640)
    listed = nba.render_games("LIV", [replace(match, state="post", detail="FT")], [], PREMIER)
    assert listed.tobytes() != nba.render_games("all", [replace(match, state="post", detail="FT")], [], PREMIER).tobytes()   # the team's name


class Match:
    """The mode on a cooler that is drawn on, following a football match that says what it is told to."""

    def __init__(self, monkeypatch, tmp_path, values=None):
        self.at, self.asked, self.leagues = 100.0, [], []
        monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
        monkeypatch.setattr(nba, "time", self)
        monkeypatch.setattr(nba, "ASK_WAIT", None)
        kick_off = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%MZ")
        self.says = event(PREMIER, detail="67'", period=2, shown="67'", date=kick_off, details=[goal("368", "5'", "D. Szoboszlai")], home=("LIV", "364", "0"))
        self.listed = [replace(self.says, state="pre", detail="", notes=())]
        monkeypatch.setattr(nba, "fetch_games", lambda team, league=None: self.leagues.append(league) or self.listed)
        monkeypatch.setattr(nba, "fetch_live", lambda team, game: self.says)
        self.mode = nba.Nba({"league": "eng.1", "team": "LIV", "live": "5", "highlights": "play", **(values or {})})
        self.mode.direct = True
        self.mode._one = self.one

    def monotonic(self):
        return self.at

    def one(self, team, game):
        self.asked.append((self.at, team, game.league.key))
        return self.says, 1.0

    def frame(self, later=0.0):
        self.at += later
        return asyncio.run(self.mode.frame())


def test_drawn_a_football_match_is_followed_minute_by_minute_and_a_goal_is_lit(tmp_path, monkeypatch):
    f = Match(monkeypatch, tmp_path)
    m = f.mode
    assert m.league is PREMIER and m.team == "LIV" and m.placeholder[0] == "Premier League"
    first = f.frame()
    assert f.leagues == [PREMIER] and isinstance(first, base.Part) and m.status == "LIVE LIV 0 – 1 EVE · 67'" and m.tick is None
    assert m.lights == nba.live_lights(f.says) and m.active
    assert f.frame(1.0) is None and f.asked == []
    f.says = replace(f.says, clock="68'", detail="68'")
    part = f.frame(nba.LIVE_QUICK)                                                              # the next minute: the clock's rows
    assert f.asked == [(f.at, "LIV", "eng.1")] and isinstance(part, base.Part) and part.page is first.page
    assert m.status.endswith("· 68'") and m.tick is None                                       # (the feed's minute: nothing runs)
    f.says = replace(f.says, home=replace(f.says.home, score="1"), notes=f.says.notes + (("home", "68'", "M. Salah", ""),))
    lit = f.frame(nba.LIVE_QUICK + 0.1)
    assert isinstance(lit, Image.Image) and m.tick == nba.FLASH_TICK and m.status == "LIVE LIV 1 – 1 EVE · 68'"
    assert lit.tobytes() == nba.render_live("LIV", f.says, "68'", (("LIV", 1),)).tobytes()
    assert lit.tobytes() != nba.render_live("LIV", replace(f.says, league=NBA), "68'", (("LIV", 1),)).tobytes()      # "GOAL", not "+1"
    assert m.lights == nba.live_lights(f.says, (("LIV", 1),), 1.0)
    f.frame(nba.FLASH)
    f.says = replace(f.says, state="post", detail="FT", clock="90'+5'", status="STATUS_FULL_TIME")
    over = f.frame(nba.LIVE_QUICK + 0.1)
    assert m.status == "FINAL LIV 1 – 1 EVE" and over.whole.tobytes() == nba.render_live("LIV", f.says, final=True).tobytes()
    assert not asyncio.run(m._highlights()) and m._noted() == ""                                # (the list of games is not back yet)
    m.act("highlights")                                                                         # football has highlights (tests/
    assert not asyncio.run(m._highlights()) and m._noted() == "" and not m._asked               # test_highlights.py): nothing to say
    wnba = nba.Nba({"league": "wnba", "team": BY_KEY["wnba"].teams[0].key})                     # the one league without them:
    wnba.act("highlights")                                                                      # the button says so
    assert not asyncio.run(wnba._highlights()) and "no highlights for the WNBA, so far" in wnba._noted() and not wnba._asked


def play(words="1st & 10 at CAR 28", has="29", kind="Rush", result=None, red=False, by="29"):
    """Where an NFL game stands between two plays, as the feed has it. `has`: the number of the team on the ball;
    `kind`, `by`, `result`: the last play, the team it is filed under, and how its drive ended, if it has."""
    out = {"down": 1, "distance": 10, "yardLine": 72, "isRedZone": red,
           "lastPlay": {"type": {"text": kind}, "team": {"id": by}, "drive": {"result": result} if result else {}}}
    if words:
        out["downDistanceText"] = words
    if has:
        out["possession"] = has
    return out


TAMPA = dict(home=("TB", "27", "0"), away=("CAR", "29", "3"), lines=((0,), (3,)))


def test_an_nfl_game_has_its_down_and_who_has_the_ball(tmp_path, monkeypatch):
    """As read on a recorded game (issue #73)."""
    def at(name="STATUS_IN_PROGRESS", period=1, state="in", league=NFL, **what):
        game = event(league, state=state, name=name, period=period, clock=600.0, shown="10:00", situation=play(**what), **TAMPA)
        return game.down, game.ball, game.red

    nothing = ("", "", False)
    assert at() == ("1st & 10 at CAR 28", "away", False)
    assert at(words="2nd & Goal at TB 7", red=True) == ("2nd & Goal at TB 7", "away", True)
    assert at(words="1st & 10 at TB 13", has="27", kind="Punt", result="PUNT") == ("1st & 10 at TB 13", "home", False)
    assert at(kind="Official Timeout", result="MISSED FG") == ("1st & 10 at CAR 28", "away", False)     # the other team's ball now
    assert at(has=None, kind="Kickoff", by="27") == ("1st & 10 at CAR 28", "home", False)     # nobody named: who caught it
    assert at(has=None, kind="Rush", by="27") == ("1st & 10 at CAR 28", "", False)            # ... of a kick-off only
    # after a score there is no down until the kick-off, whatever the feed has for one
    assert at(words="", has=None, kind="Field Goal Good", result="FG") == nothing
    assert at(words="1st & 10 at TB 20", kind="Official Timeout", result="TD", red=True) == nothing     # the break: one that never was
    assert at(words="1st & Goal at TB 3", result="TD", red=True) == nothing                    # the touchdown is known, its play not yet
    assert at(words="1st & 10 at CAR 30", has="29", kind="Official Timeout", result="INT TD") == nothing
    assert at(words="1st & 10 at TB 32", has=None, kind="Kickoff", by="27", result="TD")[:2] == ("1st & 10 at TB 32", "home")
    # the break after the first and the third quarter keeps it; the half and the end of regulation do not
    assert at(name="STATUS_END_PERIOD")[0] and at(name="STATUS_END_PERIOD", period=3)[0]
    assert at(name="STATUS_END_PERIOD", period=2) == nothing and at(name="STATUS_HALFTIME", period=2) == nothing
    assert at(name="STATUS_END_OF_REGULATION", period=4) == nothing
    assert at(state="post") == nothing and at(state="pre") == nothing
    assert at(league=NHL) == nothing                                                            # the NFL's only
    assert event(NFL, **TAMPA).down == ""                                                       # a feed that says nothing of it

    # drawn: the words between the score and the points per quarter, a ball beside the team that has it
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    def board(final=False, **what):
        game = event(NFL, name="STATUS_IN_PROGRESS", clock=600.0, shown="10:00", situation=play(**what), **TAMPA)
        return nba._board("CAR", game, (), final), game
    def differ(one, two):
        return Image.frombytes("RGB", one.size, bytes(a ^ b for a, b in zip(one.tobytes(), two.tobytes()))).getbbox()
    bare, _ = board(words="", has=None)
    page, game = board()
    assert nba._board("CAR", replace(game, clock="9:59", left=599.0)) is page                 # the clock is not on it
    changed = differ(bare, page)
    assert changed[1] >= 250 and changed[3] <= 476                                              # nothing of the table, or the heads
    words = differ(bare.crop((0, 440, 480, 476)), page.crop((0, 440, 480, 476)))
    assert words is not None and 100 < words[0] < 240 < words[2] < 380                         # in the middle
    ball = differ(bare.crop((0, 250, 480, 280)), page.crop((0, 250, 480, 280)))
    assert ball is not None and 128 < ball[0] and ball[2] < 240                                 # by CAR, on the left (away @ home)
    theirs, _ = board(has="27")
    ball = differ(bare.crop((0, 250, 480, 280)), theirs.crop((0, 250, 480, 280)))
    assert ball is not None and 352 < ball[0] and ball[2] < 480                                 # by TB
    red, _ = board(red=True)
    assert differ(page, red) is not None and differ(page.crop((0, 0, 480, 440)), red.crop((0, 0, 480, 440))) is None    # its colour only
    assert differ(nba._board("CAR", game, (), True), nba._board("CAR", replace(game, down="", ball=""), (), True)) is None   # not on a final

    # followed: a play is a new picture, and the line of the app says where the game stands
    f = Match(monkeypatch, tmp_path, {"league": "nfl", "team": "CAR"})
    kick_off = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%MZ")
    def says(**what):
        return event(NFL, detail="10:00 - 1st", name="STATUS_IN_PROGRESS", clock=600.0, shown="10:00", date=kick_off, situation=play(**what), **TAMPA)
    f.says = says()
    f.listed = [replace(f.says, state="pre", detail="", down="", ball="")]
    first = f.frame()
    assert f.mode.league is NFL and isinstance(first, base.Part) and f.mode.status == "LIVE CAR 3 – 0 TB · Q1 · 10:00 · 1st & 10 at CAR 28"
    assert f.frame(1.0) is None
    f.says = says(words="2nd & 4 at CAR 34")
    after = f.frame(nba.LIVE_QUICK)
    assert isinstance(after, base.Part) and after.page is not first.page and f.mode.status.endswith("· 2nd & 4 at CAR 34")
    f.says = says(words="", has=None, kind="Field Goal Good", result="FG")
    f.frame(nba.LIVE_QUICK + 0.1)
    assert f.mode.status == "LIVE CAR 3 – 0 TB · Q1 · 10:00"


def test_the_week_of_an_nfl_game_and_the_playoffs_in_either_shape_of_the_feed():
    """Its highlights are titled by them (issue #75). Probed 1 Dec 2026: the scoreboard has `season.type`, a team's
    list of games `seasonType.type` and a `season` without one."""
    def of(**parts):
        game = nba.parse_event({**feed(state="post", completed=True, **TAMPA), **parts}, NFL)
        return game.week, game.playoff
    assert of(week={"number": 12}, season={"year": 2026, "type": 2, "slug": "regular-season"}) == (12, False)     # the scoreboard
    assert of(week={"number": 15, "text": "Week 15"}, season={"year": 2026, "displayName": "2026"},
              seasonType={"id": "2", "type": 2, "name": "Regular Season"}) == (15, False)                         # a team's list
    assert of(week={"number": 1}, season={"year": 2025, "type": 3, "slug": "post-season"}) == (1, True)
    assert of(week={"number": 2, "text": "Divisional Round"}, season={"year": 2025}, seasonType={"type": 3}) == (2, True)
    assert of(week={"number": 1}, season={"year": 2026, "type": 1}) == (0, False)        # before the season: not the season's week 1
    assert of(season={"year": 2026, "type": 2}) == (0, False) and of(week={"number": "x"}, season={"type": 2}) == (0, False)
    assert event(NHL, season=3).playoff and not event(NHL).playoff and event(NHL).week == 0


def test_a_team_of_another_league_is_all_teams_of_the_one_picked(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    assert nba.Nba({"league": "eng.1", "team": "GS"}).team == "all" and nba.Nba({"team": "GS"}).team == "GS"
    assert nba.Nba({"league": "no such league", "team": "GS"}).league is NBA
    assert nba.Nba({"league": "uefa.europa", "team": "CEL.256"}).team == "CEL.256"
    settings = {s.key: s for s in nba.Nba.settings}
    assert settings["league"].resets == ("team",) and [value for value, _ in settings["league"].choices][:4] == ["nba", "wnba", "nfl", "nhl"]
    assert settings["team"].choices == nba.team_choices(NBA) and settings["team"].choices[0] == ("all", "All teams")
    premier = settings["team"].options({"league": "eng.1", "team": "all"})
    assert ("LIV", "Liverpool") in premier and len(premier) == 21 and settings["team"].options({}) == nba.team_choices(NBA)
    m = nba.Nba({"league": "nfl", "team": "TB"})                                                # a game lasts as long as its sport's
    now = datetime.now().astimezone()
    played = event(NFL, state="post", detail="Final", home=("TB", "27", "21"), away=("DET", "8", "31"),
                   date=(now - timedelta(hours=4.2)).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"))
    m._games = ([played], [], None)
    assert m.claiming(now) and not m.claiming(now + timedelta(hours=1))
    basketball = nba.Nba({"team": "GS"})
    basketball._games = ([replace(played, league=NBA)], [], None)
    assert not basketball.claiming(now)


def test_the_pet_cheers_for_the_team_of_whichever_league_and_a_level_match_leaves_it_cold():
    built = pet.Tamagotchi.build(lambda mode_id: {"nba": {"league": "eng.1", "team": "LIV"}}.get(mode_id, {}))
    assert built.team == "LIV" and built.league is PREMIER
    assert pet.Tamagotchi.build(lambda mode_id: {"nba": {"league": "eng.1", "team": "GS"}}.get(mode_id, {})).team == "all"
    assert pet.Tamagotchi.build(lambda mode_id: {"nba": {"team": "GS"}}.get(mode_id, {})).league is leagues.NBA
    now = datetime(2026, 11, 29, 19, tzinfo=timezone.utc)
    level = event(PREMIER, state="post", detail="FT", home=("LIV", "364", "1"), away=("EVE", "368", "1"))
    assert pet.team_result("LIV", [level], now) is None
    won = replace(level, home=replace(level.home, score="2", winner=True))
    assert pet.team_result("LIV", [won], now).won and not pet.team_result("EVE", [won], now).won
    celtic = event(EUROPA, state="post", detail="FT", home=("CEL", "256", "2"), away=("CEL", "85", "1"))
    assert pet.team_result("CEL.256", [celtic], now).won and not pet.team_result("CEL", [celtic], now).won
