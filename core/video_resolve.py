# ============================================================
# VIDEO RESOLVE MODULE
# ============================================================
#
# resolve_video(query): the first matching YouTube watch URL for a search,
# found WITHOUT clicking anything, so the agent can browser_navigate straight
# to it. Route 1 reads YouTube's results page over plain HTTPS (TLS verified,
# an honest MistAI user agent, no cookies, no browser) and takes the first
# ordinary video, skipping Shorts and ads. Route 2, only when route 1 found
# nothing, asks yt-dlp (`ytsearch1:`) when it is installed (the Python
# module, else the yt-dlp program on PATH). Both have hard timeouts; a failure
# says plainly why. Logs: route labels, counts and seconds only.
#
# SECTION INDEX
#   1. LIMITS AND CLIENT
#   2. RESULTS PAGE PARSING
#   3. ROUTE 1: RESULTS PAGE OVER HTTPS
#   4. ROUTE 2: YT-DLP
#   5. RESOLVE
# ============================================================

import json
import re
import shutil
import subprocess
import threading
import time
import urllib.parse

from .config import VERSION

# ============================================================
# LIMITS AND CLIENT
# ============================================================

HTTP_TIMEOUT_S = 6.0          # the results page request (connect + read)
YTDLP_TIMEOUT_S = 12.0        # one yt-dlp search
MAX_PAGE_BYTES = 3_000_000    # a results page is ~1 MB; never read more
TITLE_CHARS = 100
RESULTS_URL = "https://www.youtube.com/results"
WATCH_URL = "https://www.youtube.com/watch?v="
# Who is asking, said plainly: no browser is imitated.
CLIENT_UA = f"MistAI/{VERSION} (Windows desktop assistant)"

_VIDEO_ID_RX = re.compile(r"^[A-Za-z0-9_-]{11}$")


def watch_url(video_id):
    return WATCH_URL + video_id


# ============================================================
# RESULTS PAGE PARSING
# ============================================================
# The page carries its results as JSON (ytInitialData). Ordinary results are
# "videoRenderer" objects (or, in YouTube's newer shape, "lockupViewModel"
# objects of content type VIDEO); ads and Shorts live under their own kinds
# (skipped with everything inside them), and a videoRenderer whose link is a
# /shorts/ URL is skipped too. Without parsable JSON, a plain scan of
# "videoRenderer":{"videoId":"..."} keeps the page order.

_INITIAL_DATA_RX = re.compile(r"(?:var\s+ytInitialData|window\[[\"']ytInitialData[\"']\])\s*=\s*")
_RENDERER_ID_RX = re.compile(r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})"')
_SKIP_KINDS = frozenset({
    "adSlotRenderer", "promotedVideoRenderer", "promotedSparklesWebRenderer",
    "promotedSparklesTextSearchRenderer", "searchPyvRenderer", "displayAdRenderer",
    "inFeedAdLayoutRenderer", "reelShelfRenderer", "reelItemRenderer",
    "shortsLockupViewModel", "gridShelfViewModel",
})


def _text_of(node):
    """A YouTube text object ({"runs": [...]} or {"simpleText"}) as plain text."""
    if not isinstance(node, dict):
        return ""
    if "simpleText" in node:
        return str(node.get("simpleText") or "")
    return "".join(str(r.get("text") or "") for r in node.get("runs") or [] if isinstance(r, dict))


def _renderer_entry(vr):
    """(video_id, title) of one videoRenderer, or None (no id, a Short, an ad)."""
    vid = str(vr.get("videoId") or "")
    if not _VIDEO_ID_RX.match(vid):
        return None
    nav = ((vr.get("navigationEndpoint") or {}).get("commandMetadata") or {}).get(
        "webCommandMetadata") or {}
    if str(nav.get("url") or "").startswith("/shorts/"):
        return None
    badges = json.dumps(vr.get("badges") or [])
    if '"BADGE_STYLE_TYPE_AD"' in badges or '"Ad"' in badges:
        return None
    return vid, " ".join(_text_of(vr.get("title")).split())[:TITLE_CHARS]


