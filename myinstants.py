"""MyInstants (www.myinstants.com) sound buttons for Steve.

Discord's soundboard only has the server's own sounds and Discord's
defaults; MyInstants has hundreds of thousands of meme sounds. Steve can't
add those to the soundboard, so he plays them through his own voice
connection instead, the same way he speaks.

    search("vine boom")      -> [Instant(name, path), ...]
    fetch("vine boom")       -> (Instant, local mp3 path) for the best result
    fetch("/media/sounds/vine-boom.mp3")   -> that exact sound
    popular()                -> trending + best-of-all-time sounds (random sounds)

The AI asks for one with a soundboard tag like [sound: myinstants: vine boom];
query_of() picks the search words out of that name.
"""

import html
import os
import random
import re
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict, namedtuple

from state import BASE

SITE = "https://www.myinstants.com"
PREFIX = "myinstants:"          # sound names starting with this are MyInstants searches
CACHE_DIR = BASE / "myinstants-cache"
MAX_BYTES = 3_000_000           # skip anything bigger: a sound button, not a song
MAX_CACHED_FILES = 300
SEARCH_TTL = 600                # seconds a search result is reused (autocomplete hits it a lot)
POPULAR_PAGES = ("/en/trending/us/", "/en/best_of_all_time/us/")
POPULAR_TTL = 3600              # seconds the popular list is reused
_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; SteveBot/1.0)"}

Instant = namedtuple("Instant", "name path")   # path: "/media/sounds/<file>.mp3"

# Every result on a search page is a play button followed by its title link:
#   <button ... onclick="play('/media/sounds/vine-boom.mp3', ...)" ...>
#   ... <a href="/en/instant/..." class="instant-link ...">VINE BOOM SOUND</a>
_RESULT_RE = re.compile(
    r"play\('(/media/sounds/[^'\s]+?)'.*?class=\"instant-link[^\"]*\">([^<]*)</a>", re.S)
_SOUND_PATH_RE = re.compile(r"^/media/sounds/[\w.\-%]+\.mp3$", re.I)

_searches = OrderedDict()       # query -> (monotonic time, [Instant])
_popular = None                 # (monotonic time, [Instant])
_lock = threading.Lock()


def query_of(name):
    """The search words in a "myinstants: ..." sound name, or None if the
    name isn't a MyInstants one."""
    if not isinstance(name, str) or not name.lower().startswith(PREFIX):
        return None
    return name[len(PREFIX):].strip() or None


def _file_name(path):
    """The cache file name for a /media/sounds/... path (percent-decoded)."""
    return urllib.parse.unquote(path.rsplit("/", 1)[-1])


def is_sound_path(text):
    """A /media/sounds/<file>.mp3 path whose decoded file name stays inside
    the cache folder (no %2F / %5C / leading dot tricks)."""
    if not _SOUND_PATH_RE.match(text or ""):
        return False
    name = _file_name(text)
    return not (name.startswith(".") or any(c in name for c in "/\\\0"))


def _get(url, timeout, limit=None):
    req = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        # a redirect must not take us off MyInstants
        host = urllib.parse.urlsplit(resp.geturl()).hostname or ""
        if host != "myinstants.com" and not host.endswith(".myinstants.com"):
            raise ValueError(f"MyInstants redirected to {host!r} - refused")
        return resp.read(limit) if limit else resp.read()


def parse_results(page):
    out, seen = [], set()
    for path, name in _RESULT_RE.findall(page):
        if is_sound_path(path) and path not in seen:
            seen.add(path)
            out.append(Instant(html.unescape(name).strip() or path.rsplit("/", 1)[-1], path))
    return out


def search(query, timeout=5.0):
    """MyInstants search results for `query`, best match first (cached)."""
    query = " ".join((query or "").split()).lower()
    if not query:
        return []
    now = time.monotonic()
    with _lock:
        hit = _searches.get(query)
        if hit and now - hit[0] < SEARCH_TTL:
            _searches.move_to_end(query)
            return hit[1]
    url = f"{SITE}/en/search/?name={urllib.parse.quote_plus(query)}"
    results = parse_results(_get(url, timeout).decode("utf-8", "replace"))
    with _lock:
        _searches[query] = (now, results)
        while len(_searches) > 200:
            _searches.popitem(last=False)
    return results


