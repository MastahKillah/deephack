import asyncio
import urllib.error

import pytest

from deephack.modes import ticker as tk


def chart(price=352.45, start=351.91, closes=(351.0, None, 352.0, 352.45), **meta):
    m = {"currency": "USD", "shortName": "Apple Inc.   x", "longName": "Apple Inc.", "regularMarketPrice": price,
         "chartPreviousClose": start, "priceHint": 2, "instrumentType": "EQUITY", "regularMarketChangePercent": -9.0, **meta}
    return {"chart": {"result": [{"meta": m, "indicators": {"quote": [{"close": list(closes)}]}}]}}


def quote(symbol="AAPL", **how) -> tk.Quote:
    return tk.parse_chart(symbol, chart(**how))


def hours(start: float, end: float) -> dict:
    return {"currentTradingPeriod": {"regular": {"start": start, "end": end}}}


def feed_of(monkeypatch, feed: dict, asked: list | None = None) -> None:
    """The feed answers with what `feed` holds for a symbol (None: it knows none), all in one request."""
    def fetch_all(symbols, rng):
        if asked is not None:
            asked.append(list(symbols))
        return [feed.get(s) or s for s in symbols]
    monkeypatch.setattr(tk, "fetch_all", fetch_all)


class Clock:
    """The mode's clocks, set by hand."""

    def __init__(self, monkeypatch):
        self.at = 100.0
        monkeypatch.setattr(tk, "time", self)

    def monotonic(self) -> float:
        return self.at

    def time(self) -> float:
        return 1_000_000.0 + self.at

    def go(self, seconds: float) -> None:
        self.at += seconds


def run(mode):
    return asyncio.run(mode.frame())


def drawn(values: dict) -> tk.Ticker:
    mode = tk.Ticker(values)
    mode.direct = True                                        # as the engine sets it for the direct drawing firmware
    return mode


def test_parse_symbols():
    assert tk.parse_symbols("aapl, msft;  ^gspc BTC-USD eurusd=x aapl SAP.DE") == ["AAPL", "MSFT", "^GSPC", "BTC-USD", "EURUSD=X", "SAP.DE"]
    assert tk.parse_symbols("../etc, a b?c, ") == ["A"]
    assert tk.parse_symbols("") == []
    assert tk.parse_symbols(" ".join(f"S{i}" for i in range(30))) == [f"S{i}" for i in range(20)]     # one request's worth


def test_parse_chart_measures_change_over_the_charted_range():
    q = quote()
    assert q.name == "Apple Inc." and q.closes == (351.0, 352.0, 352.45) and q.start == 351.91
    assert round(q.change_pct, 3) == 0.153                      # from the chart's start, not the feed's own field
    no_start = quote(start=None)
    assert no_start.change_pct == -9.0 and no_start.start is None


def test_a_quote_knows_whether_its_market_is_open():
    q = quote(**hours(1000.0, 2000.0))
    assert q.session == (1000.0, 2000.0)
    assert [q.trading(at) for at in (999, 1000, 1999, 2000 + tk.AFTER_CLOSE - 1, 2000 + tk.AFTER_CLOSE)] == [False, True, True, True, False]
    assert quote().session is None and not quote().trading(1500)
    assert quote(currentTradingPeriod={"regular": "soon"}).session is None


def test_price_and_change_text():
    q = quote("X", price=63625.5, start=64000)
    assert q.price_text == "$63,625.50" and q.change_text == "−0.59%"
    assert quote("X", price=1.09891, priceHint=4, instrumentType="CURRENCY").price_text == "1.0989"
    assert quote("X", price=7323.6, instrumentType="INDEX").price_text == "7,323.60"
    assert quote("X", price=192, currency="EUR").price_text == "€192.00"
    assert quote("X", price=512, currency="GBp").price_text == "512.00p"
    assert quote("X", price=10, currency="SEK").price_text == "10.00 SEK"
    assert quote("X", price=100, start=100).change_text == "±0.00%"


def spark(*symbols: str) -> dict:
    return {"spark": {"result": [{"symbol": s, "response": chart(price=100.0 + i)["chart"]["result"]} for i, s in enumerate(symbols)]}}


