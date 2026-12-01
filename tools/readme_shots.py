"""The README's pictures of what the modes draw on the cooler, as a cooler with the direct drawing firmware
gets them (480 x 640).

    python tools/readme_shots.py [name ...]          (all of them, into docs/modes, or the named ones)

They are made from invented data: nobody's usage, sessions, account, calendar, music, photo or game, and a
football match between two clubs that are not, with crests drawn here. Two are from public feeds, as they
are when this runs: the Ticker's prices (Yahoo) and the NBA's scores (ESPN). No cooler is touched. The window's own picture (docs/screenshot.png) is the app's:

    deephack --config <a copy of the settings> --screenshot docs/screenshot.png --screenshot-after 16
"""
from __future__ import annotations

import asyncio
import io
import math
import random
import sys
import time
import traceback
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "docs" / "modes"
TODAY = date(2026, 11, 29)
SHOTS = {}


def shot(fn):
    SHOTS[fn.__name__] = fn
    return fn


def cover() -> bytes:
    """An album cover of nobody's: a low sun over water."""
    size = 640
    img = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(img)
    top, mid = (38, 22, 84), (236, 96, 88)
    horizon = round(size * 0.62)
    for y in range(horizon):
        k = (y / horizon) ** 1.6
        d.line([0, y, size, y], fill=tuple(round(a + (b - a) * k) for a, b in zip(top, mid)))
    d.ellipse([size / 2 - 130, horizon - 190, size / 2 + 130, horizon + 70], fill=(255, 214, 120))
    for y in range(horizon, size):
        k = (y - horizon) / (size - horizon)
        d.line([0, y, size, y], fill=tuple(round(a + (b - a) * k) for a, b in zip((70, 40, 110), (18, 14, 44))))
    rnd = random.Random(7)
    for i in range(14):
        y = horizon + 8 + i * 17
        width = 150 - i * 6 + rnd.randint(-20, 20)
        d.rounded_rectangle([size / 2 - width, y, size / 2 + width, y + 5], radius=3, fill=(255, 196, 120))
    out = io.BytesIO()
    img.filter(ImageFilter.GaussianBlur(0.6)).save(out, "JPEG", quality=92)
    return out.getvalue()


@shot
def now_playing():
    from deephack.modes import now_playing as np
    track = np.Track("Paper Lanterns", "The Tide Tables", "Harbour Lights", cover())
    return np.render_track(track, "full", progress=(83, 214, True))


@shot
def weather():
    from deephack.modes import weather as w
    data = {"current": {"is_day": 1, "weather_code": 2, "temperature_2m": 17.4, "apparent_temperature": 16.2},
            "daily": {"time": [(TODAY + timedelta(days=i)).isoformat() for i in range(4)], "weather_code": [2, 61, 3, 0],
                      "temperature_2m_max": [18.2, 16.1, 15.4, 17.8], "temperature_2m_min": [11.3, 12.0, 10.2, 9.6]}}
    return w.render_weather("Lisbon", data, "celsius")


@shot
def calendar():
    from deephack.modes import agenda as a
    now = datetime(2026, 11, 30, 9, 37, 20).astimezone()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)

    def ev(title, start, hours, where="", cal=0, add=0):
        begin = day + timedelta(days=add, hours=start)
        return a.Event(title, begin, begin + timedelta(hours=hours), False, where, cal)
    events = [ev("Design review", 10, 1, "Room 4"), ev("Lunch with Mara", 12.5, 1, "Café Luso", 1), ev("Sprint planning", 14, 1.5),
              ev("Dentist", 17.25, 0.75, "", 2), ev("Team breakfast", 8.5, 1, "Kitchen", 0, 1)]
    return a.render_calendar(events, now, True)


@shot
def nba():
    from deephack.modes import nba as n
    mode = n.Nba({"team": "all"})
    mode.direct = True
    return asyncio.run(mode.frame())


