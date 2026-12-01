"""The app's own requests over HTTPS, and whose certificates they trust.

Python on Windows trusts what the Windows certificate stores hold. It also takes a certificate from there for
the way to a root before the ones the server sends, and one that has run out stops the request, even when the
server sent a good one for the same step. A PC with Let's Encrypt's first cross-signed "ISRG Root X2" left in its
store (run out in September 2025) could not ask Open-Meteo for the weather: "certificate has expired" (#69,
found by MastahKillah, whose fix brought certifi in).

So Mozilla's list of roots (certifi) is added to what the stores hold. Of two certificates for one step OpenSSL
takes the one that is in date, and the list has the root itself. Tried on the case of #69: the stores with the
old certificate fail, the stores with the list added do not.

The stores stay trusted, and the list is not used by itself: an antivirus or a company's proxy that reads HTTPS
signs with a root of its own, which is in the stores of that PC and in no list. The list is also as old as the
deephack it came with, and Windows keeps its own current.

Not covered: what FFmpeg reads (a video's stream) and what yt-dlp asks are theirs. yt-dlp would trust certifi's
list alone as soon as certifi is installed; `ytdlp.QUIET` tells it to go on with the stores.
"""
from __future__ import annotations

import functools
import ssl
import urllib.request

import certifi


@functools.cache
def context() -> ssl.SSLContext:
    """What every request of the app is checked against: the Windows stores and Mozilla's list. Made once."""
    made = ssl.create_default_context()
    try:
        made.load_verify_locations(cafile=certifi.where())
    except OSError:                                          # no list (a build that lost the file): the stores alone,
        pass                                                 # as it was before, rather than no request at all
    return made


def urlopen(request: urllib.request.Request | str, timeout: float):
    """`urllib.request.urlopen` with the app's certificates. Every request of the app goes through here."""
    return urllib.request.urlopen(request, timeout=timeout, context=context())