def test_the_answer_for_many_is_in_the_order_asked_for_and_names_what_is_unknown():
    answer = spark("MSFT", "AAPL")
    answer["spark"]["result"].append({"symbol": "BROKEN", "response": [{"meta": {}}]})
    got = tk.parse_spark(["AAPL", "NOPE", "MSFT", "BROKEN"], answer)
    assert [q if isinstance(q, str) else (q.symbol, q.price) for q in got] == [("AAPL", 101.0), "NOPE", ("MSFT", 100.0), "BROKEN"]


def test_all_symbols_are_asked_for_in_one_request(monkeypatch):
    asked, answers = [], []

    def get(url):
        asked.append(url)
        answer = answers.pop(0)
        if isinstance(answer, int):
            raise urllib.error.HTTPError(url, answer, "no", {}, None)
        return answer
    monkeypatch.setattr(tk, "_get", get)
    answers.append(spark("AAPL", "^GSPC"))
    got = tk.fetch_all(["AAPL", "^GSPC", "EURUSD=X"], "5d")
    assert [q if isinstance(q, str) else q.symbol for q in got] == ["AAPL", "^GSPC", "EURUSD=X"] and isinstance(got[2], str)
    assert asked == ["https://query1.finance.yahoo.com/v7/finance/spark?symbols=AAPL,%5EGSPC,EURUSD%3DX&range=5d&interval=30m"]
    answers.append(404)                                       # the feed knows none of them
    assert tk.fetch_all(["NOPE", "NADA"], "1d") == ["NOPE", "NADA"]
    answers.append(429)                                       # asked too often: wait, as for a network that is away
    with pytest.raises(OSError):
        tk.fetch_all(["AAPL"], "1d")
    for other in (401, 500, {"spark": {"result": None}}, {"finance": {}}):
        answers.append(other)
        with pytest.raises(tk.NoBatch):
            tk.fetch_all(["AAPL"], "1d")


def test_when_the_request_for_all_is_refused_each_symbol_is_asked_for_by_itself_from_then_on(monkeypatch):
    clock, feed, whole, apiece = Clock(monkeypatch), {"AAPL": quote(), "MSFT": quote("MSFT"), "NOPE": None}, [], []

    def fetch_all(symbols, rng):
        whole.append(symbols)
        raise tk.NoBatch("HTTP 401")
    monkeypatch.setattr(tk, "fetch_all", fetch_all)
    monkeypatch.setattr(tk, "fetch", lambda symbol, rng: apiece.append(symbol) or feed[symbol])
    m = tk.Ticker({"symbols": "AAPL, NOPE, MSFT", "refresh": "15"})
    assert run(m) is not None and m.status == "AAPL +0.15% · MSFT +0.15%"
    clock.go(15 * 60)
    assert run(m) is None and len(whole) == 1 and apiece == ["AAPL", "NOPE", "MSFT"] * 2

    many = drawn({"symbols": " ".join(f"S{i}" for i in range(10))})        # drawn pictures: as many requests a minute
    feed.update({f"S{i}": quote(f"S{i}", **hours(clock.time() - 60, clock.time() + 9000)) for i in range(10)})
    assert run(many) is not None and len(apiece) == 16                     # as for five symbols, however many there are
    clock.go(tk.APIECE_SECONDS * 10 - 1)
    run(many)
    assert len(apiece) == 16
    clock.go(1)
    run(many)
    clock.go(1)                                               # (a page was turning at that moment: right after it)
    run(many)
    assert len(apiece) == 26


