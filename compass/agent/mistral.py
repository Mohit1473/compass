"""Clients for "chat completions" APIs (Groq, Mistral) with the same interface as the
Gemini one, so the agent can use any of them. Standard library only.

The agent keeps its conversation in Gemini's shape (role "user"/"model", parts with
text, functionCall or functionResponse). This client converts that to Mistral's chat
completions shape (system/user/assistant/tool messages, tool_calls with ids) and the
reply back again, so a conversation can even move between providers mid-way.

Mistral requires every tool message to carry the id of the call it answers. Ids are
kept on the parts; calls that never had one (from Gemini) get a stable 9-character id.
"""
import hashlib
import copy
import json
import urllib.error
import urllib.request

from .llm import USER_AGENT, LLMError, out_of_time

API = "https://api.mistral.ai/v1"
DEFAULT_MODEL = "mistral-small-latest"
MODEL_PREFIXES = ("mistral", "magistral", "ministral", "open-mistral", "codestral",
                  "devstral", "pixtral")


def is_mistral(model):
    return bool(model) and model.lower().startswith(MODEL_PREFIXES)


def _call_id(*parts):
    """A stable 9-character id (letters and digits, as Mistral expects)."""
    digest = hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()
    return "c" + digest[:8]


def to_messages(system, contents):
    """Gemini-shaped contents -> Mistral chat messages."""
    messages = [{"role": "system", "content": system}] if system else []
    pending = []                          # ids of calls waiting for their responses
    for turn_no, block in enumerate(contents):
        parts = block.get("parts") or []
        if block.get("role") == "model":
            text = "".join(p.get("text", "") for p in parts
                           if "text" in p and not p.get("thought"))
            calls = []
            for i, p in enumerate(parts):
                if "functionCall" in p:
                    fc = p["functionCall"]
                    cid = fc.get("id") or _call_id(turn_no, i, fc.get("name"))
                    calls.append({"id": cid, "type": "function", "function": {
                        "name": fc.get("name", ""),
                        "arguments": json.dumps(fc.get("args") or {})}})
            message = {"role": "assistant", "content": text}
            if calls:
                message["tool_calls"] = calls
                pending = [c["id"] for c in calls]
            messages.append(message)
            continue
        responses = [p["functionResponse"] for p in parts if "functionResponse" in p]
        if responses:
            for i, fr in enumerate(responses):
                cid = fr.get("id") or (pending[i] if i < len(pending) else _call_id(turn_no, i))
                messages.append({"role": "tool", "name": fr.get("name", ""),
                                 "tool_call_id": cid,
                                 "content": json.dumps(fr.get("response", {}),
                                                       ensure_ascii=False,
                                                       separators=(",", ":"))})
            pending = []
            continue
        text = "".join(p.get("text", "") for p in parts if "text" in p)
        messages.append({"role": "user", "content": text})
    return messages


def _nullable_optionals(parameters):
    """Optional settings may come back as null: some providers (Groq) check the model's
    tool calls against the schema and reject the whole reply otherwise."""
    params = copy.deepcopy(parameters or {"type": "object", "properties": {}})
    required = set(params.get("required") or [])
    for name, prop in (params.get("properties") or {}).items():
        kind = prop.get("type")
        if name not in required and isinstance(kind, str):
            prop["type"] = [kind, "null"]
    return params


def to_tools(declarations):
    return [{"type": "function", "function": {
        "name": d["name"], "description": d.get("description", ""),
        "parameters": _nullable_optionals(d.get("parameters"))}}
        for d in declarations]


def to_parts(message):
    """A Mistral assistant message -> Gemini-shaped parts."""
    parts = []
    content = message.get("content")
    if isinstance(content, list):                 # some models return content chunks
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    if content:
        parts.append({"text": content})
    for call in message.get("tool_calls") or []:
        fn = call.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                args = {"_unreadable_arguments": args[:200]}
        parts.append({"functionCall": {"name": fn.get("name", ""), "args": args,
                                       "id": call.get("id") or _call_id(fn.get("name"))}})
    return parts


LONG_WAIT_SECONDS = 30      # a rate-limit wait longer than this isn't worth retrying


