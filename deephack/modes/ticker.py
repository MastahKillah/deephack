"""Stocks, indices, currencies and crypto: price, daily change and a sparkline.

Prices come from Yahoo Finance's public feed (no account or key), which covers stocks (AAPL, SAP.DE),
indices (^GSPC), currency pairs (EURUSD=X) and crypto (BTC-USD). All symbols are asked for in one request
(`fetch_all`); should that way be closed one day, each is asked for by itself as before (`fetch`).

On DeepCool's own firmware the display is rewritten only when a visible number or the chart changed, so a
closed market costs no flash writes, and the feed is asked as seldom as the settings say.

With the direct drawing firmware (`direct`, set by the engine) a picture costs nothing, and the page is
live (issue #34): the feed is asked every minute while one of the markets is open, a price that changed
lights up green or red and fades, and a list of more than five turns its pages by itself.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from PIL import Image, ImageDraw

from .. import render
from ..render import H, W
from .base import Mode, Setting

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={range}&interval={interval}"
SPARK_URL = "https://query1.finance.yahoo.com/v7/finance/spark?symbols={symbols}&range={range}&interval={interval}"
INTERVALS = {"1d": "5m", "5d": "30m", "1mo": "1d"}
RANGES = (("1d", "Today"), ("5d", "5 days"), ("1mo", "1 month"))
MAX_SYMBOLS = 20             # as many as the feed answers for in one request
PAGE = 5                     # ... and as many of them as fit the screen at once
RETRY_SECONDS = 120
_SYMBOL = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,19}$")
CURRENCY = {"USD": "$", "EUR": "€", "GBP": "£", "JPY": "¥", "CNY": "¥", "INR": "₹", "KRW": "₩", "CHF": "CHF ", "CAD": "C$", "AUD": "A$"}

# Drawn pictures. The feed's own answer may be ten seconds old (its Cache-Control), and what it says is
# up to twenty minutes behind the exchange, so asking more often than every minute shows nothing sooner.
LIVE_SECONDS = 60            # between two requests while a market is open
CLOSED_SECONDS = 300         # ... and while none is: the feed names the session that was, not the one to come
APIECE_SECONDS = 12          # ... and for every symbol, when each has to be asked for by itself
AFTER_CLOSE = 45 * 60        # seconds after a session's end that numbers still come in (an index settles late)
MOVED = 600                  # a price changed this short a while ago: somebody trades, whatever the session says
FLASH, FLASH_HOLD, FLASH_TICK = 2.4, 0.5, 0.05    # seconds a changed price is lit, how long at full, between pictures
TURN, TURN_TICK = 0.5, 0.036                      # seconds the next page takes to slide in, and between its pictures
ROWS_TOP = 72                # the rows above stay where they are meanwhile

BG_TOP, BG_BOTTOM = (20, 24, 34), (8, 10, 16)
CARD = (255, 255, 255, 14)
TEXT, MUTED, DIM = (240, 242, 248), (140, 146, 166), (90, 96, 116)
UP, DOWN = (52, 199, 120), (240, 88, 88)


class NoBatch(Exception):
    """The request for all symbols at once was not answered as it used to be."""


@dataclass(frozen=True)
class Quote:
    symbol: str
    name: str
    price: float
    change_pct: float              # over the charted range (since the previous close for "Today")
    currency: str
    decimals: int
    kind: str                      # EQUITY, INDEX, CURRENCY, CRYPTOCURRENCY, ...
    closes: tuple[float, ...]      # the sparkline
    start: float | None            # close before the charted range began: the baseline of the chart
    session: tuple[float, float] | None = None    # when its market's regular hours began and end (or ended), in
                                                  # seconds since 1970: the last session until the next one begins

    @property
    def price_text(self) -> str:
        number = f"{self.price:,.{self.decimals}f}"
        if self.kind in ("INDEX", "CURRENCY"):
            return number
        if self.currency == "GBp":
            return number + "p"
        prefix = CURRENCY.get(self.currency)
        return prefix + number if prefix else f"{number} {self.currency}"

    @property
    def change_text(self) -> str:
        sign = "+" if self.change_pct > 0.005 else "−" if self.change_pct < -0.005 else "±"
        return f"{sign}{abs(self.change_pct):.2f}%"

    def trading(self, now: float) -> bool:
        return self.session is not None and self.session[0] <= now < self.session[1] + AFTER_CLOSE


def parse_symbols(text: str) -> list[str]:
    out = []
    for raw in re.split(r"[,;\s]+", text.upper()):
        if raw and _SYMBOL.match(raw) and raw not in out:
            out.append(raw)
    return out[:MAX_SYMBOLS]


def parse_result(symbol: str, result: dict) -> Quote:
    """One symbol's part of an answer: the same in the feed for one symbol and in the one for many."""
    meta = result["meta"]
    price = float(meta["regularMarketPrice"])
    start = meta.get("chartPreviousClose") or meta.get("previousClose")
    if start:
        change = (price / start - 1) * 100       # over the same period as the chart
    else:
        change = meta.get("regularMarketChangePercent") if isinstance(meta.get("regularMarketChangePercent"), (int, float)) else 0.0
    closes = tuple(float(c) for c in (result.get("indicators", {}).get("quote") or [{}])[0].get("close") or [] if c is not None)
    name = " ".join(str(meta.get("longName") or meta.get("shortName") or symbol).split())
    decimals = meta.get("priceHint") if isinstance(meta.get("priceHint"), int) else 2
    try:
        hours = meta["currentTradingPeriod"]["regular"]
        session = (float(hours["start"]), float(hours["end"]))
    except (KeyError, TypeError, ValueError):
        session = None
    return Quote(symbol, name, price, float(change), str(meta.get("currency") or ""), max(0, min(decimals, 6)),
                 str(meta.get("instrumentType") or ""), closes, float(start) if start else None, session)


