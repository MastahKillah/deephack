import asyncio
import threading
import urllib.error
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from PIL import Image

from deephack import light
from deephack.modes import base, nba


def scoreboard_event(date, state, away=("NY", "111", True), home=("TOR", "102", False), detail="Final", period=4):
    def side(which, t):
        return {"homeAway": which, "score": t[1], "winner": t[2],
                "team": {"abbreviation": t[0], "logo": f"https://a.espncdn.com/i/teamlogos/nba/500/scoreboard/{t[0].lower()}.png"}}
    return {"date": date, "status": {"period": period, "type": {"state": state, "shortDetail": detail}},
            "competitions": [{"competitors": [side("home", home), side("away", away)]}]}


def test_parse_scoreboard_event():
    g = nba.parse_event(scoreboard_event("2026-11-18T00:30Z", "post"))
    assert (g.away.abbr, g.away.score, g.away.winner) == ("NY", "111", True)
    assert (g.home.abbr, g.home.score, g.home.winner) == ("TOR", "102", False)
    assert g.state == "post" and g.detail == "Final"
    assert g.when == datetime(2026, 11, 18, 0, 30, tzinfo=timezone.utc)      # same instant, local zone
    assert g.home.logo.endswith("tor.png")


def test_parse_team_schedule_event():
    # the schedule endpoint nests the status in the competition, scores are objects and logos a list
    event = {"date": "2026-11-19T03:00Z", "competitions": [{
        "status": {"period": 0, "type": {"state": "pre", "shortDetail": "11/18 - 10:00 PM EST"}},
        "competitors": [
            {"homeAway": "home", "score": None, "team": {"abbreviation": "LAL", "logos": [{"href": "https://a.espncdn.com/x/lal.png"}]}},
            {"homeAway": "away", "score": {"value": 0.0, "displayValue": "0"}, "team": {"abbreviation": "UTAH", "logos": []}},
        ]}]}
    g = nba.parse_event(event)
    assert g.state == "pre" and g.home.abbr == "LAL" and g.home.score is None and g.away.score == "0"
    assert g.home.logo == "https://a.espncdn.com/x/lal.png" and g.away.logo is None


def test_parse_rejects_malformed():
    assert nba.parse_event({}) is None
    assert nba.parse_event({"date": "nonsense", "status": {"type": {"state": "pre"}}, "competitions": [{"competitors": []}]}) is None


def test_pick_two_recent_and_two_next():
    base = datetime(2026, 11, 18, 12, tzinfo=timezone.utc)
    def game(days, state):
        return nba.parse_event(scoreboard_event((base + timedelta(days=days)).strftime("%Y-%m-%dT%H:%MZ"), state))
    games = [game(3, "pre"), game(-1, "post"), game(-3, "post"), game(0, "in"), game(-2, "post"), game(1, "pre")]
    past, upcoming = nba.pick(games)
    assert [(g.when - base).days for g in past] == [-2, -1]
    assert [g.state for g in upcoming] == ["in", "pre"] and (upcoming[1].when - base).days == 1


