"""GitHub: your contribution heatmap, open pull requests and the CI status of a repository.

Everything comes from one GraphQL request per refresh. GitHub's GraphQL API needs a token; deephack
stores none. It borrows the GitHub CLI's: `gh auth token --user <account>` (gh keeps it in the Windows
credential store), then the GH_TOKEN / GITHUB_TOKEN environment variables. With several accounts
signed in to gh, the account in the settings picks the token, without switching gh's active account.

On DeepCool's own firmware the image only shows absolute dates, never "2 hours ago", so a refresh that
finds nothing new costs no flash write.

With the direct drawing firmware (`direct`, set by the engine) a picture costs nothing, and a build is
followed as it runs (issue #36): the repository is looked at every minute, and every twenty seconds while
its default branch builds; the card shows the time the build has taken, counting, and each job with its
state as it finishes; at the end it is green or red for a while, and the pump head's lights with it. One
request a look, which costs one of the 5000 points an hour GitHub gives a token. Times are relative
there ("2 hours ago"), and counted on GitHub's clock (the `Date` of its answer), not the PC's.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from PIL import Image, ImageDraw, ImageOps

from .. import light, render
from ..config import config_dir
from ..render import H, W
from .base import Mode, Setting

API = "https://api.github.com/graphql"
AVATAR_HOST = "avatars.githubusercontent.com"
WEEKS = 17
RETRY_SECONDS = 120
CI_WATCH_SECONDS = 180        # while a build runs, look again this soon
# Drawn pictures
RUN_WATCH_SECONDS = 20        # ... while a build runs
LOOK_SECONDS = 60             # ... and otherwise: a build is to be seen soon after it starts
RESULT_SECONDS = 90           # a build that ended this short a while ago still fills the card, green or red
JOB_ROWS = 5                  # jobs the card has room for
ASK_WAIT = 0.02               # seconds a frame waits for an answer that is under way before it draws without it
LIGHT_POWER, LIGHT_FADE = 0.7, 0.8    # the pump head's lights for a build: how bright, and the seconds they take to change
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

QUERY = """
query($login: String!, $owner: String!, $name: String!, $hasRepo: Boolean!, $jobs: Boolean!) {
  user(login: $login) {
    login avatarUrl(size: 128)
    contributionsCollection { contributionCalendar { totalContributions
      weeks { contributionDays { date contributionCount contributionLevel } } } }
    pullRequests(states: OPEN, first: 5, orderBy: {field: UPDATED_AT, direction: DESC}) { totalCount nodes { ...pr } }
  }
  repository(owner: $owner, name: $name) @include(if: $hasRepo) {
    nameWithOwner
    defaultBranchRef { name target { ... on Commit { messageHeadline committedDate statusCheckRollup { state
      contexts(first: 30) @include(if: $jobs) { nodes { __typename
        ... on CheckRun { name status conclusion startedAt completedAt }
        ... on StatusContext { context state createdAt } } } } } } }
    pullRequests(states: OPEN, first: 3, orderBy: {field: UPDATED_AT, direction: DESC}) { totalCount nodes { ...pr } }
  }
}
fragment pr on PullRequest {
  number title isDraft repository { nameWithOwner } author { login }
  commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }
}
"""

BG_TOP, BG_BOTTOM = (16, 21, 29), (9, 12, 17)
CARD = (255, 255, 255, 13)
TEXT, MUTED, DIM = (230, 237, 243), (139, 148, 158), (84, 92, 102)
LEVELS = {"NONE": (28, 33, 41), "FIRST_QUARTILE": (14, 68, 41), "SECOND_QUARTILE": (0, 109, 50),
          "THIRD_QUARTILE": (38, 166, 65), "FOURTH_QUARTILE": (57, 211, 83)}
GREEN, RED, AMBER = (63, 185, 80), (248, 81, 73), (210, 153, 34)
STATES = {   # statusCheckRollup.state -> (label, colour)
    "SUCCESS": ("passing", GREEN), "FAILURE": ("failing", RED), "ERROR": ("failing", RED),
    "PENDING": ("running", AMBER), "EXPECTED": ("waiting", AMBER), None: ("no checks", DIM),
}


class AuthError(RuntimeError):
    pass


def gh_token(account: str = "") -> str | None:
    """A GitHub token from the GitHub CLI (for `account` if given) or the environment; never stored."""
    def gh(*args):
        try:
            out = subprocess.run(["gh", "auth", "token", "--hostname", "github.com", *args], capture_output=True,
                                 text=True, timeout=10, creationflags=_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return None                         # gh not installed
        return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else None

    if account:
        token = gh("--user", account)
        if token:
            return token
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or gh()


def graphql(token: str, query: str, variables: dict) -> dict:
    req = urllib.request.Request(API, json.dumps({"query": query, "variables": variables}).encode(),
                                 {"Authorization": f"bearer {token}", "User-Agent": "deephack", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            out = json.load(r)
            when = getattr(r, "headers", None) and r.headers.get("Date")
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise AuthError("GitHub refused the token") from e
        raise
    if not out.get("data") and out.get("errors"):
        raise ValueError(out["errors"][0].get("message", "GraphQL error"))
    if when and isinstance(out, dict):
        out["date"] = when                     # GitHub's clock, for what is counted from its times (see `skew`)
    return out


def skew(out: dict, now: datetime) -> float:
    """Seconds GitHub's clock is ahead of `now`, the PC's, by the date of its answer; 0 when it has none."""
    try:
        return (parsedate_to_datetime(out["date"]) - now).total_seconds()
    except (KeyError, TypeError, ValueError):
        return 0.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class PullRequest:
    number: int
    title: str
    repo: str
    author: str
    draft: bool
    state: str | None          # statusCheckRollup of its last commit


@dataclass(frozen=True)
class Check:
    """One job of a build (a check run), or a status another service reports for the commit."""
    name: str
    state: str                 # "queued", "running", "passed", "failed" or "skipped"
    started: datetime | None
    ended: datetime | None


@dataclass(frozen=True)
class Repo:
    name: str
    branch: str
    headline: str
    committed: datetime | None
    state: str | None
    checks: tuple[Check, ...] = ()     # of the default branch's last commit; asked for by drawn pictures only

    @property
    def building(self) -> bool:
        return any(c.state in ("queued", "running") for c in self.checks) or self.state in ("PENDING", "EXPECTED")

    @property
    def ended(self) -> datetime | None:
        """When the last of its checks ended, once none runs any more."""
        ends = [c.ended for c in self.checks if c.ended]
        return max(ends) if ends and not self.building else None

    def span(self, now: datetime) -> float | None:
        """Seconds the build has taken: until `now` while it runs, and until its last check ended after that."""
        starts = [c.started for c in self.checks if c.started]
        end = now if self.building else self.ended
        return max(0.0, (end - min(starts)).total_seconds()) if starts and end else None

    def watched(self, now: datetime) -> bool:
        """A build to follow: one that runs, or one that ended a moment ago."""
        if not self.checks:
            return False
        return self.building or (self.ended is not None and (now - self.ended).total_seconds() < RESULT_SECONDS)

    @property
    def failed(self) -> bool:
        return self.state in ("FAILURE", "ERROR") or any(c.state == "failed" for c in self.checks)


@dataclass(frozen=True)
class Snapshot:
    login: str
    avatar_url: str
    total: int
    days: tuple[tuple[date, int, str], ...]     # (day, contributions, level), oldest first
    prs: tuple[PullRequest, ...]
    pr_total: int
    repo: Repo | None
    repo_missing: bool = False


def _rollup(node) -> str | None:
    try:
        return node["commits"]["nodes"][-1]["commit"]["statusCheckRollup"]["state"]
    except (KeyError, IndexError, TypeError):
        return None


def _time(text) -> datetime | None:
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None


def _check(node: dict) -> Check | None:
    kind = node.get("__typename")
    if kind == "CheckRun":
        status, conclusion = node.get("status"), node.get("conclusion")
        if status == "COMPLETED":
            state = "passed" if conclusion in ("SUCCESS", "NEUTRAL") else "skipped" if conclusion in ("SKIPPED", "STALE") else "failed"
        else:
            state = "running" if status == "IN_PROGRESS" else "queued"
        return Check(str(node.get("name") or "check"), state, _time(node.get("startedAt")), _time(node.get("completedAt")))
    if kind == "StatusContext":
        state = {"SUCCESS": "passed", "FAILURE": "failed", "ERROR": "failed", "PENDING": "running"}.get(node.get("state"), "queued")
        return Check(str(node.get("context") or "status"), state, _time(node.get("createdAt")), None)
    return None


def _checks(rollup: dict) -> tuple[Check, ...]:
    nodes = ((rollup.get("contexts") or {}).get("nodes")) or []
    return tuple(c for c in (_check(n) for n in nodes if isinstance(n, dict)) if c is not None)


def _prs(conn) -> tuple[tuple[PullRequest, ...], int]:
    nodes = (conn or {}).get("nodes") or []
    prs = tuple(PullRequest(n["number"], n["title"], (n.get("repository") or {}).get("nameWithOwner", ""),
                            (n.get("author") or {}).get("login", "ghost"), bool(n.get("isDraft")), _rollup(n))
                for n in nodes if n)
    return prs, int((conn or {}).get("totalCount") or len(prs))


def parse(out: dict, has_repo: bool) -> Snapshot:
    data = out.get("data") or {}
    user = data.get("user")
    if not user:
        raise ValueError("GitHub user not found")
    calendar = user["contributionsCollection"]["contributionCalendar"]
    days = tuple((date.fromisoformat(d["date"]), int(d["contributionCount"]), d.get("contributionLevel") or "NONE")
                 for w in calendar["weeks"] for d in w["contributionDays"])
    repo, missing = None, False
    prs, pr_total = _prs(user.get("pullRequests"))
    if has_repo:
        r = data.get("repository")
        if r is None:
            missing = True
        else:
            target = ((r.get("defaultBranchRef") or {}).get("target")) or {}
            committed, rollup = target.get("committedDate"), target.get("statusCheckRollup") or {}
            repo = Repo(r["nameWithOwner"], (r.get("defaultBranchRef") or {}).get("name", ""), target.get("messageHeadline", ""),
                        datetime.fromisoformat(committed.replace("Z", "+00:00")).astimezone() if committed else None,
                        rollup.get("state"), _checks(rollup))
            prs, pr_total = _prs(r.get("pullRequests"))
    return Snapshot(user["login"], user.get("avatarUrl", ""), int(calendar["totalContributions"]), days, prs, pr_total, repo, missing)


def streak(days: tuple[tuple[date, int, str], ...], today: date) -> int:
    """Days in a row with contributions, up to today (or yesterday, while today is still empty)."""
    counts = {d: n for d, n, _ in days}
    day = today if counts.get(today) else today - timedelta(days=1)
    n = 0
    while counts.get(day):
        n, day = n + 1, day - timedelta(days=1)
    return n


def avatar(url: str) -> Image.Image | None:
    if not url or AVATAR_HOST not in url:
        return None
    cache = config_dir() / "cache" / "github"
    path = cache / (hashlib.sha1(url.encode()).hexdigest()[:16] + ".png")
    try:
        if not path.exists():
            req = urllib.request.Request(url, headers={"User-Agent": "deephack"})
            with urllib.request.urlopen(req, timeout=12) as r:
                data = r.read(2_000_000)
            cache.mkdir(parents=True, exist_ok=True)
            Image.open(io.BytesIO(data)).convert("RGB").save(path)
        return Image.open(path).convert("RGB")
    except (OSError, ValueError):
        return None


def ago(then: datetime, now: datetime) -> str:
    """How long ago `then` was, in words, for a picture that may be drawn again when the words change."""
    minutes = int((now - then).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    days = hours // 24
    if days < 30:
        return "yesterday" if days == 1 else f"{days} days ago"
    return then.astimezone().strftime("%d %b %Y")


def stopwatch(seconds: float) -> str:
    minutes, seconds = divmod(int(max(0.0, seconds)), 60)
    return f"{minutes // 60}:{minutes % 60:02d}:{seconds:02d}" if minutes >= 60 else f"{minutes}:{seconds:02d}"


def build_lights(repo: Repo, now: datetime) -> list | None:
    """The pump head's 14 lights for a build that is followed (firmware patch 16): amber up both sides, as
    far as its jobs are done, while it runs; all of them green or red for a build that ended. None: there
    is no such build, and the lights are the page's edge, as the engine picks them."""
    if not repo.watched(now):
        return None
    if repo.building:
        done = sum(c.state not in ("queued", "running") for c in repo.checks) / len(repo.checks)
        side = light.meter(max(1 / light.SIDE, done), [AMBER] * light.SIDE, LIGHT_POWER)
        return light.arrange(side, side)
    return [light.led(RED if repo.failed else GREEN, LIGHT_POWER)] * light.LIGHTS