def parse_chart(symbol: str, data: dict) -> Quote:
    return parse_result(symbol, data["chart"]["result"][0])


def parse_spark(symbols: list[str], data: dict) -> list[Quote | str]:
    """The answer for many symbols, in the order they were asked for. One the feed does not know is left
    out of its answer, and is its name here."""
    found = {}
    for item in data["spark"]["result"]:
        try:
            found[item["symbol"]] = parse_result(item["symbol"], item["response"][0])
        except (KeyError, IndexError, TypeError, ValueError):
            pass
    return [found.get(s, s) for s in symbols]


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (deephack)"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.load(r)


def fetch(symbol: str, chart_range: str) -> Quote | None:
    """The quote, or None for an unknown symbol. Network trouble raises OSError."""
    url = CHART_URL.format(symbol=urllib.parse.quote(symbol, safe=""), range=chart_range, interval=INTERVALS[chart_range])
    try:
        return parse_chart(symbol, _get(url))
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            return None
        raise
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def fetch_all(symbols: list[str], chart_range: str) -> list[Quote | str]:
    """A quote for each symbol, or its name where the feed knows none, from one request. Network trouble
    raises OSError, and so does being told to ask less often (429). NoBatch: the feed does not answer
    this request the way it did, and `fetch` is what is left."""
    url = SPARK_URL.format(symbols=urllib.parse.quote(",".join(symbols), safe=","), range=chart_range,
                           interval=INTERVALS[chart_range])
    try:
        return parse_spark(symbols, _get(url))
    except urllib.error.HTTPError as e:
        if e.code == 404:                        # it knows none of them
            return list(symbols)
        if e.code == 429:
            raise
        raise NoBatch(f"HTTP {e.code}") from e
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise NoBatch(type(e).__name__) from e