def popular(timeout=10.0):
    """MyInstants' trending and best-of-all-time sounds (~70), refreshed
    hourly. If a refresh fails, the last list is kept."""
    global _popular
    now = time.monotonic()
    if _popular and now - _popular[0] < POPULAR_TTL:
        return _popular[1]
    try:
        results, seen = [], set()
        for page in POPULAR_PAGES:
            for instant in parse_results(_get(SITE + page, timeout).decode("utf-8", "replace")):
                if instant.path not in seen:
                    seen.add(instant.path)
                    results.append(instant)
    except Exception:
        if _popular:
            return _popular[1]
        raise
    _popular = (now, results)
    return results


def download(path, folder=None, timeout=10.0):
    """Local copy of a /media/sounds/... file, downloaded once."""
    if not is_sound_path(path):
        raise ValueError(f"not a MyInstants sound: {path!r}")
    folder = CACHE_DIR if folder is None else folder
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, _file_name(path))
    if os.path.exists(dest):
        os.utime(dest)            # recently used: keep it when pruning
        return dest
    data = _get(SITE + path, timeout, limit=MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError(f"{path} is too big for a sound effect")
    fd, tmp = tempfile.mkstemp(dir=folder, suffix=".part")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)         # never leaves a half-written file behind
    _prune(folder)
    return dest


def _prune(folder):
    files = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".mp3")]
    if len(files) <= MAX_CACHED_FILES:
        return
    files.sort(key=os.path.getmtime)
    for f in files[:len(files) - MAX_CACHED_FILES]:
        try:
            os.unlink(f)
        except OSError:
            pass


_WORD_RE = re.compile(r"[a-z0-9]+")


_FILLER = {"a", "an", "the", "of", "it", "to", "on", "and", "my", "i", "you", "is", "sound", "sounds",
           "effect", "meme"}


def best_match(query, results):
    """The result whose title has the most of the searched words, or None
    if no title has most of them. MyInstants also matches hidden
    tags, so its first result can be a sound titled something else entirely
    (an *action* like "makes fun of it" found "If u have what it takes");
    ties keep its order."""
    words = set(_WORD_RE.findall(query.lower()))
    words = (words - _FILLER) or words
    def score(instant):
        title = instant.name.lower()
        tokens = set(_WORD_RE.findall(title))
        # whole words; longer ones may also sit inside a title word ("airhorn" in "djairhorn")
        return sum(w in tokens or (len(w) > 3 and w in title) for w in words)
    best = max(results, key=score)     # max() keeps the first of equal scores
    return best if score(best) * 2 > len(words) else None     # most of the words


_recent = []          # paths fetched lately (newest last) - varied picks avoid them
RECENT_PATHS = 30
VARY_FROM = 6         # a varied pick is one of this many best-matching results


def good_matches(query, results):
    """The results whose titles have the most of the searched words (as
    best_match counts them), in site order - the clips that really are what
    was asked for."""
    best = best_match(query, results)
    if best is None:
        return []
    words = set(_WORD_RE.findall(query.lower()))
    words = (words - _FILLER) or words
    def score(instant):
        title = instant.name.lower()
        tokens = set(_WORD_RE.findall(title))
        return sum(w in tokens or (len(w) > 3 and w in title) for w in words)
    top = score(best)
    return [r for r in results if score(r) == top]


def fetch(what, folder=None, vary=False):
    """(Instant, local file) for a sound path or the best search result -
    with `vary`, a random one of the best few that wasn't played lately, so
    the same name doesn't always give the same clip. Raises LookupError
    when a search finds nothing."""
    what = (what or "").strip()
    if is_sound_path(what):
        instant = Instant(what.rsplit("/", 1)[-1].rsplit(".", 1)[0], what)
    else:
        results = search(what)
        if not results:
            raise LookupError(f"no MyInstants sound found for {what!r}")
        instant = best_match(what, results)
        if instant is None:
            raise LookupError(f"no MyInstants sound titled like {what!r}")
        if vary:
            pool = good_matches(what, results)[:VARY_FROM]
            fresh = [r for r in pool if r.path not in _recent] or pool
            instant = random.choice(fresh)
    with _lock:
        if instant.path in _recent:
            _recent.remove(instant.path)
        _recent.append(instant.path)
        del _recent[:-RECENT_PATHS]
    return instant, download(instant.path, folder)
