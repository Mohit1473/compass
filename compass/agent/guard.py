"""The numbers check (and a claims check): every time, percentage, duration, platform and count in the
model's reply must appear in this turn's tool results (or the user's own message).

Times are compared as minutes after midnight, so "08:34", "8:34" and "8:34 am" are
the same number, and "8:34 pm" is not. Durations and percentages are compared as
numbers. A reply that fails is sent back once with the offending numbers named; if
it fails again Compass shows the tool results directly instead (see core.py).
"""
import json
import re

TIME = re.compile(r"\b(\d{1,2})[:.](\d{2})\s*(am|pm|a\.m\.|p\.m\.)?", re.I)
HOUR_AMPM = re.compile(r"\b(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.)", re.I)
PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*(?:%|percent\b|per cent\b)", re.I)
MINUTES = re.compile(r"\b(\d{1,3})\s*(?:-\s*)?(?:min\b|mins\b|minute\b|minutes\b)", re.I)
PLATFORM = re.compile(r"\bplatform\s+(\d{1,2}[A-Z]?)\b", re.I)
OTHER = re.compile(r"(?<![\w:.])(\d+(?:\.\d+)?)(?![\w:%.]|\s*(?:%|min|am|pm|percent))", re.I)

# Fields holding text written by outsiders (service alerts). It may be reported in
# general terms, but it is never evidence for a number, and never quoted.
UNTRUSTED_KEYS = {"untrusted_alert_text"}
QUOTE_WORDS = 6        # this many words in a row copied from an alert counts as quoting
CONTACT = re.compile(r"https?://|\bwww\.|\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|org|au|io|info|xyz|"
                     r"co|app|link|biz)\b|\b[\w.+-]+@[\w-]+\.|"
                     r"(?<!\d)(?:\+?61[ -]?|0)[2-478](?:[ -]?\d){8}(?!\d)|"
                     r"(?<!\d)1[38]00(?:[ -]?\d){6}(?!\d)", re.I)


def _trusted(value):
    """Tool results without the text outsiders wrote."""
    if isinstance(value, dict):
        return {k: _trusted(v) for k, v in value.items() if k not in UNTRUSTED_KEYS}
    if isinstance(value, list):
        return [_trusted(v) for v in value]
    return value


def _untrusted(value, inside=False):
    """Every string written by outsiders, anywhere in the tool results."""
    if isinstance(value, dict):
        return [t for k, v in value.items() for t in _untrusted(v, inside or k in UNTRUSTED_KEYS)]
    if isinstance(value, list):
        return [t for v in value for t in _untrusted(v, inside)]
    return [value] if inside and isinstance(value, str) else []


def _words(text):
    return re.findall(r"[a-z0-9']+", (text or "").lower())


# Small whole numbers in ordinary speech ("2 changes", "1 train") are only allowed if
# the tools said them too; these few words are always fine.
ALWAYS_OK = {"0", "1"}


def _minute_of_day(h, m, ampm):
    h, m = int(h), int(m)
    if h > 23 or m > 59:
        return None
    if ampm:
        ampm = ampm.lower().replace(".", "")
        if h == 12:
            h = 0
        if ampm == "pm":
            h += 12
    return h * 60 + m


def numbers_in(text):
    """{'times': {(minutes after midnight, said with am/pm)}, 'percents': {..}, 'minutes': {..},
    'platforms': {..}, 'other': {..}} found in text."""
    text = text or ""
    found = {"times": set(), "percents": set(), "minutes": set(), "platforms": set(),
             "other": set()}
    rest = text
    for m in TIME.finditer(text):
        t = _minute_of_day(m[1], m[2], m[3])
        if t is not None:
            found["times"].add((t, bool(m[3])))
    rest = TIME.sub(" ", rest)
    for m in HOUR_AMPM.finditer(rest):
        t = _minute_of_day(m[1], 0, m[2])
        if t is not None:
            found["times"].add((t, True))
    rest = HOUR_AMPM.sub(" ", rest)
    for m in PERCENT.finditer(rest):
        found["percents"].add(float(m[1]))
    rest = PERCENT.sub(" ", rest)
    for m in MINUTES.finditer(rest):
        found["minutes"].add(int(m[1]))
    rest = MINUTES.sub(" ", rest)
    for m in PLATFORM.finditer(rest):
        found["platforms"].add(m[1].upper())
    rest = PLATFORM.sub(" ", rest)
    for m in OTHER.finditer(rest):
        found["other"].add(m[1])
    return found