# ------------------------------------------------------------------ rendering
def sparkline(img: Image.Image, box: tuple[int, int, int, int], closes: tuple[float, ...], colour, baseline: float | None,
              width: int = 3) -> None:
    """Line chart of closes inside box with a soft fill under it; baseline (the previous close) dotted."""
    if len(closes) < 2:
        return
    x0, y0, x1, y1 = box
    s = 2                                               # drawn at twice the size for smooth edges
    lo, hi = min(closes), max(closes)
    if baseline is not None and lo <= baseline * 1.5 and baseline <= hi * 1.5:
        lo, hi = min(lo, baseline), max(hi, baseline)
    span = (hi - lo) or abs(hi) * 0.01 or 1.0
    w, h = (x1 - x0) * s, (y1 - y0) * s
    pad = width * s
    pts = [(i * (w - 1) / (len(closes) - 1), pad + (h - 2 * pad) * (1 - (c - lo) / span)) for i, c in enumerate(closes)]
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.polygon(pts + [(w - 1, h), (0, h)], fill=colour + (40,))
    if baseline is not None and lo <= baseline <= hi:
        by = pad + (h - 2 * pad) * (1 - (baseline - lo) / span)
        for x in range(0, w, 12 * s // 2):
            d.line([(x, by), (x + 4 * s, by)], fill=DIM + (255,), width=s)
    d.line(pts, fill=colour + (255,), width=width * s, joint="curve")
    img.alpha_composite(layer.resize((x1 - x0, y1 - y0), Image.LANCZOS), (x0, y0))


def _card(img: Image.Image, box, fill=CARD) -> ImageDraw.ImageDraw:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=16, fill=fill)
    img.alpha_composite(layer)
    return ImageDraw.Draw(img)


def _pill(d: ImageDraw.ImageDraw, right: float, cy: float, text: str, colour, size: int) -> None:
    fnt = render.font(render.SEMIBOLD, size)
    tw = d.textlength(text, font=fnt)
    d.rounded_rectangle([right - tw - size, cy - size * 0.8, right, cy + size * 0.8], radius=size * 0.8,
                        fill=tuple(round(c * 0.28) for c in colour))
    d.text((right - size / 2, cy), text, font=fnt, fill=colour, anchor="rm")


def _colour(q: Quote):
    return UP if q.change_pct > 0.005 else DOWN if q.change_pct < -0.005 else MUTED


def _lit(lit: dict[str, int] | None, q: Quote):
    """The colour a price that just changed is lit in (`lit`: symbol to +1 or -1), or None."""
    way = (lit or {}).get(q.symbol)
    return None if not way else UP if way > 0 else DOWN


def render_single(q: Quote, label: str, live: bool = False, lit: dict[str, int] | None = None) -> Image.Image:
    img = render.vertical_gradient(BG_TOP, BG_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)
    f = render.font
    d.text((32, 48), q.symbol, font=f(render.BOLD, 40), fill=TEXT, anchor="lm")
    d.text((32, 90), render.fit(d, q.name, f(render.REGULAR, 22), W - 64), font=f(render.REGULAR, 22), fill=MUTED, anchor="lm")
    price = q.price_text
    size = 96
    while size > 40 and d.textlength(price, font=f(render.LIGHT, size)) > W - 64:
        size -= 6
    d.text((32, 190), price, font=f(render.LIGHT, size), fill=_lit(lit, q) or TEXT, anchor="lm")
    right = 32 + d.textlength(q.change_text, font=f(render.SEMIBOLD, 26)) + 26
    _pill(d, right, 272, q.change_text, _colour(q), 26)
    d.text((right + 14, 273), label.lower(), font=f(render.REGULAR, 22), fill=MUTED, anchor="lm")
    if live:
        d.ellipse([W - 46, 41, W - 32, 55], fill=UP)
    d = _card(img, [20, 320, W - 20, H - 20], _lit(lit, q) + (30,) if _lit(lit, q) else CARD)
    sparkline(img, (40, 344, W - 40, H - 44), q.closes, _colour(q), q.start, width=4)
    return img.convert("RGB")


