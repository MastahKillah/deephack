import asyncio
import io
import json
import subprocess
import threading
import urllib.error
from datetime import date, datetime, timedelta, timezone

import pytest

from deephack import device, light
from deephack.modes import github as g

TODAY = date(2026, 11, 19)


def _days(n=371):
    start = TODAY - timedelta(days=n - 1)
    weeks, week = [], []
    for i in range(n):
        day = start + timedelta(days=i)
        count = (i * 7) % 5 if i % 3 else 0
        week.append({"date": day.isoformat(), "contributionCount": count,
                     "contributionLevel": ("NONE", "FIRST_QUARTILE", "SECOND_QUARTILE", "THIRD_QUARTILE", "FOURTH_QUARTILE")[min(count, 4)]})
        if day.weekday() == 5:            # a week runs Sunday to Saturday
            weeks.append({"contributionDays": week})
            week = []
    if week:
        weeks.append({"contributionDays": week})
    return weeks


def _pr(number, title, state="SUCCESS", draft=False, repo="octo/app"):
    rollup = {"state": state} if state else None
    return {"number": number, "title": title, "isDraft": draft, "repository": {"nameWithOwner": repo},
            "author": {"login": "octocat"}, "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}


RESPONSE = {"data": {
    "user": {"login": "octocat", "avatarUrl": "https://avatars.githubusercontent.com/u/1?s=128",
             "contributionsCollection": {"contributionCalendar": {"totalContributions": 812, "weeks": _days()}},
             "pullRequests": {"totalCount": 7, "nodes": [_pr(5, "Mine", None), _pr(4, "Also mine", "PENDING", draft=True)]}},
    "repository": {"nameWithOwner": "octo/app",
                   "defaultBranchRef": {"name": "main", "target": {"messageHeadline": "Fix the thing",
                                                                   "committedDate": "2026-11-19T11:53:23Z",
                                                                   "statusCheckRollup": {"state": "FAILURE"}}},
                   "pullRequests": {"totalCount": 1, "nodes": [_pr(12, "Repo PR", "PENDING")]}},
}}


def test_parse_with_and_without_a_repository():
    snap = g.parse(RESPONSE, True)
    assert snap.login == "octocat" and snap.total == 812 and snap.days[-1][0] == TODAY
    assert snap.repo.name == "octo/app" and snap.repo.state == "FAILURE" and snap.repo.headline == "Fix the thing"
    assert snap.prs == (g.PullRequest(12, "Repo PR", "octo/app", "octocat", False, "PENDING"),) and snap.pr_total == 1
    mine = g.parse(RESPONSE, False)
    assert mine.repo is None and mine.pr_total == 7 and mine.prs[0].state is None and mine.prs[1].draft
    missing = g.parse({"data": {**RESPONSE["data"], "repository": None}, "errors": [{"type": "NOT_FOUND"}]}, True)
    assert missing.repo is None and missing.repo_missing
    with pytest.raises(ValueError):
        g.parse({"data": {"user": None}}, False)


def test_streak():
    days = tuple((TODAY - timedelta(days=i), n, "") for i, n in enumerate((3, 1, 2, 0, 5)))
    assert g.streak(days, TODAY) == 3
    assert g.streak(((TODAY, 0, ""),) + days[1:], TODAY) == 2          # today still empty: counts up to yesterday
    assert g.streak(((TODAY, 0, ""), (TODAY - timedelta(days=1), 0, "")), TODAY) == 0


def test_render():
    for snap in (g.parse(RESPONSE, True), g.parse(RESPONSE, False),
                 g.parse({"data": {**RESPONSE["data"], "repository": None}}, True)):
        img = g.render_github(snap, None, TODAY)
        assert img.size == (device.WIDTH, device.HEIGHT) and img.mode == "RGB"


def test_token_from_the_cli_for_the_account(monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append(args[3:])
        ok = "--user" not in args or args[-1] == "me"
        return subprocess.CompletedProcess(args, 0 if ok else 1, stdout="tok-" + (args[-1] if "--user" in args else "active") if ok else "")

    monkeypatch.setattr(g.subprocess, "run", run)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert g.gh_token("me") == "tok-me"
    assert g.gh_token("someone-else") == "tok-active"                # not signed in to gh: the active account
    monkeypatch.setenv("GH_TOKEN", "from-env")
    assert g.gh_token("someone-else") == "from-env"
    assert calls[0] == ["--hostname", "github.com", "--user", "me"]

    def missing(args, **kwargs):
        raise FileNotFoundError("gh")

    monkeypatch.setattr(g.subprocess, "run", missing)
    monkeypatch.delenv("GH_TOKEN")
    assert g.gh_token("me") is None


def test_graphql_errors(monkeypatch):
    def refuse(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Bad credentials", {}, io.BytesIO(b""))

    monkeypatch.setattr(g.urllib.request, "urlopen", refuse)
    with pytest.raises(g.AuthError):
        g.graphql("t", "{ viewer { login } }", {})

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(g.urllib.request, "urlopen", lambda req, timeout: Reply(json.dumps({"errors": [{"message": "nope"}]}).encode()))
    with pytest.raises(ValueError, match="nope"):
        g.graphql("t", "{ viewer { login } }", {})


def test_mode_redraws_only_on_change_and_watches_running_builds(monkeypatch):
    snap = g.parse(RESPONSE, True)
    m = g.GitHub({"account": "octocat", "repo": "octo/app"})
    monkeypatch.setattr(m, "_load", lambda: (snap, None))
    monkeypatch.setattr(g, "render_github", lambda snap, face, today, now=None: ("image", snap.repo.state, now))
    clock = [0.0]
    monkeypatch.setattr(g.time, "monotonic", lambda: clock[0])
    assert asyncio.run(m.frame()) == ("image", "FAILURE", None) and m.active      # failing CI: Auto may show it
    assert m.status == "octo/app failing · 1 open PR"
    assert m._next == 30 * 60
    clock[0] = m._next
    assert asyncio.run(m.frame()) is None                                 # nothing new, no write
    running = g.Snapshot(**{**snap.__dict__, "repo": g.Repo("octo/app", "main", "x", None, "PENDING")})
    monkeypatch.setattr(m, "_load", lambda: (running, None))
    clock[0] = m._next
    assert asyncio.run(m.frame()) == ("image", "PENDING", None) and m._next == clock[0] + g.CI_WATCH_SECONDS
    assert m.status == "octo/app running · 1 open PR" and m.tick is None and m.lights is None
    clock[0] = m._next - 1
    assert asyncio.run(m.frame()) is None                                 # ... and between two looks, nothing


def test_mode_without_a_token(monkeypatch):
    monkeypatch.setattr(g, "gh_token", lambda account: None)
    m = g.GitHub({})
    assert asyncio.run(m.frame()) is None
    assert m.status.startswith("No GitHub token") and "gh auth login" in m.placeholder[1]


# ------------------------------------------------------------------ a build that is followed (drawn pictures)
NOON = datetime(2026, 11, 19, 12, 0, 0, tzinfo=timezone.utc)


def at(seconds: float) -> datetime:
    return NOON + timedelta(seconds=seconds)


def stamp(seconds: float | None) -> str | None:
    return None if seconds is None else at(seconds).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(name, status, conclusion=None, started=0, completed=None) -> dict:
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion,
            "startedAt": stamp(started), "completedAt": stamp(completed)}


def answer(state, nodes=None, headline="Fix the thing") -> dict:
    """GitHub's answer with this state of the default branch's last commit, and these checks when they were asked for."""
    rollup = None if state is None else {"state": state, **({} if nodes is None else {"contexts": {"nodes": nodes}})}
    target = {"messageHeadline": headline, "committedDate": stamp(-30), "statusCheckRollup": rollup}
    repo = {**RESPONSE["data"]["repository"], "defaultBranchRef": {"name": "main", "target": target}}
    return {"data": {**RESPONSE["data"], "repository": repo}}


def test_the_checks_of_the_last_commit_are_read_with_their_state_and_times():
    nodes = [run("lint", "COMPLETED", "SUCCESS", 0, 35), run("tests", "IN_PROGRESS", None, 5), run("package", "QUEUED", None, None),
             run("docs", "COMPLETED", "SKIPPED", 40, 40), run("deploy", "COMPLETED", "CANCELLED", 0, 50), run("notes", "COMPLETED", "NEUTRAL", 0, 1),
             run("gate", "WAITING", None, None), {"__typename": "StatusContext", "context": "ci/other", "state": "PENDING", "createdAt": stamp(2)},
             {"__typename": "StatusContext", "context": "ci/coverage", "state": "ERROR", "createdAt": stamp(3)},
             {"__typename": "Something", "name": "new"}, None]
    repo = g.parse(answer("PENDING", nodes), True).repo
    assert [(c.name, c.state) for c in repo.checks] == [
        ("lint", "passed"), ("tests", "running"), ("package", "queued"), ("docs", "skipped"), ("deploy", "failed"), ("notes", "passed"),
        ("gate", "queued"), ("ci/other", "running"), ("ci/coverage", "failed")]
    assert repo.checks[0] == g.Check("lint", "passed", at(0), at(35)) and repo.checks[2].started is None
    assert repo.building and repo.failed and repo.ended is None and repo.span(at(61.5)) == 61.5 and repo.watched(at(9999))
    assert g.parse(answer("PENDING"), True).repo.checks == () == g.parse(answer(None), True).repo.checks    # not asked for: none


def test_a_build_runs_until_its_last_check_ended_and_is_followed_a_while_longer():
    done = g.parse(answer("SUCCESS", [run("lint", "COMPLETED", "SUCCESS", 0, 35), run("tests", "COMPLETED", "SUCCESS", 5, 162)]), True).repo
    assert not done.building and not done.failed and done.ended == at(162) and done.span(at(9999)) == 162
    assert done.watched(at(162 + g.RESULT_SECONDS - 1)) and not done.watched(at(162 + g.RESULT_SECONDS))
    late = g.parse(answer("FAILURE", [run("lint", "COMPLETED", "FAILURE", 0, 35), run("tests", "IN_PROGRESS", None, 5)]), True).repo
    assert late.building and late.failed                      # GitHub says failed as soon as one did: the others run on
    assert g.Repo("o/a", "main", "x", None, "PENDING").building and not g.Repo("o/a", "main", "x", None, "PENDING").watched(at(0))
    waiting = g.parse(answer("PENDING", [run("tests", "QUEUED", None, None)]), True).repo
    assert waiting.building and waiting.span(at(5)) is None and waiting.watched(at(5))
    assert g.Repo("o/a", "main", "x", None, "SUCCESS", (g.Check("old", "passed", None, None),)).ended is None


def test_times_in_words_and_on_githubs_clock():
    said = [g.ago(NOON, NOON + timedelta(seconds=s)) for s in (-5, 59, 60, 3599, 3600, 7200, 86399, 86400, 2 * 86400, 29 * 86400)]
    assert said == ["just now", "just now", "1 min ago", "59 min ago", "1 hour ago", "2 hours ago", "23 hours ago", "yesterday",
                    "2 days ago", "29 days ago"]
    assert g.ago(NOON, NOON + timedelta(days=30)) == NOON.astimezone().strftime("%d %b %Y")
    assert [g.stopwatch(s) for s in (-3, 0, 59.9, 60, 754, 3600, 3725)] == ["0:00", "0:00", "0:59", "1:00", "12:34", "1:00:00", "1:02:05"]
    assert g.skew({"date": "Thu, 19 Nov 2026 12:00:42 GMT"}, NOON) == 42 and g.skew({"date": "Thu, 19 Nov 2026 11:59:00 GMT"}, NOON) == -60
    assert g.skew({}, NOON) == 0 and g.skew({"date": "soon"}, NOON) == 0 and g.skew({"date": None}, NOON) == 0


def test_the_answers_date_is_kept_for_the_clock(monkeypatch):
    class Reply(io.BytesIO):
        headers = {"Date": "Thu, 19 Nov 2026 12:00:42 GMT"}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(g.urllib.request, "urlopen", lambda req, timeout: Reply(json.dumps({"data": {"viewer": {"login": "me"}}}).encode()))
    assert g.graphql("t", "{ viewer { login } }", {}) == {"data": {"viewer": {"login": "me"}}, "date": "Thu, 19 Nov 2026 12:00:42 GMT"}


def test_render_a_build_that_is_followed():
    def picture(state, nodes, now, headline="Fix the thing"):
        return g.render_github(g.parse(answer(state, nodes, headline), True), None, TODAY, now)

    running = [run("lint", "COMPLETED", "SUCCESS", 0, 35), run("tests", "IN_PROGRESS", None, 0), run("package", "QUEUED", None, None)]
    stored = g.render_github(g.parse(answer("PENDING"), True), None, TODAY)
    one, two, three = (picture("PENDING", running, at(seconds)) for seconds in (60, 61, 62))
    assert one.size == stored.size == (device.WIDTH, device.HEIGHT) and one.mode == "RGB"
    assert len({p.tobytes() for p in (stored, one, two, three)}) == 4            # the seconds count, and it is not the stored one
    above = (0, 0, device.WIDTH, 350)                                             # who, the heatmap, the counts
    assert one.crop(above).tobytes() == stored.crop(above).tobytes() == two.crop(above).tobytes()
    assert one.getpixel((46, 497)) != two.getpixel((46, 497))                     # the dot of the job that runs blinks
    assert one.getpixel((46, 467)) == two.getpixel((46, 467)) == g.GREEN          # ... and the one that passed is green
    passed = [run("lint", "COMPLETED", "SUCCESS", 0, 35), run("tests", "COMPLETED", "SUCCESS", 0, 100)]
    failed = [run("lint", "COMPLETED", "SUCCESS", 0, 35), run("tests", "COMPLETED", "FAILURE", 0, 100)]
    green, red = picture("SUCCESS", passed, at(110)).getpixel((30, 400)), picture("FAILURE", failed, at(110)).getpixel((30, 400))
    plain = picture("SUCCESS", passed, at(100 + g.RESULT_SECONDS)).getpixel((30, 400))        # its while is over
    assert green[1] > green[0] + 10 and green[1] > plain[1] + 10 and red[0] > red[1] + 10 and red[0] > plain[0] + 10
    assert picture("SUCCESS", passed, at(100 + g.RESULT_SECONDS)).tobytes() != picture("SUCCESS", passed, at(4000)).tobytes()   # "1 hour ago"
    many = [run(f"job {i}", "IN_PROGRESS" if i % 2 else "COMPLETED", None if i % 2 else "SUCCESS", 0, None if i % 2 else 20) for i in range(30)]
    assert picture("PENDING", many, at(60)).size == (device.WIDTH, device.HEIGHT)
    assert picture("PENDING", [run("x" * 300, "IN_PROGRESS")], at(4000), "y" * 300).size == (device.WIDTH, device.HEIGHT)
    assert picture("PENDING", [run("tests", "QUEUED", None, None)], at(60)).size == (device.WIDTH, device.HEIGHT)


def test_the_lights_fill_as_the_jobs_finish_and_are_green_or_red_at_the_end():
    def lights(state, nodes, now):
        return g.build_lights(g.parse(answer(state, nodes), True).repo, now)

    amber, dark = light.led(g.AMBER, g.LIGHT_POWER), (0, 0, 0)
    jobs = [run("a", "COMPLETED", "SUCCESS", 0, 9), run("b", "COMPLETED", "FAILURE", 0, 9), run("c", "IN_PROGRESS"), run("d", "QUEUED")]
    half = lights("PENDING", jobs, at(60))
    assert len(half) == light.LIGHTS and half[:3] == [amber] * 3 and half[4:7] == [dark] * 3 and half == half[::-1]   # both sides alike
    assert lights("PENDING", jobs[2:], at(60))[:2] == [amber, dark]               # none done yet: one light, not none
    done = [run("a", "COMPLETED", "SUCCESS", 0, 9), run("b", "COMPLETED", "SUCCESS", 0, 50)]
    assert lights("SUCCESS", done, at(60)) == [light.led(g.GREEN, g.LIGHT_POWER)] * light.LIGHTS
    assert lights("FAILURE", jobs[:2], at(60)) == [light.led(g.RED, g.LIGHT_POWER)] * light.LIGHTS
    assert lights("SUCCESS", done, at(50 + g.RESULT_SECONDS)) is None and lights("SUCCESS", None, at(60)) is None


class Watch:
    """A GitHub mode on a cooler that is drawn on (or one that stores, `direct=False`), with the clocks and
    GitHub's answers set by hand."""

    def __init__(self, monkeypatch, direct=True):
        self.at, self.asked, self.reply = 0.0, [], answer("SUCCESS", [])
        monkeypatch.setattr(g, "time", self)
        monkeypatch.setattr(g, "ASK_WAIT", None)             # every answer is waited for: a frame here has its own loop
        monkeypatch.setattr(g, "_now", lambda: at(self.at))
        monkeypatch.setattr(g, "gh_token", lambda account: "token")
        monkeypatch.setattr(g, "avatar", lambda url: None)
        monkeypatch.setattr(g, "graphql", self.graphql)
        monkeypatch.setattr(g, "render_github", lambda snap, face, today, now=None: (snap.repo.state, now))
        self.mode = g.GitHub({"account": "octocat", "repo": "octo/app", "refresh": "15"})
        self.mode.direct = direct

    def monotonic(self) -> float:
        return 500.0 + self.at

    def graphql(self, token, query, variables):
        self.asked.append((self.at, variables["jobs"]))
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def frame(self, at_seconds: float):
        self.at = at_seconds
        return asyncio.run(self.mode.frame())


def test_drawn_a_build_is_followed_from_its_start_to_green(monkeypatch):
    w = Watch(monkeypatch)
    m = w.mode
    assert w.frame(0) == ("SUCCESS", at(0)) and w.asked == [(0, True)] and not m.active       # the jobs are asked for
    assert m.status == "octo/app passing · 1 open PR" and m.tick is None and m.lights is None
    assert w.frame(20) is None and w.frame(29) is None and len(w.asked) == 1                    # "just now" all the while
    w.reply = answer("PENDING", [run("lint", "IN_PROGRESS", None, 58), run("tests", "QUEUED", None, None)], "A new commit")
    assert w.frame(60.2) == ("PENDING", at(60.2)) and len(w.asked) == 2                         # looked at every minute
    assert m.active and m.status == "octo/app running · 1 open PR"
    assert m.tick == pytest.approx(0.81) and m.lights[:2] == [light.led(g.AMBER, g.LIGHT_POWER), (0, 0, 0)]
    assert w.frame(60.6) is None                                                                # the same second
    assert w.frame(61.01) == ("PENDING", at(61.01)) and m.tick == pytest.approx(1.0)            # ... and the next one
    assert w.frame(62.01) is not None and w.frame(79.01) is not None and len(w.asked) == 2
    w.reply = answer("PENDING", [run("lint", "COMPLETED", "SUCCESS", 58, 75), run("tests", "IN_PROGRESS", None, 76)], "A new commit")
    assert w.frame(80.21) is not None and w.asked[-1] == (80.21, True) and len(w.asked) == 3    # every twenty seconds meanwhile
    assert m.lights[:4] == [light.led(g.AMBER, g.LIGHT_POWER)] * 3 + [light.led(g.AMBER, g.LIGHT_POWER * 0.5)]
    w.reply = answer("SUCCESS", [run("lint", "COMPLETED", "SUCCESS", 58, 75), run("tests", "COMPLETED", "SUCCESS", 76, 95)], "A new commit")
    assert w.frame(100.3) == ("SUCCESS", at(100.3)) and len(w.asked) == 4
    assert m.active and m.tick is None and m.status == "octo/app passing · 1 open PR"           # green, for a while: Auto keeps it up
    assert m.lights == [light.led(g.GREEN, g.LIGHT_POWER)] * light.LIGHTS and m.lights_fade == g.LIGHT_FADE
    assert w.frame(101) is None and w.frame(149) is None                                        # nothing counts any more
    assert w.frame(160.4) is not None and len(w.asked) == 5                                     # every minute again ("3 min ago" by now)
    assert w.frame(95 + g.RESULT_SECONDS) == ("SUCCESS", at(95 + g.RESULT_SECONDS))             # its while is over: the page as ever
    assert not m.active and m.lights is None
    assert w.frame(60 + 2 * 3600) == ("SUCCESS", at(60 + 2 * 3600))                             # "2 hours ago" now, not "1 hour ago"


def test_drawn_a_build_that_fails_is_red_and_stays_claimed(monkeypatch):
    w = Watch(monkeypatch)
    m = w.mode
    w.reply = answer("FAILURE", [run("lint", "COMPLETED", "FAILURE", 0, 20), run("tests", "IN_PROGRESS", None, 0)])
    assert w.frame(30) == ("FAILURE", at(30)) and m.status == "octo/app running · 1 open PR" and m.tick is not None   # the rest runs on
    w.reply = answer("FAILURE", [run("lint", "COMPLETED", "FAILURE", 0, 20), run("tests", "COMPLETED", "SUCCESS", 0, 45)])
    assert w.frame(50) is not None and m.lights == [light.led(g.RED, g.LIGHT_POWER)] * light.LIGHTS and m.tick is None
    assert m.status == "octo/app failing · 1 open PR"
    assert w.frame(45 + g.RESULT_SECONDS) is not None and m.lights is None and m.active        # failing: Auto may go on showing it


def test_drawn_the_seconds_are_githubs_and_a_build_counts_on_while_github_is_away(monkeypatch):
    w = Watch(monkeypatch)
    m = w.mode
    w.reply = {**answer("PENDING", [run("tests", "IN_PROGRESS", None, 100)]), "date": stamp(130) and "Thu, 19 Nov 2026 12:02:10 GMT"}
    assert w.frame(0) == ("PENDING", at(130))                  # the PC's clock is 130 seconds behind GitHub's
    w.reply = OSError("offline")
    assert w.frame(20.5) == ("PENDING", at(150.5)) and "unreachable" in m.status and len(w.asked) == 2
    assert w.frame(21.01) == ("PENDING", at(151.01)) and "unreachable" in m.status and len(w.asked) == 2
    w.reply = answer("PENDING", [run("tests", "IN_PROGRESS", None, 100)])
    assert w.frame(20.5 + g.RETRY_SECONDS) is not None and m.status == "octo/app running · 1 open PR" and len(w.asked) == 3


def test_drawn_a_builds_seconds_count_on_while_github_is_asked(monkeypatch):
    w = Watch(monkeypatch)
    m, gate, whole = w.mode, threading.Event(), w.graphql
    w.reply = answer("PENDING", [run("tests", "IN_PROGRESS", None, 0)])
    assert w.frame(10) == ("PENDING", at(10))                  # the first answer is waited for: nothing to draw without it

    def slow(token, query, variables):
        gate.wait(10)
        return whole(token, query, variables)
    monkeypatch.setattr(g, "graphql", slow)
    monkeypatch.setattr(g, "ASK_WAIT", 0.01)
    w.reply = answer("PENDING", [run("tests", "IN_PROGRESS", None, 0), run("package", "QUEUED", None, None)])

    async def frames():
        got = []
        for w.at in (30.01, 31.01, 32.01):                     # a look is due, and GitHub takes its time
            got.append((await m.frame(), len(m._snap.repo.checks)))
        gate.set()
        while not m._asking.done():
            await asyncio.sleep(0.005)
        w.at = 33.01
        got.append((await m.frame(), len(m._snap.repo.checks), m._asking))
        gate.clear()
        w.at = 53.02                                           # the next look, and the mode is closed under it
        got.append((await m.frame(), len(w.asked)))
        asking = m._asking
        await m.close()
        await asyncio.sleep(0.01)
        gate.set()
        return got, asking

    got, asking = asyncio.run(frames())
    assert got[:3] == [(("PENDING", at(seconds)), 1) for seconds in (30.01, 31.01, 32.01)]     # a picture every second
    assert got[3] == (("PENDING", at(33.01)), 2, None) and got[4] == (("PENDING", at(53.02)), 2) and asking.cancelled()
    w.reply = answer("SUCCESS", [run("tests", "COMPLETED", "SUCCESS", 0, 50), run("package", "COMPLETED", "SUCCESS", 0, 52)])
    monkeypatch.setattr(g, "ASK_WAIT", None)
    assert w.frame(54) == ("SUCCESS", at(54))                  # asked anew by whoever runs it next


def test_a_cooler_that_is_found_after_the_first_picture_is_followed_at_once(monkeypatch):
    """As the engine does it: the first picture is asked for before the cooler is opened."""
    w = Watch(monkeypatch, direct=False)
    m = w.mode
    w.reply = answer("PENDING", [run("tests", "IN_PROGRESS", None, 0)])
    assert w.frame(0) == ("PENDING", None) and w.asked == [(0, False)]
    m.direct = True
    assert w.frame(1) == ("PENDING", at(1)) and w.asked == [(0, False), (1, True)]          # the jobs too, and not minutes later
    w.frame(1 + g.RUN_WATCH_SECONDS)
    assert len(w.asked) == 3
    m.direct = False
    w.frame(2 + g.RUN_WATCH_SECONDS)
    assert w.asked[3:] == [(2 + g.RUN_WATCH_SECONDS, False)]


def test_a_cooler_that_stores_does_not_ask_for_the_jobs_and_is_looked_at_as_seldom_as_before(monkeypatch):
    w = Watch(monkeypatch, direct=False)
    m = w.mode
    w.reply = answer("PENDING")
    assert w.frame(0) == ("PENDING", None) and w.asked == [(0, False)] and m.active and m.tick is None and m.lights is None
    assert w.frame(g.CI_WATCH_SECONDS - 1) is None and len(w.asked) == 1
    assert w.frame(g.CI_WATCH_SECONDS) is None and len(w.asked) == 2                            # the same answer: no write
    w.reply = answer("SUCCESS")
    assert w.frame(2 * g.CI_WATCH_SECONDS) == ("SUCCESS", None) and not m.active
    assert w.frame(2 * g.CI_WATCH_SECONDS + 15 * 60 - 1) is None and len(w.asked) == 3
    assert w.frame(2 * g.CI_WATCH_SECONDS + 15 * 60) is None and len(w.asked) == 4
