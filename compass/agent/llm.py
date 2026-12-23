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
import time
import urllib.error
import urllib.request

API = "https://generativelanguage.googleapis.com/v1beta"
USER_AGENT = "Compass/0.1 (+https://github.com/Mohit1473/compass)"
SKIP_WORDS = ("image", "tts", "audio", "live", "embedding", "exp", "vision",
              "thinking", "computer", "robotics", "native")


# Signatures only work with the model that made them. History from another model (Groq,
# or another Gemini after a switch) has none or the wrong one, and Gemini 3 rejects a
# function call without one: Google's documented value for such history skips the check.
BY = "_by"
SKIP_SIGNATURE = "skip_thought_signature_validator"


def for_model(contents, model):
    """The conversation as `model` should see it: our private marks removed, its own
    signatures kept exactly, and others' replaced on function calls (and dropped from
    other parts), so a mixed conversation isn't refused."""
    out = []
    for block in contents:
        if block.get("role") != "model":
            out.append(block)
            continue
        parts, first_call = [], True
        for part in block.get("parts") or []:
            mine = part.get(BY) == model
            clean = {k: v for k, v in part.items() if k != BY}
            if "functionCall" in clean:
                if first_call and not (mine and clean.get("thoughtSignature")):
                    clean["thoughtSignature"] = SKIP_SIGNATURE
                elif not first_call and not mine:
                    clean.pop("thoughtSignature", None)
                first_call = False
            elif not mine:
                clean.pop("thoughtSignature", None)
            parts.append(clean)
        out.append(dict(block, parts=parts))
    return out


def out_of_time(client, wait=0):
    """Whether waiting `wait` more seconds would pass the client's give_up_at (a
    time.monotonic() moment the agent sets for each answer; None means no limit)."""
    limit = getattr(client, "give_up_at", None)
    return limit is not None and time.monotonic() + wait > limit


class LLMError(Exception):
    """The model couldn't answer. `busy` is True for rate limits and overload."""

    def __init__(self, message, busy=False, retry=False, move_on=False):
        super().__init__(message)
        self.busy = busy
        self.retry = retry          # worth one more try with the same provider
        self.move_on = move_on      # don't wait for this model: try the next one now


def rank_models(names):
    """General-purpose Flash models, best first: newest version, full before Lite, stable
    before preview. Lite comes right after its full model: lighter, usually less busy,
    and what Google recommends when an older Flash is retired."""
    def version(name):
        m = re.search(r"gemini-(\d+(?:\.\d+)?)", name)
        return float(m[1]) if m else 0.0

    flash = [n.removeprefix("models/") for n in names if "flash" in n
             and re.search(r"gemini-\d", n) and not any(w in n for w in SKIP_WORDS)]
    return sorted(set(flash), key=lambda n: (version(n), "lite" not in n, "preview" not in n,
                                             -len(n)), reverse=True)


def pick_model(names):
    """The best Flash model in a list, or None."""
    ranked = rank_models(names)
    return ranked[0] if ranked else None


