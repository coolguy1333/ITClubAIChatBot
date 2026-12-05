"""Spot "play a sound" requests in what people say to Steve.

The AI can play sounds by writing a [sound: ...] tag, but a small local
model rarely does: asked for a vine boom it says "boom!" or "I don't have
that sound". So a plain request is handled before the AI sees it:

    parse("play a vine boom")                  -> ("named", "vine boom")
    parse("can you play the arbys sound")      -> ("named", "arbys")
    parse("play a random sound")               -> ("random", None)
    parse("can you play sound?")               -> ("random", None)
    parse("I want to play minecraft later")    -> None   (not a request)

Voice transcripts are messy ("player random sound on the soundboard",
"play a random my and sound"), so the wording is matched loosely - but
"play" has to be the request itself: at the start, after "you"/"please",
or after a pause - not "I want to play ...".
"""

import re

# "play" as the request itself, with at most a few words before it
_PLAY_RE = re.compile(
    r"(?:^|[,.!?;:]\s*|\b(?:you|u|please|pls|plz|and|just|go|now|then|steve|stevie|steven|jarvis)\s+)"
    r"play(?:er)?\b(.*)$", re.I | re.S)
_MAX_WORDS_BEFORE = 5
_MAX_WORDS = 12           # longer than this after "play" isn't a sound name

_LEAD_RE = re.compile(r"^(?:(?:a|an|the|some|me|us|another|one|that|this|of)\s+)+", re.I)
_TAIL_RE = re.compile(
    r"(?:\s+(?:please|pls|plz|now|again|real quick|for (?:me|us|everyone)"
    r"|(?:on|from|off|in) (?:the |a |your )?(?:sound ?board|my ?instants?|voice|vc|call|chat)))+$", re.I)
_KIND_RE = re.compile(r"(?:\s*\b(?:sound ?effects?|sfx|sounds?|noises?|effects?|sound ?board|clips?))+$",
                      re.I)
_MYINSTANTS_RE = re.compile(r"\b(?:my ?instants?|my and|my instance)\b", re.I)
_NOT_SOUNDS_RE = re.compile(r"^(?:with\b|games?\b|a game\b|music\b|songs?\b|some music\b|video|along\b)",
                            re.I)
_ANY_WORDS = {"", "something", "anything", "one", "whatever", "any", "random", "a random",
              "sound", "a sound", "something funny", "something random", "a random one"}


def parse(text):
    """("random", None) or ("named", what) for a sound request, else None."""
    text = " ".join((text or "").split())
    # "A H H H H" (a transcribed scream) -> "AHHHH"
    text = re.sub(r"\b[a-z](?:\s+[a-z]\b){2,}", lambda m: m.group(0).replace(" ", ""), text, flags=re.I)
    m = _PLAY_RE.search(text)
    if not m:
        return None
    before = re.findall(r"[a-z0-9']+", text[:m.start()].lower())
    if len(before) > _MAX_WORDS_BEFORE:
        return None
    rest = m.group(1).strip(" ,.!?;:\"'")
    rest = re.sub(r"^(?:the |a |that )?sound(?: effect)?[.,:!]\s*(?=\S)", "", rest, flags=re.I)
    rest = re.sub(r"(?<=\w)[.!?]\s+", " ", rest)      # "you got to put some swaz on it. grummet"
    rest = _TAIL_RE.sub("", rest).strip(" ,.!?")
    rest = _LEAD_RE.sub("", rest).strip()
    if _NOT_SOUNDS_RE.match(rest):
        return None
    random_ask = bool(re.search(r"\brandom\b", rest, re.I))
    rest = _MYINSTANTS_RE.sub("", rest)
    rest = _KIND_RE.sub("", " ".join(rest.split())).strip(" ,.!?")
    rest = _LEAD_RE.sub("", rest).strip()
    if random_ask or rest.lower() in _ANY_WORDS:
        return ("random", None)
    if len(rest.split()) > _MAX_WORDS:
        return None
    return ("named", rest)


def norm(name):
    """A sound name with case, spaces and punctuation dropped: "Arby's" and
    "arbys" match."""
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())