def render_list(quotes: list[Quote | str], label: str, page: tuple[int, int] | None = None, live: bool = False,
                lit: dict[str, int] | None = None) -> Image.Image:
    """One row per symbol; a str in quotes is a symbol that was not found. `page`: which page of how many
    this is, when there are several. `live`: a dot that says the prices are followed as they change.
    `lit`: the symbols whose price just changed, up (+1) or down (-1)."""
    img = render.vertical_gradient(BG_TOP, BG_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)
    f = render.font
    d.text((28, 40), "Markets", font=f(render.SEMIBOLD, 30), fill=TEXT, anchor="lm")
    if page is not None and page[1] > 1:
        x = 28 + d.textlength("Markets", font=f(render.SEMIBOLD, 30)) + 20
        for i in range(page[1]):
            d.ellipse([x + i * 16, 38, x + i * 16 + 8, 46], fill=TEXT if i == page[0] else DIM)
    d.text((W - 28, 42), label, font=f(render.REGULAR, 19), fill=MUTED, anchor="rm")
    if live:
        x = W - 28 - d.textlength(label, font=f(render.REGULAR, 19)) - 20
        d.ellipse([x, 37, x + 10, 47], fill=UP)
    row_h, gap, top = 104, 8, 80
    for i, q in enumerate(quotes):
        y = top + i * (row_h + gap)
        if isinstance(q, str):
            d = _card(img, [20, y, W - 20, y + row_h])
            d.text((40, y + row_h / 2 - 14), q, font=f(render.BOLD, 26), fill=MUTED, anchor="lm")
            d.text((40, y + row_h / 2 + 18), "Symbol not found", font=f(render.REGULAR, 16), fill=DIM, anchor="lm")
            continue
        colour, flash = _colour(q), _lit(lit, q)
        d = _card(img, [20, y, W - 20, y + row_h], flash + (44,) if flash else CARD)
        sym_font = f(render.BOLD, 26)
        while sym_font.size > 16 and d.textlength(q.symbol, font=sym_font) > 140:
            sym_font = f(render.BOLD, sym_font.size - 2)
        d.text((40, y + 36), q.symbol, font=sym_font, fill=TEXT, anchor="lm")
        d.text((40, y + 70), render.fit(d, q.name, f(render.REGULAR, 16), 140), font=f(render.REGULAR, 16), fill=MUTED, anchor="lm")
        sparkline(img, (192, y + 22, 300, y + row_h - 22), q.closes, colour, q.start)
        d = ImageDraw.Draw(img)
        price_font = f(render.SEMIBOLD, 25)
        while price_font.size > 14 and d.textlength(q.price_text, font=price_font) > W - 40 - 316:
            price_font = f(render.SEMIBOLD, price_font.size - 2)
        d.text((W - 40, y + 36), q.price_text, font=price_font, fill=flash or TEXT, anchor="rm")
        _pill(d, W - 40, y + 72, q.change_text, colour, 17)
    return img.convert("RGB")


def turn_page(old: Image.Image, new: Image.Image, done: float) -> Image.Image:
    """`new`'s rows coming in from the right and pushing `old`'s out at the left, `done` (0.0 to 1.0) of
    the way, quick at first and settling at the end. What is above the rows is `new`'s from the start."""
    shift = round(W * (1 - (1 - min(1.0, max(0.0, done))) ** 3))
    img = new.copy()
    if shift < W:
        img.paste(old.crop((shift, ROWS_TOP, W, H)), (0, ROWS_TOP))
    if shift > 0:
        img.paste(new.crop((0, ROWS_TOP, shift, H)), (W - shift, ROWS_TOP))
    return img


def glow(age: float) -> float:
    """How much of its light a price that changed `age` seconds ago still has: all of it at first, then less."""
    if age < FLASH_HOLD:
        return 1.0
    return max(0.0, 1 - (age - FLASH_HOLD) / (FLASH - FLASH_HOLD)) ** 2


