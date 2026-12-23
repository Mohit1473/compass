"""Which AI answers: Groq first (fast, and the most reliable free tier in testing),
then Gemini if Groq is busy or out of free quota. COMPASS_AI in .env changes the order
(e.g. gemini,groq) and can add mistral, which works only with pay-as-you-go billing
since Mistral's November 2026 change.

Only providers with a key in .env are used. Free tiers are unreliable at busy times,
so having two means a question still gets an AI answer; with none, Compass answers
from the data alone.
"""
import os
import time

from ..config import secret
from .llm import Gemini, LLMError, out_of_time
from .mistral import DEFAULT_MODEL as MISTRAL_DEFAULT, Groq, Mistral, is_groq, is_mistral

KEYS = {"gemini": "GEMINI_API_KEY", "groq": "GROQ_API_KEY", "mistral": "MISTRAL_API_KEY"}
DEFAULT_ORDER = "groq,gemini"


class Chain:
    """Tries each provider in turn; stays with the one that worked, and goes back to
    the first after BACK_TO_FIRST_AFTER seconds (a busy spell passes, and the web app
    runs for days)."""
    provider = "chain"
    MAX_SWITCHES = 0
    BACK_TO_FIRST_AFTER = 600

    def __init__(self, clients, clock=time.monotonic):
        self.clients = list(clients)
        self.active = 0
        self.switched = []
        self._clock = clock
        self._since = None

    @property
    def model(self):
        return self.clients[self.active].model

    def generate(self, system, contents, declarations, temperature=0.2):
        if self.active and self._since is not None \
                and self._clock() - self._since > self.BACK_TO_FIRST_AFTER:
            self.active = 0
        error = None
        for i in range(self.active, len(self.clients)):
            client = self.clients[i]
            client.give_up_at = getattr(self, "give_up_at", None)
            if error is not None and out_of_time(self):
                break
            try:
                parts = client.generate(system, contents, declarations, temperature)
                if i != self.active:
                    self._since = self._clock()
                self.active = i
                return parts
            except LLMError as e:
                if not e.busy:
                    raise
                error = e
                self.switched.append(client.model)
        raise error


def single(name_or_model, timeout=60):
    """One client for a provider name ('gemini', 'groq', 'mistral') or a model name."""
    want = (name_or_model or "").lower()
    if want == "groq" or is_groq(want):
        return Groq(secret("GROQ_API_KEY"),
                    (os.environ.get("GROQ_MODEL") or None) if want == "groq" else name_or_model,
                    timeout=timeout)
    if want == "mistral" or is_mistral(want):
        return Mistral(secret("MISTRAL_API_KEY"),
                       os.environ.get("MISTRAL_MODEL") or MISTRAL_DEFAULT if want == "mistral"
                       else name_or_model, timeout=timeout)
    model = None if want in ("", "gemini") else name_or_model
    return Gemini(secret("GEMINI_API_KEY"), model or os.environ.get("GEMINI_MODEL") or None,
                  thinking=os.environ.get("GEMINI_THINKING", Gemini.DEFAULT_THINKING),
                  timeout=timeout)


def configured():
    """Provider names with a key, in the preferred order."""
    order = [p.strip().lower() for p in os.environ.get("COMPASS_AI", DEFAULT_ORDER).split(",")]
    return [p for p in order if p in KEYS and secret(KEYS[p])]


def make_llm(model=None):
    """The AI to use: a single pinned model, a chain of providers, or None."""
    if model:
        return single(model)
    names = configured()
    if not names:
        return None
    if len(names) == 1:
        return single(names[0])
    clients = [single(n, timeout=30) for n in names]
    for c in clients[:-1]:
        # With a backup ready, don't wait long or retry: hand over quickly.
        c.RETRIES, c.MAX_SWITCHES = 0, 0
    return Chain(clients)
