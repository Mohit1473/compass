"""Run the web app: python -m compass.web [--host 127.0.0.1] [--port 8000] [--no-ai]"""
import argparse
import os
import sys

from ..agent.__main__ import build_parts
from ..config import load_env, timetable_path
from . import App, line_colours, line_key
from .server import serve


def main(argv=None):
    p = argparse.ArgumentParser(description="Compass's chat page.")
    p.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                   help="127.0.0.1 = this computer only (default); 0.0.0.0 when hosting")
    p.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    p.add_argument("--no-ai", action="store_true", help="answer from the rules only")
    args = p.parse_args(argv)
    load_env()
    if not timetable_path().exists():
        print("No timetable yet. Build it first: python -m compass.build D:\\gtfs")
        return 1
    tools, llm, notes = build_parts(use_ai=not args.no_ai)
    app = App(tools, llm, line_colours(tools.tt), notes, key=line_key(tools.tt))
    httpd = serve(app, args.host, args.port)
    for note in notes:
        print(f"Note: {note}")
    # Binding every interface is only done when asked (--host for hosting); the
    # default is this computer only.
    shown = "localhost" if args.host in ("127.0.0.1", "::", "") or args.host.count(".") == 3 \
        and set(args.host.replace(".", "")) == {"0"} else args.host
    print(f"Compass is running: open http://{shown}:{args.port} (Ctrl+C to stop)")
    sys.stdout.flush()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
