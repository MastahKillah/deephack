"""The Sports mode with a second team picked beside the first (issue #74): one list for both, either one's
game on the screen, and the other's score in a line under it when both play at once."""
import asyncio
from dataclasses import replace
from datetime import datetime, timedelta

from PIL import Image

from deephack.modes import base, nba
from deephack.modes.leagues import BY_KEY, NBA

NFL, PREMIER, CHAMPIONS = BY_KEY["nfl"], BY_KEY["eng.1"], BY_KEY["uefa.champions"]


def game(away, home, hours, state="pre", league=NBA, score=(None, None), number="", **more):
    """A game that begins in `hours` hours (began, when that is less than nothing)."""
    when = (datetime.now().astimezone() + timedelta(hours=hours)).replace(microsecond=0)
    plain = nba.Game(when, state, {"post": "Final"}.get(state, ""), 0, nba.Side(away, score[0], False, None, color="1d428a"),
                     nba.Side(home, score[1], False, None, color="c8102e"), id=number, league=league)
    return replace(plain, **more)


def warriors(state="in", away="83", home="78", hours=-1.0):
    """Memphis at Golden State, as the feed has it in the third quarter."""
    if state == "pre":
        return game("MEM", "GS", hours, number="401")
    if state == "post":
        return game("MEM", "GS", hours, "post", score=(away, home), number="401", period=4)
    return game("MEM", "GS", hours, "in", score=(away, home), number="401", period=3, clock="7:32", left=452.0, detail="7:32 - 3rd")


def liverpool(state="in", home="1", away="0", hours=-0.5, minute="67'"):
    """Liverpool v Everton, as the feed has it in the second half."""
    if state == "pre":
        return game("EVE", "LIV", hours, league=PREMIER, number="700")
    if state == "post":
        return replace(game("EVE", "LIV", hours, "post", PREMIER, (away, home), "700", period=2), detail="FT")
    return game("EVE", "LIV", hours, "in", PREMIER, (away, home), "700", period=2, clock=minute, detail=minute)