def test_render():
    q = quote()
    long = tk.parse_chart("EURUSD=X", chart(price=123456789.123, closes=(1.0,), longName="A very long instrument name indeed"))
    assert tk.render_list([q, "NOPE", long, q, q], "Today").size == (480, 640)
    assert tk.render_single(q, "Today").size == (480, 640)
    assert tk.render_single(long, "1 month").size == (480, 640)
    plain = tk.render_list([q, long], "Today")
    paged, live, lit = (tk.render_list([q, long], "Today", **how) for how in ({"page": (1, 3)}, {"live": True}, {"lit": {"AAPL": -1}}))
    assert plain.tobytes() == tk.render_list([q, long], "Today", page=(0, 1), lit={"MSFT": 1}).tobytes()
    assert paged.tobytes() != plain.tobytes() and paged.crop((0, tk.ROWS_TOP, 480, 640)).tobytes() == plain.crop((0, tk.ROWS_TOP, 480, 640)).tobytes()
    assert live.tobytes() != plain.tobytes() and live.crop((0, tk.ROWS_TOP, 480, 640)).tobytes() == plain.crop((0, tk.ROWS_TOP, 480, 640)).tobytes()
    red, was = lit.getpixel((30, 100)), plain.getpixel((30, 100))                   # the row of the price that fell
    assert red[0] > was[0] + 20 and red[0] > red[1] and lit.getpixel((30, 212)) == plain.getpixel((30, 212))
    up = tk.render_single(q, "Today", True, {"AAPL": 1})
    assert up.tobytes() != tk.render_single(q, "Today", True).tobytes() != tk.render_single(q, "Today").tobytes()


def test_a_page_slides_in_from_the_right_under_the_header():
    old, new = tk.render_list([quote()], "Today", (0, 2)), tk.render_list([quote("MSFT")] * 2, "Today", (1, 2))
    rows = (0, tk.ROWS_TOP, 480, 640)
    start, half, end = (tk.turn_page(old, new, done) for done in (0.0, 0.5, 1.0))
    assert start.crop(rows).tobytes() == old.crop(rows).tobytes() and end.tobytes() == new.tobytes()
    assert all(p.crop((0, 0, 480, tk.ROWS_TOP)).tobytes() == new.crop((0, 0, 480, tk.ROWS_TOP)).tobytes() for p in (start, half))
    shift = round(480 * (1 - 0.5 ** 3))                                             # quick at first
    assert half.crop((480 - shift, tk.ROWS_TOP, 480, 640)).tobytes() == new.crop((0, tk.ROWS_TOP, shift, 640)).tobytes()
    assert half.crop((0, tk.ROWS_TOP, 480 - shift, 640)).tobytes() == old.crop((shift, tk.ROWS_TOP, 480, 640)).tobytes()
    assert tk.glow(0) == tk.glow(tk.FLASH_HOLD - 0.01) == 1.0 and 0 < tk.glow(tk.FLASH - 0.5) < tk.glow(1.0) < 1 and tk.glow(tk.FLASH) == 0


def test_mode_redraws_only_when_something_visible_changed(monkeypatch):
    feed = {"AAPL": quote(), "NOPE": None}
    feed_of(monkeypatch, feed)
    m = tk.Ticker({"symbols": "AAPL, NOPE"})
    assert run(m) is not None and m.status == "AAPL +0.15%"
    m._next = 0
    assert run(m) is None                                      # market closed: same numbers, no write
    feed["AAPL"] = quote(price=353.0, closes=(351.0, 352.0, 353.0))
    m._next = 0
    assert run(m) is not None and m.tick is None

    none = tk.Ticker({"symbols": "NOPE"})
    assert run(none) is None and none.placeholder[0] == "Symbols not found"


def test_the_feed_is_asked_as_seldom_as_the_settings_say_on_a_cooler_that_stores(monkeypatch):
    clock, asked = Clock(monkeypatch), []
    feed_of(monkeypatch, {"AAPL": quote(**hours(0, 9e9))}, asked)                   # the market is open, for what it is worth
    m = tk.Ticker({"symbols": "AAPL", "refresh": "15"})
    assert run(m) is not None
    clock.go(15 * 60 - 1)
    assert run(m) is None and len(asked) == 1
    clock.go(1)
    assert run(m) is None and len(asked) == 2


def test_a_cooler_that_is_found_after_the_first_picture_is_live_at_once(monkeypatch):
    """As the engine does it: the first picture is asked for before the cooler is opened."""
    clock, asked = Clock(monkeypatch), []
    feed_of(monkeypatch, {"AAPL": quote(**hours(0, 9e9))}, asked)
    m = tk.Ticker({"symbols": "AAPL", "refresh": "30"})
    assert run(m) is not None and len(asked) == 1 and m._next - clock.at == 30 * 60
    clock.go(1)
    m.direct = True
    run(m)
    assert len(asked) == 2 and m._next - clock.at == tk.LIVE_SECONDS            # and not half an hour later
    clock.go(tk.LIVE_SECONDS - 1)
    run(m)
    assert len(asked) == 2
    m.direct = False                                                             # the cooler is gone: the pace of one that stores
    run(m)
    assert len(asked) == 3 and m._next - clock.at == 30 * 60


