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
from contextlib import closing

from ..config import load_env, secret, timetable_path
from ..history import connect, history_path
from ..live import LiveNetworks
from ..odds import Odds
from ..places import Suburbs, suburbs_path
from ..timetable import Timetable
from .core import Agent
from .llm import Gemini, LLMError, pick_model
from .tools import Tools


def build_agent(use_ai=True):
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
            llm = Gemini(gkey, os.environ.get("GEMINI_MODEL") or None)
        else:
            notes.append("no GEMINI_API_KEY: data-only answers")
    return Agent(Tools(tt, live, odds, suburbs=suburbs), llm), notes


def check():
    load_env()
    key = secret("GEMINI_API_KEY")
    if not key:
        print("No GEMINI_API_KEY in .env. Copy your key, then run: python -m compass.setkey gemini")
        return 1
    client = Gemini(key, os.environ.get("GEMINI_MODEL") or None)
    try:
        names = client.models()
    except LLMError as e:
        print(f"Key check failed: {e}")
        return 1
    flash = sorted(n for n in names if "flash" in n)
    print(f"Key works. {len(names)} models available; Flash models: {', '.join(flash) or 'none'}")
    chosen = client.model or pick_model(names)
    print(f"Compass will use: {chosen}"
          + ("" if client.model else "  (set GEMINI_MODEL in .env to choose another)"))
    client.model = chosen
    try:
        parts = client.generate("Reply with the single word: ready", [
            {"role": "user", "parts": [{"text": "Are you there?"}]}], [
            {"name": "noop", "description": "unused", "parameters": {"type": "object",
                                                                     "properties": {}}}])
        said = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        print(f"Test call OK: the model replied \"{said[:40]}\"")
    except LLMError as e:
        print(f"Test call failed: {e}")
        return 1
    return 0


def show(answer, show_tools):
    if show_tools:
        for c in answer.tool_calls:
            print(f"  [tool] {c['tool']}({json.dumps(c['args'])})")
    print(answer.text)
    if answer.mode != "ai":
        print(f"  ({answer.mode} answer" + (f": {answer.note}" if answer.note else "") + ")")


def main(argv=None):
    p = argparse.ArgumentParser(description="Chat with Compass about Victorian trains.")
    p.add_argument("--ask", help="ask one question and exit")
    p.add_argument("--check", action="store_true", help="test the Gemini key and model")
    p.add_argument("--no-ai", action="store_true", help="answer from data only, no Gemini")
    p.add_argument("--show-tools", action="store_true", help="print each tool call")
    args = p.parse_args(argv)
    if args.check:
        return check()
    load_env()
    if not timetable_path().exists():
        print("No timetable yet: run python -m compass.build D:\\gtfs first.")
        return 1
    agent, notes = build_agent(use_ai=not args.no_ai)
    try:
        for n in notes:
            print(f"(note: {n})")
        if args.ask:
            show(agent.ask(args.ask), args.show_tools)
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
                show(agent.ask(question), args.show_tools)
    finally:
        agent.tools.tt.db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