# ------------------------------------------------------------------ drawing
def _card(img: Image.Image, box, fill=CARD) -> ImageDraw.ImageDraw:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius=14, fill=fill)
    img.alpha_composite(layer)
    return ImageDraw.Draw(img)


def _pill(d: ImageDraw.ImageDraw, right: float, cy: float, text: str, colour) -> float:
    """Returns where it begins, for what stands to the left of it."""
    fnt = render.font(render.SEMIBOLD, 17)
    tw = d.textlength(text, font=fnt)
    d.rounded_rectangle([right - tw - 34, cy - 14, right, cy + 14], radius=14, fill=tuple(round(c * 0.25) for c in colour))
    d.ellipse([right - tw - 24, cy - 4, right - tw - 16, cy + 4], fill=colour)
    d.text((right - 11, cy), text, font=fnt, fill=colour, anchor="rm")
    return right - tw - 34


JOB_ORDER = {"running": 0, "failed": 1, "queued": 2, "passed": 3, "skipped": 4}


def _job_rows(d: ImageDraw.ImageDraw, checks: tuple[Check, ...], now: datetime, top: int) -> None:
    """A row for each job of a build: a dot for its state, its name, and how long it took or has taken so far."""
    rows = list(checks)
    if len(rows) > JOB_ROWS:                       # not room for all: what runs and what failed first
        rows = sorted(rows, key=lambda c: JOB_ORDER[c.state])[:JOB_ROWS - 1]
    name_font, time_font = render.font(render.REGULAR, 17), render.font(render.SEMIBOLD, 16)
    for i, c in enumerate(rows):
        cy = top + i * 30 + 15
        colour = {"passed": GREEN, "failed": RED, "running": AMBER}.get(c.state, DIM)
        if c.state == "running" and c.started and int((now - c.started).total_seconds()) % 2:
            d.ellipse([40, cy - 6, 52, cy + 6], outline=colour, width=3)      # it blinks, a second on and one off
        else:
            d.ellipse([40, cy - 6, 52, cy + 6], fill=colour)
        timed, end = c.state in ("running", "passed", "failed"), now if c.state == "running" else c.ended
        took = stopwatch((end - c.started).total_seconds()) if timed and c.started and end else "" if timed else c.state
        d.text((W - 38, cy), took, font=time_font, fill=TEXT if c.state == "running" else MUTED if c.ended else DIM, anchor="rm")
        room = W - 38 - 66 - d.textlength(took, font=time_font) - 12
        d.text((66, cy), render.fit(d, c.name, name_font, room), font=name_font,
               fill=TEXT if c.state in ("running", "failed") else MUTED, anchor="lm")
    if len(checks) > len(rows):
        rest = [c for c in checks if c not in rows]
        said = ", ".join(f"{n} {state}" for state in JOB_ORDER if (n := sum(c.state == state for c in rest)))
        d.text((66, top + len(rows) * 30 + 15), f"and {said}", font=name_font, fill=DIM, anchor="lm")