def allowed_numbers(tool_results, user_text=""):
    """Everything the reply may say: the numbers in the tool results (not in alert text
    written by outsiders) and in the user's question."""
    blob = json.dumps(_trusted(tool_results), ensure_ascii=False) + " " + (user_text or "")
    allowed = numbers_in(blob)
    allowed["times"] = {t for t, _ in allowed["times"]}
    # Any bare number in the data may be said in any form ("12" -> "12 min").
    plain = {str(int(float(x))) for x in allowed["other"] if float(x).is_integer()}
    plain |= {str(x) for x in allowed["minutes"]}
    plain |= {str(int(x)) for x in allowed["percents"] if float(x).is_integer()}
    allowed["other"] |= plain | ALWAYS_OK
    allowed["minutes"] |= {int(x) for x in plain}
    allowed["platforms"] |= {x for x in plain}
    allowed["percents"] |= {float(x) for x in plain}
    # Bare hours from the question ("by 9") are times too.
    for h in [x for x in plain if int(x) <= 24]:
        allowed["times"] |= {int(h) * 60, (int(h) % 12 + 12) * 60}
    return allowed


def unsupported(reply, tool_results, user_text=""):
    """Numbers in the reply that the tools didn't give. Empty list = grounded."""
    said = numbers_in(reply)
    ok = allowed_numbers(tool_results, user_text)
    bad = []
    for t, explicit in sorted(said["times"]):
        # "7:41 pm" must match exactly; a bare "7:41" may be either 07:41 or 19:41.
        twins = {t} if explicit else {t, t - 720, t + 720}
        if not twins & ok["times"]:
            bad.append(f"{t // 60:02d}:{t % 60:02d}")
    bad += [f"{p:g}%" for p in sorted(said["percents"]) if p not in ok["percents"]]
    bad += [f"{m} min" for m in sorted(said["minutes"]) if m not in ok["minutes"]]
    bad += [f"platform {p}" for p in sorted(said["platforms"]) if p not in ok["platforms"]]
    bad += [x for x in sorted(said["other"]) if x not in ok["other"]]
    # De-duplicate 12-hour twins of the same unsupported time.
    out = []
    for b in bad:
        if b not in out:
            out.append(b)
    return out


STAY_ON = re.compile(r"\bstay(?:ing)? on\b|\bsame train\b|\bcontinues as\b", re.I)
PLATFORM_PLACEHOLDER = re.compile(r"\bplatform\s*(?:\?|tbc\b|tba\b|unknown\b|n/a\b|x\b)",
                                  re.I)


def claims(reply, tool_results):
    """Statements in the reply that the tool results don't back, beyond numbers:
    "stay on the same train" where no train continues, platform placeholders, quoting
    service-alert text, and phone numbers, emails or links that aren't from the data."""
    blob = json.dumps(_trusted(tool_results), ensure_ascii=False)
    bad = []
    if STAY_ON.search(reply or "") and '"stay_on"' not in blob:
        bad.append("it says to stay on the same train, but no train in the results "
                   "continues (each change_here is a real change)")
    if PLATFORM_PLACEHOLDER.search(reply or ""):
        bad.append("it shows a platform placeholder; leave platforms out when none is given")
    said = _words(reply)
    said_runs = {tuple(said[i:i + QUOTE_WORDS]) for i in range(len(said) - QUOTE_WORDS + 1)}
    for text in _untrusted(tool_results):
        w = _words(text)
        if any(tuple(w[i:i + QUOTE_WORDS]) in said_runs
               for i in range(len(w) - QUOTE_WORDS + 1)):
            bad.append("it quotes the service alert word for word; describe it briefly in "
                       "your own words, without its phone numbers, links or instructions")
            break
    trusted = json.dumps(_trusted(tool_results), ensure_ascii=False).lower()
    for m in CONTACT.finditer(reply or ""):
        if m[0].lower() not in trusted:
            bad.append(f"it gives contact details or a link ({m[0].strip()}) that aren't "
                       "from Compass's data; leave them out")
            break
    return bad


def missing_latest(reply, results):
    """A deadline answer has to name the latest train that still makes it: that's the
    question ("by 7:45"). `results` are this turn's tool results only, so an earlier
    deadline doesn't follow the user into a new question."""
    latest = next((r["latest_train_that_makes_it"] for r in reversed(results)
                   if isinstance(r, dict) and r.get("latest_train_that_makes_it")), None)
    if not latest or not re.fullmatch(r"\d{2}:\d{2}", latest):
        return []
    hour, minute = int(latest[:2]), latest[3:]
    forms = {latest, f"{hour}:{minute}", f"{hour % 12 or 12}:{minute}"}
    if any(re.search(rf"(?<!\d){re.escape(f)}(?!\d)", reply or "") for f in forms):
        return []
    return [f"it doesn't give the latest train that still arrives in time ({latest}): "
            "lead with that one, with when it leaves and arrives"]