@shot
def claude_code():
    from deephack.modes import claude_usage as cu
    now = time.time()
    rnd = random.Random(4)
    hours = [0] * 24
    for h in range(8, 15):
        hours[h] = rnd.randint(20_000, 160_000)
    totals = {"input": 41_230, "output": 512_877, "cache_read": 386_412_905, "cache_write": 9_870_112, "requests": 2_314,
              "hours": hours, "models": {"claude-fable-5-2": 400_000, "claude-opus-5-5": 112_877}, "sessions": 6}
    limits = {"five_hour": (43, now + 2 * 3600), "seven_day": (67, now + 3 * 86400)}
    trail = [rnd.randint(300_000, 3_400_000) if i % 7 else 0 for i in range(30)]
    trail[-1] = 1_423_560
    S = cu.Session                                                       # noqa: N806
    sessions = [S("1", "orchard-api", "busy", now - 151), S("2", "tide-tables", "busy", now - 3725),
                S("3", "paper-kites", "waiting", now - 320, "input needed"), S("4", "x", "idle", now - 900)]
    return cu.render_live(limits, totals, sessions, trail, {"burn": 1_423_560, "burn_out": 4_120}, now, 3.4, now - 700)


@shot
def claude_pet():
    from deephack.modes import tamagotchi as tg
    now = time.time()
    return tg.render_frame(1, {"five_hour": (43, now + 2 * 3600), "seven_day": (67, now + 3 * 86400)}, "working")


@shot
def scene():
    from deephack.modes import scene as sc
    mode = sc.Scene({"weather": "clear", "time": "night", "skyline": "tokyo"})
    mode.direct = True
    best = None
    for _ in range(400):                       # until a car or two is in the picture
        picture = asyncio.run(mode.frame())
        if picture is not None:
            best = picture
            if mode._look and len(mode._look[1]) >= 2:
                break
        time.sleep(0.05)
    return best