def _lockup_entry(lv):
    """(video_id, title) of a lockupViewModel that is a video (YouTube's newer
    result shape; playlists, mixes and channels are skipped), or None."""
    if lv.get("contentType") != "LOCKUP_CONTENT_TYPE_VIDEO":
        return None
    vid = str(lv.get("contentId") or "")
    if not _VIDEO_ID_RX.match(vid):
        return None
    title = (((lv.get("metadata") or {}).get("lockupMetadataViewModel") or {}).get("title")
             or {}).get("content") or ""
    return vid, " ".join(str(title).split())[:TITLE_CHARS]


def parse_results(html, limit=5):
    """[(video_id, title)] of the ordinary videos on a results page, in page
    order, at most ``limit``; [] when there are none."""
    html = str(html or "")
    found = []
    m = _INITIAL_DATA_RX.search(html)
    data = None
    if m:
        try:
            data = json.JSONDecoder().raw_decode(html, m.end())[0]
            if isinstance(data, str):          # the JSON shipped as a quoted string
                data = json.loads(data)
        except ValueError:
            data = None
    if data is not None:
        stack = [data]
        while stack and len(found) < limit:
            node = stack.pop()
            if isinstance(node, dict):
                kids = []
                for key, val in node.items():
                    if key in _SKIP_KINDS:
                        continue
                    if key in ("videoRenderer", "lockupViewModel") and isinstance(val, dict):
                        entry = (_renderer_entry(val) if key == "videoRenderer"
                                 else _lockup_entry(val))
                        if entry and entry[0] not in {f[0] for f in found}:
                            found.append(entry)
                        continue
                    kids.append(val)
                stack.extend(reversed(kids))
            elif isinstance(node, list):
                stack.extend(reversed(node))
        return found
    for vid in _RENDERER_ID_RX.findall(html):
        if vid not in {f[0] for f in found}:
            found.append((vid, ""))
        if len(found) >= limit:
            break
    return found


# ============================================================
# ROUTE 1: RESULTS PAGE OVER HTTPS
# ============================================================

def fetch_results_page(query, timeout=HTTP_TIMEOUT_S):
    """(final URL, page text) of YouTube's results page for ``query``. TLS is
    verified (a certificate error is raised, never bypassed)."""
    import requests

    url = RESULTS_URL + "?" + urllib.parse.urlencode({"search_query": str(query)})
    with requests.get(url, timeout=timeout, stream=True,
                      headers={"User-Agent": CLIENT_UA, "Accept-Language": "en"}) as r:
        r.raise_for_status()
        body = r.raw.read(MAX_PAGE_BYTES, decode_content=True)
        return r.url, body.decode(r.encoding or "utf-8", "replace")


def _http_error_label(exc):
    name = type(exc).__name__
    text = str(exc)
    if "SSL" in name or "CERTIFICATE" in text.upper():
        return "a TLS certificate error (not bypassed)"
    if "Timeout" in name:
        return "the results page timed out"
    if "HTTPError" in name:
        code = getattr(getattr(exc, "response", None), "status_code", "")
        return f"the results page answered HTTP {code}".rstrip()
    if "Connection" in name:
        return "no connection to YouTube"
    return f"the results page could not be read ({name})"


def from_results_page(query, fetch=None, timeout=HTTP_TIMEOUT_S):
    """(video_id, title, "") or (None, None, reason)."""
    fetch = fetch or fetch_results_page
    try:
        final, html = fetch(query, timeout)
    except Exception as e:
        return None, None, _http_error_label(e)
    host = (urllib.parse.urlsplit(str(final or "")).hostname or "").lower()
    if host.startswith("consent."):
        return None, None, "YouTube asked for cookie consent first"
    found = parse_results(html, limit=1)
    if not found:
        return None, None, "the results page had no ordinary video"
    return found[0][0], found[0][1], ""