def _seconds_text(value):
    """'7266' -> '2 h 1 min'; anything unexpected is shown as given."""
    try:
        seconds = int(float(value))
    except (TypeError, ValueError):
        return str(value)
    if seconds < 90:
        return f"{seconds} s"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


class ChatCompletions:
    """A provider using the common "chat completions" API (Mistral, Groq, and others).
    Same interface as Gemini: generate(), plain(), models(), .model."""
    provider = "chat"
    API = ""
    DEFAULT_MODEL = ""
    KEY_NAME = ""
    MAX_SWITCHES = 0
    RETRIES = 1
    RETRY_PAUSES = (2, 6)

    def __init__(self, api_key, model=None, fetch=None, timeout=60, sleep=None):
        if not api_key:
            raise LLMError(f"No {self.KEY_NAME}. Save one with: python -m compass.setkey "
                           f"{self.provider}")
        self._key = api_key
        self.model = model or self.DEFAULT_MODEL
        self._fetch = fetch or self._http
        self._timeout = timeout
        self.switched, self.retried = [], 0
        import time
        self._sleep = sleep or time.sleep

    @property
    def name(self):
        return self.provider.capitalize()

    def _http(self, method, url, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self._key}", "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:  # nosec B310  # reviewed
                self._note_limits(getattr(resp, "headers", None))
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            self._note_limits(getattr(e, "headers", None))
            try:
                raw = json.loads(e.read(2000).decode("utf-8", "replace"))
                detail = raw.get("message") or raw.get("detail") or raw.get("error") or raw
                if isinstance(detail, dict):
                    detail = detail.get("message", detail)
            except (ValueError, OSError):
                detail = ""
            detail = str(detail).replace(self._key, "[key]")[:200]
            raise self._error(e.code, detail)
        except (urllib.error.URLError, TimeoutError) as e:
            raise LLMError(f"couldn't reach {self.name} ({type(e).__name__})", busy=True)
        except json.JSONDecodeError:
            raise LLMError(f"{self.name} sent a reply that isn't JSON")

    def _note_limits(self, headers):
        """Keep the provider's rate-limit headers (Groq sends them on every reply):
        what's left and when each limit resets."""
        try:
            items = list(headers.items())
        except (AttributeError, TypeError):
            return
        found = {str(k).lower(): v for k, v in items
                 if str(k).lower().startswith("x-ratelimit-") or str(k).lower() == "retry-after"}
        if found:
            self.limits = found

    def limits_text(self):
        """e.g. 'requests left today: 812 of 1000 (resets in 2h13m); tokens left this
        minute: 7400 of 8000', or '' if the provider sent none."""
        h = getattr(self, "limits", {}) or {}
        out = []
        if "x-ratelimit-remaining-requests" in h:
            out.append(f"requests left today: {h['x-ratelimit-remaining-requests']}"
                       + (f" of {h['x-ratelimit-limit-requests']}"
                          if "x-ratelimit-limit-requests" in h else "")
                       + (f" (resets in {h['x-ratelimit-reset-requests']})"
                          if "x-ratelimit-reset-requests" in h else ""))
        if "x-ratelimit-remaining-tokens" in h:
            out.append(f"tokens left this minute: {h['x-ratelimit-remaining-tokens']}"
                       + (f" of {h['x-ratelimit-limit-tokens']}"
                          if "x-ratelimit-limit-tokens" in h else ""))
        return "; ".join(out)

    def _error(self, code, detail):
        """busy=True means: try again later, or try the next provider."""
        if code == 429:
            wait = (getattr(self, "limits", {}) or {}).get("retry-after")
            hint = f"try again in about {_seconds_text(wait)}" if wait else "try again later"
            day = "per day" in (detail or "").lower() or "tpd" in (detail or "").lower() \
                or "rpd" in (detail or "").lower()
            try:
                long_wait = float(wait) > LONG_WAIT_SECONDS
            except (TypeError, ValueError):
                long_wait = False
            # A daily limit, or a wait longer than our pauses, won't pass by retrying:
            # move on to the next provider at once rather than keep the visitor waiting.
            return LLMError(f"{self.name}'s free {'daily ' if day else ''}limit is used up "
                            f"for now; {hint}", busy=True, move_on=day or long_wait)
        if code in (500, 502, 503, 504):
            return LLMError(f"{self.name} is overloaded right now", busy=True)
        if code in (401, 403):
            return LLMError(f"{self.name} refused the key (check {self.KEY_NAME})")
        text = (detail or "").lower()
        if code == 400 and ("tool call validation" in text or "tool_use_failed" in text
                            or "failed to call a function" in text):
            # The model wrote a malformed tool call; a second try usually gets it right.
            return LLMError(f"{self.name}'s model wrote a tool call that didn't fit the "
                            "tool's settings", retry=True)
        return LLMError(f"{self.name} returned HTTP {code}" + (f": {detail}" if detail else ""))

    def models(self):
        out = self._fetch("GET", f"{self.API}/models")
        return [m["id"] for m in out.get("data", [])
                if (m.get("capabilities") or {}).get("function_calling", True)]

    def resolve_model(self):
        return self.model

    def _complete(self, body):
        out = self._fetch("POST", f"{self.API}/chat/completions", body)
        choices = out.get("choices") or []
        if not choices:
            raise LLMError(f"{self.name} gave no answer")
        parts = to_parts(choices[0].get("message") or {})
        if not parts:
            raise LLMError(f"{self.name} gave an empty answer "
                           f"({choices[0].get('finish_reason', 'no reason given')})")
        return parts

    def _extra(self, body):
        """Provider-specific request settings."""
        return body

    def generate(self, system, contents, declarations, temperature=0.2):
        body = {"model": self.model, "messages": to_messages(system, contents),
                "temperature": temperature, "max_tokens": 2048}
        if declarations:
            body["tools"] = to_tools(declarations)
            body["tool_choice"] = "auto"
        body = self._extra(body)
        fixed_once = False
        for attempt in range(self.RETRIES + 1):
            try:
                return self._complete(body)
            except LLMError as e:
                if e.retry and not fixed_once:
                    fixed_once = True               # one quick retry, no pause
                    self.retried += 1
                    try:
                        return self._complete(body)
                    except LLMError as again:
                        e = again
                pause = self.RETRY_PAUSES[min(attempt, len(self.RETRY_PAUSES) - 1)]
                if not e.busy or e.move_on or attempt == self.RETRIES or out_of_time(self, pause):
                    raise e
                self.retried += 1
                self._sleep(pause)

    def plain(self, contents):
        return self._complete(self._extra({"model": self.model,
                                           "messages": to_messages("", contents),
                                           "max_tokens": 256}))