def test_a_second_team_is_two_settings_and_what_was_picked_stays(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    alone = nba.Nba({"team": "GS"})
    assert alone.second is None and alone.follows == ((NBA, "GS"),)                 # as it always was
    two = nba.Nba({"team": "GS", "league2": "eng.1", "team2": "LIV"})
    assert two.second == (PREMIER, "LIV") and two.follows == ((NBA, "GS"), (PREMIER, "LIV")) and two.team == "GS" and two.league is NBA
    assert nba.Nba({"league": "eng.1", "team": "LIV", "league2": "nba", "team2": "GS"}).follows == ((PREMIER, "LIV"), (NBA, "GS"))
    for values in ({"team": "all", "league2": "eng.1", "team2": "LIV"},             # a whole league has no second team
                   {"team": "GS", "league2": "eng.1"},                               # its league alone
                   {"team": "GS", "league2": "eng.1", "team2": "BOS"},               # a team of another league
                   {"team": "GS", "league2": "no such league", "team2": "LIV"},
                   {"team": "GS", "league2": "nba", "team2": "GS"}):                 # the first one again
        assert nba.Nba(values).second is None and len(nba.Nba(values).follows) == 1
    assert nba.Nba({"team": "GS", "league2": "nba", "team2": "BOS"}).second == (NBA, "BOS")      # two of one league
    both = next(team for team in PREMIER.teams if any(other.id == team.id for other in CHAMPIONS.teams))
    europe = next(team for team in CHAMPIONS.teams if team.id == both.id)           # a club under two of its competitions
    assert nba.Nba({"league": "eng.1", "team": both.key, "league2": "uefa.champions", "team2": europe.key}).second is None     # is one club
    settings = {s.key: s for s in nba.Nba.settings}
    assert [s.key for s in nba.Nba.settings][:4] == ["league", "team", "league2", "team2"]
    assert settings["league2"].default == "" and settings["league2"].resets == ("team2",)
    assert settings["league2"].choices[0] == ("", "No second team") and ("eng.1", "Premier League") in settings["league2"].choices
    assert settings["team2"].default == "" and settings["team2"].options({}) == settings["team2"].choices == nba.second_choices(None)
    clubs = settings["team2"].options({"league2": "eng.1"})
    assert clubs[0][0] == "" and ("LIV", "Liverpool") in clubs and len(clubs) == 21 and "all" not in dict(clubs)


def test_each_teams_last_game_and_its_next_are_on_the_one_list():
    often = [game("GS", "POR", -98, "post"), game("LAC", "GS", -50, "post"), game("UTAH", "GS", 22), game("GS", "NO", 70)]
    seldom = [game("EVE", "LIV", -150, "post", PREMIER), game("BRU", "LIV", -320, "post", PREMIER),
              game("SUN", "LIV", 100, league=PREMIER), game("LIV", "CHE", 270, league=PREMIER)]
    one, other = nba.pick(often), nba.pick(seldom)
    past, upcoming = nba.pick_of([one, other])
    assert [nba.versus(g) for g in past] == ["LIV v EVE", "LAC @ GS"]               # by time, the older first
    assert [nba.versus(g) for g in upcoming] == ["UTAH @ GS", "LIV v SUN"]          # and not the Warriors' two
    assert nba.pick_of([other, one]) == (past, upcoming) and nba.pick_of([one]) == one
    assert nba.pick_of([one, ([], [])]) == one                                       # a team out of season: the other's two
    assert nba.pick_of([one, (other[0], [])])[1] == one[1] and nba.pick_of([([], []), ([], [])]) == ([], [])
    derby = game("EVE", "LIV", 30, league=PREMIER, number="700")                    # the two teams play each other: once,
    theirs = [derby, game("EVE", "ARS", 200, league=PREMIER, number="701")]         # and the next of either after it
    ours = [replace(derby, league=CHAMPIONS), game("SUN", "LIV", 100, league=PREMIER, number="702")]
    assert [g.id for g in nba.pick_of([([], ours), ([], theirs)])[1]] == ["700", "702"]
    assert nba.same_game(derby) == nba.same_game(ours[0]) != nba.same_game(theirs[1])
    assert nba.same_game(game("MEM", "GS", 3)) != nba.same_game(game("MEM", "GS", 27))      # no number: by its teams and time


def test_the_list_names_both_teams_and_each_game_its_league(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    past, upcoming = [warriors("post", hours=-30)], [liverpool("pre", hours=20)]
    plain = nba.render_games("GS", past, upcoming)
    page = nba.render_games("GS", past, upcoming, NBA, (PREMIER, "LIV"))
    assert page.size == (480, 640) and page.tobytes() != plain.tobytes()
    changed = Image.frombytes("RGB", page.size, bytes(a ^ b for a, b in zip(page.tobytes(), plain.tobytes()))).getbbox()
    assert changed[1] < 20 and changed[3] > 360                                      # the heading, and down to the last card's mark
    marks = page.crop((180, 100, 300, 118)).tobytes() != plain.crop((180, 100, 300, 118)).tobytes()
    assert marks and page.crop((0, 130, 480, 200)).tobytes() == plain.crop((0, 130, 480, 200)).tobytes()      # "NBA" over the score
    assert nba.render_games("GS", past, upcoming, NBA, (PREMIER, "nobody")).tobytes() == plain.tobytes()
    assert nba.render_games("all", past, upcoming, NBA, (PREMIER, "LIV")).tobytes() == nba.render_games("all", past, upcoming).tobytes()


def test_another_game_is_a_line_under_the_scoreboard_and_the_rest_moves_together(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    on, other = warriors(), liverpool()
    assert nba.beside_line(other) == ("LIVE", "LIV 1 – 0 EVE", "67'") and nba.beside_line(on) == ("LIVE", "MEM 83 – 78 GS", "Q3")
    assert nba.beside_line(liverpool("post")) == ("FINAL", "LIV 1 – 0 EVE", "")
    assert nba.beside_line(replace(on, detail="Halftime", period=2)) == ("LIVE", "MEM 83 – 78 GS", "Halftime")
    line = nba.beside_line(other)
    plain, page = nba._board("GS", on), nba._board("GS", on, beside=line)
    assert nba._board("GS", on, beside=line) is page and page is not plain          # kept, as the scoreboard is
    assert nba._board("GS", replace(on, left=440.0), beside=line) is page           # (a clock that runs is not on it)
    assert page.crop((0, 0, 480, 478)).tobytes() == plain.crop((0, 0, 480, 478)).tobytes()      # the score stays where it was
    assert page.crop((0, nba.BESIDE_TOP, 480, 640)).tobytes() != plain.crop((0, nba.BESIDE_TOP, 480, 640)).tobytes()
    assert nba._board("GS", on, beside=nba.beside_line(liverpool(home="2"))) is not page
    part = nba.draw_clock(page, "Q3 · 7:30")
    assert part.fits and part.whole.tobytes() == nba.render_live("GS", on, "Q3 · 7:30", beside=line).tobytes()
    football = nba.render_live("LIV", replace(other, notes=(("home", "5'", "M. Salah", ""),)), beside=nba.beside_line(on))
    assert football.size == (480, 640) and football.tobytes() != nba.render_live("LIV", replace(other, notes=(("home", "5'", "M. Salah", ""),))).tobytes()


class Two:
    """The mode with the Warriors and Liverpool picked, a clock of its own and a feed that says what it is
    told to: `lists` is each team's list of games, `says` each team's game as it stands."""

    def __init__(self, monkeypatch, tmp_path, direct=True, values=None):
        self.at, self.asked, self.listed = 100.0, [], []
        monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
        monkeypatch.setattr(nba, "time", self)
        monkeypatch.setattr(nba, "ASK_WAIT", None)                # every answer is waited for: a frame here has its own loop
        self.lists = {"GS": [warriors("post", hours=-50), warriors("pre", hours=30)],
                      "LIV": [liverpool("post", hours=-100), liverpool("pre", hours=80)]}
        self.says = {"GS": None, "LIV": None}
        monkeypatch.setattr(nba, "fetch_games", lambda team, league=NBA: self.listed.append((team, league.key)) or list(self.lists[team]))
        monkeypatch.setattr(nba, "fetch_live", lambda team, game: self.says[team])
        self.mode = nba.Nba({"team": "GS", "league2": "eng.1", "team2": "LIV", "live": "5", **(values or {})})
        self.mode.direct = direct
        self.mode._one = self.one

    def monotonic(self):
        return self.at

    def one(self, team, game):
        self.asked.append((round(self.at, 1), team))
        return self.says[team], 1.0

    def frame(self, later=0.0):
        self.at += later
        return asyncio.run(self.mode.frame())


def test_both_teams_games_are_asked_for_and_either_ones_takes_the_screen(tmp_path, monkeypatch):
    w = Two(monkeypatch, tmp_path, direct=False)
    m = w.mode
    listed = w.frame()
    assert w.listed == [("GS", "nba"), ("LIV", "eng.1")] and m.status.startswith("Next: MEM @ GS, ") and not m.claiming()
    past, upcoming = nba.pick_of([nba.pick(w.lists["GS"]), nba.pick(w.lists["LIV"])])
    assert listed.tobytes() == nba.render_games("GS", past, upcoming, NBA, (PREMIER, "LIV")).tobytes()
    w.lists["LIV"][1] = liverpool("pre", hours=-0.5)              # the second team's match is on
    w.says["LIV"] = liverpool()
    m._next = 0
    on = w.frame()
    assert m.status == "LIVE LIV 1 – 0 EVE · 67'" and m.claiming() and m.active
    assert on.tobytes() == nba.render_live("LIV", w.says["LIV"]).tobytes()          # in Liverpool's colour, and alone
    m._next = 0
    assert w.frame() is None                                                         # the same score: no new write
    w.lists["GS"][1] = warriors("pre", hours=-0.2)                # and then the first team's game as well
    w.says["GS"] = warriors(hours=-0.2)
    m._next = 0
    both = w.frame()
    assert m.status == "LIVE LIV 1 – 0 EVE · 67' · also MEM 83 – 78 GS"             # the one that was on first keeps the screen
    assert both.tobytes() == nba.render_live("LIV", w.says["LIV"], beside=("LIVE", "MEM 83 – 78 GS", "Q3")).tobytes()
    w.says["GS"] = warriors(home="81", hours=-0.2)
    m._next = 0
    assert w.frame() is not None and m.status.endswith("also MEM 83 – 81 GS")       # the other's score is news too
    fresh = Two(monkeypatch, tmp_path, direct=False)              # both on when the mode starts: the one that began first
    fresh.lists = w.lists
    fresh.says = {"GS": warriors(hours=-0.2), "LIV": liverpool()}
    assert fresh.frame().tobytes() == nba.render_live("LIV", fresh.says["LIV"], beside=("LIVE", "MEM 83 – 78 GS", "Q3")).tobytes()
    fresh.says["LIV"] = liverpool("post")                         # it is over: the other has the screen to itself
    fresh.lists["LIV"][1] = liverpool("post")
    fresh.mode._next = 0
    assert fresh.frame().tobytes() == nba.render_live("GS", fresh.says["GS"]).tobytes() and fresh.mode.status.startswith("LIVE MEM 83")


def test_drawn_the_other_teams_game_is_looked_at_every_half_minute_from_its_start(tmp_path, monkeypatch):
    w = Two(monkeypatch, tmp_path)
    m = w.mode
    w.lists["GS"][1] = warriors("pre")
    w.lists["LIV"][1] = kick_off = liverpool("pre", hours=-0.01)  # it should have begun this minute, and the feed does
    w.says = {"GS": warriors(), "LIV": kick_off}                  # not say so yet
    first = w.frame()
    assert isinstance(first, base.Part) and m.status == "LIVE MEM 83 – 78 GS · Q3 · 7:32" and m._watch_team == "GS"
    assert first.whole.tobytes() == nba.render_live("GS", w.says["GS"], "Q3 · 7:32").tobytes()      # no line: nothing to say
    assert w.frame(nba.LIVE_QUICK + 0.1) is None and [team for _, team in w.asked] == ["GS"]
    w.says["LIV"] = liverpool(minute="1'")
    lined = w.frame(nba.BESIDE_ASK - nba.LIVE_QUICK)              # half a minute after the first picture
    assert sorted(team for _, team in w.asked) == ["GS", "GS", "LIV"] and m.status == "LIVE MEM 83 – 78 GS · Q3 · 7:32 · also LIV 1 – 0 EVE"
    line = ("LIVE", "LIV 1 – 0 EVE", "1'")
    assert isinstance(lined, base.Part) and lined.page is not first.page
    assert lined.whole.tobytes() == nba.render_live("GS", w.says["GS"], "Q3 · 7:32", beside=line).tobytes()
    asked = len(w.asked)
    w.frame(nba.BESIDE_ASK - 1)
    assert [team for _, team in w.asked[asked:]].count("LIV") == 0                   # not as often as the game above it
    w.says["LIV"] = liverpool(home="2", minute="2'")
    goal = w.frame(1.1)
    assert [team for _, team in w.asked[asked:]].count("LIV") == 1 and m.status.endswith("· also LIV 2 – 0 EVE")
    assert goal.whole.tobytes() == nba.render_live("GS", w.says["GS"], "Q3 · 7:32", beside=("LIVE", "LIV 2 – 0 EVE", "2'")).tobytes()
    w.says["LIV"] = OSError("no net")                             # its line stays while it cannot be asked for

    def one(team, game):
        if isinstance(w.says[team], Exception):
            raise w.says[team]
        return w.says[team], 1.0
    m._one = one
    assert w.frame(nba.BESIDE_ASK + 0.1) is None and m.status.endswith("· also LIV 2 – 0 EVE") and "unreachable" not in m.status
    w.says["LIV"] = liverpool("post", home="2")
    over = w.frame(nba.BESIDE_ASK + 0.1)
    assert m.status.endswith("· also LIV 2 – 0 EVE") and m._watch_team == "GS"       # its final score, for ten minutes
    assert over.whole.tobytes() == nba.render_live("GS", w.says["GS"], "Q3 · 7:32", beside=("FINAL", "LIV 2 – 0 EVE", "")).tobytes()
    gone = w.frame(nba.FINAL_SECONDS + 0.1)
    assert m.status == "LIVE MEM 83 – 78 GS · Q3 · 7:32" and gone.whole.tobytes() == first.whole.tobytes()


def test_drawn_when_the_first_game_ends_the_other_has_the_screen_after_a_minute(tmp_path, monkeypatch):
    w = Two(monkeypatch, tmp_path)
    m = w.mode
    w.lists["GS"][1], w.lists["LIV"][1] = warriors("pre"), liverpool("pre")
    w.says = {"GS": warriors(), "LIV": liverpool()}               # both are on, and the Warriors began first
    first = w.frame()
    line = ("LIVE", "LIV 1 – 0 EVE", "67'")
    assert m._watch_team == "GS" and m.status == "LIVE MEM 83 – 78 GS · Q3 · 7:32 · also LIV 1 – 0 EVE"
    assert first.whole.tobytes() == nba.render_live("GS", w.says["GS"], "Q3 · 7:32", beside=line).tobytes()
    w.says["GS"] = final = warriors("post")
    over = w.frame(nba.LIVE_QUICK + 0.1)
    assert m.status == "FINAL MEM 83 – 78 GS · also LIV 1 – 0 EVE"
    assert over.whole.tobytes() == nba.render_live("GS", final, final=True, beside=line).tobytes()
    w.lists["GS"][1] = final
    assert w.frame(nba.FINAL_BESIDE - 1) is None and m._watch is not None           # the final score has its minute
    assert w.frame(1.1) is None and m._watch is None
    w.asked.clear()
    after = w.frame(0.5)
    assert m._watch_team == "LIV" and m.status == "LIVE LIV 1 – 0 EVE · 67'" and m.active
    assert isinstance(after, base.Part) and after.whole.tobytes() == nba.render_live("LIV", w.says["LIV"], "67'").tobytes()
    w.frame(nba.LIVE_QUICK + 0.1)
    assert [team for _, team in w.asked] == ["LIV"]               # followed as the first was, every five to ten seconds
    alone = Two(monkeypatch, tmp_path)                            # with no other game on, the final stays its ten minutes
    alone.lists["GS"][1] = warriors("pre")
    alone.says["GS"] = warriors()
    alone.frame()
    alone.says["GS"] = warriors("post")
    alone.frame(nba.LIVE_QUICK + 0.1)
    assert alone.frame(nba.FINAL_SECONDS - 1) is None and alone.mode._watch is not None and alone.mode.status == "FINAL MEM 83 – 78 GS"


def test_auto_gives_the_screen_for_either_teams_game(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    now = datetime.now().astimezone()
    two = nba.Nba({"team": "GS", "league2": "nfl", "team2": "KC"})
    assert not two.claiming(now)                                                     # nothing fetched yet
    two._games = ([], [game("KC", "LAR", 0.5, league=NFL), game("MEM", "GS", 30)], None)
    assert two.claiming(now) and not two.claiming(now - timedelta(hours=1))          # the second team's kick-off within the hour
    played = [game("KC", "BUF", -4.2, "post", NFL), game("LAC", "GS", -3.6, "post")]     # football lasts longer than basketball:
    two._games = (played, [game("UTAH", "GS", 40)], None)                            # the older game is the one not long over
    assert two.claiming(now) and not two.claiming(now + timedelta(hours=1))
    one = nba.Nba({"team": "GS"})
    one._games = ([played[1]], [game("UTAH", "GS", 40)], None)
    assert not one.claiming(now)