def _heatmap(d: ImageDraw.ImageDraw, days, today: date, top: int) -> int:
    """The last WEEKS weeks, a column per week (Sunday on top), month names above. Returns the bottom."""
    cell, gap = 22, 4
    start = today - timedelta(days=(today.weekday() + 1) % 7 + 7 * (WEEKS - 1))     # a Sunday
    by_day = {day: level for day, _, level in days}
    left = (W - (WEEKS * (cell + gap) - gap)) // 2
    small = render.font(render.REGULAR, 15)
    last_month, last_label = start.month, -9
    for week in range(WEEKS):
        first = start + timedelta(days=7 * week)
        starts_month = first.month != last_month or (week == 0 and first.day <= 7)
        last_month = first.month
        if starts_month and week - last_label >= 3 and week < WEEKS - 1:    # never two names side by side
            d.text((left + week * (cell + gap), top), first.strftime("%b"), font=small, fill=MUTED, anchor="lt")
            last_label = week
        for row in range(7):
            day = first + timedelta(days=row)
            if day > today:
                continue
            x, y = left + week * (cell + gap), top + 24 + row * (cell + gap)
            d.rounded_rectangle([x, y, x + cell, y + cell], radius=5, fill=LEVELS.get(by_day.get(day, "NONE"), LEVELS["NONE"]))
            if day == today:
                d.rounded_rectangle([x - 2, y - 2, x + cell + 2, y + cell + 2], radius=6, outline=TEXT, width=2)
    return top + 24 + 7 * (cell + gap) - gap