class Mistral(ChatCompletions):
    """Mistral. Since November 2026 its free plan has no API access: requests fail with
    HTTP 402 until pay-as-you-go billing is enabled, so it isn't in the default order."""
    provider = "mistral"
    API = API
    DEFAULT_MODEL = DEFAULT_MODEL
    KEY_NAME = "MISTRAL_API_KEY"

    def _error(self, code, detail):
        if code == 402:
            # The account can't use the API: let a chain move on to the next provider.
            return LLMError("Mistral says this account has no API access: its free plan no "
                            "longer includes the API (pay-as-you-go billing is needed)",
                            busy=True)
        return super()._error(code, detail)


GROQ_API = "https://api.groq.com/openai/v1"
GROQ_DEFAULT = "openai/gpt-oss-120b"
GROQ_PREFIXES = ("openai/", "qwen/", "meta-llama/", "llama", "moonshotai/", "groq/",
                 "deepseek")


def is_groq(model):
    return bool(model) and model.lower().startswith(GROQ_PREFIXES)


class Groq(ChatCompletions):
    """Groq: free with no card, very fast. Its free limits are per model and include
    tokens per minute, so a rate-limited request waits longer before trying again."""
    provider = "groq"
    API = GROQ_API
    DEFAULT_MODEL = GROQ_DEFAULT
    KEY_NAME = "GROQ_API_KEY"
    RETRIES = 2
    RETRY_PAUSES = (10, 30)

    def _extra(self, body):
        if "gpt-oss" in self.model:
            body["reasoning_effort"] = "low"     # quick replies; the tools do the hard work
        return body