class Ticker(Mode):
    id = "ticker"
    title = "Ticker"
    description = "Stocks and crypto prices"
    glyph = ""
    actions = (("next", "Next"),)             # from the list to each symbol by itself, large, and back to the list
    settings = (
        Setting("symbols", "Symbols", "text", "AAPL, MSFT, ^GSPC, BTC-USD", placeholder="AAPL, SAP.DE, BTC-USD",
                hint="Up to twenty Yahoo Finance symbols: shares (SAP.DE for other exchanges), indices (^GSPC), "
                     "currency pairs (EURUSD=X) and crypto (BTC-USD). Five fit on a page. With more, the pages turn "
                     "by themselves with the direct drawing firmware, and with Next on DeepCool's own."),
        Setting("range", "Chart", "choice", "1d", RANGES),
        Setting("refresh", "Refresh every", "choice", "30", (("15", "15 minutes"), ("30", "30 minutes"), ("60", "1 hour")),
                hint="On DeepCool's own firmware, where a closed market causes no new writes. With the direct drawing "
                     "firmware the prices are asked for every minute while a market is open, and one that changed "
                     "lights up green or red. Prices come from Yahoo Finance and can be delayed."),
        Setting("page", "Turn the page every", "choice", "10",
                (("5", "5 seconds"), ("10", "10 seconds"), ("20", "20 seconds"), ("60", "1 minute")),
                hint="With more than five symbols and the direct drawing firmware."),
        Setting("next_key", "Key for the next symbol", "shortcut", "Ctrl+Alt+PgDown", action="next",
                hint="Next shows one symbol at a time, large and with its chart, and after the last one the list "
                     "again. (On DeepCool's own firmware it goes through the list's pages first.) The key works "
                     "whatever window is in front, while the Ticker is on the cooler. Empty: no key."),
    )

    def __init__(self, values=None):
        super().__init__(values)
        self._next = 0.0
        self._drawn_on = False                    # the cooler was drawn on when the feed was last asked
        self._shown = None
        self._quotes: list[Quote | str] = []      # the last answer, to draw again when another symbol is asked for
        self._view = 0                            # 0: the list (on DeepCool's firmware: its first page, and so on
                                                  # through its pages); after that the nth one found, by itself
        self._stepped = False                     # Next was asked for: draw now, from what is known
        self._apiece = False                      # the feed has to be asked for each symbol by itself
        self._down = ""                           # what the status says while the feed does not answer
        # drawn pictures
        self._live = False                        # the feed is asked every minute: somewhere they trade
        self._moved: float | None = None          # when an answer last had another price than the one before
        self._page = 0                            # which five of the list
        self._page_since: float | None = None     # ... and since when (None: the list is not what is shown)
        self._seen: dict[str, Quote] = {}         # what the screen last showed of each symbol
        self._flash: tuple[dict[str, int], float] | None = None    # the prices that changed, up or down, and when
        self._turn: tuple[Image.Image, float] | None = None        # the page that slides out, since when
        self._look = None                         # what the picture below shows
        self._picture: Image.Image | None = None  # ... the picture
        self._lit: Image.Image | None = None      # ... and the same with the changed prices lit
        self._sent: Image.Image | None = None     # the picture that stands on the cooler, when nothing moves
        self.placeholder = ("Ticker", "Add symbols in the settings on the right.")

    def act(self, action: str) -> None:
        if action == "next":
            self._view, self._stepped = self._view + 1, True

    def _load(self, symbols: list[str]) -> list[Quote | str]:
        if not self._apiece:
            try:
                return fetch_all(symbols, self.values["range"])
            except NoBatch:
                self._apiece = True
        return [fetch(s, self.values["range"]) or s for s in symbols]

    def _pace(self, quotes: list[Quote | str], before: list[Quote | str], clock: float) -> float:
        """Drawn pictures: seconds until the feed is asked again, by whether anybody trades."""
        was = {q.symbol: q.price_text for q in before if isinstance(q, Quote)}
        if any(isinstance(q, Quote) and was.get(q.symbol, q.price_text) != q.price_text for q in quotes):
            self._moved = clock
        now = time.time()
        self._live = any(isinstance(q, Quote) and q.trading(now) for q in quotes) or \
            (self._moved is not None and clock - self._moved < MOVED)
        each = LIVE_SECONDS if self._live else CLOSED_SECONDS
        return max(each, APIECE_SECONDS * len(quotes)) if self._apiece else each

    async def frame(self):
        symbols = parse_symbols(self.values["symbols"])
        if not symbols:
            self.status, self.tick = "No symbols set", None
            return None
        stepped, self._stepped = self._stepped, False
        clock = time.monotonic()
        if self.direct != self._drawn_on:                 # the cooler was found (after the first picture, as a rule)
            self._drawn_on, self._next = self.direct, 0.0     # or lost: how often the feed is asked goes by it
        moving = self.direct and (self._flash is not None or self._turn is not None)
        if clock >= self._next and not moving:            # (a price that fades or a page that turns is not held up)
            try:
                quotes = await asyncio.to_thread(self._load, symbols)
            except OSError as e:
                self.status = self._down = f"Price feed unreachable ({type(e).__name__})"
                self._next = time.monotonic() + RETRY_SECONDS
                if not self.direct and not stepped:
                    return None
            else:
                wait = self._pace(quotes, self._quotes, clock) if self.direct else int(self.values["refresh"]) * 60
                self._quotes, self._next, self._down = quotes, time.monotonic() + wait, ""
        elif not stepped and not self.direct:
            return None
        quotes = self._quotes
        found = [q for q in quotes if isinstance(q, Quote)]
        if not found:
            self.tick = None
            if not self._down:
                self.status = "None of the symbols were found"
                self.placeholder = ("Symbols not found", "Use Yahoo Finance symbols, e.g. AAPL, SAP.DE, ^GSPC or BTC-USD.")
            return None
        label = dict(RANGES)[self.values["range"]]
        pages = [quotes[i:i + PAGE] for i in range(0, len(quotes), PAGE)]
        lists = 1 if self.direct else len(pages)          # drawn pictures turn the pages by themselves
        self._view %= lists + len(found) if len(quotes) > 1 else 1      # (one symbol is shown by itself as it is)
        single = self._view >= lists or len(quotes) == 1
        clock = time.monotonic()
        if single:
            page, self._page_since = None, None
            shown = [found[self._view - lists]] if len(quotes) > 1 else list(found)
            status = f"{shown[0].symbol} {shown[0].change_text}" + (f" · {self._view - lists + 1} of {len(found)}" if len(quotes) > 1 else "")
        else:
            if not self.direct:
                self._page = self._view
            elif self._page_since is None:
                self._page_since = clock
            elif len(pages) > 1 and not moving and clock - self._page_since >= int(self.values["page"]) \
                    and self._picture is not None:
                self._turn, self._page, self._page_since = (self._picture, clock), self._page + 1, clock
            self._page %= len(pages)
            page, shown = (self._page, len(pages)), pages[self._page]
            status = " · ".join(f"{q.symbol} {q.change_text}" for q in shown if isinstance(q, Quote))
            status += f" · page {self._page + 1} of {len(pages)}" if len(pages) > 1 else ""
        self.status = self._down or status                # (the last prices stay up while the feed is away)
        # only what is visible: the printed numbers and the chart's points at display precision
        key = (label, page, tuple(q if isinstance(q, str) else (q.symbol, q.name, q.price_text, q.change_text,
                                                                 tuple(round(c, q.decimals) for c in q.closes)) for q in shown))
        if self.direct:
            self._shown = None
            return await self._drawn(key, shown, label, page, single, stepped, clock)
        self._look, self._picture, self._lit, self._sent, self._flash, self._turn, self.tick = None, None, None, None, None, None, None
        if key == self._shown:
            return None
        self._shown = key
        return render_single(shown[0], label) if single else render_list(shown, label, page)

    async def _drawn(self, key, shown: list[Quote | str], label: str, page, single: bool, stepped: bool,
                     clock: float) -> Image.Image | None:
        """The page as it is now, when the last picture showed something else; while a price is lit or a
        page slides in, a picture of that."""
        if stepped:
            self._flash, self._turn = None, None          # another view: nothing of the last one moves on in it
        changed = {}
        for q in shown:
            if isinstance(q, Quote):
                before = self._seen.get(q.symbol)
                if before is not None and before.price_text != q.price_text:
                    changed[q.symbol] = 1 if q.price > before.price else -1
                self._seen[q.symbol] = q
        if changed and not stepped:
            self._flash = (changed, clock)

        def draw(lit=None) -> Image.Image:
            return render_single(shown[0], label, self._live, lit) if single else render_list(shown, label, page, self._live, lit)

        look = (key, self._live)
        if look != self._look:
            self._look, self._picture, self._lit = look, await asyncio.to_thread(draw), None
        picture = self._picture
        if self._flash is not None:
            lit, since = self._flash
            light = glow(clock - since)
            if light <= 0:
                self._flash, self._lit = None, None
            else:
                if self._lit is None:
                    self._lit = await asyncio.to_thread(draw, lit)
                picture = Image.blend(self._picture, self._lit, light)
        if self._turn is not None:
            old, since = self._turn
            done = (clock - since) / TURN
            if done >= 1:
                self._turn = None
            else:
                picture = turn_page(old, picture, done)
        self.tick = TURN_TICK if self._turn is not None else FLASH_TICK if self._flash is not None else None
        if picture is self._sent:
            return None
        self._sent = picture if picture is self._picture else None
        return picture
