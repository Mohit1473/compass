"""Chat with Compass in the terminal.

    python -m compass.agent                       # chat (type 'quit' to stop)
    python -m compass.agent --ask "Deer Park to Richmond by 8:30?"
    python -m compass.agent --check               # test each AI key and time it
    python -m compass.agent --no-ai               # data-only answers, no Gemini
    python -m compass.agent --show-tools          # also print each tool call

Needs the timetable (python -m compass.build D:\\gtfs). Live data is used when
TRANSPORT_VIC_API_KEY is set; odds when delay history has been collected; the AI when
GROQ_API_KEY and/or GEMINI_API_KEY is set: Groq first, Gemini if Groq is busy
(COMPASS_AI=gemini,groq reverses it; --model pins one model).
"""
import argparse
import json
import sys
import time
from contextlib import closing

from ..config import load_env, secret, timetable_path
from ..history import connect, history_path
from ..live import LiveNetworks
from ..odds import Odds
from ..places import Suburbs, suburbs_path
from ..timetable import Timetable
from .core import Agent
from .llm import LLMError, rank_models
from .providers import configured, make_llm, single
from .tools import Tools


def build_agent(use_ai=True, model=None):
    """An Agent wired to whatever is available. Returns (agent, notes)."""
    tools, llm, notes = build_parts(use_ai, model)
    return Agent(tools, llm), notes


def build_parts(use_ai=True, model=None):
    """The shared pieces of an agent: (Tools, the AI client or None, notes). The web
    app shares one set between every visitor's conversation."""
    tt = Timetable(timetable_path())
    notes = []
    key = secret("TRANSPORT_VIC_API_KEY")
    live = LiveNetworks(key) if key else None
    if live is None:
        notes.append("no live data (TRANSPORT_VIC_API_KEY not set): timetable times only")
    odds = None
    if history_path().exists():
        with closing(connect()) as db:
            odds = Odds(db)
    else:
        notes.append("no delay history yet: odds unavailable")
    suburbs = None
    if suburbs_path().exists():
        suburbs = Suburbs()
    else:
        notes.append("no suburb list (python -m compass.places download): stations only")
    llm = None
    if use_ai:
        llm = make_llm(model)
        if llm is None:
            notes.append("no AI key (GROQ_API_KEY or GEMINI_API_KEY): data-only answers")
    return Tools(tt, live, odds, suburbs=suburbs), llm, notes


def check(model=None):
    """Test each AI provider's key, then time each kind of request."""
    load_env()
    targets = [model] if model else configured()
    if not targets:
        print("No AI key in .env. Save one: python -m compass.setkey gemini (or groq)")
        return 1
    ok = True
    for target in targets:
        try:
            client = single(target, timeout=45)
        except LLMError as e:
            print(f"{target}: {e}")
            ok = False
            continue
        client.MAX_SWITCHES = 0                # time this one model only
        print(f"\n== {client.provider} ==")
        ok = _check_one(client) and ok
    if len(targets) > 1:
        print(f"\nCompass tries them in this order: {', '.join(targets)} (set COMPASS_AI to change)")
    return 0 if ok else 1


def _check_one(client):
    started = time.monotonic()
    try:
        names = client.models()
    except LLMError as e:
        print(f"Key check failed: {e}")
        return False
    print(f"1. Key works: {len(names)} models listed in {time.monotonic() - started:.1f} s.")
    if client.provider == "gemini" and not client.model:
        client.model = (rank_models(names) or [None])[0]
    print(f"   Testing {client.model}")
    hello = [{"role": "user", "parts": [{"text": "Reply with the single word: ready"}]}]
    steps = [("2. Plain request", None, [])]
    if client.provider == "gemini":
        steps.append((f"3. With thinking level '{client.thinking}'", client.thinking, []))
    steps.append(("4. With Compass's tools" if client.provider == "gemini" else
                  "3. With Compass's tools", getattr(client, "thinking", None), Tools.DECLARATIONS))
    ok = True
    for label, thinking, tools in steps:
        if client.provider == "gemini":
            client.thinking = thinking
        started = time.monotonic()
        try:
            parts = client.generate("You are a test. Follow the instruction exactly.", hello,
                                    tools) if tools else client.plain(hello)
            said = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            print(f"{label}: OK in {time.monotonic() - started:.1f} s (replied \"{said[:20]}\")")
        except LLMError as e:
            ok = False
            print(f"{label}: FAILED after {time.monotonic() - started:.0f} s: {e}")
    if hasattr(client, "limits_text") and client.limits_text():
        print(f"   Free limits: {client.limits_text()}")
    return ok

def show(answer, show_tools, seconds=None, model=None):
    if show_tools:
        for c in answer.tool_calls:
            print(f"  [tool] {c['tool']}({json.dumps(c['args'])})")
    print(answer.text)
    if answer.mode != "ai":
        print(f"  ({answer.mode} answer" + (f": {answer.note}" if answer.note else "") + ")")
    if show_tools and seconds is not None:
        print(f"  ({seconds:.1f} s, {answer.model_calls} model call(s)"
              + (f", {model}" if model else "") + ")")


def main(argv=None):
    p = argparse.ArgumentParser(description="Chat with Compass about Victorian trains.")
    p.add_argument("--ask", help="ask one question and exit")
    p.add_argument("--check", action="store_true", help="test the Gemini key and model")
    p.add_argument("--no-ai", action="store_true", help="answer from data only, no Gemini")
    p.add_argument("--show-tools", action="store_true", help="print each tool call")
    p.add_argument("--model", help="use only this model, e.g. gemini-3.5-flash or "
                                   "openai/gpt-oss-120b (Groq)")
    args = p.parse_args(argv)
    if args.check:
        return check(args.model)
    load_env()
    if not timetable_path().exists():
        print("No timetable yet: run python -m compass.build D:\\gtfs first.")
        return 1
    agent, notes = build_agent(use_ai=not args.no_ai, model=args.model)
    try:
        for n in notes:
            print(f"(note: {n})")
        if args.ask:
            started = time.monotonic()
            answer = agent.ask(args.ask)
            show(answer, args.show_tools, time.monotonic() - started,
                 getattr(agent.llm, "model", None))
            return 0
        print("Ask about Metro or V/Line trains. Type 'quit' to stop.")
        while True:
            try:
                question = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if question.lower() in ("quit", "exit", "q"):
                break
            if question:
                print()
                started = time.monotonic()
                answer = agent.ask(question)
                show(answer, args.show_tools, time.monotonic() - started,
                     getattr(agent.llm, "model", None))
    finally:
        agent.tools.tt.db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