def _pr_rows(img: Image.Image, prs, top: int, rows: int, show_repo: bool) -> None:
    d = ImageDraw.Draw(img)
    title_font, sub_font = render.font(render.SEMIBOLD, 20), render.font(render.REGULAR, 16)
    if not prs:
        d.text((W / 2, top + 30), "No open pull requests", font=render.font(render.REGULAR, 19), fill=MUTED, anchor="mm")
        return
    for i, pr in enumerate(prs[:rows]):
        y = top + i * 52
        _, colour = STATES.get(pr.state, STATES[None])
        d.ellipse([34, y + 9, 46, y + 21], fill=DIM if pr.draft else colour)
        number = f"#{pr.number}"
        d.text((60, y + 15), number, font=sub_font, fill=MUTED, anchor="lm")
        x = 60 + d.textlength(number, font=sub_font) + 8
        d.text((x, y + 15), render.fit(d, pr.title, title_font, W - 36 - x), font=title_font, fill=TEXT, anchor="lm")
        where = pr.repo if show_repo else f"by {pr.author}"
        d.text((60, y + 38), where + ("  ·  draft" if pr.draft else ""), font=sub_font, fill=DIM, anchor="lm")


def render_github(snap: Snapshot, face: Image.Image | None, today: date, now: datetime | None = None) -> Image.Image:
    """`now`: the time, for a picture that is drawn (and drawn again when it is out of date): times are
    said from it ("2 hours ago"), and a build that runs or just ended has its jobs under it and the
    seconds it has taken. Without it, the picture a cooler stores: dates, and a build's state in a word."""
    img = render.vertical_gradient(BG_TOP, BG_BOTTOM).convert("RGBA")
    d = ImageDraw.Draw(img)

    # who
    x = 28
    if face is not None:
        size = 60
        mask = Image.new("L", (size * 4, size * 4), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size * 4 - 1, size * 4 - 1], fill=255)
        img.paste(ImageOps.fit(face, (size, size), Image.LANCZOS), (x, 24), mask.resize((size, size), Image.LANCZOS))
        x += size + 16
    d.text((x, 38), snap.login, font=render.font(render.BOLD, 28), fill=TEXT, anchor="lm")
    d.text((x, 70), f"{snap.total:,} contributions in the last year".replace(",", " "), font=render.font(render.REGULAR, 18),
           fill=MUTED, anchor="lm")

    bottom = _heatmap(d, snap.days, today, 104)
    counts = {day: n for day, n, _ in snap.days}
    week_start = today - timedelta(days=(today.weekday() + 1) % 7)
    this_week = sum(n for day, n in counts.items() if week_start <= day <= today)
    run = streak(snap.days, today)
    stats = f"{counts.get(today, 0)} today  ·  {this_week} this week" + (f"  ·  {run} day streak" if run > 1 else "")
    d.text((W / 2, bottom + 22), stats, font=render.font(render.SEMIBOLD, 18), fill=MUTED, anchor="mm")

    small = render.font(render.BOLD, 15)
    y = bottom + 50
    if snap.repo is not None or snap.repo_missing:
        r = snap.repo
        watched = now is not None and r is not None and r.watched(now)
        jobs = min(len(r.checks), JOB_ROWS) if watched else 0
        height = 92 + (jobs * 30 + 14 if jobs else 0)
        label, colour = STATES.get(r.state, STATES[None]) if r is not None else ("", DIM)
        if watched:
            took = r.span(now)
            label, colour = ("running", AMBER) if r.building else ("failed", RED) if r.failed else ("passed", GREEN)
            label += f" {stopwatch(took)}" if took is not None else ""
        dd = _card(img, [20, y, W - 20, y + height], colour + (34,) if watched and not r.building else CARD)
        if r is None:
            dd.text((40, y + 46), "Repository not found", font=render.font(render.SEMIBOLD, 20), fill=MUTED, anchor="lm")
        else:
            left = _pill(dd, W - 36, y + 28, label, colour)
            name_font = render.font(render.SEMIBOLD, 21)
            dd.text((38, y + 28), render.fit(dd, r.name, name_font, min(W - 220, left - 38 - 12)), font=name_font, fill=TEXT, anchor="lm")
            when = "" if not r.committed else ago(r.committed, now) if now is not None else r.committed.strftime("%d %b %H:%M")
            sub = render.font(render.REGULAR, 17)
            dd.text((W - 38, y + 64), when, font=sub, fill=DIM, anchor="rm")
            headline_w = W - 76 - (dd.textlength(when, font=sub) + 14 if when else 0)
            dd.text((38, y + 64), render.fit(dd, f"{r.branch}: {r.headline}", sub, headline_w), font=sub, fill=MUTED, anchor="lm")
            if jobs:
                dd.line([38, y + 88, W - 38, y + 88], fill=(44, 50, 60), width=1)
                _job_rows(dd, r.checks, now, y + 96)
        y += height + 18
    rows = (H - 20 - (y + 26)) // 52 if now is not None else max(1, (H - 20 - (y + 26)) // 52)
    if rows >= 1:                                  # (a build with many jobs leaves the pull requests no room)
        title = "OPEN PULL REQUESTS" if snap.repo is not None else "YOUR OPEN PULL REQUESTS"
        d = ImageDraw.Draw(img)
        d.text((28, y + 6), title, font=small, fill=MUTED, anchor="lm")
        if snap.pr_total:
            d.text((W - 28, y + 6), str(snap.pr_total), font=small, fill=MUTED, anchor="rm")
        _pr_rows(img, snap.prs, y + 26, rows, show_repo=snap.repo is None)
    return img.convert("RGB")