def test_logo_refuses_foreign_hosts(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    for url in ("http://a.espncdn.com/x.png", "https://example.com/x.png", "https://espncdn.com.evil.test/x.png", None):
        assert nba.logo(nba.Side("ZZZ", None, False, url), 66) is None


def test_render_with_no_games(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    assert nba.render_games("all", [], []).size == (480, 640)


def live_event(state="in", detail="7:32 - 3rd", period=3, clock="7:32", date="2026-11-20T01:00Z"):
    def side(which, abbr, lines, color):
        return {"homeAway": which, "score": str(sum(lines)), "records": [{"name": "overall", "summary": "8-7"}],
                "linescores": [{"value": float(v)} for v in lines], "team": {"abbreviation": abbr, "color": color}}
    return {"date": date, "status": {"period": period, "displayClock": clock, "type": {"state": state, "shortDetail": detail}},
            "competitions": [{"competitors": [side("home", "GS", [25, 33, 20], "fdb927"), side("away", "MEM", [30, 41, 12], None)]}]}


def test_a_game_that_is_on_has_a_score_and_points_per_period_that_say_the_same():
    """The feed changes the two some seconds apart, either of them first: the higher is the newer."""
    def said(score, lines, state="in", period=3):
        event = live_event(state=state, period=period)
        home = event["competitions"][0]["competitors"][0]
        home["score"], home["linescores"] = score, [{"value": float(v)} for v in lines]
        side = nba.parse_event(event).home
        return side.score, side.lines
    assert said("78", [25, 33, 20]) == ("78", (25, 33, 20))
    assert said("80", [25, 33, 20]) == ("80", (25, 33, 22))               # the score first: the period that is on has them
    assert said("78", [25, 33, 23]) == ("81", (25, 33, 23))               # the table first
    assert said("60", [25, 33], period=3) == ("60", (25, 33, 2))          # a period that has no line yet
    assert said("61", [25, 33], period=4) == ("61", (25, 33, 0, 3))
    assert said("2", [], period=1) == ("2", ())                           # no table at all: as it is
    assert said(None, [25, 33, 20]) == (None, (25, 33, 20))
    assert said("80", [25, 33, 20], state="post") == ("80", (25, 33, 20))  # a game that is over is left as the feed has it
    away = nba.parse_event(live_event()).away
    assert (away.score, away.lines) == ("83", (30, 41, 12))


def test_parse_live_details():
    g = nba.parse_event(live_event())
    assert g.clock == "7:32" and g.period == 3
    assert g.home.lines == (25, 33, 20) and g.home.record == "8-7" and g.home.color == "fdb927"
    assert g.away.score == "83" and g.away.color is None


def test_live_label():
    assert nba.live_label(nba.parse_event(live_event())) == "Q3 · 7:32"
    assert nba.live_label(nba.parse_event(live_event(detail="Halftime", period=2, clock="0.0"))) == "Halftime"
    assert nba.live_label(nba.parse_event(live_event(detail="End of 3rd", clock="0.0"))) == "End of 3rd"
    assert nba.live_label(nba.parse_event(live_event(detail="1:02 - OT", period=5, clock="1:02"))) == "OT · 1:02"
    assert nba.period_name(6) == "2OT"


def test_live_candidate_includes_games_that_should_have_started():
    now = datetime(2026, 11, 20, 2, 0, tzinfo=timezone.utc)
    started_late = nba.parse_event(scoreboard_event("2026-11-20T01:00Z", "pre"))
    later = nba.parse_event(scoreboard_event("2026-11-21T01:00Z", "pre"))
    assert nba.live_candidate([started_late, later], now) is started_late
    assert nba.live_candidate([later], now) is None
    live = nba.parse_event(scoreboard_event("2026-11-21T01:00Z", "in"))
    assert nba.live_candidate([live], now) is live


def test_render_live(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    for event in (live_event(), live_event(detail="1:02 - 2OT", period=6, clock="1:02")):
        assert nba.render_live("GS", nba.parse_event(event)).size == (480, 640)


def test_mode_switches_to_the_scoreboard_while_the_team_plays(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    tip = datetime.now(timezone.utc) - timedelta(hours=1)
    schedule = [nba.parse_event(scoreboard_event(tip.strftime("%Y-%m-%dT%H:%MZ"), "pre", home=("GS", None, False), away=("MEM", None, False)))]
    feed = {"live": nba.parse_event(live_event(date=tip.strftime("%Y-%m-%dT%H:%MZ")))}
    monkeypatch.setattr(nba, "fetch_games", lambda team, league=None: schedule)
    monkeypatch.setattr(nba, "fetch_live", lambda team, game: feed["live"])

    m = nba.Nba({"team": "GS", "live": "5"})
    assert asyncio.run(m.frame()) is not None and m.status.startswith("LIVE MEM 83")
    assert m._next - __import__("time").monotonic() <= 5 * 60 + 1
    m._next = 0
    assert asyncio.run(m.frame()) is None                     # same score: no new write
    feed["live"] = nba.parse_event(live_event(state="post", detail="Final"))
    m._next = 0
    assert asyncio.run(m.frame()) is not None and not m.status.startswith("LIVE")

    off = nba.Nba({"team": "GS", "live": "off"})
    assert asyncio.run(off.frame()) is not None and not off.status.startswith("LIVE")


def test_the_lights_are_the_two_teams_colours_while_a_game_is_on():
    """Issue #57. The away team's score stands on the left and the home team's on the right."""
    from deephack import light

    game = nba.parse_event(live_event())                                  # MEM 83 at GS 78; GS is fdb927, MEM has none
    lights = nba.live_lights(game)
    assert len(lights) == 14 and len(set(lights[:7])) == 1 and len(set(lights[7:])) == 1
    assert lights[0] == light.led((255, 255, 255), 0.8)                   # no colour: white, and ahead: bright
    assert lights[7] == light.led((0xFD, 0xB9, 0x27), 0.3)                # the home team's gold, behind: dim
    black = nba.Game(game.when, "in", "", 1, nba.Side("BKN", "10", False, None, color="000000"),
                     nba.Side("GS", "10", False, None, color="fdb927"))
    level = nba.live_lights(black)
    assert level[0] == light.led((255, 255, 255), 0.8) and level[7] == light.led((0xFD, 0xB9, 0x27), 0.8)     # a tie: both bright


# ---------------------------------------------------------------- a game that is followed (issue #26)
def playing(left=452.0, away=83, home=78, period=3, detail=None, state="in"):
    """MEM at GS as the feed has it with `left` seconds on the game clock."""
    game = nba.parse_event({**live_event(state=state), "id": "401"})
    shown = nba.clock_text(left)
    return replace(game, left=left, clock=shown, period=period, detail=detail or f"{shown} - {period}",
                   away=replace(game.away, score=str(away)), home=replace(game.home, score=str(home)))


def test_the_feed_says_the_clock_in_seconds_and_the_games_number():
    event = live_event()
    event["id"], event["status"]["clock"] = "401810", 452.0
    g = nba.parse_event(event)
    assert g.left == 452.0 and g.id == "401810"
    plain = nba.parse_event(live_event())
    assert plain.left is None and plain.id == ""


def test_a_clock_is_written_as_a_scoreboard_writes_it():
    assert [nba.clock_text(s) for s in (720, 452, 451.2, 60, 59.96, 45.3, 0.4, 0)] == ["12:00", "7:32", "7:32", "1:00", "59.9", "45.3", "0.4", "0.0"]
    game = playing()
    assert nba.live_label(game, 449.5) == "Q3 · 7:30" and nba.live_label(game, 0) == "Q3" and nba.live_label(game) == "Q3 · 7:32"
    assert nba.live_label(playing(0.0, detail="Halftime", period=2), 30.0) == "Halftime"


def test_how_long_an_answer_is_good_for_is_read_from_its_header():
    assert nba._max_age("max-age=7") == 7 and nba._max_age("public, max-age=10, must-revalidate") == 10
    assert nba._max_age(None) is None and nba._max_age("no-cache") is None and nba._max_age("max-age=soon") is None


def test_a_game_is_asked_for_at_its_own_address_and_at_the_scoreboard_when_that_fails(monkeypatch):
    game, asked = playing(), []
    event = {**live_event(), "id": "401"}

    def get(url):
        asked.append(url)
        return event, 1.0
    monkeypatch.setattr(nba, "_get", get)
    monkeypatch.setattr(nba, "fetch_live", lambda team, game: "the scoreboard's")
    got, good = nba.fetch_one("GS", game)
    assert asked == [nba.API + "scoreboard/401"] and got.home.abbr == "GS" and good == 1.0
    assert nba.fetch_one("BOS", game) == ("the scoreboard's", None)                 # another game came back
    assert nba.fetch_one("GS", replace(game, id="")) == ("the scoreboard's", None) and len(asked) == 2     # no number: not asked

    def gone(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
    monkeypatch.setattr(nba, "_get", gone)
    assert nba.fetch_one("GS", game) == ("the scoreboard's", None)


def test_the_pace_of_asking_is_the_feeds_own_within_limits():
    game = playing()
    assert nba.ask_pace(game, None) == nba.LIVE_ASK                                  # the scoreboard: made anew every ten seconds
    assert nba.ask_pace(game, 1.0) == nba.LIVE_QUICK and nba.ask_pace(game, 7.0) == 7.5 and nba.ask_pace(game, 60.0) == nba.LIVE_ASK
    assert nba.ask_pace(playing(0.0, detail="Halftime", period=2), 1.0) == nba.HALF_ASK


def test_a_game_that_should_have_begun_is_asked_for_often_for_an_hour():
    now = datetime(2026, 11, 20, 2, 0, tzinfo=timezone.utc)
    late = nba.parse_event(scoreboard_event("2026-11-20T01:30Z", "pre"))
    put_off = nba.parse_event(scoreboard_event("2026-11-19T01:00Z", "pre"))
    on = nba.parse_event(scoreboard_event("2026-11-19T01:00Z", "in"))
    assert nba.due([late], now) and not nba.due([put_off], now) and nba.due([on], now) and not nba.due([], now)


def test_who_scored_between_two_looks():
    assert nba.scored(playing(away=83, home=78), playing(away=83, home=81)) == (("GS", 3),)
    assert nba.scored(playing(away=83, home=78), playing(away=85, home=79)) == (("MEM", 2), ("GS", 1))
    assert nba.scored(playing(away=83, home=78), playing(away=82, home=78)) == ()   # a basket taken back: no party
    assert nba.glow(0) == 1 and nba.glow(nba.FLASH_HOLD) == 1 and 0 < nba.glow(nba.FLASH - 0.5) < 0.2 and nba.glow(nba.FLASH) == 0


def test_a_basket_is_on_the_lights_of_its_teams_side():
    game = playing(away=83, home=81)                                                 # MEM (no colour: white) ahead of GS (gold)
    plain = nba.live_lights(game)
    assert nba.live_lights(game, (("GS", 3),), 0.0) == plain
    lit = nba.live_lights(game, (("GS", 3),), 1.0)
    assert lit[7] == light.led((0xFD, 0xB9, 0x27), 1.0) and lit[0] == light.led((255, 255, 255), 0.05)
    half = nba.live_lights(game, (("GS", 3),), 0.5)
    assert plain[7][0] < half[7][0] < lit[7][0] and lit[0][0] < half[0][0] < plain[0][0]


def test_the_scoreboard_is_kept_and_only_the_clocks_rows_are_new(tmp_path, monkeypatch):
    monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
    game = playing()
    page = nba._board("GS", game)
    assert nba._board("GS", game) is page and page.size == (480, 640)
    assert nba._board("GS", playing(440.0)) is page and nba._board("GS", playing(home=80)) is not page      # the clock is not on it
    part = nba.draw_clock(page, "Q3 · 7:30")
    assert isinstance(part, base.Part) and part.page is page and part.at == (0, nba.HEAD_TOP) and part.fits
    assert part.whole.tobytes() == nba.render_live("GS", game, "Q3 · 7:30").tobytes()
    assert nba.draw_clock(page, "Q3 · 7:29").picture.tobytes() != part.picture.tobytes()
    assert nba.render_live("GS", game).tobytes() == nba.render_live("GS", game, "Q3 · 7:32").tobytes()        # the feed's own clock
    lit = nba._board("GS", game, (("GS", 3),))
    changed = Image.frombytes("RGB", page.size, bytes(a ^ b for a, b in zip(page.tobytes(), lit.tobytes()))).getbbox()
    assert changed[0] >= 180 and changed[1] >= 250 and changed[3] <= 520                # the home team's score, on the right
    over = nba.render_live("GS", playing(0.0, state="post", detail="Final", period=4), final=True)
    assert over.getpixel((40, 41)) == nba.OVER and nba.render_live("GS", game).getpixel((40, 41)) == nba.LIVE


class Follow:
    """The mode on a cooler that is drawn on, with a clock of its own and a feed that says what it is told to."""

    def __init__(self, monkeypatch, tmp_path, direct=True):
        self.at, self.asked, self.says, self.good = 100.0, [], playing(), 1.0
        monkeypatch.setattr(nba, "config_dir", lambda: tmp_path)
        monkeypatch.setattr(nba, "time", self)
        monkeypatch.setattr(nba, "ASK_WAIT", None)                # every answer is waited for: a frame here has its own loop
        tip = datetime.now(timezone.utc) - timedelta(hours=1)
        self.schedule = [nba.parse_event(scoreboard_event(tip.strftime("%Y-%m-%dT%H:%MZ"), "pre", home=("GS", None, False), away=("MEM", None, False)))]
        monkeypatch.setattr(nba, "fetch_games", lambda team, league=None: self.schedule)
        monkeypatch.setattr(nba, "fetch_live", lambda team, game: self.says)
        self.mode = nba.Nba({"team": "GS", "live": "5"})
        self.mode.direct = direct
        self.mode._one = self.one

    def monotonic(self):
        return self.at

    def one(self, team, game):
        self.asked.append(self.at)
        if isinstance(self.says, Exception):
            raise self.says
        return self.says, self.good

    def frame(self, later=0.0):
        self.at += later
        return asyncio.run(self.mode.frame())


def test_drawn_a_game_is_followed_its_clock_runs_down_to_the_feeds_and_stops(tmp_path, monkeypatch):
    f = Follow(monkeypatch, tmp_path)
    m = f.mode
    first = f.frame()
    assert isinstance(first, base.Part) and m.status == "LIVE MEM 83 – 78 GS · Q3 · 7:32" and m.active and m.tick is None
    assert first.whole.tobytes() == nba.render_live("GS", f.says, "Q3 · 7:32").tobytes()
    assert f.frame(1.0) is None and f.asked == []                                    # nothing new, and not asked yet
    f.says = playing(442.0)
    part = f.frame(nba.LIVE_QUICK - 1 + 0.1)                                          # the look that is due: ten seconds went by in the game
    assert f.asked == [f.at] and part is None and m.tick == nba.CLOCK_TICK           # and the clock sets off from where it stood
    part = f.frame(1.0)
    assert isinstance(part, base.Part) and part.page is first.page and m.status.endswith("Q3 · 7:31")        # the same page: its rows only
    assert f.frame(0.2) is None                                                      # still 7:31
    assert f.frame(0.8).picture.tobytes() == nba.draw_clock(first.page, "Q3 · 7:30").picture.tobytes()
    f.says = playing(439.0)                                                          # the next look, 3 seconds later in the game
    f.frame(3.1)
    assert len(f.asked) == 2 and m.status.endswith("Q3 · 7:27")                      # 5.1 s after the first: an answer behind
    f.good = None                                                                    # (from the scoreboard: asked again in ten)
    f.says = playing(439.0)
    f.frame(nba.LIVE_QUICK + 0.5)
    assert len(f.asked) == 3 and m.status.endswith("Q3 · 7:22")
    assert f.frame(3.0) is not None and m.status.endswith("Q3 · 7:19") and m.tick is None      # there: it stops with the game
    assert f.frame(5.0) is None and m.status.endswith("Q3 · 7:19") and len(f.asked) == 3
    f.says = playing(445.0)                                                          # the clock was put back
    assert f.frame(2.1) is not None and len(f.asked) == 4 and m.status.endswith("Q3 · 7:25") and m.tick is None


def test_drawn_the_clock_is_never_far_behind_and_shows_tenths_in_the_last_minute(tmp_path, monkeypatch):
    f = Follow(monkeypatch, tmp_path)
    m = f.mode
    f.frame()
    f.says = playing(400.0)                                                          # 52 seconds on: looks were missed
    f.frame(nba.LIVE_QUICK + 0.1)
    assert m.status.endswith(f"Q3 · {nba.clock_text(400.0 + nba.CHASE_MAX)}")
    f.says = playing(52.0)
    f.frame(nba.LIVE_QUICK + 0.1)
    assert m.status.endswith("Q3 · 1:12") and m.tick == nba.CLOCK_TICK
    f.says = playing(50.0)
    f.frame(nba.LIVE_QUICK + 0.1)
    f.frame(4.0)
    f.frame(3.3)
    assert m.status.endswith("Q3 · 59.6") and m.tick == nba.LAST_MINUTE_TICK        # 72 less the 12.4 seconds since
    assert f.frame(0.3) is not None and m.status.endswith("Q3 · 59.3")
    f.says = playing(0.0, detail="End of 3rd")
    f.frame(nba.LIVE_QUICK + 0.1)
    assert m.status.endswith("· End of 3rd") and m.tick is None
    f.says = playing(720.0, period=4)                                                # the next period: its clock as it is
    f.frame(nba.LIVE_QUICK + 0.1)
    assert m.status.endswith("Q4 · 12:00")
    f.says = playing(0.0, detail="Halftime", period=2)
    f.frame(nba.LIVE_QUICK + 0.1)
    asked = len(f.asked)
    f.frame(nba.HALF_ASK - 1)
    assert len(f.asked) == asked and m.status.endswith("· Halftime")                 # asked for less often meanwhile
    f.frame(1.1)
    assert len(f.asked) == asked + 1


def test_drawn_a_basket_lights_its_teams_score_and_side(tmp_path, monkeypatch):
    f = Follow(monkeypatch, tmp_path)
    m = f.mode
    page = f.frame().page
    assert m.lights == nba.live_lights(f.says) and m.lights_fade == 0.6
    f.says = playing(452.0, home=81)                                                 # GS 78 -> 81
    lit = f.frame(nba.LIVE_QUICK + 0.1)
    scored_by = (("GS", 3),)
    assert isinstance(lit, Image.Image) and m.tick == nba.FLASH_TICK and m.status == "LIVE MEM 83 – 81 GS · Q3 · 7:32"
    assert lit.tobytes() == nba.render_live("GS", f.says, "Q3 · 7:32", scored_by).tobytes()
    assert m.lights == nba.live_lights(f.says, scored_by, 1.0) and m.lights_fade == 0.15
    fading = f.frame(nba.FLASH_HOLD + 1.0)
    assert isinstance(fading, Image.Image) and fading.tobytes() not in (lit.tobytes(), nba.render_live("GS", f.says, "Q3 · 7:32").tobytes())
    assert m.lights == nba.live_lights(f.says, scored_by, nba.glow(nba.FLASH_HOLD + 1.0))
    after = f.frame(nba.FLASH)
    assert isinstance(after, base.Part) and after.page is not page and m.tick is None          # the new score's page, sent once
    assert after.whole.tobytes() == nba.render_live("GS", f.says, "Q3 · 7:32").tobytes()
    assert m.lights == nba.live_lights(f.says) and m.lights_fade == 0.6 and f.frame(0.5) is None


def test_drawn_the_scoreboard_stays_while_the_feed_is_away_and_ten_minutes_after_the_final(tmp_path, monkeypatch):
    f = Follow(monkeypatch, tmp_path)
    m = f.mode
    f.frame()
    game, f.says = f.says, OSError("no net")
    assert f.frame(nba.LIVE_QUICK + 0.1) is None and m.status == "Score feed unreachable (OSError) · LIVE MEM 83 – 78 GS · Q3 · 7:32"
    assert f.frame(nba.LIVE_RETRY - 1) is None and len(f.asked) == 1 and m.active
    f.says = replace(game, state="post", detail="Final", left=0.0, clock="0.0", period=4)
    over = f.frame(1.1)
    assert len(f.asked) == 2 and m.status == "FINAL MEM 83 – 78 GS" and m.active and m.tick is None
    assert over.whole.tobytes() == nba.render_live("GS", f.says, final=True).tobytes()
    assert f.frame(nba.FINAL_SECONDS - 1) is None and len(f.asked) == 2             # the game is over: nothing to ask
    f.schedule = [f.says]
    assert f.frame(1.1) is None                                                      # the scoreboard's time is up ...
    listed = f.frame(0.5)
    assert isinstance(listed, Image.Image) and m.status == "No upcoming games" and m._watch is None and m.lights is None
    assert listed.tobytes() == nba.render_games("GS", [f.says], []).tobytes()


def test_drawn_the_clock_runs_while_the_feed_is_asked_and_closing_ends_the_asking(tmp_path, monkeypatch):
    f = Follow(monkeypatch, tmp_path)
    m, gate, whole = f.mode, threading.Event(), None
    f.frame()
    f.says = playing(442.0)
    f.frame(nba.LIVE_QUICK + 0.1)                                                    # the clock runs
    whole = f.one

    def slow(team, game):
        gate.wait(10)
        return whole(team, game)
    m._one = slow
    monkeypatch.setattr(nba, "ASK_WAIT", 0.01)

    async def frames():
        f.at += nba.LIVE_QUICK + 0.1                                                 # a look is due, and the feed takes its time
        got = [(await m.frame()) is not None, m.status[-4:]]
        f.at += 1.0
        got += [(await m.frame()) is not None, m.status[-4:], m._asking is not None]
        asking = m._asking
        await m.close()
        await asyncio.sleep(0.01)
        gate.set()
        return got, asking

    got, asking = asyncio.run(frames())
    assert got == [True, "7:27", True, "7:26", True] and asking.cancelled()


def test_a_cooler_that_stores_is_not_followed_and_the_leagues_page_moves_on_one_that_is_drawn_on(tmp_path, monkeypatch):
    f = Follow(monkeypatch, tmp_path, direct=False)
    m = f.mode
    assert isinstance(f.frame(), Image.Image) and m.status.startswith("LIVE MEM 83") and m._watch is None
    assert m._next - f.at == 5 * 60 and f.frame(60.0) is None and f.asked == []      # as it always was
    m.direct = True                                                                  # the cooler is found, and can be drawn on:
    assert isinstance(f.frame(1.0), base.Part) and m._watch is not None              # the game is followed from there
    assert f.frame(nba.LIVE_QUICK + 0.1) is None and f.asked == [f.at]
    m.direct = False                                                                 # and lost again
    assert isinstance(f.frame(1.0), Image.Image) and m._watch is None and m._next - f.at == 5 * 60
    for direct, pace in ((True, nba.LEAGUE_ASK), (False, 30 * 60)):
        league = nba.Nba({"team": "all"})
        league.direct = direct
        on = [replace(f.says, when=datetime.now().astimezone() - timedelta(hours=1))]
        monkeypatch.setattr(nba, "fetch_games", lambda team, league=None: on)
        assert asyncio.run(league.frame()) is not None and league._next - f.at == pace and league._watch is None