class Gemini:
    provider = "gemini"
    # Compass's tools do the hard work, so the model needs little reasoning: "low" keeps
    # answers quick and uses less of the free quota. Gemini 3.8 Flash supports low,
    # medium and high (default medium). Set GEMINI_THINKING to change it, or "" to send
    # no setting (for models that don't take one).
    DEFAULT_THINKING = "low"

    # When a model is overloaded, slow or out of free quota: retry it this many times
    # after a short pause (busy moments usually pass), then try up to MAX_SWITCHES others.
    RETRIES = 1
    RETRY_PAUSE = 5
    MAX_SWITCHES = 2

    def __init__(self, api_key, model=None, fetch=None, timeout=60, thinking=DEFAULT_THINKING,
                 sleep=None):
        if not api_key:
            raise LLMError("No GEMINI_API_KEY. Save one with: python -m compass.setkey gemini")
        self._key = api_key
        self.model = model or None
        self.thinking = thinking or None
        self._backups = None          # other Flash models, best first, filled when needed
        self.switched = []            # models given up on (busy), for the record
        self.retried = 0              # busy moments that a retry got past
        self._sleep = sleep or time.sleep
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
                raise LLMError(f"Gemini model {self.model} isn't available to this key"
                               + (f" ({detail})" if detail else ""), busy=True, move_on=True)
            raise LLMError(f"Gemini returned HTTP {e.code}" + (f": {detail}" if detail else ""))
        except (urllib.error.URLError, TimeoutError) as e:
            # A model that doesn't answer in time is overloaded: waiting for it again
            # would keep the visitor waiting another minute, so try the next one.
            raise LLMError(f"couldn't reach Gemini ({type(e).__name__})", busy=True,
                           move_on=True)
        except json.JSONDecodeError:
            raise LLMError("Gemini sent a reply that isn't JSON")

    def models(self):
        """Model names this key can use for generateContent."""
        out = self._fetch("GET", f"{API}/models?pageSize=200")
        return [m["name"].removeprefix("models/") for m in out.get("models", [])
                if "generateContent" in m.get("supportedGenerationMethods", [])]

    def resolve_model(self):
        if not self.model:
            ranked = rank_models(self.models())
            if not ranked:
                raise LLMError("no Gemini Flash model is available to this key")
            self.model, self._backups = ranked[0], ranked[1:]
        return self.model

    def _next_model(self):
        """Move to the next-best Flash model. False if there is none left."""
        if self._backups is None:
            self._backups = [m for m in rank_models(self.models()) if m != self.model]
        self._backups = [m for m in self._backups if m != self.model and m not in self.switched]
        if not self._backups:
            return False
        self.switched.append(self.model)
        self.model = self._backups.pop(0)
        return True

    def generate(self, system, contents, declarations, temperature=0.2):
        """One answer from the model, switching to the next-best Flash model (up to
        MAX_SWITCHES times) when one is overloaded or out of free quota. A model that is
        retired for this key, or doesn't answer in time, is left at once; a retired one
        doesn't count as a switch."""
        switches = 0
        while True:
            for attempt in range(self.RETRIES + 1):
                try:
                    return self._generate(system, contents, declarations, temperature)
                except LLMError as e:
                    if not e.busy:
                        raise
                    error = e
                    if e.move_on:
                        break
                    pause = self.RETRY_PAUSE * 3 ** attempt              # 5 s, 15 s, 45 s
                    if attempt < self.RETRIES and not out_of_time(self, pause):
                        self.retried += 1
                        self._sleep(pause)
                    elif attempt < self.RETRIES:
                        break
            retired = "isn't available" in str(error)
            if out_of_time(self) or (switches >= self.MAX_SWITCHES and not retired) \
                    or not self._next_model():
                raise error
            if not retired:
                switches += 1

    def plain(self, contents):
        """The simplest possible request (no tools, no settings), for diagnosing."""
        model = self.resolve_model()
        body = {"contents": contents}
        if self.thinking:
            body["generationConfig"] = {"thinkingConfig": {"thinkingLevel": self.thinking}}
        out = self._fetch("POST", f"{API}/models/{model}:generateContent", body)
        candidates = out.get("candidates") or []
        if not candidates:
            raise LLMError("Gemini gave no answer")
        return (candidates[0].get("content") or {}).get("parts") or []

    def _generate(self, system, contents, declarations, temperature=0.2):
        """One generateContent call. Returns the model's list of parts."""
        model = self.resolve_model()
        contents = for_model(contents, model)
        config = {"temperature": temperature, "maxOutputTokens": 2048}
        if self.thinking:
            config["thinkingConfig"] = {"thinkingLevel": self.thinking}
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": contents,
                "generationConfig": config}
        if declarations:
            body["tools"] = [{"functionDeclarations": declarations}]
        try:
            out = self._fetch("POST", f"{API}/models/{model}:generateContent", body)
        except LLMError as e:
            # A model that doesn't take this thinking setting says so with a 400: retry
            # once without it, and stop sending it.
            if self.thinking and "HTTP 400" in str(e) and "thinking" in str(e).lower():
                self.thinking = None
                del config["thinkingConfig"]
                out = self._fetch("POST", f"{API}/models/{model}:generateContent", body)
            else:
                raise
        candidates = out.get("candidates") or []
        if not candidates:
            reason = (out.get("promptFeedback") or {}).get("blockReason")
            raise LLMError(f"Gemini gave no answer{f' ({reason})' if reason else ''}")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        if not parts:
            raise LLMError("Gemini gave an empty answer "
                           f"({candidates[0].get('finishReason', 'no reason given')})")
        # Remember which model wrote each part: its signatures are only good for that model.
        return [dict(p, **{BY: model}) for p in parts]
