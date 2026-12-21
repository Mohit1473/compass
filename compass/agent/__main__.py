"""Chat with Compass in the terminal.

    python -m compass.agent                       # chat (type 'quit' to stop)
    python -m compass.agent --ask "Deer Park to Richmond by 8:30?"
    python -m compass.agent --check               # test the Gemini key and model
    python -m compass.agent --no-ai               # data-only answers, no Gemini
    python -m compass.agent --show-tools          # also print each tool call

Needs the timetable (python -m compass.build D:\\gtfs). Live data is used when
TRANSPORT_VIC_API_KEY is set; odds when delay history has been collected; Gemini
when GEMINI_API_KEY is set (GEMINI_MODEL picks the model; default: newest Flash).
"""
import argparse
import json
import os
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
from .llm import Gemini, LLMError, rank_models
from .tools import Tools


def build_agent(use_ai=True, model=None):
    """An Agent wired to whatever is available. Returns (agent, notes)."""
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
        gkey = secret("GEMINI_API_KEY")
        if gkey:
            llm = Gemini(gkey, model or os.environ.get("GEMINI_MODEL") or None,
                         thinking=os.environ.get("GEMINI_THINKING", Gemini.DEFAULT_THINKING))
        else:
            notes.append("no GEMINI_API_KEY: data-only answers")
    return Agent(Tools(tt, live, odds, suburbs=suburbs), llm), notes


def check(model=None):
    """Test the key, then time each kind of request, so a slow step shows up."""
    load_env()
    key = secret("GEMINI_API_KEY")
    if not key:
        print("No GEMINI_API_KEY in .env. Copy your key, then run: python -m compass.setkey gemini")
        return 1
    client = Gemini(key, model or os.environ.get("GEMINI_MODEL") or None,
                    thinking=os.environ.get("GEMINI_THINKING", Gemini.DEFAULT_THINKING),
                    timeout=45)
    client.MAX_SWITCHES = 0                    # time this one model only
    started = time.monotonic()
    try:
        names = client.models()
    except LLMError as e:
        print(f"Key check failed: {e}")
        return 1
    ranked = rank_models(names)
    print(f"1. Key works: {len(names)} models listed in {time.monotonic() - started:.1f} s.")
    chosen = client.model or (ranked[0] if ranked else None)
    client.model = chosen
    print(f"   Testing {chosen}" + ("" if model or os.environ.get("GEMINI_MODEL") else
                                     " (the newest Flash model)"))
    hello = [{"role": "user", "parts": [{"text": "Reply with the single word: ready"}]}]
    steps = [
        ("2. Plain request", None, []),
        (f"3. With thinking level '{client.thinking}'", client.thinking, []),
        ("4. With Compass's tools", client.thinking, Tools.DECLARATIONS),
    ]
    ok = True
    for label, thinking, tools in steps:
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
    if not ok:
        print("If step 2 also fails, the problem is the connection or Google's service, not"
              " Compass. Try another model with --model, or try again later.")
    return 0 if ok else 1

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
    p.add_argument("--model", help="use this Gemini model (overrides GEMINI_MODEL)")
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