def test_network_trouble_retries(monkeypatch):
    clock, asked, feed = Clock(monkeypatch), [], {"AAPL": quote()}

    def down(symbols, rng):
        asked.append(symbols)
        if feed is None:
            raise OSError("offline")
        return [feed[s] for s in symbols]
    monkeypatch.setattr(tk, "fetch_all", down)
    m, feed = tk.Ticker(), None
    assert run(m) is None and "unreachable" in m.status
    clock.go(tk.RETRY_SECONDS - 1)
    assert run(m) is None and len(asked) == 1
    clock.go(1)
    assert run(m) is None and len(asked) == 2

    m, feed = drawn({"symbols": "AAPL"}), {"AAPL": quote()}                         # drawn pictures: the last prices stay up
    assert run(m) is not None and m.status == "AAPL +0.15%"
    feed = None
    clock.go(tk.CLOSED_SECONDS)
    assert run(m) is None and "unreachable" in m.status
    clock.go(1)
    assert run(m) is None and "unreachable" in m.status                             # ... and the status goes on saying why
    feed = {"AAPL": quote(price=353.0)}
    clock.go(tk.RETRY_SECONDS)
    assert run(m) is not None and m.status == "AAPL +0.31%"


def test_next_shows_one_symbol_at_a_time_and_then_the_list_again(monkeypatch):
    feed = {"AAPL": quote(), "MSFT": quote("MSFT", price=410.0, start=400.0), "NOPE": None}
    asked = []
    feed_of(monkeypatch, feed, asked)
    m = tk.Ticker({"symbols": "AAPL, NOPE, MSFT"})
    assert m.actions == (("next", "Next"),) and [s.action for s in m.settings if s.kind == "shortcut"] == ["next"]
    listed = run(m)
    assert listed is not None and m.status == "AAPL +0.15% · MSFT +2.50%" and asked == [["AAPL", "NOPE", "MSFT"]]
    statuses = []
    for _ in range(3):
        m.act("next")
        assert run(m) is not None and run(m) is None
        statuses.append(m.status)
    assert statuses == ["AAPL +0.15% · 1 of 2", "MSFT +2.50% · 2 of 2", "AAPL +0.15% · MSFT +2.50%"]
    assert len(asked) == 1                                   # drawn from what was known: the feed was not asked again

    one = tk.Ticker({"symbols": "AAPL"})                     # a single symbol is large already
    assert run(one) is not None
    one.act("next")
    assert run(one) is None and one.status == "AAPL +0.15%"


def test_more_than_five_are_on_pages_that_next_goes_through_on_a_cooler_that_stores(monkeypatch):
    names = [f"S{i}" for i in range(7)]
    feed, asked = {n: quote(n) for n in names if n != "S5"}, []                    # the sixth is not known
    feed_of(monkeypatch, feed, asked)
    m = tk.Ticker({"symbols": ", ".join(names)})
    first = run(m)
    assert first.tobytes() == tk.render_list([feed[n] for n in names[:5]], "Today", (0, 2)).tobytes()
    assert m.status == " · ".join(f"S{i} +0.15%" for i in range(5)) + " · page 1 of 2"
    assert run(m) is None                                    # ... and stays: a page turned is a write
    m.act("next")
    assert run(m).tobytes() == tk.render_list(["S5", feed["S6"]], "Today", (1, 2)).tobytes()   # (a page of one found is a list)
    assert m.status == "S6 +0.15% · page 2 of 2"
    seen = []
    for _ in range(7):
        m.act("next")
        assert run(m) is not None and run(m) is None
        seen.append(m.status)
    assert seen == [f"{n} +0.15% · {i + 1} of 6" for i, n in enumerate(n for n in names if n != "S5")] + \
        [" · ".join(f"S{i} +0.15%" for i in range(5)) + " · page 1 of 2"]
    assert len(asked) == 1 and m.tick is None