@shot
def visualizer():
    from deephack.modes import visualizer as v
    rnd = random.Random(11)
    heights = []
    for i in range(v.BANDS):
        x = i / (v.BANDS - 1)
        shape = (0.92 * math.exp(-((x - 0.08) / 0.16) ** 2) + 0.55 * math.exp(-((x - 0.45) / 0.2) ** 2)
                 + 0.3 * math.exp(-((x - 0.85) / 0.12) ** 2))
        heights.append(round(v.REACH * min(1.0, shape * rnd.uniform(0.7, 1.05) + 0.04)))
    marks = [min(v.REACH, h + rnd.randint(6, 46)) for h in heights]
    palette = next(iter(v.PALETTES))
    grounds = v.bar_grounds(palette)
    return v.render_bars(grounds[len(grounds) * 2 // 3], palette, heights, marks)


@shot
def countdown():
    from deephack.modes import countdown as cd
    return cd.render_ticking("Christmas", datetime(2026, 12, 25), False, 25 * 86400 + 9 * 3600 + 41 * 60 + 7, "christmas", 3.2)


@shot
def ticker():
    from deephack.modes import ticker as tk
    symbols = ["AAPL", "MSFT", "^GSPC", "BTC-USD", "EURUSD=X", "NVDA", "SAP.DE", "ETH-USD", "^GDAXI", "TSLA"]
    quotes = tk.fetch_all(symbols, "1d")
    pages = [quotes[i:i + tk.PAGE] for i in range(0, len(quotes), tk.PAGE)]
    moved = quotes[3]                                                    # a price that has just changed, lit
    lit = {} if isinstance(moved, str) else {moved.symbol: 1 if moved.change_pct >= 0 else -1}
    return tk.render_list(pages[0], "Today", (0, len(pages)), live=True, lit=lit)


@shot
def system():
    from deephack.modes import system as s
    now = time.time()
    rnd = random.Random(3)
    readings, cpu, gpu, load, gload = [], 52.0, 61.0, 30.0, 70.0
    for i in range(300, -1, -1):
        burst = 18 if 90 < i < 170 else 0
        load = max(4, min(100, load + rnd.uniform(-9, 9) + (burst - (load - 28)) * 0.08))
        gload = max(20, min(100, gload + rnd.uniform(-6, 6) + (72 - gload) * 0.1))
        cpu += (44 + load * 0.3 - cpu) * 0.12 + rnd.uniform(-0.5, 0.5)
        gpu += (48 + gload * 0.22 - gpu) * 0.1 + rnd.uniform(-0.4, 0.4)
        readings.append(s.Reading(now - i, round(cpu, 1), round(load), round(38 + load * 1.1), round(gpu, 1), round(gload),
                                  round(60 + gload * 2.1), 47.0 + rnd.uniform(-0.3, 0.3), 15_040, 32_000,
                                  (("PUMP", 3310 + rnd.randint(-15, 15)), ("CPU FAN", 1180 + rnd.randint(-20, 20)),
                                   ("CPU OPT", 590 + rnd.randint(-10, 10)))))
    return s.render_system(readings, now, 300, True)


def heatmap() -> list:
    """Four months of somebody's contributions: busy weekdays, quiet weekends, a week away."""
    rnd = random.Random(21)
    day = TODAY - timedelta(days=17 * 7 + (TODAY.weekday() + 1) % 7)
    weeks, week = [], []
    while day <= TODAY:
        away = date(2026, 9, 14) <= day <= date(2026, 9, 22)
        count = 0 if away else max(0, round(rnd.gauss(6, 5))) if day.weekday() < 5 else rnd.choice((0, 0, 0, 1, 3))
        level = ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")[min(4, 1 + count // 4) if count else 0]
        week.append({"date": day.isoformat(), "contributionCount": count, "contributionLevel": level})
        if day.weekday() == 5:                 # a week runs Sunday to Saturday
            weeks.append({"contributionDays": week})
            week = []
        day += timedelta(days=1)
    if week:
        weeks.append({"contributionDays": week})
    return weeks


def face() -> Image.Image:
    """An avatar of nobody's: a mirrored pattern, as GitHub gives an account without a picture."""
    rnd = random.Random(5)
    img = Image.new("RGB", (120, 120), (236, 238, 242))
    d = ImageDraw.Draw(img)
    for row in range(5):
        for col in range(3):
            if rnd.random() < 0.55:
                for c in (col, 4 - col):
                    d.rectangle([10 + c * 20, 10 + row * 20, 29 + c * 20, 29 + row * 20], fill=(104, 168, 132))
    return img


@shot
def github():
    from deephack.modes import github as g
    now = datetime(2026, 11, 29, 12, 0, 40, tzinfo=timezone.utc)
    at = lambda seconds: now - timedelta(seconds=seconds)  # noqa: E731
    weeks = heatmap()
    total = sum(d["contributionCount"] for w in weeks for d in w["contributionDays"]) + 1210
    answer = {"data": {
        "user": {"login": "octocat", "avatarUrl": "", "pullRequests": {"totalCount": 0, "nodes": []},
                 "contributionsCollection": {"contributionCalendar": {"totalContributions": total, "weeks": weeks}}},
        "repository": {"nameWithOwner": "octo/app", "pullRequests": {"totalCount": 0, "nodes": []},
                       "defaultBranchRef": {"name": "main", "target": {"messageHeadline": "", "committedDate": "2026-11-29T11:58:00Z",
                                                                       "statusCheckRollup": {"state": "PENDING"}}}},
    }}
    C = g.Check                                                          # noqa: N806
    checks = (C("lint", "passed", at(95), at(60)), C("tests (windows-latest)", "running", at(95), None),
              C("tests (ubuntu-latest)", "passed", at(95), at(12)), C("package", "queued", None, None))
    repo = g.Repo("octo/app", "main", "Read the tiles in one pass instead of two", at(100), "PENDING", checks)
    return g.render_github(g.Snapshot(**{**g.parse(answer, True).__dict__, "repo": repo}), face(), TODAY, now)


def crest(colour: tuple, second: tuple, striped: bool) -> Image.Image:
    """A club's crest of nobody's: a shield in two colours, striped or with a band and a star."""
    size = 500
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shield = [(70, 40), (430, 40), (430, 270), (250, 470), (70, 270)]
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).polygon(shield, fill=255)
    inside = Image.new("RGBA", (size, size), colour + (255,))
    d = ImageDraw.Draw(inside)
    if striped:
        for x in range(70, 430, 90):
            d.rectangle([x + 45, 0, x + 89, size], fill=second + (255,))
        d.rectangle([0, 40, size, 150], fill=colour + (255,))
        d.ellipse([210, 62, 290, 142], fill=second + (255,))
    else:
        d.polygon([(70, 300), (430, 120), (430, 210), (70, 390)], fill=second + (255,))
        points = [(250 + r * math.sin(a * math.pi / 5), 130 - r * math.cos(a * math.pi / 5)) for a, r in zip(range(10), (62, 26) * 5)]
        d.polygon(points, fill=second + (255,))
    img.paste(inside, (0, 0), mask)
    ImageDraw.Draw(img).line(shield + shield[:1], fill=(244, 244, 248, 255), width=14, joint="curve")
    return img


@shot
def sports_live():
    """A football match that is on. The clubs, their crests and the scorers are invented."""
    import tempfile

    from deephack.modes import nba as n
    from deephack.modes.leagues import BY_KEY
    league = BY_KEY["eng.1"]
    folder = Path(tempfile.mkdtemp())
    logos = folder / "cache" / "".join(ch for ch in league.key if ch.isalnum())
    logos.mkdir(parents=True)
    crest((24, 92, 160), (250, 250, 252), True).save(logos / "har.png")
    crest((176, 30, 46), (250, 204, 80), False).save(logos / "lan.png")
    home = n.Side("HAR", "2", False, None, "7-3-2", (), "185ca0")
    away = n.Side("LAN", "1", False, None, "5-4-3", (), "b01e2e")
    goals = (("home", "12'", "A. Harrow", ""), ("away", "31'", "B. Linden", "pen"), ("home", "58'", "C. Marsh", ""))
    game = n.Game(datetime.now().astimezone() - timedelta(hours=1.4), "in", "67'", 2, away, home, "67'", None, "1", league,
                  "STATUS_SECOND_HALF", goals)
    real, n.config_dir = n.config_dir, lambda: folder                    # (where the mode keeps its logos)
    try:
        return n.render_live("HAR", game)
    finally:
        n.config_dir = real


def ridge(d: ImageDraw.ImageDraw, size: tuple, base: float, height: float, colour: tuple, rnd: random.Random) -> None:
    """A line of hills across a picture: `base` is where it stands, `height` how far its peaks rise."""
    width, bottom = size
    waves = [(rnd.uniform(0.6, 1.4) * k, rnd.uniform(0, math.tau), 1 / k) for k in (1, 2, 3, 5, 8, 13)]
    points = [(0, bottom)]
    for x in range(0, width + 8, 8):
        lift = sum(amp * math.sin(x / width * math.tau * freq + phase) for freq, phase, amp in waves)
        points.append((x, base - height * (0.5 + 0.24 * lift)))
    d.polygon(points + [(width, bottom)], fill=colour)


def landscape() -> Image.Image:
    """A photograph of nowhere: hills over a lake after sunset."""
    width, height = 1200, 1600
    rnd = random.Random(12)
    img = Image.new("RGB", (width, height))
    d = ImageDraw.Draw(img)
    shore = round(height * 0.66)
    sky = ((22, 30, 70), (96, 74, 128), (236, 132, 96), (255, 206, 138))
    for y in range(shore):
        k = (y / shore) ** 1.3 * (len(sky) - 1)
        a, b = sky[min(int(k), len(sky) - 2)], sky[min(int(k), len(sky) - 2) + 1]
        d.line([0, y, width, y], fill=tuple(round(p + (q - p) * (k - min(int(k), len(sky) - 2))) for p, q in zip(a, b)))
    for _ in range(90):                                                  # the first stars, high up
        x, y = rnd.randint(0, width), rnd.randint(0, round(shore * 0.4))
        d.ellipse([x, y, x + 2, y + 2], fill=(236, 232, 250))
    glow = Image.new("RGB", (width, height))
    ImageDraw.Draw(glow).ellipse([width * 0.62 - 260, shore - 330, width * 0.62 + 260, shore + 190], fill=(255, 226, 170))
    img = Image.composite(glow, img, glow.convert("L").filter(ImageFilter.GaussianBlur(90)).point(lambda v: round(v * 0.75)))
    d = ImageDraw.Draw(img)
    for base, rise, colour in ((shore + 10, 520, (112, 86, 138)), (shore + 10, 360, (76, 62, 112)), (shore + 10, 230, (44, 40, 78)),
                               (shore + 12, 120, (22, 22, 46))):
        ridge(d, (width, shore + 12), base, rise, colour, rnd)
    water = img.crop((0, shore - (height - shore), width, shore)).transpose(Image.FLIP_TOP_BOTTOM).filter(ImageFilter.GaussianBlur(5))
    img.paste(Image.blend(water, Image.new("RGB", water.size, (14, 16, 40)), 0.42), (0, shore))
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(140):                                                 # light on the ripples
        y = rnd.randint(shore + 6, height - 4)
        x, length = rnd.randint(0, width), rnd.randint(30, 160)
        d.line([x, y, x + length, y], fill=(255, 220, 170, rnd.randint(10, 46)), width=2)
    return img.filter(ImageFilter.GaussianBlur(0.8))


@shot
def photo_frame():
    from deephack.modes import photo_frame as pf
    return pf.render_photo(landscape(), "auto")


def box_art() -> Image.Image:
    """The cover of a game that is not: a lighthouse over a night sea, and its name."""
    from deephack import render
    width, height = 600, 900
    rnd = random.Random(9)
    img = Image.new("RGB", (width, height))
    d = ImageDraw.Draw(img)
    sea = round(height * 0.7)
    for y in range(height):
        k = y / height
        d.line([0, y, width, y], fill=tuple(round(a + (b - a) * k) for a, b in zip((10, 16, 44), (16, 78, 96))))
    for _ in range(120):
        x, y = rnd.randint(0, width), rnd.randint(0, sea - 120)
        d.point((x, y), fill=(220, 226, 250))
    beam = Image.new("RGB", (width, height))
    ImageDraw.Draw(beam).polygon([(372, 332), (-200, 180), (-200, 420)], fill=(255, 236, 170))
    img = Image.composite(beam, img, beam.convert("L").filter(ImageFilter.GaussianBlur(18)).point(lambda v: round(v * 0.5)))
    d = ImageDraw.Draw(img)
    d.rectangle([0, sea, width, height], fill=(8, 22, 44))
    for i in range(11):                                                  # the light on the water
        y = sea + 14 + i * 16
        reach = 150 - i * 11 + rnd.randint(-14, 14)
        d.rounded_rectangle([372 - reach, y, 372 + reach, y + 4], radius=2, fill=(92, 120, 130))
    d.polygon([(250, sea + 6), (300, sea - 50), (470, sea - 64), (560, sea + 6)], fill=(6, 10, 22))      # the rock
    d.polygon([(346, sea - 58), (356, 350), (388, 350), (398, sea - 58)], fill=(232, 232, 238))          # the tower
    for y in range(400, sea - 60, 84):
        d.polygon([(354 - (y - 350) * 0.03, y), (390 + (y - 350) * 0.03, y), (391 + (y - 310) * 0.03, y + 40),
                   (353 - (y - 310) * 0.03, y + 40)], fill=(190, 44, 52))
    d.rectangle([350, 318, 394, 350], fill=(255, 236, 170))
    d.polygon([(344, 318), (372, 286), (400, 318)], fill=(190, 44, 52))
    title = render.font(render.BOLD, 76)
    for i, word in enumerate(("LANTERN", "TIDES")):
        d.text((width / 2, 70 + i * 82), word, font=title, fill=(250, 244, 226), anchor="ma")
    d.text((width / 2, height - 54), "A GAME THAT DOES NOT EXIST", font=render.font(render.SEMIBOLD, 20), fill=(150, 176, 190), anchor="ma")
    return img


@shot
def game_cover():
    from deephack.modes import game_cover as gc
    page = gc.render_cover("Lantern Tides", box_art(), "full", strip=True)
    return gc.draw_strip(page, gc.Reading(time.time(), cpu_temp=64, cpu_load=36, gpu_temp=71, gpu_load=98)).whole


def main() -> int:
    wanted = sys.argv[1:] or list(SHOTS)
    OUT.mkdir(parents=True, exist_ok=True)
    failed = 0
    for name in wanted:
        try:
            path = OUT / f"{name}.png"
            SHOTS[name]().convert("RGB").save(path, optimize=True)
            print(f"{name}: {path.stat().st_size // 1024} KB")
        except Exception:                      # one that fails says so, and the others are still made
            traceback.print_exc()
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
