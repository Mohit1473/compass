"""A small Gemini client using the REST API and the standard library.

The key is sent in the x-goog-api-key header (never in the URL, so it can't end up
in logs) and never appears in an error message. The model is a setting
(GEMINI_MODEL in .env); if it isn't set, Compass asks the API which models this key
can use and picks the newest general-purpose Flash model.

Gemini's replies can carry "thought signatures" alongside function calls. The agent
sends the model's parts back exactly as received, which keeps them intact.
"""
import json
import re
import urllib.error
import urllib.request

API = "https://generativelanguage.googleapis.com/v1beta"
USER_AGENT = "Compass/0.1 (+https://github.com/Mohit1473/compass)"
SKIP_WORDS = ("lite", "image", "tts", "audio", "live", "embedding", "exp", "vision",
              "thinking", "computer", "robotics", "native")


class LLMError(Exception):
    """The model couldn't answer. `busy` is True for rate limits and overload."""

    def __init__(self, message, busy=False):
        super().__init__(message)
        self.busy = busy


def pick_model(names):
    """The newest plain 'gemini-X.Y-flash' style model in a list, preferring stable
    over preview. None if there is no Flash model."""
    def version(name):
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        return float(m[1]) if m else 0.0

    flash = [n.removeprefix("models/") for n in names if "flash" in n
             and not any(w in n for w in SKIP_WORDS)]
    if not flash:
        return None
    return max(flash, key=lambda n: (version(n), "preview" not in n, -len(n)))


class Gemini:
    def __init__(self, api_key, model=None, fetch=None, timeout=30):
        if not api_key:
            raise LLMError("No GEMINI_API_KEY. Save one with: python -m compass.setkey gemini")
        self._key = api_key
        self.model = model or None
        self._fetch = fetch or self._http
        self._timeout = timeout

    def _http(self, method, url, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "x-goog-api-key": self._key, "Content-Type": "application/json",
            "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # nosec B310  # reviewed
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read(2000).decode("utf-8", "replace"))["error"]["message"]
            except (ValueError, KeyError, TypeError, OSError):
                detail = ""                       # no readable error body: say nothing more
            detail = str(detail).replace(self._key, "[key]")[:200]
            if e.code == 429:
                raise LLMError("Gemini's free limit is used up for now; try again later",
                               busy=True)
            if e.code in (500, 502, 503, 504):
                raise LLMError("Gemini is overloaded right now", busy=True)
            if e.code in (401, 403):
                raise LLMError("Gemini refused the key (check GEMINI_API_KEY)")
            if e.code == 404:
                raise LLMError(f"Gemini model not found ({self.model}); run "
                               "python -m compass.agent --check")
            raise LLMError(f"Gemini returned HTTP {e.code}" + (f": {detail}" if detail else ""))
        except (urllib.error.URLError, TimeoutError) as e:
            raise LLMError(f"couldn't reach Gemini ({type(e).__name__})", busy=True)
        except json.JSONDecodeError:
            raise LLMError("Gemini sent a reply that isn't JSON")

    def models(self):
        """Model names this key can use for generateContent."""
        out = self._fetch("GET", f"{API}/models?pageSize=200")
        return [m["name"].removeprefix("models/") for m in out.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]

    def resolve_model(self):
        if not self.model:
            chosen = pick_model(self.models())
            if not chosen:
                raise LLMError("no Gemini Flash model is available to this key")
            self.model = chosen
        return self.model

    def generate(self, system, contents, declarations, temperature=0.2):
        """One generateContent call. Returns the model's list of parts."""
        model = self.resolve_model()
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": contents,
                "tools": [{"functionDeclarations": declarations}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": 1024}}
        out = self._fetch("POST", f"{API}/models/{model}:generateContent", body)
        candidates = out.get("candidates") or []
        if not candidates:
            reason = (out.get("promptFeedback") or {}).get("blockReason")
            raise LLMError(f"Gemini gave no answer{f' ({reason})' if reason else ''}")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        if not parts:
            raise LLMError("Gemini gave an empty answer "
                           f"({candidates[0].get('finishReason', 'no reason given')})")
        return parts
