"""Save an API key into .env without editing files by hand.

    python -m compass.setkey            # Transport Victoria key
    python -m compass.setkey gemini     # Gemini key
    python -m compass.setkey groq       # Groq key (the free backup AI)
    python -m compass.setkey mistral    # Mistral key (needs pay-as-you-go billing)
    python -m compass.setkey --type     # paste at a hidden prompt instead

By default the key is read straight from the clipboard (copy it first), so
nothing is pasted into the terminal. Either way it never appears on screen,
in the terminal history, or in any output.
"""

import getpass
import re
import sys

from compass.config import ROOT

NAMES = {
    "transport": "TRANSPORT_VIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "groq": "GROQ_API_KEY",
    "mistral": "MISTRAL_API_KEY",
}


def save(name, value, path=None):
    """Set NAME=value in the .env file, keeping every other line."""
    path = path or ROOT / ".env"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        if line.split("=", 1)[0].strip() == name:
            out.append(f"{name}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{name}={value}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return path


def clean(raw):
    """Strip spaces, quotes and hidden control characters (e.g. Ctrl+Z, Ctrl+V)."""
    raw = "".join(c for c in raw if ord(c) >= 32 and ord(c) != 127)
    return raw.strip().strip("'\"").strip()


KEY_PATTERN = re.compile(r"^[A-Za-z0-9_.+/=~-]{20,}$")
# Long things that are not keys but get copied next to one: web addresses, domains and
# resource names such as Google's "projects/123456789012".
NOT_A_KEY = re.compile(r"^(https?://.*|[a-z0-9-]+(\.[a-z0-9-]+)+(/.*)?|[a-z]+/\d+)$")


def _key_like(part):
    return bool(KEY_PATTERN.match(part)) and not NOT_A_KEY.match(part) \
        and any(c.isdigit() for c in part) and any(c.isalpha() for c in part)


def pick_key(text):
    """From copied text that may include labels, return (key, note) or (None, reason).

    A key is one run of letters and digits (with '-', '_' and the like) at least 20
    long, and not a web address or a resource name like "projects/123456789012". If
    exactly one part of the text looks like that, it is used and the rest ignored.
    """
    parts = text.split()
    if len(parts) == 1:
        return parts[0], ""
    keys = [p.strip("'\",;") for p in parts]
    keys = [k for k in keys if _key_like(k)]
    if len(keys) == 1:
        return keys[0], f"Ignored {len(parts) - 1} other bit(s) of copied text around the key."
    if not keys:
        return None, ("The copied text has spaces and no part of it looks like a key. Copy just the key.\n"
                      "What was copied (shape only, not the text): " + shape(parts))
    return None, (f"The copied text has {len(keys)} key-like values (maybe two tokens). "
                  "Copy just the one you want.")


def shape(parts):
    """Describe each part's length and character types without revealing it."""
    out = []
    for p in parts[:8]:
        kinds = []
        if any(c.isalpha() for c in p):
            kinds.append("letters")
        if any(c.isdigit() for c in p):
            kinds.append("digits")
        sym = sorted({c for c in p if not c.isalnum()})
        if sym:
            kinds.append("symbols " + "".join(sym))
        out.append(f"{len(p)} chars ({', '.join(kinds) or 'empty'})")
    more = f" ... and {len(parts) - 8} more" if len(parts) > 8 else ""
    return f"{len(parts)} parts: " + "; ".join(out) + more


def from_clipboard():
    """Read text from the clipboard with the standard library; None if unavailable."""
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        try:
            return root.clipboard_get()
        finally:
            root.destroy()
    except Exception:
        return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    typed = "--type" in argv
    argv = [a for a in argv if a != "--type"]
    which = (argv[0] if argv else "transport").lower()
    if which not in NAMES:
        print(f"Unknown key '{which}'. Use: {', '.join(NAMES)}")
        return 2
    name = NAMES[which]
    raw = None if typed else from_clipboard()
    if raw is None:
        if not typed:
            print("Couldn't read the clipboard, so paste the key instead.")
        raw = getpass.getpass(f"Paste your {which} key (it stays hidden), then press Enter: ")
    else:
        print(f"Read your {which} key from the clipboard.")
    value = clean(raw)
    if not value:
        print("Nothing entered, so nothing was saved.")
        return 1
    value, note = pick_key(value)
    if value is None:
        print(note)
        return 1
    if note:
        print(note)
    path = save(name, value)
    print(f"Saved {name} to {path.name} ({len(value)} characters). The key itself is not shown.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