def test_drawn_the_feed_is_asked_every_minute_while_a_market_is_open(monkeypatch):
    clock, asked = Clock(monkeypatch), []
    now = clock.time()
    feed = {"AAPL": quote(**hours(now - 3600, now + 90)), "BTC-USD": quote("BTC-USD", **hours(now - 9000, now - 8000))}
    feed_of(monkeypatch, feed, asked)
    m = drawn({"symbols": "AAPL, BTC-USD", "refresh": "60"})
    still = run(m)
    assert still.tobytes() == tk.render_list(list(feed.values()), "Today", (0, 1), live=True).tobytes()
    clock.go(tk.LIVE_SECONDS - 1)
    assert run(m) is None and len(asked) == 1
    clock.go(1)
    assert run(m) is None and len(asked) == 2                # the same numbers: nothing to draw
    feed["AAPL"] = quote(**hours(now - 3600, now - tk.AFTER_CLOSE - 1))            # the session that was
    clock.go(tk.LIVE_SECONDS)
    closed = run(m)                                          # nobody trades any more: the dot goes
    assert len(asked) == 3 and closed.tobytes() == tk.render_list(list(feed.values()), "Today", (0, 1)).tobytes()
    clock.go(tk.CLOSED_SECONDS - 1)
    assert run(m) is None and len(asked) == 3
    clock.go(1)
    assert run(m) is None and len(asked) == 4
    feed["BTC-USD"] = quote("BTC-USD", price=353.0, **hours(now - 9000, now - 8000))   # ... but a price moved all the same
    clock.go(tk.CLOSED_SECONDS)
    assert run(m) is not None and len(asked) == 5
    clock.go(tk.FLASH + 0.1)
    assert run(m) is not None                                # (its light is out)
    clock.go(tk.LIVE_SECONDS - tk.FLASH - 0.1)
    assert run(m) is None and len(asked) == 6                # asked every minute again, for ten of them
    clock.go(tk.MOVED)
    assert run(m) is not None and len(asked) == 7            # the dot goes again
    clock.go(tk.LIVE_SECONDS)
    assert run(m) is None and len(asked) == 7


def test_drawn_a_price_that_changed_is_lit_in_its_colour_and_fades(monkeypatch):
    clock = Clock(monkeypatch)
    feed = {"AAPL": quote(), "MSFT": quote("MSFT", price=410.0, start=400.0)}
    feed_of(monkeypatch, feed)
    m = drawn({"symbols": "AAPL, MSFT"})
    first = run(m)
    assert first is not None and m.tick is None
    clock.go(0.5)
    assert run(m) is None                                    # nothing new: nothing drawn
    feed["AAPL"] = quote(price=353.0)
    clock.go(tk.CLOSED_SECONDS)
    lit = run(m)
    still = tk.render_list(list(feed.values()), "Today", (0, 1), live=True)
    row, other = (30, 100), (30, 212)                        # in the first row's card, and in the second's
    assert m.tick == tk.FLASH_TICK and lit.getpixel(other) == still.getpixel(other)
    assert lit.tobytes() == tk.render_list(list(feed.values()), "Today", (0, 1), live=True, lit={"AAPL": 1}).tobytes()
    assert lit.getpixel(row)[1] > still.getpixel(row)[1] + 10 and lit.getpixel(row)[1] > lit.getpixel(row)[0]     # green: it rose
    clock.go(tk.FLASH_HOLD + (tk.FLASH - tk.FLASH_HOLD) / 2)
    fading = run(m)
    assert still.getpixel(row)[1] < fading.getpixel(row)[1] < lit.getpixel(row)[1] and m.tick == tk.FLASH_TICK
    clock.go(tk.FLASH)
    assert run(m).tobytes() == still.tobytes() and m.tick is None
    clock.go(0.5)
    assert run(m) is None

    feed["AAPL"] = quote(price=352.0)                        # ... and red when it fell
    clock.go(tk.LIVE_SECONDS)
    fell = run(m)
    assert fell.getpixel(row)[0] > fell.getpixel(row)[1] and m.status == "AAPL +0.03% · MSFT +2.50%"
    m.act("next")                                            # another view: the light does not go along
    clock.go(0.1)
    assert run(m).tobytes() == tk.render_single(feed["AAPL"], "Today", True).tobytes() and m.tick is None