# ============================================================
# ROUTE 2: YT-DLP
# ============================================================

def _ytdlp_module(query, timeout):
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": "in_playlist", "socket_timeout": timeout, "noprogress": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"ytsearch1:{query}", download=False)
    entries = (info or {}).get("entries") or []
    if not entries:
        return None, None
    e = entries[0] or {}
    return str(e.get("id") or ""), str(e.get("title") or "")


def _ytdlp_program(exe, query, timeout):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    out = subprocess.run(
        [exe, "--flat-playlist", "--no-warnings", "--print", "%(id)s\t%(title)s",
         f"ytsearch1:{query}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, creationflags=flags)
    line = (out.stdout or "").strip().splitlines()
    if out.returncode != 0 or not line:
        return None, None
    vid, _, title = line[0].partition("\t")
    return vid.strip(), title.strip()


def ytdlp_available():
    """"module", "program" or "" (not installed)."""
    try:
        import importlib.util
        if importlib.util.find_spec("yt_dlp") is not None:
            return "module"
    except Exception:
        pass
    return "program" if shutil.which("yt-dlp") else ""


def from_ytdlp(query, timeout=YTDLP_TIMEOUT_S, kind=None, runner=None):
    """(video_id, title, "") or (None, None, reason). The module runs in a
    thread joined with ``timeout`` (an over-time search is abandoned)."""
    kind = ytdlp_available() if kind is None else kind
    if not kind:
        return None, None, "yt-dlp is not installed"
    if runner is None:
        runner = ((lambda q, t: _ytdlp_module(q, t)) if kind == "module"
                  else (lambda q, t: _ytdlp_program(shutil.which("yt-dlp"), q, t)))
    box = {}

    def run():
        try:
            box["got"] = runner(query, timeout)
        except Exception as e:
            box["err"] = e

    t = threading.Thread(target=run, daemon=True, name="ResolveVideo")
    t.start()
    t.join(timeout + 1)
    if t.is_alive():
        return None, None, f"yt-dlp did not answer within {timeout:.0f}s"
    if "err" in box:
        e = box["err"]
        if isinstance(e, subprocess.TimeoutExpired):
            return None, None, f"yt-dlp did not answer within {timeout:.0f}s"
        return None, None, f"yt-dlp failed ({type(e).__name__})"
    vid, title = box.get("got") or (None, None)
    if not vid or not _VIDEO_ID_RX.match(vid):
        return None, None, "yt-dlp found no video"
    return vid, " ".join(str(title or "").split())[:TITLE_CHARS], ""


# ============================================================
# RESOLVE
# ============================================================

def resolve_video(query, fetch=None, ytdlp=None):
    """{"ok", "url", "id", "title", "via" (results page | yt-dlp), "reason"
    (why it failed: each route's reason), "seconds"}."""
    t0 = time.monotonic()
    query = " ".join(str(query or "").split())
    if not query:
        return {"ok": False, "reason": "no search terms were given", "seconds": 0.0}
    reasons = []
    vid, title, why = from_results_page(query, fetch=fetch)
    via = "results page"
    if not vid:
        reasons.append(why)
        vid, title, why = (ytdlp or from_ytdlp)(query)
        via = "yt-dlp"
        if not vid:
            reasons.append(why)
    secs = time.monotonic() - t0
    if not vid:
        print(f"[ResolveVideo] no video ({len(reasons)} route(s) failed) in {secs:.2f}s")
        return {"ok": False, "reason": "; ".join(r for r in reasons if r), "seconds": secs}
    print(f"[ResolveVideo] found via {via} in {secs:.2f}s")
    return {"ok": True, "id": vid, "url": watch_url(vid), "title": title or "", "via": via,
            "reason": "", "seconds": secs}
