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
    """Everything the reply may say: all numbers in the tool results and the question."""
    blob = json.dumps(tool_results, ensure_ascii=False) + " " + (user_text or "")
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
    "stay on the same train" where no train continues, and platform placeholders."""
    blob = json.dumps(tool_results, ensure_ascii=False)
    bad = []
    if STAY_ON.search(reply or "") and '"stay_on"' not in blob:
        bad.append("it says to stay on the same train, but no train in the results "
                   "continues (each change_here is a real change)")
    if PLATFORM_PLACEHOLDER.search(reply or ""):
        bad.append("it shows a platform placeholder; leave platforms out when none is given")
    return bad