def test_drawn_a_list_of_more_than_five_turns_its_pages_by_itself(monkeypatch):
    clock, names, asked = Clock(monkeypatch), [f"S{i}" for i in range(7)], []
    feed = {n: quote(n) for n in names}
    feed_of(monkeypatch, feed, asked)
    pages = [tk.render_list([feed[n] for n in names[:5]], "Today", (0, 2)), tk.render_list([feed[n] for n in names[5:]], "Today", (1, 2))]
    rows = (0, tk.ROWS_TOP, 480, 640)
    m = drawn({"symbols": ", ".join(names), "page": "5"})
    assert run(m).tobytes() == pages[0].tobytes() and m.status.endswith("S4 +0.15% · page 1 of 2")
    clock.go(4.9)
    assert run(m) is None
    clock.go(0.1)
    leaving = run(m)                                         # its time is up: the next one begins to come in
    assert leaving.crop(rows).tobytes() == pages[0].crop(rows).tobytes() and m.tick == tk.TURN_TICK
    assert m.status == "S5 +0.15% · S6 +0.15% · page 2 of 2"
    clock.go(tk.TURN / 2)
    assert run(m).tobytes() == tk.turn_page(pages[0], pages[1], 0.5).tobytes()
    clock.go(tk.TURN / 2)
    assert run(m).tobytes() == pages[1].tobytes() and m.tick is None
    clock.go(0.5)
    assert run(m) is None
    clock.go(4.5)
    assert run(m) is not None and m.status.endswith("page 1 of 2")                  # ... and round again

    m.act("next")                                            # Next is for one symbol by itself here: the pages turn alone
    clock.go(1)
    assert run(m).tobytes() == tk.render_single(feed["S0"], "Today").tobytes() and m.status == "S0 +0.15% · 1 of 7"
    clock.go(30)
    assert run(m) is None and m.status == "S0 +0.15% · 1 of 7"                      # ... and that one stays
    for _ in range(7):
        m.act("next")
        run(m)
    assert m.status.endswith("page 1 of 2") and m.tick is None                      # the list again: the page it was on,
    clock.go(4.9)                                                                   # for as long as any page
    assert run(m) is None
    clock.go(0.1)
    assert run(m) is not None and m.status.endswith("page 2 of 2") and len(asked) == 1

    few = drawn({"symbols": "S0, S1", "page": "5"})          # one page: nothing to turn
    assert run(few) is not None
    clock.go(60)
    assert run(few) is None and few.tick is None


def test_drawn_a_price_that_changed_while_its_page_was_away_is_lit_when_the_page_comes(monkeypatch):
    clock, names = Clock(monkeypatch), [f"S{i}" for i in range(6)]
    feed = {n: quote(n) for n in names}
    feed_of(monkeypatch, feed)
    m = drawn({"symbols": ", ".join(names), "page": "20"})
    run(m)
    clock.go(20)
    run(m)                                                   # the sixth is seen for the first time: nothing to light
    clock.go(tk.TURN)
    assert run(m).tobytes() == tk.render_list([feed["S5"]], "Today", (1, 2)).tobytes()
    clock.go(20)
    run(m)                                                   # ... the first page again
    clock.go(tk.TURN)
    run(m)
    feed["S5"] = quote("S5", price=340.0)
    clock.go(tk.CLOSED_SECONDS)                              # the answer comes while the first page is up,
    lit = run(m)                                             # and its time is up as well: the second comes in lit
    assert m.status == "S5 -3.38% · page 2 of 2".replace("-", "−") and m.tick == tk.TURN_TICK
    clock.go(tk.TURN)
    lit = run(m)
    assert m.tick == tk.FLASH_TICK and lit.getpixel((30, 100))[0] > lit.getpixel((30, 100))[1]     # red
    assert lit.tobytes() == tk.render_list([feed["S5"]], "Today", (1, 2), live=True, lit={"S5": -1}).tobytes()