class GitHub(Mode):
    id = "github"
    title = "GitHub"
    description = "Contributions, PRs and CI"
    glyph = ""
    claims = "CI running or failing"
    settings = (
        Setting("account", "Account", "text", "", placeholder="your GitHub user name",
                hint="Its contribution heatmap. The token comes from the GitHub CLI (run gh auth login once); "
                     "deephack stores none. Empty: the account gh is signed in with."),
        Setting("repo", "Repository", "text", "", placeholder="owner/name",
                hint="Its CI status and open pull requests. Empty: your own open pull requests."),
        Setting("refresh", "Refresh every", "choice", "30", (("15", "15 minutes"), ("30", "30 minutes"), ("60", "1 hour")),
                hint="On DeepCool's own firmware: redrawn only when something changed; while a build runs it is "
                     "checked every few minutes. With the direct drawing firmware it is looked at every minute, and "
                     "a build of the repository is followed as it runs: the time it has taken, each job as it "
                     "finishes, and green or red at the end, on the pump head's lights too."),
    )

    def __init__(self, values=None):
        super().__init__(values)
        self._next = 0.0
        self._drawn_on = False                    # the cooler was drawn on when GitHub was last asked
        self._shown = None
        self._token: str | None = None
        self._login: str = ""
        self._snap: Snapshot | None = None        # the last answer, and the account's picture
        self._face: Image.Image | None = None
        self._down = ""                           # what the status says while GitHub does not answer
        self._skew = 0.0                          # seconds GitHub's clock is ahead of the PC's
        self._look = None                         # drawn pictures: what the last one showed
        self._asking: asyncio.Future | None = None    # ... and the look at GitHub that is under way (see _asked)
        self.placeholder = ("GitHub", "Fetching…")

    def _load(self) -> tuple[Snapshot, Image.Image | None]:
        account = self.values["account"].strip().lstrip("@")
        if self._token is None:
            self._token = gh_token(account)
            if self._token is None:
                raise AuthError("No GitHub token: run gh auth login")
        if not account and not self._login:
            self._login = graphql(self._token, "{ viewer { login } }", {})["data"]["viewer"]["login"]
        login = account or self._login
        owner, _, name = self.values["repo"].strip().strip("/").partition("/")
        has_repo = bool(owner and name)
        out = graphql(self._token, QUERY, {"login": login, "owner": owner, "name": name, "hasRepo": has_repo,
                                           "jobs": self.direct})
        self._skew = skew(out, _now())
        snap = parse(out, has_repo)
        return snap, avatar(snap.avatar_url)

    async def _asked(self) -> tuple[Snapshot, Image.Image | None] | None:
        """GitHub's answer, when a look was due and it has come; else None. Raises what `_load` does.

        A cooler that stores waits for it. Drawn pictures do not: a look takes a second or two, and the
        seconds of a build are to go on counting meanwhile, so it is asked beside the drawing and taken
        up at the frame it has come by. (Only the first one is waited for: there is nothing to draw yet.)"""
        due = time.monotonic() >= self._next
        if not self.direct:
            return await asyncio.to_thread(self._load) if due else None
        if self._asking is not None and self._asking.cancelled():
            self._asking = None                           # its loop went away under it: asked again
        if self._asking is None:
            if not due:
                return None
            self._asking = asyncio.ensure_future(asyncio.to_thread(self._load))
        await asyncio.wait({self._asking}, timeout=None if self._snap is None else ASK_WAIT)
        if not self._asking.done():
            return None
        asking, self._asking = self._asking, None
        return asking.result()

    async def close(self) -> None:
        if self._asking is not None:
            self._asking.cancel()

    async def frame(self):
        if self.direct != self._drawn_on:                 # the cooler was found (after the first picture, as a rule)
            self._drawn_on, self._next = self.direct, 0.0     # or lost: what GitHub is asked, and how often, goes by it
        try:
            answer = await self._asked()
        except AuthError as e:
            self._token, self._snap, self.tick, self.lights = None, None, None, None
            self.status, self.placeholder = str(e), ("GitHub", "Sign in with the GitHub CLI: gh auth login")
            self._next = time.monotonic() + RETRY_SECONDS
            return None
        except (OSError, ValueError, KeyError, TypeError) as e:
            self.status = self._down = f"GitHub unreachable ({e})" if isinstance(e, OSError) else f"GitHub: {e}"
            self._next = time.monotonic() + RETRY_SECONDS
            if not self.direct:
                return None                               # (a build that is followed goes on counting meanwhile)
        else:
            if answer is not None:
                (self._snap, self._face), self._down = answer, ""
                building = bool(self._snap.repo and self._snap.repo.building)
                self._next = time.monotonic() + (
                    (RUN_WATCH_SECONDS if building else LOOK_SECONDS) if self.direct else
                    (CI_WATCH_SECONDS if building else int(self.values["refresh"]) * 60))
            elif not self.direct:
                return None
        snap = self._snap
        if snap is None:
            return None
        repo, now = snap.repo, _now() + timedelta(seconds=self._skew)
        state = repo.state if repo else None
        watched = bool(self.direct and repo and repo.watched(now))
        self.active = state in ("PENDING", "EXPECTED", "FAILURE", "ERROR") or watched
        label = "running" if watched and repo.building else STATES.get(state, STATES[None])[0]
        named = f"{repo.name} {label} · " if repo else ("repository not found · " if snap.repo_missing else "")
        self.status = self._down or f"{named}{snap.pr_total} open PR{'s' if snap.pr_total != 1 else ''}"
        if not self.direct:
            self._look, self.tick, self.lights = None, None, None
            key = (snap, date.today())
            if key == self._shown:
                return None
            self._shown = key
            return await asyncio.to_thread(render_github, snap, self._face, date.today())
        self._shown = None
        took = repo.span(now) if watched and repo.building else None
        self.tick = None if took is None else max(0.02, 1.01 - took % 1)     # called again when the next second begins
        self.lights, self.lights_fade = (build_lights(repo, now), LIGHT_FADE) if watched else (None, None)
        # what the picture says, and nothing finer: the words for how long ago, the seconds of a build
        look = (snap, date.today(), ago(repo.committed, now) if repo and repo.committed else None,
                watched and (repo.building, -1 if took is None else int(took)))
        if look == self._look:
            return None
        self._look = look
        return await asyncio.to_thread(render_github, snap, self._face, date.today(), now)
